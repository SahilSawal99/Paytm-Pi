from fastapi import APIRouter
from sqlalchemy import func, select

from app.api.dependencies import CurrentUser, SessionDep
from app.models import Case, Decision, Event
from app.models.enums import EventType, Outcome
from app.schemas.common import TimeRange
from app.schemas.dashboard import OverviewResponse
from app.services.case_status import is_open

router = APIRouter(tags=["overview"])


@router.get("/overview")
async def overview(
    user: CurrentUser, session: SessionDep, range: TimeRange = TimeRange.DAY
) -> OverviewResponse:
    is_payment = Event.type == EventType.PAYMENT
    query = select(
        func.count(),
        func.count().filter(is_payment),
        func.count().filter(is_payment, Decision.outcome == Outcome.ALLOW),
        func.coalesce(
            func.sum(Event.amount_paise).filter(is_payment, Decision.outcome == Outcome.BLOCK), 0
        ),
    ).join_from(Decision, Event, Event.id == Decision.event_id)
    if range.length:
        query = query.where(Decision.created_at > func.now() - range.length)
    total, payments, allowed, blocked_amount = (await session.execute(query)).one()

    open_cases, waiting_customers = (
        await session.execute(
            select(func.count(), func.count(Case.customer_id.distinct())).where(is_open())
        )
    ).one()
    return OverviewResponse(
        total_events=total,
        payments=payments,
        allowed_payments=allowed,
        approval_rate=allowed / payments if payments else None,
        blocked_amount_paise=int(blocked_amount),
        open_cases=open_cases,
        waiting_customers=waiting_customers,
    )
