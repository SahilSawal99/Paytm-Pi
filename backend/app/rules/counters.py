"""Recent activity counts, such as "payments in the last 10 minutes".

Redis answers when it can. PostgreSQL holds the same information, so it answers whenever
Redis is down or has gaps. Each count includes the current event.
"""

import hashlib
import logging
import time
from datetime import timedelta
from typing import NamedTuple

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CustomerDevice, Event
from app.models.enums import EventType
from app.rules.fields import FieldName

logger = logging.getLogger(__name__)

WINDOWS = {
    FieldName.PAYMENTS_10M: timedelta(minutes=10),
    FieldName.FAILED_LOGINS_30M: timedelta(minutes=30),
    FieldName.ACCOUNTS_ON_DEVICE_24H: timedelta(hours=24),
}

# When Redis began counting without gaps. A count is trusted only if its whole window is
# later than this, which covers a first start, lost Redis data and missed writes.
COUNTING_SINCE_KEY = "riskshield:counting_since"
RETRY_AFTER_SECONDS = 5

Counts = dict[FieldName, int]


class _Counter(NamedTuple):
    key: str
    # What this event adds, or None if it only reads the count.
    member: str | None


class Counters:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis
        self._retry_at = 0.0
        # Events Redis missed, and how many of those it has been told about.
        self._misses = 0
        self._reported_misses = 0

    async def count(self, session: AsyncSession, event: Event) -> Counts:
        """Record an event that is already flushed to the session, and return its counts."""
        counts = await self._try_redis(event)
        if counts.keys() != WINDOWS.keys():
            counts = await _count_in_postgres(session, event) | counts
        return counts

    async def _try_redis(self, event: Event) -> Counts:
        """The counts Redis can vouch for. May be some, all or none of them."""
        if time.monotonic() < self._retry_at:
            self._misses += 1
            return {}
        try:
            return await self._count_in_redis(event)
        except (RedisError, OSError, TimeoutError) as error:
            self._misses += 1
            self._retry_at = time.monotonic() + RETRY_AFTER_SECONDS
            logger.warning("Redis failed, counting in PostgreSQL (%s)", type(error).__name__)
            return {}

    async def _count_in_redis(self, event: Event) -> Counts:
        at = event.received_at.timestamp()
        misses = self._misses
        has_gap = misses > self._reported_misses

        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.set(COUNTING_SINCE_KEY, time.time(), nx=not has_gap)
            pipe.get(COUNTING_SINCE_KEY)
            for name, counter in _counters_for(event).items():
                window = WINDOWS[name].total_seconds()
                if counter.member is not None:
                    pipe.zadd(counter.key, {counter.member: at})
                pipe.zcount(counter.key, f"({at - window}", "+inf")
                pipe.zremrangebyscore(counter.key, "-inf", at - window)
                pipe.expire(counter.key, int(window))
            results = await pipe.execute()

        self._reported_misses = max(self._reported_misses, misses)
        since = float(results[1])
        counts: Counts = {}
        position = 2
        for name, counter in _counters_for(event).items():
            position += counter.member is not None
            if since <= at - WINDOWS[name].total_seconds():
                counts[name] = int(results[position])
            position += 3
        return counts


def _counters_for(event: Event) -> dict[FieldName, _Counter]:
    # Based on the idempotency key, so a retry after a failed save is not counted twice.
    member = hashlib.sha256(f"{event.api_key_id}:{event.idempotency_key}".encode()).hexdigest()
    failed_login = event.type == EventType.LOGIN and not event.login_success
    return {
        FieldName.PAYMENTS_10M: _Counter(
            f"riskshield:payments:{event.customer_id}",
            member if event.type == EventType.PAYMENT else None,
        ),
        FieldName.FAILED_LOGINS_30M: _Counter(
            f"riskshield:failed_logins:{event.customer_id}",
            member if failed_login else None,
        ),
        FieldName.ACCOUNTS_ON_DEVICE_24H: _Counter(
            f"riskshield:device_accounts:{event.device_id}", str(event.customer_id)
        ),
    }


async def _count_in_postgres(session: AsyncSession, event: Event) -> Counts:
    def after(name: FieldName) -> object:
        return event.received_at - WINDOWS[name]

    payments = select(func.count()).where(
        Event.customer_id == event.customer_id,
        Event.type == EventType.PAYMENT,
        Event.received_at > after(FieldName.PAYMENTS_10M),
    )
    failed_logins = select(func.count()).where(
        Event.customer_id == event.customer_id,
        Event.type == EventType.LOGIN,
        Event.login_success.is_(False),
        Event.received_at > after(FieldName.FAILED_LOGINS_30M),
    )
    accounts = select(func.count()).where(
        CustomerDevice.device_id == event.device_id,
        CustomerDevice.last_seen_at > after(FieldName.ACCOUNTS_ON_DEVICE_24H),
    )
    row = (
        await session.execute(
            select(
                payments.scalar_subquery(),
                failed_logins.scalar_subquery(),
                accounts.scalar_subquery(),
            )
        )
    ).one()
    return {
        FieldName.PAYMENTS_10M: row[0],
        FieldName.FAILED_LOGINS_30M: row[1],
        FieldName.ACCOUNTS_ON_DEVICE_24H: row[2],
    }
