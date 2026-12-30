from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.api.dependencies import CurrentUser, SessionDep
from app.models import User
from app.models.enums import CaseStatus, Outcome
from app.schemas.common import Page, PageParams
from app.schemas.dashboard import CaseDetail, CaseNoteCreate, CaseSummary
from app.services import cases as service
from app.services.payment_stops import PaymentsStoppedError

router = APIRouter(prefix="/cases", tags=["cases"])

NOT_FOUND = HTTPException(status.HTTP_404_NOT_FOUND, "This case doesn't exist.")


@router.get("")
async def list_cases(
    user: CurrentUser,
    session: SessionDep,
    page: Annotated[PageParams, Depends()],
    status: CaseStatus | None = None,
    outcome: Outcome | None = None,
) -> Page[CaseSummary]:
    """Open cases come longest wait first, anything else newest first."""
    return await service.list_cases(session, page, status=status, outcome=outcome)


@router.get("/{case_id}")
async def get_case(case_id: UUID, user: CurrentUser, session: SessionDep) -> CaseDetail:
    try:
        return await service.get_case(session, case_id)
    except service.CaseNotFoundError:
        raise NOT_FOUND from None


@router.post("/{case_id}/approve")
async def approve_case(
    case_id: UUID, request: Request, user: CurrentUser, session: SessionDep
) -> CaseDetail:
    return await _resolve(session, request, user, case_id, approve=True)


@router.post("/{case_id}/reject")
async def reject_case(
    case_id: UUID, request: Request, user: CurrentUser, session: SessionDep
) -> CaseDetail:
    return await _resolve(session, request, user, case_id, approve=False)


@router.post("/{case_id}/notes", status_code=status.HTTP_201_CREATED)
async def add_note(
    case_id: UUID,
    body: CaseNoteCreate,
    request: Request,
    user: CurrentUser,
    session: SessionDep,
) -> CaseDetail:
    """Notes can be added after a case is resolved, too."""
    try:
        return await service.add_note(session, request, user, case_id, body.body)
    except service.CaseNotFoundError:
        raise NOT_FOUND from None


async def _resolve(
    session: SessionDep, request: Request, user: User, case_id: UUID, *, approve: bool
) -> CaseDetail:
    try:
        return await service.resolve_case(
            session,
            request,
            user,
            case_id,
            CaseStatus.APPROVED if approve else CaseStatus.REJECTED,
        )
    except service.CaseNotFoundError:
        raise NOT_FOUND from None
    except service.CaseAlreadyResolvedError:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Someone has already resolved this case."
        ) from None
    except PaymentsStoppedError:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This customer's payments are stopped. Reject this one, or allow payments again first.",
        ) from None
