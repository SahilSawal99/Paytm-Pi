from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

QUERY_CANCELED = "57014"


class TooSlowError(Exception):
    """A query was stopped, so that it doesn't slow down payment decisions for long."""


@asynccontextmanager
async def time_limit(session: AsyncSession, milliseconds: int) -> AsyncIterator[None]:
    """Stop any query that takes longer, for the rest of this transaction."""
    await session.execute(text(f"SET LOCAL statement_timeout = {milliseconds}"))
    try:
        yield
    except DBAPIError as error:
        if getattr(error.orig, "sqlstate", None) == QUERY_CANCELED:
            raise TooSlowError from None
        raise
