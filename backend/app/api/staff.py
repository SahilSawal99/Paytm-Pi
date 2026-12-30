from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response, status

from app.api.dependencies import CurrentAdmin, SessionDep, SessionId
from app.models import User
from app.schemas.staff import RoleUpdate, StaffCreate, StaffMember, TemporaryPassword
from app.services import staff as service
from app.services.auth import SessionEndedError, SignInBusyError

router = APIRouter(prefix="/staff", tags=["staff"])

REFUSALS: dict[type[Exception], tuple[int, str]] = {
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
    service.NoLongerAdminError: (403, "Only an admin can do this."),
    SessionEndedError: (401, "Please sign in."),
    SignInBusyError: (429, "Someone is signing in with this email right now. Please try again."),
}


@contextmanager
def explained() -> Iterator[None]:
    try:
        yield
    except tuple(REFUSALS) as error:
        code, detail = REFUSALS[type(error)]
        headers = {"Retry-After": "1"} if code == status.HTTP_429_TOO_MANY_REQUESTS else None
        raise HTTPException(code, detail, headers=headers) from None


def keep_out_of_caches(response: Response) -> None:
    """For answers with a password in them."""
    response.headers["Cache-Control"] = "no-store"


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
    with explained():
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
    with explained():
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
    with explained():
        return await service.reset_password(session, request, session_id, person_id)


@router.post("/{person_id}/disable", response_model=StaffMember)
async def disable(
    person_id: UUID,
    request: Request,
    admin: CurrentAdmin,
    session_id: SessionId,
    session: SessionDep,
) -> User:
    with explained():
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
    with explained():
        return await service.enable(session, request, session_id, person_id)
