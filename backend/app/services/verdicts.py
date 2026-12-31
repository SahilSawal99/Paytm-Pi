"""How payments turned out. Everything that measures decisions judges payments this way."""

from enum import StrEnum
from typing import Any

from sqlalchemy import (
    ColumnElement,
    ScalarSelect,
    String,
    and_,
    case,
    exists,
    false,
    func,
    literal,
    or_,
    select,
)
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import aliased

from app.models import Decision, Event, ExtraCheck, PaymentReview
from app.models.enums import CheckResult, EventType, Outcome, PaymentVerdict

STOPPED = (Outcome.HOLD, Outcome.BLOCK)


class CheckEnd(StrEnum):
    """What came of an extra check. Every payment that was challenged is in one of these."""

    PASSED = "passed"  # and the payment went ahead
    NOT_PASSED = "not_passed"  # failed, or the customer didn't answer
    CUSTOMER_STOPPED = "customer_stopped"  # passed, but their payments were stopped by then
    NO_RESULT = "no_result"  # the client hasn't said, so it counts as gone ahead


def _checked(*conditions: ColumnElement[bool]) -> ColumnElement[bool]:
    # Looked up only for challenged payments, which are few.
    return and_(
        Decision.outcome == Outcome.CHALLENGE,
        exists()
        .where(ExtraCheck.decision_id == Decision.id, *conditions)
        # Named, because some queries join ExtraCheck themselves.
        .correlate(Decision),
    )


CHECK_ENDED: dict[CheckEnd, ColumnElement[bool]] = {
    CheckEnd.PASSED: _checked(ExtraCheck.went_ahead.is_(True)),
    CheckEnd.NOT_PASSED: _checked(ExtraCheck.result != CheckResult.PASSED),
    CheckEnd.CUSTOMER_STOPPED: _checked(
        ExtraCheck.result == CheckResult.PASSED, ~ExtraCheck.went_ahead
    ),
    # Needs the event too, because clients report only on payments.
    CheckEnd.NO_RESULT: and_(
        Decision.outcome == Outcome.CHALLENGE, Event.type == EventType.PAYMENT, ~_checked()
    ),
}

# By the customer's own stop. Either it blocked the payment, which is the only reason without a
# rule, or it came during the extra check.
STOPPED_BY_CUSTOMER = or_(
    Decision.reasons.contains([{"rule_id": None}]), CHECK_ENDED[CheckEnd.CUSTOMER_STOPPED]
)

# The verdict that counts for each payment that has one.
LATEST_VERDICTS = (
    select(PaymentReview.decision_id, PaymentReview.verdict)
    .ext(distinct_on(PaymentReview.decision_id))
    .order_by(PaymentReview.decision_id, PaymentReview.id.desc())
    .subquery("latest_verdicts")
)


def latest_verdict(decision_id: Any) -> ScalarSelect[str]:
    """Looked up payment by payment. For a few, that is faster than joining LATEST_VERDICTS."""
    # Under another name, because some queries read this table themselves. With the same name, the
    # ID would be compared with itself, and the newest verdict of all would count for every payment.
    review = aliased(PaymentReview)
    return (
        select(review.verdict)
        .where(review.decision_id == decision_id)
        .order_by(review.id.desc())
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
            (
                or_(Decision.outcome.in_(STOPPED), _checked(~ExtraCheck.went_ahead)),
                literal(Truth.WAITING, String),
            ),
            else_=literal(PaymentVerdict.GENUINE, String),
        ),
    )
