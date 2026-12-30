"""The simulator, run against the real app: every attack is caught, and only one kind of honest
customer is stopped."""

import importlib.util
import random
import re
import sys
from pathlib import Path
from types import ModuleType
from typing import Any
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from app.rules.counters import COUNTING_SINCE_KEY
from app.seed import DEMO_CUSTOMERS, demo_payments, demo_rent
from tests.conftest import API_KEY

SCRIPT = Path(__file__).resolve().parents[2] / "simulator" / "run.py"


@pytest.fixture(scope="session")
def simulator() -> ModuleType:
    spec = importlib.util.spec_from_file_location("simulator_run", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.usefixtures("demo_customers")
async def test_attacks_are_caught_and_only_rent_deposits_are_held_by_mistake(
    simulator: ModuleType, app: FastAPI, client: AsyncClient
) -> None:
    await app.state.redis.set(COUNTING_SINCE_KEY, 0)
    rng = random.Random(7)  # noqa: S311
    stories = simulator.plan(rng, normal=300, attacks=21)
    lines: list[str] = []
    await simulator.simulate(client, API_KEY, stories, rng, show=lines.append)

    missed = [story.attack for story in stories if story.attack and not story.caught]
    stopped = [story for story in stories if not story.attack and story.disturbed]
    deposits = [story for story in stories if story.lookalike == "Rent deposit"]
    assert missed == []
    assert len(deposits) == 2
    assert stopped == deposits
    assert {outcome for story in deposits for outcome in story.outcomes} == {"hold"}
    assert len(lines) == sum(len(story.events) for story in stories)
    summary = simulator.summary(stories)
    assert "stopped by mistake: 2 of 300" in summary
    assert re.search(r"Mule ring +3 +3\n", summary)
    assert re.search(r"Emptied account +3 +3\n", summary)
    assert re.search(r"Busy shop, looks like a mule +0 of 2\n", summary)
    assert re.search(r"Shared bill, looks like a mule +0 of 2\n", summary)
    assert re.search(r"Rent deposit, looks like an emptied account +2 of 2\n", summary)
    assert simulator.NO_HISTORY not in summary


@pytest.mark.usefixtures("demo_customers")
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


@pytest.mark.usefixtures("demo_customers")
async def test_a_large_payment_to_a_friend_only_gets_an_extra_check(
    simulator: ModuleType, client: AsyncClient
) -> None:
    rng = random.Random(19)  # noqa: S311
    for number in (3, 10, 160):
        [event] = simulator.unusually_large(rng, *simulator.known(number))
        result = await simulator.send(client, API_KEY, event)
        assert result["outcome"] == "challenge"
        assert [reason["rule"] for reason in result["reasons"]] == ["High amount"]


def test_an_emptied_account_that_was_missed_is_explained(simulator: ModuleType) -> None:
    events = simulator.emptied_account(random.Random(1), *simulator.known(1))  # noqa: S311

    def summary(*outcomes: str) -> str:
        story = simulator.Story(events, attack="Emptied account", outcomes=list(outcomes))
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
        )

    text = simulator.summary([story(4)])
    assert "Got through before the customer stopped them  1 payment, ₹12,000\n" in text
    assert "Blocked after that                            2 payments, ₹27,000\n" in text
    # The rules get no credit for it.
    lines = simulator.expected([story(4)])
    assert (lines["Stopped"], len(lines["All fraud"])) == ([], 1)
    assert len(lines["Stopped by the customer"]) == 2

    assert "Blocked after that                            0 payments, ₹0\n" in simulator.summary(
        [story(2)]
    )
    assert "stolen phone" not in simulator.summary([story(0)])
    assert simulator.describe(events[1], {}).split()[:2] == ["victim_1", "The"]


def test_there_is_one_stolen_phone_for_every_14_attacks(simulator: ModuleType) -> None:
    for attacks, thefts in ((0, 0), (1, 1), (14, 1), (15, 2), (100, 8)):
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
    "Stopped": "fraud_stopped",
    "Allowed": "fraud_allowed",
    "Given an extra check": "fraud_check_unknown",
    "Genuine payments": "genuine",
    "Genuine payments stopped": "genuine_stopped",
    "Stopped by the customer": "stopped_by_customer",
}


@pytest.mark.usefixtures("demo_customers")
async def test_the_results_page_shows_what_the_simulator_expects(
    simulator: ModuleType, app: FastAPI, client: AsyncClient, analyst: AsyncClient
) -> None:
    """The truth is known here, so this checks the Results page from end to end."""

    async def results() -> dict[str, tuple[int, int]]:
        body = (await analyst.get("/api/results?range=all")).json()
        names = (*FIGURES.values(), "fraud_approved", "waiting", "stopped_by_customer_fraud")
        return {name: (body[name]["payments"], body[name]["amount_paise"]) for name in names}

    await app.state.redis.set(COUNTING_SINCE_KEY, 0)
    rng = random.Random(23)  # noqa: S311
    stories = simulator.plan(rng, normal=101, attacks=14)
    # Honest customers who are certain to be stopped by mistake.
    busy, big = (f"cust_{uuid4()}" for _ in range(2))
    stories += [
        simulator.Story([simulator.payment(busy, f"dev_{busy}", 10) for _ in range(12)]),
        simulator.Story([simulator.payment(big, f"dev_{big}", 25_000.50)]),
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
        "waiting": (0, 0),
        # The victim reports all of them.
        "stopped_by_customer_fraud": added["stopped_by_customer"],
    }
    # The comparison was about something in every line.
    assert all(expected.values())
    # Without the reports, all of the fraud that got through passed for genuine.
    went_through = [p for p in simulator.payments(stories) if p.outcome not in simulator.STOPPED]
    assert unreported["genuine"][0] - before["genuine"][0] == len(went_through)
    assert unreported["fraud_allowed"] == before["fraud_allowed"]

    text = simulator.expected_text(stories)
    for name, paid in expected.items():
        amount = simulator.rupees(sum(payment.amount_paise for payment in paid))
        assert re.search(rf"\n{name} +{len(paid)} +{re.escape(amount)}\n", text)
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
    story = simulator.Story(sent, attack="Rapid payments", outcomes=["allow"], decision_ids=["1"])
    assert len(simulator.expected([story])["All fraud"]) == 1
    # Without any fraud there is no share to give.
    assert "All fraud                          0" in simulator.expected_text([])
    assert "in this run:" not in simulator.expected_text([])
