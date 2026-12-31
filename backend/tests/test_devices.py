"""Devices used for fraud: marking them, and what that means for the next payments."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog, Case, Decision, Device, DeviceReview, Event, PaymentReview
from tests.conftest import API_KEY
from tests.test_accounts import facts
from tests.test_dashboard_api import HELD_AMOUNT, send
from tests.test_payment_reviews import mark, report
from tests.test_payment_stops import count, pay

pytestmark = pytest.mark.usefixtures("seeded")

MARKED, RECENT = "Device used for fraud", "Recent fraud on this device"
ALLOWED: tuple[str, list[str]] = ("allow", [])
CHECKED = ("challenge", [RECENT])
BLOCKED = ("block", [MARKED])


def new_customer() -> str:
    return f"cust_{uuid4()}"


@pytest.fixture
async def device(client: AsyncClient) -> str:
    """One that a customer has paid with, and nothing was wrong."""
    device = f"dev_{uuid4()}"
    await pay(client, new_customer(), device_id=device)
    return device


async def review(
    staff: AsyncClient, device: str, verdict: str = "fraud", note: str = "Seen before"
) -> Response:
    return await staff.post(
        f"/api/devices/{device}/review", json={"verdict": verdict, "note": note}
    )


async def outcome(
    client: AsyncClient, device: str, customer: str | None = None, **changes: Any
) -> tuple[str, list[str]]:
    """What happens to a payment from the device, and the rules that say so."""
    answer = await pay(client, customer or new_customer(), device_id=device, **changes)
    return answer["outcome"], [reason["rule"] for reason in answer["reasons"]]


async def fraud(client: AsyncClient, device: str, customer: str | None = None) -> str:
    """A payment that was allowed, and then reported as fraud."""
    answer = await pay(client, customer or new_customer(), device_id=device)
    decision_id: str = answer["decision_id"]
    assert (await report(client, decision_id)).status_code == 200
    return decision_id


async def seen(app: FastAPI, client: AsyncClient, device: str, customer: str | None = None) -> Any:
    """What the rules saw about the device, in one more payment."""
    answer = await pay(client, customer or new_customer(), device_id=device)
    found = await facts(app, answer["decision_id"])
    return found["fraud_device"], found["others_with_fraud_on_device_30d"]


# --- Marked by staff ---


async def test_a_marked_device_is_blocked_for_everyone(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, device: str
) -> None:
    known, stranger = new_customer(), new_customer()
    assert await outcome(client, device, known) == ALLOWED
    response = await review(analyst, device)
    assert response.status_code == 201
    me = (await analyst.get("/api/auth/me")).json()["email"]
    given = response.json()
    assert datetime.fromisoformat(given.pop("created_at")) <= datetime.now(UTC)
    assert given == {
        "device_id": device,
        "verdict": "fraud",
        "note": "Seen before",
        "reviewed_by": me,
        "expires_at": None,
    }

    # At once, even for the smallest amount, and for customers who have used it before.
    assert await outcome(client, device, known, amount_paise=1) == BLOCKED
    answer = await pay(client, stranger, device_id=device)
    assert answer["reasons"][0]["message"] == "Device marked as used for fraud"
    assert await count(app, Case, stranger) == 1

    # It is about this device and about payments, so the customer can use another one.
    assert await outcome(client, f"dev_{uuid4()}", known) == ALLOWED
    login = await send(client, known, "login", success=True, device_id=device)
    assert not {"fraud_device", "others_with_fraud_on_device_30d"} & set(await facts(app, login))


async def test_the_latest_verdict_counts(
    client: AsyncClient, analyst: AsyncClient, admin: AsyncClient, device: str
) -> None:
    await review(analyst, device)
    cleared = await review(admin, device, "cleared", "A family's tablet")
    left = datetime.fromisoformat(cleared.json()["expires_at"]) - datetime.now(UTC)
    assert timedelta(days=29, hours=23) < left <= timedelta(days=30)
    assert await outcome(client, device) == ALLOWED
    await review(analyst, device)
    assert await outcome(client, device) == BLOCKED


async def test_two_verdicts_at_once_are_both_kept(
    app: FastAPI, analyst: AsyncClient, admin: AsyncClient, device: str
) -> None:
    answers = await asyncio.gather(review(analyst, device), review(admin, device, "cleared"))
    assert [answer.status_code for answer in answers] == [201, 201]
    query = select(func.count(DeviceReview.id)).join(Device).where(Device.external_ref == device)
    async with AsyncSession(app.state.engine) as session:
        assert await session.scalar(query) == 2


# --- Fraud by someone who used it before ---


async def test_fraud_against_others_asks_for_a_check(
    app: FastAPI, client: AsyncClient, device: str
) -> None:
    victim = new_customer()
    await fraud(client, device, victim)
    assert await outcome(client, device) == CHECKED
    # Not the victim's own, or they would be checked again and again on their own phone.
    assert await outcome(client, device, victim) == ALLOWED
    # Another device isn't affected.
    assert await outcome(client, f"dev_{uuid4()}") == ALLOWED

    answer = await pay(client, new_customer(), device_id=device)
    message = answer["reasons"][0]["message"]
    assert message == "Fraud against 1 other customer from this device in 30 days"

    # Customers count once each, however many payments there were.
    await fraud(client, device, victim)
    await fraud(client, device)
    assert await seen(app, client, device) == (0, 2)
    assert await seen(app, client, device, victim) == (0, 1)


async def test_every_kind_of_verdict_counts(
    client: AsyncClient, analyst: AsyncClient, device: str
) -> None:
    other, third = f"dev_{uuid4()}", f"dev_{uuid4()}"
    # A client's report, a staff verdict and a rejected case.
    await fraud(client, device)
    allowed = await pay(client, new_customer(), device_id=other)
    assert (await mark(analyst, allowed["decision_id"], "fraud")).status_code == 201
    held = await pay(client, new_customer(), device_id=third, amount_paise=HELD_AMOUNT)
    case = (await analyst.get(f"/api/transactions/{held['decision_id']}")).json()["case"]["id"]
    assert await outcome(client, third) == ALLOWED
    assert (await analyst.post(f"/api/cases/{case}/reject")).status_code == 200
    for used in (device, other, third):
        assert await outcome(client, used) == CHECKED


async def test_fraud_that_turns_out_genuine_no_longer_counts(
    client: AsyncClient, analyst: AsyncClient, device: str
) -> None:
    decision_id = await fraud(client, device)
    assert await outcome(client, device) == CHECKED
    await mark(analyst, decision_id, "genuine")
    assert await outcome(client, device) == ALLOWED
    await mark(analyst, decision_id, "fraud")
    assert await outcome(client, device) == CHECKED


async def test_verdicts_on_other_payments_change_nothing(
    client: AsyncClient, analyst: AsyncClient, device: str
) -> None:
    """Each payment is judged by its own verdicts, not by the newest one anywhere."""
    fine = f"dev_{uuid4()}"
    unrelated, same_device, genuine = [
        (await pay(client, new_customer(), device_id=used))["decision_id"]
        for used in (f"dev_{uuid4()}", device, fine)
    ]
    await fraud(client, device)
    for decision_id in (unrelated, same_device):
        await mark(analyst, decision_id, "genuine")
        assert await outcome(client, device) == CHECKED

    await report(client, genuine)
    await mark(analyst, genuine, "genuine")
    await fraud(client, f"dev_{uuid4()}")
    assert await outcome(client, fine) == ALLOWED


async def test_fraud_counts_for_30_days_from_the_payment(
    app: FastAPI, client: AsyncClient, device: str
) -> None:
    decision_id = await fraud(client, device)
    payment = select(Decision.event_id).where(Decision.id == decision_id).scalar_subquery()

    async def happened(ago: timedelta, reported: timedelta) -> None:
        async with AsyncSession(app.state.engine) as session, session.begin():
            await session.execute(
                update(Event).where(Event.id == payment).values(received_at=func.now() - ago)
            )
            await session.execute(
                update(PaymentReview)
                .where(PaymentReview.decision_id == decision_id)
                .values(created_at=func.now() - reported)
            )

    day, minute = timedelta(days=1), timedelta(minutes=1)
    await happened(30 * day - minute, 30 * day - minute)
    assert await outcome(client, device) == CHECKED
    # Reported only now, but it was longer ago.
    await happened(30 * day + minute, timedelta(0))
    assert await outcome(client, device) == ALLOWED


# --- Together ---


async def test_a_cleared_device_is_left_alone_until_that_runs_out(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, device: str
) -> None:
    await review(analyst, device)
    await fraud(client, device)
    await review(analyst, device, "cleared")
    assert await outcome(client, device) == ALLOWED
    # Not even new fraud. That is for the next 30 days.
    await fraud(client, device)
    assert await seen(app, client, device) == (0, 0)

    async with AsyncSession(app.state.engine) as session, session.begin():
        await session.execute(
            update(DeviceReview)
            .where(DeviceReview.expires_at.is_not(None))
            .where(
                DeviceReview.device_id
                == select(Device.id).where(Device.external_ref == device).scalar_subquery()
            )
            .values(expires_at=func.now())
        )
    # The mark from before it doesn't come back, but the fraud counts.
    assert await seen(app, client, device) == (0, 2)
    assert await outcome(client, device) == CHECKED


async def test_the_block_wins_over_the_check(
    client: AsyncClient, analyst: AsyncClient, device: str
) -> None:
    await fraud(client, device)
    await review(analyst, device)
    assert await outcome(client, device) == ("block", [MARKED, RECENT])


# --- Who and what ---


async def test_marking_is_in_the_audit_log(app: FastAPI, admin: AsyncClient, device: str) -> None:
    await review(admin, device)
    await review(admin, device, "cleared", "Checked with the family")
    page = (await admin.get("/api/audit-log?category=device&page_size=100")).json()
    found = [
        (entry["action"], entry["target_type"], entry["details"])
        for entry in page["items"]
        if entry["details"]["device_id"] == device
    ]
    about = {"device_id": device}
    assert found == [
        ("device.cleared", "device_review", about),
        ("device.marked_fraud", "device_review", about),
    ]
    async with AsyncSession(app.state.engine) as session:
        targets = await session.scalars(
            select(DeviceReview.verdict)
            .join(AuditLog, AuditLog.target_id == DeviceReview.id)
            .where(AuditLog.details["device_id"].astext == device)
            .order_by(DeviceReview.created_at)
        )
        assert targets.all() == ["fraud", "cleared"]


async def test_only_staff_can_mark_devices(client: AsyncClient, device: str) -> None:
    assert (await review(client, device)).status_code == 401
    with_key = await client.post(
        f"/api/devices/{device}/review",
        json={"verdict": "fraud", "note": "x"},
        headers={"X-API-Key": API_KEY},
    )
    assert with_key.status_code == 401
    assert await outcome(client, device) == ALLOWED


async def test_an_unknown_device_is_refused(analyst: AsyncClient) -> None:
    response = await review(analyst, f"dev_{uuid4()}")
    assert response.status_code == 404
    assert response.json()["detail"] == "No event has come from this device."


@pytest.mark.parametrize(
    "body",
    [
        {"verdict": "fraud"},
        {"verdict": "fraud", "note": " "},
        {"verdict": "fraud", "note": "x" * 2001},
        {"verdict": "mule", "note": "x"},
        {"verdict": "cleared", "note": "x", "expires_at": "2099-01-01T00:00:00Z"},
    ],
)
async def test_invalid_reviews_are_refused(
    client: AsyncClient, analyst: AsyncClient, device: str, body: dict[str, str]
) -> None:
    assert (await analyst.post(f"/api/devices/{device}/review", json=body)).status_code == 422
    assert await outcome(client, device) == ALLOWED
