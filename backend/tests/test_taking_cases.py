import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog, Case, CaseHolder
from tests.conftest import API_KEY, signed_in
from tests.test_dashboard_api import HELD_AMOUNT, held_case

pytestmark = pytest.mark.usefixtures("seeded")

HOURS = timedelta(hours=2)


@pytest.fixture
def customer() -> str:
    return f"cust_{uuid4()}"


@pytest.fixture
async def case_id(client: AsyncClient, analyst: AsyncClient, customer: str) -> str:
    return await held_case(client, analyst, customer)


async def email(person: AsyncClient) -> str:
    found: str = (await person.get("/api/auth/me")).json()["email"]
    return found


async def take(person: AsyncClient, case_id: str, take_over_from: str | None = None) -> Any:
    body = {"take_over_from": take_over_from} if take_over_from else {}
    return await person.post(f"/api/cases/{case_id}/take", json=body)


async def read(person: AsyncClient, case_id: str) -> Any:
    response = await person.get(f"/api/cases/{case_id}")
    assert response.status_code == 200
    return response.json()


async def set_time_left(app: FastAPI, case_id: str, left: timedelta) -> None:
    async with AsyncSession(app.state.engine) as session, session.begin():
        customer = select(Case.customer_id).where(Case.id == case_id).scalar_subquery()
        await session.execute(
            update(CaseHolder)
            .where(CaseHolder.customer_id == customer)
            .values(taken_until=func.now() + left)
        )


async def actions(app: FastAPI, case_id: str) -> list[tuple[str, dict[str, Any]]]:
    async with AsyncSession(app.state.engine) as session:
        entries = await session.scalars(
            select(AuditLog).where(AuditLog.target_id == case_id).order_by(AuditLog.created_at)
        )
        return [(entry.action, entry.details) for entry in entries]


def time_left(case: Any) -> timedelta:
    return datetime.fromisoformat(case["taken_until"]) - datetime.now(UTC)


async def test_everyone_sees_who_has_a_case(
    app: FastAPI, analyst: AsyncClient, admin: AsyncClient, case_id: str, customer: str
) -> None:
    before = await read(admin, case_id)
    assert (before["taken_by"], before["taken_until"]) == (None, None)

    response = await take(analyst, case_id)
    assert response.status_code == 200
    me = await email(analyst)
    for case in (response.json(), await read(admin, case_id)):
        assert (case["status"], case["taken_by"]) == ("open", me)
        assert HOURS - timedelta(minutes=1) < time_left(case) <= HOURS

    given_back = (await analyst.post(f"/api/cases/{case_id}/give-back")).json()
    assert (given_back["taken_by"], given_back["taken_until"]) == (None, None)
    assert (await read(admin, case_id))["taken_by"] is None

    payment = {"customer_id": customer, "amount_paise": HELD_AMOUNT, "outcome": "hold"}
    assert await actions(app, case_id) == [
        ("case.taken", {**payment, "cases": 1}),
        ("case.given_back", {**payment, "cases": 1}),
    ]


async def test_taking_a_case_again_changes_nothing(
    app: FastAPI, analyst: AsyncClient, case_id: str
) -> None:
    first = (await take(analyst, case_id)).json()
    again = await take(analyst, case_id)
    assert again.status_code == 200
    assert again.json()["taken_until"] == first["taken_until"]
    assert len(await actions(app, case_id)) == 1


async def test_two_people_at_once_only_one_gets_it(
    app: FastAPI, analyst: AsyncClient, admin: AsyncClient, case_id: str
) -> None:
    people = [analyst, admin]
    responses = await asyncio.gather(*(take(person, case_id) for person in people))
    codes = [response.status_code for response in responses]
    assert sorted(codes) == [200, 409]
    winner = await email(people[codes.index(200)])
    assert (await read(admin, case_id))["taken_by"] == winner
    # The other one is told who was first.
    assert winner in responses[codes.index(409)].json()["detail"]
    assert len(await actions(app, case_id)) == 1


async def test_only_the_person_who_has_a_case_decides(
    app: FastAPI, analyst: AsyncClient, admin: AsyncClient, case_id: str
) -> None:
    await take(analyst, case_id)
    for action in ("approve", "reject"):
        refused = await admin.post(f"/api/cases/{case_id}/{action}")
        assert refused.status_code == 409
        assert await email(analyst) in refused.json()["detail"]
    assert (await read(admin, case_id))["status"] == "open"

    decided = (await analyst.post(f"/api/cases/{case_id}/reject")).json()
    assert (decided["status"], decided["resolved_by"]) == ("rejected", await email(analyst))
    assert (decided["taken_by"], decided["taken_until"]) == (None, None)
    assert [action for action, _ in await actions(app, case_id)] == ["case.taken", "case.rejected"]


async def test_deciding_and_taking_at_once(
    analyst: AsyncClient, admin: AsyncClient, case_id: str
) -> None:
    decided, taken = await asyncio.gather(
        analyst.post(f"/api/cases/{case_id}/approve"), take(admin, case_id)
    )
    assert sorted([decided.status_code, taken.status_code]) == [200, 409]
    case = await read(admin, case_id)
    if decided.status_code == 200:
        assert (case["status"], case["taken_by"]) == ("approved", None)
    else:
        assert (case["status"], case["taken_by"]) == ("open", await email(admin))


async def test_taking_over_names_the_person(
    app: FastAPI, analyst: AsyncClient, admin: AsyncClient, case_id: str
) -> None:
    await take(analyst, case_id)
    first = await email(analyst)
    await set_time_left(app, case_id, timedelta(minutes=5))
    assert (await take(admin, case_id, "someone.else@example.com")).status_code == 409
    assert (await read(admin, case_id))["taken_by"] == first

    taken_over = await take(admin, case_id, first)
    assert taken_over.status_code == 200
    assert taken_over.json()["taken_by"] == await email(admin)
    assert time_left(taken_over.json()) > HOURS - timedelta(minutes=1)
    action, details = (await actions(app, case_id))[-1]
    assert (action, details["from"]) == ("case.taken_over", first)

    # The first person doesn't have it any more.
    given_back = await analyst.post(f"/api/cases/{case_id}/give-back")
    assert given_back.status_code == 409
    assert (await analyst.post(f"/api/cases/{case_id}/approve")).status_code == 409

    # Someone whose page still showed the first person is told who has it now.
    async with signed_in(app, "analyst") as late:
        refused = await take(late, case_id, first)
    assert refused.status_code == 409
    assert await email(admin) in refused.json()["detail"]
    assert (await read(admin, case_id))["taken_by"] == await email(admin)


async def test_notes_restart_the_time_of_the_person_who_has_it(
    app: FastAPI, analyst: AsyncClient, admin: AsyncClient, case_id: str
) -> None:
    await take(analyst, case_id)
    await set_time_left(app, case_id, timedelta(minutes=5))

    path = f"/api/cases/{case_id}/notes"
    noted = await admin.post(path, json={"body": "I know this customer."})
    assert noted.status_code == 201
    assert noted.json()["taken_by"] == await email(analyst)
    assert time_left(noted.json()) <= timedelta(minutes=5)

    noted = await analyst.post(path, json={"body": "Called the customer."})
    assert HOURS - timedelta(minutes=1) < time_left(noted.json()) <= HOURS
    assert (await read(admin, case_id))["taken_until"] == noted.json()["taken_until"]


async def test_a_forgotten_case_is_free_again(
    app: FastAPI, analyst: AsyncClient, admin: AsyncClient, case_id: str
) -> None:
    await take(analyst, case_id)
    await set_time_left(app, case_id, timedelta(seconds=-1))
    case = await read(admin, case_id)
    assert (case["taken_by"], case["taken_until"]) == (None, None)
    assert (await analyst.post(f"/api/cases/{case_id}/give-back")).status_code == 409

    # A late note doesn't take it back.
    noted = await analyst.post(f"/api/cases/{case_id}/notes", json={"body": "Late."})
    assert noted.json()["taken_by"] is None

    # Nobody has to be named, and it isn't a takeover.
    assert (await take(admin, case_id)).json()["taken_by"] == await email(admin)
    assert (await actions(app, case_id))[-1][0] == "case.taken"
    await set_time_left(app, case_id, timedelta(seconds=-1))
    assert (await analyst.post(f"/api/cases/{case_id}/approve")).status_code == 200


async def test_cases_of_a_disabled_person_are_free_at_once(
    app: FastAPI, admin: AsyncClient, case_id: str
) -> None:
    async with signed_in(app, "analyst") as leaver:
        await take(leaver, case_id)
        person = (await leaver.get("/api/auth/me")).json()["id"]
        assert (await admin.post(f"/api/staff/{person}/disable")).status_code == 200
        assert (await take(leaver, case_id)).status_code == 401
    assert (await read(admin, case_id))["taken_by"] is None
    assert (await admin.post(f"/api/cases/{case_id}/reject")).status_code == 200


async def test_a_decision_that_fails_keeps_the_case(
    analyst: AsyncClient, case_id: str, customer: str
) -> None:
    await take(analyst, case_id)
    assert (await analyst.post(f"/api/accounts/{customer}/stop-payments")).status_code < 300
    assert (await analyst.post(f"/api/cases/{case_id}/approve")).status_code == 409
    case = await read(analyst, case_id)
    assert (case["status"], case["taken_by"]) == ("open", await email(analyst))


async def test_closed_and_unknown_cases_cannot_be_taken(
    analyst: AsyncClient, admin: AsyncClient, case_id: str
) -> None:
    await admin.post(f"/api/cases/{case_id}/approve")
    for path in ("take", "give-back"):
        closed = await analyst.post(f"/api/cases/{case_id}/{path}", json={})
        assert closed.status_code == 409
        assert "already resolved" in closed.json()["detail"]
        assert (await analyst.post(f"/api/cases/{uuid4()}/{path}", json={})).status_code == 404


@pytest.mark.parametrize("path", ["take", "give-back"])
async def test_only_staff_can_take_cases(client: AsyncClient, case_id: str, path: str) -> None:
    url = f"/api/cases/{case_id}/{path}"
    assert (await client.post(url, json={})).status_code == 401
    with_key = await client.post(url, json={}, headers={"X-API-Key": API_KEY})
    assert with_key.status_code == 401


@pytest.mark.parametrize(
    "body", [{"take_over_from": 1}, {"take_over_from": "x" * 321}, {"hours": 24}, []]
)
async def test_invalid_requests_are_refused(analyst: AsyncClient, case_id: str, body: Any) -> None:
    assert (await analyst.post(f"/api/cases/{case_id}/take", json=body)).status_code == 422
    assert (await read(analyst, case_id))["taken_by"] is None
