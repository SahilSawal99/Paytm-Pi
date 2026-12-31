"""Connections that PostgreSQL closed are replaced, and a payment takes few trips to it."""

from collections.abc import Callable
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import event, text
from sqlalchemy.dialects.postgresql.asyncpg import AsyncAdapt_asyncpg_connection
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core import database
from app.rules.counters import COUNTING_SINCE_KEY
from tests.test_accounts import new_account, pay

pytestmark = pytest.mark.usefixtures("seeded")


async def process_id(app: FastAPI) -> int:
    """Which connection is next in line, as PostgreSQL calls it."""
    async with app.state.engine.connect() as connection:
        return int(await connection.scalar(text("SELECT pg_backend_pid()")))


@pytest.fixture
def pings(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Every connection that is tried out from now on."""
    tried: list[Any] = []
    ping: Callable[[Any], None] = AsyncAdapt_asyncpg_connection.ping

    def note(connection: Any) -> None:
        tried.append(connection)
        ping(connection)

    monkeypatch.setattr(AsyncAdapt_asyncpg_connection, "ping", note)
    return tried


async def test_payments_go_on_after_postgres_closed_the_connections(
    app: FastAPI, client: AsyncClient, engine: AsyncEngine
) -> None:
    before = await process_id(app)
    async with engine.connect() as connection:
        await connection.execute(
            text("SELECT pg_terminate_backend(:id, 5000)"), {"id": before}
        )  # waits until it has ended
    await pay(client, new_account(), "payee_1")
    assert await process_id(app) != before


async def test_only_a_connection_that_was_idle_is_tried_out(
    app: FastAPI, pings: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    first = await process_id(app)
    assert await process_id(app) == first
    assert pings == []
    monkeypatch.setattr(database, "IDLE_SECONDS", 0)
    assert await process_id(app) == first
    assert len(pings) == 1


async def test_an_idle_connection_that_does_not_work_is_replaced(
    app: FastAPI, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = await process_id(app)

    def fail(connection: Any) -> None:
        raise ConnectionError

    monkeypatch.setattr(AsyncAdapt_asyncpg_connection, "ping", fail)
    monkeypatch.setattr(database, "IDLE_SECONDS", 0)
    await pay(client, new_account(), "payee_1")
    monkeypatch.undo()
    assert await process_id(app) != before


async def test_a_payment_takes_four_questions(app: FastAPI, client: AsyncClient) -> None:
    """The API key, saving the event, everything the rules need, and saving the decision. Each one
    more would make every payment slower."""
    # A Redis that only just started can't answer for the last 24 hours, so PostgreSQL is asked too.
    await app.state.redis.set(COUNTING_SINCE_KEY, 0)
    asked: list[str] = []

    def note(connection: Any, cursor: Any, statement: str, *rest: Any) -> None:
        asked.append(statement)

    event.listen(app.state.engine.sync_engine, "before_cursor_execute", note)
    await pay(client, f"cust_{uuid4()}", "payee_1")
    assert len(asked) == 4, asked
