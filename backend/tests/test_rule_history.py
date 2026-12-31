"""Every version of a rule, and how it did."""

from datetime import UTC, datetime, timedelta
from itertools import count
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import RuleVersion
from app.services import rule_history
from tests.conftest import API_KEY
from tests.test_dashboard_api import send
from tests.test_payment_reviews import report
from tests.test_rules_api import new_rule

pytestmark = pytest.mark.usefixtures("seeded")

# Every test gets an amount of its own, too small for any of the starter rules.
_amounts = count(1_950_001)


@pytest.fixture
def amount() -> int:
    return next(_amounts)


def exactly(amount: int) -> dict[str, Any]:
    return {"all": [{"field": "amount_paise", "op": "eq", "value": amount}]}


async def history(client: AsyncClient, rule_id: str) -> list[dict[str, Any]]:
    response = await client.get(f"/api/rules/{rule_id}/versions")
    assert response.status_code == 200, response.text
    versions: list[dict[str, Any]] = response.json()
    return versions


async def test_every_change_is_there_with_how_it_did(
    app: FastAPI, client: AsyncClient, admin: AsyncClient, analyst: AsyncClient, amount: int
) -> None:
    body = new_rule(condition=exactly(amount))
    rule = (await admin.post("/api/rules", json=body)).json()
    path = f"/api/rules/{rule['id']}"

    async def pay(*verdicts: str | None) -> None:
        for verdict in verdicts:
            decision_id = await send(client, f"cust_{uuid4()}", amount_paise=amount)
            if verdict:
                assert (await report(client, decision_id, verdict)).status_code == 200

    async def save(version: int, **changes: Any) -> None:
        response = await admin.put(path, json=body | changes | {"version": version})
        assert response.status_code == 200, response.text

    async def turn(enabled: bool) -> None:
        response = await admin.patch(f"{path}/status", json={"enabled": enabled})
        assert response.status_code == 200, response.text

    try:
        await pay("fraud", "fraud", "genuine", None)
        await save(1, outcome="challenge")
        await pay("fraud", None)  # nobody said how the second one's check ended
        await turn(False)
        await pay("fraud")
        await turn(True)
        await save(4)
        await pay(None)
    finally:
        await turn(False)

    # As if each version had lasted a different number of days.
    now = datetime.now(UTC)
    started = {1: 60, 2: 30, 3: 20, 4: 15, 5: 14, 6: 4}
    async with AsyncSession(app.state.engine) as session, session.begin():
        for version, days in started.items():
            await session.execute(
                update(RuleVersion)
                .where(RuleVersion.rule_id == rule["id"], RuleVersion.version == version)
                .values(created_at=now - timedelta(days=days))
            )

    versions = await history(analyst, rule["id"])
    assert [
        (
            found["version"],
            found["outcome"],
            found["enabled"],
            found["same_as"],
            found["on_seconds"] and round(found["on_seconds"] / 86_400),
            found["matched"],
            (found["fraud"], found["genuine"], found["waiting"]),
        )
        for found in versions
    ] == [
        (6, "hold", False, None, None, 0, (0, 0, 0)),
        (5, "hold", True, 1, 10, 1, (0, 0, 1)),
        (4, "challenge", True, None, 1, 0, (0, 0, 0)),
        (3, "challenge", False, None, None, 0, (0, 0, 0)),
        (2, "challenge", True, None, 10, 2, (1, 1, 0)),
        (1, "hold", True, None, 30, 4, (2, 1, 1)),
    ]
    me = (await admin.get("/api/auth/me")).json()["email"]
    for found in versions:
        assert found["changed_by"] == me
        assert (found["name"], found["category"]) == (body["name"], body["category"])
        assert (found["event_type"], found["condition"]) == ("payment", body["condition"])


async def test_the_version_that_is_on_lasts_until_now(app: FastAPI, admin: AsyncClient) -> None:
    rule = (await admin.post("/api/rules", json=new_rule())).json()
    assert (await history(admin, rule["id"]))[0]["on_seconds"] < 60
    async with AsyncSession(app.state.engine) as session, session.begin():
        await session.execute(
            update(RuleVersion)
            .where(RuleVersion.rule_id == rule["id"])
            .values(created_at=func.now() - timedelta(hours=5))
        )
    [version] = await history(admin, rule["id"])
    await admin.patch(f"/api/rules/{rule['id']}/status", json={"enabled": False})
    assert 5 * 3600 <= version["on_seconds"] < 5 * 3600 + 60


async def test_going_back_names_the_newest_version_that_did_the_same(
    admin: AsyncClient,
) -> None:
    body = new_rule(enabled=False)
    rule = (await admin.post("/api/rules", json=body)).json()
    del body["enabled"]
    other = {"any": body["condition"]["all"]}
    changes: list[dict[str, Any]] = [
        {"outcome": "block"},  # 2
        {},  # 3, like 1
        {"name": f"Test {uuid4()}"},  # 4, only another name
        {"condition": other},  # 5
        {"category": "mule_account"},  # 6, like 4 and 3, whatever its name and category
        {"event_type": "login", "condition": {"all": [login_count(9)]}},  # 7
        {"condition": other},  # 8, like 5
        {"condition": {"all": [login_count(9)]}},  # 9, like 7, but for payments
    ]
    for version, change in enumerate(changes, start=1):
        response = await admin.put(
            f"/api/rules/{rule['id']}", json=body | change | {"version": version}
        )
        assert response.status_code == 200, response.text
    found = {row["version"]: row["same_as"] for row in await history(admin, rule["id"])}
    assert found == {1: None, 2: None, 3: 1, 4: None, 5: None, 6: 4, 7: None, 8: 5, 9: None}


def login_count(value: int) -> dict[str, Any]:
    return {"field": "failed_logins_30m", "op": "gte", "value": value}


async def test_a_rule_can_have_been_for_other_events(
    client: AsyncClient, admin: AsyncClient, amount: int
) -> None:
    customer = f"cust_{uuid4()}"
    body = new_rule(condition=exactly(amount), outcome="challenge")
    rule = (await admin.post("/api/rules", json=body)).json()
    try:
        await send(client, customer, amount_paise=amount)
        for _ in range(4):
            await send(client, customer, "login", success=False)
        change = {"event_type": "login", "condition": {"all": [login_count(5)]}, "version": 1}
        assert (await admin.put(f"/api/rules/{rule['id']}", json=body | change)).status_code == 200
        for _ in range(2):
            await send(client, customer, "login", success=False)
    finally:
        await admin.patch(f"/api/rules/{rule['id']}/status", json={"enabled": False})
    _, logins, payments = await history(admin, rule["id"])
    assert (payments["event_type"], payments["matched"]) == ("payment", 1)
    assert (payments["fraud"], payments["genuine"], payments["waiting"]) == (0, 1, 0)
    # A login isn't fraud or genuine.
    assert (logins["event_type"], logins["matched"]) == ("login", 2)
    assert (logins["fraud"], logins["genuine"], logins["waiting"]) == (None, None, None)


async def test_the_versions_add_up_to_the_results_page(
    client: AsyncClient, analyst: AsyncClient
) -> None:
    """Over everything the tests have made."""
    decision_id = await send(client, f"cust_{uuid4()}", amount_paise=6_000_000)
    await report(client, decision_id, "fraud")
    results = (await analyst.get("/api/results?range=all")).json()["rules"]
    assert sum(rule["fraud"] for rule in results) >= 2  # two rules matched that payment
    for rule in results:
        versions = await history(analyst, rule["rule_id"])
        for name in ("fraud", "genuine", "waiting"):
            assert sum(version[name] or 0 for version in versions) == rule[name], rule["name"]


async def test_the_starter_rules_were_changed_by_nobody(analyst: AsyncClient) -> None:
    rules = (await analyst.get("/api/rules")).json()
    rule = next(rule for rule in rules if rule["name"] == "Money passed on quickly")
    first = (await history(analyst, rule["id"]))[-1]
    assert (first["version"], first["changed_by"], first["same_as"]) == (1, None, None)
    assert first["condition"] == rule["condition"]


async def test_access(client: AsyncClient, analyst: AsyncClient) -> None:
    rule = (await analyst.get("/api/rules")).json()[0]
    path = f"/api/rules/{rule['id']}/versions"
    assert (await client.get(path)).status_code == 401
    assert (await client.get(path, headers={"X-API-Key": API_KEY})).status_code == 401
    assert (await analyst.get(path)).status_code == 200
    unknown = await analyst.get(f"/api/rules/{uuid4()}/versions")
    assert (unknown.status_code, unknown.json()["detail"]) == (404, "This rule doesn't exist.")
    assert (await analyst.get("/api/rules/x/versions")).status_code == 422


async def test_a_slow_answer_gives_up(
    analyst: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def slow(session: AsyncSession, rule: object) -> None:
        await session.execute(select(func.pg_sleep(2)))

    rule = (await analyst.get("/api/rules")).json()[0]
    monkeypatch.setattr(rule_history, "TIME_LIMIT_MS", 50)
    monkeypatch.setattr(rule_history, "_history", slow)
    response = await analyst.get(f"/api/rules/{rule['id']}/versions")
    assert response.status_code == 503
    assert "try again later" in response.json()["detail"]
