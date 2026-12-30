"""Sends the made-up payments through the real decisions, and notes what there is to learn."""

import asyncio
import json
import random
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import httpx
from pydantic import SecretStr
from run import Story, report, simulate
from sqlalchemy import insert, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from alembic import command
from app.core.config import Settings
from app.core.migrations import alembic_config
from app.main import create_app
from app.models import Customer, CustomerDevice, Decision, Device, Event
from app.models.enums import EventType, PaymentVerdict
from app.rules.counters import COUNTING_SINCE_KEY
from app.rules.fields import Number
from app.seed import PastPayment, add_past_payments, seed_api_key, seed_rules
from app.services.verdicts import LATEST_VERDICTS, truth
from tests.databases import recreate_database
from training.traffic import World

KEY = "training-key-training-key-training-key"
# Each sends its own share of the stories, one event after another.
SENDERS = 10


@dataclass(frozen=True)
class Payment:
    facts: dict[str, Number]
    fraud: bool
    # The kind of theft or honest behaviour, to see which ones the model gets right.
    kind: str
    # Payments of one story belong together, and share no customer with those of any other.
    story: int
    amount_paise: int
    # What the rules did.
    outcome: str
    went_ahead: bool


def own_settings(name: str = "riskshield_test_training", redis_number: int = 11) -> Settings:
    """The same servers as development, but a separate database and Redis database number."""
    base = Settings()
    return base.model_copy(
        update={
            "postgres_db": name,
            "redis_url": f"{base.redis_url.rsplit('/', 1)[0]}/{redis_number}",
            "decisions_per_second": 1_000_000,  # no limit
        }
    )


def collect(settings: Settings, world: World, stories: list[Story]) -> list[Payment]:
    recreate_database(settings)
    command.upgrade(alembic_config(settings), "head")
    return asyncio.run(_collect(settings, world, stories))


async def _collect(settings: Settings, world: World, stories: list[Story]) -> list[Payment]:
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        await app.state.redis.flushdb()
        await app.state.redis.set(COUNTING_SINCE_KEY, 0)  # as if running for a long time
        await _add_people(app.state.engine, world)

        async def send(number: int) -> None:
            share = stories[number::SENDERS]
            rng = random.Random(number)  # noqa: S311  # made-up traffic, not a secret
            await simulate(client, KEY, share, rng, show=lambda line: None)
            await report(client, KEY, share)

        transport = httpx.ASGITransport(app)
        async with httpx.AsyncClient(transport=transport, base_url="http://training") as client:
            await asyncio.gather(*(send(number) for number in range(SENDERS)))
        return await _read(app.state.engine, stories)


async def _add_people(engine: AsyncEngine, world: World) -> None:
    now = datetime.now(UTC)
    async with AsyncSession(engine) as session, session.begin():
        await seed_rules(session)
        await seed_api_key(session, SecretStr(KEY))
        customers = await session.execute(
            insert(Customer).returning(Customer.external_ref, Customer.id),
            [{"external_ref": person.customer} for person in world.people],
        )
        customer_ids: dict[str, UUID] = {ref: id for ref, id in customers}
        devices = await session.execute(
            insert(Device).returning(Device.external_ref, Device.id),
            [{"external_ref": person.device} for person in world.people],
        )
        device_ids: dict[str, UUID] = {ref: id for ref, id in devices}
        await session.execute(
            insert(CustomerDevice),
            [
                {
                    "customer_id": customer_ids[person.customer],
                    "device_id": device_ids[person.device],
                    "first_seen_at": now - timedelta(days=person.device_days),
                    "last_seen_at": now - timedelta(days=min(person.device_days, 2)),
                }
                for person in world.people
            ],
        )
        # All from the phone they have now, even if it is newer. Nothing looks at that.
        await add_past_payments(
            session,
            [
                PastPayment(
                    customer_ids[past.payer.customer],
                    device_ids[past.payer.device],
                    past.payer.customer,
                    past.payee,
                    max(round(past.rupees * 100), 1),
                    now - timedelta(days=past.days_ago),
                )
                for past in world.past
            ],
        )
    async with engine.connect() as connection:
        # PostgreSQL does this by itself on a running system.
        connection = await connection.execution_options(isolation_level="AUTOCOMMIT")
        await connection.execute(text("VACUUM ANALYZE"))


async def _read(engine: AsyncEngine, stories: list[Story]) -> list[Payment]:
    """What RiskShield saved about each payment, in the order of the stories."""
    async with AsyncSession(engine) as session:
        rows = await session.execute(
            select(Decision.id, Decision.facts, Event.amount_paise, truth())
            .join(Event, Event.id == Decision.event_id)
            .outerjoin(LATEST_VERDICTS, LATEST_VERDICTS.c.decision_id == Decision.id)
            .where(Event.type == EventType.PAYMENT, Decision.latency_ms.is_not(None))
        )
        saved = {str(id): (facts, amount or 0, verdict) for id, facts, amount, verdict in rows}
    payments = []
    for number, story in enumerate(stories):
        for decision_id, outcome, went_ahead in zip(
            story.decision_ids, story.outcomes, story.went_ahead, strict=True
        ):
            if decision_id not in saved:
                continue  # a login, say
            facts, amount, verdict = saved[decision_id]
            fraud = verdict == PaymentVerdict.FRAUD
            if fraud != (story.attack is not None):
                raise RuntimeError(f"A payment of {story.attack or story.lookalike} is {verdict}")
            payments.append(
                Payment(
                    facts=facts,
                    fraud=fraud,
                    kind=story.attack or story.lookalike or "",
                    story=number,
                    amount_paise=amount,
                    outcome=outcome,
                    went_ahead=went_ahead,
                )
            )
    return payments


def save(payments: Iterable[Payment], path: Path) -> None:
    path.write_text("".join(json.dumps(asdict(payment)) + "\n" for payment in payments))


def load(path: Path) -> list[Payment]:
    return [Payment(**json.loads(line)) for line in path.read_text().splitlines()]
