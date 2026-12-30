"""Clients say how extra checks ended, and are told whether the payment may go ahead."""

import asyncio
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rate_limit import RateLimiter
from app.models import Case, Customer, CustomerDevice, ExtraCheck, Transfer
from tests.conftest import API_KEY
from tests.test_accounts import facts, new_account
from tests.test_dashboard_api import HELD_AMOUNT, send
from tests.test_payment_reviews import detail, new_api_key, report
from tests.test_payment_stops import allow, count, holding, pay, save_stop, still_waiting, stop
from tests.test_rate_limit import Clock

pytestmark = pytest.mark.usefixtures("seeded")

# In paise. Enough for the "High amount" rule, which asks for an extra check.
LARGE = 6_000_000
RESULTS = ("passed", "failed", "no_answer")


@pytest.fixture
async def customer(app: FastAPI, client: AsyncClient) -> str:
    """They have used their device for a while, so a large payment from it isn't held."""
    name = new_account()
    await send(client, name, "login", success=True)
    async with AsyncSession(app.state.engine) as session, session.begin():
        found = select(Customer.id).where(Customer.external_ref == name).scalar_subquery()
        await session.execute(
            update(CustomerDevice)
            .where(CustomerDevice.customer_id == found)
            .values(first_seen_at=func.now() - timedelta(days=30))
        )
    return name


async def challenged(client: AsyncClient, customer: str, payee: str = "payee_1") -> str:
    answer = await pay(client, customer, amount_paise=LARGE, payee_id=payee)
    assert answer["outcome"] == "challenge"
    decision_id: str = answer["decision_id"]
    return decision_id


async def ended(
    client: AsyncClient, decision_id: str, result: str, api_key: str = API_KEY
) -> Response:
    return await client.post(
        "/v1/check-results",
        json={"decision_id": decision_id, "result": result},
        headers={"X-API-Key": api_key},
    )


async def go_ahead(client: AsyncClient, decision_id: str, result: str = "passed") -> bool:
    response = await ended(client, decision_id, result)
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["decision_id"], body["result"]) == (decision_id, result)
    answer: bool = body["go_ahead"]
    return answer


# --- What a result does ---


@pytest.mark.parametrize("result", RESULTS)
async def test_only_a_passed_check_lets_the_money_go(
    app: FastAPI, client: AsyncClient, customer: str, result: str
) -> None:
    """The next payments by both accounts show what counts as sent and received."""
    payee, other = new_account(), new_account()
    decision_id = await challenged(client, customer, payee)

    async def money() -> tuple[int, int, int]:
        """Paise the payee received and from how many people, and paise the customer sent."""
        received = await facts(app, await send(client, payee, amount_paise=1, payee_id=other))
        sent = await facts(app, await send(client, customer, amount_paise=1, payee_id=customer))
        return (
            received["received_24h_paise"],
            received["senders_24h"],
            sent["sent_to_new_payees_24h_paise"],
        )

    # Until the client says how it ended, it counts as sent.
    assert await money() == (LARGE, 1, LARGE)
    passed = result == "passed"
    assert await go_ahead(client, decision_id, result) is passed
    assert await money() == ((LARGE, 1, LARGE) if passed else (0, 0, 0))


@pytest.mark.parametrize("result", RESULTS)
async def test_a_result_is_not_a_verdict(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str, result: str
) -> None:
    """Honest people mistype codes and give up too. And the decision itself never changes."""
    decision_id = await challenged(client, customer)
    before = await detail(analyst, decision_id)
    await go_ahead(client, decision_id, result)
    assert await detail(analyst, decision_id) == before
    assert (before["outcome"], before["reviews"]) == ("challenge", [])
    assert await count(app, Case, customer) == 0
    # The client can still say what it was.
    assert (await report(client, decision_id, "fraud")).status_code == 200


async def test_a_payment_that_failed_its_check_is_not_usual(
    app: FastAPI, client: AsyncClient, customer: str
) -> None:
    payee = new_account()
    failed, passed = [await challenged(client, customer, payee) for _ in range(2)]
    await go_ahead(client, failed, "failed")

    async def next_payment() -> tuple[int, int]:
        found = await facts(app, await send(client, customer, amount_paise=1, payee_id=payee))
        return found["new_payee"], found["earlier_payments_90d"]

    async def days_pass(decision_id: str) -> None:
        async with AsyncSession(app.state.engine) as session, session.begin():
            await session.execute(
                update(Transfer)
                .where(Transfer.decision_id == decision_id)
                .values(moved_at=func.now() - timedelta(days=3))
            )

    await days_pass(failed)
    assert await next_payment() == (1, 0)
    await go_ahead(client, passed)
    await days_pass(passed)
    assert await next_payment() == (0, 1)


async def test_a_customer_who_tries_again_makes_a_new_payment(
    app: FastAPI, client: AsyncClient, customer: str
) -> None:
    key = f"first-{customer}"
    first = await pay(client, customer, amount_paise=LARGE, key=key)
    assert not await go_ahead(client, first["decision_id"], "failed")
    # A repeat of the first request is still about the first payment.
    assert await pay(client, customer, amount_paise=LARGE, key=key) == first
    assert await go_ahead(client, await challenged(client, customer))
    assert await count(app, Transfer, customer) == 1


async def test_paying_yourself_can_be_checked_too(client: AsyncClient, customer: str) -> None:
    """It never counts as money sent, so there is nothing to take back."""
    assert not await go_ahead(client, await challenged(client, customer, customer), "failed")


# --- Once and for all ---


@pytest.mark.parametrize("result", RESULTS)
async def test_the_first_result_is_final(
    app: FastAPI, client: AsyncClient, customer: str, result: str
) -> None:
    decision_id = await challenged(client, customer)
    first = await ended(client, decision_id, result)
    moved = await count(app, Transfer, customer)
    # Again, as after a lost answer.
    assert (await ended(client, decision_id, result)).text == first.text
    for other in RESULTS:
        if other != result:
            refused = await ended(client, decision_id, other)
            assert refused.status_code == 409
            assert refused.json()["detail"].startswith("This check already ended")
    assert (await ended(client, decision_id, result)).text == first.text
    assert await count(app, Transfer, customer) == moved == (result == "passed")


async def test_results_sent_together_are_saved_once(
    app: FastAPI, client: AsyncClient, customer: str
) -> None:
    decision_id = await challenged(client, customer)
    answers = await asyncio.gather(*(ended(client, decision_id, result) for result in RESULTS * 4))
    saved = [answer for answer in answers if answer.status_code == 200]
    assert {answer.status_code for answer in answers} == {200, 409}
    assert len(saved) == 4
    assert len({answer.text for answer in saved}) == 1
    went_ahead = saved[0].json()["go_ahead"]
    assert await count(app, Transfer, customer) == went_ahead
    async with AsyncSession(app.state.engine) as session:
        check = await session.get_one(ExtraCheck, decision_id)
    assert (check.result, check.went_ahead) == (saved[0].json()["result"], went_ahead)


# --- The customer stops their payments ---


async def test_a_stop_during_the_check_holds_the_money_back(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    decision_id = await challenged(client, customer)
    assert (await stop(client, customer)).status_code == 200
    assert await go_ahead(client, decision_id, "passed") is False
    assert await count(app, Transfer, customer) == 0
    # It stays that way, like a payment that was blocked.
    await allow(analyst, customer)
    assert await go_ahead(client, decision_id, "passed") is False
    assert await go_ahead(client, await challenged(client, customer)) is True


async def test_a_stop_after_the_check_changes_nothing(
    app: FastAPI, client: AsyncClient, customer: str
) -> None:
    """The money had gone. A lost answer that is asked for again must not say otherwise."""
    decision_id = await challenged(client, customer)
    assert await go_ahead(client, decision_id)
    await stop(client, customer)
    assert await go_ahead(client, decision_id)
    assert await count(app, Transfer, customer) == 1


async def test_a_result_sent_during_a_stop_waits_for_it(
    app: FastAPI, client: AsyncClient, customer: str
) -> None:
    decision_id = await challenged(client, customer)
    async with holding(app, customer) as session:
        await save_stop(session, customer)
        ending = asyncio.create_task(go_ahead(client, decision_id))
        assert await still_waiting(ending)
    assert await ending is False


async def test_a_result_and_a_stop_sent_together(
    app: FastAPI, client: AsyncClient, customer: str
) -> None:
    """Whichever comes first, a payment never goes ahead after the stop was confirmed."""
    ids = [await challenged(client, customer) for _ in range(9)]
    answers = await asyncio.gather(
        *(ended(client, decision_id, "passed") for decision_id in ids[:5]),
        stop(client, customer),
        *(ended(client, decision_id, "passed") for decision_id in ids[5:]),
    )
    bodies = [answer.json() for answer in answers]
    stopped_at = datetime.fromisoformat(bodies.pop(5)["stopped_at"])
    for body in bodies:
        before_the_stop = datetime.fromisoformat(body["reported_at"]) < stopped_at
        assert body["go_ahead"] is before_the_stop
    assert await count(app, Transfer, customer) == sum(body["go_ahead"] for body in bodies)


# --- Clients ---


async def test_only_challenged_payments_have_a_result(
    app: FastAPI, client: AsyncClient, customer: str
) -> None:
    allowed = await send(client, customer)
    held = (await pay(client, new_account(), amount_paise=HELD_AMOUNT))["decision_id"]
    login = await send(client, customer, "login", success=True)
    for decision_id in (allowed, held, login):
        response = await ended(client, decision_id, "failed")
        assert response.status_code == 422
        assert response.json()["detail"].startswith("Only a payment that was challenged")
    # Nothing was taken back.
    assert await count(app, Transfer, customer) == 1


async def test_a_client_reports_only_its_own_payments(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    decision_id = await challenged(client, customer)
    stranger = await new_api_key(app)
    for unknown in (
        await ended(client, decision_id, "failed", api_key=stranger),
        await ended(client, str(uuid4()), "failed"),
    ):
        assert unknown.status_code == 404
    assert (await ended(client, decision_id, "failed", api_key="wrong")).status_code == 401
    # Signed-in staff use the dashboard, not the clients' API.
    body = {"decision_id": decision_id, "result": "failed"}
    assert (await analyst.post("/v1/check-results", json=body)).status_code == 401
    assert await count(app, Transfer, customer) == 1


@pytest.mark.parametrize(
    "changes",
    [
        {"result": None},
        {"result": "PASSED"},
        {"result": "approved"},
        {"decision_id": "1"},
        {"decision_id": None},
        {"go_ahead": True},  # that's for RiskShield to say
    ],
)
async def test_invalid_results_are_rejected(client: AsyncClient, changes: dict[str, Any]) -> None:
    body = {"decision_id": str(uuid4()), "result": "passed", **changes}
    response = await client.post("/v1/check-results", json=body, headers={"X-API-Key": API_KEY})
    assert response.status_code == 422


async def test_nothing_else_uses_up_the_limit_for_results(
    app: FastAPI, client: AsyncClient, customer: str
) -> None:
    decision_id = await challenged(client, customer)
    clock = Clock()
    for limiter in ("rate_limiter", "report_limiter", "stop_limiter"):
        setattr(app.state, limiter, RateLimiter(1, clock))
    app.state.check_limiter = RateLimiter(2, clock)
    headers = {"X-API-Key": API_KEY, "Idempotency-Key": "x"}
    payment = {"type": "signup", "customer_id": "c", "device_id": "d"}
    bodies: dict[str, dict[str, Any]] = {
        "/v1/decisions": {**payment, "occurred_at": "2026-01-01T10:00:00Z"},
        "/v1/reports": {"decision_id": str(uuid4()), "verdict": "fraud"},
        "/v1/payment-stops": {"customer_id": new_account()},
    }

    async def statuses(path: str) -> list[int]:
        return [
            (await client.post(path, json=bodies[path], headers=headers)).status_code
            for _ in range(2)
        ]

    for path in bodies:
        assert (await statuses(path))[1] == 429
    results = [await ended(client, decision_id, "passed") for _ in range(3)]
    assert [result.status_code for result in results] == [200, 200, 429]
    assert results[-1].headers["retry-after"] == "1"
    # And the other way around: a flood of results leaves room for the rest.
    clock.seconds += 1
    await asyncio.gather(*(ended(client, decision_id, "passed") for _ in range(4)))
    assert (await stop(client, customer)).status_code == 200
