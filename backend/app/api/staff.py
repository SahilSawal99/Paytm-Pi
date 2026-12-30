from collections.abc import Sequence
from uuid import UUID

from fastapi import APIRouter, Request, Response, status

from app.api.dependencies import CurrentAdmin, SessionDep, SessionId
from app.api.refusals import ADMIN_CHANGES, Refusals, explained, keep_out_of_caches
from app.models import User
from app.schemas.staff import RoleUpdate, StaffCreate, StaffMember, TemporaryPassword
from app.services import staff as service
from app.services.auth import SignInBusyError

router = APIRouter(prefix="/staff", tags=["staff"])

REFUSALS: Refusals = {
    **ADMIN_CHANGES,
    service.PersonNotFoundError: (404, "This person isn't on the staff."),
    service.EmailTakenError: (
        409,
        "This email is on the list already. If the person is disabled, enable them instead.",
    ),
    service.OwnAccountError: (403, "You can't change your own account here. Ask another admin."),
    service.PersonDisabledError: (
        409,
        "This person is disabled. Enable them instead, which gives them a new password.",
    ),
    service.PersonEnabledError: (409, "Someone else has enabled this person already."),
    SignInBusyError: (429, "Someone is signing in with this email right now. Please try again."),
}


@router.get("", response_model=list[StaffMember])
async def list_staff(admin: CurrentAdmin, session: SessionDep) -> Sequence[User]:
    return await service.list_staff(session)


@router.post("", status_code=status.HTTP_201_CREATED)
async def add_person(
    body: StaffCreate,
    request: Request,
    response: Response,
    admin: CurrentAdmin,
    session_id: SessionId,
    session: SessionDep,
) -> TemporaryPassword:
    keep_out_of_caches(response)
    with explained(REFUSALS):
        return await service.add_person(session, request, session_id, body.email, body.role)


@router.patch("/{person_id}/role", response_model=StaffMember)
async def change_role(
    person_id: UUID,
    body: RoleUpdate,
    request: Request,
    admin: CurrentAdmin,
    session_id: SessionId,
    session: SessionDep,
) -> User:
    with explained(REFUSALS):
        return await service.change_role(session, request, session_id, person_id, body.role)


@router.post("/{person_id}/password")
async def reset_password(
    person_id: UUID,
    request: Request,
    response: Response,
    admin: CurrentAdmin,
    session_id: SessionId,
    session: SessionDep,
) -> TemporaryPassword:
    """A temporary one replaces theirs, and they are signed out everywhere."""
    keep_out_of_caches(response)
    with explained(REFUSALS):
        return await service.reset_password(session, request, session_id, person_id)


@router.post("/{person_id}/disable", response_model=StaffMember)
async def disable(
    person_id: UUID,
    request: Request,
    admin: CurrentAdmin,
    session_id: SessionId,
    session: SessionDep,
) -> User:
    with explained(REFUSALS):
        return await service.disable(session, request, session_id, person_id)


@router.post("/{person_id}/enable")
async def enable(
    person_id: UUID,
    request: Request,
    response: Response,
    admin: CurrentAdmin,
    session_id: SessionId,
    session: SessionDep,
) -> TemporaryPassword:
    keep_out_of_caches(response)
    with explained(REFUSALS):
        return await service.enable(session, request, session_id, person_id)
