"""Verdicts on payments, from clients and from staff."""

import asyncio
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.decisions import hash_api_key
from app.core.rate_limit import RateLimiter
from app.models import AccountReview, ApiKey, Case, Decision, PaymentReview, Transfer
from tests.conftest import API_KEY
from tests.test_dashboard_api import HELD_AMOUNT, held_case, send
from tests.test_rate_limit import Clock

pytestmark = pytest.mark.usefixtures("seeded")


@pytest.fixture
def customer() -> str:
    return f"cust_{uuid4()}"


async def report(
    client: AsyncClient, decision_id: str, verdict: str = "fraud", api_key: str = API_KEY
) -> Response:
    return await client.post(
        "/v1/reports",
        json={"decision_id": decision_id, "verdict": verdict},
        headers={"X-API-Key": api_key},
    )


async def mark(staff: AsyncClient, decision_id: str, verdict: str, note: str = "x") -> Response:
    return await staff.post(
        f"/api/transactions/{decision_id}/review", json={"verdict": verdict, "note": note}
    )


async def detail(staff: AsyncClient, decision_id: str) -> dict[str, Any]:
    response = await staff.get(f"/api/transactions/{decision_id}")
    assert response.status_code == 200
    found: dict[str, Any] = response.json()
    return found


async def history(staff: AsyncClient, decision_id: str) -> list[tuple[str, str]]:
    """Newest first."""
    reviews = (await detail(staff, decision_id))["reviews"]
    return [(review["source"], review["verdict"]) for review in reviews]


async def new_api_key(app: FastAPI) -> str:
    key = SecretStr(uuid4().hex)
    async with AsyncSession(app.state.engine) as session, session.begin():
        session.add(ApiKey(name=uuid4().hex, key_hash=hash_api_key(key.get_secret_value())))
    return key.get_secret_value()


# --- Clients ---


async def test_a_client_reports_an_allowed_payment(
    client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    decision_id = await send(client, customer)
    before = await detail(analyst, decision_id)
    assert (before["outcome"], before["verdict"], before["reviews"]) == ("allow", None, [])

    response = await report(client, decision_id)
    assert response.status_code == 200
    body = response.json()
    assert (body["decision_id"], body["verdict"]) == (decision_id, "fraud")

    after = await detail(analyst, decision_id)
    assert after["verdict"] == "fraud"
    assert after["reviews"] == [
        {
            "verdict": "fraud",
            "source": "client",
            "note": None,
            "reviewed_by": None,
            "created_at": body["reported_at"],
        }
    ]
    assert {**after, "verdict": None, "reviews": []} == before


async def test_a_repeated_report_is_saved_once(
    client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    decision_id = await send(client, customer)
    responses = await asyncio.gather(*(report(client, decision_id) for _ in range(8)))
    assert {response.status_code for response in responses} == {200}
    # Every answer describes the one report that was saved.
    assert len({response.text for response in responses}) == 1
    assert await history(analyst, decision_id) == [("client", "fraud")]


async def test_a_client_can_correct_itself(
    client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    decision_id = await send(client, customer)
    for verdict in ("fraud", "genuine", "fraud"):
        assert (await report(client, decision_id, verdict)).json()["verdict"] == verdict
    assert await history(analyst, decision_id) == [
        ("client", "fraud"),
        ("client", "genuine"),
        ("client", "fraud"),
    ]


async def test_a_late_retry_does_not_undo_a_staff_verdict(
    client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    decision_id = await send(client, customer)
    await report(client, decision_id, "fraud")
    await mark(analyst, decision_id, "genuine")
    assert (await report(client, decision_id, "fraud")).status_code == 200
    assert (await detail(analyst, decision_id))["verdict"] == "genuine"
    assert len(await history(analyst, decision_id)) == 2


async def test_a_key_reports_only_its_own_payments(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    decision_id = await send(client, customer)
    other = await new_api_key(app)
    refused = await report(client, decision_id, api_key=other)
    unknown = await report(client, str(uuid4()), api_key=other)
    # The same answer, so it doesn't reveal that the payment exists.
    assert (refused.status_code, unknown.status_code) == (404, 404)
    assert refused.text == unknown.text
    assert await history(analyst, decision_id) == []


async def test_reports_need_an_api_key(
    client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    decision_id = await send(client, customer)
    body = {"decision_id": decision_id, "verdict": "fraud"}
    assert (await client.post("/v1/reports", json=body)).status_code == 401
    assert (await report(client, decision_id, api_key="wrong")).status_code == 401
    # Signed-in staff use the dashboard, not the clients' API.
    assert (await analyst.post("/v1/reports", json=body)).status_code == 401
    assert await history(analyst, decision_id) == []


@pytest.mark.parametrize(
    "changes",
    [
        {"verdict": "maybe"},
        {"verdict": None},
        {"decision_id": "x"},
        {"decision_id": None},
        {"note": "from the client"},
    ],
)
async def test_invalid_reports_are_rejected(client: AsyncClient, changes: dict[str, Any]) -> None:
    body = {"decision_id": str(uuid4()), "verdict": "fraud"} | changes
    response = await client.post("/v1/reports", json=body, headers={"X-API-Key": API_KEY})
    assert response.status_code == 422


async def test_reports_and_decisions_have_separate_limits(
    app: FastAPI, client: AsyncClient, customer: str
) -> None:
    decision_id = await send(client, customer)
    clock = Clock()
    app.state.rate_limiter = RateLimiter(1, clock)
    app.state.report_limiter = RateLimiter(2, clock)

    statuses = [(await report(client, decision_id)).status_code for _ in range(3)]
    assert statuses == [200, 200, 429]
    assert (await report(client, decision_id)).headers["retry-after"] == "1"
    await send(client, customer)  # still allowed
    clock.seconds = 1
    assert (await report(client, decision_id)).status_code == 200


# --- Staff ---


async def test_staff_mark_a_payment_and_the_latest_counts(
    client: AsyncClient, analyst: AsyncClient, admin: AsyncClient, customer: str
) -> None:
    decision_id = await send(client, customer)
    first = await mark(analyst, decision_id, "fraud", "  The customer called.  ")
    assert first.status_code == 201
    assert first.json()["verdict"] == "fraud"
    second = (await mark(admin, decision_id, "genuine", "Their son paid.")).json()

    emails = [(await staff.get("/api/auth/me")).json()["email"] for staff in (admin, analyst)]
    assert second == await detail(analyst, decision_id)
    assert second["verdict"] == "genuine"
    assert [
        (review["verdict"], review["source"], review["note"], review["reviewed_by"])
        for review in second["reviews"]
    ] == [
        ("genuine", "staff", "Their son paid.", emails[0]),
        ("fraud", "staff", "The customer called.", emails[1]),
    ]

    entries = (await admin.get("/api/audit-log?category=payment")).json()["items"][:2]
    assert [entry["action"] for entry in entries] == [
        "payment.marked_genuine",
        "payment.marked_fraud",
    ]
    assert [entry["actor"] for entry in entries] == emails
    assert all(entry["target_id"] == decision_id for entry in entries)
    assert entries[0]["details"] == {
        "customer_id": customer,
        "amount_paise": 10_000,
        "outcome": "allow",
    }


async def test_marking_needs_a_session_and_a_known_payment(
    client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    decision_id = await send(client, customer)
    assert (await mark(client, decision_id, "fraud")).status_code == 401
    with_key = await client.post(
        f"/api/transactions/{decision_id}/review",
        json={"verdict": "fraud", "note": "x"},
        headers={"X-API-Key": API_KEY},
    )
    assert with_key.status_code == 401
    assert (await mark(analyst, str(uuid4()), "fraud")).status_code == 404
    assert await history(analyst, decision_id) == []


@pytest.mark.parametrize(
    "changes",
    [
        {"note": " "},
        {"note": "x" * 2001},
        {"note": "a\x00"},
        {"note": None},
        {"verdict": "maybe"},
        {"source": "client"},
    ],
)
async def test_invalid_marks_are_rejected(
    client: AsyncClient, analyst: AsyncClient, customer: str, changes: dict[str, Any]
) -> None:
    decision_id = await send(client, customer)
    body = {"verdict": "fraud", "note": "x"} | changes
    response = await analyst.post(f"/api/transactions/{decision_id}/review", json=body)
    assert response.status_code == 422
    assert await history(analyst, decision_id) == []


@pytest.mark.parametrize(
    ("type", "fields"),
    [("login", {"success": True}), ("signup", {}), ("promo", {"promo_code": "WELCOME50"})],
)
async def test_only_payments_have_verdicts(
    client: AsyncClient, analyst: AsyncClient, customer: str, type: str, fields: dict[str, Any]
) -> None:
    decision_id = await send(client, customer, type=type, **fields)
    assert (await report(client, decision_id)).status_code == 422
    assert (await mark(analyst, decision_id, "fraud")).status_code == 422
    assert await history(analyst, decision_id) == []


# --- Cases ---


@pytest.mark.parametrize(("action", "verdict"), [("approve", "genuine"), ("reject", "fraud")])
async def test_resolving_a_case_is_a_verdict(
    client: AsyncClient, analyst: AsyncClient, customer: str, action: str, verdict: str
) -> None:
    case_id = await held_case(client, analyst, customer)
    before = (await analyst.get(f"/api/cases/{case_id}")).json()["transaction"]
    assert before["verdict"] is None
    # The case has to be decided, not worked around.
    assert (await mark(analyst, before["decision_id"], verdict)).status_code == 409

    resolved = (await analyst.post(f"/api/cases/{case_id}/{action}")).json()
    assert resolved["transaction"]["verdict"] == verdict
    [review] = resolved["transaction"]["reviews"]
    assert (review["source"], review["note"]) == ("case", None)
    assert review["reviewed_by"] == resolved["resolved_by"]

    # Someone who comes second leaves no verdict behind.
    assert (await analyst.post(f"/api/cases/{case_id}/reject")).status_code == 409
    assert len(await history(analyst, before["decision_id"])) == 1


async def test_a_victim_can_correct_an_approval(
    client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    case_id = await held_case(client, analyst, customer)
    case = (await analyst.post(f"/api/cases/{case_id}/approve")).json()
    decision_id = case["transaction"]["decision_id"]
    await report(client, decision_id, "fraud")
    assert await history(analyst, decision_id) == [("client", "fraud"), ("case", "genuine")]
    # The case still says what staff decided at the time.
    assert (await analyst.get(f"/api/cases/{case_id}")).json()["status"] == "approved"
    # Now that it's resolved, staff can mark the payment too.
    assert (await mark(analyst, decision_id, "genuine")).json()["verdict"] == "genuine"


async def test_a_verdict_changes_nothing_else(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    """No case is closed, no money or account changes, and later payments aren't stopped for it."""
    payee = f"payee_{uuid4()}"
    allowed = await send(client, customer, payee_id=payee)
    held = await send(client, customer, payee_id=payee, amount_paise=HELD_AMOUNT)

    async def state() -> list[Any]:
        async with AsyncSession(app.state.engine) as session:
            return [
                (await session.execute(select(*model.__table__.columns).where(where))).all()
                for model, where in (
                    (Decision, Decision.id.in_([allowed, held])),
                    (Case, Case.decision_id == held),
                    (Transfer, Transfer.payee_ref == payee),
                    (AccountReview, AccountReview.account_ref.in_([customer, payee])),
                )
            ]

    before = await state()
    assert [len(rows) for rows in before] == [2, 1, 1, 0]
    await report(client, allowed, "fraud")
    await report(client, held, "fraud")
    await mark(analyst, allowed, "fraud")
    assert await state() == before
    later = await detail(analyst, await send(client, customer, payee_id=payee))
    assert (later["outcome"], later["reasons"], later["verdict"]) == ("allow", [], None)


async def test_verdicts_saved_together_are_all_kept(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, admin: AsyncClient, customer: str
) -> None:
    decision_id = await send(client, customer)
    responses = await asyncio.gather(
        mark(analyst, decision_id, "fraud"),
        mark(admin, decision_id, "genuine"),
        report(client, decision_id, "fraud"),
        report(client, decision_id, "fraud"),
    )
    assert [response.status_code for response in responses] == [201, 201, 200, 200]
    async with AsyncSession(app.state.engine) as session:
        query = select(func.count(PaymentReview.id)).where(PaymentReview.decision_id == decision_id)
        assert await session.scalar(query) == 3


# --- The transactions list ---


async def test_transactions_show_and_filter_by_the_latest_verdict(
    client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    async def found(**params: str) -> dict[str, str | None]:
        response = await analyst.get("/api/transactions", params={"customer": customer} | params)
        assert response.status_code == 200
        body = response.json()
        assert body["total"] == len(body["items"])
        return {item["decision_id"]: item["verdict"] for item in body["items"]}

    missed, fine, changed, unknown = [await send(client, customer) for _ in range(4)]
    login = await send(client, customer, type="login", success=True)
    held = await send(client, customer, amount_paise=HELD_AMOUNT)
    await report(client, missed, "fraud")
    await report(client, held, "fraud")
    await mark(analyst, fine, "genuine")
    await report(client, changed, "fraud")
    await mark(analyst, changed, "genuine")

    assert await found() == {
        held: "fraud",
        login: None,
        unknown: None,
        changed: "genuine",
        fine: "genuine",
        missed: "fraud",
    }
    assert set(await found(verdict="fraud")) == {held, missed}
    assert set(await found(verdict="genuine")) == {changed, fine}
    # Fraud that got through.
    assert set(await found(verdict="fraud", outcome="allow")) == {missed}
    assert await found(verdict="fraud", type="login") == {}
