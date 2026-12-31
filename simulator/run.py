# /// script
# requires-python = ">=3.13"
# dependencies = ["httpx>=0.28"]
# ///
"""Send made-up events to RiskShield: ordinary customers, with fraud attacks mixed in.

    uv run simulator/run.py                   about 50 seconds of traffic
    uv run simulator/run.py --normal 1000 --attacks 24 --rate 25
    uv run simulator/run.py --no-reports      leave it to you to say what was fraud
    uv run simulator/run.py --wait            then release the held payments that staff approve

Everything goes through the real POST /v1/decisions, so what you see is what the rules do. If the
answer is an extra check, POST /v1/check-results says how it ended. A customer whose phone was
stolen also stops their payments, with POST /v1/payment-stops. Victims say which payments were fraud
with POST /v1/reports, most of them only at the end.
"""

import argparse
import asyncio
import random
import re
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import httpx
from payment_system import (
    ENV_FILE,
    PORT,
    PaymentSystem,
    asker,
    listening,
    read_secret,
    read_setting,
    server_for,
)

# Customers that `python -m app.seed` creates, each with a device they have used for weeks, and
# past payments to their grocer, a friend and their landlord.
KNOWN_CUSTOMERS = 200
# The last ones make large purchases and nothing else. After such a purchase, a large payment is no
# longer unusual for them, so if anyone could make one, each run would hide more emptied accounts.
BUYERS = 10
# The ones before them are robbed by thieves who can't pass an extra check, and do nothing else.
# Their payments are then held for a day, which would look like mistakes in later runs.
TARGETS = 10


@dataclass
class Event:
    type: str
    customer: str
    device: str
    fields: dict[str, Any] = field(default_factory=dict)


@dataclass
class Story:
    """Events that happen in order."""

    events: list[Event]
    attack: str | None = None
    # Ordinary activity that looks a little like an attack.
    lookalike: str | None = None
    # How its extra checks end, in order: "passed", "failed" or "no_answer". The last one repeats.
    ends: tuple[str, ...] = ("passed",)
    # Each event is another try, so the rest aren't sent once one goes ahead.
    tries: bool = False
    # One for each event that was sent. A stop gets "stop" and no ID, because it isn't decided on,
    # and a report gets "report".
    outcomes: list[str] = field(default_factory=list)
    decision_ids: list[str] = field(default_factory=list)
    # Not if it was held or blocked, or if the extra check wasn't passed.
    went_ahead: list[bool] = field(default_factory=list)

    @property
    def caught(self) -> bool:
        """An attack is caught if its last event, the one that does the damage, doesn't go ahead."""
        return not self.went_ahead[-1]

    @property
    def disturbed(self) -> bool:
        """For ordinary activity, stopping any event is a mistake, unless trying again worked."""
        return not (self.went_ahead[-1] if self.tries else all(self.went_ahead))

    @property
    def done(self) -> bool:
        return self.tries and any(self.went_ahead)

    @property
    def next_check(self) -> str:
        return self.ends[min(len(self.checks), len(self.ends) - 1)]

    @property
    def checks(self) -> list[bool]:
        """For each extra check, whether the event went ahead after it."""
        sent = zip(self.outcomes, self.went_ahead, strict=True)
        return [went_ahead for outcome, went_ahead in sent if outcome == "challenge"]


def payment(customer: str, device: str, rupees: float, payee: str = "") -> Event:
    fields = {"amount_paise": round(rupees * 100), "payee_id": payee or f"payee_{random_id()}"}
    return Event("payment", customer, device, fields)


def login(customer: str, device: str, success: bool) -> Event:
    return Event("login", customer, device, {"success": success})


def promo(customer: str, device: str) -> Event:
    return Event("promo", customer, device, {"promo_code": "WELCOME50"})


def random_id() -> str:
    return uuid4().hex[:10]


def known(number: int) -> tuple[str, str]:
    return f"cust_{number:04}", f"dev_{number:04}"


def number_of(customer: str) -> int:
    return int(customer.removeprefix("cust_"))


def friend_of(customer: str) -> str:
    return f"friend_{number_of(customer):04}"


def rent(customer: str) -> int:
    """In rupees. Always their largest payment. Every fifth customer lives somewhere expensive."""
    number = number_of(customer)
    return 25_000 if number % 5 == 0 else 5_000 + number * 20


# --- Ordinary behaviour ---


def ordinary_event(rng: random.Random, customer: str, device: str) -> Story:
    kind = rng.choices(["payment", "rent", "login", "typo", "promo"], [68, 6, 18, 3, 5])[0]
    if kind == "payment":
        # Mostly small amounts, to someone they often pay. Now and then it's somebody new.
        who = rng.choices(["grocer", "friend", "somebody new"], [50, 35, 15])[0]
        payee = "" if who == "somebody new" else f"{who}_{number_of(customer):04}"
        amount = min(rng.lognormvariate(5.8, 1.1), 4_000) + 1
        return Story([payment(customer, device, amount, payee)])
    if kind == "rent":
        # A lot of money, but as much as always, to the same landlord, from their own device.
        landlord = f"landlord_{number_of(customer):04}"
        return Story([payment(customer, device, rent(customer), landlord)])
    if kind == "typo":
        return Story([login(customer, device, False), login(customer, device, True)])
    if kind == "promo":
        return Story([promo(customer, device)])
    return Story([login(customer, device, True)])


def new_customer(rng: random.Random) -> Story:
    customer, device = f"new_{random_id()}", f"dev_{random_id()}"
    return Story(
        [
            Event("signup", customer, device),
            promo(customer, device),
            payment(customer, device, rng.randint(50, 2_000)),
        ]
    )


def payments_in(rng: random.Random, payee: str, people: int, low: int, high: int) -> list[Event]:
    """Each payment is from a different person, on a device of their own."""
    return [
        payment(f"payer_{random_id()}", f"dev_{random_id()}", rng.randint(low, high), payee)
        for _ in range(people)
    ]


def rupees_in(events: list[Event]) -> float:
    return sum(event.fields["amount_paise"] for event in events) / 100


def busy_shop(rng: random.Random, customer: str, device: str) -> list[Event]:
    """Many people and plenty of money, like a mule, but a shop keeps most of what it takes."""
    shop, device = f"shop_{random_id()}", f"dev_{random_id()}"
    sales = payments_in(rng, shop, rng.randint(15, 20), 1_700, 2_500)
    return [*sales, payment(shop, device, rupees_in(sales) * rng.uniform(0.2, 0.38))]


def shared_bill(rng: random.Random, customer: str, device: str) -> list[Event]:
    """Friends pay one person, who passes all of it on, like a mule, but it isn't much money."""
    friend, device = f"friend_{random_id()}", f"dev_{random_id()}"
    shares = payments_in(rng, friend, rng.randint(5, 8), 500, 2_000)
    return [*shares, payment(friend, device, rupees_in(shares))]


def rent_deposit(rng: random.Random, customer: str, device: str) -> list[Event]:
    """Much more than usual, to someone new, just like an emptied account. No rule can tell."""
    landlord = f"landlord_{random_id()}"
    return [payment(customer, device, rent(customer) * rng.randint(2, 3), landlord)]


def large_purchase(rng: random.Random, customer: str, device: str) -> list[Event]:
    """They buy a friend's car, say. No rule can tell it from a theft, but an extra check might.

    If it doesn't work, they try the same again.
    """
    price = rng.randint(50_000, 150_000)
    return [payment(customer, device, price, friend_of(customer)) for _ in range(2)]


Behaviour = Callable[[random.Random, str, str], list[Event]]

LOOKALIKES: dict[str, Behaviour] = {
    "Busy shop": busy_shop,
    "Shared bill": shared_bill,
    "Rent deposit": rent_deposit,
    "Large purchase": large_purchase,
}
LOOKS_LIKE = {
    "Busy shop": "a mule",
    "Shared bill": "a mule",
    "Rent deposit": "an emptied account",
    "Large purchase": "a large theft",
}
# One of these for every 50 ordinary activities.
LOOKALIKE_EVERY = 50
# How the extra checks of large purchases end, in turn. Sometimes the code arrives too late.
BUYERS_CHECKS = (("passed",), ("passed",), ("passed",), ("no_answer", "passed"))


# --- Attacks, one for each kind of fraud the starter rules look for ---


def stolen_account(rng: random.Random, customer: str, device: str) -> list[Event]:
    thief = f"dev_{random_id()}"
    return [
        login(customer, thief, True),
        payment(customer, thief, rng.randint(20_000, 49_000)),
    ]


def password_guessing(rng: random.Random, customer: str, device: str) -> list[Event]:
    guesses = [login(customer, device, False) for _ in range(rng.randint(5, 8))]
    return [*guesses, login(customer, device, True), payment(customer, device, 4_999)]


def promo_farm(rng: random.Random, customer: str, device: str) -> list[Event]:
    shared = f"dev_{random_id()}"
    accounts = [f"farm_{random_id()}" for _ in range(rng.randint(5, 8))]
    return [
        event
        for account in accounts
        for event in (Event("signup", account, shared), promo(account, shared))
    ]


def rapid_payments(rng: random.Random, customer: str, device: str) -> list[Event]:
    return [payment(customer, device, 499) for _ in range(rng.randint(11, 14))]


def unusually_large(rng: random.Random, customer: str, device: str) -> list[Event]:
    """To somebody they have paid before, so it isn't held but only given an extra check.

    A thief who doesn't pass it tries smaller and smaller amounts.
    """
    amounts = ((50_000, 150_000), (30_000, 49_000), (10_000, 29_000), (1_000, 9_000))
    friend = friend_of(customer)
    return [payment(customer, device, rng.randint(low, high), friend) for low, high in amounts]


def mule_ring(rng: random.Random, customer: str, device: str) -> list[Event]:
    """Tricked people pay the mule, who sends nearly all of it on in two parts."""
    mule, phone = f"mule_{random_id()}", f"dev_{random_id()}"
    stolen = payments_in(rng, mule, rng.randint(5, 8), 5_000, 5_400)
    return [
        *stolen,
        # Each part is too small for the "New device, large amount" rule.
        *(payment(mule, phone, rupees_in(stolen) * 0.45) for _ in range(2)),
    ]


def emptied_account(rng: random.Random, customer: str, device: str) -> list[Event]:
    """A thief has the customer's own phone, and first tries whether a small payment works."""
    thief = f"thief_{random_id()}"
    return [
        login(customer, device, True),
        payment(customer, device, rng.randint(100, 999), thief),
        payment(customer, device, round(rent(customer) * rng.uniform(2, 4)), thief),
    ]


def several_accounts(rng: random.Random, customer: str, device: str) -> list[Event]:
    """A thief takes over one account after another, always from the same device.

    The victims are new customers and the payments too small for the other rules, so only the first
    victim's report gives the thief away.
    """
    phone, thief = f"dev_{random_id()}", f"thief_{random_id()}"
    victims = [f"victim_{random_id()}" for _ in range(rng.randint(4, 6))]
    first, *others = [
        [login(victim, phone, True), payment(victim, phone, rng.randint(12_000, 19_500), thief)]
        for victim in victims
    ]
    return [*first, Event("report", victims[0], phone), *(event for two in others for event in two)]


SEVERAL_ACCOUNTS = "Several stolen accounts"
ATTACKS: dict[str, Behaviour] = {
    "Stolen account": stolen_account,
    "Password guessing": password_guessing,
    "Promo farm": promo_farm,
    "Rapid payments": rapid_payments,
    "Unusually large payment": unusually_large,
    "Mule ring": mule_ring,
    "Emptied account": emptied_account,
    SEVERAL_ACCOUNTS: several_accounts,
}
# How a thief's extra checks end, in turn for each kind. Some have the customer's phone, or trick
# them into giving away the code.
THIEVES_CHECKS = (("failed",), ("passed",))
# In these, each event is another try.
TRIED_AGAIN = {"Unusually large payment", "Large purchase"}


# Not one of the attacks above, because no rule notices it. Only the customer can. That's because
# they are new, so there are no earlier payments to compare with.
STOLEN_PHONE = "Stolen phone"
# One of these for every 16 attacks.
STOLEN_PHONE_EVERY = 16


def stolen_phone(rng: random.Random) -> list[Event]:
    """The thief keeps each payment small, until the customer notices and stops them all.

    The customer is new each time. A stop never ends by itself, so it would get in the way of
    later runs if one of the known customers had it.
    """
    customer, phone, thief = f"victim_{random_id()}", f"dev_{random_id()}", f"thief_{random_id()}"

    def steal(low: int, high: int) -> list[Event]:
        # Under the "New device, large amount" rule's limit, and at most 9 payments in all.
        return [
            payment(customer, phone, rng.randint(12_000, 19_500), thief)
            for _ in range(rng.randint(low, high))
        ]

    before, after = steal(2, 4), steal(3, 5)
    return [login(customer, phone, True), *before, Event("stop", customer, phone), *after]


def plan(rng: random.Random, normal: int, attacks: int, reports: bool = True) -> list[Story]:
    """Attack each kind in turn, on customers who take no part in the ordinary traffic.

    Without reports, no victim says anything during the run either.
    """
    first_buyer = KNOWN_CUSTOMERS - BUYERS + 1
    first_target = first_buyer - TARGETS
    numbers = rng.sample(range(1, first_target), first_target - 1)
    targets = rng.sample(range(first_target, first_buyer), TARGETS)
    buyers = rng.sample(range(first_buyer, KNOWN_CUSTOMERS + 1), BUYERS)
    victims, others = numbers[:attacks], numbers[attacks:]
    kinds = list(ATTACKS)
    stories = []
    for index, victim in enumerate(victims):
        turn, which = divmod(index, len(kinds))
        kind, thief_ends = kinds[which], THIEVES_CHECKS[turn % len(THIEVES_CHECKS)]
        customer = known(victim)
        if kind == "Unusually large payment" and "passed" not in thief_ends:
            customer = known(targets.pop())
        events = ATTACKS[kind](rng, *customer)
        if not reports:
            events = [event for event in events if event.type != "report"]
        stories.append(Story(events, attack=kind, ends=thief_ends, tries=kind in TRIED_AGAIN))
    for _ in range(0, attacks, STOLEN_PHONE_EVERY):
        stories.append(Story(stolen_phone(rng), attack=STOLEN_PHONE))
    lookalikes = list(LOOKALIKES)
    for index in range(normal):
        # Take turns, so nobody makes many payments in a few minutes by chance.
        customer = known(others[index % len(others)])
        if index % LOOKALIKE_EVERY == 0:
            turn, which = divmod(index // LOOKALIKE_EVERY, len(lookalikes))
            name = lookalikes[which]
            ends: tuple[str, ...] = ("passed",)
            if name == "Large purchase":
                customer = known(buyers[turn % BUYERS])
                ends = BUYERS_CHECKS[turn % len(BUYERS_CHECKS)]
            events = LOOKALIKES[name](rng, *customer)
            stories.append(Story(events, lookalike=name, ends=ends, tries=name in TRIED_AGAIN))
            continue
        is_new = rng.random() < 0.03
        stories.append(new_customer(rng) if is_new else ordinary_event(rng, *customer))
    return stories


def shuffled(rng: random.Random, stories: list[Story]) -> Iterator[tuple[Story, Event]]:
    """Mix the stories together, keeping each one's own events in order."""
    turns = [story for story in stories for _ in story.events]
    rng.shuffle(turns)
    waiting = {id(story): iter(story.events) for story in stories}
    for story in turns:
        yield story, next(waiting[id(story)])


# --- Sending ---


class SimulatorError(Exception):
    pass


async def send(client: httpx.AsyncClient, api_key: str, event: Event) -> dict[str, Any]:
    if event.type == "stop":
        body = {"customer_id": event.customer}
        await post(client, "/v1/payment-stops", {"X-API-Key": api_key}, body)
        return {"outcome": "stop", "decision_id": "", "reasons": []}
    return await post(
        client,
        "/v1/decisions",
        {"X-API-Key": api_key, "Idempotency-Key": str(uuid4())},
        {
            "type": event.type,
            "customer_id": event.customer,
            "device_id": event.device,
            "occurred_at": datetime.now(UTC).isoformat(),
            **event.fields,
        },
    )


async def end_check(
    client: httpx.AsyncClient, api_key: str, event: Event, decision_id: str, result: str
) -> bool:
    """Do the extra check, as an app would, and return whether to go ahead."""
    if event.type != "payment":  # RiskShield only wants to know about payments.
        return result == "passed"
    body = {"decision_id": decision_id, "result": result}
    answer = await post(client, "/v1/check-results", {"X-API-Key": api_key}, body)
    go_ahead: bool = answer["go_ahead"]
    return go_ahead


async def post(
    client: httpx.AsyncClient, path: str, headers: dict[str, str], body: dict[str, Any]
) -> dict[str, Any]:
    request = client.build_request("POST", path, headers=headers, json=body)
    try:
        response = await client.send(request)
        while response.status_code == 429:  # over the rate limit
            await asyncio.sleep(int(response.headers["Retry-After"]))
            response = await client.send(request)
    except httpx.TransportError as error:
        raise SimulatorError(f"Can't reach the API at {client.base_url}. Is it running?") from error
    if response.status_code == 401:
        raise SimulatorError("The API key was refused. Run `uv run python -m app.seed` first.")
    if response.status_code != 200:
        raise SimulatorError(f"Unexpected answer {response.status_code}: {response.text}")
    result: dict[str, Any] = response.json()
    return result


async def simulate(
    client: httpx.AsyncClient,
    api_key: str,
    stories: list[Story],
    rng: random.Random,
    *,
    rate: float | None = None,
    show: Callable[[str], None] = print,
) -> list[Story]:
    """Send every event and note the outcomes in its story."""
    for story, event in shuffled(rng, stories):
        if story.done:
            continue
        if event.type == "report":
            # About the payment that the story has just sent.
            await say(client, api_key, story.decision_ids[-1], "fraud")
            result: dict[str, Any] = {"outcome": "report", "decision_id": "", "reasons": []}
        else:
            result = await send(client, api_key, event)
        outcome, decision_id, check = result["outcome"], result["decision_id"], None
        went_ahead = outcome not in STOPPED
        if outcome == "challenge":
            check = story.next_check
            went_ahead = await end_check(client, api_key, event, decision_id, check)
        story.outcomes.append(outcome)
        story.decision_ids.append(decision_id)
        story.went_ahead.append(went_ahead)
        show(describe(event, result, check))
        if rate:
            await asyncio.sleep(1 / rate)
    return stories


# What customers tell RiskShield, besides paying.
SAYS = {
    "stop": "The customer stops all their payments",
    "report": "The customer reports their payment as fraud",
}


def describe(event: Event, result: dict[str, Any], check: str | None = None) -> str:
    if event.type in SAYS:
        return f"{'':<19}{event.customer:<17}{'':>13}  {SAYS[event.type]}"
    amount = rupees(event.fields["amount_paise"]) if event.type == "payment" else ""
    reasons = ", ".join(reason["rule"] for reason in result["reasons"])
    if check:
        reasons += f". Extra check: {check.replace('_', ' ')}"
    line = f"{result['outcome']:<10}{event.type:<9}{event.customer:<17}{amount:>13}  {reasons}"
    return line.rstrip()


def rupees(paise: int) -> str:
    """Written as on the dashboard, such as ₹1,00,000 or ₹99.50."""
    whole, rest = divmod(paise, 100)
    grouped = re.sub(r"(\d)(?=(\d\d)+\d$)", r"\1,", str(whole))
    return f"₹{grouped}.{rest:02}" if rest else f"₹{grouped}"


def summary(stories: list[Story]) -> str:
    sent = [story for story in stories if story.outcomes]
    ordinary = [story for story in sent if story.attack is None]
    lines = ["", f"{'Attack':<26}{'Tried':>6}{'Caught':>8}"]
    for kind in ATTACKS:
        tried = [story for story in sent if story.attack == kind]
        caught = sum(story.caught for story in tried)
        lines.append(f"{kind:<26}{len(tried):>6}{caught:>8}")
    if thefts := payments([story for story in sent if story.attack == STOLEN_PHONE]):
        blocked = [paid for paid in thefts if not paid.went_ahead]
        passed = [paid for paid in thefts if paid.went_ahead]
        lines += [
            "",
            "Payments from a new customer's stolen phone, which no rule notices:",
            f"  Got through before the customer stopped them  {total_text(passed)}",
            f"  Blocked after that                            {total_text(blocked)}",
        ]
    if several := [story for story in sent if story.attack == SEVERAL_ACCOUNTS]:
        lines += [
            "",
            "Each of these devices was used for several stolen accounts. An extra check doesn't",
            "stop a thief who passes it. To block a device, mark it as used for fraud on its page:",
            *(f"  {story.events[0].device}  {got_through(story)}" for story in several),
        ]
    stopped = sum(story.disturbed for story in ordinary)
    lines += ["", f"Ordinary activity stopped by mistake: {stopped} of {len(ordinary)}"]
    for name in LOOKALIKES:
        alike = [story for story in ordinary if story.lookalike == name]
        stopped = sum(story.disturbed for story in alike)
        lines.append(f"  {f'{name}, looks like {LOOKS_LIKE[name]}':<46}{stopped} of {len(alike)}")
    if any(story.lookalike == "Rent deposit" and story.disturbed for story in ordinary):
        lines += [
            "Rent deposits are held until staff approve them. How many there are is made up, so",
            "this doesn't say how often it would happen to real customers.",
        ]
    if any(story.checks for story in sent):
        lines += ["", f"{'Extra checks':<26}{'Asked':>6}{'Passed':>8}"]
        thieves = [story for story in sent if story.attack]
        for who, theirs in (("Thieves", thieves), ("Honest customers", ordinary)):
            checks = [passed for story in theirs for passed in story.checks]
            lines.append(f"{who:<26}{len(checks):>6}{sum(checks):>8}")
        lines.append("How many pass is made up, so this doesn't say how well extra checks work.")
    emptied = [story for story in sent if story.attack == "Emptied account"]
    if any(len(story.outcomes) == len(story.events) and not story.caught for story in emptied):
        lines += ["", NO_HISTORY]
    return "\n".join(lines)


NO_HISTORY = """An emptied account got through. That happens if a customer has no past payments to
compare with, or once paid a lot more. To add past payments:
cd backend && uv run python -m app.seed"""


# --- Saying what was fraud, and what the Results page should make of it ---

STOPPED = {"hold", "block"}


@dataclass
class Payment:
    decision_id: str
    amount_paise: int
    outcome: str
    # Known here because the simulator made it up. RiskShield has to be told.
    fraud: bool
    went_ahead: bool
    # Sent after the customer had stopped their payments.
    after_stop: bool = False
    customer: str = ""


def payments(stories: list[Story]) -> list[Payment]:
    """Every payment that was sent."""
    found = []
    for story in stories:
        fraud, after_stop = story.attack is not None, False
        # There are more events than answers if the run was stopped early, or if a try worked.
        answers = zip(
            story.events, story.outcomes, story.decision_ids, story.went_ahead, strict=False
        )
        for event, outcome, decision_id, went_ahead in answers:
            if event.type == "stop":
                after_stop = True
            elif event.type == "payment":
                amount = event.fields["amount_paise"]
                found.append(
                    Payment(
                        decision_id,
                        amount,
                        outcome,
                        fraud,
                        went_ahead,
                        after_stop,
                        event.customer,
                    )
                )
    return found


def got_through(story: Story) -> str:
    paid = payments([story])
    through = [one for one in paid if one.went_ahead]
    return f"{total_text(through)} got through, of {len(paid)}"


def total_text(paid: list[Payment]) -> str:
    amount = rupees(sum(one.amount_paise for one in paid))
    return f"{len(paid)} payment{'' if len(paid) == 1 else 's'}, {amount}"


async def report(client: httpx.AsyncClient, api_key: str, stories: list[Story]) -> None:
    """Report fraud, and genuine payments that were stopped, by mistake or by their extra check.

    Nobody reports a genuine payment that went through, so neither does this.
    """
    for paid in payments(stories):
        if paid.fraud or not paid.went_ahead:
            verdict = "fraud" if paid.fraud else "genuine"
            await say(client, api_key, paid.decision_id, verdict)


async def say(client: httpx.AsyncClient, api_key: str, decision_id: str, verdict: str) -> None:
    body = {"decision_id": decision_id, "verdict": verdict}
    await post(client, "/v1/reports", {"X-API-Key": api_key}, body)


FAILED_CHECK = "Failed or didn't answer the extra check"


def expected(stories: list[Story]) -> dict[str, list[Payment]]:
    """What a run that was reported adds to each line of the Results page."""
    sent = payments(stories)
    # The customer blocked the rest, not the rules, so Results keeps them apart.
    judged = [paid for paid in sent if not paid.after_stop]
    fraud = [paid for paid in judged if paid.fraud]
    genuine = [paid for paid in judged if not paid.fraud]
    checked = [paid for paid in fraud if paid.outcome == "challenge"]
    return {
        "Held or blocked": [paid for paid in fraud if paid.outcome in STOPPED],
        FAILED_CHECK: [paid for paid in checked if not paid.went_ahead],
        "Allowed": [paid for paid in fraud if paid.outcome == "allow"],
        "Passed the extra check": [paid for paid in checked if paid.went_ahead],
        "All fraud": fraud,
        "Genuine payments": genuine,
        "Genuine payments stopped": [paid for paid in genuine if not paid.went_ahead],
        "Stopped by the customer": [paid for paid in sent if paid.after_stop],
    }


def expected_text(stories: list[Story]) -> str:
    lines = expected(stories)

    def amount(paid: list[Payment]) -> int:
        return sum(one.amount_paise for one in paid)

    text = ["", f"{'This run adds to Results':<40}{'Payments':>10}{'Amount':>16}"]
    text += [f"{name:<40}{len(paid):>10}{rupees(amount(paid)):>16}" for name, paid in lines.items()]
    fraud, stopped = lines["All fraud"], lines["Held or blocked"] + lines[FAILED_CHECK]
    if not fraud:
        return "\n".join(text)
    by_count, by_amount = len(stopped) / len(fraud), amount(stopped) / amount(fraud)
    text += [
        "",
        f"Fraud stopped in this run: {by_count:.1%} of payments, {by_amount:.1%} of the money.",
        "That's lower than the attacks caught above. Rapid payments and mule rings get several",
        "payments through before a rule stops them, and a device used for several stolen accounts",
        "is noticed only after the first report. Promo farms make no payments, so they aren't in",
        "Results. No rule notices a new customer's stolen phone, and what the customer stopped is",
        "kept apart, because no rule stopped it.",
    ]
    return "\n".join(text)


NOT_REPORTED = """
The fraud in this run wasn't reported, so Results counts what got through as genuine, and no rule
noticed the devices that were used for several stolen accounts."""


# --- Waiting for staff ---

# How often to ask about each held payment, in seconds. Messages save most of the asking.
ASK_EVERY = 10
ASK_EVERY_WITH_MESSAGES = 60


def wait_for_staff(
    stories: list[Story], ask: Callable[[str], dict[str, Any]], secret: str, port: int = PORT
) -> None:
    """Keep the money of held payments, and release what staff approve."""
    held = [paid for paid in payments(stories) if paid.outcome == "hold"]
    names = {paid.decision_id: f"{rupees(paid.amount_paise)} from {paid.customer}" for paid in held}
    system = PaymentSystem(secret, ask, names)
    print(f"\nHeld until staff decide: {total_text(held)}.")
    if not held:
        return
    print("Approve or reject them under Cases. Press Ctrl+C to stop waiting.")
    server = None
    if secret:
        try:
            server = server_for(system, port)
        except OSError:
            print(f"Something else uses port {port}, so this can't hear messages.")
    try:
        if server:
            print(f"Listening for messages at http://127.0.0.1:{server.server_port}")
            with listening(server):
                system.wait_for_staff(ASK_EVERY_WITH_MESSAGES)
        else:
            system.wait_for_staff(ASK_EVERY)
    finally:
        # Also after Ctrl+C.
        sent = [paid for paid in held if paid.decision_id in system.paid]
        waiting = [paid for paid in held if paid.decision_id in system.waiting]
        stays = [paid for paid in held if paid not in sent + waiting]
        print(f"\nReleased: {total_text(sent)}. Not sent: {total_text(stays)}.")
        if waiting:
            print(f"Still waiting: {total_text(waiting)}.")


def read_api_key() -> str:
    if key := read_setting("SEED_API_KEY"):
        return key
    raise SimulatorError(f"SEED_API_KEY is missing. Add it to {ENV_FILE}.")


async def run(args: argparse.Namespace) -> list[Story]:
    rng = random.Random(args.seed)  # noqa: S311  # made-up traffic, not a secret
    stories = plan(rng, args.normal, args.attacks, reports=args.reports)
    api_key, reported = read_api_key(), False
    async with httpx.AsyncClient(base_url=args.url, timeout=10) as client:
        try:
            await simulate(client, api_key, stories, rng, rate=args.rate)
            if args.reports:
                await report(client, api_key, stories)
                reported = True
        finally:
            # Also after Ctrl+C, for the stories that got far enough.
            if any(story.outcomes for story in stories):
                print(summary(stories))
                print(expected_text(stories) if reported else NOT_REPORTED)
    return stories


def whole_number(low: int, high: int) -> Callable[[str], int]:
    def parse(text: str) -> int:
        value = int(text)
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(f"must be from {low} to {high}")
        return value

    return parse


def main() -> None:
    parser = argparse.ArgumentParser(description="Send made-up events to RiskShield.")
    parser.add_argument(
        "--normal", type=whole_number(0, 100_000), default=200, help="ordinary activities"
    )
    parser.add_argument(
        "--attacks", type=whole_number(0, KNOWN_CUSTOMERS // 2), default=16, help="fraud attacks"
    )
    parser.add_argument(
        "--rate", type=whole_number(1, 1000), default=10, help="events per second, at most"
    )
    parser.add_argument("--seed", type=int, help="repeat the same mix of events")
    parser.add_argument(
        "--no-reports",
        dest="reports",
        action="store_false",
        help="don't say which payments were fraud, so you can judge them yourself",
    )
    parser.add_argument(
        "--wait",
        action="store_true",
        help="at the end, wait for staff and release the held payments that they approve",
    )
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    try:
        stories = asyncio.run(run(args))
        if args.wait:
            wait_for_staff(stories, asker(args.url, read_api_key()), read_secret())
    except SimulatorError as error:
        sys.exit(str(error))
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
