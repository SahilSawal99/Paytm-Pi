import asyncio
from collections import Counter
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.decisions import hash_api_key
from app.core.rate_limit import RateLimiter
from app.models import ApiKey
from tests.conftest import API_KEY
from tests.test_decisions import Sender


class Clock:
    def __init__(self) -> None:
        self.seconds = 0.0

    def __call__(self) -> float:
        return self.seconds


def allowed(limiter: RateLimiter, client: object, tries: int) -> int:
    return sum(limiter.wait_seconds(client) == 0 for _ in range(tries))  # type: ignore[arg-type]


def test_a_burst_then_a_steady_rate() -> None:
    clock, client = Clock(), uuid4()
    limiter = RateLimiter(10, clock)
    assert allowed(limiter, client, 50) == 10
    clock.seconds = 0.5
    assert allowed(limiter, client, 50) == 5
    clock.seconds = 1.5
    assert allowed(limiter, client, 50) == 10


def test_waiting_longer_saves_up_no_more_than_one_burst() -> None:
    clock, client = Clock(), uuid4()
    limiter = RateLimiter(10, clock)
    allowed(limiter, client, 50)
    clock.seconds = 3600
    assert allowed(limiter, client, 50) == 10


def test_refused_requests_do_not_delay_recovery() -> None:
    clock, client = Clock(), uuid4()
    limiter = RateLimiter(1, clock)
    assert limiter.wait_seconds(client) == 0
    for _ in range(100):
        assert limiter.wait_seconds(client) == 1
    clock.seconds = 1
    assert limiter.wait_seconds(client) == 0


def test_clients_have_separate_limits() -> None:
    limiter = RateLimiter(5, Clock())
    assert [allowed(limiter, client, 9) for client in (uuid4(), uuid4())] == [5, 5]


@pytest.mark.usefixtures("seeded")
async def test_too_many_decisions_with_one_key_are_refused(
    app: FastAPI, client: AsyncClient
) -> None:
    clock = Clock()
    app.state.rate_limiter = RateLimiter(3, clock)
    other_key = SecretStr(uuid4().hex)
    async with AsyncSession(app.state.engine) as session, session.begin():
        session.add(ApiKey(name=uuid4().hex, key_hash=hash_api_key(other_key.get_secret_value())))
    sender = Sender(app, client)

    responses = await asyncio.gather(*(sender.send() for _ in range(8)))
    assert Counter(response.status_code for response in responses) == {200: 3, 429: 5}
    refused = next(response for response in responses if response.status_code == 429)
    assert refused.headers["retry-after"] == "1"

    # Another client isn't affected, and a wrong key still gets the usual answer.
    assert (await sender.send(api_key=other_key.get_secret_value())).status_code == 200
    assert (await sender.send(api_key="wrong")).status_code == 401
    assert (await sender.send(api_key=API_KEY)).status_code == 429
    clock.seconds = 1
    assert (await sender.send()).status_code == 200
