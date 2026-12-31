import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from pydantic import SecretStr
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.security import hash_api_key
from app.main import create_app
from app.models import ApiKey, Case, Customer, CustomerDevice, Decision, Event, Rule
from app.rules.counters import COUNTING_SINCE_KEY
from tests.conftest import API_KEY

pytestmark = pytest.mark.usefixtures("seeded")

RUPEE = 100


class Sender:
    """Sends events for one new customer on one new device, unless told otherwise."""

    def __init__(self, app: FastAPI, client: AsyncClient) -> None:
        self.app = app
        self.client = client
        self.customer = f"cust_{uuid4()}"
        self.device = f"dev_{uuid4()}"

    async def send(
        self, type: str = "payment", key: str | None = None, api_key: str = API_KEY, **fields: Any
    ) -> Response:
        defaults: dict[str, dict[str, Any]] = {
            "payment": {"amount_paise": 100 * RUPEE, "payee_id": "payee_1"},
            "login": {"success": True},
            "signup": {},
            "promo": {"promo_code": "WELCOME50"},
        }
        body = {
            "type": type,
            "customer_id": self.customer,
            "device_id": self.device,
            "occurred_at": "2026-01-01T10:00:00Z",
            **defaults.get(type, {}),
            **fields,
        }
        return await self.client.post(
            "/v1/decisions",
            json=body,
            headers={"X-API-Key": api_key, "Idempotency-Key": key or str(uuid4())},
        )

    async def outcome(self, type: str = "payment", **fields: Any) -> tuple[str, list[str]]:
        response = await self.send(type, **fields)
        assert response.status_code == 200, response.text
        body = response.json()
        return body["outcome"], [reason["rule"] for reason in body["reasons"]]

    async def age_device(self, age: timedelta) -> None:
        """Make the customer's device look older."""
        async with AsyncSession(self.app.state.engine) as session, session.begin():
            customer = select(Customer.id).where(Customer.external_ref == self.customer)
            await session.execute(
                update(CustomerDevice)
                .where(CustomerDevice.customer_id == customer.scalar_subquery())
                .values(first_seen_at=func.now() - age)
            )

    async def count(self, model: Any) -> int:
        """How many events, decisions or cases this customer has."""
        query = select(func.count(model.id))
        if model is Case:
            query = query.join(Decision, Decision.id == Case.decision_id)
        if model is not Event:
            query = query.join(Event, Event.id == Decision.event_id)
        query = query.join(Customer).where(Customer.external_ref == self.customer)
        async with AsyncSession(self.app.state.engine) as session:
            return await session.scalar(query) or 0


@pytest.fixture(params=["redis", "postgres"])
async def sender(
    request: pytest.FixtureRequest, settings: Settings, migrated: None
) -> AsyncIterator[Sender]:
    """Every test here runs twice: counting in Redis, then with Redis down."""
    if request.param == "postgres":
        settings = settings.model_copy(update={"redis_url": "redis://127.0.0.1:1/0"})
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app), base_url="http://test") as client,
    ):
        if request.param == "redis":
            await app.state.redis.set(COUNTING_SINCE_KEY, 0)  # as if running for a long time
        yield Sender(app, client)


# --- The five starter rules, just below and at each limit ---


async def test_ordinary_payment_is_allowed_without_a_case(sender: Sender) -> None:
    assert await sender.outcome() == ("allow", [])
    assert await sender.count(Decision) == 1
    assert await sender.count(Case) == 0


async def test_new_device_with_large_amount_is_held(sender: Sender) -> None:
    assert await sender.outcome(amount_paise=20_000 * RUPEE - 1) == ("allow", [])
    response = await sender.send(amount_paise=20_000 * RUPEE)
    assert response.json()["outcome"] == "hold"
    assert response.json()["reasons"] == [
        {
            "rule": "New device, large amount",
            "outcome": "hold",
            "message": "Device first used less than an hour ago, amount ₹20,000",
        }
    ]
    assert await sender.count(Case) == 1


async def test_known_device_with_large_amount_is_allowed(sender: Sender) -> None:
    await sender.outcome("login")
    await sender.age_device(timedelta(hours=23, minutes=30))
    assert (await sender.outcome(amount_paise=20_000 * RUPEE))[0] == "hold"
    await sender.age_device(timedelta(hours=24, minutes=1))
    assert await sender.outcome(amount_paise=20_000 * RUPEE) == ("allow", [])


async def test_high_amount_is_challenged(sender: Sender) -> None:
    await sender.outcome("login")
    await sender.age_device(timedelta(days=30))
    assert await sender.outcome(amount_paise=50_000 * RUPEE - 1) == ("allow", [])
    assert await sender.outcome(amount_paise=50_000 * RUPEE) == ("challenge", ["High amount"])
    assert await sender.count(Case) == 0


async def test_payment_after_five_failed_logins_is_held(sender: Sender) -> None:
    for _ in range(4):
        await sender.outcome("login", success=False)
    await sender.outcome("login", success=True)
    assert await sender.outcome() == ("allow", [])
    assert await sender.outcome("login", success=False) == ("allow", [])
    assert await sender.outcome() == ("hold", ["Repeated failed logins"])


async def test_fifth_account_on_one_device_cannot_use_a_promo(sender: Sender) -> None:
    results = []
    for number in range(5):
        sender.customer = f"cust_{number}_{uuid4()}"
        results.append((await sender.outcome("promo"))[0])
    assert results == ["allow"] * 4 + ["block"]
    assert await sender.count(Case) == 0  # only payments are reviewed


async def test_one_account_using_many_promos_is_not_many_accounts(sender: Sender) -> None:
    assert [(await sender.outcome("promo"))[0] for _ in range(6)] == ["allow"] * 6


async def test_eleventh_payment_in_ten_minutes_is_blocked(sender: Sender) -> None:
    results = [(await sender.outcome())[0] for _ in range(11)]
    assert results == ["allow"] * 10 + ["block"]
    assert await sender.count(Case) == 1


async def test_parallel_payments_cannot_slip_past_the_limit(sender: Sender) -> None:
    results = await asyncio.gather(*(sender.outcome() for _ in range(14)))
    assert sorted(outcome for outcome, _ in results) == ["allow"] * 10 + ["block"] * 4


async def test_strongest_rule_wins_and_all_reasons_are_returned(sender: Sender) -> None:
    for _ in range(10):
        await sender.outcome()
    outcome, reasons = await sender.outcome(amount_paise=60_000 * RUPEE)
    assert outcome == "block"
    assert reasons == ["Too many payments", "New device, large amount", "High amount"]


# --- Idempotency ---


async def test_retry_returns_the_first_decision_and_counts_once(sender: Sender) -> None:
    key = str(uuid4())
    first = await sender.send(key=key, amount_paise=20_000 * RUPEE)
    assert first.json()["outcome"] == "hold"
    for _ in range(12):
        retry = await sender.send(key=key, amount_paise=20_000 * RUPEE)
        assert retry.status_code == 200
        assert retry.json() == first.json()
    assert await sender.count(Event) == 1
    assert await sender.count(Case) == 1
    assert await sender.outcome() == ("allow", [])


async def test_parallel_retries_create_one_decision(sender: Sender) -> None:
    key = str(uuid4())
    responses = await asyncio.gather(*(sender.send(key=key) for _ in range(8)))
    assert {response.status_code for response in responses} == {200}
    assert len({response.json()["decision_id"] for response in responses}) == 1
    assert await sender.count(Event) == 1


async def test_reused_key_with_a_different_body_is_refused(sender: Sender) -> None:
    key = str(uuid4())
    await sender.send(key=key)
    assert (await sender.send(key=key, amount_paise=1)).status_code == 409
    assert await sender.count(Event) == 1


async def test_same_moment_in_another_time_zone_is_the_same_request(sender: Sender) -> None:
    key = str(uuid4())
    await sender.send(key=key, occurred_at="2026-01-01T10:00:00Z")
    again = await sender.send(key=key, occurred_at="2026-01-01T15:30:00+05:30")
    assert again.status_code == 200


# --- Access and validation. One counting mode is enough for these. ---

redis_only = pytest.mark.parametrize("sender", ["redis"], indirect=True)


@redis_only
async def test_api_key_is_required_and_must_be_active(sender: Sender) -> None:
    assert (await sender.client.post("/v1/decisions", json={})).status_code == 401
    assert (await sender.send(api_key="wrong")).status_code == 401
    assert (await sender.send(api_key=hash_api_key(API_KEY))).status_code == 401

    other = SecretStr(str(uuid4()))
    async with AsyncSession(sender.app.state.engine) as session, session.begin():
        key = ApiKey(name=str(uuid4()), key_hash=hash_api_key(other.get_secret_value()))
        session.add(key)
        await session.flush()
        key_id = key.id
    assert (await sender.send(api_key=other.get_secret_value())).status_code == 200
    async with AsyncSession(sender.app.state.engine) as session, session.begin():
        await session.execute(update(ApiKey).where(ApiKey.id == key_id).values(is_active=False))
    assert (await sender.send(api_key=other.get_secret_value())).status_code == 401


@redis_only
@pytest.mark.parametrize("key", ["", "has space", "x" * 256])
async def test_idempotency_key_is_validated(sender: Sender, key: str) -> None:
    body = {"type": "signup", "customer_id": "c", "device_id": "d", "occurred_at": "2026-01-01"}
    headers = {"X-API-Key": API_KEY}
    if key:
        headers["Idempotency-Key"] = key
    response = await sender.client.post("/v1/decisions", json=body, headers=headers)
    assert response.status_code == 422
    assert ["header", "idempotency-key"] in [
        [part.lower() for part in error["loc"]] for error in response.json()["detail"]
    ]


@redis_only
@pytest.mark.parametrize(
    "fields",
    [
        {"type": "refund"},
        {"amount_paise": 0},
        {"amount_paise": -100},
        {"amount_paise": 100.5},
        {"amount_paise": "100"},
        {"amount_paise": 10**12 + 1},
        {"amount_paise": None},
        {"customer_id": ""},
        {"customer_id": "a b"},
        {"customer_id": "x" * 101},
        {"payee_id": "a\x00b"},
        {"occurred_at": "2026-01-01T10:00:00"},
        {"occurred_at": "0001-01-01T00:00:00+05:30"},
        {"occurred_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat()},
        {"ip": "999.1.1.1"},
        {"promo_code": "WELCOME50"},
        {"type": "login", "success": "yes"},
    ],
)
async def test_invalid_events_are_rejected(sender: Sender, fields: dict[str, Any]) -> None:
    assert (await sender.send(**fields)).status_code == 422
    assert await sender.count(Event) == 0


@redis_only
async def test_disabled_rule_has_no_effect(sender: Sender) -> None:
    async def set_enabled(enabled: bool) -> None:
        async with AsyncSession(sender.app.state.engine) as session, session.begin():
            await session.execute(
                update(Rule).where(Rule.name == "New device, large amount").values(enabled=enabled)
            )

    await set_enabled(False)
    try:
        assert await sender.outcome(amount_paise=20_000 * RUPEE) == ("allow", [])
    finally:
        await set_enabled(True)


@redis_only
async def test_a_changed_rule_counts_from_the_next_event(sender: Sender) -> None:
    """Even without a new version, as after restoring a backup."""

    async def set_limit(rupees: int) -> None:
        condition = {"all": [{"field": "amount_paise", "op": "gte", "value": rupees * RUPEE}]}
        async with AsyncSession(sender.app.state.engine) as session, session.begin():
            await session.execute(
                update(Rule).where(Rule.name == "High amount").values(condition=condition)
            )

    assert await sender.outcome(amount_paise=9_000 * RUPEE) == ("allow", [])
    await set_limit(9_000)
    try:
        assert await sender.outcome(amount_paise=9_000 * RUPEE) == ("challenge", ["High amount"])
    finally:
        await set_limit(50_000)
    assert await sender.outcome(amount_paise=9_000 * RUPEE) == ("allow", [])


@redis_only
async def test_decision_keeps_the_facts_and_rule_version_it_used(sender: Sender) -> None:
    body = (await sender.send(amount_paise=20_000 * RUPEE, ip="203.0.113.7")).json()
    async with AsyncSession(sender.app.state.engine) as session:
        decision = await session.get_one(Decision, body["decision_id"])
        event = await session.get_one(Event, decision.event_id)
    assert decision.facts == {
        "amount_paise": 20_000 * RUPEE,
        "device_age_hours": 0,
        "payments_10m": 1,
        "failed_logins_30m": 0,
        "accounts_on_device_24h": 1,
        "senders_24h": 0,
        "received_24h_paise": 0,
        "passed_on_percent_24h": 0,
        "payer_cleared": 0,
        "confirmed_mule": 0,
        "new_payee": 1,
        "sent_to_new_payees_24h_paise": 20_000 * RUPEE,
        "times_largest_payment_90d": 0,
        "earlier_payments_90d": 0,
        "checks_not_passed_24h": 0,
        "fraud_device": 0,
        "others_with_fraud_on_device_30d": 0,
    }
    assert decision.reasons[0]["rule_version"] == 1
    assert str(event.ip) == "203.0.113.7"
    assert decision.latency_ms and decision.latency_ms > 0
