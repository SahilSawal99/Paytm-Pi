"""How payments turned out. Everything that measures decisions judges payments this way."""

from enum import StrEnum
from typing import Any

from sqlalchemy import ColumnElement, ScalarSelect, String, case, false, func, literal, select
from sqlalchemy.dialects.postgresql import distinct_on

from app.models import Decision, PaymentReview
from app.models.enums import Outcome, PaymentVerdict

# An extra check doesn't count, because clients don't report how it ended.
STOPPED = (Outcome.HOLD, Outcome.BLOCK)

# Blocked by the customer's own stop, which is the only reason without a rule.
STOPPED_BY_CUSTOMER = Decision.reasons.contains([{"rule_id": None}])

# The verdict that counts for each payment that has one.
LATEST_VERDICTS = (
    select(PaymentReview.decision_id, PaymentReview.verdict)
    .ext(distinct_on(PaymentReview.decision_id))
    .order_by(PaymentReview.decision_id, PaymentReview.id.desc())
    .subquery("latest_verdicts")
)


def latest_verdict(decision_id: Any) -> ScalarSelect[str]:
    """Looked up payment by payment. For a few, that is faster than joining LATEST_VERDICTS."""
    return (
        select(PaymentReview.verdict)
        .where(PaymentReview.decision_id == decision_id)
        .order_by(PaymentReview.id.desc())
        .limit(1)
        .scalar_subquery()
    )


def marked_as_fraud(decision_id: Any) -> ColumnElement[bool]:
    return func.coalesce(latest_verdict(decision_id) == PaymentVerdict.FRAUD, false())


class Truth(StrEnum):
    FRAUD = "fraud"
    GENUINE = "genuine"
    WAITING = "waiting"


def truth() -> ColumnElement[str]:
    """What a payment turned out to be. The query must outer join LATEST_VERDICTS.

    Without a verdict, one that went through counts as genuine, since most are and nobody
    reports those. One that was stopped is waiting for someone to look at it.
    """
    return func.coalesce(
        LATEST_VERDICTS.c.verdict,
        case(
            (Decision.outcome.in_(STOPPED), literal(Truth.WAITING, String)),
            else_=literal(PaymentVerdict.GENUINE, String),
        ),
    )
