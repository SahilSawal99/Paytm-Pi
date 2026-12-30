from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Case, Customer, Decision, Device, Event, PaymentReview, User
from app.models.enums import EventType, Outcome, PaymentVerdict
from app.rules.fields import RULE_FIELDS
from app.schemas.common import Page, PageParams, TimeRange
from app.schemas.dashboard import (
    CaseLink,
    DetailedReason,
    Fact,
    PaymentReviewResponse,
    TransactionDetail,
    TransactionSummary,
)

# The verdict that counts for each payment that has one.
LATEST_VERDICTS = (
    select(PaymentReview.decision_id, PaymentReview.verdict)
    .ext(distinct_on(PaymentReview.decision_id))
    .order_by(PaymentReview.decision_id, PaymentReview.id.desc())
    .subquery()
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
    customer: str | None,
    time_range: TimeRange,
) -> Page[TransactionSummary]:
    # Looked up row by row, so the first pages need only a few lookups.
    latest_verdict = (
        select(PaymentReview.verdict)
        .where(PaymentReview.decision_id == Decision.id)
        .order_by(PaymentReview.id.desc())
        .limit(1)
        .scalar_subquery()
    )
    query = (
        select(Decision, Event, Customer.external_ref, Device.external_ref, latest_verdict)
        .join(Event, Event.id == Decision.event_id)
        .join(Customer, Customer.id == Event.customer_id)
        .join(Device, Device.id == Event.device_id)
    )
    if type:
        query = query.where(Event.type == type)
    if outcome:
        query = query.where(Decision.outcome == outcome)
    if verdict:
        query = query.where(
            Decision.id.in_(
                select(LATEST_VERDICTS.c.decision_id).where(LATEST_VERDICTS.c.verdict == verdict)
            )
        )
    if customer:
        query = query.where(Customer.external_ref.startswith(customer, autoescape=True))
    if time_range.length:
        query = query.where(Decision.created_at > func.now() - time_range.length)

    total = await session.scalar(query.with_only_columns(func.count(), maintain_column_froms=True))
    rows = await session.execute(
        query.order_by(Decision.created_at.desc(), Decision.id.desc())
        .offset(page.offset)
        .limit(page.page_size)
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
            )
            for decision, event, customer_ref, device_ref, current in rows
        ],
        total=total or 0,
        page=page.page,
        page_size=page.page_size,
    )


async def get_transaction(session: AsyncSession, decision_id: UUID) -> TransactionDetail:
    row = (
        await session.execute(
            select(Decision, Event, Customer.external_ref, Device.external_ref, Case)
            .join(Event, Event.id == Decision.event_id)
            .join(Customer, Customer.id == Event.customer_id)
            .join(Device, Device.id == Event.device_id)
            .outerjoin(Case, Case.decision_id == Decision.id)
            .where(Decision.id == decision_id)
        )
    ).one_or_none()
    if row is None:
        raise TransactionNotFoundError
    decision, event, customer_ref, device_ref, case = row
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
        case=CaseLink(id=case.id, status=case.status) if case else None,
        verdict=reviews[0].verdict if reviews else None,
        reviews=reviews,
    )
