from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from alembic import command
from app.api.dependencies import SESSION_COOKIE
from app.core import redis
from app.core.config import Settings
from app.core.database import create_engine
from app.core.migrations import alembic_config
from app.core.security import create_session_token
from app.main import create_app
from app.models import User
from app.seed import seed_api_key, seed_demo_customers, seed_demo_history, seed_rules
from app.services.auth import start_session
from tests.databases import recreate_database


@pytest.fixture(scope="session")
def settings() -> Settings:
    """Same servers as development, but a separate database and Redis database number."""
    base = Settings()
    return base.model_copy(
        update={
            "postgres_db": "riskshield_test",
            "redis_url": base.redis_url.rsplit("/", 1)[0] + "/15",
            # Perhaps on in .env. The tests that are about it turn it on themselves.
            "rule_approvals": False,
        }
    )


@pytest.fixture(scope="session", autouse=True)
def redis_time_limit() -> Iterator[float]:
    """The app's own limit. The tests wait longer: each builds a whole app, and clearing those away
    can stop a busy computer for longer than the app gives Redis."""
    limit = redis.TIME_LIMIT_SECONDS
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(redis, "TIME_LIMIT_SECONDS", 10)
        yield limit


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


API_KEY = "test-api-key-test-api-key-test-api-key"


@pytest.fixture(scope="session")
async def seeded(engine: AsyncEngine) -> None:
    """The starter rules, and an API key."""
    async with AsyncSession(engine) as session, session.begin():
        assert await seed_api_key(session, SecretStr(API_KEY))
        assert all((await seed_rules(session)).values())


@pytest.fixture(scope="session")
async def demo_customers(engine: AsyncEngine, seeded: None) -> None:
    """200 customers with a device and a payment history. Not undone, like the starter rules."""
    async with AsyncSession(engine) as session, session.begin():
        assert await seed_demo_customers(session) is True
        assert await seed_demo_history(session) is True
        assert await seed_demo_customers(session) is False
        assert await seed_demo_history(session) is False


@pytest.fixture
async def admin(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with signed_in(app, "admin") as client:
        yield client


@pytest.fixture
async def analyst(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with signed_in(app, "analyst") as client:
        yield client


@asynccontextmanager
async def signed_in(app: FastAPI, role: str) -> AsyncIterator[AsyncClient]:
    async with AsyncSession(app.state.engine) as session, session.begin():
        user = User(email=f"{uuid4()}@example.com", password_hash="unused", role=role)  # noqa: S106
        session.add(user)
        await session.flush()
        started = await start_session(session, user, timedelta(minutes=5))
        secret = app.state.settings.jwt_secret.get_secret_value()
        token = create_session_token(started.id, secret, started.expires_at)
    async with AsyncClient(
        transport=ASGITransport(app), base_url="http://test", cookies={SESSION_COOKIE: token}
    ) as client:
        yield client
