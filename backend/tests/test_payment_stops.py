"""The kill switch: a customer's payments are stopped, and staff allow them again."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rate_limit import RateLimiter
from app.models import ApiKey, Case, Customer, Decision, Event, PaymentStop, Transfer
from app.services.decisions import SAVE_CUSTOMER
from tests.conftest import API_KEY
from tests.test_dashboard_api import HELD_AMOUNT, held_case, send
from tests.test_payment_reviews import detail, mark, new_api_key
from tests.test_rate_limit import Clock
from tests.test_rule_testing import draft, run

pytestmark = pytest.mark.usefixtures("seeded")

STOPPED = {
    "rule": "Payments stopped by the customer",
    "outcome": "block",
    "message": "All payments are blocked until staff allow them again",
}


@pytest.fixture
def customer() -> str:
    return f"cust_{uuid4()}"


async def stop(client: AsyncClient, customer: str, api_key: str = API_KEY) -> Response:
    return await client.post(
        "/v1/payment-stops", json={"customer_id": customer}, headers={"X-API-Key": api_key}
    )


async def staff_stop(staff: AsyncClient, customer: str) -> Response:
    return await staff.post(f"/api/accounts/{customer}/stop-payments")


async def allow(staff: AsyncClient, customer: str, note: str = "Called back") -> Response:
    return await staff.post(f"/api/accounts/{customer}/allow-payments", json={"note": note})


async def pay(client: AsyncClient, customer: str, **changes: Any) -> dict[str, Any]:
    """The whole answer to one payment."""
    api_key, key = changes.pop("api_key", API_KEY), changes.pop("key", str(uuid4()))
    response = await client.post(
        "/v1/decisions",
        json={
            "type": "payment",
            "customer_id": customer,
            "device_id": f"dev_{customer}",
            "occurred_at": "2026-01-01T10:00:00Z",
            "amount_paise": 10_000,
            "payee_id": "payee_1",
            **changes,
        },
        headers={"X-API-Key": api_key, "Idempotency-Key": key},
    )
    assert response.status_code == 200, response.text
    answer: dict[str, Any] = response.json()
    return answer


async def history(staff: AsyncClient, customer: str) -> list[dict[str, Any]]:
    """Newest first."""
    response = await staff.get(f"/api/accounts/{customer}")
    assert response.status_code == 200
    account = response.json()
    stops: list[dict[str, Any]] = account["payment_stops"]
    assert account["payments_stopped"] == bool(stops and stops[0]["stopped"])
    return stops


async def count(app: FastAPI, model: Any, customer: str) -> int:
    query = (
        select(func.count())
        .select_from(model)
        .join(Decision, Decision.id == model.decision_id)
        .join(Event, Event.id == Decision.event_id)
        .join(Customer, Customer.id == Event.customer_id)
        .where(Customer.external_ref == customer)
    )
    async with AsyncSession(app.state.engine) as session:
        return await session.scalar(query) or 0


# --- What a stop does ---


async def test_a_stop_blocks_every_later_payment(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    assert (await pay(client, customer))["outcome"] == "allow"
    response = await stop(client, customer)
    assert response.status_code == 200
    body = response.json()
    assert body["customer_id"] == customer

    # One that would have been allowed, and one that a rule would have held.
    for amount in (100, HELD_AMOUNT):
        answer = await pay(client, customer, amount_paise=amount)
        assert (answer["outcome"], answer["reasons"]) == ("block", [STOPPED])
    # Nothing to review, and no money moved after the first payment.
    assert await count(app, Case, customer) == 0
    assert await count(app, Transfer, customer) == 1
    assert await history(analyst, customer) == [
        {"stopped": True, "note": None, "changed_by": None, "created_at": body["stopped_at"]}
    ]


async def test_everything_else_carries_on(client: AsyncClient, customer: str) -> None:
    await stop(client, customer)
    events: list[dict[str, Any]] = [
        {"type": "login", "success": True},
        {"type": "signup"},
        {"type": "promo", "promo_code": "WELCOME50"},
    ]
    for event in events:
        response = await client.post(
            "/v1/decisions",
            json={
                "customer_id": customer,
                "device_id": f"dev_{customer}",
                "occurred_at": "2026-01-01T10:00:00Z",
                **event,
            },
            headers={"X-API-Key": API_KEY, "Idempotency-Key": str(uuid4())},
        )
        assert response.json()["outcome"] == "allow"
    # Money coming in, which is also a payment by somebody who stopped nothing.
    other = f"cust_{uuid4()}"
    assert (await pay(client, other, payee_id=customer))["outcome"] == "allow"


async def test_a_customer_can_stop_before_their_first_payment(
    client: AsyncClient, customer: str
) -> None:
    assert (await stop(client, customer)).status_code == 200
    assert (await pay(client, customer))["outcome"] == "block"


async def test_a_stop_covers_payments_from_every_api_key(
    app: FastAPI, client: AsyncClient, customer: str
) -> None:
    await stop(client, customer)
    other = await new_api_key(app)
    assert (await pay(client, customer, api_key=other))["outcome"] == "block"


async def test_a_retried_payment_keeps_its_first_answer(
    client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    before = await pay(client, customer, key=f"before-{customer}")
    await stop(client, customer)
    during = await pay(client, customer, key=f"during-{customer}")
    assert await pay(client, customer, key=f"before-{customer}") == before
    await allow(analyst, customer)
    assert await pay(client, customer, key=f"during-{customer}") == during
    assert (before["outcome"], during["outcome"]) == ("allow", "block")
    assert (await pay(client, customer))["outcome"] == "allow"


async def test_a_stopped_payment_can_be_looked_at_and_marked(
    client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    await stop(client, customer)
    decision_id = (await pay(client, customer))["decision_id"]
    found = await detail(analyst, decision_id)
    assert found["reasons"] == [{"rule_id": None, "rule_version": None, **STOPPED}]
    assert (found["outcome"], found["case"], found["verdict"]) == ("block", None, None)
    # What the rules would have seen is still kept.
    assert {"amount_paise", "payments_10m", "received_24h_paise"} <= {
        fact["name"] for fact in found["facts"]
    }
    assert (await mark(analyst, decision_id, "fraud")).json()["verdict"] == "fraud"


# --- At the same moment ---


@asynccontextmanager
async def holding(app: FastAPI, customer: str) -> AsyncIterator[AsyncSession]:
    """The customer's row is locked, as it is while a payment or a stop is being saved."""
    async with AsyncSession(app.state.engine) as session, session.begin():
        await session.execute(SAVE_CUSTOMER, {"external_ref": customer})
        yield session


async def save_stop(session: AsyncSession, customer: str) -> None:
    found = select(Customer.id).where(Customer.external_ref == customer).scalar_subquery()
    key = select(ApiKey.id).limit(1).scalar_subquery()
    session.add(PaymentStop(customer_id=found, stopped=True, api_key_id=key))
    await session.flush()


async def still_waiting(task: asyncio.Task[Any]) -> bool:
    done, _ = await asyncio.wait([task], timeout=0.3)
    return not done


async def test_a_stop_is_confirmed_only_after_payments_in_progress(
    app: FastAPI, client: AsyncClient, customer: str
) -> None:
    async with holding(app, customer):
        stopping = asyncio.create_task(stop(client, customer))
        assert await still_waiting(stopping)
        async with AsyncSession(app.state.engine) as session:
            finished_at = await session.scalar(select(func.clock_timestamp()))
    stopped_at = datetime.fromisoformat((await stopping).json()["stopped_at"])
    # It doesn't claim to have started before the payment was through.
    assert finished_at is not None
    assert stopped_at > finished_at


async def test_a_payment_sent_during_a_stop_is_blocked(
    app: FastAPI, client: AsyncClient, customer: str
) -> None:
    async with holding(app, customer) as session:
        await save_stop(session, customer)
        paying = asyncio.create_task(pay(client, customer))
        assert await still_waiting(paying)
    assert (await paying)["reasons"] == [STOPPED]


async def test_payments_and_a_stop_sent_together(
    app: FastAPI, client: AsyncClient, customer: str
) -> None:
    async def later(delay: float) -> None:
        await asyncio.sleep(delay)
        await pay(client, customer)

    # Fewer than the 10 that the "Too many payments" rule allows.
    paying = asyncio.gather(*(later(n * 0.002) for n in range(9)))
    response = await stop(client, customer)
    stopped_at = datetime.fromisoformat(response.json()["stopped_at"])
    await paying
    assert (await pay(client, customer))["outcome"] == "block"

    async with AsyncSession(app.state.engine) as session:
        rows = await session.execute(
            select(Decision.outcome, Event.received_at)
            .join(Event, Event.id == Decision.event_id)
            .join(Customer, Customer.id == Event.customer_id)
            .where(Customer.external_ref == customer)
        )
        decided = rows.all()
    assert len(decided) == 10
    allowed = [row.received_at for row in decided if row.outcome == "allow"]
    assert all(received_at < stopped_at for received_at in allowed)
    assert await count(app, Transfer, customer) == len(allowed)


# --- Clients ---


async def test_a_repeated_stop_is_saved_once(
    client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    responses = await asyncio.gather(*(stop(client, customer) for _ in range(8)))
    assert {response.status_code for response in responses} == {200}
    assert len({response.text for response in responses}) == 1
    assert len(await history(analyst, customer)) == 1


async def test_a_stop_needs_an_api_key(
    client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    body = {"customer_id": customer}
    assert (await client.post("/v1/payment-stops", json=body)).status_code == 401
    assert (await stop(client, customer, api_key="wrong")).status_code == 401
    # Signed-in staff use the dashboard, not the clients' API.
    assert (await analyst.post("/v1/payment-stops", json=body)).status_code == 401
    assert (await pay(client, customer))["outcome"] == "allow"


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"customer_id": None},
        {"customer_id": ""},
        {"customer_id": "a b"},
        {"customer_id": "x" * 101},
        {"customer_id": "cust_1", "stopped": False},  # only staff can undo a stop
    ],
)
async def test_invalid_stops_are_rejected(client: AsyncClient, body: dict[str, Any]) -> None:
    response = await client.post("/v1/payment-stops", json=body, headers={"X-API-Key": API_KEY})
    assert response.status_code == 422


async def test_nothing_else_uses_up_the_limit_for_stops(
    app: FastAPI, client: AsyncClient, customer: str
) -> None:
    clock = Clock()
    app.state.rate_limiter = RateLimiter(1, clock)
    app.state.report_limiter = RateLimiter(1, clock)
    app.state.stop_limiter = RateLimiter(2, clock)
    headers = {"X-API-Key": API_KEY, "Idempotency-Key": "x"}
    for path in ("/v1/decisions", "/v1/reports"):
        body: dict[str, Any] = {"decision_id": str(uuid4()), "verdict": "fraud"}
        if path == "/v1/decisions":
            body = {"type": "signup", "customer_id": "c", "device_id": "d"}
            body["occurred_at"] = "2026-01-01T10:00:00Z"
        await client.post(path, json=body, headers=headers)
        assert (await client.post(path, json=body, headers=headers)).status_code == 429

    statuses = [(await stop(client, customer)).status_code for _ in range(3)]
    assert statuses == [200, 200, 429]
    assert (await stop(client, customer)).headers["retry-after"] == "1"


# --- Staff ---


async def test_staff_stop_payments_and_allow_them_again(
    client: AsyncClient, analyst: AsyncClient, admin: AsyncClient, customer: str
) -> None:
    await pay(client, customer)
    emails = [(await staff.get("/api/auth/me")).json()["email"] for staff in (analyst, admin)]

    stopped = await staff_stop(analyst, customer)
    assert stopped.status_code == 201
    assert (await pay(client, customer))["reasons"] == [STOPPED]
    assert (await staff_stop(admin, customer)).status_code == 409

    allowed = await allow(admin, customer, "  Called them on their saved number.  ")
    assert allowed.status_code == 201
    assert (await pay(client, customer))["outcome"] == "allow"
    assert (await allow(analyst, customer)).status_code == 409

    assert await history(analyst, customer) == [allowed.json(), stopped.json()]
    assert [
        (entry["stopped"], entry["note"], entry["changed_by"])
        for entry in await history(analyst, customer)
    ] == [(False, "Called them on their saved number.", emails[1]), (True, None, emails[0])]

    entries = (await admin.get("/api/audit-log?category=account")).json()["items"][:2]
    assert [(entry["action"], entry["actor"]) for entry in entries] == [
        ("account.payments_allowed", emails[1]),
        ("account.payments_stopped", emails[0]),
    ]
    assert all(entry["details"] == {"account_id": customer} for entry in entries)


async def test_the_customer_can_stop_payments_again_later(
    client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    """A stop that the app sends again late has the same effect, which is the safer mistake."""
    await stop(client, customer)
    await allow(analyst, customer)
    await stop(client, customer)
    assert (await pay(client, customer))["outcome"] == "block"
    assert [entry["stopped"] for entry in await history(analyst, customer)] == [True, False, True]


async def test_a_client_repeating_a_staff_stop_changes_nothing(
    client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    await pay(client, customer)
    stopped = (await staff_stop(analyst, customer)).json()
    assert (await stop(client, customer)).json()["stopped_at"] == stopped["created_at"]
    assert await history(analyst, customer) == [stopped]


async def test_an_account_only_seen_as_a_payee_can_be_stopped(
    client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    await pay(client, f"cust_{uuid4()}", payee_id=customer)
    assert (await staff_stop(analyst, customer)).status_code == 201
    assert (await pay(client, customer))["outcome"] == "block"


async def test_two_staff_at_once_make_one_change(
    client: AsyncClient, analyst: AsyncClient, admin: AsyncClient, customer: str
) -> None:
    await pay(client, customer)
    stops = await asyncio.gather(staff_stop(analyst, customer), staff_stop(admin, customer))
    assert sorted(response.status_code for response in stops) == [201, 409]
    allows = await asyncio.gather(allow(analyst, customer), allow(admin, customer))
    assert sorted(response.status_code for response in allows) == [201, 409]
    assert len(await history(analyst, customer)) == 2


async def test_staff_actions_need_a_session_and_a_known_account(
    client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    for action, body in [("stop-payments", None), ("allow-payments", {"note": "x"})]:
        path = f"/api/accounts/{customer}/{action}"
        assert (await client.post(path, json=body)).status_code == 401
        with_key = await client.post(path, json=body, headers={"X-API-Key": API_KEY})
        assert with_key.status_code == 401
        assert (await analyst.post(path, json=body)).status_code == 404
        elsewhere = {"Origin": "https://evil.example"}
        assert (await analyst.post(path, json=body, headers=elsewhere)).status_code == 403


@pytest.mark.parametrize(
    "body", [None, {}, {"note": " "}, {"note": "x" * 2001}, {"note": "a\x00"}, {"note": None}]
)
async def test_allowing_payments_needs_a_note(
    client: AsyncClient, analyst: AsyncClient, customer: str, body: dict[str, Any] | None
) -> None:
    await stop(client, customer)
    response = await analyst.post(f"/api/accounts/{customer}/allow-payments", json=body)
    assert response.status_code == 422
    assert (await pay(client, customer))["outcome"] == "block"


# --- Payments that were already held ---


async def test_a_held_payment_waits_until_payments_are_allowed(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    later, never = [await held_case(client, analyst, customer) for _ in range(2)]

    async def stopped() -> bool:
        """What the case page says."""
        found: bool = (await analyst.get(f"/api/cases/{later}")).json()["payments_stopped"]
        return found

    assert not await stopped()
    await stop(client, customer)
    assert await stopped()

    refused = await analyst.post(f"/api/cases/{later}/approve")
    assert refused.status_code == 409
    assert refused.json()["detail"].startswith("This customer's payments are stopped.")
    case = (await analyst.get(f"/api/cases/{later}")).json()
    assert (case["status"], case["transaction"]["reviews"]) == ("open", [])
    assert await count(app, Transfer, customer) == 0

    # Turning a payment down is always fine.
    assert (await analyst.post(f"/api/cases/{never}/reject")).status_code == 200
    # A case that is resolved already says so, stopped or not.
    again = await analyst.post(f"/api/cases/{never}/approve")
    assert again.json()["detail"] == "Someone has already resolved this case."

    await allow(analyst, customer)
    assert not await stopped()
    assert (await analyst.post(f"/api/cases/{later}/approve")).status_code == 200
    assert await count(app, Transfer, customer) == 1


async def test_approving_during_a_stop_is_refused(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    case_id = await held_case(client, analyst, customer)
    async with holding(app, customer) as session:
        await save_stop(session, customer)
        approving = asyncio.create_task(analyst.post(f"/api/cases/{case_id}/approve"))
        assert await still_waiting(approving)
    assert (await approving).status_code == 409
    assert await count(app, Transfer, customer) == 0


# --- Rule tests ---


async def test_rule_tests_leave_stopped_payments_out(
    client: AsyncClient, admin: AsyncClient, customer: str
) -> None:
    """Whatever the rules said, they would have been blocked."""
    amount = 1_950_007  # no other test uses it
    rule_id = (await admin.get("/api/rules")).json()[0]["id"]
    tests = [draft(amount), draft(amount, rule_id=rule_id)]
    # Without the rule that is edited, other tests' payments may change too.
    others = [(await run(admin, test))["changed"] for test in tests]
    await send(client, customer, amount_paise=amount)
    await stop(client, customer)
    await send(client, customer, amount_paise=amount)
    for test, before in zip(tests, others, strict=True):
        result = await run(admin, test)
        assert (result["matched"], result["changed"] - before) == (1, 1)
        assert result["changes"][0]["before"] == "allow"
        assert result["verdicts"]["matched_waiting"] == 0
