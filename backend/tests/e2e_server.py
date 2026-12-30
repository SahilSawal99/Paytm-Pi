"""The API for the browser tests, on a fresh database. Started by Playwright."""

import asyncio
import os

import uvicorn
from sqlalchemy.ext.asyncio import AsyncSession

from alembic import command
from app.__main__ import KEEP_ALIVE_SECONDS
from app.core.config import SeedSettings, Settings
from app.core.database import create_engine
from app.core.migrations import alembic_config
from app.main import create_app
from app.seed import seed_all
from tests.databases import recreate_database


async def seed(settings: Settings) -> None:
    engine = create_engine(settings.database_url)
    async with AsyncSession(engine) as session, session.begin():
        await seed_all(session, SeedSettings())
    await engine.dispose()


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
