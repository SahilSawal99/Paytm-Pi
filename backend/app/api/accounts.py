from fastapi import APIRouter, HTTPException, Request, status

from app.api.dependencies import CurrentUser, SessionDep
from app.schemas.accounts import AccountReviewCreate, AccountReviewResponse
from app.schemas.decisions import Reference
from app.services import accounts as service

router = APIRouter(prefix="/accounts", tags=["accounts"])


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
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "No event has mentioned this account."
        ) from None
