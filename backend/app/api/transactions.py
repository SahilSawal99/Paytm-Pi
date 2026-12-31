from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from app.api.dependencies import CurrentUser, SessionDep
from app.models.enums import EventType, Outcome, PaymentVerdict
from app.schemas.common import Page, PageParams, TimeRange
from app.schemas.dashboard import PaymentReviewCreate, TransactionDetail, TransactionSummary
from app.services import payment_reviews
from app.services import transactions as service
from app.services.verdicts import CheckEnd

router = APIRouter(prefix="/transactions", tags=["transactions"])

NOT_FOUND = HTTPException(status.HTTP_404_NOT_FOUND, "This transaction doesn't exist.")


@router.get("")
async def list_transactions(
    user: CurrentUser,
    session: SessionDep,
    page: Annotated[PageParams, Depends()],
    type: EventType | None = None,
    outcome: Outcome | None = None,
    verdict: PaymentVerdict | None = None,
    check: CheckEnd | None = None,
    customer: Annotated[str | None, Query(max_length=100, pattern=r"^[^\x00]*$")] = None,
    device: Annotated[str | None, Query(max_length=100, pattern=r"^[^\x00]*$")] = None,
    range: TimeRange = TimeRange.ALL,
) -> Page[TransactionSummary]:
    """Newest first. `customer` matches the start of the customer ID, but `device` the whole ID of
    a device. `check` leaves only payments that got an extra check that ended like this."""
    return await service.list_transactions(
        session,
        page,
        type=type,
        outcome=outcome,
        verdict=verdict,
        check=check,
        customer=customer,
        device=device,
        time_range=range,
    )


@router.get("/{decision_id}")
async def get_transaction(
    decision_id: UUID, user: CurrentUser, session: SessionDep
) -> TransactionDetail:
    try:
        return await service.get_transaction(session, decision_id)
    except service.TransactionNotFoundError:
        raise NOT_FOUND from None


@router.post("/{decision_id}/review", status_code=status.HTTP_201_CREATED)
async def review_payment(
    decision_id: UUID,
    body: PaymentReviewCreate,
    request: Request,
    user: CurrentUser,
    session: SessionDep,
) -> TransactionDetail:
    """Mark a payment as fraud or genuine. The latest review counts."""
    try:
        return await payment_reviews.review_payment(
            session, request, user, decision_id, body.verdict, body.note
        )
    except service.TransactionNotFoundError:
        raise NOT_FOUND from None
    except payment_reviews.NotAPaymentError:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Only payments can be marked."
        ) from None
    except payment_reviews.OpenCaseError:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This payment has an open case. Approve or reject it there."
        ) from None
