from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.api.dependencies import CurrentUser, SessionDep, SettingsDep
from app.models import User
from app.models.enums import CaseStatus, Outcome, TakenBy
from app.schemas.common import Page, PageParams
from app.schemas.dashboard import (
    AiSummaryState,
    CaseDetail,
    CaseNoteCreate,
    CasesReject,
    CasesRejected,
    CaseSummary,
    CaseTake,
    WaitingCustomer,
)
from app.services import ai_summaries
from app.services import cases as service
from app.services.payment_stops import PaymentsStoppedError

router = APIRouter(prefix="/cases", tags=["cases"])

NOT_FOUND = HTTPException(status.HTTP_404_NOT_FOUND, "This case doesn't exist.")
RESOLVED = HTTPException(status.HTTP_409_CONFLICT, "Someone has already resolved this case.")
EXPIRED = HTTPException(
    status.HTTP_409_CONFLICT,
    "This case has expired, so the payment didn't go ahead. You can still mark the payment as fraud"
    " or genuine on its own page.",
)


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


@router.get("/waiting")
async def list_waiting(
    user: CurrentUser,
    session: SessionDep,
    page: Annotated[PageParams, Depends()],
    outcome: Literal[Outcome.HOLD, Outcome.BLOCK] | None = None,
    taken: TakenBy | None = None,
) -> Page[WaitingCustomer]:
    """Customers with open cases, the shortest time left first. Those with only blocked payments
    come last.
    """
    return await service.list_waiting(session, page, user, outcome=outcome, taken=taken)


@router.post("/reject")
async def reject_cases(
    body: CasesReject, request: Request, user: CurrentUser, session: SessionDep
) -> CasesRejected:
    """Several of one customer's cases. The answer says which ones were decided or had expired just
    before, and those stay as they are.
    """
    try:
        return await service.reject_cases(session, request, user, body.case_ids)
    except service.CaseNotFoundError:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "One of these cases doesn't exist."
        ) from None
    except service.SeveralCustomersError:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Only cases of the same customer can be rejected together.",
        ) from None
    except service.CaseTakenError as error:
        raise _taken(error) from None


@router.get("/{case_id}")
async def get_case(case_id: UUID, user: CurrentUser, session: SessionDep) -> CaseDetail:
    try:
        return await service.get_case(session, case_id)
    except service.CaseNotFoundError:
        raise NOT_FOUND from None


@router.get("/{case_id}/summary")
async def get_summary(case_id: UUID, user: CurrentUser, session: SessionDep) -> AiSummaryState:
    """What Claude wrote about the customer's open cases, if anyone asked for it."""
    try:
        return await ai_summaries.get_summary(session, case_id)
    except service.CaseNotFoundError:
        raise NOT_FOUND from None


@router.post("/{case_id}/summary")
async def ask_for_summary(
    case_id: UUID, request: Request, user: CurrentUser, session: SessionDep
) -> AiSummaryState:
    """It is there a few seconds later. Changes nothing if there is one that is up to date."""
    try:
        return await ai_summaries.ask_for_summary(session, request, user, case_id)
    except service.CaseNotFoundError:
        raise NOT_FOUND from None
    except ai_summaries.SwitchedOffError:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "AI summaries are switched off at the moment."
        ) from None
    except ai_summaries.NothingOpenError:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This customer has no open cases any more."
        ) from None


@router.post("/{case_id}/take")
async def take_case(
    case_id: UUID,
    body: CaseTake,
    request: Request,
    user: CurrentUser,
    session: SessionDep,
    settings: SettingsDep,
) -> CaseDetail:
    """Takes all of the customer's open cases. Nothing changes for someone who already has them."""
    try:
        return await service.take_case(
            session,
            request,
            user,
            case_id,
            hours=settings.case_take_hours,
            take_over_from=body.take_over_from,
        )
    except service.CaseNotFoundError:
        raise NOT_FOUND from None
    except service.CaseAlreadyResolvedError:
        raise RESOLVED from None
    except service.CaseExpiredError:
        raise EXPIRED from None
    except service.CaseTakenError as error:
        raise _taken(error) from None


@router.post("/{case_id}/give-back")
async def give_back_case(
    case_id: UUID, request: Request, user: CurrentUser, session: SessionDep
) -> CaseDetail:
    try:
        return await service.give_back_case(session, request, user, case_id)
    except service.CaseNotFoundError:
        raise NOT_FOUND from None
    except service.CaseAlreadyResolvedError:
        raise RESOLVED from None
    except service.CaseExpiredError:
        raise EXPIRED from None
    except service.CaseNotYoursError:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "You don't have this case any more."
        ) from None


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
    settings: SettingsDep,
) -> CaseDetail:
    """Anyone can add one, also after the case is resolved."""
    try:
        return await service.add_note(
            session, request, user, case_id, body.body, hours=settings.case_take_hours
        )
    except service.CaseNotFoundError:
        raise NOT_FOUND from None


def _taken(error: service.CaseTakenError) -> HTTPException:
    return HTTPException(
        status.HTTP_409_CONFLICT,
        f"{error.holder} has taken this customer's cases. To work on them, take them over first.",
    )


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
        raise RESOLVED from None
    except service.CaseExpiredError:
        raise EXPIRED from None
    except service.CaseTakenError as error:
        raise _taken(error) from None
    except PaymentsStoppedError:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This customer's payments are stopped. Reject this one, or allow payments again first.",
        ) from None
