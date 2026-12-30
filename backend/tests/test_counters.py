"""When Redis can be trusted, and what happens when it can't."""

import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.redis import create_redis
from app.models import ApiKey, Customer, CustomerDevice, Device, Event
from app.rules.counters import COUNTING_SINCE_KEY, Counters
from app.rules.fields import FieldName

PAYMENTS = FieldName.PAYMENTS_10M


@pytest.fixture
async def redis(settings: Settings) -> AsyncIterator[Redis]:
    redis = create_redis(settings.redis_url)
    await redis.set(COUNTING_SINCE_KEY, 0)
    yield redis
    await redis.set(COUNTING_SINCE_KEY, 0)
    await redis.aclose()


class Payer:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def setup(self) -> None:
        self.key = ApiKey(name=str(uuid4()), key_hash=str(uuid4()))
        self.customer = Customer(external_ref=str(uuid4()))
        self.device = Device(external_ref=str(uuid4()))
        self.session.add_all([self.key, self.customer, self.device])
        await self.session.flush()
        self.session.add(CustomerDevice(customer_id=self.customer.id, device_id=self.device.id))

    async def pay(self, ago: timedelta = timedelta(0)) -> Event:
        now = datetime.now(UTC)
        event = Event(
            api_key_id=self.key.id,
            idempotency_key=str(uuid4()),
            request_hash="x",
            type="payment",
            customer_id=self.customer.id,
            device_id=self.device.id,
            amount_paise=100,
            payee_ref="p",
            occurred_at=now,
            received_at=now - ago,
        )
        self.session.add(event)
        await self.session.flush()
        return event


@pytest.fixture
async def payer(session: AsyncSession) -> Payer:
    payer = Payer(session)
    await payer.setup()
    return payer


async def test_old_events_leave_the_window(
    session: AsyncSession, redis: Redis, payer: Payer
) -> None:
    down = create_redis("redis://127.0.0.1:1/0")
    for counters in (Counters(redis), Counters(down)):
        await payer.setup()
        for minutes in (11, 9, 0):
            counts = await counters.count(session, await payer.pay(timedelta(minutes=minutes)))
        assert counts[PAYMENTS] == 2


async def test_redis_answers_when_it_has_been_counting_long_enough(
    session: AsyncSession, redis: Redis, payer: Payer
) -> None:
    await payer.pay()  # in PostgreSQL only, so the two sources differ
    assert (await Counters(redis).count(session, await payer.pay()))[PAYMENTS] == 1


async def test_postgres_answers_after_redis_loses_its_data(
    session: AsyncSession, redis: Redis, payer: Payer
) -> None:
    await payer.pay()
    await redis.delete(COUNTING_SINCE_KEY)
    assert (await Counters(redis).count(session, await payer.pay()))[PAYMENTS] == 2


async def test_each_count_is_trusted_once_its_own_window_has_passed(
    session: AsyncSession, redis: Redis, payer: Payer
) -> None:
    await redis.set(COUNTING_SINCE_KEY, time.time() - 15 * 60)
    counts = await Counters(redis)._try_redis(await payer.pay())
    assert counts == {PAYMENTS: 1}


async def test_redis_is_not_trusted_after_missing_events(
    session: AsyncSession, redis: Redis, payer: Payer
) -> None:
    counters = Counters(create_redis("redis://127.0.0.1:1/0"))
    assert (await counters.count(session, await payer.pay()))[PAYMENTS] == 1

    # Redis is reachable again, but it never heard about the first payment.
    counters._redis = redis
    assert (await counters.count(session, await payer.pay()))[PAYMENTS] == 2  # still waiting
    counters._retry_at = 0
    assert (await counters.count(session, await payer.pay()))[PAYMENTS] == 3
    assert float(await redis.get(COUNTING_SINCE_KEY) or 0) > time.time() - 60


async def test_keys_expire(session: AsyncSession, redis: Redis, payer: Payer) -> None:
    await Counters(redis).count(session, await payer.pay())
    assert 0 < await redis.ttl(f"riskshield:payments:{payer.customer.id}") <= 600
