"""Holding payments that are unusual for the customer."""

import asyncio
from datetime import timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Case, Decision, Transfer
from app.services.accounts import times
from tests.test_accounts import new_account, pay
from tests.test_payment_reviews import mark, report

pytestmark = pytest.mark.usefixtures("seeded")

RULE = "Unusual amount to a new payee"
RUPEE = 100
LANDLORD = "landlord"


async def move_back(app: FastAPI, decision_id: str, **ago: float) -> None:
    """As if the payment had been made earlier."""
    async with AsyncSession(app.state.engine) as session, session.begin():
        await session.execute(
            update(Transfer)
            .where(Transfer.decision_id == decision_id)
            .values(moved_at=func.now() - timedelta(**ago))
        )


async def customer_who_paid(
    app: FastAPI, client: AsyncClient, *rupees: int, payee: str = LANDLORD, days: float = 30
) -> str:
    customer = new_account()
    for amount in rupees:
        decision_id = await pay(client, customer, payee, amount * RUPEE)
        await move_back(app, decision_id, days=days)
    return customer


async def decided(app: FastAPI, decision_id: str) -> tuple[str, list[str], dict[str, Any]]:
    async with AsyncSession(app.state.engine) as session:
        decision = await session.get_one(Decision, decision_id)
        return decision.outcome, [reason["rule"] for reason in decision.reasons], decision.facts


async def send(app: FastAPI, client: AsyncClient, customer: str, payee: str, rupees: float) -> str:
    """The outcome. Anything but allowed must be because of the new rule."""
    outcome, rules, _ = await decided(
        app, await pay(client, customer, payee, round(rupees * RUPEE))
    )
    assert rules == ([] if outcome == "allow" else [RULE])
    return outcome


USUAL = (4_000, 100, 250, 900, 60)


@pytest.mark.parametrize(
    ("earlier", "payments", "outcomes"),
    [
        (USUAL, [("stranger", 15_000)], ["hold"]),
        (USUAL, [(LANDLORD, 15_000)], ["allow"]),
        # A small payment first doesn't make them known, and still counts towards the total.
        (USUAL, [("stranger", 1), ("stranger", 15_000)], ["allow", "hold"]),
        (USUAL, [("stranger", 9_999), ("stranger", 1)], ["allow", "hold"]),
        # Nor does splitting the money.
        (USUAL, [("stranger", 6_000), ("other", 6_000)], ["allow", "hold"]),
        (USUAL, [("stranger", 9_000)], ["allow"]),
        # What was sent to new payees doesn't get in the way of paying the landlord.
        (USUAL, [("stranger", 9_999), (LANDLORD, 15_000)], ["allow", "allow"]),
        # Money that was held never left.
        (USUAL, [("stranger", 15_000), ("other", 9_000)], ["hold", "allow"]),
        # Not unusual for someone who pays this much.
        ((20_000 - 1, *USUAL), [("stranger", 15_000)], ["allow"]),
        # Exactly at each limit, and just under it.
        ((5_000, 1, 1, 1, 1), [("stranger", 10_000)], ["hold"]),
        ((5_000, 1, 1, 1, 1), [("stranger", 9_999.99)], ["allow"]),
        ((5_001, 1, 1, 1, 1), [("stranger", 10_000)], ["allow"]),
        ((5_000, 1, 1, 1), [("stranger", 10_000)], ["allow"]),
        # Nothing to compare with.
        ((), [("stranger", 15_000)], ["allow"]),
    ],
)
async def test_large_amounts_to_new_payees_are_held(
    app: FastAPI,
    client: AsyncClient,
    earlier: tuple[int, ...],
    payments: list[tuple[str, float]],
    outcomes: list[str],
) -> None:
    customer = await customer_who_paid(app, client, *earlier)
    assert [
        await send(app, client, customer, payee, rupees) for payee, rupees in payments
    ] == outcomes


async def test_the_reason_is_readable(app: FastAPI, client: AsyncClient) -> None:
    customer = await customer_who_paid(app, client, *USUAL)
    decision_id = await pay(client, customer, "stranger", 15_000 * RUPEE)
    async with AsyncSession(app.state.engine) as session:
        [reason] = (await session.get_one(Decision, decision_id)).reasons
        assert await session.scalar(select(Case.status).where(Case.decision_id == decision_id))
    assert reason["message"] == (
        "New payee, ₹15,000 sent to new payees in 24 hours, "
        "3.7 times the customer's largest payment in 90 days, 5 earlier payments in 90 days"
    )


async def usual_facts(app: FastAPI, decision_id: str) -> tuple[Any, ...]:
    """New payee, paise to new payees, times the largest payment, earlier payments."""
    _, _, facts = await decided(app, decision_id)
    return (
        facts["new_payee"],
        facts["sent_to_new_payees_24h_paise"],
        facts["times_largest_payment_90d"],
        facts["earlier_payments_90d"],
    )


async def test_a_payee_is_new_for_24_hours(app: FastAPI, client: AsyncClient) -> None:
    customer = new_account()
    first = await pay(client, customer, "stranger", 1_000)
    assert await usual_facts(app, first) == (1, 1_000, 0, 0)

    await move_back(app, first, hours=23.9)
    second = await pay(client, customer, "stranger", 500)
    assert await usual_facts(app, second) == (1, 1_500, 0, 0)

    await move_back(app, first, hours=24.1)
    # The second payment is recent, but by now it went to someone known.
    third = await pay(client, customer, "stranger", 500)
    assert await usual_facts(app, third) == (0, 0, 0, 1)
    other = await pay(client, customer, "other", 2_500)
    assert await usual_facts(app, other) == (1, 2_500, 2.5, 1)


async def test_only_the_last_90_days_are_compared_but_payees_stay_known(
    app: FastAPI, client: AsyncClient
) -> None:
    customer = new_account()
    old = await pay(client, customer, "friend", 1_000)
    await move_back(app, old, days=89.9)
    assert await usual_facts(app, await pay(client, customer, "x", 2_000)) == (1, 2_000, 2, 1)
    await move_back(app, old, days=90.1)
    assert await usual_facts(app, await pay(client, customer, "x", 2_000)) == (1, 4_000, 0, 0)
    assert await usual_facts(app, await pay(client, customer, "friend", 1)) == (0, 4_000, 0, 0)


async def test_other_customers_and_money_received_say_nothing(
    app: FastAPI, client: AsyncClient
) -> None:
    customer = new_account()
    others = await pay(client, new_account(), "stranger", 7_000)
    received = await pay(client, "stranger", customer, 9_000)
    for decision_id in (others, received):
        await move_back(app, decision_id, days=2)
    found = await usual_facts(app, await pay(client, customer, "stranger", 500))
    assert found == (1, 500, 0, 0)


async def test_paying_yourself_is_not_a_new_payee(app: FastAPI, client: AsyncClient) -> None:
    customer = await customer_who_paid(app, client, *USUAL)
    assert await send(app, client, customer, customer, 15_000) == "allow"
    decision_id = await pay(client, customer, customer, 500)
    assert await usual_facts(app, decision_id) == (0, 0, 0, 5)


async def test_a_payee_is_known_once_staff_approve_a_payment_to_them(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient
) -> None:
    async def resolve(decision_id: str, action: str) -> None:
        case = (await analyst.get(f"/api/transactions/{decision_id}")).json()["case"]
        assert (await analyst.post(f"/api/cases/{case['id']}/{action}")).status_code == 200

    customer = await customer_who_paid(app, client, *USUAL)
    rejected = await pay(client, customer, "thief", 15_000 * RUPEE)
    await resolve(rejected, "reject")
    assert await send(app, client, customer, "thief", 15_000) == "hold"

    deposit = await pay(client, customer, "new_landlord", 15_000 * RUPEE)
    await resolve(deposit, "approve")
    assert await send(app, client, customer, "new_landlord", 15_000) == "allow"
    # The ₹30,000 for the landlord doesn't count against the next new payee.
    assert await send(app, client, customer, "someone", 9_000) == "allow"


async def test_verdicts_change_no_later_decision(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient
) -> None:
    """They only measure. Otherwise a thief with the phone could vouch for their own payment."""
    customer = await customer_who_paid(app, client, *USUAL)
    first = await pay(client, customer, "stranger", 5_000 * RUPEE)
    before = await usual_facts(app, await pay(client, customer, LANDLORD, 100))
    assert (await report(client, first, "genuine")).status_code == 200
    assert await usual_facts(app, await pay(client, customer, LANDLORD, 100)) == before
    assert (await mark(analyst, first, "fraud")).status_code == 201
    assert await usual_facts(app, await pay(client, customer, LANDLORD, 100)) == before


async def test_payments_sent_at_once_cannot_slip_past(app: FastAPI, client: AsyncClient) -> None:
    customer = await customer_who_paid(app, client, *USUAL)
    outcomes = await asyncio.gather(
        *(send(app, client, customer, f"stranger_{n}", 6_000) for n in range(5))
    )
    assert sorted(outcomes) == ["allow", "hold", "hold", "hold", "hold"]


async def test_a_busy_business_is_compared_with_its_latest_1000_payments(
    app: FastAPI, client: AsyncClient
) -> None:
    """1,001 payments to someone else each time, from 40 days ago until 2 days ago."""
    customer = new_account()
    await pay(client, customer, "first", 100)
    async with AsyncSession(app.state.engine) as session, session.begin():
        await session.execute(
            text("""
                WITH paid AS (
                    INSERT INTO events (api_key_id, idempotency_key, request_hash, type,
                                        customer_id, device_id, amount_paise, payee_ref,
                                        occurred_at)
                    SELECT api_key_id, :customer || n, request_hash, type, customer_id, device_id,
                           CASE n WHEN 1 THEN 90000 WHEN 2 THEN 3000 ELSE 1000 END, 'p' || n,
                           now() - interval '40 days' + n * interval '54 minutes'
                    FROM events, generate_series(1, 1001) n
                    WHERE customer_id = (SELECT id FROM customers WHERE external_ref = :customer)
                    RETURNING id, amount_paise, payee_ref, occurred_at
                ), made AS (
                    INSERT INTO decisions (event_id, outcome, reasons, facts, latency_ms)
                    SELECT id, 'allow', '[]', '{}', 1 FROM paid RETURNING id, event_id
                )
                INSERT INTO transfers (decision_id, payer_ref, payee_ref, amount_paise, moved_at)
                SELECT made.id, :customer, payee_ref, amount_paise, occurred_at
                FROM made JOIN paid ON paid.id = event_id
            """),
            {"customer": customer},
        )
    # The largest was the 1,001st from the end, so the next largest counts.
    found = await usual_facts(app, await pay(client, customer, "stranger", 5_900))
    assert found == (1, 6_000, 2, 1_000)
    # Whoever was paid before that is still known.
    assert (await usual_facts(app, await pay(client, customer, "p1", 1)))[0] == 0


@pytest.mark.parametrize(
    ("part", "whole", "expected"), [(5, 0, 0), (0, 5, 0), (1_999, 1_000, 1.9), (2_000, 1_000, 2)]
)
def test_times_is_rounded_down(part: int, whole: int, expected: float) -> None:
    assert times(part, whole) == expected
