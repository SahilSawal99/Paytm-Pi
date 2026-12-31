"""Every version of a rule: who wanted it, why, and how the payments that it matched turned out."""

from typing import Any

from sqlalchemy import Integer, and_, cast, column, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models import Decision, Rule, RuleChange, RuleVersion, User
from app.models.enums import EventType, Outcome
from app.schemas.rules import RuleApproval, RuleVersionResponse
from app.services.time_limit import time_limit
from app.services.verdicts import LATEST_VERDICTS, Truth, truth

TIME_LIMIT_MS = 10_000


async def rule_history(session: AsyncSession, rule: Rule) -> list[RuleVersionResponse]:
    """Newest first."""
    async with time_limit(session, TIME_LIMIT_MS):
        return await _history(session, rule)


async def _history(session: AsyncSession, rule: Rule) -> list[RuleVersionResponse]:
    approver = aliased(User)
    replaced_at = func.lead(RuleVersion.created_at).over(order_by=RuleVersion.version)
    versions = await session.execute(
        select(
            RuleVersion.version,
            RuleVersion.created_at,
            RuleVersion.snapshot,
            RuleVersion.reason,
            RuleChange,
            User.email,
            approver.email.label("approved_by"),
            (func.coalesce(replaced_at, func.now()) - RuleVersion.created_at).label("lasted"),
        )
        .outerjoin(User, User.id == RuleVersion.changed_by)
        .outerjoin(
            RuleChange,
            and_(
                RuleChange.rule_id == RuleVersion.rule_id,
                RuleChange.applied_version == RuleVersion.version,
            ),
        )
        .outerjoin(approver, approver.id == RuleChange.decided_by)
        .where(RuleVersion.rule_id == rule.id)
        .order_by(RuleVersion.version)
    )
    matched = await _matched(session, rule)

    history: list[RuleVersionResponse] = []
    logic_before = None
    # The newest version with the same logic, by that logic.
    seen: list[tuple[dict[str, Any], int]] = []
    for row in versions:
        logic = {key: row.snapshot[key] for key in ("event_type", "condition", "outcome")}
        same_as = None
        if logic != logic_before:
            same_as = next((version for old, version in reversed(seen) if old == logic), None)
        seen.append((logic, row.version))
        logic_before = logic

        change = row.RuleChange
        approval = change and RuleApproval(
            by=row.approved_by,
            at=change.closed_at,
            applied_first=change.applied_first,
            maybe_one_person=change.maybe_one_person,
        )
        turned_out = matched.get(row.version, dict.fromkeys(Truth, 0))
        is_payment = row.snapshot["event_type"] == EventType.PAYMENT
        history.append(
            RuleVersionResponse(
                version=row.version,
                created_at=row.created_at,
                changed_by=row.email,
                reason=row.reason,
                approval=approval,
                **row.snapshot,
                same_as=same_as,
                on_seconds=int(row.lasted.total_seconds()) if row.snapshot["enabled"] else None,
                matched=sum(turned_out.values()),
                fraud=turned_out[Truth.FRAUD] if is_payment else None,
                genuine=turned_out[Truth.GENUINE] if is_payment else None,
                waiting=turned_out[Truth.WAITING] if is_payment else None,
            )
        )
    return history[::-1]


async def _matched(session: AsyncSession, rule: Rule) -> dict[int, dict[Truth, int]]:
    """How many events each version matched, whether or not it was the one that decided."""
    reason = func.jsonb_array_elements(Decision.reasons).table_valued(column("value", JSONB))
    version = cast(reason.c.value["rule_version"].astext, Integer)
    rows = await session.execute(
        select(
            version.label("version"),
            *(func.count().filter(truth() == value).label(value) for value in Truth),
        )
        .select_from(Decision)
        .outerjoin(LATEST_VERDICTS, LATEST_VERDICTS.c.decision_id == Decision.id)
        .join(reason, Decision.outcome != Outcome.ALLOW)  # nothing matched those
        .where(reason.c.value["rule_id"].astext == str(rule.id))
        .group_by(version)
    )
    return {row.version: {value: getattr(row, value) for value in Truth} for row in rows}
