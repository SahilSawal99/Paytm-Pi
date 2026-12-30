"""Made-up customers and payments to learn from, more varied than the simulator's.

The simulator's password thieves always take ₹4,999, so a model would only learn that number. Here
the amounts and numbers of payments overlap with those of honest customers, who sometimes look
suspicious themselves. How often anything happens is made up.
"""

import math
import random
from collections.abc import Callable
from dataclasses import dataclass, field

from run import Event, Story, login, payment, promo, random_id, rupees_in


@dataclass
class Person:
    """Someone who was a customer before today."""

    customer: str
    device: str
    device_days: float
    # Rupees. Half of their ordinary payments are smaller than this.
    typical: float
    # Rupees. The most they have paid, if they have paid anyone.
    largest: float
    # Whom they have paid before.
    payees: list[str]


@dataclass(frozen=True)
class Past:
    """A payment from before RiskShield was there. It shapes the facts, but isn't learned from."""

    payer: Person
    payee: str
    rupees: float
    days_ago: float


@dataclass
class World:
    rng: random.Random
    people: list[Person] = field(default_factory=list)
    past: list[Past] = field(default_factory=list)

    def between(self, low: float, high: float) -> float:
        """Small amounts are as likely as large ones, as in "between 1,000 and 10,000"."""
        return math.exp(self.rng.uniform(math.log(low), math.log(high)))

    def around(self, middle: float, spread: float, most: float) -> float:
        return min(max(self.rng.lognormvariate(math.log(middle), spread), 1), most)

    def chance(self, share: float) -> bool:
        return self.rng.random() < share

    def person(self) -> Person:
        """Each is used in one story only, so nobody is both learned from and tested on."""
        rng = self.rng
        typical = self.around(300, 0.7, 5_000)
        rent = min(typical * rng.uniform(8, 40), 80_000) if self.chance(0.6) else 0
        # A few have hardly paid anyone, so there is little to compare with.
        count = rng.choices([0, rng.randint(1, 4), rng.randint(5, 40)], [8, 12, 80])[0]
        payees = [f"payee_{random_id()}" for _ in range(rng.randint(2, 8))] if count else []
        person = Person(
            f"person_{random_id()}",
            f"dev_{random_id()}",
            # Some got a new phone in the last few days.
            rng.uniform(0.1, 4) if self.chance(0.08) else self.between(4, 1_500),
            typical,
            0,
            payees,
        )
        for index in range(count):
            is_rent = rent and index % 8 == 2
            amount = rent if is_rent else self.around(typical, 0.9, typical * 25)
            payee = payees[0] if is_rent else rng.choice(payees)
            # Some of them earlier today.
            days = rng.uniform(0.05, 0.9) if self.chance(0.05) else rng.uniform(1.1, 85)
            self.past.append(Past(person, payee, amount, days))
            person.largest = max(person.largest, amount)
        self.people.append(person)
        return person

    def usual_payment(self, person: Person, device: str = "") -> Event:
        payee = self.rng.choice(person.payees) if person.payees and self.chance(0.8) else ""
        amount = self.around(person.typical, 0.9, person.typical * 25)
        return payment(person.customer, device or person.device, amount, payee)

    def anyone(self) -> tuple[str, str]:
        """Somebody who pays an account, with their device. Often a customer already."""
        if self.chance(0.6):
            person = self.person()
            return person.customer, person.device
        return f"new_{random_id()}", f"dev_{random_id()}"

    def paid_by(self, people: int, payee: str, low: float, high: float) -> list[Event]:
        return [payment(*self.anyone(), self.between(low, high), payee) for _ in range(people)]

    def paid_earlier(self, people: int, payee: str, low: float, high: float) -> float:
        """The same, but earlier today. Returns how much it was."""
        amounts = [self.between(low, high) for _ in range(people)]
        for amount in amounts:
            self.past.append(Past(self.person(), payee, amount, self.rng.uniform(0.02, 0.9)))
        return sum(amounts)

    def split(self, amount: float, parts: int) -> list[float]:
        shares = [self.rng.uniform(0.5, 1.5) for _ in range(parts)]
        return [max(amount * share / sum(shares), 1) for share in shares]


# --- Honest customers ---


def ordinary_day(world: World) -> list[Event]:
    person = world.person()
    events = []
    if world.chance(0.3):
        typos = world.rng.choices([0, 1, 2], [85, 11, 4])[0]
        events += [login(person.customer, person.device, False) for _ in range(typos)]
        events.append(login(person.customer, person.device, True))
    count = world.rng.choices([1, 2, 3, 4, 5, 6, 8], [10, 15, 20, 20, 15, 12, 8])[0]
    events += [world.usual_payment(person) for _ in range(count)]
    if person.largest and world.chance(0.15):
        events.append(payment(person.customer, person.device, person.largest, person.payees[0]))
    return events


def new_customer(world: World) -> list[Event]:
    customer, device = f"new_{random_id()}", f"dev_{random_id()}"
    events = [Event("signup", customer, device)]
    if world.chance(0.5):
        events.append(promo(customer, device))
    # Some pay the same person several times.
    payee = f"payee_{random_id()}" if world.chance(0.4) else ""
    for _ in range(world.rng.randint(1, 6)):
        events.append(payment(customer, device, world.around(500, 1.3, 40_000), payee))
    return events


def new_phone(world: World) -> list[Event]:
    person, phone = world.person(), f"dev_{random_id()}"
    events = [login(person.customer, phone, True)]
    events += [world.usual_payment(person, phone) for _ in range(world.rng.randint(1, 4))]
    if person.largest and world.chance(0.3):
        events.append(payment(person.customer, phone, person.largest, person.payees[0]))
    return events


def forgotten_password(world: World) -> list[Event]:
    person = world.person()
    device = f"dev_{random_id()}" if world.chance(0.25) else person.device
    events = [login(person.customer, device, False) for _ in range(world.rng.randint(2, 7))]
    events.append(login(person.customer, device, True))
    return events + [world.usual_payment(person, device) for _ in range(world.rng.randint(1, 3))]


def busy_day(world: World) -> list[Event]:
    """Many small payments in a short time, at a market, say."""
    person = world.person()
    return [world.usual_payment(person) for _ in range(world.rng.randint(7, 14))]


def rent_deposit(world: World) -> list[Event]:
    person, landlord = world.person(), f"landlord_{random_id()}"
    amount = max(person.largest, person.typical * 8) * world.rng.uniform(1, 3.5)
    events = [payment(person.customer, person.device, amount, landlord)]
    if world.chance(0.3):  # Careful people first try whether a small payment arrives.
        events.insert(0, payment(person.customer, person.device, world.between(1, 100), landlord))
    return events


def large_purchase(world: World) -> list[Event]:
    person = world.person()
    known = person.payees and world.chance(0.5)
    seller = world.rng.choice(person.payees) if known else f"seller_{random_id()}"
    price = world.between(15_000, 200_000)
    return [payment(person.customer, person.device, price, seller) for _ in range(2)]


def shop(world: World) -> list[Event]:
    """Many people and plenty of money, but it keeps much of what it takes."""
    owner = world.person()
    low = world.between(50, 1_500)
    earlier = world.paid_earlier(world.rng.randint(3, 25), owner.customer, low, low * 4)
    sales = world.paid_by(world.rng.randint(2, 8), owner.customer, low, low * 4)
    costs = (earlier + rupees_in(sales)) * world.rng.uniform(0.1, 0.8)
    parts = world.split(costs, world.rng.randint(1, 4))
    return [*sales, *(payment(owner.customer, owner.device, part) for part in parts)]


def shared_bill(world: World) -> list[Event]:
    """Friends pay one person, who passes it on."""
    friend = world.person()
    low = world.between(100, 3_000)
    shares = world.paid_by(world.rng.randint(3, 10), friend.customer, low, low * 2)
    bill = rupees_in(shares) * world.rng.uniform(0.9, 1.2)
    return [*shares, payment(friend.customer, friend.device, bill)]


# --- Thieves ---


def stolen_account(world: World) -> list[Event]:
    """The thief uses a phone of their own."""
    person, phone = world.person(), f"dev_{random_id()}"
    events = [login(person.customer, phone, True)]
    for _ in range(world.rng.randint(1, 3)):
        events.append(payment(person.customer, phone, world.between(2_000, 90_000)))
    return events


def password_guessing(world: World) -> list[Event]:
    person = world.person()
    device = f"dev_{random_id()}" if world.chance(0.6) else person.device
    events = [login(person.customer, device, False) for _ in range(world.rng.randint(3, 12))]
    events.append(login(person.customer, device, True))
    for _ in range(world.rng.randint(1, 2)):
        events.append(payment(person.customer, device, world.between(1_000, 40_000)))
    return events


def rapid_payments(world: World) -> list[Event]:
    person, base = world.person(), world.between(100, 3_000)
    payee = f"thief_{random_id()}" if world.chance(0.7) else ""
    return [
        payment(person.customer, person.device, base * world.rng.uniform(0.9, 1.1), payee)
        for _ in range(world.rng.randint(5, 20))
    ]


def unusually_large(world: World) -> list[Event]:
    """To somebody they have paid before. A thief who is asked for a check tries less and less."""
    person = world.person()
    payee = world.rng.choice(person.payees) if person.payees else ""
    amount = world.between(15_000, 200_000)
    amounts = [amount * share for share in (1, 0.6, 0.3, 0.1)]
    return [payment(person.customer, person.device, amount, payee) for amount in amounts]


def mule_ring(world: World) -> list[Event]:
    """Tricked people pay the mule, who sends most of it on."""
    mule = world.person()
    low = world.between(1_000, 12_000)
    earlier = 0.0
    if world.chance(0.5):
        earlier = world.paid_earlier(world.rng.randint(1, 5), mule.customer, low, low * 2)
    stolen = world.paid_by(world.rng.randint(3, 8), mule.customer, low, low * 2)
    passed_on = (earlier + rupees_in(stolen)) * world.rng.uniform(0.6, 1)
    parts = world.split(passed_on, world.rng.randint(1, 4))
    return [*stolen, *(payment(mule.customer, mule.device, part) for part in parts)]


def emptied_account(world: World) -> list[Event]:
    """The thief has the customer's own phone, and may first try a small payment."""
    person, thief = world.person(), f"thief_{random_id()}"
    amount = max(person.largest, person.typical * 8) * world.rng.uniform(1, 5)
    parts = world.split(amount, world.rng.randint(1, 3))
    if world.chance(0.5):
        parts.insert(0, world.between(1, 1_000))
    return [payment(person.customer, person.device, part, thief) for part in parts]


def stolen_phone(world: World) -> list[Event]:
    """Of a new customer, so there is nothing to compare with. No starter rule notices it."""
    customer, phone, thief = f"new_{random_id()}", f"dev_{random_id()}", f"thief_{random_id()}"
    amount = world.between(1_000, 19_500)
    return [
        payment(customer, phone, min(amount * world.rng.uniform(0.7, 1.3), 19_900), thief)
        for _ in range(world.rng.randint(2, 7))
    ]


Behaviour = Callable[[World], list[Event]]

# How many of each. About one payment in six is fraud, far more than in real life, because there
# has to be enough of every kind to learn from.
HONEST: dict[str, tuple[Behaviour, int]] = {
    "Ordinary day": (ordinary_day, 3_000),
    "New customer": (new_customer, 400),
    "New phone": (new_phone, 200),
    "Forgotten password": (forgotten_password, 150),
    "Many small payments": (busy_day, 100),
    "Rent deposit": (rent_deposit, 100),
    "Large purchase": (large_purchase, 100),
    "Shop": (shop, 60),
    "Shared bill": (shared_bill, 60),
}
THEFTS: dict[str, tuple[Behaviour, int]] = {
    "Stolen account": (stolen_account, 150),
    "Password guessing": (password_guessing, 150),
    "Rapid payments": (rapid_payments, 80),
    "Unusually large payment": (unusually_large, 150),
    "Mule ring": (mule_ring, 80),
    "Emptied account": (emptied_account, 150),
    "Stolen phone": (stolen_phone, 120),
}
# In these, each payment is another try, so the rest aren't sent once one goes ahead.
TRIED_AGAIN = {"Unusually large payment", "Large purchase"}
# Half of the thieves pass their extra checks, and one in ten honest customers is late at first.
THIEVES_CHECKS = (("failed",), ("passed",))
HONEST_CHECKS = (*[("passed",)] * 9, ("no_answer", "passed"))


def plan(rng: random.Random, scale: float = 1) -> tuple[World, list[Story]]:
    """Everyone and everything they do. A scale of 0.1 makes a tenth of it."""
    world, stories = World(rng), []
    for kinds, checks in ((HONEST, HONEST_CHECKS), (THEFTS, THIEVES_CHECKS)):
        for name, (behaviour, count) in kinds.items():
            for index in range(max(round(count * scale), 1)):
                story = Story(
                    behaviour(world), ends=checks[index % len(checks)], tries=name in TRIED_AGAIN
                )
                if kinds is THEFTS:
                    story.attack = name
                else:
                    story.lookalike = name
                stories.append(story)
    return world, stories
