"""What an extra check that wasn't passed means for the customer's next payments."""

import asyncio
from datetime import timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Case, Customer, ExtraCheck
from tests.test_accounts import facts, new_account
from tests.test_dashboard_api import HELD_AMOUNT, held_case, send
from tests.test_extra_checks import challenged, ended, go_ahead, regular_customer
from tests.test_payment_reviews import report
from tests.test_payment_stops import allow, count, holding, pay, still_waiting, stop

pytestmark = pytest.mark.usefixtures("seeded")

ONE, SEVERAL = "Extra check not passed", "Several extra checks not passed"


@pytest.fixture
async def customer(app: FastAPI, client: AsyncClient) -> str:
    return await regular_customer(app, client)


async def fail(client: AsyncClient, customer: str, times: int = 1) -> None:
    """Large payments, sent together, whose checks then fail one by one."""
    for decision_id in [await challenged(client, customer) for _ in range(times)]:
        assert not await go_ahead(client, decision_id, "failed")


async def next_outcome(client: AsyncClient, customer: str, **changes: Any) -> tuple[str, list[str]]:
    """What happens to a small payment, and the rules that say so."""
    answer = await pay(client, customer, **{"amount_paise": 5_000, **changes})
    return answer["outcome"], [reason["rule"] for reason in answer["reasons"]]


ALLOWED: tuple[str, list[str]] = ("allow", [])
CHECKED = ("challenge", [ONE])
HELD = ("hold", [SEVERAL, ONE])


# --- What the rules do ---


@pytest.mark.parametrize("result", ["failed", "no_answer"])
async def test_a_smaller_amount_no_longer_avoids_the_check(
    app: FastAPI, client: AsyncClient, customer: str, result: str
) -> None:
    assert await next_outcome(client, customer) == ALLOWED
    first = await challenged(client, customer)
    # Nobody has said how it ended. That may never happen, so it doesn't count.
    assert await next_outcome(client, customer) == ALLOWED

    await go_ahead(client, first, result)
    # Even for the smallest amount, or to somebody else, or from another device.
    for changes in (
        {"amount_paise": 1},
        {"payee_id": new_account()},
        {"device_id": f"new_{customer}"},
        {"payee_id": customer},
    ):
        assert await next_outcome(client, customer, **changes) == CHECKED
    answer = await pay(client, customer)
    assert answer["reasons"][0]["message"] == "1 extra check not passed in 24 hours"
    assert (await facts(app, answer["decision_id"]))["checks_not_passed_24h"] == 1
    # It is about payments only, and about this customer only.
    login = await facts(app, await send(client, customer, "login", success=True))
    assert "checks_not_passed_24h" not in login
    other = await regular_customer(app, client)
    assert await next_outcome(client, other, device_id=f"dev_{customer}") == ALLOWED


async def test_the_check_after_a_failed_one_must_be_passed_too(
    app: FastAPI, client: AsyncClient, customer: str
) -> None:
    """What a thief does: a large amount first, and then smaller and smaller ones."""
    outcomes = []
    for amount in (6_000_000, 4_500_000, 1_000_000, 100_000, 100):
        answer = await pay(client, customer, amount_paise=amount)
        outcomes.append(answer["outcome"])
        if answer["outcome"] == "challenge":
            assert not await go_ahead(client, answer["decision_id"], "failed")
    assert outcomes == ["challenge"] * 3 + ["hold"] * 2
    # Staff find out about it.
    assert await count(app, Case, customer) == 2


async def test_payments_are_held_after_three(
    app: FastAPI, client: AsyncClient, customer: str
) -> None:
    await fail(client, customer, 2)
    assert await next_outcome(client, customer) == CHECKED
    assert await count(app, Case, customer) == 0
    last = await challenged(client, customer)
    # Again, as after a lost answer. It is still one check.
    for _ in range(3):
        await go_ahead(client, last, "no_answer")
    assert await next_outcome(client, customer) == HELD
    message = (await pay(client, customer))["reasons"][0]["message"]
    assert message == "3 extra checks not passed in 24 hours"


# --- What starts the count again ---


async def test_passing_a_check_starts_the_count_again(client: AsyncClient, customer: str) -> None:
    """An honest customer who mistyped a code tries again, and nothing changes after that."""
    await fail(client, customer, 2)
    assert await go_ahead(client, await challenged(client, customer), "passed")
    assert await next_outcome(client, customer) == ALLOWED
    # Two old ones and a new one aren't three.
    await fail(client, customer)
    assert await next_outcome(client, customer) == CHECKED


async def test_passing_a_check_too_late_starts_the_count_again_too(
    client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    """The customer had stopped their payments by then, but they did pass it."""
    await fail(client, customer)
    late = await challenged(client, customer)
    await stop(client, customer)
    assert not await go_ahead(client, late, "passed")
    await allow(analyst, customer)
    assert await next_outcome(client, customer) == ALLOWED


async def test_approving_a_held_payment_starts_the_count_again(
    client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    """Staff made sure who it was. Otherwise the next payment would be held as well."""
    await fail(client, customer, 3)
    rejected, approved = [await held_case(client, analyst, customer, 5_000) for _ in range(2)]
    assert (await analyst.post(f"/api/cases/{rejected}/reject")).status_code == 200
    assert await next_outcome(client, customer) == HELD
    assert (await analyst.post(f"/api/cases/{approved}/approve")).status_code == 200
    assert await next_outcome(client, customer) == ALLOWED
    await fail(client, customer)
    assert await next_outcome(client, customer) == CHECKED


async def test_somebody_elses_check_or_case_changes_nothing(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    await fail(client, customer, 3)
    other = await regular_customer(app, client)
    # They pay the customer.
    answer = await pay(client, other, amount_paise=6_000_000, payee_id=customer)
    assert await go_ahead(client, answer["decision_id"], "passed")
    case = await held_case(client, analyst, new_account(), HELD_AMOUNT)
    assert (await analyst.post(f"/api/cases/{case}/approve")).status_code == 200
    assert await next_outcome(client, customer) == HELD


async def test_each_check_stops_counting_after_a_day(
    app: FastAPI, client: AsyncClient, customer: str
) -> None:
    await fail(client, customer, 3)

    async def oldest_was(ago: timedelta) -> None:
        async with AsyncSession(app.state.engine) as session, session.begin():
            oldest = (
                select(ExtraCheck.decision_id)
                .join(Customer, Customer.id == ExtraCheck.customer_id)
                .where(Customer.external_ref == customer)
                .order_by(ExtraCheck.created_at)
                .limit(1)
                .scalar_subquery()
            )
            await session.execute(
                update(ExtraCheck)
                .where(ExtraCheck.decision_id == oldest)
                .values(created_at=func.now() - ago)
            )

    await oldest_was(timedelta(hours=23, minutes=59))
    assert await next_outcome(client, customer) == HELD
    await oldest_was(timedelta(hours=24, minutes=1))
    assert await next_outcome(client, customer) == CHECKED


async def test_verdicts_do_not_change_the_count(
    client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    """Otherwise a thief with the customer's phone could say that it was really the customer."""
    decision_id = await challenged(client, customer)
    await go_ahead(client, decision_id, "failed")
    for verdict in ("genuine", "fraud"):
        assert (await report(client, decision_id, verdict)).status_code == 200
        assert await next_outcome(client, customer) == CHECKED


# --- At the same moment ---


async def test_a_payment_sent_while_a_result_is_saved_waits_for_it(
    app: FastAPI, client: AsyncClient, customer: str
) -> None:
    """So once a failed check is confirmed, no payment slips through."""
    decision_id = await challenged(client, customer)
    async with holding(app, customer) as session:
        found = select(Customer.id).where(Customer.external_ref == customer).scalar_subquery()
        session.add(
            ExtraCheck(
                decision_id=decision_id, customer_id=found, result="failed", went_ahead=False
            )
        )
        await session.flush()
        paying = asyncio.create_task(next_outcome(client, customer))
        assert await still_waiting(paying)
    assert await paying == CHECKED


async def test_a_check_that_fails_after_another_was_passed_counts(
    client: AsyncClient, customer: str
) -> None:
    """Sent together, so whichever is saved last decides."""
    ids = [await challenged(client, customer) for _ in range(6)]
    results = ["passed", "failed"] * 3
    answers = await asyncio.gather(
        *(
            ended(client, decision_id, result)
            for decision_id, result in zip(ids, results, strict=True)
        )
    )
    bodies = sorted((answer.json() for answer in answers), key=lambda body: body["reported_at"])
    order = [body["result"] for body in bodies]
    failed_since = order[::-1].index("passed")
    expected = [ALLOWED, CHECKED, CHECKED, HELD][failed_since]
    assert await next_outcome(client, customer) == expected
