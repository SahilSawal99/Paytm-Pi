from redis.asyncio import Redis


def create_redis(url: str) -> Redis:
    # Short timeouts: a slow Redis must not hold up a payment decision.
    return Redis.from_url(
        url, decode_responses=True, socket_connect_timeout=0.5, socket_timeout=0.5
    )
