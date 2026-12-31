"""What a rule would have done with another limit in one of its conditions.

Limits can be put in order, from the easiest to match to the hardest. An event that matches one
also matches all before it, so counting the limits it matches says what each of them would have
done. That way every event is looked at once, however many limits there are.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import ColumnElement, Integer, cast, func, literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import EventType
from app.rules.conditions import MAX_VALUE, Condition, ConditionGroup, Operator
from app.rules.engine import STRENGTH
from app.rules.fields import RULE_FIELDS, Number
from app.schemas.rules import LimitEffect, LimitResult, RuleLimitsRequest, RuleLimitsResponse
from app.services import rule_testing
from app.services.rule_testing import (
    CHECKS,
    case_change,
    matches_sql,
    newly_stopped,
    past_events,
    released,
    strength_without_rule,
)
from app.services.time_limit import time_limit
from app.services.verdicts import Truth

# Around the rule's own limit, which is always there too.
SHARES = (0.25, 0.5, 0.75, 1.25, 1.5, 2)
# Up to here, shares of a count would be almost the same number, so its neighbours are used.
SMALL_COUNT = 8


@dataclass(frozen=True, slots=True)
class Group:
    """Events that a limit treats alike."""

    before: int
    after: int
    matched: bool
    truth: str
    not_passed: bool
    events: int
    amount: int


async def compare_limits(session: AsyncSession, rule: RuleLimitsRequest) -> RuleLimitsResponse:
    async with time_limit(session, rule_testing.TIME_LIMIT_MS):
        return await _compare(session, rule)


async def _compare(session: AsyncSession, rule: RuleLimitsRequest) -> RuleLimitsResponse:
    chosen = rule.chosen
    limits = sorted(
        {chosen.value, *(rule.limits or suggested_limits(chosen))},
        # The easiest to match first: a low one for "at least", a high one for "less than".
        reverse=chosen.op in (Operator.LT, Operator.LTE),
    )
    others = [
        condition
        for index, condition in enumerate(rule.condition.conditions)
        if index != rule.condition_index
    ]
    needs_all = rule.condition.all is not None
    others_match = (
        matches_sql(ConditionGroup(all=others) if needs_all else ConditionGroup(any=others))
        if others
        else literal(needs_all)
    )
    limits_matched: ColumnElement[int] = literal(0)
    for limit in limits:
        with_limit = ConditionGroup(all=[chosen.model_copy(update={"value": limit})])
        limits_matched += cast(matches_sql(with_limit), Integer)
    replay = (
        past_events(rule)
        .add_columns(
            strength_without_rule(rule).label("without_rule"),
            others_match.label("others_match"),
            limits_matched.label("limits_matched"),
        )
        .subquery("replay")
    )
    same = [column for column in replay.c if column.name != "amount_paise"]
    rows = (
        await session.execute(
            select(
                *same,
                func.count().label("events"),
                func.coalesce(func.sum(replay.c.amount_paise), 0).label("amount"),
            ).group_by(*same)
        )
    ).all()
    usable = [row for row in rows if row.usable]

    def result(place: int, limit: Number) -> LimitResult:
        groups = []
        for row in usable:
            matches = place < row.limits_matched
            matched = row.others_match and matches if needs_all else row.others_match or matches
            groups.append(
                Group(
                    before=row.before,
                    after=max(row.without_rule, STRENGTH[rule.outcome])
                    if matched
                    else row.without_rule,
                    matched=matched,
                    truth=row.truth,
                    not_passed=row.not_passed,
                    events=row.events,
                    amount=row.amount,
                )
            )
        is_payment = rule.event_type == EventType.PAYMENT
        return LimitResult(
            limit=limit,
            matched=sum(group.events for group in groups if group.matched),
            changed=sum(group.events for group in groups if group.before != group.after),
            case_change=case_change(groups) if is_payment else 0,
            fraud=_effect(groups, Truth.FRAUD) if is_payment else None,
            genuine=_effect(groups, Truth.GENUINE) if is_payment else None,
            waiting=_effect(groups, Truth.WAITING) if is_payment else None,
        )

    results = [result(place, limit) for place, limit in enumerate(limits)]
    return RuleLimitsResponse(
        checked=sum(row.events for row in usable),
        skipped=sum(row.events for row in rows if not row.usable),
        fraud_payments=sum(row.events for row in usable if row.truth == Truth.FRAUD),
        limits=sorted(results, key=lambda result: result.limit),
    )


def _effect(groups: Iterable[Any], truth: Truth) -> LimitEffect:
    return LimitEffect(
        stopped=newly_stopped(groups, truth),
        released=released(groups, truth),
        check_change=sum(
            group.events * ((group.after == CHECKS) - (group.before == CHECKS))
            for group in groups
            if group.truth == truth
        ),
    )


def suggested_limits(condition: Condition) -> list[Number]:
    """Up to seven limits around the condition's own, itself included."""
    field, value = RULE_FIELDS[condition.field], condition.value
    # No fact is below 0, so "at least 0" matches everything and "less than 0" nothing.
    lowest = 1 if condition.op in (Operator.GTE, Operator.LT) and field.whole_numbers else 0
    if field.unit == "count" and value <= SMALL_COUNT:
        first = min(max(int(value) - 3, lowest), int(value))
        return list(range(first, first + 7))

    # Money that was received can be passed on more than once, but hardly any rule asks for that.
    highest = 100 if field.unit == "percent" and value <= 100 else MAX_VALUE
    limits: set[Number] = {value}
    for share in SHARES:
        limit: Number = float(f"{value * share:.3g}")
        if field.whole_numbers:
            limit = round(limit)
        if lowest <= limit <= highest:
            limits.add(limit)
    return sorted(limits)
