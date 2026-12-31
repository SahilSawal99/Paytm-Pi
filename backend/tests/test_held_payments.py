"""Staff have a day to decide on a held payment, and the payment system asks what they decided."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rate_limit import RateLimiter
from app.models import Case, Transfer
from tests.conftest import API_KEY
from tests.test_accounts import facts, new_account
from tests.test_dashboard_api import HELD_AMOUNT, send
from tests.test_extra_checks import challenged, regular_customer
from tests.test_payment_reviews import detail, history, mark, new_api_key, report
from tests.test_payment_stops import allow, count, holding, pay, save_stop, still_waiting, stop
from tests.test_rate_limit import Clock
from tests.test_taking_cases import email, read, take

pytestmark = pytest.mark.usefixtures("seeded")

DAY = timedelta(hours=24)
SECOND = timedelta(seconds=1)


@pytest.fixture
def customer() -> str:
    return new_account()


async def held(client: AsyncClient, customer: str, **changes: Any) -> str:
    answer = await pay(client, customer, **{"amount_paise": HELD_AMOUNT, **changes})
    assert answer["outcome"] == "hold"
    decision_id: str = answer["decision_id"]
    return decision_id


async def blocked(client: AsyncClient, staff: AsyncClient, customer: str, **changes: Any) -> str:
    """They are a confirmed mule, and staff change their minds afterwards."""
    await send(client, customer, "signup")
    review = f"/api/accounts/{customer}/review"
    await staff.post(review, json={"verdict": "mule", "note": "x"})
    answer = await pay(client, customer, **changes)
    assert answer["outcome"] == "block"
    await staff.post(review, json={"verdict": "cleared", "note": "x"})
    decision_id: str = answer["decision_id"]
    return decision_id


async def case_of(staff: AsyncClient, decision_id: str) -> str:
    case_id: str = (await detail(staff, decision_id))["case"]["id"]
    return case_id


async def decided(staff: AsyncClient, decision_id: str, action: str) -> None:
    response = await staff.post(f"/api/cases/{await case_of(staff, decision_id)}/{action}")
    assert response.status_code == 200, response.text


async def ask(client: AsyncClient, decision_id: str, api_key: str = API_KEY) -> Response:
    return await client.post(
        "/v1/staff-decisions", json={"decision_id": decision_id}, headers={"X-API-Key": api_key}
    )


async def answer(client: AsyncClient, decision_id: str) -> tuple[str, bool]:
    response = await ask(client, decision_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["decision_id"] == decision_id
    return body["status"], body["go_ahead"]


async def set_time_left(app: FastAPI, decision_id: str, left: timedelta) -> None:
    async with AsyncSession(app.state.engine) as session, session.begin():
        await session.execute(
            update(Case).where(Case.decision_id == decision_id).values(decide_by=func.now() + left)
        )


# --- What the payment system hears ---


@pytest.mark.parametrize(
    ("action", "final"), [("approve", ("approved", True)), ("reject", ("rejected", False))]
)
async def test_the_payment_system_hears_what_staff_decided(
    app: FastAPI,
    client: AsyncClient,
    analyst: AsyncClient,
    customer: str,
    action: str,
    final: tuple[str, bool],
) -> None:
    decision_id = await held(client, customer)
    for _ in range(2):
        assert await answer(client, decision_id) == ("waiting", False)
    case = await read(analyst, await case_of(analyst, decision_id))
    assert (case["answered_at"], case["go_ahead"]) == (None, None)

    await decided(analyst, decision_id, action)
    case = await read(analyst, case["id"])
    assert (case["answered_at"], case["go_ahead"]) == (None, None)
    assert await answer(client, decision_id) == final
    case = await read(analyst, case["id"])
    assert (case["go_ahead"], case["answered_at"] > case["resolved_at"]) == (final[1], True)

    # Asking again changes nothing.
    assert await answer(client, decision_id) == final
    assert await read(analyst, case["id"]) == case
    assert await count(app, Transfer, customer) == int(final[1])


async def test_staff_have_a_day(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    async def time_to_decide(decision_id: str) -> timedelta:
        payment = await detail(analyst, decision_id)
        case = await read(analyst, payment["case"]["id"])
        assert (await ask(client, decision_id)).json()["decide_by"] == case["decide_by"]
        listed = (await analyst.get("/api/cases?page_size=100")).json()["items"]
        assert case["decide_by"] in [item["decide_by"] for item in listed]
        since, until = payment["received_at"], case["decide_by"]
        return datetime.fromisoformat(until) - datetime.fromisoformat(since)

    first = await held(client, customer)
    assert await time_to_decide(first) == DAY
    # Another number of hours is for later payments. This one was promised a day.
    app.state.settings = app.state.settings.model_copy(update={"case_decide_hours": 1})
    assert await time_to_decide(await held(client, customer)) == timedelta(hours=1)
    assert await time_to_decide(first) == DAY


async def test_an_answer_after_the_deadline_is_still_what_staff_decided(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    """They were in time. The payment system asked late."""
    approved, rejected = [await held(client, customer) for _ in range(2)]
    await decided(analyst, approved, "approve")
    await decided(analyst, rejected, "reject")
    for decision_id in (approved, rejected):
        await set_time_left(app, decision_id, -DAY)
    assert await answer(client, approved) == ("approved", True)
    assert await answer(client, rejected) == ("rejected", False)


# --- Something comes up after staff approved it ---


async def test_a_stop_before_the_yes_keeps_the_money(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    payee, other = new_account(), new_account()
    decision_id = await held(client, customer, payee_id=payee)

    async def received() -> int:
        found = await facts(app, await send(client, payee, amount_paise=1, payee_id=other))
        amount: int = found["received_24h_paise"]
        return amount

    assert await received() == 0
    await decided(analyst, decision_id, "approve")
    assert await received() == HELD_AMOUNT
    await stop(client, customer)
    assert await answer(client, decision_id) == ("approved", False)
    assert await received() == 0

    # That is final too. If they still want it, they pay again.
    await allow(analyst, customer)
    assert await answer(client, decision_id) == ("approved", False)
    assert await count(app, Transfer, customer) == 0


@pytest.mark.parametrize("by", ["staff", "client"])
async def test_fraud_found_before_the_yes_keeps_the_money(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str, by: str
) -> None:
    decision_id, mistake = [await held(client, customer) for _ in range(2)]

    async def says(payment: str, verdict: str) -> None:
        if by == "client":
            assert (await report(client, payment, verdict)).is_success
        else:
            assert (await mark(analyst, payment, verdict)).is_success

    for payment in (decision_id, mistake):
        await decided(analyst, payment, "approve")
        await says(payment, "fraud")
    # The latest verdict is the one that counts.
    await says(mistake, "genuine")
    assert await answer(client, decision_id) == ("approved", False)
    assert await answer(client, mistake) == ("approved", True)
    assert await count(app, Transfer, customer) == 1


async def test_a_yes_is_final(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    """The money may have been sent already, so a later no would only hide that."""
    decision_id = await held(client, customer)
    await decided(analyst, decision_id, "approve")
    assert await answer(client, decision_id) == ("approved", True)
    await stop(client, customer)
    await report(client, decision_id, "fraud")
    await set_time_left(app, decision_id, -DAY)
    assert await answer(client, decision_id) == ("approved", True)
    assert await count(app, Transfer, customer) == 1


# --- Nobody decided in time ---


async def test_an_expired_case_can_only_be_read_and_discussed(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, admin: AsyncClient, customer: str
) -> None:
    decision_id = await held(client, customer)
    case_id = await case_of(analyst, decision_id)
    await take(analyst, case_id)
    assert (await read(admin, case_id))["taken_by"] == await email(analyst)
    await set_time_left(app, decision_id, -SECOND)

    case = await read(admin, case_id)
    assert (case["status"], case["taken_by"], case["taken_until"]) == ("expired", None, None)
    assert case["transaction"]["case"] == {"id": case_id, "status": "expired"}
    for person in (analyst, admin):
        for action in ("approve", "reject", "take", "give-back"):
            refused = await person.post(f"/api/cases/{case_id}/{action}", json={})
            assert refused.status_code == 409
            assert refused.json()["detail"].startswith("This case has expired")
    note = await analyst.post(f"/api/cases/{case_id}/notes", json={"body": "They called."})
    assert note.status_code == 201
    assert (note.json()["status"], note.json()["taken_by"]) == ("expired", None)
    assert await count(app, Transfer, customer) == 0


async def test_expired_says_nothing_about_fraud(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    decision_id = await held(client, customer)
    assert (await mark(analyst, decision_id, "genuine")).status_code == 409  # its case is open
    await set_time_left(app, decision_id, -SECOND)
    assert await answer(client, decision_id) == ("expired", False)
    assert await history(analyst, decision_id) == []

    assert (await mark(analyst, decision_id, "genuine")).is_success
    assert await history(analyst, decision_id) == [("staff", "genuine")]
    # Too late for the money.
    assert await answer(client, decision_id) == ("expired", False)
    assert await count(app, Transfer, customer) == 0


async def test_finding_expired_cases(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    async def cases(filters: str) -> dict[str, str]:
        found = (await analyst.get(f"/api/cases?page_size=100&{filters}")).json()
        assert found["total"] >= len(found["items"])
        return {
            item["id"]: item["status"] for item in found["items"] if item["customer_id"] == customer
        }

    async def open_cases() -> int:
        number: int = (await analyst.get("/api/overview")).json()["open_cases"]
        return number

    before = await open_cases()
    waiting, late = [await held(client, customer) for _ in range(2)]
    first, second = await case_of(analyst, waiting), await case_of(analyst, late)
    await take(analyst, second)
    assert await open_cases() == before + 2
    # Taking one takes all of the customer's.
    assert set(await cases("taken=me")) == {first, second}

    await set_time_left(app, late, -SECOND)
    assert await open_cases() == before + 1
    assert await cases("status=open") == {first: "open"}
    assert await cases("status=expired") == {second: "expired"}
    assert await cases("") == {first: "open", second: "expired"}
    assert await cases("status=rejected") == {}
    assert await cases("taken=me") == {first: "open"}
    assert await cases("taken=nobody") == {}


# --- Blocked payments ---


async def test_approving_a_blocked_payment_only_says_it_was_genuine(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    payee = new_account()
    decision_id = await blocked(client, analyst, customer, payee_id=payee)
    case_id = await case_of(analyst, decision_id)
    assert (await read(analyst, case_id))["decide_by"] is None
    # Whatever the customer has stopped, since no money goes.
    await stop(client, customer)
    await decided(analyst, decision_id, "approve")
    await allow(analyst, customer)

    assert await history(analyst, decision_id) == [("case", "genuine")]
    assert await count(app, Transfer, customer) == 0
    # They were never paid, so they are still new to the customer.
    again = await pay(client, customer, payee_id=payee)
    assert (await facts(app, again["decision_id"]))["new_payee"] == 1


async def test_the_payment_system_has_nothing_to_ask_about_other_payments(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    allowed = await send(client, customer)
    login = await send(client, customer, "login", success=True)
    checked = await challenged(client, await regular_customer(app, client))
    stopped = await blocked(client, analyst, new_account())
    await decided(analyst, stopped, "approve")
    for decision_id in (allowed, login, checked, stopped):
        response = await ask(client, decision_id)
        assert response.status_code == 422
        assert response.json()["detail"] == "Only a payment that was held waits for staff."


async def test_a_blocked_payment_does_not_expire(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    decision_id = await blocked(client, analyst, customer)
    async with AsyncSession(app.state.engine) as session, session.begin():
        await session.execute(
            update(Case)
            .where(Case.decision_id == decision_id)
            .values(created_at=func.now() - 30 * DAY)
        )
    assert (await detail(analyst, decision_id))["case"]["status"] == "open"
    await decided(analyst, decision_id, "reject")


# --- At the same moment ---


@asynccontextmanager
async def holding_case(app: FastAPI, decision_id: str) -> AsyncIterator[AsyncSession]:
    """The case is locked, as it is while somebody decides on it or the payment system asks."""
    async with AsyncSession(app.state.engine) as session, session.begin():
        await session.execute(
            select(Case.id).where(Case.decision_id == decision_id).with_for_update(key_share=True)
        )
        yield session


async def test_asking_waits_for_a_decision_in_progress(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    """Approving waits for the customer's row here, and has the case already."""
    decision_id = await held(client, customer)
    case_id = await case_of(analyst, decision_id)
    async with holding(app, customer):
        approving = asyncio.create_task(analyst.post(f"/api/cases/{case_id}/approve"))
        assert await still_waiting(approving)
        asking = asyncio.create_task(answer(client, decision_id))
        assert await still_waiting(asking)
    assert (await approving).status_code == 200
    assert await asking == ("approved", True)


async def test_time_that_runs_out_while_waiting_counts(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    """Otherwise it could be approved right after the payment system heard that it had expired."""
    decision_id = await held(client, customer)
    case_id = await case_of(analyst, decision_id)
    async with holding_case(app, decision_id) as session:
        approving = asyncio.create_task(analyst.post(f"/api/cases/{case_id}/approve"))
        asking = asyncio.create_task(answer(client, decision_id))
        assert await still_waiting(approving) and await still_waiting(asking)
        # A moment after both requests started.
        await session.execute(
            update(Case)
            .where(Case.decision_id == decision_id)
            .values(decide_by=func.clock_timestamp())
        )
    assert (await approving).json()["detail"].startswith("This case has expired")
    assert await asking == ("expired", False)
    assert await count(app, Transfer, customer) == 0


async def test_a_stop_during_the_question_keeps_the_money(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    decision_id = await held(client, customer)
    await decided(analyst, decision_id, "approve")
    async with holding(app, customer) as session:
        await save_stop(session, customer)
        asking = asyncio.create_task(answer(client, decision_id))
        assert await still_waiting(asking)
    assert await asking == ("approved", False)
    assert await count(app, Transfer, customer) == 0


async def test_questions_sent_together_get_the_same_answer(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    for _ in range(5):
        decision_id = await held(client, customer, payee_id=new_account())
        await decided(analyst, decision_id, "approve")
        stopping = asyncio.create_task(stop(client, customer))
        answers = await asyncio.gather(*(answer(client, decision_id) for _ in range(5)))
        await stopping
        assert len(set(answers)) == 1
        async with AsyncSession(app.state.engine) as session:
            moved = await session.scalar(
                select(func.count()).where(Transfer.decision_id == decision_id)
            )
        assert moved == int(answers[0][1])
        await allow(analyst, customer)


async def test_deciding_and_asking_together(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    """Each locks two rows. In a different order, they could wait for each other forever."""
    for _ in range(5):
        decision_id = await held(client, customer, payee_id=new_account())
        approving = asyncio.create_task(decided(analyst, decision_id, "approve"))
        answers = await asyncio.gather(*(answer(client, decision_id) for _ in range(5)))
        await approving
        assert set(answers) <= {("waiting", False), ("approved", True)}
        assert await answer(client, decision_id) == ("approved", True)


# --- Clients ---


async def test_a_client_asks_only_about_its_own_payments(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    decision_id = await held(client, customer)
    await decided(analyst, decision_id, "approve")
    stranger = await new_api_key(app)
    for unknown in (await ask(client, decision_id, stranger), await ask(client, str(uuid4()))):
        assert unknown.status_code == 404
        assert unknown.json()["detail"] == "No decision with this ID was made for this API key."
    assert (await ask(client, decision_id, "wrong")).status_code == 401
    # Signed-in staff use the dashboard, not the clients' API.
    body = {"decision_id": decision_id}
    assert (await analyst.post("/v1/staff-decisions", json=body)).status_code == 401
    case = await read(analyst, await case_of(analyst, decision_id))
    assert case["answered_at"] is None


@pytest.mark.parametrize(
    "body", [{}, {"decision_id": "1"}, {"decision_id": None}, {"decision_id": 1}]
)
async def test_invalid_questions_are_rejected(client: AsyncClient, body: dict[str, Any]) -> None:
    headers = {"X-API-Key": API_KEY}
    assert (await client.post("/v1/staff-decisions", json=body, headers=headers)).status_code == 422
    # It is for RiskShield to say.
    more = {"decision_id": str(uuid4()), "go_ahead": True}
    assert (await client.post("/v1/staff-decisions", json=more, headers=headers)).status_code == 422


async def test_questions_have_a_limit_of_their_own(
    app: FastAPI, client: AsyncClient, customer: str
) -> None:
    """A payment system may ask about everything it holds at once."""
    decision_id = await held(client, customer)
    app.state.staff_decision_limiter = RateLimiter(2, Clock())
    questions = [await ask(client, decision_id) for _ in range(3)]
    assert [question.status_code for question in questions] == [200, 200, 429]
    assert questions[-1].headers["retry-after"] == "1"
    assert (await pay(client, customer))["outcome"] == "allow"
    assert (await stop(client, customer)).status_code == 200
    # And the other way around.
    for limiter in ("rate_limiter", "report_limiter", "check_limiter", "stop_limiter"):
        setattr(app.state, limiter, RateLimiter(1, Clock()))
    app.state.staff_decision_limiter = RateLimiter(2, Clock())
    assert (await stop(client, customer)).status_code == 200
    assert (await stop(client, customer)).status_code == 429
    assert (await ask(client, decision_id)).status_code == 200


@pytest.mark.parametrize(
    "values",
    [
        {"go_ahead": True},  # without a time
        {"answered_at": func.now()},  # without an answer
        {"go_ahead": True, "answered_at": func.now()},  # nobody approved it
        {"go_ahead": False, "answered_at": func.now(), "decide_by": None},  # a blocked one
        {"status": "expired"},  # worked out, never saved
    ],
)
async def test_the_database_refuses_impossible_answers(
    app: FastAPI, client: AsyncClient, customer: str, values: dict[str, Any]
) -> None:
    decision_id = await held(client, customer)
    async with AsyncSession(app.state.engine) as session:
        with pytest.raises(IntegrityError):
            await session.execute(
                update(Case).where(Case.decision_id == decision_id).values(**values)
            )
