# /// script
# requires-python = ">=3.13"
# dependencies = ["httpx>=0.28"]
# ///
"""Send made-up events to RiskShield: ordinary customers, with fraud attacks mixed in.

    uv run simulator/run.py                   about 30 seconds of traffic
    uv run simulator/run.py --normal 1000 --attacks 20 --rate 25

Everything goes through the real POST /v1/decisions, so what you see is what the rules do.
"""

import argparse
import asyncio
import os
import random
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx

# Customers that `python -m app.seed` creates, each with a device they have used for weeks.
KNOWN_CUSTOMERS = 200

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


@dataclass
class Event:
    type: str
    customer: str
    device: str
    fields: dict[str, Any] = field(default_factory=dict)


@dataclass
class Story:
    """Events that happen in order. An attack is caught if its last event isn't allowed."""

    events: list[Event]
    attack: str | None = None
    last_outcome: str = ""


def payment(customer: str, device: str, rupees: float) -> Event:
    fields = {"amount_paise": round(rupees * 100), "payee_id": f"payee_{random_id()}"}
    return Event("payment", customer, device, fields)


def login(customer: str, device: str, success: bool) -> Event:
    return Event("login", customer, device, {"success": success})


def promo(customer: str, device: str) -> Event:
    return Event("promo", customer, device, {"promo_code": "WELCOME50"})


def random_id() -> str:
    return uuid4().hex[:10]


def known(number: int) -> tuple[str, str]:
    return f"cust_{number:04}", f"dev_{number:04}"


# --- Ordinary behaviour ---


def ordinary_event(rng: random.Random, customer: str, device: str) -> Story:
    kind = rng.choices(["payment", "large", "login", "typo", "promo"], [70, 4, 18, 3, 5])[0]
    if kind == "payment":
        # Mostly small amounts, with a few up to ₹15,000.
        return Story([payment(customer, device, min(rng.lognormvariate(5.8, 1.1), 15_000) + 1)])
    if kind == "large":
        # Fine from a device the customer has used for weeks.
        return Story([payment(customer, device, rng.randint(20_000, 45_000))])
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


# --- Attacks, one for each starter rule ---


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
    return [payment(customer, device, rng.randint(50_000, 150_000))]


ATTACKS: dict[str, Callable[[random.Random, str, str], list[Event]]] = {
    "Stolen account": stolen_account,
    "Password guessing": password_guessing,
    "Promo farm": promo_farm,
    "Rapid payments": rapid_payments,
    "Unusually large payment": unusually_large,
}


def plan(rng: random.Random, normal: int, attacks: int) -> list[Story]:
    """Attack each kind in turn, on customers who take no part in the ordinary traffic."""
    numbers = rng.sample(range(1, KNOWN_CUSTOMERS + 1), KNOWN_CUSTOMERS)
    victims, others = numbers[:attacks], numbers[attacks:]
    kinds = list(ATTACKS)
    stories = [
        Story(ATTACKS[kind](rng, *known(victim)), attack=kind)
        for index, victim in enumerate(victims)
        for kind in [kinds[index % len(kinds)]]
    ]
    for index in range(normal):
        # Take turns, so nobody makes many payments in a few minutes by chance.
        customer = known(others[index % len(others)])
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
    try:
        response = await client.post(
            "/v1/decisions",
            headers={"X-API-Key": api_key, "Idempotency-Key": str(uuid4())},
            json={
                "type": event.type,
                "customer_id": event.customer,
                "device_id": event.device,
                "occurred_at": datetime.now(UTC).isoformat(),
                **event.fields,
            },
        )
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
    """Send every event and note each story's final outcome."""
    for story, event in shuffled(rng, stories):
        result = await send(client, api_key, event)
        story.last_outcome = result["outcome"]
        show(describe(event, result))
        if rate:
            await asyncio.sleep(1 / rate)
    return stories


def describe(event: Event, result: dict[str, Any]) -> str:
    rupees = f"₹{event.fields['amount_paise'] / 100:,.2f}" if event.type == "payment" else ""
    reasons = ", ".join(reason["rule"] for reason in result["reasons"])
    line = f"{result['outcome']:<10}{event.type:<9}{event.customer:<17}{rupees:>13}  {reasons}"
    return line.rstrip()


def summary(stories: list[Story]) -> str:
    sent = [story for story in stories if story.last_outcome]
    ordinary = [story for story in sent if story.attack is None]
    stopped = sum(story.last_outcome != "allow" for story in ordinary)
    lines = ["", f"{'Attack':<26}{'Tried':>6}{'Caught':>8}"]
    for kind in ATTACKS:
        tried = [story for story in sent if story.attack == kind]
        caught = sum(story.last_outcome != "allow" for story in tried)
        lines.append(f"{kind:<26}{len(tried):>6}{caught:>8}")
    lines += ["", f"Ordinary activity stopped by mistake: {stopped} of {len(ordinary)}"]
    return "\n".join(lines)


def read_api_key() -> str:
    if key := os.environ.get("SEED_API_KEY"):
        return key
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text().splitlines():
            name, _, value = line.partition("=")
            if name.strip() == "SEED_API_KEY" and value.strip():
                return value.strip()
    raise SimulatorError(f"SEED_API_KEY is missing. Add it to {ENV_FILE}.")


async def run(args: argparse.Namespace) -> None:
    rng = random.Random(args.seed)  # noqa: S311  # made-up traffic, not a secret
    stories = plan(rng, args.normal, args.attacks)
    async with httpx.AsyncClient(base_url=args.url, timeout=10) as client:
        try:
            await simulate(client, read_api_key(), stories, rng, rate=args.rate)
        finally:
            # Also after Ctrl+C, for the stories that got far enough.
            if any(story.last_outcome for story in stories):
                print(summary(stories))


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
        "--attacks", type=whole_number(0, KNOWN_CUSTOMERS // 2), default=10, help="fraud attacks"
    )
    parser.add_argument(
        "--rate", type=whole_number(1, 1000), default=10, help="events per second, at most"
    )
    parser.add_argument("--seed", type=int, help="repeat the same mix of events")
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    try:
        asyncio.run(run(parser.parse_args()))
    except SimulatorError as error:
        sys.exit(str(error))
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
