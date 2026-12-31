"""How well payments were decided, compared with how they turned out."""

from collections.abc import Callable, Iterable
from typing import Any

from sqlalchemy import Select, String, and_, cast, column, func, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Case, Decision, Event, ExtraCheck, Rule
from app.models.enums import CaseStatus, EventType, Outcome
from app.schemas.common import PaymentTotal, TimeRange
from app.schemas.results import ResultsResponse, RuleResult
from app.services.time_limit import time_limit
from app.services.verdicts import LATEST_VERDICTS, STOPPED, STOPPED_BY_CUSTOMER, Truth, truth

TIME_LIMIT_MS = 10_000


async def measure(session: AsyncSession, time_range: TimeRange) -> ResultsResponse:
    async with time_limit(session, TIME_LIMIT_MS):
        return await _measure(session, time_range)


async def _measure(session: AsyncSession, time_range: TimeRange) -> ResultsResponse:
    def payments(*columns: Any) -> Select[Any]:
        query = (
            select(*columns)
            .select_from(Decision)
            .join(Event, Event.id == Decision.event_id)
            .where(Event.type == EventType.PAYMENT)
        )
        if time_range.length:
            query = query.where(Decision.created_at > func.now() - time_range.length)
        return query

    # Staff let a held payment go through after all. Approving a blocked one only says that it was
    # genuine, and a stop by the customer can still come before the payment system asks.
    approved = and_(
        func.coalesce(Case.status == CaseStatus.APPROVED, False),
        Case.decide_by.is_not(None),
        Case.go_ahead.is_not(False),
    )
    groups = (
        await session.execute(
            payments(
                Decision.outcome,
                truth().label("truth"),
                approved.label("approved"),
                STOPPED_BY_CUSTOMER.label("by_customer"),
                # Empty if there was no extra check, or if the client hasn't said how it ended.
                ExtraCheck.went_ahead,
                func.count().label("payments"),
                func.sum(Event.amount_paise).label("amount"),
            )
            .outerjoin(LATEST_VERDICTS, LATEST_VERDICTS.c.decision_id == Decision.id)
            .outerjoin(Case, Case.decision_id == Decision.id)
            .outerjoin(ExtraCheck, ExtraCheck.decision_id == Decision.id)
            .group_by("outcome", "truth", "approved", "by_customer", "went_ahead")
        )
    ).all()
    by_customer = [row for row in groups if row.by_customer]
    judged = [row for row in groups if not row.by_customer]
    fraud = [row for row in judged if row.truth == Truth.FRAUD]
    genuine = [row for row in judged if row.truth == Truth.GENUINE]
    waiting = [row for row in judged if row.truth == Truth.WAITING]
    # By how the check ended: passed, not passed, or no result.
    checked = {
        end: [row for row in fraud if row.outcome == Outcome.CHALLENGE and row.went_ahead is end]
        for end in (True, False, None)
    }

    times = (
        await session.execute(
            payments(
                func.percentile_disc(0.5).within_group(Decision.latency_ms).label("half"),
                func.percentile_disc(0.99).within_group(Decision.latency_ms).label("almost_all"),
            )
        )
    ).one()

    return ResultsResponse(
        payments=sum(row.payments for row in groups),
        fraud_stopped=_total(r for r in fraud if r.outcome in STOPPED and not r.approved),
        fraud_stopped_by_check=_total(checked[False]),
        fraud_passed_check=_total(checked[True]),
        fraud_check_unknown=_total(checked[None]),
        fraud_allowed=_total(r for r in fraud if r.outcome == Outcome.ALLOW),
        fraud_approved=_total(r for r in fraud if r.approved),
        genuine=_total(genuine),
        genuine_stopped=_total(r for r in genuine if r.outcome in STOPPED or r.went_ahead is False),
        waiting=_total(r for r in waiting if r.outcome in STOPPED),
        waiting_after_check=_total(r for r in waiting if r.outcome == Outcome.CHALLENGE),
        stopped_by_customer=_total(by_customer),
        stopped_by_customer_fraud=_total(r for r in by_customer if r.truth == Truth.FRAUD),
        half_decided_in_ms=times.half,
        almost_all_decided_in_ms=times.almost_all,
        rules=await _rules(session, payments),
    )


def _total(groups: Iterable[Any]) -> PaymentTotal:
    groups = list(groups)
    return PaymentTotal(
        payments=sum(row.payments for row in groups),
        amount_paise=int(sum(row.amount for row in groups)),
    )


async def _rules(session: AsyncSession, payments: Callable[..., Select[Any]]) -> list[RuleResult]:
    """Every payment rule that is on or has matched something. Most matches first."""
    # Each rule that matched, not only the one that decided.
    reason = func.jsonb_array_elements(Decision.reasons).table_valued(column("value", JSONB))
    rule_id = reason.c.value["rule_id"].astext
    matched = (
        payments(
            rule_id.label("rule_id"),
            *(func.count().filter(truth() == value).label(value) for value in Truth),
        )
        .outerjoin(LATEST_VERDICTS, LATEST_VERDICTS.c.decision_id == Decision.id)
        .join(reason, Decision.outcome != Outcome.ALLOW)  # nothing matched those
        .group_by(rule_id)
        .subquery()
    )
    fraud, genuine, waiting = (func.coalesce(matched.c[value], 0) for value in Truth)
    rows = await session.execute(
        select(Rule, fraud, genuine, waiting)
        .outerjoin(matched, matched.c.rule_id == cast(Rule.id, String))
        .where(
            Rule.event_type == EventType.PAYMENT, or_(Rule.enabled, matched.c.rule_id.is_not(None))
        )
        .order_by((fraud + genuine + waiting).desc(), Rule.name)
    )
    return [
        RuleResult(
            rule_id=rule.id,
            name=rule.name,
            outcome=rule.outcome,
            enabled=rule.enabled,
            fraud=of_fraud,
            genuine=of_genuine,
            waiting=of_waiting,
        )
        for rule, of_fraud, of_genuine, of_waiting in rows
    ]
