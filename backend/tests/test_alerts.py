"""What is worth an alert, and that each one reaches Slack once."""

import asyncio
import re
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr, ValidationError
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from alembic import command
from app import alerts as program
from app.alerts import SlackError, look_and_send, post, send_alerts, slack_text
from app.core.config import AlertSettings, Settings
from app.core.database import create_engine
from app.core.migrations import alembic_config
from app.main import create_app
from app.models import (
    Alert,
    ApiKey,
    Case,
    CaseHolder,
    Customer,
    Decision,
    Device,
    Event,
    PaymentStop,
    Rule,
    RuleChange,
    User,
)
from app.rules.engine import PAYMENTS_STOPPED
from app.services.alerts import (
    PROGRAM,
    cases_waiting,
    kill_switch_used,
    many_payments_stopped,
    rule_changes_applied,
    rule_changes_waiting,
)
from tests.conftest import signed_in
from tests.databases import recreate_database

# Long before anything that other tests make, so that only this test's rows are in the period.
NOW = datetime(2020, 6, 1, 12, tzinfo=UTC)
MINUTE, HOUR, DAY = timedelta(minutes=1), timedelta(hours=1), timedelta(days=1)

ADDRESS = "https://hooks.slack.com/services/T0/B0/very-secret"
DASHBOARD = "https://risk.example.com"


def by_rule(name: str = "Large payment") -> list[dict[str, Any]]:
    return [{"rule_id": str(uuid4()), "rule": name}, {"rule_id": str(uuid4()), "rule": "Weaker"}]


class World:
    """Rows as they would be there after some time."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def setup(self) -> None:
        self.key = ApiKey(name=str(uuid4()), key_hash=str(uuid4()))
        self.device = Device(external_ref=str(uuid4()))
        self.staff = User(email=f"{uuid4()}@example.com", password_hash="x", role="analyst")  # noqa: S106
        self.session.add_all([self.key, self.device, self.staff])
        await self.session.flush()

    async def customers(self, count: int) -> list[Customer]:
        customers = [Customer(external_ref=f"cust_{uuid4()}") for _ in range(count)]
        self.session.add_all(customers)
        await self.session.flush()
        return customers

    async def pay(
        self,
        customers: list[Customer],
        at: datetime = NOW - MINUTE,
        outcome: str = "allow",
        reasons: list[dict[str, Any]] | None = None,
        **changes: Any,
    ) -> list[Decision]:
        events = [
            Event(
                api_key_id=self.key.id,
                idempotency_key=str(uuid4()),
                request_hash="x",
                type="payment",
                customer_id=customer.id,
                device_id=self.device.id,
                amount_paise=100,
                payee_ref="p",
                occurred_at=at,
                received_at=at,
            )
            for customer in customers
        ]
        self.session.add_all(events)
        await self.session.flush()
        stopped = outcome in ("hold", "block")
        values = {
            "outcome": outcome,
            "reasons": reasons or (by_rule() if stopped else []),
            "facts": {},
            "latency_ms": 1.0,
            "created_at": at,
            **changes,
        }
        decisions = [Decision(event_id=event.id, **values) for event in events]
        self.session.add_all(decisions)
        await self.session.flush()
        return decisions

    async def stop(self, customer: Customer, at: datetime = NOW, **values: Any) -> PaymentStop:
        values = values or {"api_key_id": self.key.id}
        stop = PaymentStop(
            **{"customer_id": customer.id, "stopped": True, "created_at": at, **values}
        )
        self.session.add(stop)
        await self.session.flush()
        return stop

    async def case(
        self, at: datetime, *, taken_until: datetime | None = None, **values: Any
    ) -> None:
        (customer,) = await self.customers(1)
        (decision,) = await self.pay([customer], at, "hold")
        of = {"decision_id": decision.id, "customer_id": customer.id}
        self.session.add(Case(**of, created_at=at, **values))
        if taken_until:
            self.session.add(
                CaseHolder(customer_id=customer.id, taken_by=self.staff.id, taken_until=taken_until)
            )
        await self.session.flush()

    async def rule(self, name: str = "") -> Rule:
        rule = Rule(
            name=name or f"Rule {uuid4()}",
            category="transaction_fraud",
            event_type="payment",
            condition={"all": [{"field": "amount_paise", "op": "gte", "value": 1}]},
            outcome="hold",
        )
        self.session.add(rule)
        await self.session.flush()
        return rule

    async def change(self, rule: Rule, at: datetime = NOW, **values: Any) -> RuleChange:
        """One that waits, unless the values say something else."""
        values = {"status": "waiting", "applied_first": False} | values
        change = RuleChange(
            rule_id=rule.id,
            rule_version=1,
            snapshot={"name": "New name"},
            reason="Secret reason",
            asked_by=self.staff.id,
            created_at=at,
            **values,
        )
        self.session.add(change)
        await self.session.flush()
        return change

    async def apply(self, rule: Rule, version: int, at: datetime = NOW) -> RuleChange:
        """Without approval."""
        applied = {"status": "unapproved", "applied_first": True, "applied_version": version}
        return await self.change(rule, at, **applied)


@pytest.fixture
async def world(session: AsyncSession) -> World:
    world = World(session)
    await world.setup()
    return world


async def test_many_customers_with_a_stopped_payment(world: World) -> None:
    # Usually 1 in 20, and now 12 in 40.
    regular = await world.customers(40)
    await world.pay(regular[:38], NOW - DAY)
    await world.pay(regular[38:], NOW - DAY, "hold")
    await world.pay(regular[:28])
    new_device = by_rule("New device")
    await world.pay(regular[28:35], outcome="block", reasons=new_device)
    await world.pay(regular[35:], outcome="hold")

    alert = await many_payments_stopped(world.session, NOW)
    assert alert
    assert alert.message == (
        "12 customers had a payment held or blocked in the last 15 minutes, about 6 times the usual"
        " share. The rule that stopped the most is “New device” (7 customers). This can be an"
        " attack, or a rule that is too strict."
    )
    assert alert.details == {
        "customers_paying": 40,
        "customers_stopped": 12,
        "usual_customers_paying": 40,
        "usual_customers_stopped": 2,
        "rule_id": new_device[0]["rule_id"],
        "rule": "New device",
        "rule_customers": 7,
    }

    # Once an hour while it lasts.
    for later, expected in ((59 * MINUTE, False), (HOUR, True)):
        await world.pay(await world.customers(12), NOW + later - MINUTE, "hold")
        assert bool(await many_payments_stopped(world.session, NOW + later)) == expected


async def test_customers_are_counted_and_not_payments(world: World) -> None:
    customers = await world.customers(9)
    for _ in range(5):
        await world.pay(customers, outcome="block")
    assert await many_payments_stopped(world.session, NOW) is None
    await world.pay(await world.customers(1), outcome="block")
    assert await many_payments_stopped(world.session, NOW)


@pytest.mark.parametrize(
    "changes",
    [
        {"at": NOW - 16 * MINUTE},
        {"at": NOW + MINUTE},
        {"outcome": "challenge"},
        # They stopped their payments themselves, which is another alert.
        {"reasons": PAYMENTS_STOPPED.reasons},
    ],
)
async def test_what_does_not_count_as_stopped_now(world: World, changes: dict[str, Any]) -> None:
    await world.pay(await world.customers(12), **{"outcome": "block", **changes})
    assert await many_payments_stopped(world.session, NOW) is None


@pytest.mark.parametrize(("usually_stopped", "expected"), [(20, True), (21, False)])
async def test_three_times_the_usual_share_is_many(
    world: World, usually_stopped: int, expected: bool
) -> None:
    # Now 30%.
    customers = await world.customers(100)
    await world.pay(customers[:30], outcome="hold")
    await world.pay(customers[30:])
    # 20 in 200 is 10%. Someone counts once in a quarter of an hour, but again on another day.
    await world.pay(customers, NOW - 2 * DAY)
    await world.pay(customers, NOW - DAY)
    for _ in range(2):
        await world.pay(customers[:usually_stopped], NOW - DAY, "hold")
    assert bool(await many_payments_stopped(world.session, NOW)) == expected


async def test_what_is_usual_comes_from_real_payments_of_the_last_week(world: World) -> None:
    customers = await world.customers(12)
    await world.pay(customers, outcome="hold")
    await world.pay(customers, NOW - 8 * DAY, "hold")
    await world.pay(customers, NOW - DAY, latency_ms=None)  # made-up history
    alert = await many_payments_stopped(world.session, NOW)
    assert alert and "and there are no earlier payments to compare with" in alert.message
    world.session.expunge(alert)

    await world.pay(customers, NOW - DAY)
    alert = await many_payments_stopped(world.session, NOW)
    assert alert and "and normally there are none" in alert.message


async def test_a_customer_stops_their_payments(world: World) -> None:
    assert await kill_switch_used(world.session, NOW) is None
    (customer,) = await world.customers(1)
    stop = await world.stop(customer)
    alert = await kill_switch_used(world.session, NOW)
    assert alert
    assert alert.message == (
        "A customer stopped all their payments."
        f" The account ID ends in {customer.external_ref[-4:]}."
        " Look at the latest payments: someone else may have made them."
    )
    assert customer.external_ref not in alert.message
    assert alert.details == {"by_customer": 1, "by_staff": 0, "stop_ids": [str(stop.id)]}


async def test_each_stop_is_mentioned_once(world: World) -> None:
    customers = await world.customers(9)
    await world.stop(customers[0], NOW - 25 * HOUR)
    await world.stop(customers[0], stopped=False, changed_by=world.staff.id, note="Called them")
    for customer in customers[1:8]:
        await world.stop(customer, NOW - HOUR)
    await world.stop(customers[8], changed_by=world.staff.id)

    alert = await kill_switch_used(world.session, NOW)
    assert alert
    endings = ", ".join(customer.external_ref[-4:] for customer in customers[1:6])
    assert alert.message.startswith(
        "Payments were stopped 8 times, 7 by customers and 1 by staff."
        f" The account IDs end in {endings} and 3 more."
    )
    assert "Called them" not in alert.message and world.staff.email not in alert.message
    assert await kill_switch_used(world.session, NOW + MINUTE) is None

    # One from before the alert, which was saved only after it.
    late = await world.stop(customers[0], NOW - MINUTE, changed_by=world.staff.id)
    alert = await kill_switch_used(world.session, NOW + MINUTE)
    assert alert and alert.details["stop_ids"] == [str(late.id)]
    assert alert.message.startswith("Staff stopped a customer's payments. The account ID ends in")


@pytest.mark.parametrize(
    ("account_ids", "shown"),
    [
        (["c-123456"], ""),
        (["asha1234@upi"], ""),
        (["9876543210@upi"], " The account ID ends in 3210."),
        (["9876543210@upi", "c-123456"], " The account IDs end in 3210."),
    ],
)
async def test_how_much_of_an_account_id_is_shown(
    world: World, account_ids: list[str], shown: str
) -> None:
    for account_id in account_ids:
        customer = Customer(external_ref=account_id)
        world.session.add(customer)
        await world.session.flush()
        await world.stop(customer)
    alert = await kill_switch_used(world.session, NOW)
    first = "A customer stopped all their payments."
    if len(account_ids) > 1:
        first = "Payments were stopped 2 times, all by customers."
    assert alert and alert.message.startswith(f"{first}{shown} Look at")


async def test_cases_that_wait_too_long(world: World) -> None:
    await world.case(NOW - 4 * HOUR)
    done: dict[str, Any] = {"status": "approved", "resolved_by": world.staff.id, "resolved_at": NOW}
    await world.case(NOW - DAY, **done)
    assert await cases_waiting(world.session, NOW, 4) is None

    alert = await cases_waiting(world.session, NOW + MINUTE, 4)
    assert alert
    assert alert.message == (
        "1 case has been open for more than 4 hours. Nobody has taken it. It has waited 4 hours."
    )
    assert alert.details == {
        "cases": 1,
        "not_taken": 1,
        "hours": 4,
        "oldest_at": (NOW - 4 * HOUR).isoformat(),
    }

    await world.case(NOW - 50 * HOUR)
    assert await cases_waiting(world.session, NOW + 4 * HOUR, 4) is None
    alert = await cases_waiting(world.session, NOW + 4 * HOUR + MINUTE, 1)
    assert alert
    assert alert.message == (
        "2 cases have been open for more than 1 hour. Nobody has taken any of them. The oldest has"
        " waited 2 days."
    )


@pytest.mark.parametrize(
    ("taken", "forgotten", "text"),
    [
        (1, 0, "1 case has been open for more than 4 hours. Someone has taken it. It has"),
        (0, 1, "1 case has been open for more than 4 hours. Nobody has taken it. It has"),
        (2, 0, "2 cases have been open for more than 4 hours. Each of them has been taken. The"),
        (2, 1, "3 cases have been open for more than 4 hours. Nobody has taken 1 of them. The"),
        (0, 2, "2 cases have been open for more than 4 hours. Nobody has taken any of them. The"),
    ],
)
async def test_waiting_cases_say_how_many_nobody_has_taken(
    world: World, taken: int, forgotten: int, text: str
) -> None:
    for _ in range(taken):
        await world.case(NOW - 5 * HOUR, taken_until=NOW + MINUTE)
    for _ in range(forgotten):
        await world.case(NOW - 5 * HOUR, taken_until=NOW)
    # Not waiting for long, or too late to decide, so they aren't counted at all.
    await world.case(NOW - HOUR)
    await world.case(NOW - 30 * HOUR, decide_by=NOW, taken_until=NOW + MINUTE)
    await world.case(NOW - 30 * HOUR, decide_by=NOW)

    alert = await cases_waiting(world.session, NOW, 4)
    assert alert and alert.message.startswith(text)
    assert alert.details["not_taken"] == forgotten
    assert world.staff.email not in alert.message


async def test_cases_of_someone_disabled_count_as_not_taken(world: World) -> None:
    await world.case(NOW - 5 * HOUR, taken_until=NOW + HOUR)
    world.staff.is_active = False
    alert = await cases_waiting(world.session, NOW, 4)
    assert alert and "Nobody has taken it." in alert.message


# Sending needs saved rows, so these have a database of their own.


async def test_a_change_to_a_rule_waits_for_another_admin(world: World) -> None:
    assert await rule_changes_waiting(world.session, NOW) is None
    rule = await world.rule()
    change = await world.change(rule)
    alert = await rule_changes_waiting(world.session, NOW)
    assert alert
    assert (alert.kind, alert.details) == ("rule_waiting", {"change_ids": [str(change.id)]})
    # Not who asked, nor why, nor what the rule would do.
    assert alert.message == (
        f"A change to the rule “{rule.name}” waits for another admin's approval."
    )
    # It counts only once it's approved, so the other alert has nothing to say.
    assert await rule_changes_applied(world.session, NOW) is None


async def test_each_change_that_waits_is_mentioned_once(world: World) -> None:
    rules = [await world.rule() for _ in range(9)]
    await world.change(rules[0], NOW - 7 * DAY)  # its time is up
    ended = {"status": "withdrawn", "closed_at": NOW}
    await world.change(rules[1], NOW - HOUR, **ended)
    await world.change(rules[2], NOW - 7 * DAY + MINUTE)
    for rule in rules[3:]:
        await world.change(rule, NOW - HOUR)

    alert = await rule_changes_waiting(world.session, NOW)
    names = ", ".join(f"“{rule.name}”" for rule in rules[2:7])
    assert alert and alert.message == (
        f"7 changes to rules wait for another admin's approval: {names} and 2 more."
    )
    assert await rule_changes_waiting(world.session, NOW + MINUTE) is None

    # One from before the alert, which was saved only after it.
    late = await world.change(rules[1], NOW - MINUTE)
    alert = await rule_changes_waiting(world.session, NOW + MINUTE)
    assert alert and alert.details == {"change_ids": [str(late.id)]}


async def test_a_rule_that_was_changed_without_approval(world: World) -> None:
    rule, other = await world.rule(), await world.rule()
    # Nobody has looked at it for a month, and nothing was looking for alerts.
    old = await world.apply(rule, 2, NOW - 30 * DAY)
    alert = await rule_changes_applied(world.session, NOW)
    assert alert
    assert (alert.kind, alert.details) == ("rule_applied", {"change_ids": [str(old.id)]})
    assert alert.message == f"The rule “{rule.name}” was changed. Another admin has to look at it."
    assert await rule_changes_applied(world.session, NOW) is None
    assert await rule_changes_waiting(world.session, NOW) is None

    changes = [
        await world.apply(rule, 3),
        await world.apply(other, 2),
        await world.apply(rule, 4),
    ]
    # Five rules, which is as many as it names.
    more = [await world.rule() for _ in range(3)]
    changes += [await world.apply(third, 2) for third in more]
    # Another admin has looked at this one already.
    admin = User(email=f"{uuid4()}@example.com", password_hash="x", role="admin")  # noqa: S106
    world.session.add(admin)
    await world.session.flush()
    seen: dict[str, Any] = {"decided_by": admin.id, "closed_at": NOW, "maybe_one_person": False}
    await world.change(other, status="approved", applied_first=True, applied_version=3, **seen)
    alert = await rule_changes_applied(world.session, NOW)
    names = ", ".join(f"“{each.name}”" for each in (rule, other, *more))
    assert alert and alert.message == (
        f"6 changes were made to rules: {names}. Another admin has to look at them."
    )
    assert alert.details == {"change_ids": [str(change.id) for change in changes]}
    assert await rule_changes_applied(world.session, NOW) is None


@pytest.fixture(scope="module")
def own_settings(settings: Settings) -> Settings:
    own = settings.model_copy(update={"postgres_db": "riskshield_test_alerts"})
    recreate_database(own)
    command.upgrade(alembic_config(own), "head")
    return own


@pytest.fixture
async def own(own_settings: Settings) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(own_settings.database_url)
    yield engine
    async with AsyncSession(engine) as session, session.begin():
        await session.execute(delete(Alert))
        await session.execute(delete(PaymentStop))
        await session.execute(delete(RuleChange))
    await engine.dispose()


@pytest.fixture(autouse=True)
def no_pause(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(program, "PAUSE_SECONDS", 0)
    yield


class Slack:
    """Keeps what it gets. Answers with whatever comes next, or as Slack does if all is well."""

    def __init__(self, *answers: httpx.Response | Exception) -> None:
        self.answers = list(answers)
        self.got: list[str] = []

    async def answer(self, request: httpx.Request) -> httpx.Response:
        assert request.url == ADDRESS
        await asyncio.sleep(0.02)
        answer = self.answers.pop(0) if self.answers else httpx.Response(200, text="ok")
        if isinstance(answer, Exception):
            raise answer
        if answer.status_code == 200:
            self.got.append(httpx.Response(200, content=request.content).json()["text"])
        return answer

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.answer))


async def save(engine: AsyncEngine, message: str, ago: timedelta = MINUTE) -> None:
    async with AsyncSession(engine) as session, session.begin():
        at = datetime.now(UTC) - ago
        session.add(Alert(kind="cases_waiting", message=message, details={}, created_at=at))


async def unsent(engine: AsyncEngine) -> list[str]:
    async with AsyncSession(engine) as session:
        query = select(Alert.message).where(Alert.sent_at.is_(None)).order_by(Alert.created_at)
        return list(await session.scalars(query))


async def test_alerts_are_sent_once_and_the_oldest_first(own: AsyncEngine) -> None:
    await save(own, "second", ago=MINUTE)
    await save(own, "first", ago=59 * MINUTE)
    await save(own, "too old", ago=61 * MINUTE)
    slack = Slack()
    for _ in range(2):
        await send_alerts(own, slack.client(), SecretStr(ADDRESS), DASHBOARD)
    link = "<https://risk.example.com/alerts|Open in RiskShield>"
    assert slack.got == [f"*Cases waiting:* {message} {link}" for message in ("first", "second")]
    assert await unsent(own) == ["too old"]


async def test_nothing_is_lost_while_slack_is_down(own: AsyncEngine) -> None:
    await save(own, "first", ago=2 * MINUTE)
    await save(own, "second")
    slack = Slack(httpx.ConnectTimeout("x"), httpx.Response(200), httpx.Response(503))
    for left in (["first", "second"], ["second"]):
        with pytest.raises(SlackError):
            await send_alerts(own, slack.client(), SecretStr(ADDRESS), DASHBOARD)
        assert await unsent(own) == left
    await send_alerts(own, slack.client(), SecretStr(ADDRESS), DASHBOARD)
    assert await unsent(own) == []
    assert len(slack.got) == 2


async def test_two_programs_do_not_send_or_save_anything_twice(
    own: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def slowly(session: AsyncSession, now: datetime) -> Alert | None:
        alert = await kill_switch_used(session, now)
        await asyncio.sleep(0.05)  # so that the others look before this one is saved
        return alert

    monkeypatch.setattr(program, "kill_switch_used", slowly)
    async with AsyncSession(own) as session, session.begin():
        world = World(session)
        await world.setup()
        (customer,) = await world.customers(1)
        await world.stop(customer, datetime.now(UTC))
    for number in range(6):
        await save(own, f"alert {number}")
    slack, settings = Slack(), AlertSettings(slack_webhook_url=SecretStr(ADDRESS))
    async with slack.client() as client:
        await asyncio.gather(*(look_and_send(own, client, settings, DASHBOARD) for _ in range(4)))
    assert len(slack.got) == len(set(slack.got)) == 7
    assert sum("Kill switch used" in text for text in slack.got) == 1


async def test_slack_hears_of_changes_to_rules(own: AsyncEngine) -> None:
    async with AsyncSession(own) as session, session.begin():
        world = World(session)
        await world.setup()
        rule = await world.rule("<!channel>")
        now = datetime.now(UTC)
        await world.change(rule, now)
        await world.apply(rule, 2, now)
        email = world.staff.email
    slack, settings = Slack(), AlertSettings(slack_webhook_url=SecretStr(ADDRESS))
    for _ in range(2):
        await look_and_send(own, slack.client(), settings, DASHBOARD)
    link = "<https://risk.example.com/alerts|Open in RiskShield>"
    assert slack.got == [
        "*Rule change waiting:* A change to the rule “&lt;!channel&gt;” waits for another admin's"
        f" approval. {link}",
        "*Rule changed without approval:* The rule “&lt;!channel&gt;” was changed. Another admin"
        f" has to look at it. {link}",
    ]
    assert not any(email in text or "Secret" in text for text in slack.got)


async def test_one_check_that_fails_does_not_stop_the_rest(
    own: AsyncEngine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def fail(*_: Any) -> None:
        raise RuntimeError("secret")

    monkeypatch.setattr(program, "many_payments_stopped", fail)
    monkeypatch.setattr(program, "kill_switch_used", fail)
    await save(own, "still sent")
    slack, settings = Slack(), AlertSettings(slack_webhook_url=SecretStr(ADDRESS))
    await look_and_send(own, slack.client(), settings, DASHBOARD)
    assert len(slack.got) == 1
    shown = capsys.readouterr().out
    assert shown.count("FAILED, trying again in a minute. RuntimeError") == 1
    assert "secret" not in shown


async def test_without_slack_alerts_are_only_saved(own: AsyncEngine) -> None:
    await save(own, "kept")
    slack, settings = Slack(), AlertSettings(slack_webhook_url=SecretStr(""))
    await look_and_send(own, slack.client(), settings, DASHBOARD)
    assert slack.got == []
    assert await unsent(own) == ["kept"]


async def test_a_database_that_is_not_up_to_date_is_explained(
    settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    empty = create_engine(settings.database_url.set(database="postgres"))
    alerts = AlertSettings(slack_webhook_url=SecretStr(ADDRESS))
    await look_and_send(empty, Slack().client(), alerts, DASHBOARD)
    await empty.dispose()
    assert capsys.readouterr().out.count("Run: uv run alembic upgrade head") == 1


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (
            httpx.Response(404, text="no_service"),
            "Slack answered 404 no_service. Is SLACK_WEBHOOK_URL in .env still right?",
        ),
        (httpx.Response(400, text="invalid_payload"), "Slack answered 400 invalid_payload."),
        (httpx.Response(500, text=f"<html>{ADDRESS}</html>"), "Slack answered 500."),
        (httpx.Response(302, headers={"location": "https://example.com"}), "Slack answered 302."),
        (httpx.ReadTimeout(ADDRESS), "Slack can't be reached (ReadTimeout)."),
    ],
)
async def test_problems_are_explained_without_the_address(
    answer: httpx.Response | Exception, message: str
) -> None:
    with pytest.raises(SlackError, match=f"^{re.escape(message)}$"):
        await post(Slack(answer).client(), SecretStr(ADDRESS), "hello")


def run_with(monkeypatch: pytest.MonkeyPatch, *arguments: str) -> None:
    monkeypatch.setattr("sys.argv", ["app.alerts", *arguments])
    program.main()


def test_a_test_message_says_whether_it_arrived(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    slack = Slack(httpx.Response(200, text="ok"), httpx.Response(403, text="invalid_token"))
    clients = [slack.client(), slack.client()]
    monkeypatch.setattr(httpx, "AsyncClient", lambda **_: clients.pop())
    monkeypatch.setenv("SLACK_WEBHOOK_URL", ADDRESS)
    run_with(monkeypatch, "--test")
    assert capsys.readouterr().out.startswith("Sent.")
    [text] = slack.got
    assert text.startswith("*Test message:*")
    with pytest.raises(SystemExit, match=r"^Not sent\. Slack answered 403 invalid_token\."):
        run_with(monkeypatch, "--test")

    monkeypatch.setenv("SLACK_WEBHOOK_URL", "")
    with pytest.raises(SystemExit, match=r"^Not sent\. SLACK_WEBHOOK_URL in \.env is empty\."):
        run_with(monkeypatch, "--test")


def test_a_rule_name_cannot_notify_everyone_or_add_a_link() -> None:
    alert = Alert(kind="many_stopped", message="“<!channel> & <https://evil.example|Open>”")
    assert slack_text(alert, DASHBOARD) == (
        "*Many payments stopped:* “&lt;!channel&gt; &amp; &lt;https://evil.example|Open&gt;”"
        " <https://risk.example.com/alerts|Open in RiskShield>"
    )


@pytest.mark.parametrize(
    "address", ["https://example.com/very-secret", "hooks.slack.com/very-secret", "very-secret"]
)
def test_a_wrong_address_is_refused_without_showing_it(
    address: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SLACK_WEBHOOK_URL", address)
    with pytest.raises(ValidationError) as error:
        AlertSettings()
    assert "must start with https://hooks.slack.com/" in str(error.value)
    assert "secret" not in str(error.value)


# The Alerts page.


@pytest.fixture
async def staff(own: AsyncEngine, own_settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(own_settings)
    async with app.router.lifespan_context(app), signed_in(app, "analyst") as client:
        yield client


async def read(client: httpx.AsyncClient, query: str = "") -> dict[str, Any]:
    response = await client.get(f"/api/alerts{query}")
    assert response.status_code == 200, response.text
    found: dict[str, Any] = response.json()
    return found


async def test_only_staff_can_read_alerts(own_settings: Settings) -> None:
    app = create_app(own_settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client,
    ):
        assert (await client.get("/api/alerts")).status_code == 401


async def test_the_page_says_what_became_of_each_alert(
    own: AsyncEngine, staff: httpx.AsyncClient
) -> None:
    assert await read(staff) == {
        "items": [],
        "total": 0,
        "page": 1,
        "page_size": 25,
        "running": False,
    }
    await save(own, "sent", ago=3 * HOUR)
    async with AsyncSession(own) as session, session.begin():
        (await session.scalars(select(Alert))).one().sent_at = datetime.now(UTC)
    await save(own, "gave up", ago=61 * MINUTE)
    await save(own, "still trying", ago=59 * MINUTE)
    found = await read(staff)
    assert [(item["message"], item["slack"]) for item in found["items"]] == [
        ("still trying", "waiting"),
        ("gave up", "not_sent"),
        ("sent", "sent"),
    ]

    second = await read(staff, "?page=2&page_size=2")
    assert [item["message"] for item in second["items"]] == ["sent"]
    assert second["total"] == 3
    assert (await read(staff, "?kind=kill_switch"))["total"] == 0
    assert (await read(staff, "?kind=cases_waiting"))["total"] == 3
    assert (await staff.get("/api/alerts?kind=other")).status_code == 422


async def test_the_page_has_what_slack_must_not_see(
    own: AsyncEngine, staff: httpx.AsyncClient
) -> None:
    now = datetime.now(UTC)
    async with AsyncSession(own, expire_on_commit=False) as session, session.begin():
        world = World(session)
        await world.setup()
        one, *rest = customers = await world.customers(13)
        await world.stop(one, now - 2 * MINUTE)
        assert await kill_switch_used(session, now - MINUTE)
        await world.stop(rest[0], now, changed_by=world.staff.id)
        for customer in rest[1:]:
            await world.stop(customer, now)
        assert await kill_switch_used(session, now)
        await world.pay(customers, now - MINUTE, "hold")
        assert await many_payments_stopped(session, now + MINUTE)
        email = world.staff.email

    many, later, first = (await read(staff))["items"]
    assert (first["accounts"], first["total_accounts"]) == (
        [{"account_id": one.external_ref, "stopped_by": None}],
        1,
    )
    assert later["total_accounts"] == 12
    assert later["accounts"] == [
        {"account_id": customer.external_ref, "stopped_by": email if customer is rest[0] else None}
        for customer in rest[:10]
    ]
    assert first["many_stopped"] is None and many["accounts"] == []
    assert (first["rule_changes"], first["total_rule_changes"]) == ([], 0)
    assert many["many_stopped"]["rule"] == "Large payment"
    assert (many["many_stopped"]["customers_stopped"], many["total_accounts"]) == (13, 0)


async def test_the_page_says_who_changed_a_rule_and_what_became_of_it(
    own: AsyncEngine, staff: httpx.AsyncClient
) -> None:
    now = datetime.now(UTC)
    async with AsyncSession(own, expire_on_commit=False) as session, session.begin():
        world = World(session)
        await world.setup()
        rules = [await world.rule() for _ in range(12)]
        first = await world.change(rules[0], now - 2 * MINUTE)
        assert await rule_changes_waiting(session, now - MINUTE)
        for rule in rules[1:]:
            await world.change(rule, now)
        assert await rule_changes_waiting(session, now)
        await world.apply(rules[0], 2, now)
        assert await rule_changes_applied(session, now + MINUTE)
        first.status, first.closed_at = "withdrawn", now
        rules[0].name = f"Renamed {uuid4()}"
        email = world.staff.email

    def item(rule: Rule, status: str) -> dict[str, str]:
        return {
            "rule_id": str(rule.id),
            "rule": rule.name,
            "asked_by": email,
            "status": status,
        }

    applied, many, one = (await read(staff))["items"]
    assert (one["rule_changes"], one["total_rule_changes"]) == ([item(rules[0], "withdrawn")], 1)
    assert many["rule_changes"] == [item(rule, "waiting") for rule in rules[1:11]]
    assert many["total_rule_changes"] == 11
    assert applied["rule_changes"] == [item(rules[0], "unapproved")]
    assert (one["accounts"], one["total_accounts"], one["many_stopped"]) == ([], 0, None)
    assert (await read(staff, "?kind=rule_waiting"))["total"] == 2
    assert (await read(staff, "?kind=rule_applied"))["total"] == 1

    # Nothing marks a change when its time is up.
    async with AsyncSession(own) as session, session.begin():
        await session.execute(update(RuleChange).values(created_at=now - 8 * DAY))
    applied, many, one = (await read(staff))["items"]
    assert {change["status"] for change in many["rule_changes"]} == {"expired"}
    assert applied["rule_changes"][0]["status"] == "unapproved"


async def test_the_page_knows_whether_the_program_runs(
    own_settings: Settings, staff: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def wait_until_running(expected: bool) -> None:
        for _ in range(100):
            if (await read(staff))["running"] == expected:
                return
            await asyncio.sleep(0.02)
        pytest.fail(f"running didn't become {expected}")

    # In another database, so this one's program isn't running.
    elsewhere = create_engine(own_settings.database_url.set(database="postgres"), PROGRAM)
    async with elsewhere.connect():
        assert (await read(staff))["running"] is False
    await elsewhere.dispose()

    # An address in .env would get real messages.
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "")
    monkeypatch.setattr(program, "get_settings", lambda: own_settings)
    running = asyncio.create_task(program.run())
    await wait_until_running(True)
    # Still so while it waits for the next minute.
    await asyncio.sleep(0.2)
    assert (await read(staff))["running"] is True
    assert await program.check() is True
    running.cancel()
    await asyncio.gather(running, return_exceptions=True)
    await wait_until_running(False)
    assert await program.check() is False
