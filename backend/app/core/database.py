from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy import URL
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine


def create_engine(url: URL) -> AsyncEngine:
    return create_async_engine(
        url,
        # All of these stay open once used. Opening one takes longer than deciding a payment, so
        # there are no extra ones that open and close when it is busy.
        pool_size=20,
        max_overflow=0,
        pool_pre_ping=True,
        connect_args={"timeout": 5, "server_settings": {"timezone": "UTC"}},
    )


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with AsyncSession(request.app.state.engine, expire_on_commit=False) as session:
        yield session
