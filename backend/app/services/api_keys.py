"""The keys that client systems use. A client keeps its row here when its key is replaced, because
it may report only on its own payments.
"""

import secrets
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from fastapi import Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_api_key
from app.models import ApiKey, Event, User
from app.schemas.api_keys import NewApiKey, OldKeyStops
from app.services import audit
from app.services.admins import begin_change
from app.services.time_limit import time_limit

TIME_TO_SWITCH = timedelta(hours=24)

# Looking further back would take long for a key that is hardly used.
LAST_EVENT_WITHIN = timedelta(days=30)
TIME_LIMIT_MS = 2_000


class KeyNotFoundError(Exception):
    pass


class KeyNameTakenError(Exception):
    pass


class KeyReplacedError(Exception):
    """Someone else was first. Going on would end the key that they are handing out."""


class KeyOffError(Exception):
    pass


class KeyOnError(Exception):
    pass


async def list_keys(session: AsyncSession) -> Sequence[ApiKey]:
    """Those that work come first."""
    query = select(ApiKey).order_by(ApiKey.is_active.desc(), ApiKey.name)
    return (await session.scalars(query)).all()


async def last_events(session: AsyncSession) -> dict[UUID, datetime | None]:
    """When each key last sent an event, if that was in the past 30 days."""
    latest = (
        select(Event.received_at)
        .where(Event.api_key_id == ApiKey.id, Event.received_at > func.now() - LAST_EVENT_WITHIN)
        .order_by(Event.received_at.desc())
        .limit(1)
        .scalar_subquery()
    )
    async with time_limit(session, TIME_LIMIT_MS):
        rows = await session.execute(select(ApiKey.id, latest))
    return {key_id: at for key_id, at in rows}


async def add_key(
    session: AsyncSession, request: Request, session_id: UUID, name: str
) -> NewApiKey:
    admin = await begin_change(session, session_id)
    # Names that differ only in capitals would be mixed up.
    if await session.scalar(select(ApiKey.id).where(func.lower(ApiKey.name) == func.lower(name))):
        raise KeyNameTakenError
    key = ApiKey(name=name)
    new = _set_new_key(key)
    session.add(key)
    await session.flush()
    _record(session, request, "key.added", admin, key)
    await session.commit()
    return new


async def replace_key(
    session: AsyncSession,
    request: Request,
    session_id: UUID,
    key_id: UUID,
    version: str,
    old_key_stops: OldKeyStops,
) -> NewApiKey:
    admin, key = await _begin_with(session, session_id, key_id)
    if not key.is_active:
        raise KeyOffError
    if key.version != version:
        raise KeyReplacedError
    keep = old_key_stops == OldKeyStops.IN_24_HOURS
    new = _set_new_key(key, old_works_until=datetime.now(UTC) + TIME_TO_SWITCH if keep else None)
    until = new.old_key_works_until
    _record(
        session,
        request,
        "key.replaced",
        admin,
        key,
        old_key_works_until=until.isoformat() if until else None,
    )
    await session.commit()
    return new


async def switch_off(
    session: AsyncSession, request: Request, session_id: UUID, key_id: UUID
) -> ApiKey:
    admin, key = await _begin_with(session, session_id, key_id)
    if key.is_active:
        key.is_active = False
        _record(session, request, "key.disabled", admin, key)
        await session.commit()
    return key


async def switch_on(
    session: AsyncSession, request: Request, session_id: UUID, key_id: UUID
) -> NewApiKey:
    """With a new key, because the old one may be why it was switched off."""
    admin, key = await _begin_with(session, session_id, key_id)
    if key.is_active:
        raise KeyOnError
    key.is_active = True
    new = _set_new_key(key)
    _record(session, request, "key.enabled", admin, key)
    await session.commit()
    return new


def _set_new_key(key: ApiKey, old_works_until: datetime | None = None) -> NewApiKey:
    """Returned here and never again, because only its hash is stored."""
    new = f"rsk_{secrets.token_hex(24)}"
    key.old_key_hash = key.key_hash if old_works_until else None
    key.old_key_until = old_works_until
    key.key_hash = hash_api_key(new)
    return NewApiKey(name=key.name, key=new, old_key_works_until=old_works_until)


async def _begin_with(session: AsyncSession, session_id: UUID, key_id: UUID) -> tuple[User, ApiKey]:
    """The admin, and the key to change."""
    admin = await begin_change(session, session_id)
    key = await session.get(ApiKey, key_id)
    if key is None:
        raise KeyNotFoundError
    return admin, key


def _record(
    session: AsyncSession, request: Request, action: str, admin: User, key: ApiKey, **details: Any
) -> None:
    audit.record(
        session,
        request,
        action,
        actor_id=admin.id,
        target_type="api_key",
        target_id=key.id,
        details={"name": key.name, **details},
    )
