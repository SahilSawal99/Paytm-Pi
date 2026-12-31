"""Telling the payment system that it can ask what staff decided about a held payment."""

import asyncio
import json
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from datetime import UTC, datetime, timedelta
from threading import Thread
from typing import Any
from uuid import UUID, uuid4

import httpx
import payment_system
import pytest
from fastapi import FastAPI
from payment_system import PaymentSystem, RefusedError, server_for
from pydantic import SecretStr, ValidationError
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from alembic import command
from app import messages as program
from app.core.config import MessageSettings, Settings
from app.core.database import create_engine
from app.core.migrations import alembic_config
from app.main import create_app
from app.messages import NotArrivedError, post, send_messages
from app.models import Case, CaseMessage
from app.seed import seed_api_key, seed_rules
from app.services.messages import AT_ONCE, CLAIMED_FOR, PAUSES, claim_messages, signed_headers
from app.services.programs import is_running
from tests.conftest import API_KEY, signed_in
from tests.databases import recreate_database
from tests.test_accounts import new_account
from tests.test_held_payments import answer, ask, blocked, case_of, decided, held, set_time_left

HOUR, SECOND = timedelta(hours=1), timedelta(seconds=1)
ADDRESS = "https://pay.example.com/very-secret"
SECRET = "whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw"  # noqa: S105  # the one in their examples
SETTINGS = MessageSettings(
    payment_system_url=SecretStr(ADDRESS), payment_system_secret=SecretStr(SECRET)
)


@pytest.fixture(scope="module")
def own_settings(settings: Settings) -> Settings:
    """A database of its own, because other tests leave cases that are worth a message."""
    own = settings.model_copy(update={"postgres_db": "riskshield_test_messages"})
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
    # Long enough ago that nobody has to hear about these any more.
    await time_passes(engine, 72 * HOUR)
    async with AsyncSession(engine) as session, session.begin():
        await session.execute(delete(CaseMessage))
    await engine.dispose()


@pytest.fixture
async def app(own: AsyncEngine, own_settings: Settings) -> AsyncIterator[FastAPI]:
    app = create_app(own_settings)
    async with app.router.lifespan_context(app):
        yield app


@pytest.fixture
async def staff(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with signed_in(app, "analyst") as client:
        yield client


Answer = httpx.Response | Exception


class Receiver:
    """Keeps what it accepts. Answers with whatever comes next, or 204 if all is well."""

    def __init__(
        self, *answers: Answer, meanwhile: Callable[[str], Awaitable[None]] | None = None
    ) -> None:
        self.answers = list(answers)
        self.meanwhile = meanwhile
        self.requests: list[httpx.Request] = []
        self.accepted: list[str] = []
        self.now = self.most_at_once = 0

    async def answer(self, request: httpx.Request) -> httpx.Response:
        assert (request.method, str(request.url)) == ("POST", ADDRESS)
        payment_system.check(SECRET, request.headers, request.content, time.time())
        self.requests.append(request)
        decision_id: str = json.loads(request.content)["data"].get("decision_id", "")
        self.now += 1
        self.most_at_once = max(self.most_at_once, self.now)
        await asyncio.sleep(0.02)
        self.now -= 1
        if self.meanwhile:
            await self.meanwhile(decision_id)
        answer = self.answers.pop(0) if self.answers else httpx.Response(204)
        if isinstance(answer, Exception):
            raise answer
        if answer.is_success:
            self.accepted.append(decision_id)
        return answer

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.answer))

    async def hear(self, engine: AsyncEngine) -> list[str]:
        """What it accepts when the program looks once."""
        before = len(self.accepted)
        async with self.client() as client:
            await send_messages(engine, client, SETTINGS)
        return self.accepted[before:]


async def time_passes(engine: AsyncEngine, time: timedelta) -> None:
    """Everything is that much longer ago."""
    async with AsyncSession(engine) as session, session.begin():
        await session.execute(
            update(Case).values(
                resolved_at=Case.resolved_at - time, decide_by=Case.decide_by - time
            )
        )
        await session.execute(
            update(CaseMessage).values(next_try_at=CaseMessage.next_try_at - time)
        )


async def rejected(client: httpx.AsyncClient, staff: httpx.AsyncClient) -> str:
    decision_id = await held(client, new_account())
    await decided(staff, decision_id, "reject")
    return decision_id


# --- What is worth a message ---


async def test_told_once_about_each_payment_that_is_decided(
    own: AsyncEngine, app: FastAPI, client: httpx.AsyncClient, staff: httpx.AsyncClient
) -> None:
    waiting, approved, expired = [await held(client, new_account()) for _ in range(3)]
    receiver = Receiver()
    assert await receiver.hear(own) == []

    await set_time_left(app, expired, -2 * SECOND)
    await decided(staff, approved, "approve")
    refused = await rejected(client, staff)
    assert await receiver.hear(own) == [expired, approved, refused]
    assert await receiver.hear(own) == []

    await decided(staff, waiting, "approve")
    assert await receiver.hear(own) == [waiting]
    # Not even much later, when it would have been tried again.
    await time_passes(own, 5 * HOUR)
    assert await receiver.hear(own) == []


async def test_nothing_about_blocked_payments(
    own: AsyncEngine, client: httpx.AsyncClient, staff: httpx.AsyncClient
) -> None:
    for action in ("approve", "reject"):
        await decided(staff, await blocked(client, staff, new_account()), action)
    assert await Receiver().hear(own) == []


async def test_nothing_if_the_payment_system_has_asked_already(
    own: AsyncEngine, client: httpx.AsyncClient, staff: httpx.AsyncClient
) -> None:
    decision_id = await held(client, new_account())
    # Hearing "waiting" isn't an answer yet.
    assert await answer(client, decision_id) == ("waiting", False)
    await decided(staff, decision_id, "approve")
    other = await rejected(client, staff)
    assert await answer(client, other) == ("rejected", False)
    assert await Receiver().hear(own) == [decision_id]


async def test_the_message_has_only_the_id_of_the_decision(
    own: AsyncEngine, client: httpx.AsyncClient, staff: httpx.AsyncClient
) -> None:
    decision_id = await held(client, new_account())
    await decided(staff, decision_id, "approve")
    receiver = Receiver()
    await receiver.hear(own)
    [request] = receiver.requests
    async with AsyncSession(own) as session:
        query = select(Case).where(Case.decision_id == UUID(decision_id))
        case = (await session.scalars(query)).one()
    assert case.resolved_at
    assert json.loads(request.content) == {
        "type": "staff_decision.ready",
        "timestamp": case.resolved_at.astimezone(UTC).isoformat(),
        "data": {"decision_id": decision_id},
    }
    assert request.headers["content-type"] == "application/json"
    assert request.headers["webhook-id"] == f"msg_{case.id.hex}"


# --- Getting it there ---


async def test_the_payment_system_can_ask_before_it_answers_the_message(
    own: AsyncEngine, client: httpx.AsyncClient, staff: httpx.AsyncClient
) -> None:
    heard = []

    async def ask_now(decision_id: str) -> None:
        # Asking waits for the case, so this would hang if sending kept it locked.
        async with asyncio.timeout(5):
            heard.append(await answer(client, decision_id))

    first = await held(client, new_account())
    await decided(staff, first, "approve")
    await rejected(client, staff)
    receiver = Receiver(meanwhile=ask_now)
    assert len(await receiver.hear(own)) == 2
    assert sorted(heard) == [("approved", True), ("rejected", False)]


async def test_two_programs_do_not_send_anything_twice(
    own: AsyncEngine, client: httpx.AsyncClient, staff: httpx.AsyncClient
) -> None:
    # More than are sent at once.
    decision_ids = [await rejected(client, staff) for _ in range(13)]
    receiver = Receiver()
    await asyncio.gather(*(receiver.hear(own) for _ in range(4)))
    assert sorted(receiver.accepted) == sorted(decision_ids)
    assert len(receiver.requests) == 13


async def test_tried_again_with_longer_and_longer_pauses(
    own: AsyncEngine, client: httpx.AsyncClient, staff: httpx.AsyncClient
) -> None:
    decision_id = await rejected(client, staff)
    down = Receiver(*[httpx.Response(503)] * 100)
    await down.hear(own)
    waited, waits = timedelta(), []
    for pause in [*PAUSES, *[PAUSES[-1]] * 10]:
        tries = len(down.requests)
        await time_passes(own, pause - SECOND)
        await down.hear(own)
        assert len(down.requests) == tries  # too early
        await time_passes(own, SECOND)
        waited += pause
        await down.hear(own)
        if len(down.requests) == tries:
            break
        waits.append(pause)
    assert waits == sorted(waits) and waits[: len(PAUSES)] == PAUSES
    # It gives up after a day.
    assert timedelta(hours=24) <= waited < timedelta(hours=28)
    assert await Receiver().hear(own) == []
    # Every try has the same ID, so it's clear that it's the same message.
    assert len({request.headers["webhook-id"] for request in down.requests}) == 1
    data = [json.loads(request.content)["data"] for request in down.requests]
    assert data == [{"decision_id": decision_id}] * len(data)
    # Asking still works.
    assert await answer(client, decision_id) == ("rejected", False)


async def test_nothing_is_lost_while_the_payment_system_is_down(
    own: AsyncEngine,
    client: httpx.AsyncClient,
    staff: httpx.AsyncClient,
    capsys: pytest.CaptureFixture[str],
) -> None:
    first, second, third = [await rejected(client, staff) for _ in range(3)]
    receiver = Receiver(httpx.ConnectError(ADDRESS), httpx.Response(500, text=ADDRESS))
    # One that fails doesn't stop the others.
    assert len(await receiver.hear(own)) == 1
    shown = capsys.readouterr().out
    assert "Told the payment system about 1 held payment\n" in shown
    assert (
        "FAILED for 1 held payment, trying again later. The payment system answered 500." in shown
    )
    assert "The payment system can't be reached (ConnectError)." in shown
    assert not any(secret in shown for secret in ("very-secret", "pay.example.com", first, second))

    # It has asked about one of them by itself in the meantime.
    missed = next(i for i in (first, second, third) if i not in receiver.accepted)
    await answer(client, missed)
    await time_passes(own, PAUSES[0])
    await receiver.hear(own)
    assert sorted([*receiver.accepted, missed]) == sorted([first, second, third])


async def test_messages_that_fail_do_not_hold_up_newer_ones(
    own: AsyncEngine, client: httpx.AsyncClient, staff: httpx.AsyncClient
) -> None:
    decision_ids = [await rejected(client, staff) for _ in range(AT_ONCE + 2)]
    receiver = Receiver(*[httpx.Response(500)] * AT_ONCE)
    # The oldest go first, and all of them fail.
    assert await receiver.hear(own) == decision_ids[AT_ONCE:]
    # Not everything at once, so that a busy day doesn't overload the payment system.
    assert receiver.most_at_once == AT_ONCE
    await time_passes(own, PAUSES[0])
    assert sorted(await receiver.hear(own)) == sorted(decision_ids[:AT_ONCE])
    # Neither do those that have arrived, once they are old enough to be tried again.
    await time_passes(own, HOUR)
    newest = await rejected(client, staff)
    assert await receiver.hear(own) == [newest]


async def test_a_message_that_was_cut_off_is_sent_again(
    own: AsyncEngine, client: httpx.AsyncClient, staff: httpx.AsyncClient
) -> None:
    decision_id = await rejected(client, staff)
    # The program claims it, and is stopped before it knows whether it arrived.
    async with AsyncSession(own) as session, session.begin():
        [claimed] = await claim_messages(session)
    assert str(claimed.decision_id) == decision_id
    assert await Receiver().hear(own) == []
    await time_passes(own, CLAIMED_FOR)
    assert await Receiver().hear(own) == [decision_id]


def test_a_try_is_over_before_another_program_may_send_it() -> None:
    assert timedelta(seconds=program.TIME_LIMIT_SECONDS) <= CLAIMED_FOR - 10 * SECOND


async def test_a_payment_system_that_never_answers_does_not_stop_the_program(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def forever(_: str) -> None:
        await asyncio.sleep(60)

    monkeypatch.setattr(program, "TIME_LIMIT_SECONDS", 0.05)
    with pytest.raises(NotArrivedError, match=r"can't be reached \(TimeoutError\)"):
        await post(Receiver(meanwhile=forever).client(), SETTINGS, "msg_x", b'{"data":{}}')


async def test_the_library_does_not_give_up_earlier() -> None:
    receiver = Receiver()
    await post(receiver.client(), SETTINGS, "msg_x", b'{"data":{}}')
    assert set(receiver.requests[0].extensions["timeout"].values()) == {None}


@pytest.mark.parametrize("status", [200, 202, 204])
async def test_any_success_means_that_it_arrived(status: int) -> None:
    client = Receiver(httpx.Response(status, text="anything")).client()
    await post(client, SETTINGS, "msg_x", b'{"data":{}}')


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        # Following it would send the message to an address that isn't the one in .env.
        (httpx.Response(302, headers={"location": ADDRESS}), "The payment system answered 302."),
        (httpx.Response(400, text=ADDRESS), "The payment system answered 400."),
        (httpx.Response(503), "The payment system answered 503."),
        (httpx.ReadTimeout(ADDRESS), "The payment system can't be reached (ReadTimeout)."),
    ],
)
async def test_problems_are_explained_without_the_address(answer: Answer, message: str) -> None:
    receiver = Receiver(answer)
    with pytest.raises(NotArrivedError, match=f"^{re.escape(message)}$"):
        await post(receiver.client(), SETTINGS, "msg_x", b'{"data":{}}')
    assert len(receiver.requests) == 1


# --- The signature ---


def test_signed_as_in_the_specification() -> None:
    """This example comes with their own libraries."""
    headers = signed_headers(
        SECRET, "msg_p5jXN8AQM9LWM0D4loKWxJek", 1614265330, b'{"test": 2432232314}'
    )
    assert headers["webhook-signature"] == "v1,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE="


@pytest.mark.parametrize(
    ("changes", "body", "late", "problem"),
    [
        ({}, b"{}", 0, None),
        ({}, b"{}", 299, None),
        ({}, b"{ }", 0, "signature"),
        ({"webhook-id": "msg_other"}, b"{}", 0, "signature"),
        ({"webhook-timestamp": "1700000001"}, b"{}", 0, "signature"),
        ({"webhook-signature": ""}, b"{}", 0, "signature"),
        ({"webhook-timestamp": ""}, b"{}", 0, "when"),
        ({"webhook-timestamp": "-1"}, b"{}", 0, "when"),
        ({}, b"{}", 301, "too old"),
        ({}, b"{}", -301, "too old"),
    ],
)
def test_the_pretend_payment_system_refuses_what_is_not_from_riskshield(
    changes: dict[str, str], body: bytes, late: int, problem: str | None
) -> None:
    headers = signed_headers(SECRET, "msg_x", 1_700_000_000, b"{}") | changes
    if problem is None:
        payment_system.check(SECRET, headers, body, 1_700_000_000 + late)
        # While the secret is being replaced, there are two signatures.
        headers["webhook-signature"] = f"v1,b2xk {headers['webhook-signature']}"
        payment_system.check(SECRET, headers, body, 1_700_000_000 + late)
    else:
        with pytest.raises(RefusedError, match=problem):
            payment_system.check(SECRET, headers, body, 1_700_000_000 + late)


# --- The program ---


@pytest.fixture
def pretend() -> Iterator[tuple[PaymentSystem, str]]:
    """The pretend payment system, at a real address on this computer."""

    def ask(decision_id: str) -> dict[str, Any]:
        return {"decision_id": decision_id, "status": "approved", "go_ahead": True}

    system = PaymentSystem(SECRET, ask)
    server = server_for(system, 0)
    thread = Thread(target=server.serve_forever)
    thread.start()
    yield system, f"http://127.0.0.1:{server.server_port}/messages"
    server.shutdown()
    thread.join()
    server.server_close()


async def until(ready: Callable[[], Awaitable[bool]]) -> None:
    async with asyncio.timeout(5):
        while not await ready():  # noqa: ASYNC110
            await asyncio.sleep(0.02)


async def test_the_program_tells_a_real_receiver_within_seconds(
    own_settings: Settings,
    own: AsyncEngine,
    client: httpx.AsyncClient,
    staff: httpx.AsyncClient,
    pretend: tuple[PaymentSystem, str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def running() -> bool:
        async with AsyncSession(own) as session:
            return await is_running(session, "riskshield messages")

    async def stopped() -> bool:
        return not await running()

    system, address = pretend
    monkeypatch.setenv("PAYMENT_SYSTEM_URL", address)
    monkeypatch.setenv("PAYMENT_SYSTEM_SECRET", SECRET)
    monkeypatch.setattr(program, "get_settings", lambda: own_settings)
    monkeypatch.setattr(program, "LOOK_EVERY_SECONDS", 0.05)
    assert await program.check() is False
    task = asyncio.create_task(program.run())
    await until(running)
    assert await program.check() is True

    decision_id = await held(client, new_account())
    await decided(staff, decision_id, "approve")

    async def paid() -> bool:
        return decision_id in system.paid

    await until(paid)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await until(stopped)
    shown = capsys.readouterr().out
    assert f"{decision_id}: approved, so the money would be sent now" in shown
    assert "very-secret" not in shown and SECRET not in shown and address not in shown


def test_the_pretend_payment_system_pays_only_once_and_only_after_a_yes() -> None:
    answers = iter([("waiting", False), ("approved", False), ("approved", True)])
    asked = []

    def ask(decision_id: str) -> dict[str, Any]:
        asked.append(decision_id)
        status, go_ahead = next(answers)
        return {"decision_id": decision_id, "status": status, "go_ahead": go_ahead}

    system, decision_id = PaymentSystem(SECRET, ask), str(uuid4())

    def receive(kind: str = "staff_decision.ready") -> str:
        body = json.dumps({"type": kind, "data": {"decision_id": decision_id}}).encode()
        return system.receive(signed_headers(SECRET, "msg_x", int(time.time()), body), body)

    assert "Nothing to do" in receive("test")
    assert asked == []
    assert "waiting, so the money stays" in receive()
    assert "approved, so the money stays" in receive()
    assert system.paid == set()
    assert "would be sent now" in receive()
    assert "sent already" in receive()
    assert len(asked) == 3
    # A false message can't make it pay, or even ask.
    with pytest.raises(RefusedError):
        system.receive({"webhook-timestamp": "1"}, b"{}")
    assert len(asked) == 3


def test_the_pretend_payment_system_wants_the_message_again_if_it_could_not_ask() -> None:
    def ask(_: str) -> dict[str, Any]:
        raise httpx.ConnectError("down")

    server = server_for(PaymentSystem(SECRET, ask), 0)
    thread = Thread(target=server.serve_forever)
    thread.start()
    body = b'{"type":"staff_decision.ready","data":{"decision_id":"x"}}'
    address = f"http://127.0.0.1:{server.server_port}"
    try:
        headers = signed_headers(SECRET, "msg_x", int(time.time()), body)
        assert httpx.post(address, content=body, headers=headers).status_code == 500
        assert httpx.post(address, content=body).status_code == 401
        assert httpx.post(address, content=b"x" * 10_001).status_code == 400
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


async def test_without_an_address_nothing_is_sent(
    own_settings: Settings,
    own: AsyncEngine,
    client: httpx.AsyncClient,
    staff: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    decision_id = await rejected(client, staff)
    monkeypatch.setenv("PAYMENT_SYSTEM_URL", "")
    monkeypatch.setattr(program, "get_settings", lambda: own_settings)
    monkeypatch.setattr(program, "LOOK_EVERY_SECONDS", 0.01)
    task = asyncio.create_task(program.run())
    # It counts as running, so nobody has to wonder whether it broke.
    await until(program.check)
    await asyncio.sleep(0.1)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert "PAYMENT_SYSTEM_URL is empty" in capsys.readouterr().out
    async with AsyncSession(own) as session:
        assert await session.scalar(select(func.count()).select_from(CaseMessage)) == 0
    # With an address later, it still hears about it.
    assert await Receiver().hear(own) == [decision_id]


async def test_the_program_goes_on_after_a_problem_with_the_database(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    looked = 0
    look = program.send_messages

    async def count(*arguments: Any) -> None:
        nonlocal looked
        looked += 1
        if looked > 3:
            return
        await look(*arguments)

    empty = settings.model_copy(update={"postgres_db": "postgres"})
    monkeypatch.setenv("PAYMENT_SYSTEM_URL", ADDRESS)
    monkeypatch.setenv("PAYMENT_SYSTEM_SECRET", SECRET)
    monkeypatch.setattr(program, "get_settings", lambda: empty)
    monkeypatch.setattr(program, "send_messages", count)
    monkeypatch.setattr(program, "PAUSE_SECONDS", 0)
    monkeypatch.setattr(program, "LOOK_EVERY_SECONDS", 0)
    task = asyncio.create_task(program.run())

    async def recovered() -> bool:
        return looked > 5

    await until(recovered)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    shown = capsys.readouterr().out
    # Said once, not at every try.
    assert shown.count("Run: uv run alembic upgrade head") == 1
    assert shown.count("Working again") == 1


def run_with(monkeypatch: pytest.MonkeyPatch, *arguments: str) -> None:
    monkeypatch.setattr("sys.argv", ["app.messages", *arguments])
    program.main()


def test_a_test_message_says_whether_it_arrived(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    receiver = Receiver(httpx.Response(204), httpx.Response(401))
    clients = [receiver.client(), receiver.client()]
    monkeypatch.setattr(httpx, "AsyncClient", lambda **_: clients.pop())
    monkeypatch.setenv("PAYMENT_SYSTEM_URL", ADDRESS)
    monkeypatch.setenv("PAYMENT_SYSTEM_SECRET", SECRET)
    run_with(monkeypatch, "--test")
    assert capsys.readouterr().out.startswith("Sent, and the payment system accepted it.")
    message = json.loads(receiver.requests[0].content)
    assert (message["type"], message["data"]) == ("test", {})
    assert abs(datetime.fromisoformat(message["timestamp"]) - datetime.now(UTC)) < 10 * SECOND
    with pytest.raises(SystemExit, match=r"^It didn't arrive\. The payment system answered 401\."):
        run_with(monkeypatch, "--test")

    monkeypatch.setenv("PAYMENT_SYSTEM_URL", "")
    with pytest.raises(SystemExit, match=r"PAYMENT_SYSTEM_URL in \.env is empty\."):
        run_with(monkeypatch, "--test")


# --- Settings ---


@pytest.mark.parametrize(
    "address",
    [
        "http://pay.example.com/very-secret",
        "http://127.0.0.1.example.com/very-secret",
        "http://127.0.0.1@example.com/very-secret",
        "ftp://pay.example.com/very-secret",
        "pay.example.com/very-secret",
        "https:///very-secret",
        "https://pay.example.com:99999/very-secret",
        "very-secret",
    ],
)
def test_a_wrong_address_is_refused_without_showing_it(
    address: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PAYMENT_SYSTEM_URL", address)
    monkeypatch.setenv("PAYMENT_SYSTEM_SECRET", SECRET)
    with pytest.raises(ValidationError) as error:
        MessageSettings()
    assert "must be a web address that starts with https://" in str(error.value)
    assert "very-secret" not in str(error.value)


@pytest.mark.parametrize(
    "address",
    [ADDRESS, "https://pay.example.com:8443", "http://127.0.0.1:9000", "http://localhost"],
)
def test_an_address_that_is_fine(address: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PAYMENT_SYSTEM_URL", address)
    monkeypatch.setenv("PAYMENT_SYSTEM_SECRET", SECRET)
    assert MessageSettings().payment_system_url.get_secret_value() == address


@pytest.mark.parametrize(
    "secret",
    ["", "whsec_", SECRET.removeprefix("whsec_"), "whsec_c2hvcnQ=", "whsec_***", "whsec_MfKQ9é"],
)
def test_a_wrong_secret_is_refused_without_showing_it(
    secret: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PAYMENT_SYSTEM_URL", ADDRESS)
    monkeypatch.setenv("PAYMENT_SYSTEM_SECRET", secret)
    # Otherwise the program would go on with the real database if this weren't refused.
    monkeypatch.setattr(program, "get_settings", lambda: pytest.fail("It wasn't refused"))
    with pytest.raises(SystemExit) as stopped:
        run_with(monkeypatch)
    shown = str(stopped.value) + capsys.readouterr().out
    assert "PAYMENT_SYSTEM_SECRET is missing or wrong." in shown
    assert "very-secret" not in shown
    assert len(secret) < 7 or secret not in shown


def test_the_secret_does_not_matter_without_an_address(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PAYMENT_SYSTEM_URL", "")
    monkeypatch.setenv("PAYMENT_SYSTEM_SECRET", "")
    assert MessageSettings().payment_system_url.get_secret_value() == ""


async def test_the_answer_is_the_same_whatever_the_messages_do(
    own: AsyncEngine, client: httpx.AsyncClient, staff: httpx.AsyncClient
) -> None:
    decision_id = await held(client, new_account())
    await case_of(staff, decision_id)
    await decided(staff, decision_id, "approve")
    receiver = Receiver()
    await receiver.hear(own)
    first = (await ask(client, decision_id)).json()
    assert (first["status"], first["go_ahead"]) == ("approved", True)
    await time_passes(own, HOUR)
    await receiver.hear(own)
    assert (await ask(client, decision_id)).json()["go_ahead"] is True
    assert len(receiver.requests) == 1
