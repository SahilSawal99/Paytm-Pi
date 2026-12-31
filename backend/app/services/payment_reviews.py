"""Whether payments turned out to be fraud. This measures decisions and changes none of them:
no case is closed, and no account or device is marked. Only fraud changes what happens next. It
doesn't count as usual for the customer, other customers on the same device get an extra check, and
an approved payment that the payment system hasn't had a yes for doesn't go ahead. See
usual_payments.py, devices.py and held_payments.py."""

from typing import Any
from uuid import UUID

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Case, Decision, Event, PaymentReview, User
from app.models.enums import CaseStatus, EventType, PaymentVerdict, ReviewSource
from app.schemas.dashboard import TransactionDetail
from app.services import audit
from app.services.transactions import TransactionNotFoundError, get_transaction


class NotAPaymentError(Exception):
    pass


class OpenCaseError(Exception):
    """Staff judge a payment by resolving its case, so the two can't disagree."""


async def report_payment(
    session: AsyncSession, api_key_id: UUID, decision_id: UUID, verdict: PaymentVerdict
) -> PaymentReview:
    """Save what a client says about one of its own payments."""
    event_type = await session.scalar(
        select(Event.type)
        .join(Decision, Decision.event_id == Event.id)
        .where(Decision.id == decision_id, Event.api_key_id == api_key_id)
        # Repeats sent at the same moment take turns, so only the first is saved.
        .with_for_update(of=Decision, key_share=True)
    )
    if event_type is None:
        raise TransactionNotFoundError
    if event_type != EventType.PAYMENT:
        raise NotAPaymentError

    # Compared with the client's own last report, not the latest verdict. Otherwise a late
    # retry would undo what staff have decided since.
    last = await session.scalar(
        select(PaymentReview)
        .where(
            PaymentReview.decision_id == decision_id, PaymentReview.source == ReviewSource.CLIENT
        )
        .order_by(PaymentReview.id.desc())
        .limit(1)
    )
    if last is not None and last.verdict == verdict:
        return last
    review = _review(decision_id, verdict, ReviewSource.CLIENT)
    session.add(review)
    await session.commit()
    return review


async def review_payment(
    session: AsyncSession,
    request: Request,
    user: User,
    decision_id: UUID,
    verdict: PaymentVerdict,
    note: str,
) -> TransactionDetail:
    """Save a staff verdict. Earlier ones stay as history."""
    payment = await get_transaction(session, decision_id)
    if payment.type != EventType.PAYMENT:
        raise NotAPaymentError
    if payment.case and payment.case.status == CaseStatus.OPEN:
        raise OpenCaseError

    session.add(_review(decision_id, verdict, ReviewSource.STAFF, note=note, reviewed_by=user.id))
    audit.record(
        session,
        request,
        f"payment.marked_{verdict}",
        actor_id=user.id,
        target_type="transaction",
        target_id=decision_id,
        details={
            "customer_id": payment.customer_id,
            "amount_paise": payment.amount_paise,
            "outcome": payment.outcome,
        },
    )
    await session.commit()
    return await get_transaction(session, decision_id)


def record_case_verdict(session: AsyncSession, case: Case) -> None:
    """Rejecting a case says the payment was fraud, and approving it says it was genuine."""
    rejected = case.status == CaseStatus.REJECTED
    verdict = PaymentVerdict.FRAUD if rejected else PaymentVerdict.GENUINE
    session.add(_review(case.decision_id, verdict, ReviewSource.CASE, reviewed_by=case.resolved_by))


def _review(
    decision_id: UUID, verdict: PaymentVerdict, source: ReviewSource, **by_staff: Any
) -> PaymentReview:
    device_id = (
        select(Event.device_id)
        .join(Decision, Decision.event_id == Event.id)
        .where(Decision.id == decision_id)
        .scalar_subquery()
    )
    return PaymentReview(
        decision_id=decision_id, device_id=device_id, verdict=verdict, source=source, **by_staff
    )
