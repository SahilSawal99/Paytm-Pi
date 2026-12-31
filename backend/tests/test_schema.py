"""Rules that the database itself enforces, whatever the application does."""

from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AccountReview,
    ApiKey,
    AuditLog,
    Case,
    Customer,
    Decision,
    Device,
    DeviceReview,
    Event,
    ExtraCheck,
    PaymentReview,
    PaymentStop,
    Transfer,
    User,
)


async def make_event(session: AsyncSession, **changes: Any) -> Event:
    key = ApiKey(name="test", key_hash="a" * 64)
    customer = Customer(external_ref="cust_1")
    device = Device(external_ref="dev_1")
    session.add_all([key, customer, device])
    await session.flush()
    values: dict[str, Any] = {
        "api_key_id": key.id,
        "idempotency_key": "key-1",
        "request_hash": "b" * 64,
        "type": "payment",
        "customer_id": customer.id,
        "device_id": device.id,
        "amount_paise": 2_500_000,
        "payee_ref": "payee_1",
        "occurred_at": datetime.now(UTC),
    }
    return Event(**(values | changes))


async def test_valid_payment_is_stored_in_paise_and_utc(session: AsyncSession) -> None:
    event = await make_event(session)
    session.add(event)
    await session.flush()
    await session.refresh(event)
    assert event.amount_paise == 2_500_000
    assert event.received_at.utcoffset() == UTC.utcoffset(None)


@pytest.mark.parametrize(
    ("changes", "constraint"),
    [
        ({"amount_paise": 0}, "amount_positive"),
        ({"amount_paise": None}, "payment_fields"),
        ({"payee_ref": None}, "payment_fields"),
        ({"login_success": True}, "login_fields"),
        ({"promo_code": "SAVE"}, "promo_fields"),
        ({"type": "refund", "amount_paise": None, "payee_ref": None}, "ck_events_type"),
    ],
)
async def test_invalid_event_is_rejected(
    session: AsyncSession, changes: dict[str, Any], constraint: str
) -> None:
    session.add(await make_event(session, **changes))
    with pytest.raises(IntegrityError, match=constraint):
        await session.flush()


async def test_idempotency_key_is_unique_per_api_key(session: AsyncSession) -> None:
    event = await make_event(session)
    session.add(event)
    await session.flush()
    copy = {
        column.key: getattr(event, column.key)
        for column in Event.__table__.columns
        if column.key != "id"
    }
    session.add(Event(**copy))
    with pytest.raises(IntegrityError, match="uq_events_api_key_id_idempotency_key"):
        await session.flush()


async def test_case_cannot_be_resolved_without_a_reviewer(session: AsyncSession) -> None:
    event = await make_event(session)
    session.add(event)
    await session.flush()
    decision = Decision(event_id=event.id, outcome="hold", reasons=[], facts={}, latency_ms=1.0)
    session.add(decision)
    await session.flush()
    session.add(Case(decision_id=decision.id, customer_id=event.customer_id, status="approved"))
    with pytest.raises(IntegrityError, match="ck_cases_resolution"):
        await session.flush()


async def test_email_must_be_lowercase(session: AsyncSession) -> None:
    session.add(User(email="Admin@example.com", password_hash="x", role="admin"))  # noqa: S106
    with pytest.raises(IntegrityError, match="email_lowercase"):
        await session.flush()


@pytest.mark.parametrize(
    "statement",
    ["UPDATE audit_log SET action = 'x'", "DELETE FROM audit_log", "TRUNCATE audit_log"],
)
async def test_audit_log_is_append_only(session: AsyncSession, statement: str) -> None:
    session.add(AuditLog(action="login.succeeded"))
    await session.flush()
    with pytest.raises(IntegrityError, match="append-only"):
        await session.execute(text(statement))


async def make_decision(session: AsyncSession) -> Decision:
    event = await make_event(session)
    session.add(event)
    await session.flush()
    decision = Decision(event_id=event.id, outcome="allow", reasons=[], facts={}, latency_ms=1.0)
    session.add(decision)
    await session.flush()
    return decision


@pytest.mark.parametrize(
    ("changes", "constraint"),
    [
        ({"result": "failed"}, "ck_extra_checks_went_ahead"),
        ({"result": "no_answer"}, "ck_extra_checks_went_ahead"),
        ({"result": "maybe", "went_ahead": False}, "ck_extra_checks_result"),
    ],
)
async def test_only_a_passed_check_can_go_ahead(
    session: AsyncSession, changes: dict[str, Any], constraint: str
) -> None:
    decision = await make_decision(session)
    customer = select(Event.customer_id).where(Event.id == decision.event_id).scalar_subquery()
    values = {"result": "passed", "went_ahead": True, **changes}
    session.add(ExtraCheck(decision_id=decision.id, customer_id=customer, **values))
    with pytest.raises(IntegrityError, match=constraint):
        await session.flush()


async def test_only_made_up_history_has_no_decision_time(session: AsyncSession) -> None:
    """A decision that rules were checked for always has one."""
    decision = await make_decision(session)
    decision.latency_ms = None
    await session.flush()
    decision.facts = {"amount_paise": 2_500_000}
    with pytest.raises(IntegrityError, match="ck_decisions_decided"):
        await session.flush()


@pytest.mark.parametrize(
    ("changes", "constraint"),
    [
        ({"amount_paise": 0}, "ck_transfers_amount_positive"),
        ({"payee_ref": "cust_1"}, "ck_transfers_two_accounts"),
    ],
)
async def test_invalid_transfer_is_rejected(
    session: AsyncSession, changes: dict[str, Any], constraint: str
) -> None:
    decision = await make_decision(session)
    values = {"payer_ref": "cust_1", "payee_ref": "payee_1", "amount_paise": 1} | changes
    session.add(Transfer(decision_id=decision.id, moved_at=datetime.now(UTC), **values))
    with pytest.raises(IntegrityError, match=constraint):
        await session.flush()


@pytest.mark.parametrize(
    ("verdict", "expires", "constraint"),
    [
        ("cleared", False, "ck_account_reviews_expiry"),
        ("mule", True, "ck_account_reviews_expiry"),
        ("maybe", False, "ck_account_reviews_verdict"),
    ],
)
async def test_invalid_account_review_is_rejected(
    session: AsyncSession, verdict: str, expires: bool, constraint: str
) -> None:
    user = User(email="reviewer@example.com", password_hash="x", role="analyst")  # noqa: S106
    session.add(user)
    await session.flush()
    session.add(
        AccountReview(
            account_ref="cust_1",
            verdict=verdict,
            note="n",
            reviewed_by=user.id,
            expires_at=datetime.now(UTC) if expires else None,
        )
    )
    with pytest.raises(IntegrityError, match=constraint):
        await session.flush()


@pytest.mark.parametrize(
    ("verdict", "expires", "constraint"),
    [
        ("cleared", False, "ck_device_reviews_expiry"),
        ("fraud", True, "ck_device_reviews_expiry"),
        ("mule", False, "ck_device_reviews_verdict"),
    ],
)
async def test_invalid_device_review_is_rejected(
    session: AsyncSession, verdict: str, expires: bool, constraint: str
) -> None:
    user = User(email="reviewer@example.com", password_hash="x", role="analyst")  # noqa: S106
    device = Device(external_ref="dev_reviewed")
    session.add_all([user, device])
    await session.flush()
    session.add(
        DeviceReview(
            device_id=device.id,
            verdict=verdict,
            note="n",
            reviewed_by=user.id,
            expires_at=datetime.now(UTC) if expires else None,
        )
    )
    with pytest.raises(IntegrityError, match=constraint):
        await session.flush()


@pytest.mark.parametrize(
    ("changes", "constraint"),
    [
        ({"verdict": "maybe"}, "ck_payment_reviews_verdict"),
        ({"source": "rumour", "note": None}, "ck_payment_reviews_source"),
        ({"source": "client", "note": None}, "ck_payment_reviews_reviewer"),
        ({"reviewed_by": None}, "ck_payment_reviews_reviewer"),
        ({"note": None}, "ck_payment_reviews_note"),
        ({"source": "case"}, "ck_payment_reviews_note"),
    ],
)
async def test_invalid_payment_review_is_rejected(
    session: AsyncSession, changes: dict[str, Any], constraint: str
) -> None:
    decision = await make_decision(session)
    user = User(email="reviewer@example.com", password_hash="x", role="analyst")  # noqa: S106
    session.add(user)
    await session.flush()
    values = {"verdict": "fraud", "source": "staff", "note": "n", "reviewed_by": user.id} | changes
    device_id = await session.scalar(select(Event.device_id).where(Event.id == decision.event_id))
    session.add(PaymentReview(decision_id=decision.id, device_id=device_id, **values))
    with pytest.raises(IntegrityError, match=constraint):
        await session.flush()


@pytest.mark.parametrize(
    ("changes", "constraint"),
    [
        ({}, None),
        ({"stopped": False, "note": "n"}, None),
        ({"by": "client"}, None),
        ({"by": "both"}, "ck_payment_stops_one_source"),
        ({"by": "nobody"}, "ck_payment_stops_one_source"),
        ({"by": "client", "stopped": False, "note": "n"}, "ck_payment_stops_allowed_by_staff"),
        ({"stopped": False}, "ck_payment_stops_note"),
        ({"note": "n"}, "ck_payment_stops_note"),
    ],
)
async def test_only_staff_with_a_note_can_undo_a_payment_stop(
    session: AsyncSession, changes: dict[str, Any], constraint: str | None
) -> None:
    customer = Customer(external_ref="cust_1")
    key = ApiKey(name="test", key_hash="a" * 64)
    user = User(email="reviewer@example.com", password_hash="x", role="analyst")  # noqa: S106
    session.add_all([customer, key, user])
    await session.flush()
    values: dict[str, Any] = {"stopped": True, "note": None, "by": "staff"} | changes
    by = values.pop("by")
    session.add(
        PaymentStop(
            customer_id=customer.id,
            api_key_id=key.id if by in ("client", "both") else None,
            changed_by=user.id if by in ("staff", "both") else None,
            **values,
        )
    )
    if constraint is None:
        await session.flush()
        return
    with pytest.raises(IntegrityError, match=constraint):
        await session.flush()


@pytest.mark.parametrize(
    "changes", [{"old_key_hash": "c" * 64}, {"old_key_until": datetime.now(UTC)}]
)
async def test_an_old_key_has_an_end(session: AsyncSession, changes: dict[str, Any]) -> None:
    session.add(ApiKey(name="replaced", key_hash="a" * 64, **changes))
    with pytest.raises(IntegrityError, match="ck_api_keys_old_key"):
        await session.flush()
