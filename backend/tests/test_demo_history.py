"""The made-up payments that the demo customers made in the past."""

import math
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog, Case, CustomerDevice, Decision, Event, Transfer
from app.seed import (
    DEMO_CUSTOMERS,
    DEMO_PAYMENTS,
    seed_api_key,
    seed_demo_customers,
    seed_demo_history,
)

ALL = DEMO_CUSTOMERS * DEMO_PAYMENTS
REFS = [f"cust_{number:04}" for number in range(1, DEMO_CUSTOMERS + 1)]


@pytest.fixture
async def customers(session: AsyncSession) -> AsyncIterator[AsyncSession]:
    """The demo customers, before they have paid anyone. Undone after the test."""
    await seed_api_key(session, SecretStr("k" * 32))
    await seed_demo_customers(session)
    await session.execute(delete(Transfer).where(Transfer.payer_ref.in_(REFS)))
    yield session


async def payments_by(session: AsyncSession) -> dict[str, int]:
    """How many each demo customer made."""
    rows = await session.execute(
        select(Transfer.payer_ref, func.count())
        .where(Transfer.payer_ref.in_(REFS))
        .group_by(Transfer.payer_ref)
    )
    return {payer: number for payer, number in rows}


async def count(session: AsyncSession, model: Any) -> int:
    return await session.scalar(select(func.count()).select_from(model)) or 0


async def test_every_demo_customer_gets_a_history_once(customers: AsyncSession) -> None:
    cases, audits = await count(customers, Case), await count(customers, AuditLog)
    assert await seed_demo_history(customers) is True
    assert await payments_by(customers) == dict.fromkeys(REFS, DEMO_PAYMENTS)
    assert await seed_demo_history(customers) is False
    assert await payments_by(customers) == dict.fromkeys(REFS, DEMO_PAYMENTS)
    # Nothing for staff to do, and nobody did anything.
    assert (await count(customers, Case), await count(customers, AuditLog)) == (cases, audits)


async def test_the_history_fits_the_customers(customers: AsyncSession) -> None:
    now = datetime.now(UTC)
    await seed_demo_history(customers)
    rows = (
        await customers.execute(
            select(Event, Decision, Transfer, CustomerDevice.first_seen_at)
            .join(Decision, Decision.event_id == Event.id)
            .join(Transfer, Transfer.decision_id == Decision.id)
            .join(
                CustomerDevice,
                (CustomerDevice.customer_id == Event.customer_id)
                & (CustomerDevice.device_id == Event.device_id),
            )
            .where(Transfer.payer_ref.in_(REFS))
        )
    ).all()
    assert len(rows) == ALL
    for event, decision, transfer, first_seen in rows:
        # Never from before the customer had the device, nor from the past day.
        assert first_seen < event.received_at < now - timedelta(days=2)
        assert event.occurred_at == event.received_at == decision.created_at == transfer.moved_at
        assert event.amount_paise == transfer.amount_paise
        assert event.payee_ref == transfer.payee_ref
        assert (decision.outcome, decision.reasons, decision.facts) == ("allow", [], {})
        assert decision.latency_ms is None


async def test_only_customers_who_need_it_get_more(customers: AsyncSession) -> None:
    await seed_demo_history(customers)
    # Two months pass for one customer, but not for the others.
    await customers.execute(
        update(Transfer)
        .where(Transfer.payer_ref == "cust_0042")
        .values(moved_at=Transfer.moved_at - timedelta(days=50))
    )
    # Another made only four payments, all by themselves.
    few = select(Transfer.decision_id).where(Transfer.payer_ref == "cust_0007").limit(4)
    await customers.execute(
        delete(Transfer).where(Transfer.payer_ref == "cust_0007", Transfer.decision_id.not_in(few))
    )
    assert await seed_demo_history(customers) is True
    assert await payments_by(customers) == dict.fromkeys(REFS, DEMO_PAYMENTS) | {
        "cust_0042": 2 * DEMO_PAYMENTS,
        "cust_0007": 4 + DEMO_PAYMENTS,
    }
    assert await seed_demo_history(customers) is False


@pytest.mark.usefixtures("demo_customers")
async def test_made_up_payments_on_the_pages(app: FastAPI, analyst: AsyncClient) -> None:
    """They have no decision time, no facts and no reasons, and no page fails because of that."""
    async with AsyncSession(app.state.engine) as session:
        first = (
            await session.scalars(
                select(Transfer)
                .where(Transfer.payer_ref == "cust_0005")
                .order_by(Transfer.moved_at)
                .limit(1)
            )
        ).one()
    page = await analyst.get(f"/api/transactions/{first.decision_id}")
    assert page.status_code == 200
    found = page.json()
    assert (found["latency_ms"], found["facts"], found["reasons"]) == (None, [], [])
    assert found["amount_paise"] == first.amount_paise

    # Newest first, and other tests add payments, so it is at the end of the last page.
    listed = (await analyst.get("/api/transactions?customer=cust_0005")).json()
    pages = math.ceil(listed["total"] / listed["page_size"])
    last = (await analyst.get(f"/api/transactions?customer=cust_0005&page={pages}")).json()
    assert last["items"][-1]["decision_id"] == str(first.decision_id)
    times = await analyst.get("/api/results?range=7d")
    assert times.status_code == 200
    assert times.json()["genuine"]["payments"] > 0
