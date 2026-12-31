from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Case,
    Customer,
    Decision,
    Device,
    Event,
    ExtraCheck,
    PaymentReview,
    Transfer,
    User,
)
from app.models.enums import EventType, Outcome, PaymentVerdict
from app.rules.fields import RULE_FIELDS
from app.schemas.common import Page, PageParams, TimeRange
from app.schemas.dashboard import (
    CaseLink,
    DetailedReason,
    ExtraCheckResponse,
    Fact,
    PaymentReviewResponse,
    TransactionDetail,
    TransactionSummary,
    UsualPayments,
)
from app.services.accounts import WINDOW, times
from app.services.case_status import current_status
from app.services.usual_payments import HISTORY, earlier_payments
from app.services.verdicts import (
    CHECK_ENDED,
    LATEST_VERDICTS,
    CheckEnd,
    latest_verdict,
    marked_as_fraud,
)


class TransactionNotFoundError(Exception):
    pass


async def list_transactions(
    session: AsyncSession,
    page: PageParams,
    *,
    type: EventType | None,
    outcome: Outcome | None,
    verdict: PaymentVerdict | None,
    check: CheckEnd | None,
    customer: str | None,
    device: str | None,
    time_range: TimeRange,
) -> Page[TransactionSummary]:
    # Which ones to show. Joins only what the filters need, because this goes through all of them,
    # and the page asks again every few seconds.
    found = select(Decision.id)
    if type or check or customer or device:
        found = found.join(Event, Event.id == Decision.event_id)
    if type:
        found = found.where(Event.type == type)
    if outcome:
        found = found.where(Decision.outcome == outcome)
    if verdict and device:
        # A device has few payments, so looking up each one is faster than finding them all.
        found = found.where(latest_verdict(Decision.id) == verdict)
    elif verdict:
        found = found.where(
            Decision.id.in_(
                select(LATEST_VERDICTS.c.decision_id).where(LATEST_VERDICTS.c.verdict == verdict)
            )
        )
    if check:
        found = found.where(CHECK_ENDED[check])
    if customer:
        found = found.join(Customer, Customer.id == Event.customer_id).where(
            Customer.external_ref.startswith(customer, autoescape=True)
        )
    if device:
        device_id = select(Device.id).where(Device.external_ref == device).scalar_subquery()
        found = found.where(Event.device_id == device_id)
    if time_range.length:
        found = found.where(Decision.created_at > func.now() - time_range.length)
    total = await session.scalar(found.with_only_columns(func.count(), maintain_column_froms=True))

    newest_first = (Decision.created_at.desc(), Decision.id.desc())
    shown = found.order_by(*newest_first).offset(page.offset).limit(page.page_size).subquery()
    rows = await session.execute(
        select(
            Decision,
            Event,
            Customer.external_ref,
            Device.external_ref,
            latest_verdict(Decision.id),
            ExtraCheck,
        )
        .join(shown, shown.c.id == Decision.id)
        .join(Event, Event.id == Decision.event_id)
        .join(Customer, Customer.id == Event.customer_id)
        .join(Device, Device.id == Event.device_id)
        .outerjoin(ExtraCheck, ExtraCheck.decision_id == Decision.id)
        .order_by(*newest_first)
    )
    return Page(
        items=[
            TransactionSummary(
                decision_id=decision.id,
                type=event.type,
                outcome=decision.outcome,
                customer_id=customer_ref,
                device_id=device_ref,
                amount_paise=event.amount_paise,
                received_at=event.received_at,
                verdict=current,
                extra_check=_extra_check(ended),
            )
            for decision, event, customer_ref, device_ref, current, ended in rows
        ],
        total=total or 0,
        page=page.page,
        page_size=page.page_size,
    )


async def get_transaction(session: AsyncSession, decision_id: UUID) -> TransactionDetail:
    row = (
        await session.execute(
            select(
                Decision,
                Event,
                Customer.external_ref,
                Device.external_ref,
                Case.id,
                current_status(),
                ExtraCheck,
            )
            .join(Event, Event.id == Decision.event_id)
            .join(Customer, Customer.id == Event.customer_id)
            .join(Device, Device.id == Event.device_id)
            .outerjoin(Case, Case.decision_id == Decision.id)
            .outerjoin(ExtraCheck, ExtraCheck.decision_id == Decision.id)
            .where(Decision.id == decision_id)
        )
    ).one_or_none()
    if row is None:
        raise TransactionNotFoundError
    decision, event, customer_ref, device_ref, case_id, case_status, ended = row
    reviews = [
        PaymentReviewResponse(
            verdict=review.verdict,
            source=review.source,
            note=review.note,
            reviewed_by=reviewer,
            created_at=review.created_at,
        )
        for review, reviewer in await session.execute(
            select(PaymentReview, User.email)
            .outerjoin(User, User.id == PaymentReview.reviewed_by)
            .where(PaymentReview.decision_id == decision_id)
            .order_by(PaymentReview.id.desc())
        )
    ]
    return TransactionDetail(
        decision_id=decision.id,
        type=event.type,
        outcome=decision.outcome,
        customer_id=customer_ref,
        device_id=device_ref,
        amount_paise=event.amount_paise,
        received_at=event.received_at,
        payee_id=event.payee_ref,
        promo_code=event.promo_code,
        login_success=event.login_success,
        ip=str(event.ip) if event.ip else None,
        occurred_at=event.occurred_at,
        idempotency_key=event.idempotency_key,
        latency_ms=decision.latency_ms,
        reasons=[DetailedReason.model_validate(reason) for reason in decision.reasons],
        facts=[
            Fact(name=name, label=field.label, unit=field.unit, value=decision.facts[name])
            for name, field in RULE_FIELDS.items()
            if name in decision.facts
        ],
        usual=await _usual_payments(session, event, customer_ref),
        case=CaseLink(id=case_id, status=case_status) if case_id else None,
        verdict=reviews[0].verdict if reviews else None,
        extra_check=_extra_check(ended),
        reviews=reviews,
    )


def _extra_check(check: ExtraCheck | None) -> ExtraCheckResponse | None:
    if check is None:
        return None
    return ExtraCheckResponse(
        result=check.result, went_ahead=check.went_ahead, reported_at=check.created_at
    )


async def _usual_payments(
    session: AsyncSession, event: Event, payer_ref: str
) -> UsualPayments | None:
    if event.amount_paise is None:
        return None
    came_in = event.received_at
    earlier = earlier_payments(payer_ref, came_in - HISTORY, came_in - WINDOW).subquery()
    payments, largest = (
        await session.execute(
            select(
                func.count(),
                func.max(earlier.c.amount_paise).filter(~marked_as_fraud(earlier.c.decision_id)),
            ).select_from(earlier)
        )
    ).one()
    to_payee, fraud, first_paid_at = (
        await session.execute(
            select(
                func.count(),
                func.count().filter(marked_as_fraud(Transfer.decision_id)),
                func.min(Transfer.moved_at),
            ).where(
                Transfer.payer_ref == payer_ref,
                Transfer.payee_ref == event.payee_ref,
                Transfer.moved_at < came_in,
            )
        )
    ).one()
    return UsualPayments(
        payments=payments,
        largest_paise=largest,
        times_largest=times(event.amount_paise, largest) if largest else None,
        payee_payments=to_payee,
        payee_fraud=fraud,
        payee_first_paid_at=first_paid_at,
    )
