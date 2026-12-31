"""How well payments were decided, compared with how they turned out."""

from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Customer, CustomerDevice, Decision, Event
from app.services import results as service
from tests.test_dashboard_api import HELD_AMOUNT, send
from tests.test_extra_checks import go_ahead
from tests.test_held_payments import answer, decided
from tests.test_payment_reviews import detail, mark, report
from tests.test_payment_stops import stop

pytestmark = pytest.mark.usefixtures("seeded")

CHALLENGED_AMOUNT = 6_000_000


@pytest.fixture(autouse=True)
async def empty_day(app: FastAPI) -> AsyncIterator[None]:
    """Move earlier tests' payments out of the last 24 hours, so totals can be exact."""
    async with AsyncSession(app.state.engine) as session, session.begin():
        await session.execute(
            update(Decision)
            .where(Decision.created_at > func.now() - timedelta(days=2))
            .values(created_at=func.now() - timedelta(days=2))
        )
    yield


def customer() -> str:
    return f"cust_{uuid4()}"


async def results(staff: AsyncClient, range: str = "24h") -> dict[str, Any]:
    response = await staff.get("/api/results", params={"range": range})
    assert response.status_code == 200, response.text
    found: dict[str, Any] = response.json()
    return found


def total(*amounts: int) -> dict[str, int]:
    return {"payments": len(amounts), "amount_paise": sum(amounts)}


async def resolve(client: AsyncClient, staff: AsyncClient, amount: int, action: str) -> str:
    """A held payment whose case is approved or rejected."""
    decision_id = await send(client, customer(), amount_paise=amount)
    case = (await staff.get(f"/api/transactions/{decision_id}")).json()["case"]
    assert (await staff.post(f"/api/cases/{case['id']}/{action}")).status_code == 200
    return decision_id


async def challenged(
    app: FastAPI,
    client: AsyncClient,
    amount: int,
    result: str | None = None,
    *,
    stops: bool = False,
) -> str:
    """From a device the customer has used for a while. Otherwise the payment is held."""
    payer = customer()
    await send(client, payer, "login", success=True)
    async with AsyncSession(app.state.engine) as session, session.begin():
        payer_id = select(Customer.id).where(Customer.external_ref == payer).scalar_subquery()
        await session.execute(
            update(CustomerDevice)
            .where(CustomerDevice.customer_id == payer_id)
            .values(first_seen_at=func.now() - timedelta(days=30))
        )
    decision_id = await send(client, payer, amount_paise=amount)
    if stops:
        await stop(client, payer)
    if result:
        assert await go_ahead(client, decision_id, result) is (result == "passed" and not stops)
    return decision_id


async def test_every_combination_is_counted_once(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient
) -> None:
    held, checked = HELD_AMOUNT, CHALLENGED_AMOUNT

    # Went through: fraud only if someone says so.
    await report(client, await send(client, customer(), amount_paise=101), "fraud")
    await report(client, await send(client, customer(), amount_paise=102), "genuine")
    await send(client, customer(), amount_paise=103)
    # Reported as fraud, then corrected. Only the latest verdict counts.
    corrected = await send(client, customer(), amount_paise=104)
    await report(client, corrected, "fraud")
    await mark(analyst, corrected, "genuine")

    # Given an extra check. Without a result, or if it was passed, the payment went through.
    await report(client, await challenged(app, client, checked + 1), "fraud")
    await challenged(app, client, checked + 2)
    await report(client, await challenged(app, client, checked + 3, "passed"), "fraud")
    await challenged(app, client, checked + 4, "passed")
    # Otherwise it was stopped, and somebody has to say what it was.
    await report(client, await challenged(app, client, checked + 5, "failed"), "fraud")
    await report(client, await challenged(app, client, checked + 6, "no_answer"), "fraud")
    await report(client, await challenged(app, client, checked + 7, "no_answer"), "genuine")
    await challenged(app, client, checked + 8, "failed")
    await challenged(app, client, checked + 9, "no_answer")
    # The customer stopped their payments during the check. A failed one was stopped by the check.
    await report(client, await challenged(app, client, checked + 10, "passed", stops=True), "fraud")
    await challenged(app, client, checked + 11, "passed", stops=True)
    await report(client, await challenged(app, client, checked + 12, "failed", stops=True), "fraud")

    # Held.
    await send(client, customer(), amount_paise=held + 1)  # waiting
    reported = await send(client, customer(), amount_paise=held + 2)
    await report(client, reported, "fraud")  # its case is still open
    await resolve(client, analyst, held + 3, "reject")
    await resolve(client, analyst, held + 4, "approve")
    approved = await resolve(client, analyst, held + 5, "approve")
    await report(client, approved, "fraud")  # staff let it go, and were wrong
    rejected = await resolve(client, analyst, held + 6, "reject")
    await mark(analyst, rejected, "genuine")
    # Staff let this one go too, but the customer stopped it before the payment system asked.
    released = await resolve(client, analyst, held + 8, "approve")
    await stop(client, (await detail(analyst, released))["customer_id"])
    assert await answer(client, released) == ("approved", False)
    await report(client, released, "fraud")

    # Blocked.
    mule = customer()
    await send(client, mule, "signup")
    await analyst.post(f"/api/accounts/{mule}/review", json={"verdict": "mule", "note": "x"})
    await report(client, await send(client, mule, amount_paise=105), "fraud")
    await send(client, mule, amount_paise=106)  # waiting
    # Approving one only says it was genuine. So this fraud was stopped after all.
    for amount in (109, 110):
        blocked = await send(client, mule, amount_paise=amount)
        await decided(analyst, blocked, "approve")
    await report(client, blocked, "fraud")

    # Blocked by the customer's own stop. The last is one that a rule would have held.
    stopped = customer()
    await stop(client, stopped)
    await report(client, await send(client, stopped, amount_paise=107), "fraud")
    await mark(analyst, await send(client, stopped, amount_paise=108), "genuine")
    await send(client, stopped, amount_paise=held + 7)

    found = await results(analyst)
    rules = {rule["name"]: rule for rule in found.pop("rules")}
    assert found.pop("half_decided_in_ms") > 0
    assert found.pop("almost_all_decided_in_ms") > 0
    assert found == {
        "payments": 30,
        "fraud_stopped": total(held + 2, held + 3, held + 8, 105, 110),
        "fraud_stopped_by_check": total(checked + 5, checked + 6, checked + 12),
        "fraud_passed_check": total(checked + 3),
        "fraud_check_unknown": total(checked + 1),
        "fraud_allowed": total(101),
        "fraud_approved": total(held + 5),
        "genuine": total(
            102, 103, 104, 109, checked + 2, checked + 4, checked + 7, held + 4, held + 6
        ),
        "genuine_stopped": total(held + 4, held + 6, checked + 7, 109),
        "waiting": total(held + 1, 106),
        "waiting_after_check": total(checked + 8, checked + 9),
        "stopped_by_customer": total(107, 108, held + 7, checked + 10, checked + 11),
        "stopped_by_customer_fraud": total(107, checked + 10),
    }

    def counts(name: str) -> tuple[int, int, int]:
        return rules[name]["fraud"], rules[name]["genuine"], rules[name]["waiting"]

    assert counts("New device, large amount") == (4, 2, 1)
    assert counts("High amount") == (6, 3, 3)
    assert counts("Confirmed mule") == (2, 1, 1)
    assert counts("Too many payments") == (0, 0, 0)  # on, but matched nothing
    # Only payments have verdicts, so other rules can't be judged.
    assert "Many accounts on one device" not in rules
    assert [rules[name]["outcome"] for name in ("High amount", "Confirmed mule")] == [
        "challenge",
        "block",
    ]


async def test_a_payment_counts_for_every_rule_it_matched(
    client: AsyncClient, analyst: AsyncClient
) -> None:
    # From a new device and over the high amount: held by one rule, challenged by the other.
    decision_id = await send(client, customer(), amount_paise=CHALLENGED_AMOUNT)
    await report(client, decision_id, "fraud")
    found = await results(analyst)
    assert (found["payments"], found["fraud_stopped"]["payments"]) == (1, 1)
    matched = {rule["name"]: rule["fraud"] for rule in found["rules"] if rule["fraud"]}
    assert matched == {"New device, large amount": 1, "High amount": 1}


async def test_a_rule_that_is_off_shows_only_if_it_matched(
    client: AsyncClient, admin: AsyncClient
) -> None:
    async def names() -> dict[str, bool]:
        return {rule["name"]: rule["enabled"] for rule in (await results(admin))["rules"]}

    name = f"Test {uuid4()}"
    condition = {"all": [{"field": "amount_paise", "op": "eq", "value": 654_321}]}
    rule = (
        await admin.post(
            "/api/rules",
            json={
                "name": name,
                "category": "transaction_fraud",
                "event_type": "payment",
                "condition": condition,
                "outcome": "block",
            },
        )
    ).json()
    status = f"/api/rules/{rule['id']}/status"
    try:
        assert (await names())[name] is True
        await admin.patch(status, json={"enabled": False})
        assert name not in await names()
        await admin.patch(status, json={"enabled": True})
        await send(client, customer(), amount_paise=654_321)
    finally:
        await admin.patch(status, json={"enabled": False})
    assert (await names())[name] is False


async def test_no_payments_means_no_figures(client: AsyncClient, analyst: AsyncClient) -> None:
    await send(client, customer(), "login", success=True)
    found = await results(analyst)
    assert found["payments"] == 0
    assert found["fraud_stopped"] == found["genuine"] == found["stopped_by_customer"] == total()
    assert found["half_decided_in_ms"] is None
    assert found["almost_all_decided_in_ms"] is None
    assert len(found["rules"]) == 11


async def test_decision_times_leave_out_other_events(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient
) -> None:
    ids = [await send(client, customer()) for _ in range(4)]
    login = await send(client, customer(), "login", success=True)
    async with AsyncSession(app.state.engine) as session, session.begin():
        for decision_id, latency in zip([*ids, login], [1.5, 2.5, 3.5, 40, 999], strict=True):
            await session.execute(
                update(Decision).where(Decision.id == decision_id).values(latency_ms=latency)
            )
    found = await results(analyst)
    # Times that really happened: 2 of the 4 took 2.5 ms or less, and all took 40 ms or less.
    assert (found["half_decided_in_ms"], found["almost_all_decided_in_ms"]) == (2.5, 40)


async def test_the_period_is_when_the_payment_was_decided(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient
) -> None:
    before = {range: await results(analyst, range) for range in ("24h", "7d", "30d", "all")}
    old = await send(client, customer(), amount_paise=500)
    async with AsyncSession(app.state.engine) as session, session.begin():
        await session.execute(
            update(Decision)
            .where(Decision.id == old)
            .values(created_at=func.now() - timedelta(days=10))
        )
    # Reported today, but it's about a payment from ten days ago.
    await report(client, old, "fraud")
    changes = {
        range: (await results(analyst, range))["fraud_allowed"]["payments"]
        - earlier["fraud_allowed"]["payments"]
        for range, earlier in before.items()
    }
    assert changes == {"24h": 0, "7d": 0, "30d": 1, "all": 1}
    default = (await analyst.get("/api/results")).json()
    assert default == await results(analyst, "30d")


async def test_totals_add_up_over_everything_the_tests_have_made(
    app: FastAPI, analyst: AsyncClient
) -> None:
    found = await results(analyst, "all")
    fraud = [name for name in found if name.startswith("fraud_")]
    assert len(fraud) == 6
    parts = (*fraud, "genuine", "waiting", "waiting_after_check", "stopped_by_customer")
    async with AsyncSession(app.state.engine) as session:
        payments, amount = (
            await session.execute(
                select(func.count(), func.sum(Event.amount_paise))
                .join(Decision, Decision.event_id == Event.id)
                .where(Event.type == "payment")
            )
        ).one()
    assert found["payments"] == payments
    assert sum(found[name]["payments"] for name in parts) == payments
    assert sum(found[name]["amount_paise"] for name in parts) == amount


async def test_invalid_periods_are_rejected(analyst: AsyncClient) -> None:
    assert (await analyst.get("/api/results?range=1y")).status_code == 422


async def test_a_slow_answer_gives_up(
    analyst: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def slow(session: AsyncSession, time_range: object) -> None:
        await session.execute(select(func.pg_sleep(2)))

    monkeypatch.setattr(service, "TIME_LIMIT_MS", 50)
    monkeypatch.setattr(service, "_measure", slow)
    response = await analyst.get("/api/results")
    assert response.status_code == 503
    assert "shorter time range" in response.json()["detail"]
