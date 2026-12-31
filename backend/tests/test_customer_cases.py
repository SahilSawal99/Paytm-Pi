"""Staff work on all of a customer's open cases together."""

import asyncio
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog, Case
from app.services import cases as service
from tests.conftest import API_KEY, signed_in
from tests.test_accounts import new_account
from tests.test_dashboard_api import HELD_AMOUNT
from tests.test_held_payments import (
    answer,
    blocked,
    case_of,
    held,
    holding_case,
    set_time_left,
)
from tests.test_payment_reviews import history
from tests.test_payment_stops import still_waiting, stop
from tests.test_taking_cases import email, read, take
from tests.test_taking_cases import set_time_left as set_holders_time_left

pytestmark = pytest.mark.usefixtures("seeded")

HOUR = timedelta(hours=1)
DAY = timedelta(days=1)


@pytest.fixture
def customer() -> str:
    return new_account()


async def held_cases(client: AsyncClient, staff: AsyncClient, customer: str, count: int) -> Any:
    """The IDs of the decisions, and of their cases."""
    decisions = [await held(client, customer) for _ in range(count)]
    return decisions, [await case_of(staff, decision) for decision in decisions]


async def waiting(staff: AsyncClient, *customers: str, **filters: str) -> list[dict[str, Any]]:
    """These customers' lines in the list. Other tests' customers are in it too."""
    found: list[dict[str, Any]] = []
    page = 1
    while True:
        params = {**filters, "page": str(page), "page_size": "100"}
        response = await staff.get("/api/cases/waiting", params=params)
        assert response.status_code == 200, response.text
        body = response.json()
        found += [item for item in body["items"] if item["customer_id"] in customers]
        if page * 100 >= body["total"]:
            return found
        page += 1


async def names(staff: AsyncClient, *customers: str, **filters: str) -> list[str]:
    return [item["customer_id"] for item in await waiting(staff, *customers, **filters)]


async def reject(staff: AsyncClient, *case_ids: str) -> Response:
    return await staff.post("/api/cases/reject", json={"case_ids": case_ids})


async def statuses(staff: AsyncClient, *case_ids: str) -> list[str]:
    return [(await read(staff, case_id))["status"] for case_id in case_ids]


# --- The list ---


async def test_one_line_for_each_customer(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    stopped = await blocked(client, analyst, customer, amount_paise=100)
    decisions, cases = await held_cases(client, analyst, customer, 3)
    # The second one runs out first.
    await set_time_left(app, decisions[1], HOUR)
    [line] = await waiting(analyst, customer)
    first = await read(analyst, await case_of(analyst, stopped))
    urgent = await read(analyst, cases[1])
    assert line == {
        "customer_id": customer,
        "case_id": cases[1],
        "held": 3,
        "blocked": 1,
        "amount_paise": 3 * HELD_AMOUNT + 100,
        "rules": sorted({first["transaction"]["reasons"][0]["rule"]} | {await rule_of(urgent)}),
        "created_at": first["created_at"],
        "decide_by": urgent["decide_by"],
        "taken_by": None,
    }

    # Closed and expired ones don't count.
    await analyst.post(f"/api/cases/{cases[0]}/reject")
    await set_time_left(app, decisions[1], -HOUR)
    [line] = await waiting(analyst, customer)
    assert (line["held"], line["blocked"], line["case_id"]) == (1, 1, cases[2])
    assert line["amount_paise"] == HELD_AMOUNT + 100

    await reject(analyst, cases[2], await case_of(analyst, stopped))
    assert await waiting(analyst, customer) == []


async def rule_of(case: Any) -> str:
    rule: str = case["transaction"]["reasons"][0]["rule"]
    return rule


async def test_the_shortest_time_left_comes_first(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient
) -> None:
    only_blocked, later, soon, both = [new_account() for _ in range(4)]
    await blocked(client, analyst, only_blocked)
    await blocked(client, analyst, both)
    left = {later: 3 * HOUR, soon: HOUR, both: 2 * HOUR}
    for customer, time in left.items():
        await set_time_left(app, await held(client, customer), time)
    everyone = (only_blocked, later, soon, both)
    assert await names(analyst, *everyone) == [soon, both, later, only_blocked]
    # A customer with both kinds is found with either filter, and still shown with everything.
    assert await names(analyst, *everyone, outcome="hold") == [soon, both, later]
    assert await names(analyst, *everyone, outcome="block") == [both, only_blocked]
    for outcome in ("hold", "block"):
        [line] = await waiting(analyst, both, outcome=outcome)
        assert (line["held"], line["blocked"]) == (1, 1)


async def test_finding_customers_by_who_has_their_cases(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, admin: AsyncClient
) -> None:
    mine, theirs, forgotten, free = everyone = [new_account() for _ in range(4)]
    cases = {name: (await held_cases(client, analyst, name, 2))[1] for name in everyone}
    await take(analyst, cases[mine][0])
    await take(admin, cases[theirs][1])
    await take(analyst, cases[forgotten][0])
    await set_holders_time_left(app, cases[forgotten][0], -timedelta(seconds=1))

    assert sorted(await names(analyst, *everyone, taken="me")) == [mine]
    assert sorted(await names(analyst, *everyone, taken="nobody")) == sorted([forgotten, free])
    assert await names(analyst, *everyone, taken="nobody", outcome="block") == []
    shown = {line["customer_id"]: line["taken_by"] for line in await waiting(analyst, *everyone)}
    assert shown == {
        mine: await email(analyst),
        theirs: await email(admin),
        forgotten: None,
        free: None,
    }


async def test_pages_and_totals_count_customers(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient
) -> None:
    async def total() -> tuple[int, int, int]:
        listed = (await analyst.get("/api/cases/waiting?page_size=1")).json()
        overview = (await analyst.get("/api/overview")).json()
        assert len(listed["items"]) <= 1
        return listed["total"], overview["waiting_customers"], overview["open_cases"]

    before = await total()
    # The one who has waited longest has the most time left, and nothing runs out for the first.
    customers = [new_account() for _ in range(3)]
    await blocked(client, analyst, customers[0])
    await blocked(client, analyst, customers[0])
    for customer, left in ((customers[1], 3 * HOUR), (customers[2], HOUR)):
        for decision in (await held_cases(client, analyst, customer, 2))[0]:
            await set_time_left(app, decision, left)
    assert await total() == (before[0] + 3, before[1] + 3, before[2] + 6)
    pages = [
        (await analyst.get(f"/api/cases/waiting?page_size=1&page={page}")).json()["items"]
        for page in range(1, before[0] + 4)
    ]
    found = [item["customer_id"] for [item] in pages]
    assert len(set(found)) == before[0] + 3
    # The order is the same as within a page.
    assert [name for name in found if name in customers] == customers[::-1]


@pytest.mark.parametrize("query", ["taken=them", "outcome=never", "page=0", "outcome=allow"])
async def test_wrong_filters_are_refused(analyst: AsyncClient, query: str) -> None:
    assert (await analyst.get(f"/api/cases/waiting?{query}")).status_code == 422


# --- The page of a case ---


async def test_a_case_shows_the_customers_others(
    app: FastAPI,
    client: AsyncClient,
    analyst: AsyncClient,
    admin: AsyncClient,
    customer: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stopped = await case_of(analyst, await blocked(client, analyst, customer))
    decisions, cases = await held_cases(client, analyst, customer, 5)
    await held(client, new_account())  # somebody else's
    this, later, soon, rejected, expired = cases
    await set_time_left(app, decisions[2], HOUR)
    await admin.post(f"/api/cases/{rejected}/reject")
    await set_time_left(app, decisions[4], -HOUR)

    async def others() -> list[tuple[str, str]]:
        return [(case["id"], case["status"]) for case in (await read(analyst, this))["others"]]

    # Open ones by time left, then the last ones that were closed. Time ran out an hour ago.
    found = [
        (soon, "open"),
        (later, "open"),
        (stopped, "open"),
        (rejected, "rejected"),
        (expired, "expired"),
    ]
    assert await others() == found
    [who] = [
        case["resolved_by"]
        for case in (await read(analyst, this))["others"]
        if case["id"] == rejected
    ]
    assert who == await email(admin)
    assert (await read(analyst, this))["open_cases"] == 4
    assert (await read(analyst, rejected))["open_cases"] == 4

    # What counts is when they were closed. An open one is shown however old it is.
    async with AsyncSession(app.state.engine) as session, session.begin():
        await session.execute(
            update(Case)
            .where(Case.id.in_([rejected, stopped]))
            .values(created_at=func.now() - timedelta(days=60))
        )
    assert await others() == found
    async with AsyncSession(app.state.engine) as session, session.begin():
        await session.execute(
            update(Case)
            .where(Case.id == rejected)
            .values(resolved_at=func.now() - timedelta(days=31))
        )
    await set_time_left(app, decisions[4], -31 * DAY)
    assert await others() == found[:3]
    await set_time_left(app, decisions[4], -29 * DAY)
    assert await others() == [*found[:3], (expired, "expired")]

    monkeypatch.setattr(service, "MOST_OPEN", 1)
    monkeypatch.setattr(service, "MOST_CLOSED", 0)
    assert await others() == found[:1]
    # Also if there are too many to list.
    assert (await read(analyst, this))["open_cases"] == 4


# --- Who has them ---


async def test_taking_one_takes_all_and_what_comes_in_later(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, admin: AsyncClient, customer: str
) -> None:
    _, [first, second] = await held_cases(client, analyst, customer, 2)
    _, [closed] = await held_cases(client, analyst, customer, 1)
    await analyst.post(f"/api/cases/{closed}/reject")
    other = await case_of(analyst, await held(client, new_account()))
    taken = await take(analyst, first)
    me = await email(analyst)
    assert [case["taken_by"] for case in taken.json()["others"]] == [me, None]
    _, [later] = await held_cases(client, analyst, customer, 1)
    for case in (first, second, later):
        assert (await read(admin, case))["taken_by"] == me
        for action in ("approve", "reject"):
            assert (await admin.post(f"/api/cases/{case}/{action}")).status_code == 409
    assert (await read(admin, other))["taken_by"] is None

    # Taking over and giving back are about all of them too.
    assert (await take(admin, later, me)).status_code == 200
    assert (await read(analyst, first))["taken_by"] == await email(admin)
    assert (await analyst.post(f"/api/cases/{first}/give-back")).status_code == 409
    assert (await admin.post(f"/api/cases/{second}/give-back")).status_code == 200
    assert [(await read(admin, case))["taken_by"] for case in (first, second, later)] == [None] * 3

    # The log says how many each time.
    async with AsyncSession(app.state.engine) as session:
        entries = await session.scalars(
            select(AuditLog)
            .where(AuditLog.target_id.in_([first, second, later]))
            .order_by(AuditLog.created_at)
        )
        assert [(entry.action, entry.details["cases"]) for entry in entries] == [
            ("case.taken", 2),
            ("case.taken_over", 3),
            ("case.given_back", 3),
        ]


async def test_two_people_who_start_from_different_cases(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, admin: AsyncClient
) -> None:
    for _ in range(5):
        _, cases = await held_cases(client, analyst, new_account(), 2)
        responses = await asyncio.gather(take(analyst, cases[0]), take(admin, cases[1]))
        assert sorted(response.status_code for response in responses) == [200, 409]
        winner = [analyst, admin][[r.status_code for r in responses].index(200)]
        assert (await read(analyst, cases[0]))["taken_by"] == await email(winner)


async def test_time_that_runs_out_while_waiting_counts(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, admin: AsyncClient, customer: str
) -> None:
    [decision], [case] = await held_cases(client, analyst, customer, 1)
    await take(analyst, case)
    await set_holders_time_left(app, case, timedelta(milliseconds=200))
    async with holding_case(app, decision):
        taking = asyncio.create_task(take(admin, case))
        assert await still_waiting(taking)
    assert (await taking).json()["taken_by"] == await email(admin)


async def test_deciding_on_one_keeps_the_rest(
    client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    _, [first, second, third] = await held_cases(client, analyst, customer, 3)
    await take(analyst, first)
    await analyst.post(f"/api/cases/{first}/approve")
    assert (await read(analyst, first))["taken_by"] is None
    assert (await read(analyst, second))["taken_by"] == await email(analyst)
    # Once all of them are decided, the next one is free for anyone.
    await reject(analyst, second, third)
    _, [later] = await held_cases(client, analyst, customer, 1)
    assert (await read(analyst, later))["taken_by"] is None


async def test_a_note_on_one_keeps_all_of_them(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    _, [first, second] = await held_cases(client, analyst, customer, 2)
    await take(analyst, first)
    await set_holders_time_left(app, first, timedelta(minutes=5))
    noted = await analyst.post(f"/api/cases/{second}/notes", json={"body": "Called them."})
    assert (await read(analyst, first))["taken_until"] == noted.json()["taken_until"]
    left = datetime.fromisoformat(noted.json()["taken_until"]) - datetime.now().astimezone()
    assert left > timedelta(minutes=110)


# --- Rejecting several ---


async def test_only_the_chosen_ones_are_rejected(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, customer: str
) -> None:
    stopped = await blocked(client, analyst, customer)
    decisions, cases = await held_cases(client, analyst, customer, 3)
    stopped_case = await case_of(analyst, stopped)
    # Their payments being stopped doesn't matter for this.
    await stop(client, customer)
    # It came in after the page was opened, so nobody has looked at it.
    unseen = cases.pop()
    response = await reject(analyst, stopped_case, *cases, cases[0])
    assert response.status_code == 200
    body = response.json()
    assert sorted(body["rejected"]) == sorted([stopped_case, *cases])
    assert body["left_out"] == []
    me = await email(analyst)
    for case_id in (stopped_case, *cases):
        case = await read(analyst, case_id)
        assert (case["status"], case["resolved_by"]) == ("rejected", me)
    assert await statuses(analyst, unseen) == ["open"]

    # Just as if they had been rejected one by one.
    for decision in decisions[:2]:
        assert await answer(client, decision) == ("rejected", False)
        assert await history(analyst, decision) == [("case", "fraud")]
    assert await answer(client, decisions[2]) == ("waiting", False)
    async with AsyncSession(app.state.engine) as session:
        entries = (
            await session.execute(
                select(AuditLog.target_id, AuditLog.action, AuditLog.details).where(
                    AuditLog.target_id.in_([stopped_case, *cases, unseen])
                )
            )
        ).all()
    assert sorted(str(entry.target_id) for entry in entries) == sorted([stopped_case, *cases])
    assert {entry.action for entry in entries} == {"case.rejected"}
    payment = {"customer_id": customer, "amount_paise": HELD_AMOUNT, "outcome": "hold"}
    assert sum(entry.details == payment for entry in entries) == 2


async def test_what_was_decided_just_before_is_left_out(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, admin: AsyncClient, customer: str
) -> None:
    decisions, cases = await held_cases(client, analyst, customer, 3)
    approved, expired, still_open = cases
    await admin.post(f"/api/cases/{approved}/approve")
    await set_time_left(app, decisions[1], -HOUR)
    body = (await reject(analyst, *cases)).json()
    assert body["rejected"] == [still_open]
    left_out = {case["id"]: (case["status"], case["resolved_by"]) for case in body["left_out"]}
    assert left_out == {approved: ("approved", await email(admin)), expired: ("expired", None)}
    assert await statuses(analyst, *cases) == ["approved", "expired", "rejected"]
    # It doesn't fail when nothing is left to reject.
    body = (await reject(analyst, *cases)).json()
    assert (body["rejected"], len(body["left_out"])) == ([], 3)


async def test_nothing_is_rejected_when_one_of_them_is_not_possible(
    client: AsyncClient, analyst: AsyncClient, admin: AsyncClient, customer: str
) -> None:
    _, cases = await held_cases(client, analyst, customer, 2)
    other = await case_of(analyst, await held(client, new_account()))
    refused = await reject(analyst, *cases, other)
    assert refused.status_code == 422
    assert "the same customer" in refused.json()["detail"]
    assert (await reject(analyst, *cases, str(uuid4()))).status_code == 404

    await take(admin, cases[1])
    refused = await reject(analyst, *cases)
    assert refused.status_code == 409
    assert await email(admin) in refused.json()["detail"]
    assert await statuses(analyst, *cases, other) == ["open"] * 3
    assert (await reject(admin, *cases)).status_code == 200


@pytest.mark.parametrize(
    "body", [{}, {"case_ids": []}, {"case_ids": ["x"]}, {"case_ids": [str(uuid4())] * 101}]
)
async def test_invalid_requests_are_refused(analyst: AsyncClient, body: Any) -> None:
    assert (await analyst.post("/api/cases/reject", json=body)).status_code == 422


async def test_only_staff_can_see_and_reject_them(client: AsyncClient) -> None:
    key = {"X-API-Key": API_KEY}
    for headers in ({}, key):
        assert (await client.get("/api/cases/waiting", headers=headers)).status_code == 401
        body = {"case_ids": [str(uuid4())]}
        refused = await client.post("/api/cases/reject", json=body, headers=headers)
        assert refused.status_code == 401


async def test_deciding_at_the_same_moment(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, admin: AsyncClient
) -> None:
    """Each is decided once, whoever is first, and nobody waits for someone who waits for them."""
    async with signed_in(app, "analyst") as third:
        for _ in range(5):
            decisions, cases = await held_cases(client, analyst, new_account(), 4)
            results: list[Any]
            async with asyncio.timeout(10):
                results = await asyncio.gather(
                    reject(analyst, *cases),
                    reject(admin, *reversed(cases)),
                    third.post(f"/api/cases/{cases[2]}/approve"),
                    *(answer(client, decision) for decision in decisions),
                )
            one, two, approved, *asked = results
            assert (one.status_code, two.status_code) == (200, 200)
            rejected = one.json()["rejected"] + two.json()["rejected"]
            went = approved.status_code == 200
            assert sorted(rejected) == sorted(c for c in cases if not (went and c == cases[2]))
            for _, go_ahead in asked[:2] + asked[3:]:
                assert go_ahead is False
            for case_id, decision in zip(cases, decisions, strict=True):
                status = (await read(analyst, case_id))["status"]
                assert status == ("rejected" if case_id in rejected else "approved")
                assert (await answer(client, decision))[0] == status
                assert len(await history(analyst, decision)) == 1
