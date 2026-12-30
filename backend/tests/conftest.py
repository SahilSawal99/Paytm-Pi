from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from alembic.config import Config
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from alembic import command
from app.core.config import Settings
from app.core.database import create_engine
from app.main import create_app
from tests.databases import recreate_database

BACKEND = Path(__file__).resolve().parents[1]


def alembic_config(settings: Settings) -> Config:
    config = Config(BACKEND / "alembic.ini")
    config.attributes["url"] = settings.database_url
    return config


@pytest.fixture(scope="session")
def settings() -> Settings:
    """Same servers as development, but a separate database and Redis database number."""
    base = Settings()
    return base.model_copy(
        update={
            "postgres_db": "riskshield_test",
            "redis_url": base.redis_url.rsplit("/", 1)[0] + "/15",
        }
    )


@pytest.fixture(scope="session")
def migrated(settings: Settings) -> Iterator[None]:
    recreate_database(settings)
    command.upgrade(alembic_config(settings), "head")
    yield


@pytest.fixture(scope="session")
async def engine(settings: Settings, migrated: None) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(settings.database_url)
    yield engine
    await engine.dispose()


@pytest.fixture
async def session(engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    """A session whose changes are always rolled back."""
    async with engine.connect() as connection, connection.begin() as transaction:
        async with AsyncSession(
            connection, join_transaction_mode="create_savepoint", expire_on_commit=False
        ) as session:
            yield session
        await transaction.rollback()


@pytest.fixture
async def app(settings: Settings, migrated: None) -> AsyncIterator[FastAPI]:
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        yield app


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:
        yield client
