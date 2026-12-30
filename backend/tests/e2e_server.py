"""The API for the browser tests, on a fresh database. Started by Playwright."""

import asyncio
import os
from datetime import UTC, datetime, timedelta

import uvicorn
from sqlalchemy.ext.asyncio import AsyncSession

from alembic import command
from app.__main__ import KEEP_ALIVE_SECONDS
from app.core.config import SeedSettings, Settings
from app.core.database import create_engine
from app.core.migrations import alembic_config
from app.core.security import hash_password
from app.main import create_app
from app.models import Customer, CustomerDevice, Device, User
from app.seed import PastPayment, add_past_payments, seed_all
from tests.databases import recreate_database


async def seed(settings: Settings) -> None:
    engine = create_engine(settings.database_url)
    async with AsyncSession(engine) as session, session.begin():
        await seed_all(session, SeedSettings())
        await add_history(session, "e2e_regular", "e2e_landlord", [4_000, 100, 250, 900, 60])
        # They know their payee, so a large payment to it is challenged and not held.
        for customer in ("e2e_shopper_1", "e2e_shopper_2", "e2e_shopper_3"):
            await add_history(session, customer, "e2e_garage", [1_000])
        # Each is for one test, because their passwords change.
        await add_staff(
            session, "e2e-newcomer", temporary_until=datetime.now(UTC) + timedelta(days=3)
        )
        await add_staff(session, "e2e-changer")
    await engine.dispose()


async def add_staff(
    session: AsyncSession, name: str, temporary_until: datetime | None = None
) -> None:
    session.add(
        User(
            email=f"{name}@riskshield.example",
            password_hash=await hash_password(f"{name}-pass"),
            password_expires_at=temporary_until,
            role="analyst",
        )
    )


async def add_history(
    session: AsyncSession, customer_ref: str, payee: str, rupees: list[int]
) -> None:
    """One payment a day, until 10 days ago, from a device they have used for a month."""
    customer = Customer(external_ref=customer_ref)
    device = Device(external_ref=f"dev_{customer_ref}")
    session.add_all([customer, device])
    await session.flush()
    now = datetime.now(UTC)
    first_seen = now - timedelta(days=30)
    session.add(
        CustomerDevice(customer_id=customer.id, device_id=device.id, first_seen_at=first_seen)
    )
    await add_past_payments(
        session,
        [
            PastPayment(
                customer.id, device.id, customer_ref, payee, amount * 100, now - timedelta(days=ago)
            )
            for ago, amount in enumerate(rupees, start=10)
        ],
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
