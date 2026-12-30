"""Choosing a new password, and temporary ones for people who don't have one that works."""

import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import Request
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password, verify_password
from app.models import StaffSession, User
from app.schemas.staff import TemporaryPassword
from app.services import audit
from app.services.auth import (
    PASSWORD_CHANGED,
    PASSWORD_REFUSED,
    PASSWORD_RESET,
    InvalidCredentialsError,
    SessionEndedError,
    check_attempts,
    end_sessions,
    find_signed_in,
    lock_email,
)

MIN_LENGTH = 12
TEMPORARY_FOR = timedelta(days=3)
# Without letters and digits that look alike, because people read these out and type them over.
LETTERS = "abcdefghjkmnpqrstuvwxyz23456789"


class UnsuitablePasswordError(Exception):
    """The message says why, and is fit to show."""


def check_new_password(new: str, current: str, email: str) -> None:
    if len(new) < MIN_LENGTH:
        raise UnsuitablePasswordError(f"Use at least {MIN_LENGTH} characters.")
    if new.strip().lower() == email:
        raise UnsuitablePasswordError("Your password can't be your email.")
    if new == current:
        raise UnsuitablePasswordError("Choose a password that differs from your current one.")


async def change_password(
    session: AsyncSession, request: Request, user: User, session_id: UUID, current: str, new: str
) -> None:
    """Their own, by someone who is signed in. The caller must commit, also after a wrong one."""
    user_id, email = user.id, user.email
    check_new_password(new, current, email)

    # Audit entries carry the time their transaction started. A new one puts them in order.
    await session.rollback()
    await lock_email(session, email)
    await check_attempts(session, email)
    # They may have been signed out or disabled while waiting.
    still_there = await find_signed_in(session, session_id)
    if still_there is None:
        raise SessionEndedError

    correct = await verify_password(current, still_there.password_hash)
    audit.record(
        session,
        request,
        PASSWORD_CHANGED if correct else PASSWORD_REFUSED,
        actor_id=user_id,
        target_type="user",
        target_id=user_id,
        details={"email": email},
    )
    if not correct:
        raise InvalidCredentialsError
    still_there.password_hash = await hash_password(new)
    still_there.password_expires_at = None
    # Whoever knew the old one may be signed in somewhere.
    await session.execute(
        delete(StaffSession).where(StaffSession.user_id == user_id, StaffSession.id != session_id)
    )


def temporary_password() -> str:
    """Such as k7mq-x2rf-9ntb-hw4c. There are about 10 to the power of 23."""
    return "-".join("".join(secrets.choice(LETTERS) for _ in range(4)) for _ in range(4))


async def set_temporary_password(user: User) -> TemporaryPassword:
    """Returned here and never again, because only its hash is stored."""
    password, expires_at = temporary_password(), datetime.now(UTC) + TEMPORARY_FOR
    user.password_hash = await hash_password(password)
    user.password_expires_at = expires_at
    return TemporaryPassword(email=user.email, password=password, expires_at=expires_at)


async def give_temporary_password(
    session: AsyncSession, request: Request | None, user: User, *, actor_id: UUID | None = None
) -> TemporaryPassword:
    """In place of their password. The caller must hold the lock on the email, and commit.

    Ends everyone's access that used the old password, and also a block after wrong guesses.
    """
    given = await set_temporary_password(user)
    await end_sessions(session, user.id)
    audit.record(
        session,
        request,
        PASSWORD_RESET,
        actor_id=actor_id,
        target_type="user",
        target_id=user.id,
        details={"email": user.email},
    )
    return given
