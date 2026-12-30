"""Changing who can get in, which only admins may do: the staff and the API keys."""

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User
from app.models.enums import Role
from app.services.auth import SessionEndedError, find_signed_in, lock_email

# Different from the locks on emails, which are made with 0.
LOCK = select(func.pg_advisory_xact_lock(func.hashtextextended("admins", 1)))


class NoLongerAdminError(Exception):
    pass


async def begin_change(session: AsyncSession, session_id: UUID, email: str | None = None) -> User:
    """Returns the admin, after waiting for whatever other admins are changing.

    Two of them could otherwise disable each other at the same moment, which leaves nobody. Give
    the email of the person to change, to wait for their attempts to sign in too.
    """
    # Audit entries carry the time their transaction started. A new one puts them in order.
    await session.rollback()
    if email:
        await lock_email(session, email)  # first, because it may roll back
    await session.execute(LOCK)
    admin = await find_signed_in(session, session_id)
    if admin is None:
        raise SessionEndedError
    if admin.role != Role.ADMIN:
        raise NoLongerAdminError
    return admin
