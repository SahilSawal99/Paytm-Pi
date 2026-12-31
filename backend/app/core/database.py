import time
from collections.abc import AsyncIterator
from typing import Any

from fastapi import Request
from sqlalchemy import URL, event
from sqlalchemy.exc import InvalidatePoolError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

# After this long without use, a connection is tried out first. The network may have dropped it
# without either side noticing.
IDLE_SECONDS = 5


def create_engine(url: URL, program: str = "riskshield") -> AsyncEngine:
    engine = create_async_engine(
        url,
        # All of these stay open once used. Opening one takes longer than deciding a payment, so
        # there are no extra ones that open and close when it is busy.
        pool_size=20,
        max_overflow=0,
        connect_args={
            "timeout": 5,
            "server_settings": {"timezone": "UTC", "application_name": program},
        },
    )
    event.listen(engine.sync_engine, "checkin", _note_time)
    event.listen(engine.sync_engine, "checkout", _replace_if_broken)
    return engine


def _note_time(dbapi_connection: Any, record: Any) -> None:
    record.info["used_at"] = time.monotonic()


def _replace_if_broken(dbapi_connection: Any, record: Any, proxy: Any) -> None:
    """Like SQLAlchemy's pool_pre_ping, but that tries out every connection every time, which takes
    three trips to the database for each payment. When PostgreSQL stops, it closes its connections,
    and noticing that takes no trip at all.
    """
    if dbapi_connection.driver_connection.is_closed():
        raise InvalidatePoolError
    used_at = record.info.get("used_at")  # empty for one that was just opened
    if used_at is not None and time.monotonic() - used_at > IDLE_SECONDS:
        try:
            dbapi_connection.ping()
        except Exception as error:
            raise InvalidatePoolError from error


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with AsyncSession(request.app.state.engine, expire_on_commit=False) as session:
        yield session
