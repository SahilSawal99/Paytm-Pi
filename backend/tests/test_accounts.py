"""What the accounts behind a payment look like: money in, money out, staff verdicts."""

import asyncio
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AccountReview,
    AuditLog,
    Case,
    Customer,
    CustomerDevice,
    Decision,
    Transfer,
    User,
)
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


# --- The two starter rules, just below and at each limit ---

RUPEE = 100


async def answer(
    app: FastAPI, client: AsyncClient, payer: str, payee: str, amount: int
) -> tuple[str, list[str]]:
    decision_id = await pay(client, payer, payee, amount)
    async with AsyncSession(app.state.engine) as session:
        decision = await session.get_one(Decision, decision_id)
    return decision.outcome, [reason["rule"] for reason in decision.reasons]


async def collect(client: AsyncClient, account: str, *amounts: int) -> None:
    """Each amount comes from a different person."""
    for amount in amounts:
        await pay(client, new_account(), account, amount)


ALLOWED: tuple[str, list[str]] = ("allow", [])
HELD = ("hold", ["Money passed on quickly"])
BLOCKED = ("block", ["Confirmed mule"])


async def test_passing_on_80_percent_is_held(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, account: str
) -> None:
    await collect(client, account, *[5_000 * RUPEE] * 5)
    assert await answer(app, client, account, "payee_1", 20_000 * RUPEE - 1) == ALLOWED
    decision_id = await pay(client, account, "payee_1", 1)
    detail = (await analyst.get(f"/api/transactions/{decision_id}")).json()
    assert detail["outcome"] == "hold"
    assert detail["reasons"][0]["message"] == (
        "Paid by 5 people in 24 hours, received ₹25,000 in 24 hours, "
        "passed on 80% of money received in 24 hours, not cleared by staff"
    )
    assert detail["case"]["status"] == "open"


@pytest.mark.parametrize(
    "amounts",
    [
        [10_000 * RUPEE] * 4,  # too few people, such as a shared dinner bill
        [5_000 * RUPEE] * 4 + [5_000 * RUPEE - 1],  # too little money
    ],
)
async def test_fewer_people_or_less_money_is_allowed(
    app: FastAPI, client: AsyncClient, account: str, amounts: list[int]
) -> None:
    await collect(client, account, *amounts)
    for _ in range(2):  # new devices are held from 20,000 rupees, so stay below that
        assert await answer(app, client, account, "payee_1", 19_000 * RUPEE) == ALLOWED


async def test_clearing_an_account_stops_the_holds(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, account: str
) -> None:
    await collect(client, account, *[4_000 * RUPEE] * 7)
    await pay(client, account, "payee_1", 19_000 * RUPEE)
    assert await answer(app, client, account, "payee_1", 4_000 * RUPEE) == HELD
    await review(analyst, account, "cleared")
    assert await answer(app, client, account, "payee_1", 4_000 * RUPEE) == ALLOWED


async def test_payments_from_and_to_a_mule_are_blocked(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, account: str
) -> None:
    sender = new_account()
    assert await answer(app, client, sender, account, 100) == ALLOWED
    await review(analyst, account, "mule")
    assert await answer(app, client, sender, account, 100) == BLOCKED
    assert await answer(app, client, account, sender, 100) == BLOCKED
    assert await answer(app, client, sender, "payee_1", 100) == ALLOWED  # not the sender's fault
    await review(analyst, account, "cleared")
    assert await answer(app, client, sender, account, 100) == ALLOWED


# --- Reviews ---


async def review(
    staff: AsyncClient, account: str, verdict: str, note: str = "Checked"
) -> dict[str, Any]:
    response = await staff.post(
        f"/api/accounts/{account}/review", json={"verdict": verdict, "note": note}
    )
    assert response.status_code == 201, response.text
    result: dict[str, Any] = response.json()
    return result


async def test_admins_and_analysts_can_review_and_it_is_audited(
    app: FastAPI, client: AsyncClient, admin: AsyncClient, analyst: AsyncClient, account: str
) -> None:
    await pay(client, account, "payee_1")
    marked = await review(admin, account, "mule", "  Reported by the bank.  ")
    me = (await admin.get("/api/auth/me")).json()["email"]
    assert marked == {
        "account_id": account,
        "verdict": "mule",
        "note": "Reported by the bank.",
        "reviewed_by": me,
        "created_at": marked["created_at"],
        "expires_at": None,
    }
    cleared = await review(analyst, account, "cleared")
    lasts = datetime.fromisoformat(cleared["expires_at"]) - datetime.fromisoformat(
        cleared["created_at"]
    )
    assert lasts == timedelta(days=30)

    entries = (await admin.get("/api/audit-log?category=account")).json()["items"][:2]
    assert [entry["action"] for entry in entries] == ["account.cleared", "account.marked_mule"]
    assert all(entry["details"] == {"account_id": account} for entry in entries)
    assert entries[1]["actor"] == me


async def test_an_account_only_seen_as_a_payee_can_be_reviewed(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, account: str
) -> None:
    """Even if the only payment to it was held, so no money has reached it."""
    await pay(client, new_account(), account, HELD_AMOUNT)
    assert await transfers(app, account) == []
    await review(analyst, account, "mule")


async def test_reviews_need_a_session_and_a_known_account(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, account: str
) -> None:
    body = {"verdict": "mule", "note": "x"}
    path = f"/api/accounts/{account}/review"
    assert (await client.post(path, json=body)).status_code == 401
    assert (await client.post(path, json=body, headers={"X-API-Key": API_KEY})).status_code == 401
    assert (await analyst.post(path, json=body)).status_code == 404
    async with AsyncSession(app.state.engine) as session:
        query = select(func.count(AccountReview.id)).where(AccountReview.account_ref == account)
        assert await session.scalar(query) == 0


@pytest.mark.parametrize(
    "changes",
    [
        {"note": " "},
        {"note": "x" * 2001},
        {"note": "a\x00"},
        {"note": None},
        {"verdict": "maybe"},
        {"expires_at": "2030-01-01T00:00:00Z"},
    ],
)
async def test_invalid_reviews_are_rejected(
    client: AsyncClient, analyst: AsyncClient, account: str, changes: dict[str, Any]
) -> None:
    await pay(client, account, "payee_1")
    body = {"verdict": "cleared", "note": "x"} | changes
    response = await analyst.post(f"/api/accounts/{account}/review", json=body)
    assert response.status_code == 422


@pytest.mark.parametrize("account_id", ["a%20b", "a%00b", "x" * 101])
async def test_invalid_account_ids_are_rejected(analyst: AsyncClient, account_id: str) -> None:
    body = {"verdict": "mule", "note": "x"}
    response = await analyst.post(f"/api/accounts/{account_id}/review", json=body)
    assert response.status_code == 422


async def test_two_reviews_at_once_are_both_kept(
    app: FastAPI, client: AsyncClient, admin: AsyncClient, analyst: AsyncClient, account: str
) -> None:
    await pay(client, account, "payee_1")
    await asyncio.gather(review(admin, account, "mule"), review(analyst, account, "cleared"))
    async with AsyncSession(app.state.engine) as session:
        rows = await session.scalars(
            select(AccountReview).where(AccountReview.account_ref == account)
        )
        assert {row.verdict for row in rows} == {"mule", "cleared"}
        entries = await session.scalar(
            select(func.count(AuditLog.id)).where(AuditLog.details["account_id"].astext == account)
        )
    assert entries == 2
