from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from app.api.dependencies import CurrentUser, SessionDep
from app.models import User
from app.schemas.accounts import (
    AccountDetail,
    AccountFilter,
    AccountNetwork,
    AccountReviewCreate,
    AccountReviewResponse,
    AccountSummary,
    PaymentsAllow,
    PaymentStopResponse,
)
from app.schemas.common import Page, PageParams, TimeRange
from app.schemas.decisions import Reference
from app.services import account_pages as pages
from app.services import accounts as service
from app.services.payment_stops import NothingToChangeError, change_by_staff

router = APIRouter(prefix="/accounts", tags=["accounts"])

NOT_FOUND = HTTPException(status.HTTP_404_NOT_FOUND, "No event has mentioned this account.")


@router.get("")
async def list_accounts(
    user: CurrentUser,
    session: SessionDep,
    page: Annotated[PageParams, Depends()],
    show: AccountFilter = AccountFilter.ACTIVE,
    account: Annotated[str | None, Query(max_length=100, pattern=r"^[^\x00]*$")] = None,
) -> Page[AccountSummary]:
    """Accounts paid by the most people first. `account` matches the start of the ID."""
    return await pages.list_accounts(session, page, show=show, starts_with=account)


@router.get("/{account_id}")
async def get_account(
    account_id: Reference, user: CurrentUser, session: SessionDep
) -> AccountDetail:
    try:
        return await pages.get_account(session, account_id)
    except service.AccountNotFoundError:
        raise NOT_FOUND from None


@router.get("/{account_id}/network")
async def get_network(
    account_id: Reference,
    user: CurrentUser,
    session: SessionDep,
    range: TimeRange = TimeRange.DAY,
) -> AccountNetwork:
    """Who paid this account and who it paid."""
    try:
        return await pages.get_network(session, account_id, range)
    except service.AccountNotFoundError:
        raise NOT_FOUND from None


@router.post("/{account_id}/review", status_code=status.HTTP_201_CREATED)
async def review_account(
    account_id: Reference,
    body: AccountReviewCreate,
    request: Request,
    user: CurrentUser,
    session: SessionDep,
) -> AccountReviewResponse:
    """Mark an account as a mule, or clear it for 30 days. The latest review counts."""
    try:
        return await service.review_account(
            session, request, user, account_id, body.verdict, body.note
        )
    except service.AccountNotFoundError:
        raise NOT_FOUND from None


@router.post("/{account_id}/stop-payments", status_code=status.HTTP_201_CREATED)
async def stop_payments(
    account_id: Reference, request: Request, user: CurrentUser, session: SessionDep
) -> PaymentStopResponse:
    """Block every payment this customer makes from now on, until staff allow them again."""
    return await _change_payments(session, request, user, account_id, note=None)


@router.post("/{account_id}/allow-payments", status_code=status.HTTP_201_CREATED)
async def allow_payments(
    account_id: Reference,
    body: PaymentsAllow,
    request: Request,
    user: CurrentUser,
    session: SessionDep,
) -> PaymentStopResponse:
    """Undo a stop. The note says how staff checked that it was really the customer who asked."""
    return await _change_payments(session, request, user, account_id, note=body.note)


async def _change_payments(
    session: SessionDep, request: Request, user: User, account_id: str, *, note: str | None
) -> PaymentStopResponse:
    try:
        return await change_by_staff(session, request, user, account_id, note=note)
    except service.AccountNotFoundError:
        raise NOT_FOUND from None
    except NothingToChangeError:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This customer's payments aren't stopped."
            if note
            else "This customer's payments are already stopped.",
        ) from None
