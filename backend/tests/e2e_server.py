"""The API for the browser tests, on a fresh database. Started by Playwright."""

import asyncio
import os
from datetime import UTC, datetime, timedelta

import uvicorn
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from alembic import command
from app.__main__ import KEEP_ALIVE_SECONDS
from app.core.config import SeedSettings, Settings
from app.core.database import create_engine
from app.core.migrations import alembic_config
from app.main import create_app
from app.models import ApiKey, Customer, Decision, Device, Event, Transfer
from app.seed import seed_all
from tests.databases import recreate_database


async def seed(settings: Settings) -> None:
    engine = create_engine(settings.database_url)
    async with AsyncSession(engine) as session, session.begin():
        await seed_all(session, SeedSettings())
        await add_history(session, "e2e_regular", "e2e_landlord", [4_000, 100, 250, 900, 60])
    await engine.dispose()


async def add_history(
    session: AsyncSession, customer_ref: str, payee: str, rupees: list[int]
) -> None:
    """Payments that were allowed, one a day until 10 days ago."""
    api_key_id = (await session.scalars(select(ApiKey.id))).one()
    customer = Customer(external_ref=customer_ref)
    device = Device(external_ref=f"dev_{customer_ref}")
    session.add_all([customer, device])
    await session.flush()
    for index, amount in enumerate(rupees):
        at = datetime.now(UTC) - timedelta(days=10 + index)
        event = Event(
            api_key_id=api_key_id,
            idempotency_key=f"{customer_ref} {index}",
            request_hash="0" * 64,
            type="payment",
            customer_id=customer.id,
            device_id=device.id,
            amount_paise=amount * 100,
            payee_ref=payee,
            occurred_at=at,
            received_at=at,
        )
        session.add(event)
        await session.flush()
        decision = Decision(
            event_id=event.id, outcome="allow", reasons=[], facts={}, latency_ms=1, created_at=at
        )
        session.add(decision)
        await session.flush()
        session.add(
            Transfer(
                decision_id=decision.id,
                payer_ref=customer_ref,
                payee_ref=payee,
                amount_paise=amount * 100,
                moved_at=at,
            )
        )


def main() -> None:
    base = Settings()
    settings = base.model_copy(
        update={
            "postgres_db": "riskshield_test_e2e",
            "redis_url": base.redis_url.rsplit("/", 1)[0] + "/14",
        }
    )
    recreate_database(settings)
    command.upgrade(alembic_config(settings), "head")
    asyncio.run(seed(settings))
    uvicorn.run(
        create_app(settings),
        port=int(os.environ["E2E_PORT"]),
        log_level="warning",
        timeout_keep_alive=KEEP_ALIVE_SECONDS,
    )


if __name__ == "__main__":
    main()
