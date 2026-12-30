import asyncio
from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog, Case, Decision, Event
from tests.conftest import API_KEY, signed_in

pytestmark = pytest.mark.usefixtures("seeded")

HELD_AMOUNT = 2_500_000


@pytest.fixture
def customer() -> str:
    return f"cust_{uuid4()}"


async def send(client: AsyncClient, customer: str, type: str = "payment", **fields: Any) -> str:
    """Send an event from a device of the customer's own, and return the decision ID."""
    extra = {"amount_paise": 10_000, "payee_id": "payee_1"} if type == "payment" else {}
    response = await client.post(
        "/v1/decisions",
        json={
            "type": type,
            "customer_id": customer,
            "device_id": f"dev_{customer}",
            "occurred_at": "2026-01-01T10:00:00Z",
            **extra,
            **fields,
        },
        headers={"X-API-Key": API_KEY, "Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 200, response.text
    decision_id: str = response.json()["decision_id"]
    return decision_id


async def held_case(
    client: AsyncClient, reader: AsyncClient, customer: str, amount: int = HELD_AMOUNT
) -> str:
    decision_id = await send(client, customer, amount_paise=amount)
    detail = (await reader.get(f"/api/transactions/{decision_id}")).json()
    case_id: str = detail["case"]["id"]
    return case_id


PATHS = [
    "/api/overview",
    "/api/results",
    "/api/transactions",
    f"/api/transactions/{uuid4()}",
    "/api/cases",
    f"/api/cases/{uuid4()}",
    "/api/audit-log",
]


@pytest.mark.parametrize("path", PATHS)
async def test_reading_needs_a_session(client: AsyncClient, path: str) -> None:
    assert (await client.get(path)).status_code == 401
    # An API key is for sending events. It opens nothing here.
    assert (await client.get(path, headers={"X-API-Key": API_KEY})).status_code == 401


@pytest.mark.parametrize("action", ["approve", "reject", "notes"])
async def test_case_actions_need_a_session(client: AsyncClient, action: str) -> None:
    response = await client.post(f"/api/cases/{uuid4()}/{action}", json={"body": "x"})
    assert response.status_code == 401


# --- Transactions ---


async def test_transactions_filter_and_paginate(
    client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    first = await send(client, customer)
    held = await send(client, customer, amount_paise=HELD_AMOUNT)
    login = await send(client, customer, type="login", success=True)

    async def ids(**params: Any) -> list[str]:
        response = await analyst.get("/api/transactions", params={"customer": customer} | params)
        assert response.status_code == 200
        return [item["decision_id"] for item in response.json()["items"]]

    assert await ids() == [login, held, first]
    assert await ids(type="payment") == [held, first]
    assert await ids(outcome="hold") == [held]
    assert await ids(type="login", outcome="hold") == []
    assert await ids(range="24h") == [login, held, first]
    assert await ids(customer=customer[:-1]) == [login, held, first]
    assert await ids(customer=customer[1:]) == []
    assert await ids(customer="cust%") == []  # typed characters are not wildcards

    second_page = await analyst.get(
        "/api/transactions", params={"customer": customer, "page": 2, "page_size": 2}
    )
    body = second_page.json()
    assert [item["decision_id"] for item in body["items"]] == [first]
    assert (body["total"], body["page"], body["page_size"]) == (3, 2, 2)
    assert await ids(page=9) == []


async def test_time_range_leaves_out_older_transactions(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    decision_id = await send(client, customer)
    async with AsyncSession(app.state.engine) as session, session.begin():
        await session.execute(
            update(Decision)
            .where(Decision.id == decision_id)
            .values(created_at=func.now() - timedelta(days=3))
        )
    for time_range, count in [("24h", 0), ("7d", 1), ("all", 1)]:
        response = await analyst.get(
            "/api/transactions", params={"customer": customer, "range": time_range}
        )
        assert response.json()["total"] == count


async def test_transaction_detail(client: AsyncClient, analyst: AsyncClient, customer: str) -> None:
    decision_id = await send(client, customer, amount_paise=HELD_AMOUNT, ip="203.0.113.7")
    detail = (await analyst.get(f"/api/transactions/{decision_id}")).json()
    assert detail["customer_id"] == customer
    assert detail["amount_paise"] == HELD_AMOUNT
    assert detail["ip"] == "203.0.113.7"
    assert detail["occurred_at"] == "2026-01-01T10:00:00Z"
    assert detail["reasons"][0]["rule"] == "New device, large amount"
    assert detail["facts"][0] == {
        "name": "amount_paise",
        "label": "Payment amount",
        "unit": "paise",
        "value": HELD_AMOUNT,
    }
    assert detail["case"]["status"] == "open"

    login_id = await send(client, customer, type="login", success=False)
    login = (await analyst.get(f"/api/transactions/{login_id}")).json()
    assert (login["login_success"], login["case"], login["amount_paise"]) == (False, None, None)
    assert "amount_paise" not in [fact["name"] for fact in login["facts"]]


async def test_unknown_ids_are_404(analyst: AsyncClient) -> None:
    for path in (f"/api/transactions/{uuid4()}", f"/api/cases/{uuid4()}"):
        assert (await analyst.get(path)).status_code == 404
    for action in ("approve", "reject", "notes"):
        path = f"/api/cases/{uuid4()}/{action}"
        assert (await analyst.post(path, json={"body": "x"})).status_code == 404


@pytest.mark.parametrize(
    "query",
    [
        "page=0",
        "page=x",
        "page_size=101",
        "type=refund",
        "outcome=maybe",
        "verdict=maybe",
        "range=1y",
    ],
)
async def test_invalid_filters_are_rejected(analyst: AsyncClient, query: str) -> None:
    assert (await analyst.get(f"/api/transactions?{query}")).status_code == 422


# --- Cases ---


async def test_analyst_resolves_a_held_payment(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    case_id = await held_case(client, analyst, customer)
    path = f"/api/cases/{case_id}"

    noted = await analyst.post(f"{path}/notes", json={"body": "  Called the customer.  "})
    assert noted.status_code == 201
    assert noted.json()["notes"][0]["body"] == "Called the customer."

    approved = (await analyst.post(f"{path}/approve")).json()
    me = (await analyst.get("/api/auth/me")).json()["email"]
    assert (approved["status"], approved["resolved_by"]) == ("approved", me)
    assert approved["resolved_at"]
    # The original decision is history and stays as it was.
    assert approved["transaction"]["outcome"] == "hold"
    assert approved["transaction"]["case"]["status"] == "approved"

    # It can't be resolved twice, but notes are still welcome.
    assert (await analyst.post(f"{path}/reject")).status_code == 409
    assert (await analyst.get(path)).json()["status"] == "approved"
    assert len((await analyst.post(f"{path}/notes", json={"body": "Done"})).json()["notes"]) == 2

    async with AsyncSession(app.state.engine) as session:
        entries = (
            await session.scalars(
                select(AuditLog).where(AuditLog.target_id == case_id).order_by(AuditLog.created_at)
            )
        ).all()
    assert [entry.action for entry in entries] == [
        "case.note_added",
        "case.approved",
        "case.note_added",
    ]
    assert entries[1].details == {
        "customer_id": customer,
        "amount_paise": HELD_AMOUNT,
        "outcome": "hold",
    }


async def test_two_reviewers_at_once_only_one_wins(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, admin: AsyncClient, customer: str
) -> None:
    case_id = await held_case(client, analyst, customer)
    responses = await asyncio.gather(
        analyst.post(f"/api/cases/{case_id}/approve"),
        admin.post(f"/api/cases/{case_id}/reject"),
    )
    assert sorted(response.status_code for response in responses) == [200, 409]
    async with AsyncSession(app.state.engine) as session:
        entries = await session.scalar(
            select(func.count()).select_from(AuditLog).where(AuditLog.target_id == case_id)
        )
    assert entries == 1


async def test_case_queue_filters_and_order(
    client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    older = await held_case(client, analyst, customer)
    newer = await held_case(client, analyst, customer)
    done = await held_case(client, analyst, customer)
    await analyst.post(f"/api/cases/{done}/reject")

    async def ids(**params: str) -> list[str]:
        found: list[str] = []
        page = 1
        while True:
            response = await analyst.get(
                "/api/cases", params={**params, "page": page, "page_size": 100}
            )
            body = response.json()
            found += [item["id"] for item in body["items"] if item["customer_id"] == customer]
            if page * 100 >= body["total"]:
                return found
            page += 1

    assert await ids(status="open") == [older, newer]
    assert await ids(status="rejected") == [done]
    assert await ids() == [done, newer, older]
    assert await ids(status="open", outcome="block") == []


@pytest.mark.parametrize("body", [{}, {"body": " "}, {"body": "x" * 2001}, {"body": "a\x00"}])
async def test_invalid_notes_are_rejected(
    client: AsyncClient, analyst: AsyncClient, customer: str, body: dict[str, str]
) -> None:
    case_id = await held_case(client, analyst, customer)
    assert (await analyst.post(f"/api/cases/{case_id}/notes", json=body)).status_code == 422


# --- Overview ---


async def test_overview_adds_up(client: AsyncClient, analyst: AsyncClient, customer: str) -> None:
    async def overview() -> dict[str, Any]:
        result: dict[str, Any] = (await analyst.get("/api/overview")).json()
        return result

    before = await overview()
    await send(client, customer, type="signup")
    for _ in range(9):
        await send(client, customer)
    await send(client, customer, amount_paise=HELD_AMOUNT)
    await send(client, customer, amount_paise=70_000)  # the 11th payment, so it is blocked
    after = await overview()

    def change(name: str) -> int:
        difference: int = after[name] - before[name]
        return difference

    assert change("total_events") == 12
    assert change("payments") == 11
    assert change("allowed_payments") == 9
    assert change("blocked_amount_paise") == 70_000
    assert change("open_cases") == 2
    assert after["approval_rate"] == after["allowed_payments"] / after["payments"]


async def test_overview_without_payments_has_no_rate(app: FastAPI, analyst: AsyncClient) -> None:
    async with AsyncSession(app.state.engine) as session, session.begin():
        # Move everything out of the last 24 hours. Other tests use IDs of their own.
        await session.execute(update(Decision).values(created_at=func.now() - timedelta(days=2)))
    body = (await analyst.get("/api/overview?range=24h")).json()
    assert body["total_events"] == 0
    assert body["approval_rate"] is None
    assert body["blocked_amount_paise"] == 0


# --- Audit log ---


async def test_audit_log_is_for_admins(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, admin: AsyncClient, customer: str
) -> None:
    assert (await analyst.get("/api/audit-log")).status_code == 403

    case_id = await held_case(client, analyst, customer)
    await analyst.post(f"/api/cases/{case_id}/reject")
    async with signed_in(app, "analyst") as other:
        await other.post("/api/auth/logout")

    page = (await admin.get("/api/audit-log")).json()
    assert [entry["action"] for entry in page["items"][:2]] == ["logout", "case.rejected"]
    assert page["items"][1]["target_id"] == case_id
    assert page["items"][1]["actor"].endswith("@example.com")

    for category, prefixes in [("login", ("login.", "logout")), ("case", ("case.",))]:
        entries = (await admin.get(f"/api/audit-log?category={category}")).json()["items"]
        assert entries
        assert all(entry["action"].startswith(prefixes) for entry in entries)


async def test_every_case_belongs_to_a_payment(app: FastAPI) -> None:
    async with AsyncSession(app.state.engine) as session:
        types = await session.scalars(
            select(Event.type).distinct().join(Decision).join(Case, Case.decision_id == Decision.id)
        )
        assert set(types) <= {"payment"}
