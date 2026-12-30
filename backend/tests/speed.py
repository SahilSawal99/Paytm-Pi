"""How fast payments are decided, on a database that already has a history.

    uv run python -m tests.speed

Starts its own API with its own database and Redis database number, so your data isn't
touched. Takes about a minute. Close other heavy programs first, or the numbers will be too
high, above all the ones for the slowest 1%.
"""

import asyncio
import os
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

import httpx
from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from alembic import command
from app.core.config import Settings
from app.core.database import create_engine
from app.core.migrations import alembic_config
from app.rules.counters import COUNTING_SINCE_KEY
from app.seed import seed_api_key, seed_rules
from tests.databases import recreate_database

BACKEND = Path(__file__).resolve().parents[1]
PORT = 8021
# One round is easily upset by whatever else the computer is doing. The middle one counts.
ROUNDS = 3
KEY = "speed-test-key-speed-test-key-speed-test"

# 200,000 payments between 20,000 customers over 30 days, then one from each of 50,000 people to a
# busy shop today. One in 20 had an extra check that wasn't passed, far more than in real life.
HISTORY = [
    "INSERT INTO devices (external_ref) VALUES ('old_device')",
    "INSERT INTO customers (external_ref) SELECT 'c' || n FROM generate_series(1, 20000) n",
    "INSERT INTO customers (external_ref) SELECT 's' || n FROM generate_series(1, 50000) n",
    """
    INSERT INTO events (api_key_id, idempotency_key, request_hash, type, customer_id, device_id,
                        amount_paise, payee_ref, occurred_at, received_at)
    SELECT k.id, p.n || p.payee, repeat('0', 64), 'payment', c.id, d.id, 20000, p.payee, p.at, p.at
    FROM (
        SELECT n, 'c' || (n % 20000 + 1) AS payer,
               'c' || ((n::bigint * 7919 + 1) % 20000 + 1) AS payee,
               now() - (200001 - n) * interval '12.9 seconds' AS at
        FROM generate_series(1, 200000) n
        UNION ALL
        SELECT n, 's' || n, 'shop', now() - (50000 + 1 - n) * interval '1.6 seconds'
        FROM generate_series(1, 50000) n
    ) p
    JOIN customers c ON c.external_ref = p.payer
    CROSS JOIN api_keys k CROSS JOIN devices d
    ORDER BY p.at
    """,
    """
    INSERT INTO decisions (event_id, outcome, reasons, facts, latency_ms, created_at)
    SELECT id, CASE WHEN row_number() OVER (ORDER BY received_at) % 20 = 0 THEN 'challenge'
           ELSE 'allow' END, '[]', '{}', 1, received_at
    FROM events ORDER BY received_at
    """,
    """
    INSERT INTO extra_checks (decision_id, customer_id, result, went_ahead, created_at)
    SELECT d.id, e.customer_id, 'failed', false, e.received_at
    FROM decisions d JOIN events e ON e.id = d.event_id WHERE d.outcome = 'challenge'
    """,
    """
    INSERT INTO transfers (decision_id, payer_ref, payee_ref, amount_paise, moved_at)
    SELECT d.id, c.external_ref, e.payee_ref, e.amount_paise, e.received_at
    FROM decisions d JOIN events e ON e.id = d.event_id JOIN customers c ON c.id = e.customer_id
    WHERE c.external_ref <> e.payee_ref AND d.outcome = 'allow'
    ORDER BY e.received_at
    """,
]


async def prepare(settings: Settings) -> None:
    engine = create_engine(settings.database_url)
    async with AsyncSession(engine) as session, session.begin():
        await seed_rules(session)
        await seed_api_key(session, SecretStr(KEY))
        for statement in HISTORY:
            await session.execute(text(statement))
    async with engine.connect() as connection:
        # PostgreSQL does this by itself on a running system.
        connection = await connection.execution_options(isolation_level="AUTOCOMMIT")
        await connection.execute(text("VACUUM ANALYZE"))
    await engine.dispose()

    async with Redis.from_url(settings.redis_url) as redis:
        await redis.flushdb()
        await redis.set(COUNTING_SINCE_KEY, 0)  # as if running for a long time


@asynccontextmanager
async def running_api(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    server = subprocess.Popen(  # noqa: ASYNC220, S603
        [sys.executable, "-m", "app", "--port", str(PORT)],
        cwd=BACKEND,
        env=os.environ
        | {
            "POSTGRES_DB": settings.postgres_db,
            "REDIS_URL": settings.redis_url,
            "DECISIONS_PER_SECOND": "1000000",  # no limit
        },
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{PORT}", timeout=30) as client:
            for _ in range(100):
                if server.poll() is not None:
                    raise RuntimeError(f"The API didn't start. Is port {PORT} in use?")
                try:
                    if (await client.get("/health")).status_code == 200:
                        break
                except httpx.TransportError:
                    pass
                await asyncio.sleep(0.1)
            yield client
    finally:
        server.terminate()
        server.wait()


async def pay(client: httpx.AsyncClient, payer: str, payee: str) -> float:
    """Milliseconds until the answer arrives."""
    started = time.perf_counter()
    response = await client.post(
        "/v1/decisions",
        headers={"X-API-Key": KEY, "Idempotency-Key": uuid4().hex},
        json={
            "type": "payment",
            "customer_id": payer,
            "device_id": f"device_{payer}",
            "occurred_at": "2026-01-01T00:00:00Z",
            "amount_paise": 10_000,
            "payee_id": payee,
        },
    )
    response.raise_for_status()
    return (time.perf_counter() - started) * 1000


async def measure(
    client: httpx.AsyncClient, payments: Iterable[tuple[str, str]], at_once: int = 1
) -> tuple[float, float]:
    """The times that half and 99% of the payments stay under."""
    waiting = iter(payments)
    times: list[float] = []

    async def worker() -> None:
        for payer, payee in waiting:
            times.append(await pay(client, payer, payee))

    await asyncio.gather(*(worker() for _ in range(at_once)))
    times.sort()
    return times[len(times) // 2], times[int(len(times) * 0.99)]


async def run(settings: Settings) -> None:
    results: dict[str, list[tuple[float, float]]] = {}
    async with running_api(settings) as client:
        for number in range(300):  # warm up
            await pay(client, f"c{number + 1}", "c1")
        for number in range(ROUNDS):
            # Each customer pays once, so the "Too many payments" rule stays out of it.
            first = 1_000 + number * 5_000
            payers = [f"c{first + n}" for n in range(4_300)]
            phases = {
                "Ordinary customers, one at a time": ([(p, "c1") for p in payers[:1000]], 1),
                "Ordinary customers, 10 at once": ([(p, "c1") for p in payers[1000:4000]], 10),
                "Customers paying the busy shop": ([(p, "shop") for p in payers[4000:]], 1),
                # Blocked after the tenth, but only once everything has been looked up as usual.
                "The busy shop paying a supplier": ([("shop", "supplier")] * 300, 1),
            }
            for name, (payments, at_once) in phases.items():
                results.setdefault(name, []).append(await measure(client, payments, at_once))
    print(f"{'':<36}{'half under':>12}{'99% under':>12}")
    for name, rounds in results.items():
        half, most = (sorted(figures)[ROUNDS // 2] for figures in zip(*rounds, strict=True))
        print(f"{name:<36}{half:>9.1f} ms{most:>9.1f} ms")


def main() -> None:
    base = Settings()
    settings = base.model_copy(
        update={
            "postgres_db": "riskshield_test_speed",
            "redis_url": base.redis_url.rsplit("/", 1)[0] + "/13",
        }
    )
    recreate_database(settings)
    command.upgrade(alembic_config(settings), "head")
    asyncio.run(prepare(settings))
    asyncio.run(run(settings))


if __name__ == "__main__":
    main()
