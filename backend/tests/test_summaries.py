"""Claude writes a summary of a customer's open cases when staff ask for one. Never the real Claude
here, so nothing leaves this computer and nothing costs money.
"""

import asyncio
import json
import re
import subprocess
import sys
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from threading import Thread
from typing import Any
from uuid import UUID, uuid4

import anthropic
import httpx2
import pretend_claude
import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response
from pydantic import SecretStr, ValidationError
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from alembic import command
from app import summaries as program
from app.core.config import Settings, SummarySettings
from app.core.database import create_engine
from app.core.migrations import alembic_config
from app.main import create_app
from app.models import AiSummary, AuditLog, Case, Customer, Rule, Transfer
from app.models.enums import SummaryProblem
from app.seed import seed_api_key, seed_rules
from app.services import ai_summaries as service
from app.services import summary_facts
from app.services.ai_summaries import (
    CLAIMED_FOR,
    GIVE_UP_AFTER,
    MOST_REQUESTS,
    PROGRAM_WITH_KEY,
    SHOW_PROBLEM_FOR,
    claim_summaries,
    count_request,
    save_result,
)
from app.services.summary_facts import (
    CustomerFacts,
    SummaryText,
    collect_facts,
    has_private_data,
    how_long,
    mistakes_in,
    numbers_in,
)
from app.services.transactions import get_transaction
from app.summaries import EXAMPLE, new_claude, start_writing
from tests.conftest import API_KEY, signed_in
from tests.databases import recreate_database
from tests.test_accounts import new_account
from tests.test_held_payments import blocked, case_of, decided, held, holding_case, set_time_left
from tests.test_payment_reviews import mark
from tests.test_payment_stops import pay, still_waiting, stop
from tests.test_taking_cases import email

MINUTE, SECOND = timedelta(minutes=1), timedelta(seconds=1)
KEY = "sk-ant-very-secret"
SETTINGS = SummarySettings(
    claude_api_key=SecretStr(KEY),
    claude_model="claude-haiku-5-5",
    claude_requests_per_day=200,
    claude_url="https://api.anthropic.com",
)
GOOD = {
    "what_happened": "A payment to payee A was stopped.",
    "unusual": "The customer never paid payee A before.",
    "check_first": "Ask the customer whether they know payee A.",
}


@pytest.fixture(scope="module")
def own_settings(settings: Settings) -> Settings:
    """A database of its own, because the limit counts the requests for everyone's summaries."""
    own = settings.model_copy(update={"postgres_db": "riskshield_test_summaries"})
    recreate_database(own)
    command.upgrade(alembic_config(own), "head")
    return own


@pytest.fixture
async def own(own_settings: Settings) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(own_settings.database_url)
    async with AsyncSession(engine) as session, session.begin():
        await seed_api_key(session, SecretStr(API_KEY))
        await seed_rules(session)
    yield engine
    async with AsyncSession(engine) as session, session.begin():
        await session.execute(text("DELETE FROM ai_summaries"))
    await engine.dispose()


@pytest.fixture
async def app(own: AsyncEngine, own_settings: Settings) -> AsyncIterator[FastAPI]:
    app = create_app(own_settings)
    async with app.router.lifespan_context(app):
        yield app


@pytest.fixture
async def staff(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with signed_in(app, "analyst") as client:
        yield client


@pytest.fixture
async def ready(own_settings: Settings) -> AsyncIterator[None]:
    """As if the program was running with a key."""
    engine = create_engine(own_settings.database_url, PROGRAM_WITH_KEY)
    async with engine.connect():
        yield
    await engine.dispose()


Answer = dict[str, str] | httpx2.Response | Exception


class Claude:
    """Answers with whatever comes next, or with a good summary. Keeps what it was asked."""

    def __init__(
        self, *answers: Answer, meanwhile: Callable[[], Awaitable[None]] | None = None
    ) -> None:
        self.answers = list(answers)
        self.meanwhile = meanwhile
        self.requests: list[httpx2.Request] = []

    async def answer(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if self.meanwhile:
            await self.meanwhile()
        answer = self.answers.pop(0) if self.answers else GOOD
        if isinstance(answer, Exception):
            raise answer
        return says(json.dumps(answer)) if isinstance(answer, dict) else answer

    def client(self) -> anthropic.AsyncAnthropic:
        transport = httpx2.MockTransport(self.answer)
        return new_claude(SETTINGS).with_options(
            http_client=anthropic.DefaultAsyncHttpxClient(transport=transport)
        )

    async def write(self, engine: AsyncEngine, **changes: Any) -> None:
        """When the program looks once."""
        writing: dict[UUID, asyncio.Task[None]] = {}
        async with self.client() as client:
            await start_writing(engine, client, SETTINGS.model_copy(update=changes), writing)
            await asyncio.gather(*writing.values())
        assert writing == {}

    @property
    def told(self) -> list[str]:
        """What it got each time, apart from the instructions."""
        return [json.loads(request.content)["messages"][0]["content"] for request in self.requests]


def says(text: str, stop_reason: str = "end_turn") -> httpx2.Response:
    return httpx2.Response(
        200,
        json={
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": "claude-haiku-5-5",
            # It thinks first, and only says that it did.
            "content": [
                {"type": "thinking", "thinking": "", "signature": "x"},
                {"type": "text", "text": text},
            ],
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {"input_tokens": 1_200, "output_tokens": 300},
        },
    )


def fails(status: int, message: str = "Told you.") -> httpx2.Response:
    error = {"type": "invalid_request_error", "message": message}
    return httpx2.Response(status, json={"type": "error", "error": error})


async def ask(staff: AsyncClient, case_id: str) -> Response:
    return await staff.post(f"/api/cases/{case_id}/summary")


async def asked(staff: AsyncClient, case_id: str) -> dict[str, Any]:
    response = await ask(staff, case_id)
    assert response.status_code == 200, response.text
    state: dict[str, Any] = response.json()
    return state


async def look(staff: AsyncClient, case_id: str) -> dict[str, Any]:
    response = await staff.get(f"/api/cases/{case_id}/summary")
    assert response.status_code == 200, response.text
    state: dict[str, Any] = response.json()
    return state


async def held_case(client: AsyncClient, staff: AsyncClient, customer: str, **changes: Any) -> str:
    return await case_of(staff, await held(client, customer, **changes))


async def rows(engine: AsyncEngine) -> list[AiSummary]:
    async with AsyncSession(engine) as session:
        return list(await session.scalars(select(AiSummary).order_by(AiSummary.id)))


async def time_passes(engine: AsyncEngine, time: timedelta) -> None:
    async with AsyncSession(engine) as session, session.begin():
        await session.execute(
            update(AiSummary).values(
                created_at=AiSummary.created_at - time,
                claimed_until=AiSummary.claimed_until - time,
                finished_at=AiSummary.finished_at - time,
            )
        )


async def facts_of(engine: AsyncEngine, customer: str) -> CustomerFacts:
    async with AsyncSession(engine) as session:
        customer_id = await session.scalar(
            select(Customer.id).where(Customer.external_ref == customer)
        )
        assert customer_id
        facts = await collect_facts(session, customer_id)
    assert facts
    return facts


NOTHING = {"can_ask": True, "waiting": False, "problem": None, "summary": None}


# --- Asking for one ---


@pytest.mark.usefixtures("ready")
async def test_staff_ask_and_everyone_sees_it(
    own: AsyncEngine, app: FastAPI, client: AsyncClient, staff: AsyncClient
) -> None:
    customer = new_account()
    first = await held_case(client, staff, customer, payee_id="the_payee")
    second = await held_case(client, staff, customer, payee_id="another")
    assert await look(staff, first) == NOTHING

    waiting = {**NOTHING, "can_ask": False, "waiting": True}
    assert await asked(staff, first) == waiting
    async with signed_in(app, "admin") as other:
        # It's about the customer, so it's the same one on all of their cases.
        assert await look(other, second) == waiting
        assert await asked(other, second) == waiting
        claude = Claude()
        await claude.write(own)
        state = await look(other, second)
    assert len(claude.requests) == 1
    summary = state.pop("summary")
    assert state == {"can_ask": False, "waiting": False, "problem": None}
    assert abs(datetime.fromisoformat(summary.pop("written_at")) - datetime.now(UTC)) < 10 * SECOND
    assert UUID(summary.pop("id"))
    assert summary == {
        **GOOD,
        "requested_by": await email(staff),
        "names": {"payee A": "the_payee", "payee B": "another", "device A": f"dev_{customer}"},
        "payments": 2,
        "open_payments": 2,
        "out_of_date": False,
    }
    # Nobody pays for the same summary twice.
    assert (await asked(staff, first))["waiting"] is False
    await claude.write(own)
    assert len(claude.requests) == 1

    async with AsyncSession(own) as session:
        entries = await session.scalars(
            select(AuditLog).where(AuditLog.action == "case.summary_requested")
        )
        [entry] = [entry for entry in entries if entry.target_id in (UUID(first), UUID(second))]
    assert (entry.target_type, str(entry.target_id)) == ("case", first)
    assert entry.details == {"customer_id": customer}
    [saved] = await rows(own)
    assert (saved.requests, saved.input_tokens, saved.output_tokens) == (1, 1_200, 300)
    assert (saved.model, saved.requested_by) == ("claude-haiku-5-5", entry.actor_id)


@pytest.mark.usefixtures("ready")
async def test_a_new_one_only_after_something_changed(
    own: AsyncEngine, app: FastAPI, client: AsyncClient, staff: AsyncClient
) -> None:
    customer = new_account()
    first = await held_case(client, staff, customer)
    await asked(staff, first)
    await Claude().write(own)

    # A payment comes in, and the new case shows the summary too.
    decision_id = await held(client, customer)
    second = await case_of(staff, decision_id)
    for case_id in (first, second):
        state = await look(staff, case_id)
        assert (state["can_ask"], state["summary"]["out_of_date"]) == (True, True)
    state = await asked(staff, second)
    # The old one stays until the new one is there.
    assert (state["can_ask"], state["waiting"], state["summary"]["payments"]) == (False, True, 1)
    await Claude({**GOOD, "unusual": "Another one."}).write(own)
    state = await look(staff, first)
    assert (state["summary"]["unusual"], state["summary"]["payments"]) == ("Another one.", 2)
    assert (state["can_ask"], state["summary"]["out_of_date"]) == (False, False)

    # Nobody decides in time.
    await set_time_left(app, decision_id, -SECOND)
    assert (await look(staff, first))["summary"]["out_of_date"] is True

    # Staff decide on the last one. What they read stays, but there is nothing more to ask.
    await staff.post(f"/api/cases/{first}/reject")
    state = await look(staff, first)
    assert (state["can_ask"], state["summary"]["unusual"]) == (False, "Another one.")
    refused = await ask(staff, first)
    assert (refused.status_code, refused.json()["detail"]) == (
        409,
        "This customer has no open cases any more.",
    )
    # A later case isn't what it was about.
    third = await held_case(client, staff, customer)
    assert await look(staff, third) == NOTHING


@pytest.mark.usefixtures("ready")
async def test_two_people_who_ask_together_get_one(
    own: AsyncEngine, client: AsyncClient, staff: AsyncClient
) -> None:
    case_id = await held_case(client, staff, new_account())
    states = await asyncio.gather(*(asked(staff, case_id) for _ in range(8)))
    assert all(state["waiting"] for state in states)
    claude = Claude()
    await asyncio.gather(*(claude.write(own) for _ in range(4)))
    assert len(claude.requests) == len(await rows(own)) == 1
    async with AsyncSession(own) as session:
        entries = await session.scalar(
            select(func.count()).where(
                AuditLog.action == "case.summary_requested", AuditLog.target_id == UUID(case_id)
            )
        )
    assert entries == 1


async def test_nobody_can_ask_while_it_is_switched_off(
    own: AsyncEngine, own_settings: Settings, client: AsyncClient, staff: AsyncClient
) -> None:
    case_id = await held_case(client, staff, new_account())
    # Running without a key isn't enough.
    without_key = create_engine(own_settings.database_url, service.PROGRAM)
    async with without_key.connect():
        assert await look(staff, case_id) == {**NOTHING, "can_ask": False}
        refused = await ask(staff, case_id)
    await without_key.dispose()
    assert (refused.status_code, refused.json()["detail"]) == (
        409,
        "AI summaries are switched off at the moment.",
    )
    assert await rows(own) == []


@pytest.mark.usefixtures("ready")
async def test_only_staff_and_only_for_cases_that_exist(
    app: FastAPI, client: AsyncClient, staff: AsyncClient
) -> None:
    case_id = await held_case(client, staff, new_account())
    address = f"/api/cases/{case_id}/summary"
    assert (await client.get(address)).status_code == 401
    assert (await client.post(address)).status_code == 401
    other_site = await staff.post(address, headers={"Origin": "https://evil.example"})
    assert other_site.status_code == 403
    assert (await look(staff, case_id))["waiting"] is False
    for missing, status in ((uuid4(), 404), ("nonsense", 422)):
        assert (await staff.get(f"/api/cases/{missing}/summary")).status_code == status
        assert (await staff.post(f"/api/cases/{missing}/summary")).status_code == status


# --- What Claude gets ---


async def test_claude_gets_the_facts_without_any_ids(
    own: AsyncEngine, app: FastAPI, client: AsyncClient, staff: AsyncClient
) -> None:
    customer = new_account()
    await decided(staff, await held(client, customer, payee_id="old_friend"), "approve")
    await decided(staff, await held(client, customer), "reject")
    late = await held(client, customer)
    await set_time_left(app, late, -SECOND)
    note = "Called them on 98765 43210"
    first = await held(client, customer, amount_paise=4_500_050, payee_id="the_payee")
    second = await held(
        client, customer, payee_id="old_friend", device_id="other_phone", ip="203.0.113.7"
    )
    third = await held(client, customer, payee_id="the_payee")
    await staff.post(f"/api/cases/{await case_of(staff, first)}/notes", json={"body": note})
    # Made as if some time was between them.
    async with AsyncSession(own) as session, session.begin():
        for decision_id, minutes in ((first, 200), (second, 14)):
            await session.execute(
                text(
                    "UPDATE events SET received_at = received_at - make_interval(mins => :minutes)"
                    " FROM decisions WHERE decisions.event_id = events.id AND decisions.id = :id"
                ),
                {"minutes": minutes, "id": UUID(decision_id)},
            )
        await session.execute(
            update(Transfer)
            .where(Transfer.payer_ref == customer)
            .values(moved_at=Transfer.moved_at - timedelta(days=3))
        )
    facts = await facts_of(own, customer)
    assert facts.names == {
        "payee A": "the_payee",
        "payee B": "old_friend",
        "device A": f"dev_{customer}",
        "device B": "other_phone",
    }
    assert facts.case_ids == [await case_of_id(staff, d) for d in (first, second, third)]
    lines = facts.text.splitlines()
    assert lines[:5] == [
        "<customer>",
        "Waiting for a decision by staff: 3 payments, together ₹95,000.50:"
        " 3 held, so the money waits for staff",
        "To payee A: 2 payments, together ₹70,000.50",
        "Other payments of the customer that needed a decision in the last 30 days:"
        " 1 approved, 1 rejected, 1 not decided in time",
        "</customer>",
    ]
    payments = facts.text.split("<payment>\n")[1:]
    assert [payment.splitlines()[0] for payment in payments] == [
        "₹45,000.50 to payee A from device A, held",
        "₹25,000 to payee B from device B, held",
        "₹25,000 to payee A from device A, held",
    ]
    assert "Came in" not in payments[0]
    assert "\nCame in 3 hours after the one above\n" in payments[1]
    assert "\nCame in 14 minutes after the one above\n" in payments[2]
    assert (
        "- New device, large amount (Device first used less than an hour ago, amount ₹45,0"
        in (payments[0])
    )
    assert "\n- never paid payee A before\n" in payments[0]
    assert "\n- paid payee B before: 1 payment, the first 2 days earlier\n" in payments[1]
    # Nobody can tell who or where it was.
    hidden = {
        customer,
        *facts.names.values(),
        "203.0.113.7",
        *(first, second, third),
        await email(staff),
        "98765",
        "Called",
        "2026",
    }
    assert not [value for value in hidden if value.lower() in facts.text.lower()]
    assert {customer, *facts.names.values(), "203.0.113.7"} < facts.private
    assert not has_private_data(facts)


async def case_of_id(staff: AsyncClient, decision_id: str) -> UUID:
    return UUID(await case_of(staff, decision_id))


async def test_blocked_payments_and_a_customer_who_stopped_everything(
    own: AsyncEngine, client: AsyncClient, staff: AsyncClient
) -> None:
    customer = new_account()
    await blocked(client, staff, customer, amount_paise=10_000)
    await held(client, customer)
    await stop(client, customer)
    facts = await facts_of(own, customer)
    assert (
        "Waiting for a decision by staff: 2 payments, together ₹25,100:"
        " 1 held, so the money waits for staff; 1 blocked, so the money didn't leave\n"
        "No other payments of the customer needed a decision by staff in the last 30 days\n"
        "All payments by the customer are stopped now, until staff allow them again\n"
    ) in facts.text
    assert "₹100 to payee A from device A, blocked\n" in facts.text
    assert "- Confirmed mule (Payer or payee is a confirmed mule)\n" in facts.text


async def test_a_single_payment(own: AsyncEngine, client: AsyncClient, staff: AsyncClient) -> None:
    customer = new_account()
    await held(client, customer)
    facts = await facts_of(own, customer)
    line = (
        "Waiting for a decision by staff: 1 payment, ₹25,000: 1 held, so the money waits for staff"
    )
    assert facts.text.startswith(f"<customer>\n{line}\nNo other payments")
    assert facts.text.count("₹25,000 to payee A") == 1
    # Nothing to compare with, which isn't the same as 0 times as much.
    assert "- no payments in 90 days" in facts.text and " times " not in facts.text


async def test_a_payment_smaller_than_usual(
    own: AsyncEngine, client: AsyncClient, staff: AsyncClient
) -> None:
    customer = new_account()
    assert (await pay(client, customer, amount_paise=500_000))["outcome"] == "allow"
    async with AsyncSession(own) as session, session.begin():
        await session.execute(
            update(Transfer)
            .where(Transfer.payer_ref == customer)
            .values(moved_at=Transfer.moved_at - timedelta(days=40))
        )
    await blocked(client, staff, customer, amount_paise=10_000)
    facts = await facts_of(own, customer)
    assert "- the largest of those was ₹5,000, and this one is smaller\n" in facts.text


async def test_fraud_and_a_largest_payment_to_compare_with(
    own: AsyncEngine, client: AsyncClient, staff: AsyncClient
) -> None:
    customer = new_account()
    for payee, amount in (("shop", 200_000), ("shop", 100_000), ("thief", 50_000)):
        answer = await pay(client, customer, payee_id=payee, amount_paise=amount)
        assert answer["outcome"] == "allow"
    await mark(staff, answer["decision_id"], "fraud")
    async with AsyncSession(own) as session, session.begin():
        await session.execute(
            update(Transfer)
            .where(Transfer.payer_ref == customer)
            .values(moved_at=Transfer.moved_at - timedelta(days=40))
        )
    await held(client, customer, payee_id="thief")
    await held(client, customer, payee_id=customer, amount_paise=2_100_000)
    facts = await facts_of(own, customer)
    first, second = facts.text.split("<payment>\n")[1:]
    assert (
        "- 3 payments in 90 days, before the last 24 hours\n"
        "- the largest of those was ₹2,000, and this one is 12.5 times that\n"
        "- paid payee A before: 1 payment, the first 40 days earlier, and 1 marked as fraud\n"
    ) in first
    assert second.startswith("₹21,000 to the customer's own account from device A, held\n")
    assert "paid the customer's own account" not in second
    assert facts.names == {"payee A": "thief", "device A": f"dev_{customer}"}


async def test_facts_that_would_be_unclear_without_the_page_say_more(
    own: AsyncEngine, client: AsyncClient, staff: AsyncClient
) -> None:
    customer = new_account()
    for _ in range(5):
        await pay(client, customer, payee_id="shop", amount_paise=200_000)
    async with AsyncSession(own) as session, session.begin():
        await session.execute(
            update(Transfer)
            .where(Transfer.payer_ref == customer)
            .values(moved_at=Transfer.moved_at - timedelta(days=40))
        )
    await pay(client, customer, payee_id="stranger", amount_paise=100_000)
    await held(client, customer, payee_id="stranger")
    cleared = {"verdict": "cleared", "note": "x"}
    await staff.post(f"/api/accounts/{customer}/review", json=cleared)
    await held(client, customer, payee_id="shop")
    first, second = (await facts_of(own, customer)).text.split("<payment>\n")[1:]
    # New, although there was a payment a moment before.
    assert (
        "- new payee, which means never paid before or first paid less than 24 hours ago\n" in first
    )
    assert "- paid payee A before: 1 payment, the first less than a minute earlier\n" in first
    # Not only this payment, which is 12.5 times as much.
    assert (
        "- everything sent to new payees in 24 hours, added up, is 13 times the customer's"
        " largest payment in 90 days\n"
    ) in first
    # Nobody had a reason to look, which says nothing about the customer.
    assert "cleared" not in first and "found it honest" not in first
    assert "- payee the customer has paid before\n" in second
    assert (
        "- staff looked at money passing through the customer's account and found it honest\n"
    ) in second


async def test_what_staff_decided_long_ago_does_not_count(
    own: AsyncEngine, client: AsyncClient, staff: AsyncClient
) -> None:
    customer = new_account()
    old = await held(client, customer)
    await decided(staff, old, "reject")
    await held(client, customer)

    async def decided_days_ago(days: int) -> str:
        async with AsyncSession(own) as session, session.begin():
            await session.execute(
                update(Case)
                .where(Case.decision_id == UUID(old))
                .values(resolved_at=func.now() - timedelta(days=days))
            )
        return (await facts_of(own, customer)).text

    assert "needed a decision in the last 30 days: 1 rejected\n" in await decided_days_ago(29)
    assert "No other payments of the customer needed" in await decided_days_ago(31)


@pytest.mark.usefixtures("ready")
async def test_all_facts_are_from_the_same_moment(
    own: AsyncEngine, client: AsyncClient, staff: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Even if someone decides while they are being read."""
    customer = new_account()
    first, second = [await held_case(client, staff, customer) for _ in range(2)]

    async def decide_and_read(session: AsyncSession, decision_id: UUID) -> Any:
        await staff.post(f"/api/cases/{first}/reject")
        return await get_transaction(session, decision_id)

    monkeypatch.setattr(summary_facts, "get_transaction", decide_and_read)
    await asked(staff, second)
    claude = Claude()
    await claude.write(own)
    assert "Waiting for a decision by staff: 2 payments" in claude.told[0]
    assert "No other payments of the customer needed" in claude.told[0]


@pytest.mark.usefixtures("ready")
async def test_only_the_most_urgent_ones(
    own: AsyncEngine, app: FastAPI, client: AsyncClient, staff: AsyncClient
) -> None:
    customer = new_account()
    decisions = [
        await held(client, customer, amount_paise=2_500_000 + number * 100) for number in range(9)
    ]
    # Blocked after 10 payments in 10 minutes, and these have no time limit.
    others = [await pay(client, customer, amount_paise=2_600_000) for _ in range(3)]
    assert "block" in [other["outcome"] for other in others]
    await set_time_left(app, decisions[8], timedelta(hours=1))
    facts = await facts_of(own, customer)
    assert len(facts.case_ids) == 12
    assert str(facts.case_ids[0]) == await case_of(staff, decisions[8])
    assert (
        "Waiting for a decision by staff: 12 payments. These are the most urgent ones:"
        " 10 payments, together ₹" in facts.text
    )
    assert facts.text.count("<payment>") == 10
    # By time, because that is how one thinks about them.
    amounts = re.findall(r"<payment>\n₹([\d,]+)", facts.text)
    assert amounts[:9] == [f"25,00{number}" for number in range(9)]

    case_id = str(facts.case_ids[0])
    await asked(staff, case_id)
    await Claude().write(own)
    summary = (await look(staff, case_id))["summary"]
    assert (summary["payments"], summary["open_payments"]) == (10, 12)
    assert summary["out_of_date"] is False


@pytest.mark.usefixtures("ready")
@pytest.mark.parametrize("where", ["own", "someone else's", "phone number", "email address"])
async def test_nothing_is_sent_if_an_id_is_in_the_name_of_a_rule(
    own: AsyncEngine, client: AsyncClient, staff: AsyncClient, where: str
) -> None:
    customer, other = new_account(), new_account()
    await pay(client, other, amount_paise=100)
    name = {
        "own": f"Watch {customer.upper()}!",
        "someone else's": f"Like {other}.",
        "phone number": "Call 9876543210 first",
        "email address": "Ask fraud@example.com",
    }[where]
    async with AsyncSession(own) as session, session.begin():
        renamed = await session.scalar(
            update(Rule)
            .where(Rule.name == "New device, large amount")
            .values(name=name)
            .returning(Rule.id)
        )
    try:
        case_id = await held_case(client, staff, customer)
    finally:
        async with AsyncSession(own) as session, session.begin():
            await session.execute(
                update(Rule).where(Rule.id == renamed).values(name="New device, large amount")
            )
    await asked(staff, case_id)
    claude = Claude()
    await claude.write(own)
    assert claude.requests == []
    assert (await look(staff, case_id))["problem"] == "private_data"
    [saved] = await rows(own)
    assert saved.requests == 0


def test_ids_are_found_only_as_whole_words() -> None:
    def found(text: str, *private: str) -> bool:
        return has_private_data(CustomerFacts(text, [], {}, frozenset(private)))

    assert found("to ACC-1, held", "acc-1")
    assert found("rule_acc_7_x", "acc_7")
    # Rather too often than not often enough.
    assert found("₹45,000 to payee A", "45")
    assert not found("₹45,000 to payee A", "5", "ayee", "00")
    assert not found("₹99,99,99,999.99 in 90 days")
    assert found("a.b (c)", "a.b") and not found("axb", "a.b")


async def test_the_request(own: AsyncEngine) -> None:
    claude = Claude()
    answer = await program.ask_claude(claude.client(), "claude-haiku-5-5", EXAMPLE)
    assert isinstance(answer.result, SummaryText)
    [request] = claude.requests
    assert (request.method, str(request.url)) == ("POST", "https://api.anthropic.com/v1/messages")
    assert request.headers["authorization"] == f"Bearer {KEY}"
    body = json.loads(request.content)
    assert body.keys() == {"model", "max_tokens", "system", "messages", "output_config"}
    assert (body["model"], body["max_tokens"]) == ("claude-haiku-5-5", 2_000)
    assert body["messages"] == [{"role": "user", "content": f"<facts>\n{EXAMPLE.text}\n</facts>"}]
    assert body["output_config"]["effort"] == "low"
    shape = body["output_config"]["format"]["schema"]
    assert shape["required"] == [*shape["properties"]] == [*GOOD]


def test_other_settings_for_claude_on_this_computer_do_not_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Such as those of Claude Code. Otherwise it could cost money without anyone's wish."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "someone-elses")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "someone-elses")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://elsewhere.example")
    monkeypatch.setenv("CLAUDE_API_KEY", "")
    assert SummarySettings().claude_api_key.get_secret_value() == ""
    claude = new_claude(SETTINGS)
    assert claude.auth_headers == {"Authorization": f"Bearer {KEY}"}
    assert str(claude.base_url) == "https://api.anthropic.com"


# --- Checking what Claude wrote ---


def problems(changes: dict[str, str] | str, facts: str = EXAMPLE.text) -> list[str]:
    changes = {"unusual": changes} if isinstance(changes, str) else changes
    answer = SummaryText.model_validate({**GOOD, **changes})
    return mistakes_in(answer, EXAMPLE._replace(text=facts))


@pytest.mark.parametrize(
    "text",
    [
        "₹49,000 is 14 times the largest payment of ₹3,500 in 90 days.",
        "They sent ₹ 49,000.00, then Rs. 25,000 and 74,000 rupees in all.",
        "Two payments, 6 minutes apart, from a 3-hour-old device A.",
        "This one is 7.1 times that. Double-check who payee A is.",
        "One of them was first, and the second came later.",
        "Payee A got both, a few minutes apart.",
    ],
)
def test_numbers_from_the_facts_are_fine(text: str) -> None:
    assert problems(text) == []


@pytest.mark.parametrize(
    ("text", "wrong"),
    [
        ("They sent ₹49,500.", "₹49,500"),
        ("They sent ₹74,000 in 3 payments and ₹24,000 more.", "₹24,000"),
        # The number is there, but it counts something else.
        ("They sent ₹14.", "₹14"),
        ("They sent 49,000 payments.", "49,000"),
        ("That is 14% of it.", "14%"),
        ("That is 14 per cent of it.", "14 per cent"),
        ("They sent ₹49k.", "₹49k"),
        ("They sent 3 lakh.", "3 lakh, lakh"),
        ("Five payments came in.", "Five"),
        ("This is double the usual amount.", "double"),
        ("Thousands were sent.", "Thousands"),
        ("The phone is 0.3 hours old.", "0.3"),
    ],
)
def test_other_numbers_are_not(text: str, wrong: str) -> None:
    for part in GOOD:
        assert problems({part: text}) == [f"These numbers aren't in the facts: {wrong}."]


def test_percent_can_be_written_as_a_word() -> None:
    facts = "passed on 80% of money received in 24 hours, 5% before"
    assert problems("They passed on 80 percent, and 5 per cent before.", facts) == []


def test_a_number_can_be_in_the_name_of_a_rule() -> None:
    assert problems("The rule is about 2 lakh or 60%.", "- Over 2 lakh and 60% (New payee)") == []


@pytest.mark.parametrize(
    ("text", "wrong"),
    [
        ("Staff should reject this.", "reject"),
        ("Approve it if they know payee A.", "Approve"),
        ("We recommend a call.", "recommend"),
        ("This can be approved.", "be approved"),
    ],
)
def test_no_advice_on_what_to_decide(text: str, wrong: str) -> None:
    assert problems(text) == [f"It tells staff what to decide: {wrong}."]


def test_what_staff_decided_before_can_be_mentioned() -> None:
    assert problems("Staff approved 1 payment and rejected 2.", "1 approved, 2 rejected") == []


def test_nobody_who_is_not_in_the_facts() -> None:
    assert problems("Payee B and device C got it.") == [
        "The facts don't mention device C, payee B."
    ]
    assert problems("The payee A few days ago.") == []


def test_numbers_are_read_with_what_they_count() -> None:
    assert numbers_in("₹1,23,456.50, 80%, 5.6 times, twelve") == {
        ("₹", Decimal("123456.5")): "₹1,23,456.50",
        ("%", Decimal(80)): "80%",
        ("", Decimal("5.6")): "5.6",
        ("", Decimal(12)): "twelve",
    }


@pytest.mark.parametrize(
    ("time", "words"),
    [
        (59 * SECOND, "less than a minute"),
        (MINUTE, "1 minute"),
        (119 * MINUTE, "119 minutes"),
        (120 * MINUTE, "2 hours"),
        (timedelta(hours=47, minutes=59), "47 hours"),
        (timedelta(days=2), "2 days"),
    ],
)
def test_how_long(time: timedelta, words: str) -> None:
    assert how_long(time) == words


# --- When something goes wrong ---

WRONG = {**GOOD, "unusual": "They sent ₹1,23,456."}


@pytest.mark.usefixtures("ready")
async def test_a_summary_with_a_wrong_number_is_never_shown(
    own: AsyncEngine, client: AsyncClient, staff: AsyncClient, capsys: pytest.CaptureFixture[str]
) -> None:
    case_id = await held_case(client, staff, new_account())
    await asked(staff, case_id)
    claude = Claude(WRONG)
    await claude.write(own)
    # The second one is right, and Claude was told what was wrong with the first.
    first, second = claude.told
    assert second == (
        f"{first}\n\nAn earlier summary was thrown away."
        " These numbers aren't in the facts: ₹1,23,456. Write a better one."
    )
    assert (await look(staff, case_id))["summary"]["unusual"] == GOOD["unusual"]
    [saved] = await rows(own)
    # Both cost money.
    assert (saved.requests, saved.input_tokens, saved.output_tokens) == (2, 2_400, 600)
    assert "Wrote a summary (2,400 tokens sent, 600 received)" in capsys.readouterr().out

    case_id = await held_case(client, staff, new_account())
    await asked(staff, case_id)
    claude = Claude(WRONG, WRONG)
    await claude.write(own)
    assert len(claude.requests) == MOST_REQUESTS
    assert await look(staff, case_id) == {**NOTHING, "problem": "check_failed"}
    shown = capsys.readouterr().out
    assert "FAILED to write a summary (2,400 tokens sent, 600 received). These numbers" in shown


@pytest.mark.usefixtures("ready")
@pytest.mark.parametrize(
    ("answer", "requests", "problem", "log"),
    [
        (says("{}"), 2, "check_failed", "It wasn't complete."),
        (says('{"what_happened": "It was cu'), 2, "check_failed", "It wasn't complete."),
        (says(json.dumps({**GOOD, "unusual": " "})), 2, "check_failed", "It wasn't complete."),
        (says(json.dumps({**GOOD, "unusual": "x" * 601})), 2, "check_failed", "It wasn't comp"),
        (says(json.dumps(GOOD), "max_tokens"), 2, "check_failed", "It wasn't complete."),
        (says("", "schema_enforcement_failed"), 2, "check_failed", "It wasn't complete."),
        (says("", "refusal"), 1, "declined", "Claude declined to write it."),
        (fails(400, "Your credit\nis used up."), 1, "request_refused", "400. Your credit is used"),
        (fails(404), 1, "request_refused", "Anthropic answered 404. Told you."),
        (fails(401, f"Wrong: {KEY}"), 1, "key_refused", "Wrong: *** Is CLAUDE_API_KEY in .env ri"),
        (fails(403), 1, "key_refused", "Anthropic answered 403. Told you. Is CLAUDE_API_KEY"),
        (fails(429), 2, "unreachable", "Anthropic answered 429. Told you."),
        (fails(529), 2, "unreachable", "Anthropic answered 529. Told you."),
        (httpx2.Response(502, text="<html>"), 2, "unreachable", "Anthropic answered 502."),
        (httpx2.ConnectError(KEY), 2, "unreachable", "can't be reached (APIConnectionError)."),
        (httpx2.ReadTimeout(KEY), 2, "unreachable", "can't be reached (APITimeoutError)."),
    ],
)
async def test_problems_are_explained(
    own: AsyncEngine,
    client: AsyncClient,
    staff: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    answer: Answer,
    requests: int,
    problem: str,
    log: str,
) -> None:
    monkeypatch.setattr(program, "BUSY_SECONDS", 0)
    customer = new_account()
    case_id = await held_case(client, staff, customer)
    await asked(staff, case_id)
    claude = Claude(answer, answer)
    await claude.write(own)
    assert len(claude.requests) == requests
    # Staff can try again.
    assert await look(staff, case_id) == {**NOTHING, "problem": problem}
    shown = capsys.readouterr().out
    assert "FAILED to write a summary" in shown and log in shown
    assert KEY not in shown and customer not in shown
    await asked(staff, case_id)
    await Claude().write(own)
    assert (await look(staff, case_id))["summary"]["unusual"] == GOOD["unusual"]
    assert (await look(staff, case_id))["problem"] is None


@pytest.mark.usefixtures("ready")
async def test_a_problem_is_shown_for_an_hour(
    own: AsyncEngine, client: AsyncClient, staff: AsyncClient
) -> None:
    case_id = await held_case(client, staff, new_account())
    await asked(staff, case_id)
    await Claude(fails(400)).write(own)
    await time_passes(own, SHOW_PROBLEM_FOR - MINUTE)
    assert (await look(staff, case_id))["problem"] == "request_refused"
    await time_passes(own, MINUTE)
    assert await look(staff, case_id) == NOTHING


@pytest.mark.usefixtures("ready")
async def test_claude_that_was_busy_is_asked_again_after_a_pause(
    own: AsyncEngine, client: AsyncClient, staff: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    pauses = []

    async def sleep(seconds: float) -> None:
        pauses.append(seconds)

    case_id = await held_case(client, staff, new_account())
    await asked(staff, case_id)
    claude = Claude(fails(529))
    with monkeypatch.context() as patch:
        patch.setattr(asyncio, "sleep", sleep)
        await claude.write(own)
    assert pauses == [program.BUSY_SECONDS]
    # Nothing was wrong with an earlier summary.
    assert claude.told[0] == claude.told[1]
    assert (await look(staff, case_id))["summary"]


async def test_a_claude_that_never_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    async def forever() -> None:
        await asyncio.sleep(60)

    monkeypatch.setattr(program, "TIME_LIMIT_SECONDS", 0.05)
    claude = Claude(meanwhile=forever)
    answer = await program.ask_claude(claude.client(), "x", EXAMPLE)
    assert answer == (
        SummaryProblem.UNREACHABLE,
        "Claude can't be reached (TimeoutError).",
        *(True, 0, 0),
    )


def test_writing_one_is_over_before_another_program_may_start_it() -> None:
    longest = MOST_REQUESTS * program.TIME_LIMIT_SECONDS + program.BUSY_SECONDS
    assert timedelta(seconds=longest) <= CLAIMED_FOR - 10 * SECOND
    assert 2 * CLAIMED_FOR < GIVE_UP_AFTER


@pytest.mark.usefixtures("ready")
async def test_staff_can_decide_while_it_is_written(
    own: AsyncEngine, client: AsyncClient, staff: AsyncClient
) -> None:
    customer = new_account()
    first, second = [await held_case(client, staff, customer) for _ in range(2)]

    async def decide() -> None:
        async with asyncio.timeout(5):
            response = await staff.post(f"/api/cases/{first}/reject")
        assert response.status_code == 200

    await asked(staff, second)
    await Claude(meanwhile=decide).write(own)
    # It's about what was open when it was sent.
    summary = (await look(staff, second))["summary"]
    assert (summary["payments"], summary["out_of_date"]) == (2, True)


@pytest.mark.usefixtures("ready")
async def test_nothing_is_sent_if_staff_decided_in_the_meantime(
    own: AsyncEngine, client: AsyncClient, staff: AsyncClient, capsys: pytest.CaptureFixture[str]
) -> None:
    case_id = await held_case(client, staff, new_account())
    await asked(staff, case_id)
    await staff.post(f"/api/cases/{case_id}/reject")
    claude = Claude()
    await claude.write(own)
    assert claude.requests == []
    assert (await look(staff, case_id))["problem"] == "nothing_open"
    assert "FAILED" not in capsys.readouterr().out


@pytest.mark.usefixtures("ready")
async def test_one_that_was_cut_off_is_written_later(
    own: AsyncEngine, client: AsyncClient, staff: AsyncClient
) -> None:
    case_id = await held_case(client, staff, new_account())
    await asked(staff, case_id)
    # The program sends one request, and is stopped before the answer.
    async with AsyncSession(own) as session, session.begin():
        [claimed] = await claim_summaries(session, 5)
        assert await count_request(session, claimed.id, 200)
    claude = Claude(WRONG)
    await claude.write(own)
    assert claude.requests == []
    await time_passes(own, CLAIMED_FOR)
    await claude.write(own)
    # There was only one request left.
    assert len(claude.requests) == 1
    assert (await look(staff, case_id))["problem"] == "check_failed"


@pytest.mark.usefixtures("ready")
async def test_one_that_was_cut_off_twice_is_given_up(
    own: AsyncEngine, client: AsyncClient, staff: AsyncClient
) -> None:
    case_id = await held_case(client, staff, new_account())
    await asked(staff, case_id)
    async with AsyncSession(own) as session, session.begin():
        [claimed] = await claim_summaries(session, 5)
        for _ in range(MOST_REQUESTS):
            await count_request(session, claimed.id, 200)
    await time_passes(own, CLAIMED_FOR)
    claude = Claude()
    await claude.write(own)
    assert claude.requests == []
    assert (await look(staff, case_id))["problem"] == "too_late"


@pytest.mark.usefixtures("ready")
async def test_nobody_waits_for_ever(
    own: AsyncEngine, client: AsyncClient, staff: AsyncClient
) -> None:
    case_id = await held_case(client, staff, new_account())
    await asked(staff, case_id)
    await time_passes(own, GIVE_UP_AFTER - 2 * SECOND)
    assert (await look(staff, case_id))["waiting"] is True
    await time_passes(own, 2 * SECOND)
    assert await look(staff, case_id) == {**NOTHING, "problem": "too_late"}
    # Someone asks again, and only that one is written.
    assert (await asked(staff, case_id))["waiting"] is True
    claude = Claude()
    await claude.write(own)
    assert len(claude.requests) == 1
    assert [row.problem for row in await rows(own)] == ["too_late", None]


@pytest.mark.usefixtures("ready")
async def test_old_ones_are_not_written_when_the_program_starts(
    own: AsyncEngine, client: AsyncClient, staff: AsyncClient
) -> None:
    case_id = await held_case(client, staff, new_account())
    await asked(staff, case_id)
    await time_passes(own, GIVE_UP_AFTER)
    claude = Claude()
    await claude.write(own)
    assert claude.requests == []
    [saved] = await rows(own)
    assert (saved.problem, saved.finished_at is None) == ("too_late", False)


@pytest.mark.usefixtures("ready")
async def test_an_answer_that_comes_too_late_changes_nothing(
    own: AsyncEngine, client: AsyncClient, staff: AsyncClient, capsys: pytest.CaptureFixture[str]
) -> None:
    case_id = await held_case(client, staff, new_account())
    await asked(staff, case_id)

    async def give_up() -> None:
        await time_passes(own, GIVE_UP_AFTER)
        await asked(staff, case_id)

    await Claude(meanwhile=give_up).write(own)
    first, second = await rows(own)
    assert (first.problem, first.content, second.finished_at) == ("too_late", None, None)
    assert "FAILED" not in capsys.readouterr().out


# --- The limit ---


@pytest.mark.usefixtures("ready")
async def test_no_more_requests_than_allowed_in_24_hours(
    own: AsyncEngine, client: AsyncClient, staff: AsyncClient, capsys: pytest.CaptureFixture[str]
) -> None:
    cases = [await held_case(client, staff, new_account()) for _ in range(5)]
    for case_id in cases:
        await asked(staff, case_id)
    # All of them at the same time, and each would need two.
    claude = Claude(*[WRONG] * 10)
    await claude.write(own, claude_requests_per_day=3)
    assert len(claude.requests) == 3
    assert sum(row.requests for row in await rows(own)) == 3
    found = [(await look(staff, case_id))["problem"] for case_id in cases]
    assert set(found) <= {"limit_reached", "check_failed"} and found.count("limit_reached") >= 4
    assert "CLAUDE_REQUESTS_PER_DAY in .env allows no more" in capsys.readouterr().out

    await time_passes(own, timedelta(hours=23, minutes=59))
    await asked(staff, cases[0])
    await claude.write(own, claude_requests_per_day=3)
    assert len(claude.requests) == 3
    await time_passes(own, 2 * MINUTE)
    await asked(staff, cases[0])
    await claude.write(own, claude_requests_per_day=3)
    assert len(claude.requests) == 5


async def test_two_programs_count_one_after_the_other(
    own: AsyncEngine, app: FastAPI, client: AsyncClient, staff: AsyncClient
) -> None:
    async with AsyncSession(own) as session, session.begin():
        customer = await waiting_summary(session, client, staff)
    async with AsyncSession(own) as first, first.begin():
        assert await count_request(first, customer, 1)

        async def second() -> bool:
            async with AsyncSession(own) as session, session.begin():
                return await count_request(session, customer, 1)

        counting = asyncio.create_task(second())
        assert await still_waiting(counting)
    assert await counting is False


async def waiting_summary(session: AsyncSession, client: AsyncClient, staff: AsyncClient) -> UUID:
    """Added directly, and returns its ID."""
    case_id = await held_case(client, staff, new_account())
    customer_id = await session.scalar(select(Case.customer_id).where(Case.id == case_id))
    me = await session.scalar(text("SELECT id FROM users ORDER BY created_at DESC LIMIT 1"))
    summary = AiSummary(customer_id=customer_id, requested_by=me)
    session.add(summary)
    await session.flush()
    return summary.id


# --- One doesn't hold up another, or anything else ---


@pytest.mark.usefixtures("ready")
async def test_a_slow_one_does_not_hold_up_the_others(
    own: AsyncEngine, client: AsyncClient, staff: AsyncClient
) -> None:
    slow, quick = [await held_case(client, staff, new_account()) for _ in range(2)]
    hold = asyncio.Event()

    async def wait() -> None:
        if len(claude.requests) == 1:
            await hold.wait()

    claude = Claude(meanwhile=wait)
    writing: dict[UUID, asyncio.Task[None]] = {}
    async with claude.client() as asker:
        await asked(staff, slow)
        await start_writing(own, asker, SETTINGS, writing)
        [first] = writing.values()
        assert await still_waiting(first)
        await asked(staff, quick)
        await start_writing(own, asker, SETTINGS, writing)
        [second] = [task for task in writing.values() if task is not first]
        await second
        assert (await look(staff, quick))["summary"] and (await look(staff, slow))["waiting"]
        hold.set()
        await first
    assert (await look(staff, slow))["summary"]


@pytest.mark.usefixtures("ready")
async def test_only_a_few_at_once(
    own: AsyncEngine, client: AsyncClient, staff: AsyncClient
) -> None:
    together = asyncio.Event()

    async def wait_for_the_others() -> None:
        if len(claude.requests) == program.AT_ONCE:
            together.set()
        async with asyncio.timeout(5):
            await together.wait()

    for _ in range(program.AT_ONCE + 2):
        await asked(staff, await held_case(client, staff, new_account()))
    claude = Claude(meanwhile=wait_for_the_others)
    await claude.write(own)
    assert together.is_set() and len(claude.requests) == program.AT_ONCE
    await claude.write(own)
    assert all(row.content for row in await rows(own))


@pytest.mark.usefixtures("ready")
async def test_reading_the_facts_does_not_wait_for_a_decision(
    own: AsyncEngine, app: FastAPI, client: AsyncClient, staff: AsyncClient
) -> None:
    decision_id = await held(client, new_account())
    case_id = await case_of(staff, decision_id)
    async with holding_case(app, decision_id):
        async with asyncio.timeout(5):
            await asked(staff, case_id)
            await Claude().write(own)
    assert (await look(staff, case_id))["summary"]


# --- The program ---


@pytest.fixture
def pretend() -> Iterator[str]:
    """The pretend Claude, at a real address on this computer."""
    server = pretend_claude.server_for(0)
    thread = Thread(target=server.serve_forever)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    thread.join()
    server.server_close()


async def until(ready: Callable[[], Awaitable[bool]]) -> None:
    async with asyncio.timeout(5):
        while not await ready():  # noqa: ASYNC110
            await asyncio.sleep(0.02)


async def test_the_program_writes_within_seconds(
    own_settings: Settings,
    own: AsyncEngine,
    client: AsyncClient,
    staff: AsyncClient,
    pretend: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    customer = new_account()
    case_id = await held_case(client, staff, customer)
    monkeypatch.setenv("CLAUDE_API_KEY", KEY)
    monkeypatch.setenv("CLAUDE_URL", pretend)
    monkeypatch.setattr(program, "get_settings", lambda: own_settings)
    monkeypatch.setattr(program, "LOOK_EVERY_SECONDS", 0.05)
    assert await program.check() is False
    task = asyncio.create_task(program.run(own_settings, SummarySettings()))

    async def ready() -> bool:
        return bool((await look(staff, case_id))["can_ask"])

    async def written() -> bool:
        return bool((await look(staff, case_id))["summary"])

    async def stopped() -> bool:
        return not await program.check()

    await until(ready)
    assert await program.check() is True
    await asked(staff, case_id)
    await until(written)
    summary = (await look(staff, case_id))["summary"]
    assert summary["what_happened"].startswith(
        "This is only a pretend summary. Waiting for a decision by staff: 1 payment, ₹25,000: "
    )
    assert summary["check_first"].endswith("₹25,000 to payee A from device A.")
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await until(stopped)
    assert (await look(staff, case_id))["can_ask"] is False
    shown = capsys.readouterr().out
    assert "Writing summaries with claude-haiku-5-5 when staff ask for them, with at most" in shown
    assert "<payment>\n₹25,000 to payee A from device A, held\n" in shown
    assert KEY not in shown and customer not in shown


async def test_without_a_key_nothing_is_sent(
    own_settings: Settings,
    own: AsyncEngine,
    client: AsyncClient,
    staff: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    case_id = await held_case(client, staff, new_account())
    monkeypatch.setenv("CLAUDE_API_KEY", "")
    monkeypatch.setattr(program, "get_settings", lambda: own_settings)
    monkeypatch.setattr(program, "LOOK_EVERY_SECONDS", 0.01)
    monkeypatch.setattr(program, "new_claude", None)
    task = asyncio.create_task(program.run(own_settings, SummarySettings()))
    # It counts as running, so nobody has to wonder whether it broke.
    await until(program.check)
    assert (await look(staff, case_id))["can_ask"] is False
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert "CLAUDE_API_KEY is empty, so staff can't ask" in capsys.readouterr().out


async def test_the_program_goes_on_after_problems(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    looked = 0
    start = program.start_writing

    async def count(*arguments: Any) -> None:
        nonlocal looked
        looked += 1
        if looked <= 3:
            await start(*arguments)

    empty = settings.model_copy(update={"postgres_db": "postgres"})
    monkeypatch.setenv("CLAUDE_API_KEY", KEY)
    monkeypatch.setattr(program, "start_writing", count)
    monkeypatch.setattr(program, "PAUSE_SECONDS", 0)
    monkeypatch.setattr(program, "LOOK_EVERY_SECONDS", 0)
    task = asyncio.create_task(program.run(empty, SummarySettings()))

    async def recovered() -> bool:
        return looked > 5

    await until(recovered)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    shown = capsys.readouterr().out
    # Said once, not at every try.
    assert shown.count("Run: uv run alembic upgrade head") == 1
    assert shown.count("Working again") == 1


@pytest.mark.usefixtures("ready")
async def test_a_mistake_in_one_does_not_stop_the_program(
    own: AsyncEngine,
    client: AsyncClient,
    staff: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def broken(*_: Any) -> None:
        raise RuntimeError(KEY)

    case_id = await held_case(client, staff, new_account())
    await asked(staff, case_id)
    with monkeypatch.context() as patch:
        patch.setattr(program, "collect_facts", broken)
        await Claude().write(own)
    shown = capsys.readouterr().out
    assert "FAILED to write a summary, trying again. RuntimeError" in shown and KEY not in shown
    assert (await look(staff, case_id))["waiting"] is True
    await time_passes(own, CLAIMED_FOR)
    await Claude().write(own)
    assert (await look(staff, case_id))["summary"]


def run_with(monkeypatch: pytest.MonkeyPatch, *arguments: str) -> None:
    monkeypatch.setattr("sys.argv", ["app.summaries", *arguments])
    program.main()


def test_a_test_shows_a_summary_or_what_is_wrong(
    pretend: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CLAUDE_API_KEY", KEY)
    monkeypatch.setenv("CLAUDE_URL", pretend)
    run_with(monkeypatch, "--test")
    shown = capsys.readouterr().out
    assert "What happened: This is only a pretend summary. Waiting for a decision by staff" in shown
    assert "\nUnusual for this customer: " in shown and "\nCheck before deciding: " in shown

    claude = Claude(fails(401))
    monkeypatch.setattr(program, "new_claude", lambda _: claude.client())
    with pytest.raises(SystemExit, match=r"^There is no summary\. Anthropic answered 401\."):
        run_with(monkeypatch, "--test")
    monkeypatch.setenv("CLAUDE_API_KEY", "")
    with pytest.raises(SystemExit, match=r"CLAUDE_API_KEY in \.env is empty\."):
        run_with(monkeypatch, "--test")
    assert len(claude.requests) == 1


def test_the_example_passes_its_own_checks() -> None:
    summary = SummaryText.model_validate(pretend_claude.summary_of(EXAMPLE.text))
    assert mistakes_in(summary, EXAMPLE) == []
    assert not has_private_data(EXAMPLE)


def test_the_api_has_nothing_to_do_with_claude() -> None:
    """It decides on payments, so it must never wait for Claude, or know the key."""
    code = "import sys, app.main; print('anthropic' in sys.modules, 'app.summaries' in sys.modules)"
    command_line = [sys.executable, "-c", code]
    result = subprocess.run(command_line, capture_output=True, text=True)  # noqa: S603
    assert result.stdout == "False False\n", result.stderr


# --- Settings ---


@pytest.mark.parametrize(
    "changes",
    [
        {"CLAUDE_API_KEY": "sk-ant very-secret"},
        {"CLAUDE_API_KEY": "sk-ant-very-secret…"},
        {"CLAUDE_URL": "https://very-secret.example"},
        {"CLAUDE_URL": "http://127.0.0.1.very-secret.example:80"},
        {"CLAUDE_URL": "http://127.0.0.1:80@very-secret.example"},
        {"CLAUDE_REQUESTS_PER_DAY": "0"},
        {"CLAUDE_MODEL": ""},
        {"CLAUDE_MODEL": "very-secret" * 10},
    ],
)
def test_wrong_settings_are_refused_without_showing_them(
    monkeypatch: pytest.MonkeyPatch, changes: dict[str, str]
) -> None:
    for name, value in changes.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError) as error:
        SummarySettings()
    assert "very-secret" not in str(error.value)


# --- The database ---


@pytest.mark.parametrize(
    "values",
    [
        {"problem": "too_late"},
        {"finished_at": func.now()},
        {"finished_at": func.now(), "problem": "bad_luck"},
        {"finished_at": func.now(), "content": GOOD},
        {"finished_at": func.now(), "problem": "too_late", "case_ids": []},
        {
            "finished_at": func.now(),
            "problem": "too_late",
            "content": GOOD,
            "case_ids": [],
            "names": {},
        },
    ],
)
async def test_the_database_refuses_nonsense(
    own: AsyncEngine, client: AsyncClient, staff: AsyncClient, values: dict[str, Any]
) -> None:
    async with AsyncSession(own) as session:
        summary_id = await waiting_summary(session, client, staff)
        with pytest.raises(IntegrityError):
            await session.execute(
                update(AiSummary).where(AiSummary.id == summary_id).values(values)
            )


async def test_a_problem_can_be_saved_for_each_reason(
    own: AsyncEngine, client: AsyncClient, staff: AsyncClient
) -> None:
    for problem in SummaryProblem:
        async with AsyncSession(own) as session, session.begin():
            summary_id = await waiting_summary(session, client, staff)
            await save_result(
                session, summary_id, problem, None, model="x", input_tokens=0, output_tokens=0
            )
            saved = await session.get_one(AiSummary, summary_id, populate_existing=True)
            assert saved.problem == problem
