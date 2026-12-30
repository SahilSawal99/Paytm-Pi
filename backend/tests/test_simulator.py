"""The simulator, run against the real app: every attack is caught, nobody else is stopped."""

import importlib.util
import random
import re
import sys
from pathlib import Path
from types import ModuleType

import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.rules.counters import COUNTING_SINCE_KEY
from app.seed import DEMO_CUSTOMERS, seed_demo_customers
from tests.conftest import API_KEY

SCRIPT = Path(__file__).resolve().parents[2] / "simulator" / "run.py"


@pytest.fixture(scope="session")
def simulator() -> ModuleType:
    spec = importlib.util.spec_from_file_location("simulator_run", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
async def demo_customers(engine: AsyncEngine) -> None:
    async with AsyncSession(engine) as session, session.begin():
        assert await seed_demo_customers(session) is True
        assert await seed_demo_customers(session) is False


@pytest.mark.usefixtures("seeded", "demo_customers")
async def test_attacks_are_caught_and_ordinary_activity_is_not(
    simulator: ModuleType, app: FastAPI, client: AsyncClient
) -> None:
    await app.state.redis.set(COUNTING_SINCE_KEY, 0)
    rng = random.Random(7)  # noqa: S311
    stories = simulator.plan(rng, normal=200, attacks=18)
    lines: list[str] = []
    await simulator.simulate(client, API_KEY, stories, rng, show=lines.append)

    missed = [story.attack for story in stories if story.attack and not story.caught]
    stopped = [story for story in stories if not story.attack and story.disturbed]
    assert missed == []
    assert stopped == []
    assert len(lines) == sum(len(story.events) for story in stories)
    summary = simulator.summary(stories)
    assert "stopped by mistake: 0 of 200" in summary
    assert re.search(r"Mule ring +3 +3\n", summary)
    assert re.search(r"Busy shop, .* 0 of 2\n", summary)
    assert re.search(r"Shared bill, .* 0 of 2$", summary)


@pytest.mark.usefixtures("seeded")
async def test_only_the_mule_rule_tells_a_ring_from_its_lookalikes(
    simulator: ModuleType, app: FastAPI, client: AsyncClient
) -> None:
    """Many random examples of each, so a lucky mix can't hide a mistake."""
    rng = random.Random(11)  # noqa: S311
    for _ in range(25):
        ring = [
            await simulator.send(client, API_KEY, event)
            for event in simulator.mule_ring(rng, "", "")
        ]
        assert [reason["rule"] for reason in ring[-1]["reasons"]] == ["Money passed on quickly"]
        assert {result["outcome"] for result in ring[:-1]} == {"allow"}
        for events in (simulator.busy_shop(rng), simulator.shared_bill(rng)):
            for event in events:
                assert (await simulator.send(client, API_KEY, event))["outcome"] == "allow"


def test_simulator_and_seed_agree_on_the_customers(simulator: ModuleType) -> None:
    assert simulator.KNOWN_CUSTOMERS == DEMO_CUSTOMERS
    assert simulator.known(7) == ("cust_0007", "dev_0007")


def test_the_same_seed_gives_the_same_mix(simulator: ModuleType) -> None:
    def kinds(seed: int) -> list[tuple[str, str | None]]:
        rng = random.Random(seed)  # noqa: S311
        stories = simulator.plan(rng, normal=50, attacks=5)
        return [(event.type, story.attack) for story, event in simulator.shuffled(rng, stories)]

    assert kinds(1) == kinds(1)
    assert kinds(1) != kinds(2)


@pytest.mark.usefixtures("seeded")
async def test_problems_are_explained(simulator: ModuleType, client: AsyncClient) -> None:
    event = simulator.login("cust_0001", "dev_0001", True)
    with pytest.raises(simulator.SimulatorError, match="API key was refused"):
        await simulator.send(client, "wrong", event)
    async with httpx.AsyncClient(base_url="http://127.0.0.1:1") as nowhere:
        with pytest.raises(simulator.SimulatorError, match="Is it running"):
            await simulator.send(nowhere, API_KEY, event)
