"""Who can sign in, and as what. People are disabled and never deleted, so the audit log, cases and
reviews keep saying who did what.
"""

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from fastapi import Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User
from app.models.enums import Role
from app.schemas.staff import TemporaryPassword
from app.services import audit
from app.services.auth import (
    STAFF_ADDED,
    STAFF_ENABLED,
    SessionEndedError,
    end_sessions,
    find_signed_in,
    lock_email,
)
from app.services.passwords import give_temporary_password, set_temporary_password

# Different from the locks on emails, which are made with 0.
STAFF_LOCK = select(func.pg_advisory_xact_lock(func.hashtextextended("staff", 1)))


class PersonNotFoundError(Exception):
    pass


class EmailTakenError(Exception):
    pass


class OwnAccountError(Exception):
    """So there is always an admin left, and nobody locks themselves out."""


class NoLongerAdminError(Exception):
    pass


class PersonDisabledError(Exception):
    pass


class PersonEnabledError(Exception):
    pass


async def list_staff(session: AsyncSession) -> Sequence[User]:
    """People who can sign in come first."""
    return (await session.scalars(select(User).order_by(User.is_active.desc(), User.email))).all()


async def add_person(
    session: AsyncSession, request: Request, session_id: UUID, email: str, role: Role
) -> TemporaryPassword:
    admin = await _begin(session, session_id, email)
    if await session.scalar(select(User.id).where(User.email == email)):
        raise EmailTakenError
    person = User(email=email, role=role)
    given = await set_temporary_password(person)
    session.add(person)
    await session.flush()
    _record(session, request, STAFF_ADDED, admin, person, role=role)
    await session.commit()
    return given


async def change_role(
    session: AsyncSession, request: Request, session_id: UUID, person_id: UUID, role: Role
) -> User:
    admin, person = await _begin_with(session, session_id, person_id)
    if person.role != role:
        changed = {"before": person.role, "after": role}
        person.role = role
        _record(session, request, "staff.role_changed", admin, person, **changed)
        await session.commit()
    return person


async def reset_password(
    session: AsyncSession, request: Request, session_id: UUID, person_id: UUID
) -> TemporaryPassword:
    admin, person = await _begin_with(session, session_id, person_id)
    if not person.is_active:
        raise PersonDisabledError
    given = await give_temporary_password(session, request, person, actor_id=admin.id)
    await session.commit()
    return given


async def disable(
    session: AsyncSession, request: Request, session_id: UUID, person_id: UUID
) -> User:
    admin, person = await _begin_with(session, session_id, person_id)
    if person.is_active:
        person.is_active = False
        # Or these would work again if the person is enabled before they run out.
        await end_sessions(session, person.id)
        _record(session, request, "staff.disabled", admin, person)
        await session.commit()
    return person


async def enable(
    session: AsyncSession, request: Request, session_id: UUID, person_id: UUID
) -> TemporaryPassword:
    """With a temporary password, because the old one may be why they were disabled."""
    admin, person = await _begin_with(session, session_id, person_id)
    if person.is_active:
        # Another admin was first. A second password would end the one they gave out.
        raise PersonEnabledError
    person.is_active = True
    given = await set_temporary_password(person)
    await end_sessions(session, person.id)
    _record(session, request, STAFF_ENABLED, admin, person, role=person.role)
    await session.commit()
    return given


async def _begin(session: AsyncSession, session_id: UUID, email: str) -> User:
    """Returns the admin, after waiting for whatever else is changing the staff.

    Two admins could otherwise disable each other at the same moment, which leaves nobody.
    """
    # Audit entries carry the time their transaction started. A new one puts them in order.
    await session.rollback()
    await lock_email(session, email)  # first, because it may roll back
    await session.execute(STAFF_LOCK)
    admin = await find_signed_in(session, session_id)
    if admin is None:
        raise SessionEndedError
    if admin.role != Role.ADMIN:
        raise NoLongerAdminError
    return admin


async def _begin_with(
    session: AsyncSession, session_id: UUID, person_id: UUID
) -> tuple[User, User]:
    """The admin, and the person to change."""
    email = await session.scalar(select(User.email).where(User.id == person_id))
    if email is None:
        raise PersonNotFoundError
    admin = await _begin(session, session_id, email)
    if admin.id == person_id:
        raise OwnAccountError
    return admin, await session.get_one(User, person_id)


def _record(
    session: AsyncSession, request: Request, action: str, admin: User, person: User, **details: Any
) -> None:
    audit.record(
        session,
        request,
        action,
        actor_id=admin.id,
        target_type="user",
        target_id=person.id,
        details={"email": person.email, **details},
    )
