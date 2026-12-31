"""The Devices list and a device's own page."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Customer, CustomerDevice, Decision, Device, DeviceReview, Event
from app.services import device_pages
from tests.conftest import API_KEY
from tests.test_dashboard_api import send
from tests.test_devices import fraud, new_customer, review
from tests.test_payment_reviews import mark, report
from tests.test_payment_stops import pay

pytestmark = pytest.mark.usefixtures("seeded")


@pytest.fixture
def device() -> str:
    return f"dev_{uuid4()}"


async def read(staff: AsyncClient, path: str = "", **params: Any) -> dict[str, Any]:
    response = await staff.get(f"/api/devices{path}", params=params)
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


async def listed(staff: AsyncClient, starts_with: str, **params: Any) -> list[str]:
    """What the end of each listed ID is. All of them start the same, so that no others show up."""
    page = await read(staff, device=starts_with, **params)
    assert page["total"] == len(page["items"])
    return [item["device_id"].removeprefix(starts_with) for item in page["items"]]


async def first_used(app: FastAPI, customer: str, ago: timedelta) -> None:
    async with AsyncSession(app.state.engine) as session, session.begin():
        await session.execute(
            update(CustomerDevice)
            .where(CustomerDevice.customer_id == Customer.id, Customer.external_ref == customer)
            .values(first_seen_at=func.now() - ago)
        )


async def age_payment(app: FastAPI, decision_id: str, ago: timedelta) -> None:
    event = select(Decision.event_id).where(Decision.id == decision_id).scalar_subquery()
    async with AsyncSession(app.state.engine) as session, session.begin():
        await session.execute(
            update(Event).where(Event.id == event).values(received_at=func.now() - ago)
        )


async def end_clearing(app: FastAPI, device: str) -> None:
    async with AsyncSession(app.state.engine) as session, session.begin():
        await session.execute(
            update(DeviceReview)
            .where(DeviceReview.device_id == Device.id, Device.external_ref == device)
            .where(DeviceReview.expires_at.is_not(None))
            .values(expires_at=func.now())
        )


# --- A device's own page ---


async def test_the_page_shows_who_used_the_device_and_what_was_fraud(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, admin: AsyncClient, device: str
) -> None:
    victim, looker, last = new_customer(), new_customer(), new_customer()
    await fraud(client, device, victim)
    twice = await fraud(client, device, victim)
    assert (await mark(analyst, twice, "fraud")).status_code == 201  # confirms the report
    await pay(client, victim, device_id=device)
    await send(client, looker, "login", success=True, device_id=device)
    genuine = await fraud(client, device, last)
    await mark(analyst, genuine, "genuine")
    # Something else they did, on another device.
    await fraud(client, f"dev_{uuid4()}", looker)

    detail = await read(analyst, f"/{device}")
    now = datetime.now(UTC)
    for used in (detail, *detail["used_by"]):
        first, latest = (
            datetime.fromisoformat(used.pop(name)) for name in ("first_used_at", "last_used_at")
        )
        assert now - timedelta(minutes=1) < first <= latest <= now
    assert detail == {
        "device_id": device,
        "verdict": None,
        "customers": 3,
        "customers_with_fraud_30d": 1,
        "long_time_customers": 0,
        # The most fraud first, then whoever used it last.
        "used_by": [
            {"customer_id": victim, "payments": 3, "fraud_payments": 2},
            {"customer_id": last, "payments": 1, "fraud_payments": 0},
            {"customer_id": looker, "payments": 0, "fraud_payments": 0},
        ],
        "reviews": [],
    }

    marked = (await review(analyst, device, note="First")).json()
    cleared = (await review(admin, device, "cleared", "Second")).json()
    detail = await read(analyst, f"/{device}")
    assert (detail["verdict"], detail["reviews"]) == ("cleared", [cleared, marked])
    await end_clearing(app, device)
    detail = await read(analyst, f"/{device}")
    assert (detail["verdict"], len(detail["reviews"])) == (None, 2)


async def test_customers_of_more_than_30_days_may_own_the_device(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, device: str
) -> None:
    owner, thief = new_customer(), new_customer()
    for customer in (owner, thief):
        await pay(client, customer, device_id=device)
    day, minute = timedelta(days=1), timedelta(minutes=1)
    await first_used(app, owner, 30 * day + minute)
    await first_used(app, thief, 30 * day - minute)
    detail = await read(analyst, f"/{device}")
    assert detail["long_time_customers"] == 1
    assert detail["first_used_at"] == next(
        used["first_used_at"] for used in detail["used_by"] if used["customer_id"] == owner
    )


async def test_fraud_of_long_ago_shows_only_with_its_customer(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, device: str
) -> None:
    decision_id = await fraud(client, device)
    await age_payment(app, decision_id, timedelta(days=30, minutes=1))
    detail = await read(analyst, f"/{device}")
    assert detail["customers_with_fraud_30d"] == 0
    assert detail["used_by"][0]["fraud_payments"] == 1
    assert await listed(analyst, device) == []


async def test_only_some_customers_of_a_busy_device_are_shown(
    client: AsyncClient, analyst: AsyncClient, device: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(device_pages, "MOST_CUSTOMERS", 2)
    victim = new_customer()
    await fraud(client, device, victim)
    for _ in range(3):
        await pay(client, new_customer(), device_id=device)
    detail = await read(analyst, f"/{device}")
    assert (detail["customers"], len(detail["used_by"])) == (4, 2)
    assert detail["used_by"][0]["customer_id"] == victim


# --- The list ---


async def test_devices_can_be_found_by_state(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, device: str
) -> None:
    # In this order, because the newest come first among equals.
    for name in ("fine", "marked", "cleared", "expired", "fraud", "genuine", "many"):
        await pay(client, new_customer(), device_id=f"{device}_{name}")
    for name in ("cleared", "expired", "fraud", "many", "many"):
        await fraud(client, f"{device}_{name}")
    await mark(analyst, await fraud(client, f"{device}_genuine"), "genuine")
    await review(analyst, f"{device}_marked")
    for name in ("cleared", "expired"):
        # What counts is the latest verdict, and that a clearing runs out.
        await review(analyst, f"{device}_{name}")
        await review(analyst, f"{device}_{name}", "cleared")
    await end_clearing(app, f"{device}_expired")

    start = f"{device}_"
    suspect = ["many", "fraud", "expired", "marked"]
    assert await listed(analyst, start) == suspect
    assert await listed(analyst, start, show="suspect") == suspect
    assert await listed(analyst, start, show="unreviewed") == ["many", "fraud", "expired"]
    assert await listed(analyst, start, show="fraud") == ["marked"]
    assert await listed(analyst, start, show="cleared") == ["cleared"]
    everything = ["many", "fraud", "expired", "cleared", "genuine", "marked", "fine"]
    assert await listed(analyst, start, show="all") == everything

    # Page by page, in the same order.
    pages = [
        await read(analyst, device=start, show="all", page=page, page_size=3)
        for page in range(1, 5)
    ]
    assert [page["total"] for page in pages[:3]] == [7, 7, 7]
    items = [item["device_id"].removeprefix(start) for page in pages for item in page["items"]]
    assert items == everything


async def test_the_list_says_the_same_as_the_page(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, device: str
) -> None:
    owner = new_customer()
    await pay(client, owner, device_id=device)
    await first_used(app, owner, timedelta(days=99))
    await fraud(client, device)
    await fraud(client, device)
    await review(analyst, device)
    (item,) = (await read(analyst, device=device))["items"]
    assert (item["verdict"], item["customers"], item["customers_with_fraud_30d"]) == ("fraud", 3, 2)
    detail = await read(analyst, f"/{device}")
    assert item == {name: detail[name] for name in item}


async def test_a_search_matches_the_start_as_typed(
    client: AsyncClient, analyst: AsyncClient, device: str
) -> None:
    await pay(client, new_customer(), device_id=device)
    assert await listed(analyst, device[:-1], show="all") == [device[-1]]
    assert await listed(analyst, device[1:], show="all") == []
    assert await listed(analyst, "dev%", show="all") == []
    assert await listed(analyst, device) == []  # nothing is wrong with it


# --- Its payments ---


async def test_transactions_of_one_device(client: AsyncClient, analyst: AsyncClient) -> None:
    device = f"dev_{uuid4()}"
    customers = [new_customer(), new_customer()]
    first, second = [(await pay(client, who, device_id=device))["decision_id"] for who in customers]
    login = await send(client, customers[0], "login", success=True, device_id=device)
    # Neither the same customer elsewhere, nor a device whose ID starts the same.
    await pay(client, customers[0], device_id=f"dev_{uuid4()}")
    await pay(client, new_customer(), device_id=f"{device}0")
    await report(client, first)

    async def ids(**params: str) -> list[str]:
        response = await analyst.get("/api/transactions", params={"device": device} | params)
        assert response.status_code == 200, response.text
        page = response.json()
        assert page["total"] == len(page["items"])
        return [item["decision_id"] for item in page["items"]]

    assert await ids() == [login, second, first]
    assert await ids(type="payment") == [second, first]
    assert await ids(type="payment", verdict="fraud") == [first]
    assert await ids(customer=customers[1]) == [second]
    assert await ids(device=device[:-1]) == []
    assert await ids(device="nothing") == []


# --- Who and what ---


async def test_only_staff_can_look_at_devices(client: AsyncClient, device: str) -> None:
    await pay(client, new_customer(), device_id=device)
    for path in ("/api/devices", f"/api/devices/{device}"):
        assert (await client.get(path)).status_code == 401
        assert (await client.get(path, headers={"X-API-Key": API_KEY})).status_code == 401


async def test_an_unknown_device_has_no_page(analyst: AsyncClient, device: str) -> None:
    response = await analyst.get(f"/api/devices/{device}")
    assert response.status_code == 404
    assert response.json()["detail"] == "No event has come from this device."


@pytest.mark.parametrize(
    "query", ["show=mule", "page=0", "page_size=101", "device=%00", f"device={'x' * 101}"]
)
async def test_invalid_searches_are_refused(analyst: AsyncClient, query: str) -> None:
    assert (await analyst.get(f"/api/devices?{query}")).status_code == 422
    if query.startswith("device"):
        assert (await analyst.get(f"/api/transactions?{query}")).status_code == 422


async def test_reading_a_device_while_it_is_marked(
    client: AsyncClient, analyst: AsyncClient, device: str
) -> None:
    """The page is read in a few steps. Someone else's change in between must not break it."""
    await fraud(client, device)
    reads = asyncio.gather(*(read(analyst, f"/{device}") for _ in range(4)))
    await review(analyst, device)
    assert all(len(detail["used_by"]) == 1 for detail in await reads)
