from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.dependencies import CurrentUser, SessionDep
from app.models.enums import EventType, Outcome
from app.schemas.common import Page, PageParams, TimeRange
from app.schemas.dashboard import TransactionDetail, TransactionSummary
from app.services import transactions as service

router = APIRouter(prefix="/transactions", tags=["transactions"])


@router.get("")
async def list_transactions(
    user: CurrentUser,
    session: SessionDep,
    page: Annotated[PageParams, Depends()],
    type: EventType | None = None,
    outcome: Outcome | None = None,
    customer: Annotated[str | None, Query(max_length=100, pattern=r"^[^\x00]*$")] = None,
    range: TimeRange = TimeRange.ALL,
) -> Page[TransactionSummary]:
    """Newest first. `customer` matches the start of the customer ID."""
    return await service.list_transactions(
        session, page, type=type, outcome=outcome, customer=customer, time_range=range
    )


@router.get("/{decision_id}")
async def get_transaction(
    decision_id: UUID, user: CurrentUser, session: SessionDep
) -> TransactionDetail:
    try:
        return await service.get_transaction(session, decision_id)
    except service.TransactionNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This transaction doesn't exist.") from None
