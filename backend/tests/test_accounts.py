"""What the accounts behind a payment look like: money in, money out, staff verdicts."""

from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AccountReview, Case, Customer, CustomerDevice, Decision, Transfer, User
from app.services.accounts import percent
from tests.conftest import API_KEY
from tests.test_dashboard_api import HELD_AMOUNT, send

pytestmark = pytest.mark.usefixtures("seeded")


def new_account() -> str:
    return f"cust_{uuid4()}"


@pytest.fixture
def account() -> str:
    return new_account()


async def pay(client: AsyncClient, payer: str, payee: str, amount: int = 10_000) -> str:
    return await send(client, payer, amount_paise=amount, payee_id=payee)


async def facts(app: FastAPI, decision_id: str) -> dict[str, Any]:
    async with AsyncSession(app.state.engine) as session:
        return (await session.get_one(Decision, decision_id)).facts


async def money_in(app: FastAPI, client: AsyncClient, account: str) -> tuple[int, int]:
    """Senders and paise received, as the account's next payment sees them."""
    found = await facts(app, await pay(client, account, new_account(), 1))
    return found["senders_24h"], found["received_24h_paise"]


async def transfers(app: FastAPI, account: str) -> list[Transfer]:
    query = select(Transfer).where(
        or_(Transfer.payer_ref == account, Transfer.payee_ref == account)
    )
    async with AsyncSession(app.state.engine) as session:
        return list(await session.scalars(query))


async def judge(app: FastAPI, account: str, verdict: str, **values: Any) -> None:
    async with AsyncSession(app.state.engine) as session, session.begin():
        reviewer = User(email=f"{uuid4()}@example.com", password_hash="x", role="analyst")  # noqa: S106
        session.add(reviewer)
        await session.flush()
        if verdict == "cleared":
            values = {"expires_at": func.now() + timedelta(days=30), **values}
        session.add(
            AccountReview(
                account_ref=account, verdict=verdict, note="n", reviewed_by=reviewer.id, **values
            )
        )


async def test_money_in_and_out_is_measured(
    app: FastAPI, client: AsyncClient, account: str
) -> None:
    regular = new_account()
    await pay(client, regular, account)
    await pay(client, regular, account)
    await pay(client, new_account(), account)

    first = await facts(app, await pay(client, account, "payee_1", 23_999))
    assert first["senders_24h"] == 2  # people, not payments
    assert first["received_24h_paise"] == 30_000
    assert first["passed_on_percent_24h"] == 79.9  # this payment counts, rounded down
    second = await facts(app, await pay(client, account, "payee_1", 1))
    assert second["passed_on_percent_24h"] == 80


async def test_sending_without_receiving_passes_nothing_on(
    app: FastAPI, client: AsyncClient, account: str
) -> None:
    await pay(client, account, "payee_1")
    found = await facts(app, await pay(client, account, "payee_1"))
    assert (found["received_24h_paise"], found["passed_on_percent_24h"]) == (0, 0)


@pytest.mark.parametrize(
    ("part", "whole", "expected"),
    [(0, 0, 0), (5, 0, 0), (0, 5, 0), (2, 3, 66.6), (7_999_999, 10_000_000, 79.9), (3, 2, 150)],
)
def test_percent_is_rounded_down(part: int, whole: int, expected: float) -> None:
    assert percent(part, whole) == expected


async def test_only_the_last_24_hours_count(
    app: FastAPI, client: AsyncClient, account: str
) -> None:
    async def age(hours: float) -> None:
        async with AsyncSession(app.state.engine) as session, session.begin():
            await session.execute(
                update(Transfer)
                .where(Transfer.payee_ref == account)
                .values(moved_at=func.now() - timedelta(hours=hours))
            )

    await pay(client, new_account(), account)
    await age(23.9)
    assert await money_in(app, client, account) == (1, 10_000)
    await age(24.1)
    assert await money_in(app, client, account) == (0, 0)


async def test_paying_yourself_moves_nothing(
    app: FastAPI, client: AsyncClient, account: str
) -> None:
    await pay(client, new_account(), account)
    found = await facts(app, await pay(client, account, account))
    assert found["passed_on_percent_24h"] == 0
    assert len(await transfers(app, account)) == 1


async def test_held_money_counts_once_approved_and_never_if_rejected(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, account: str
) -> None:
    async def hold() -> str:
        decision_id = await pay(client, new_account(), account, HELD_AMOUNT)
        detail = (await analyst.get(f"/api/transactions/{decision_id}")).json()
        assert detail["outcome"] == "hold"
        case_id: str = detail["case"]["id"]
        return case_id

    approved, rejected = await hold(), await hold()
    assert await transfers(app, account) == []

    assert (await analyst.post(f"/api/cases/{rejected}/reject")).status_code == 200
    assert await transfers(app, account) == []

    assert (await analyst.post(f"/api/cases/{approved}/approve")).status_code == 200
    assert (await analyst.post(f"/api/cases/{approved}/approve")).status_code == 409
    [transfer] = await transfers(app, account)
    async with AsyncSession(app.state.engine) as session:
        case = await session.get_one(Case, approved)
    # Counted from the approval, since that's when the money moved.
    assert transfer.moved_at == case.resolved_at
    assert await money_in(app, client, account) == (1, HELD_AMOUNT)


async def test_challenged_money_counts(app: FastAPI, client: AsyncClient, account: str) -> None:
    payer = new_account()
    await send(client, payer, "login", success=True)
    async with AsyncSession(app.state.engine) as session, session.begin():
        customer = select(Customer.id).where(Customer.external_ref == payer).scalar_subquery()
        await session.execute(
            update(CustomerDevice)
            .where(CustomerDevice.customer_id == customer)
            .values(first_seen_at=func.now() - timedelta(days=30))
        )
    decision_id = await pay(client, payer, account, 6_000_000)
    async with AsyncSession(app.state.engine) as session:
        assert (await session.get_one(Decision, decision_id)).outcome == "challenge"
    assert await money_in(app, client, account) == (1, 6_000_000)


async def test_a_retried_payment_counts_once(
    app: FastAPI, client: AsyncClient, account: str
) -> None:
    body = {
        "type": "payment",
        "customer_id": new_account(),
        "device_id": f"dev_{uuid4()}",
        "occurred_at": "2026-01-01T10:00:00Z",
        "amount_paise": 10_000,
        "payee_id": account,
    }
    headers = {"X-API-Key": API_KEY, "Idempotency-Key": str(uuid4())}
    for _ in range(3):
        response = await client.post("/v1/decisions", json=body, headers=headers)
        assert response.status_code == 200
    assert len(await transfers(app, account)) == 1


async def test_verdicts_reach_payments_from_and_to_the_account(
    app: FastAPI, client: AsyncClient, account: str
) -> None:
    async def seen() -> tuple[int, int, int]:
        """Cleared and mule as payer, then mule as payee."""
        paying = await facts(app, await pay(client, account, "payee_1"))
        paid = await facts(app, await pay(client, new_account(), account))
        assert paid["payer_cleared"] == 0  # clearing says nothing about who pays them
        return paying["payer_cleared"], paying["confirmed_mule"], paid["confirmed_mule"]

    assert await seen() == (0, 0, 0)
    await judge(app, account, "mule")
    assert await seen() == (0, 1, 1)
    await judge(app, account, "cleared")
    assert await seen() == (1, 0, 0)
    # An expired clearing leaves no verdict. It doesn't bring the old one back.
    await judge(app, account, "cleared", expires_at=func.now() - timedelta(minutes=1))
    assert await seen() == (0, 0, 0)


async def test_other_events_have_no_account_facts(
    app: FastAPI, client: AsyncClient, account: str
) -> None:
    found = await facts(app, await send(client, account, "login", success=True))
    assert "senders_24h" not in found
    assert "confirmed_mule" not in found
