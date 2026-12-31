"""Shadow testing: what a rule would have done to past events, without touching live ones.

Every decision stores the facts the rules saw, so a rule can be replayed exactly. The work
is done in PostgreSQL, so a large test doesn't hold up the process that decides payments.
"""

from collections import defaultdict
from collections.abc import Callable, Iterable
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    ColumnElement,
    Numeric,
    Select,
    and_,
    case,
    cast,
    false,
    func,
    literal,
    or_,
    select,
)
from sqlalchemy.dialects.postgresql import JSONB, array
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Customer, Decision, Event
from app.models.enums import EventType, Outcome
from app.rules.conditions import ConditionGroup, Operator
from app.rules.engine import STRENGTH
from app.schemas.common import PaymentTotal
from app.schemas.rules import (
    OutcomeChange,
    RuleReplay,
    RuleTestExample,
    RuleTestRequest,
    RuleTestResponse,
    RuleTestVerdicts,
)
from app.services.time_limit import time_limit
from app.services.verdicts import (
    CHECK_ENDED,
    LATEST_VERDICTS,
    STOPPED_BY_CUSTOMER,
    CheckEnd,
    Truth,
    truth,
)

EXAMPLES = 10
TIME_LIMIT_MS = 10_000

OUTCOME_OF = {strength: outcome for outcome, strength in STRENGTH.items()}
# From this strength on, a payment is stopped and opens a case.
STOPS = STRENGTH[Outcome.HOLD]
CHECKS = STRENGTH[Outcome.CHALLENGE]

_COMPARE: dict[Operator, Callable[[ColumnElement[Any], Decimal], ColumnElement[bool]]] = {
    Operator.LT: lambda fact, value: fact < value,
    Operator.LTE: lambda fact, value: fact <= value,
    Operator.GT: lambda fact, value: fact > value,
    Operator.GTE: lambda fact, value: fact >= value,
    Operator.EQ: lambda fact, value: fact == value,
    Operator.NE: lambda fact, value: fact != value,
}


async def run_rule_test(session: AsyncSession, rule: RuleTestRequest) -> RuleTestResponse:
    async with time_limit(session, TIME_LIMIT_MS):
        return await _replay(session, rule)


async def _replay(session: AsyncSession, rule: RuleTestRequest) -> RuleTestResponse:
    matched = func.coalesce(matches_sql(rule.condition), false())
    without_rule = strength_without_rule(rule)
    after = without_rule
    if rule.enabled:
        with_rule = func.greatest(without_rule, STRENGTH[rule.outcome])
        after = case((matched, with_rule), else_=without_rule)
    query = past_events(rule).add_columns(
        Decision.id,
        Decision.created_at,
        Event.customer_id,
        matched.label("matched"),
        after.label("after"),
    )
    # Materialized, so the rule is checked once per event in each query below.
    replay = query.cte("replay").prefix_with("MATERIALIZED")

    same = (
        replay.c.usable,
        replay.c.before,
        replay.c.after,
        replay.c.matched,
        replay.c.truth,
        replay.c.not_passed,
    )
    groups = (
        await session.execute(
            select(
                *same,
                func.count().label("events"),
                func.coalesce(func.sum(replay.c.amount_paise), 0).label("amount"),
            )
            .group_by(*same)
            .order_by(replay.c.before, replay.c.after)
        )
    ).all()
    skipped = sum(row.events for row in groups if not row.usable)
    groups = [row for row in groups if row.usable]
    changes = defaultdict(list)
    for row in groups:
        if row.before != row.after:
            changes[row.before, row.after].append(row)

    changed = replay.c.before != replay.c.after
    examples = await session.execute(
        select(replay, Customer.external_ref)
        .join(Customer, Customer.id == replay.c.customer_id)
        .where(replay.c.usable, or_(replay.c.matched, changed))
        .order_by(changed.desc(), replay.c.created_at.desc(), replay.c.id.desc())
        .limit(EXAMPLES)
    )

    is_payment = rule.event_type == EventType.PAYMENT
    return RuleTestResponse(
        checked=sum(row.events for row in groups),
        skipped=skipped,
        matched=sum(row.events for row in groups if row.matched),
        changed=sum(row.events for rows in changes.values() for row in rows),
        case_change=case_change(groups) if is_payment else 0,
        verdicts=_verdicts(groups) if is_payment else None,
        changes=[
            OutcomeChange(
                before=OUTCOME_OF[before],
                after=OUTCOME_OF[after],
                events=sum(row.events for row in rows),
                amount_paise=int(sum(row.amount for row in rows)),
            )
            for (before, after), rows in changes.items()
        ],
        examples=[
            RuleTestExample(
                decision_id=row.id,
                customer_id=row.external_ref,
                amount_paise=row.amount_paise,
                received_at=row.created_at,
                before=OUTCOME_OF[row.before],
                after=OUTCOME_OF[row.after],
            )
            for row in examples
        ],
    )


def _verdicts(groups: Iterable[Any]) -> RuleTestVerdicts:
    def matched(value: Truth) -> int:
        return sum(row.events for row in groups if row.matched and row.truth == value)

    return RuleTestVerdicts(
        matched_fraud=matched(Truth.FRAUD),
        matched_genuine=matched(Truth.GENUINE),
        matched_waiting=matched(Truth.WAITING),
        fraud_stopped=newly_stopped(groups, Truth.FRAUD),
        genuine_stopped=newly_stopped(groups, Truth.GENUINE),
        fraud_released=released(groups, Truth.FRAUD),
    )


def newly_stopped(groups: Iterable[Any], value: Truth) -> PaymentTotal:
    return _total(
        row
        for row in groups
        if row.truth == value and _stops(row.after, row) and not _stops(row.before, row)
    )


def released(groups: Iterable[Any], value: Truth) -> PaymentTotal:
    return _total(
        row
        for row in groups
        if row.truth == value and _stops(row.before, row) and not _stops(row.after, row)
    )


def case_change(groups: Iterable[Any]) -> int:
    return sum(row.events * ((row.after >= STOPS) - (row.before >= STOPS)) for row in groups)


def _total(groups: Iterable[Any]) -> PaymentTotal:
    rows = list(groups)
    return PaymentTotal(
        payments=sum(row.events for row in rows),
        amount_paise=int(sum(row.amount for row in rows)),
    )


def _stops(strength: int, row: Any) -> bool:
    """An extra check stops a payment only if one took place and wasn't passed. Nobody knows how
    one that never happened would have ended."""
    return bool(strength >= STOPS or (strength == CHECKS and row.not_passed))


def past_events(rule: RuleReplay) -> Select[*tuple[Any, ...]]:
    """The events a rule is replayed on, with how each was decided and turned out."""
    query: Select[*tuple[Any, ...]] = (
        select(
            Event.amount_paise,
            truth().label("truth"),
            CHECK_ENDED[CheckEnd.NOT_PASSED].label("not_passed"),
            _has_facts(rule.condition).label("usable"),
            _strength(Decision.outcome).label("before"),
        )
        .select_from(Decision)
        .join(Event, Event.id == Decision.event_id)
        .outerjoin(LATEST_VERDICTS, LATEST_VERDICTS.c.decision_id == Decision.id)
        # No rule could have changed what happened to a payment that the customer had stopped.
        .where(Event.type == rule.event_type, ~STOPPED_BY_CUSTOMER)
    )
    if rule.range.length:
        query = query.where(Decision.created_at > func.now() - rule.range.length)
    return query


def matches_sql(group: ConditionGroup) -> ColumnElement[bool]:
    """The same test as ConditionGroup.matching, on the facts stored with a decision."""
    checks = [
        _COMPARE[condition.op](
            cast(Decision.facts[condition.field.value].astext, Numeric),
            Decimal(str(condition.value)),
        )
        for condition in group.conditions
    ]
    return and_(*checks) if group.all is not None else or_(*checks)


def _has_facts(group: ConditionGroup) -> ColumnElement[bool]:
    """Events from before a fact existed can't say what a rule using it would have done."""
    names = sorted({condition.field.value for condition in group.conditions})
    has_all: ColumnElement[bool] = Decision.facts.has_all(array(names))
    return has_all


def _strength(outcome: ColumnElement[str] | Any) -> ColumnElement[int]:
    return case(
        {str(name): literal(strength) for name, strength in STRENGTH.items()}, value=outcome
    )


def strength_without_rule(rule: RuleReplay) -> ColumnElement[int]:
    """The strongest of the other rules that matched at the time."""
    if rule.rule_id is None:
        return _strength(Decision.outcome)
    reason = func.jsonb_array_elements(Decision.reasons, type_=JSONB).column_valued("reason")
    strongest = func.max(_strength(reason["outcome"].astext))
    return (
        select(func.coalesce(strongest, STRENGTH[Outcome.ALLOW]))
        .where(reason["rule_id"].astext != str(rule.rule_id))
        .correlate(Decision)
        .scalar_subquery()
    )
