import asyncio
from datetime import timedelta

from fastapi import Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import verify_password
from app.models import AuditLog, User
from app.services import audit

LOGIN_SUCCEEDED = "login.succeeded"
LOGIN_FAILED = "login.failed"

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


async def sign_in(session: AsyncSession, request: Request, email: str, password: str) -> User:
    """Check a password, recording the attempt. The caller must commit either way."""
    await _lock_email(session, email)
    await _check_attempts(session, email)

    user = await session.scalar(select(User).where(User.email == email))
    matches = await verify_password(password, user.password_hash if user else None)
    if user is None or not matches or not user.is_active:
        audit.record(
            session,
            request,
            LOGIN_FAILED,
            target_type="user" if user else None,
            target_id=user.id if user else None,
            details={"email": email},
        )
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


async def _lock_email(session: AsyncSession, email: str) -> None:
    """One attempt per email at a time, or parallel guesses could slip past the count."""
    lock = select(func.pg_try_advisory_xact_lock(func.hashtextextended(email, 0)))
    for _ in range(LOCK_TRIES):
        if await session.scalar(lock):
            return
        # Give the connection back while waiting, so a flood of sign-ins can't use them all.
        await session.rollback()
        await asyncio.sleep(LOCK_WAIT_SECONDS)
    raise SignInBusyError


async def _check_attempts(session: AsyncSession, email: str) -> None:
    """Refuse after repeated failures. Unknown emails count too, so nothing reveals who exists.

    The audit log is the counter, so the limit also holds when Redis is down.
    """
    recent = await session.scalars(
        select(AuditLog.action)
        .where(
            AuditLog.action.in_([LOGIN_SUCCEEDED, LOGIN_FAILED]),
            AuditLog.details["email"].astext == email,
            AuditLog.created_at > func.now() - FAILURE_WINDOW,
        )
        .order_by(AuditLog.created_at.desc())
        .limit(MAX_FAILURES)
    )
    actions = recent.all()
    if len(actions) == MAX_FAILURES and set(actions) == {LOGIN_FAILED}:
        raise TooManyAttemptsError
