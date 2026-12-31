"""The simulator, run against the real app. Every attack is caught, except by thieves who pass an
extra check. Of the honest customers, only those with a rent deposit are stopped."""

import importlib.util
import json
import random
import re
import socket
import sys
import time
from pathlib import Path
from threading import Thread
from types import ModuleType
from typing import Any
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import func, update
from sqlalchemy.ext.asyncio import AsyncEngine

from app.models import Customer
from app.rules.counters import COUNTING_SINCE_KEY
from app.seed import DEMO_CUSTOMERS, demo_payments, demo_rent
from app.services.messages import signed_headers
from tests.conftest import API_KEY
from tests.test_messages import SECRET

SCRIPT = Path(__file__).resolve().parents[2] / "simulator" / "run.py"


@pytest.fixture(scope="session")
def simulator() -> ModuleType:
    spec = importlib.util.spec_from_file_location("simulator_run", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
async def clean_slate(engine: AsyncEngine, demo_customers: None) -> None:
    """Forget the extra checks that the made-up customers didn't pass in other tests."""
    async with engine.begin() as connection:
        await connection.execute(update(Customer).values(checks_cleared_at=func.clock_timestamp()))


@pytest.mark.usefixtures("clean_slate")
async def test_what_a_run_catches_and_what_it_stops_by_mistake(
    simulator: ModuleType, app: FastAPI, client: AsyncClient
) -> None:
    await app.state.redis.set(COUNTING_SINCE_KEY, 0)
    rng = random.Random(7)  # noqa: S311
    stories = simulator.plan(rng, normal=300, attacks=24)
    lines: list[str] = []
    await simulator.simulate(client, API_KEY, stories, rng, show=lines.append)

    missed = [story for story in stories if story.attack and not story.caught]
    stopped = [story for story in stories if not story.attack and story.disturbed]
    deposits = [story for story in stories if story.lookalike == "Rent deposit"]
    # The second of three thieves passes the extra checks, for both kinds.
    several = simulator.SEVERAL_ACCOUNTS
    assert [(story.attack, story.ends) for story in missed] == [
        ("Unusually large payment", ("passed",)),
        (several, ("passed",)),
    ]
    # The other two try smaller amounts, until they are held.
    failed = [story for story in stories if story.checks and not any(story.checks)]
    large = [story.outcomes for story in failed if story.attack == "Unusually large payment"]
    assert large == [["challenge", "challenge", "challenge", "hold"]] * 2
    # Or they try another account, and get no further.
    assert [story.attack for story in failed].count(several) == 2
    assert len(deposits) == 1
    assert stopped == deposits
    assert {outcome for story in deposits for outcome in story.outcomes} == {"hold"}
    assert len(lines) == sum(len(story.outcomes) for story in stories)
    unfinished = [story for story in stories if len(story.outcomes) < len(story.events)]
    assert [story.outcomes for story in unfinished] == [["challenge"]] * 2  # they passed
    summary = simulator.summary(stories)
    assert "stopped by mistake: 1 of 300" in summary
    assert re.search(r"Unusually large payment +3 +2\n", summary)
    assert re.search(r"Mule ring +3 +3\n", summary)
    assert re.search(r"Emptied account +3 +3\n", summary)
    assert re.search(r"Several stolen accounts +3 +2\n", summary)
    assert re.search(r"Busy shop, looks like a mule +0 of 2\n", summary)
    assert re.search(r"Shared bill, looks like a mule +0 of 2\n", summary)
    assert re.search(r"Rent deposit, looks like an emptied account +1 of 1\n", summary)
    assert re.search(r"Large purchase, looks like a large theft +0 of 1\n", summary)
    # Every account after the first one.
    checks = [len(story.checks) for story in stories if story.attack == several]
    asked, passed = 7 + sum(checks), 1 + checks[1]
    assert re.search(
        rf"Extra checks +Asked +Passed\nThieves +{asked} +{passed}\nHonest customers +1 +1\n",
        summary,
    )
    ends = [line.split("check: ")[1] for line in lines if "check: " in line]
    assert sorted(ends) == ["failed"] * (asked - passed) + ["passed"] * (passed + 1)
    assert simulator.NO_HISTORY not in summary


@pytest.mark.usefixtures("clean_slate")
async def test_only_the_new_payee_rule_notices_an_emptied_account(
    simulator: ModuleType, client: AsyncClient
) -> None:
    """Many customers, with a small and a large usual payment. An honest one looks just the same."""
    rng = random.Random(17)  # noqa: S311
    for number in (1, 2, 5, 50, 99, 100, 199, 200):
        customer = simulator.known(number)
        *small, last = simulator.emptied_account(rng, *customer)
        for event in small:
            assert (await simulator.send(client, API_KEY, event))["outcome"] == "allow"
        for event in (last, *simulator.rent_deposit(rng, *customer)):
            result = await simulator.send(client, API_KEY, event)
            assert result["outcome"] == "hold"
            rules = {reason["rule"] for reason in result["reasons"]}
            # That one alone would only ask for an extra check.
            assert rules - {"High amount"} == {"Unusual amount to a new payee"}
        # Their usual rent is a lot of money too, but it goes to the usual landlord.
        rent = simulator.payment(*customer, simulator.rent(customer[0]), f"landlord_{number:04}")
        assert (await simulator.send(client, API_KEY, rent))["outcome"] == "allow"


@pytest.mark.usefixtures("clean_slate")
async def test_a_large_payment_to_a_friend_only_gets_an_extra_check(
    simulator: ModuleType, client: AsyncClient
) -> None:
    """A thief's and an honest one look the same."""
    rng = random.Random(19)  # noqa: S311
    for number in (3, 10, 160, 191, 200):
        customer = simulator.known(number)
        theft, *smaller = simulator.unusually_large(rng, *customer)
        assert [event.fields["amount_paise"] < 5_000_000 for event in smaller] == [True] * 3
        for event in (theft, *simulator.large_purchase(rng, *customer)):
            result = await simulator.send(client, API_KEY, event)
            assert result["outcome"] == "challenge"
            assert [reason["rule"] for reason in result["reasons"]] == ["High amount"]


@pytest.mark.usefixtures("clean_slate")
async def test_the_money_goes_only_if_the_check_is_passed(
    simulator: ModuleType, client: AsyncClient, analyst: AsyncClient
) -> None:
    rng = random.Random(31)  # noqa: S311
    for number, ends in enumerate(
        (("passed",), ("failed",), ("no_answer",), ("no_answer", "passed")), start=3
    ):
        events = simulator.large_purchase(rng, *simulator.known(number))
        assert events[0].fields == events[1].fields
        story = simulator.Story(events, ends=ends, tries=True)
        lines: list[str] = []
        await simulator.simulate(client, API_KEY, [story], rng, show=lines.append)
        # The second try is needed only if the first one didn't work. The last end repeats.
        happened = ends[:1] if ends[0] == "passed" else (ends * 2)[:2]
        assert story.outcomes == ["challenge"] * len(happened)
        assert story.checks == [end == "passed" for end in happened]
        assert story.disturbed is story.caught is (ends[-1] != "passed")
        assert [line.split("check: ")[1] for line in lines] == [
            end.replace("_", " ") for end in happened
        ]
        table = rf"Honest customers +{len(happened)} +{happened.count('passed')}\n"
        assert re.search(table, simulator.summary([story]))
        for decision_id, end in zip(story.decision_ids, happened, strict=True):
            saved = (await analyst.get(f"/api/transactions/{decision_id}")).json()
            assert saved["extra_check"]["result"] == end
            assert saved["extra_check"]["went_ahead"] is (end == "passed")


@pytest.mark.usefixtures("clean_slate")
async def test_only_the_new_rules_stop_a_thief_who_tries_less(
    simulator: ModuleType, client: AsyncClient
) -> None:
    """The amounts after the first are too small for any other rule."""
    rng = random.Random(41)  # noqa: S311
    for number in (7, 181, 190):
        customer = simulator.known(number)
        reasons = []
        for event in simulator.unusually_large(rng, *customer):
            result = await simulator.send(client, API_KEY, event)
            reasons.append([reason["rule"] for reason in result["reasons"]])
            if result["outcome"] == "challenge":
                await simulator.end_check(client, API_KEY, event, result["decision_id"], "failed")
        again, several = "Extra check not passed", "Several extra checks not passed"
        assert reasons == [["High amount"], [again], [again], [several, again]]


async def test_a_check_that_is_not_for_a_payment_is_not_reported(
    simulator: ModuleType, client: AsyncClient
) -> None:
    """A rule could challenge logins too, but RiskShield wants to know only about payments."""
    login = simulator.login("cust_0001", "dev_0001", True)
    assert await simulator.end_check(client, API_KEY, login, "no such ID", "passed") is True
    assert await simulator.end_check(client, API_KEY, login, "no such ID", "failed") is False


def test_half_of_the_thieves_and_most_buyers_pass_their_check(simulator: ModuleType) -> None:
    stories = simulator.plan(random.Random(37), normal=1_000, attacks=32)  # noqa: S311

    def checks(kind: str) -> list[tuple[str, ...]]:
        return [story.ends for story in stories if kind in (story.attack, story.lookalike)]

    for attack in simulator.ATTACKS:
        assert checks(attack) == [("failed",), ("passed",)] * 2
    # So in a normal run, with one of these, the honest customer passes the first time.
    first_time, late = ("passed",), ("no_answer", "passed")
    assert checks("Large purchase") == [first_time] * 3 + [late, first_time]
    assert set(checks("Rent deposit")) == {first_time}


def test_some_customers_do_nothing_else(simulator: ModuleType) -> None:
    """After a large purchase, a theft would later look usual, and be missed. And after failed
    checks, honest payments would be held for a day, as if by mistake.
    """
    targets, buyers = (
        {simulator.known(number)[0] for number in numbers}
        for numbers in (range(181, 191), range(191, 201))
    )
    for seed in range(20):
        stories = simulator.plan(random.Random(seed), normal=1_000, attacks=100)  # noqa: S311
        bought = [story for story in stories if story.lookalike == "Large purchase"]
        failed = [
            story
            for story in stories
            if story.attack == "Unusually large payment" and story.ends == ("failed",)
        ]
        for special, pool, count in ((bought, buyers, 5), (failed, targets, 6)):
            customers = [{event.customer for event in story.events} for story in special]
            assert len(customers) == len(set.union(*customers)) == count
            assert set.union(*customers) <= pool
        ordinary = [story for story in stories if story not in bought + failed]
        others = {event.customer for story in ordinary for event in story.events}
        assert not others & (buyers | targets)


def test_a_later_success_makes_up_only_for_a_failed_try(simulator: ModuleType) -> None:
    events = [simulator.payment("a", "b", 10) for _ in range(2)]

    def disturbed(*went_ahead: bool, tries: bool) -> bool:
        story = simulator.Story(events, tries=tries, went_ahead=list(went_ahead))
        found: bool = story.disturbed
        return found

    # Two payments for two things. One of them was stopped by mistake.
    assert disturbed(False, True, tries=False)
    assert not disturbed(True, True, tries=False)
    # Two tries to pay for one thing.
    assert not disturbed(False, True, tries=True)
    assert disturbed(False, False, tries=True)


def test_an_emptied_account_that_was_missed_is_explained(simulator: ModuleType) -> None:
    events = simulator.emptied_account(random.Random(1), *simulator.known(1))  # noqa: S311

    def summary(*outcomes: str) -> str:
        story = simulator.Story(
            events,
            attack="Emptied account",
            outcomes=list(outcomes),
            went_ahead=[outcome == "allow" for outcome in outcomes],
        )
        text: str = simulator.summary([story])
        return text

    assert "python -m app.seed" in summary("allow", "allow", "allow")
    assert "python -m app.seed" not in summary("allow", "allow", "hold")
    # Stopped with Ctrl+C before the theft itself.
    assert "python -m app.seed" not in summary("allow", "allow")


@pytest.mark.usefixtures("seeded")
async def test_only_the_mule_rule_tells_a_ring_from_its_lookalikes(
    simulator: ModuleType, app: FastAPI, client: AsyncClient
) -> None:
    """Many random examples of each, so a lucky mix can't hide a mistake."""
    rng = random.Random(11)  # noqa: S311
    for _ in range(25):
        ring = [
            await simulator.send(client, API_KEY, event)
            for event in simulator.mule_ring(rng, "", "")
        ]
        assert [reason["rule"] for reason in ring[-1]["reasons"]] == ["Money passed on quickly"]
        assert {result["outcome"] for result in ring[:-1]} == {"allow"}
        for events in (simulator.busy_shop(rng, "", ""), simulator.shared_bill(rng, "", "")):
            for event in events:
                assert (await simulator.send(client, API_KEY, event))["outcome"] == "allow"


@pytest.mark.usefixtures("seeded")
async def test_only_the_customer_can_end_a_theft_from_their_phone(
    simulator: ModuleType, client: AsyncClient
) -> None:
    """Many random examples, with and without the stop."""
    rng = random.Random(13)  # noqa: S311

    async def outcomes(events: list[Any]) -> list[str]:
        return [(await simulator.send(client, API_KEY, event))["outcome"] for event in events]

    for _ in range(25):
        unnoticed = [event for event in simulator.stolen_phone(rng) if event.type != "stop"]
        assert set(await outcomes(unnoticed)) == {"allow"}
        noticed = await outcomes(simulator.stolen_phone(rng))
        at = noticed.index("stop")
        assert set(noticed[:at]) == {"allow"}
        assert set(noticed[at + 1 :]) == {"block"}


@pytest.mark.usefixtures("seeded")
@pytest.mark.parametrize("ends", ["failed", "passed"])
async def test_only_the_first_report_gives_a_thiefs_device_away(
    simulator: ModuleType, client: AsyncClient, analyst: AsyncClient, ends: str
) -> None:
    """Many random examples, with and without the report."""
    rng = random.Random(43)  # noqa: S311

    async def run(events: list[Any]) -> Any:
        story = simulator.Story(events, attack=simulator.SEVERAL_ACCOUNTS, ends=(ends,))
        lines: list[str] = []
        await simulator.simulate(client, API_KEY, [story], rng, show=lines.append)
        return story, lines

    for _ in range(10):
        events = simulator.several_accounts(rng, "", "")
        unnoticed, _ = await run([event for event in events if event.type != "report"])
        assert set(unnoticed.outcomes) == {"allow"}
        assert not unnoticed.caught

        events = simulator.several_accounts(rng, "", "")
        device, accounts = events[0].device, {event.customer for event in events}
        assert {event.device for event in events} == {device}
        story, lines = await run(events)
        others = len(accounts) - 1
        assert 3 <= others <= 5
        assert story.outcomes == ["allow", "allow", "report", *["allow", "challenge"] * others]
        assert "reports their payment as fraud" in lines[2]
        reasons = {line.split("  ")[-1] for line in lines if line.startswith("challenge")}
        assert reasons == {f"Recent fraud on this device. Extra check: {ends}"}
        assert story.caught is (ends == "failed")

        through = [paid for paid in simulator.payments([story]) if paid.went_ahead]
        assert len(through) == (1 if ends == "failed" else others + 1)
        text = f"  {device}  {simulator.total_text(through)} got through, of {others + 1}\n"
        assert text in simulator.summary([story])

        # Marking the device, as the summary suggests, stops both kinds of thieves.
        body = {"verdict": "fraud", "note": "From the simulator"}
        marked = await analyst.post(f"/api/devices/{device}/review", json=body)
        assert marked.status_code == 201
        again = simulator.payment(f"victim_{uuid4()}", device, 100)
        assert (await simulator.send(client, API_KEY, again))["outcome"] == "block"


def test_without_reports_no_victim_says_anything(simulator: ModuleType) -> None:
    def types(**options: Any) -> list[str]:
        rng = random.Random(47)  # noqa: S311
        stories = simulator.plan(rng, normal=10, attacks=16, **options)
        return [event.type for story in stories for event in story.events]

    said = types()
    assert said.count("report") == 2
    assert types(reports=False) == [kind for kind in said if kind != "report"]


def test_what_the_stop_saved_is_added_up(simulator: ModuleType) -> None:
    events = [
        simulator.payment("victim_1", "dev_1", 12_000),
        simulator.Event("stop", "victim_1", "dev_1"),
        simulator.payment("victim_1", "dev_1", 13_000),
        simulator.payment("victim_1", "dev_1", 14_000),
    ]
    outcomes = ["allow", "stop", "block", "block"]

    def story(sent: int) -> object:
        """The run may be stopped at any point."""
        return simulator.Story(
            events,
            attack=simulator.STOLEN_PHONE,
            outcomes=outcomes[:sent],
            decision_ids=["1", "", "2", "3"][:sent],
            went_ahead=[True, True, False, False][:sent],
        )

    text = simulator.summary([story(4)])
    assert "Got through before the customer stopped them  1 payment, ₹12,000\n" in text
    assert "Blocked after that                            2 payments, ₹27,000\n" in text
    # The rules get no credit for it.
    lines = simulator.expected([story(4)])
    assert (lines["Held or blocked"], len(lines["All fraud"])) == ([], 1)
    assert len(lines["Stopped by the customer"]) == 2

    assert "Blocked after that                            0 payments, ₹0\n" in simulator.summary(
        [story(2)]
    )
    assert "stolen phone" not in simulator.summary([story(0)])
    assert simulator.describe(events[1], {}).split()[:2] == ["victim_1", "The"]


# --- Waiting for staff ---


class Staff:
    """Decide on held payments after they were asked about once."""

    def __init__(self, **decisions: tuple[str, bool]) -> None:
        self.decisions = decisions
        self.asked: list[str] = []
        self.ready = False

    def __call__(self, decision_id: str) -> dict[str, Any]:
        self.asked.append(decision_id)
        waiting = not self.ready and self.asked.count(decision_id) == 1
        status, go_ahead = ("waiting", False) if waiting else self.decisions[decision_id]
        return {"decision_id": decision_id, "status": status, "go_ahead": go_ahead}


def held_payments(simulator: ModuleType) -> list[Any]:
    """Three that are held, and one of each kind that nobody has to wait for."""
    amounts = {"a": 25_000, "b": 30_000, "c": 40_000, "allowed": 10, "blocked": 20}
    outcomes = {"allowed": "allow", "blocked": "block"}
    return [
        simulator.Story(
            [simulator.payment(f"cust_{name}", "dev", amount)],
            outcomes=[outcome := outcomes.get(name, "hold")],
            decision_ids=[name],
            went_ahead=[outcome == "allow"],
        )
        for name, amount in amounts.items()
    ]


DECISIONS = {"a": ("approved", True), "b": ("rejected", False), "c": ("approved", False)}
RELEASED = "Released: 1 payment, ₹25,000. Not sent: 2 payments, ₹70,000."


def test_waiting_releases_only_what_may_go_ahead(
    simulator: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(simulator, "ASK_EVERY", 0.01)
    staff = Staff(**DECISIONS)
    simulator.wait_for_staff(held_payments(simulator), staff, "")
    # Nobody asks about the others, or again after an answer.
    assert staff.asked == ["a", "b", "c"] * 2
    shown = capsys.readouterr().out
    assert "Held until staff decide: 3 payments, ₹95,000." in shown
    assert shown.count("₹25,000 from cust_a: approved, so the money would be sent now") == 1
    assert shown.count("₹30,000 from cust_b: rejected, so the money stays") == 1
    assert shown.count("₹40,000 from cust_c: approved, so the money stays") == 1
    assert "waiting, so" not in shown
    assert shown.endswith(f"\n{RELEASED}\n")
    assert "messages" not in shown


def test_a_message_ends_the_waiting_early(
    simulator: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    staff = Staff(**DECISIONS)
    waiting = Thread(
        target=simulator.wait_for_staff,
        args=(held_payments(simulator), staff, SECRET),
        kwargs={"port": 0},
        daemon=True,
    )
    waiting.start()
    shown = ""
    began = time.monotonic()
    while len(staff.asked) < 3 or "Listening" not in shown:
        assert time.monotonic() - began < 5
        shown += capsys.readouterr().out
        time.sleep(0.01)
    # It would ask by itself only after a minute.
    time.sleep(0.4)
    assert len(staff.asked) == 3
    [address] = re.findall(r"Listening for messages at (\S+)", shown)
    staff.ready = True
    for decision_id in ("c", "a", "a", "b"):
        body = json.dumps(
            {"type": "staff_decision.ready", "data": {"decision_id": decision_id}}
        ).encode()
        headers = signed_headers(SECRET, f"msg_{decision_id}", int(time.time()), body)
        assert httpx.post(address, content=body, headers=headers).status_code == 204
    waiting.join(5)
    assert not waiting.is_alive()
    shown += capsys.readouterr().out
    assert shown.count("₹25,000 from cust_a: approved, so the money would be sent now") == 1
    assert shown.count("₹25,000 from cust_a: sent already, so nothing to do") == 1
    assert shown.endswith(f"\n{RELEASED}\n")


def test_waiting_goes_on_without_messages_and_while_riskshield_is_down(
    simulator: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(simulator, "ASK_EVERY", 0.01)
    staff, tries = Staff(**DECISIONS), 0

    def ask(decision_id: str) -> dict[str, Any]:
        nonlocal tries
        tries += 1
        if tries < 5:
            raise httpx.ConnectError("down")
        return staff(decision_id)

    with socket.create_server(("127.0.0.1", 0)) as taken:
        port = taken.getsockname()[1]
        simulator.wait_for_staff(held_payments(simulator), ask, SECRET, port=port)
    shown = capsys.readouterr().out
    assert f"Something else uses port {port}, so this can't hear messages." in shown
    assert shown.count("Can't ask RiskShield, trying again. ConnectError") == 1
    assert shown.endswith(f"\n{RELEASED}\n")


def test_stopping_early_shows_what_is_still_held(
    simulator: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(simulator, "ASK_EVERY", 0.01)
    staff = Staff(**DECISIONS)

    def ask(decision_id: str) -> dict[str, Any]:
        if staff.asked.count("a") == 2:
            raise KeyboardInterrupt
        return staff(decision_id)

    with pytest.raises(KeyboardInterrupt):
        simulator.wait_for_staff(held_payments(simulator), ask, "")
    assert capsys.readouterr().out.endswith(
        "\nReleased: 1 payment, ₹25,000. Not sent: 0 payments, ₹0.\n"
        "Still waiting: 2 payments, ₹70,000.\n"
    )


def test_there_may_be_nothing_to_wait_for(
    simulator: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    simulator.wait_for_staff(held_payments(simulator)[3:], Staff(), SECRET)
    assert capsys.readouterr().out == "\nHeld until staff decide: 0 payments, ₹0.\n"


def test_there_is_one_stolen_phone_for_every_16_attacks(simulator: ModuleType) -> None:
    for attacks, thefts in ((0, 0), (1, 1), (16, 1), (17, 2), (100, 7)):
        stories = simulator.plan(random.Random(1), normal=10, attacks=attacks)  # noqa: S311
        kinds = [story.attack for story in stories if story.attack]
        assert kinds.count(simulator.STOLEN_PHONE) == thefts
        assert len(kinds) == attacks + thefts


def test_simulator_and_seed_agree_on_the_customers(simulator: ModuleType) -> None:
    assert simulator.KNOWN_CUSTOMERS == DEMO_CUSTOMERS
    assert simulator.known(7) == ("cust_0007", "dev_0007")
    for number in range(1, DEMO_CUSTOMERS + 1):
        customer, _ = simulator.known(number)
        payees = {f"{payee}_{number:04}" for payee in ("grocer", "friend", "landlord")}
        past = list(demo_payments(number, first_seen_days_ago=29 + number))
        assert {payee for payee, _, _ in past} == payees
        # The rent is always the largest, so what counts as unusual is known.
        assert max(rupees for _, rupees, _ in past) == simulator.rent(customer) == demo_rent(number)
        assert sum(rupees == demo_rent(number) for _, rupees, _ in past) == 2


def test_ordinary_payments_stay_below_the_rent(simulator: ModuleType) -> None:
    """Otherwise the largest payment grows with every run, and less and less is unusual."""
    rng = random.Random(29)  # noqa: S311
    regular = 0
    for index in range(5_000):
        customer, device = simulator.known(index % DEMO_CUSTOMERS + 1)
        number = customer.removeprefix("cust_")
        for event in simulator.ordinary_event(rng, customer, device).events:
            if event.type != "payment":
                continue
            rupees, payee = event.fields["amount_paise"] / 100, event.fields["payee_id"]
            regular += payee in (f"grocer_{number}", f"friend_{number}")
            if payee == f"landlord_{number}":
                assert rupees == simulator.rent(customer)
            else:
                assert rupees < simulator.rent(customer)
    assert regular > 2_500


def test_the_same_seed_gives_the_same_mix(simulator: ModuleType) -> None:
    def kinds(seed: int) -> list[tuple[str, str | None]]:
        rng = random.Random(seed)  # noqa: S311
        stories = simulator.plan(rng, normal=50, attacks=5)
        return [(event.type, story.attack) for story, event in simulator.shuffled(rng, stories)]

    assert kinds(1) == kinds(1)
    assert kinds(1) != kinds(2)


@pytest.mark.usefixtures("seeded")
async def test_problems_are_explained(simulator: ModuleType, client: AsyncClient) -> None:
    event = simulator.login("cust_0001", "dev_0001", True)
    with pytest.raises(simulator.SimulatorError, match="API key was refused"):
        await simulator.send(client, "wrong", event)
    async with httpx.AsyncClient(base_url="http://127.0.0.1:1") as nowhere:
        with pytest.raises(simulator.SimulatorError, match="Is it running"):
            await simulator.send(nowhere, API_KEY, event)


# --- What it says about the Results page ---

# Its lines, and the figures in the API that they are about.
FIGURES = {
    "Held or blocked": "fraud_stopped",
    "Failed or didn't answer the extra check": "fraud_stopped_by_check",
    "Allowed": "fraud_allowed",
    "Passed the extra check": "fraud_passed_check",
    "Genuine payments": "genuine",
    "Genuine payments stopped": "genuine_stopped",
    "Stopped by the customer": "stopped_by_customer",
}


@pytest.mark.usefixtures("clean_slate")
async def test_the_results_page_shows_what_the_simulator_expects(
    simulator: ModuleType, app: FastAPI, client: AsyncClient, analyst: AsyncClient
) -> None:
    """The truth is known here, so this checks the Results page from end to end."""

    async def results() -> dict[str, tuple[int, int]]:
        body = (await analyst.get("/api/results?range=all")).json()
        others = ("fraud_approved", "fraud_check_unknown", "waiting", "waiting_after_check")
        names = (*FIGURES.values(), *others, "stopped_by_customer_fraud")
        return {name: (body[name]["payments"], body[name]["amount_paise"]) for name in names}

    await app.state.redis.set(COUNTING_SINCE_KEY, 0)
    rng = random.Random(23)  # noqa: S311
    stories = simulator.plan(rng, normal=101, attacks=16)
    # Honest customers who are certain to be stopped by mistake.
    busy, big = (f"cust_{uuid4()}" for _ in range(2))
    stories += [
        simulator.Story([simulator.payment(busy, f"dev_{busy}", 10) for _ in range(12)]),
        simulator.Story([simulator.payment(big, f"dev_{big}", 25_000.50)]),
        # And one whose code came too late the first time.
        simulator.Story(
            simulator.large_purchase(rng, *simulator.known(200)),
            ends=("no_answer", "passed"),
            tries=True,
        ),
    ]
    before = await results()
    await simulator.simulate(client, API_KEY, stories, rng, show=lambda _: None)
    unreported = await results()
    await simulator.report(client, API_KEY, stories)
    after = await results()

    expected = simulator.expected(stories)
    added = {
        name: tuple(new - old for new, old in zip(after[name], before[name], strict=True))
        for name in after
    }
    assert added == {
        **{
            figure: (len(expected[line]), sum(paid.amount_paise for paid in expected[line]))
            for line, figure in FIGURES.items()
        },
        "fraud_approved": (0, 0),
        "fraud_check_unknown": (0, 0),
        "waiting": (0, 0),
        "waiting_after_check": (0, 0),
        # The victim reports all of them.
        "stopped_by_customer_fraud": added["stopped_by_customer"],
    }
    # The comparison was about something in every line.
    assert all(expected.values())
    # Without the reports at the end, the fraud that got through passed for genuine, except two
    # payments that were reported during the run.
    during = sum(story.outcomes.count("report") for story in stories)
    went_through = [paid for paid in simulator.payments(stories) if paid.went_ahead]
    assert during == 2
    assert unreported["genuine"][0] - before["genuine"][0] == len(went_through) - during
    assert unreported["fraud_allowed"][0] - before["fraud_allowed"][0] == during

    text = simulator.expected_text(stories)
    for name, paid in expected.items():
        amount = simulator.rupees(sum(payment.amount_paise for payment in paid))
        assert re.search(rf"\n{name} +{len(paid)} +{re.escape(amount)}\n", text)
    # The same shares as at the top of the page.
    stopped = [added[figure] for figure in ("fraud_stopped", "fraud_stopped_by_check")]
    through = [added[figure] for figure in ("fraud_allowed", "fraud_passed_check")]
    by_count, by_amount = (
        sum(part[of] for part in stopped) / sum(part[of] for part in stopped + through)
        for of in (0, 1)
    )
    assert f"in this run: {by_count:.1%} of payments, {by_amount:.1%} of the money" in text
    # Reporting again, as after a lost answer, changes nothing.
    await simulator.report(client, API_KEY, stories)
    assert await results() == after


@pytest.mark.parametrize(
    ("paise", "text"),
    [
        (100, "₹1"),
        (99_950, "₹999.50"),
        (100_005, "₹1,000.05"),
        (1_000_000, "₹10,000"),
        (10_000_000, "₹1,00,000"),
        (1_234_567_800, "₹1,23,45,678"),
    ],
)
def test_rupees_are_written_as_on_the_dashboard(
    simulator: ModuleType, paise: int, text: str
) -> None:
    assert simulator.rupees(paise) == text


def test_a_run_that_was_stopped_early_counts_only_what_was_sent(simulator: ModuleType) -> None:
    sent = [simulator.payment("a", "b", 10) for _ in range(3)]
    story = simulator.Story(
        sent, attack="Rapid payments", outcomes=["allow"], decision_ids=["1"], went_ahead=[True]
    )
    assert len(simulator.expected([story])["All fraud"]) == 1
    # Without any fraud there is no share to give.
    assert re.search(r"\nAll fraud +0 +₹0\n", simulator.expected_text([]))
    assert "in this run:" not in simulator.expected_text([])
