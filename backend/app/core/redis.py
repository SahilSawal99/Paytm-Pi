from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff

# Short, and without retries: PostgreSQL takes over, so a payment never waits long for Redis.
TIME_LIMIT_SECONDS = 0.25


def create_redis(url: str) -> Redis:
    return Redis.from_url(
        url,
        decode_responses=True,
        socket_connect_timeout=TIME_LIMIT_SECONDS,
        socket_timeout=TIME_LIMIT_SECONDS,
        retry=Retry(NoBackoff(), 0),
    )
