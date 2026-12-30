"""Shadow testing: what a rule would have done to past events, without touching live ones.

Every decision stores the facts the rules saw, so a rule can be replayed exactly. The work
is done in PostgreSQL, so a large test doesn't hold up the process that decides payments.
"""

from collections.abc import Callable
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    ColumnElement,
    Numeric,
    and_,
    case,
    cast,
    false,
    func,
    literal,
    or_,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, array
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Case, Customer, Decision, Event
from app.models.enums import CaseStatus, EventType, Outcome
from app.rules.conditions import ConditionGroup, Operator
from app.rules.engine import STRENGTH
from app.schemas.rules import (
    OutcomeChange,
    RuleTestExample,
    RuleTestRequest,
    RuleTestResponse,
)

EXAMPLES = 10
TIME_LIMIT_MS = 10_000
QUERY_CANCELED = "57014"

OUTCOME_OF = {strength: outcome for outcome, strength in STRENGTH.items()}

_COMPARE: dict[Operator, Callable[[ColumnElement[Any], Decimal], ColumnElement[bool]]] = {
    Operator.LT: lambda fact, value: fact < value,
    Operator.LTE: lambda fact, value: fact <= value,
    Operator.GT: lambda fact, value: fact > value,
    Operator.GTE: lambda fact, value: fact >= value,
    Operator.EQ: lambda fact, value: fact == value,
    Operator.NE: lambda fact, value: fact != value,
}


class RuleTestTooSlowError(Exception):
    pass


async def run_rule_test(session: AsyncSession, rule: RuleTestRequest) -> RuleTestResponse:
    await session.execute(text(f"SET LOCAL statement_timeout = {TIME_LIMIT_MS}"))
    try:
        return await _replay(session, rule)
    except DBAPIError as error:
        if getattr(error.orig, "sqlstate", None) == QUERY_CANCELED:
            raise RuleTestTooSlowError from None
        raise


async def _replay(session: AsyncSession, rule: RuleTestRequest) -> RuleTestResponse:
    matched = func.coalesce(matches_sql(rule.condition), false())
    before = _strength(Decision.outcome)
    without_rule = _strength_without(rule.rule_id) if rule.rule_id else before
    after = case((matched, func.greatest(without_rule, STRENGTH[rule.outcome])), else_=without_rule)
    query = (
        select(
            Decision.id,
            Decision.created_at,
            Event.customer_id,
            Event.amount_paise,
            Case.status.label("case_status"),
            _has_facts(rule.condition).label("usable"),
            matched.label("matched"),
            before.label("before"),
            after.label("after"),
        )
        .join(Event, Event.id == Decision.event_id)
        .outerjoin(Case, Case.decision_id == Decision.id)
        .where(Event.type == rule.event_type)
    )
    if rule.range.length:
        query = query.where(Decision.created_at > func.now() - rule.range.length)
    # Materialized, so the rule is checked once per event in each query below.
    replay = query.cte("replay").prefix_with("MATERIALIZED")

    totals = (
        await session.execute(
            select(
                replay.c.usable,
                replay.c.before,
                replay.c.after,
                func.count().label("events"),
                func.coalesce(func.sum(replay.c.amount_paise), 0).label("amount"),
                func.count().filter(replay.c.matched).label("matched"),
                func.count()
                .filter(replay.c.matched, replay.c.case_status == CaseStatus.APPROVED)
                .label("approved"),
                func.count()
                .filter(replay.c.matched, replay.c.case_status == CaseStatus.REJECTED)
                .label("rejected"),
            )
            .group_by(replay.c.usable, replay.c.before, replay.c.after)
            .order_by(replay.c.before, replay.c.after)
        )
    ).all()
    skipped = sum(row.events for row in totals if not row.usable)
    totals = [row for row in totals if row.usable]

    changed = replay.c.before != replay.c.after
    examples = await session.execute(
        select(replay, Customer.external_ref)
        .join(Customer, Customer.id == replay.c.customer_id)
        .where(replay.c.usable, or_(replay.c.matched, changed))
        .order_by(changed.desc(), replay.c.created_at.desc(), replay.c.id.desc())
        .limit(EXAMPLES)
    )

    opens_case = STRENGTH[Outcome.HOLD]
    return RuleTestResponse(
        checked=sum(row.events for row in totals),
        skipped=skipped,
        matched=sum(row.matched for row in totals),
        changed=sum(row.events for row in totals if row.before != row.after),
        case_change=sum(
            row.events * ((row.after >= opens_case) - (row.before >= opens_case)) for row in totals
        )
        if rule.event_type == EventType.PAYMENT
        else 0,
        matched_approved=sum(row.approved for row in totals),
        matched_rejected=sum(row.rejected for row in totals),
        changes=[
            OutcomeChange(
                before=OUTCOME_OF[row.before],
                after=OUTCOME_OF[row.after],
                events=row.events,
                amount_paise=int(row.amount),
            )
            for row in totals
            if row.before != row.after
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


def _strength_without(rule_id: UUID) -> ColumnElement[int]:
    """The strongest of the other rules that matched at the time."""
    reason = func.jsonb_array_elements(Decision.reasons, type_=JSONB).column_valued("reason")
    strongest = func.max(_strength(reason["outcome"].astext))
    return (
        select(func.coalesce(strongest, STRENGTH[Outcome.ALLOW]))
        .where(reason["rule_id"].astext != str(rule_id))
        .correlate(Decision)
        .scalar_subquery()
    )
