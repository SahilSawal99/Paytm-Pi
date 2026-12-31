import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import Request
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import verify_password
from app.models import AuditLog, StaffSession, User
from app.services import audit

LOGIN_SUCCEEDED = "login.succeeded"
LOGIN_FAILED = "login.failed"
# Not passwords, but what happened to them.
PASSWORD_CHANGED = "password.changed"  # noqa: S105
PASSWORD_REFUSED = "password.refused"  # noqa: S105  # the current one was wrong when changing it
PASSWORD_RESET = "password.reset"  # noqa: S105
# Both come with a temporary password.
STAFF_ADDED = "staff.added"
STAFF_ENABLED = "staff.enabled"

ROLE_CHANGED = "staff.role_changed"

# Guesses. Anything else here ends a row of them.
FAILURES = {LOGIN_FAILED, PASSWORD_REFUSED}
ATTEMPTS = {
    *FAILURES,
    LOGIN_SUCCEEDED,
    PASSWORD_CHANGED,
    PASSWORD_RESET,
    STAFF_ADDED,
    STAFF_ENABLED,
}

MAX_FAILURES = 5
FAILURE_WINDOW = timedelta(minutes=15)

LOCK_TRIES = 20
LOCK_WAIT_SECONDS = 0.1


class TooManyAttemptsError(Exception):
    pass


class SignInBusyError(Exception):
    """Other sign-ins for this email are taking too long to finish."""


class InvalidCredentialsError(Exception):
    pass


class PasswordExpiredError(Exception):
    """It was the right one, but temporary, and wasn't replaced in time."""


class SessionEndedError(Exception):
    """They signed out, were disabled or got a new password in the meantime."""


async def sign_in(session: AsyncSession, request: Request, email: str, password: str) -> User:
    """Check a password, recording the attempt. The caller must commit either way."""
    await lock_email(session, email)
    await check_attempts(session, email)

    user = await session.scalar(select(User).where(User.email == email))
    matches = await verify_password(password, user.password_hash if user else None)
    if user is None or not matches or not user.is_active or user.password_expired:
        audit.record(
            session,
            request,
            LOGIN_FAILED,
            target_type="user" if user else None,
            target_id=user.id if user else None,
            details={"email": email},
        )
        # Said only to someone who knows it.
        if user and matches and user.is_active:
            raise PasswordExpiredError
        raise InvalidCredentialsError

    audit.record(
        session,
        request,
        LOGIN_SUCCEEDED,
        actor_id=user.id,
        target_type="user",
        target_id=user.id,
        details={"email": email},
    )
    return user


async def start_session(session: AsyncSession, user: User, lifetime: timedelta) -> StaffSession:
    now = datetime.now(UTC)
    # Nothing else removes sessions that ran out without a sign-out.
    await session.execute(
        delete(StaffSession).where(StaffSession.user_id == user.id, StaffSession.expires_at < now)
    )
    started = StaffSession(user_id=user.id, expires_at=now + lifetime)
    session.add(started)
    await session.flush()
    return started


async def find_signed_in(session: AsyncSession, session_id: UUID) -> User | None:
    """Nobody if the session has ended, or if they were disabled."""
    signed_in: User | None = await session.scalar(
        select(User)
        .join(StaffSession, StaffSession.user_id == User.id)
        .where(StaffSession.id == session_id, User.is_active)
    )
    return signed_in


async def end_sessions(session: AsyncSession, user_id: UUID) -> None:
    await session.execute(delete(StaffSession).where(StaffSession.user_id == user_id))


async def sign_out(session: AsyncSession, request: Request, user: User, session_id: UUID) -> None:
    """End this session, so its cookie stops working even if someone copied it."""
    await session.execute(delete(StaffSession).where(StaffSession.id == session_id))
    audit.record(
        session, request, "logout", actor_id=user.id, target_type="user", target_id=user.id
    )


async def lock_email(session: AsyncSession, email: str) -> None:
    """One attempt per email at a time, or parallel guesses could slip past the count.

    May roll the session back, so call it before anything else.
    """
    lock = select(func.pg_try_advisory_xact_lock(func.hashtextextended(email, 0)))
    for _ in range(LOCK_TRIES):
        if await session.scalar(lock):
            return
        # Give the connection back while waiting, so a flood of sign-ins can't use them all.
        await session.rollback()
        await asyncio.sleep(LOCK_WAIT_SECONDS)
    raise SignInBusyError


async def check_attempts(session: AsyncSession, email: str) -> None:
    """Refuse after repeated failures. Unknown emails count too, so nothing reveals who exists.

    The audit log is the counter, so the limit also holds when Redis is down.
    """
    recent = await session.scalars(
        select(AuditLog.action)
        .where(
            AuditLog.action.in_(ATTEMPTS),
            AuditLog.details["email"].astext == email,
            AuditLog.created_at > func.now() - FAILURE_WINDOW,
        )
        .order_by(AuditLog.created_at.desc())
        .limit(MAX_FAILURES)
    )
    actions = recent.all()
    if len(actions) == MAX_FAILURES and FAILURES.issuperset(actions):
        raise TooManyAttemptsError
