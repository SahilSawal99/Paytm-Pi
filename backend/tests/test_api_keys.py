"""Making, replacing and switching off the keys that client systems use."""

import asyncio
import json
import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rate_limit import RateLimiter
from app.models import ApiKey, AuditLog
from app.services import api_keys as service
from app.services.admins import LOCK
from tests.conftest import API_KEY, signed_in
from tests.test_rate_limit import Clock

pytestmark = pytest.mark.usefixtures("seeded")

ON = [200, 404, 404, 200]
OFF = [401, 401, 401, 401]


async def add(admin: AsyncClient, name: str | None = None) -> str:
    response = await admin.post("/api/api-keys", json={"name": name or uuid4().hex})
    assert response.status_code == 201
    key: str = response.json()["key"]
    return key


async def shown(admin: AsyncClient, name: str) -> dict[str, Any]:
    keys = (await admin.get("/api/api-keys")).json()
    [found] = [key for key in keys if key["name"] == name]
    return dict(found)


async def replace(admin: AsyncClient, name: str, old_key_stops: str) -> dict[str, Any]:
    key = await shown(admin, name)
    body = {"version": key["version"], "old_key_stops": old_key_stops}
    response = await admin.post(f"/api/api-keys/{key['id']}/replace", json=body)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    return dict(response.json())


async def pay(client: AsyncClient, key: str, idempotency_key: str = "") -> tuple[int, str]:
    """The status, and the decision's ID."""
    response = await client.post(
        "/v1/decisions",
        headers={"X-API-Key": key, "Idempotency-Key": idempotency_key or uuid4().hex},
        json={
            "type": "payment",
            "customer_id": "cust_keys" if idempotency_key else uuid4().hex,
            "device_id": "dev_keys",
            "occurred_at": "2026-01-01T10:00:00Z",
            "amount_paise": 10_000,
            "payee_id": "payee_1",
        },
    )
    return response.status_code, response.json().get("decision_id", "")


async def tried(client: AsyncClient, key: str) -> list[int]:
    """What each thing that a client can do answers. ON if the key works, and OFF if not."""
    nothing = str(uuid4())
    codes = [(await pay(client, key))[0]]
    for path, body in (
        ("check-results", {"decision_id": nothing, "result": "passed"}),
        ("reports", {"decision_id": nothing, "verdict": "fraud"}),
        ("payment-stops", {"customer_id": uuid4().hex}),
    ):
        response = await client.post(f"/v1/{path}", headers={"X-API-Key": key}, json=body)
        codes.append(response.status_code)
    return codes


async def entries(app: FastAPI, name: str) -> list[AuditLog]:
    async with AsyncSession(app.state.engine) as session:
        found = await session.scalars(
            select(AuditLog)
            .where(AuditLog.details["name"].astext == name, AuditLog.action.startswith("key."))
            .order_by(AuditLog.created_at)
        )
        return list(found)


async def test_a_new_key_works_at_once(
    app: FastAPI, admin: AsyncClient, client: AsyncClient
) -> None:
    name = f"Shop app {uuid4()}"
    response = await admin.post("/api/api-keys", json={"name": f"  {name} "})
    assert response.status_code == 201
    assert response.headers["cache-control"] == "no-store"
    new = response.json()
    assert (new["name"], new["old_key_works_until"]) == (name, None)
    assert re.fullmatch(r"rsk_[0-9a-f]{48}", new["key"])
    assert await tried(client, new["key"]) == ON

    key = await shown(admin, name)
    assert set(key) == {
        "id",
        "name",
        "is_active",
        "version",
        "old_key_works_until",
        "created_at",
    }
    assert (key["is_active"], key["old_key_works_until"]) == (True, None)
    me = (await admin.get("/api/auth/me")).json()
    [added] = await entries(app, name)
    assert (added.action, str(added.actor_id), str(added.target_id)) == (
        "key.added",
        me["id"],
        key["id"],
    )
    assert (added.target_type, added.details) == ("api_key", {"name": name})


async def test_every_name_is_used_once(admin: AsyncClient) -> None:
    name = f"Till {uuid4()}"
    await add(admin, name)
    for same in (name, name.upper(), f" {name}", "simulator", "Simulator"):
        response = await admin.post("/api/api-keys", json={"name": same})
        assert response.status_code == 409
        assert response.json() == {"detail": "Another API key already has this name."}
    both = {"name": uuid4().hex}
    codes = await asyncio.gather(*(admin.post("/api/api-keys", json=both) for _ in range(4)))
    assert sorted(response.status_code for response in codes) == [201, 409, 409, 409]


@pytest.mark.parametrize("name", ["", "   ", "x" * 101, "a\nb", "a\u0000b", "\ud800", None, 7])
async def test_an_invalid_name_is_refused(admin: AsyncClient, name: object) -> None:
    headers = {"Content-Type": "application/json"}
    response = await admin.post(
        "/api/api-keys", content=json.dumps({"name": name}), headers=headers
    )
    assert response.status_code == 422


async def test_the_new_key_takes_over(admin: AsyncClient, client: AsyncClient) -> None:
    name = uuid4().hex
    old = await add(admin, name)
    _, decision_id = await pay(client, old, "same-payment")
    new = await replace(admin, name, "now")
    assert new["old_key_works_until"] is None
    assert await tried(client, old) == OFF
    assert await tried(client, new["key"]) == ON

    # It can report on what the old one sent, and a retry isn't a second payment.
    body = {"decision_id": decision_id, "verdict": "fraud"}
    for key, code in ((new["key"], 200), (API_KEY, 404)):
        response = await client.post("/v1/reports", headers={"X-API-Key": key}, json=body)
        assert response.status_code == code
    assert await pay(client, new["key"], "same-payment") == (200, decision_id)


async def test_the_old_key_can_work_for_24_more_hours(
    app: FastAPI, admin: AsyncClient, client: AsyncClient
) -> None:
    name = uuid4().hex
    old = await add(admin, name)
    new = await replace(admin, name, "in_24_hours")
    until = datetime.fromisoformat(new["old_key_works_until"])
    assert timedelta(hours=23, minutes=59) < until - datetime.now(UTC) <= timedelta(hours=24)
    assert await tried(client, old) == await tried(client, new["key"]) == ON
    assert datetime.fromisoformat((await shown(admin, name))["old_key_works_until"]) == until
    replaced = (await entries(app, name))[-1]
    assert replaced.action == "key.replaced"
    assert replaced.details == {"name": name, "old_key_works_until": until.isoformat()}

    async def pass_time(until: datetime) -> None:
        async with AsyncSession(app.state.engine) as session, session.begin():
            await session.execute(
                update(ApiKey).where(ApiKey.name == name).values(old_key_until=until)
            )

    await pass_time(datetime.now(UTC) + timedelta(minutes=1))
    assert await tried(client, old) == ON
    # The database's clock can be a few milliseconds behind this one.
    await pass_time(datetime.now(UTC) - timedelta(seconds=1))
    assert await tried(client, old) == OFF
    assert await tried(client, new["key"]) == ON
    assert (await shown(admin, name))["old_key_works_until"] is None


async def test_only_one_old_key_keeps_working(admin: AsyncClient, client: AsyncClient) -> None:
    name = uuid4().hex
    keys = [await add(admin, name)]
    for _ in range(2):
        keys.append((await replace(admin, name, "in_24_hours"))["key"])
    assert [await tried(client, key) for key in keys] == [OFF, ON, ON]
    # After a leak, only the newest one is left.
    keys.append((await replace(admin, name, "now"))["key"])
    assert [await tried(client, key) for key in keys] == [OFF, OFF, OFF, ON]


async def test_two_admins_cannot_end_each_others_new_key(
    app: FastAPI, admin: AsyncClient, client: AsyncClient
) -> None:
    """Both saw the same leak. The first may have handed out the new key already."""
    name = uuid4().hex
    await add(admin, name)
    key = await shown(admin, name)
    path = f"/api/api-keys/{key['id']}/replace"
    body = {"version": key["version"], "old_key_stops": "now"}
    async with signed_in(app, "admin") as other:
        async with app.state.engine.connect() as busy, busy.begin():
            await busy.execute(LOCK)
            replacing = [
                asyncio.create_task(one.post(path, json=body))
                for one in (admin, other, admin, other)
            ]
            _, waiting = await asyncio.wait(replacing, timeout=0.5)
            assert len(waiting) == 4
        answers = await asyncio.gather(*replacing)
    assert sorted(response.status_code for response in answers) == [200, 409, 409, 409]
    [won] = [response.json() for response in answers if response.status_code == 200]
    assert await tried(client, won["key"]) == ON
    refused = next(response for response in answers if response.status_code == 409)
    assert "Someone else has just replaced this key" in refused.json()["detail"]
    assert len(await entries(app, name)) == 2


async def test_a_key_that_is_switched_off_opens_nothing(
    app: FastAPI, admin: AsyncClient, client: AsyncClient
) -> None:
    name = uuid4().hex
    old = await add(admin, name)
    _, decision_id = await pay(client, old)
    new = (await replace(admin, name, "in_24_hours"))["key"]
    key = await shown(admin, name)
    path = f"/api/api-keys/{key['id']}"
    for _ in range(2):
        response = await admin.post(f"{path}/disable")
        assert (response.status_code, response.json()["is_active"]) == (200, False)
        assert response.json()["old_key_works_until"] is None
    assert await tried(client, new) == await tried(client, old) == OFF
    body = {"version": key["version"], "old_key_stops": "now"}
    refused = await admin.post(f"{path}/replace", json=body)
    assert (refused.status_code, "Switch it on instead" in refused.text) == (409, True)

    # On again, but not for whoever had the keys from before.
    response = await admin.post(f"{path}/enable")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    again = response.json()["key"]
    assert await tried(client, new) == await tried(client, old) == OFF
    assert await tried(client, again) == ON
    report = {"decision_id": decision_id, "verdict": "genuine"}
    reported = await client.post("/v1/reports", headers={"X-API-Key": again}, json=report)
    assert reported.status_code == 200

    # A second admin who still sees it switched off doesn't end the new key.
    twice = await admin.post(f"{path}/enable")
    assert (twice.status_code, "already" in twice.text) == (409, True)
    assert await tried(client, again) == ON
    actions = [entry.action for entry in await entries(app, name)]
    assert actions == ["key.added", "key.replaced", "key.disabled", "key.enabled"]


async def test_the_old_and_the_new_key_share_one_limit(
    app: FastAPI, admin: AsyncClient, client: AsyncClient
) -> None:
    name = uuid4().hex
    old = await add(admin, name)
    new = (await replace(admin, name, "in_24_hours"))["key"]
    app.state.rate_limiter = RateLimiter(3, Clock())
    codes = [(await pay(client, key))[0] for key in (old, new, old, new)]
    assert codes == [200, 200, 200, 429]


async def test_when_a_key_last_sent_an_event(
    app: FastAPI, admin: AsyncClient, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    busy, idle, silent = uuid4().hex, uuid4().hex, uuid4().hex
    keys = {name: await add(admin, name) for name in (busy, idle, silent)}

    async def happened(decision_id: str, days_ago: int) -> None:
        async with AsyncSession(app.state.engine) as session, session.begin():
            await session.execute(
                text(
                    "UPDATE events SET received_at = now() - :days * interval '1 day'"
                    " WHERE id = (SELECT event_id FROM decisions WHERE id = :id)"
                ),
                {"id": decision_id, "days": days_ago},
            )

    before = datetime.now(UTC)
    for name, days_ago in ((busy, 5), (busy, 0), (busy, 29), (idle, 31)):
        await happened((await pay(client, keys[name]))[1], days_ago)
    ids = {name: (await shown(admin, name))["id"] for name in keys}
    last = (await admin.get("/api/api-keys/last-events")).json()
    assert before - timedelta(seconds=1) < datetime.fromisoformat(last[ids[busy]])
    assert last[ids[idle]] is None
    assert last[ids[silent]] is None

    # The list doesn't wait for it, so a key can always be switched off.
    monkeypatch.setattr(service, "TIME_LIMIT_MS", 200)
    async with app.state.engine.connect() as locked, locked.begin():
        await locked.execute(text("LOCK TABLE events IN ACCESS EXCLUSIVE MODE"))
        slow = await admin.get("/api/api-keys/last-events")
        assert slow.status_code == 503
        assert (await shown(admin, busy))["is_active"] is True
        off = await admin.post(f"/api/api-keys/{ids[busy]}/disable")
        assert off.status_code == 200


async def test_keys_that_work_come_first(admin: AsyncClient) -> None:
    name = f"0 {uuid4()}"
    await add(admin, name)
    await admin.post(f"/api/api-keys/{(await shown(admin, name))['id']}/disable")
    active = [key["is_active"] for key in (await admin.get("/api/api-keys")).json()]
    assert active == sorted(active, reverse=True)
    assert False in active


async def test_only_admins_manage_keys(
    app: FastAPI, admin: AsyncClient, analyst: AsyncClient, client: AsyncClient
) -> None:
    name = uuid4().hex
    api_key = await add(admin, name)
    key = await shown(admin, name)
    path = f"/api/api-keys/{key['id']}"
    body = {"version": key["version"], "old_key_stops": "now"}
    reads = [("GET", "/api/api-keys", None), ("GET", "/api/api-keys/last-events", None)]
    writes = [
        ("POST", "/api/api-keys", {"name": uuid4().hex}),
        ("POST", f"{path}/replace", body),
        ("POST", f"{path}/disable", None),
        ("POST", f"{path}/enable", None),
    ]
    for method, url, sent in reads + writes:
        for someone, code in ((client, 401), (analyst, 403)):
            response = await someone.request(method, url, json=sent)
            assert response.status_code == code, (method, url)
        # A key itself opens nothing here.
        with_key = await client.request(method, url, json=sent, headers={"X-API-Key": api_key})
        assert with_key.status_code == 401
    for method, url, sent in writes:
        evil = {"Origin": "https://evil.example"}
        response = await admin.request(method, url, json=sent, headers=evil)
        assert response.json() == {"detail": "This request came from another site."}
    assert await tried(client, api_key) == ON
    assert len(await entries(app, name)) == 1


async def test_unknown_keys_and_invalid_choices(admin: AsyncClient) -> None:
    path = f"/api/api-keys/{uuid4()}"
    body = {"version": "x", "old_key_stops": "now"}
    for action, sent in (("replace", body), ("disable", None), ("enable", None)):
        response = await admin.post(f"{path}/{action}", json=sent)
        assert response.status_code == 404
        assert response.json() == {"detail": "This API key doesn't exist."}
    # Nothing is chosen for the admin, because one stops payments and the other leaves a leak.
    for wrong in ({"version": "x"}, body | {"old_key_stops": "never"}, {"old_key_stops": "now"}):
        assert (await admin.post(f"{path}/replace", json=wrong)).status_code == 422


async def test_keys_are_not_kept_anywhere(
    app: FastAPI, admin: AsyncClient, client: AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    name = uuid4().hex
    keys = [await add(admin, name), (await replace(admin, name, "in_24_hours"))["key"]]
    for key in keys:
        await pay(client, key)
    async with AsyncSession(app.state.engine) as session:
        row = await session.scalar(
            text("SELECT k::text FROM api_keys k WHERE name = :n"), {"n": name}
        )
    texts = [
        str(row),
        caplog.text,
        (await admin.get("/api/api-keys")).text,
        (await admin.get("/api/audit-log?page_size=100")).text,
    ]
    for key in keys:
        assert not any(key in where or key[4:] in where for where in texts)


async def test_the_audit_log_can_show_only_keys(admin: AsyncClient) -> None:
    name = uuid4().hex
    await add(admin, name)
    items = (await admin.get("/api/audit-log?category=key")).json()["items"]
    assert items[0]["details"] == {"name": name}
    assert {entry["action"].split(".")[0] for entry in items} == {"key"}
