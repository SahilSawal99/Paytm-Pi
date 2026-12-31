"""Changes to rules that another admin has to approve."""

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog, RuleChange
from tests.conftest import signed_in
from tests.test_dashboard_api import send
from tests.test_payment_reviews import report
from tests.test_rule_history import exactly, history
from tests.test_rules_api import new_rule

pytestmark = pytest.mark.usefixtures("seeded")

WHY = "Thieves stay below the limit"


@pytest.fixture(autouse=True)
def approvals(app: FastAPI) -> None:
    app.state.settings = app.state.settings.model_copy(update={"rule_approvals": True})


@pytest.fixture
async def other(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with signed_in(app, "admin") as client:
        yield client


@pytest.fixture
def amount() -> int:
    """Nobody else pays this, and it is too small for any of the starter rules."""
    return 100_000 + uuid4().int % 1_000_000


class SavedRule:
    def __init__(self, id: str, body: dict[str, Any]) -> None:
        self.id = id
        self.path = f"/api/rules/{id}"
        self.body = body

    async def edit(self, who: AsyncClient, version: int, **changes: Any) -> Response:
        body = self.body | {"version": version, "reason": WHY} | changes
        return await who.put(self.path, json={k: v for k, v in body.items() if v is not None})

    async def turn(self, who: AsyncClient, enabled: bool, **options: Any) -> Response:
        body = {"enabled": enabled, "reason": WHY} | options
        return await who.patch(f"{self.path}/status", json=body)

    async def changes(self, who: AsyncClient) -> list[dict[str, Any]]:
        response = await who.get(f"{self.path}/changes")
        assert response.status_code == 200, response.text
        found: list[dict[str, Any]] = response.json()
        return found

    async def now(self, who: AsyncClient) -> dict[str, Any]:
        found: dict[str, Any] = (await who.get(self.path)).json()
        return found


async def saved(who: AsyncClient, *, on: bool = False, **changes: Any) -> SavedRule:
    """A rule that is off, or on without approval."""
    body = new_rule(**changes)
    options = {"enabled": on, "apply_now": on} | ({"reason": "To start with"} if on else {})
    response = await who.post("/api/rules", json=body | options)
    assert response.status_code == 201, response.text
    assert response.json()["enabled"] is on
    return SavedRule(response.json()["id"], body)


async def asked(who: AsyncClient) -> tuple[SavedRule, str]:
    """A rule that is off, and a change that waits to turn it on."""
    rule = await saved(who)
    assert (await rule.turn(who, True)).status_code == 202
    return rule, (await rule.changes(who))[0]["id"]


async def decide(who: AsyncClient, change: str, what: str, reason: str | None = None) -> Response:
    body = {"json": {"reason": reason}} if reason else {}
    return await who.post(f"/api/rule-changes/{change}/{what}", **body)  # type: ignore[arg-type]


async def email(who: AsyncClient) -> str:
    return str((await who.get("/api/auth/me")).json()["email"])


async def test_an_approved_change_counts_from_the_next_payment(
    app: FastAPI, client: AsyncClient, admin: AsyncClient, other: AsyncClient, amount: int
) -> None:
    async def pay() -> str:
        await send(client, customer := f"cust_{uuid4()}", amount_paise=amount)
        found = (await admin.get(f"/api/transactions?customer_id={customer}")).json()["items"]
        return str(found[0]["outcome"])

    rule = await saved(admin, on=True, condition=exactly(amount), outcome="challenge")
    assert await pay() == "challenge"
    before = await rule.now(admin)

    response = await rule.edit(admin, 2, outcome="hold", name=f"Renamed {uuid4()}")
    assert (response.status_code, response.json()) == (202, before)
    assert await pay() == "challenge"
    assert await rule.now(admin) == before

    [change] = [c for c in await rule.changes(other) if c["status"] == "waiting"]
    assert change["before"] == {name: before[name] for name in change["before"]}
    assert change["after"] == change["before"] | {
        "outcome": "hold",
        "name": change["after"]["name"],
    }
    assert change["after"]["name"].startswith("Renamed")
    assert (change["asked_by"], change["reason"]) == (await email(admin), WHY)
    assert (change["mine"], change["applied_version"], change["decided_by"]) == (False, None, None)
    waits = [datetime.fromisoformat(change[at]) for at in ("created_at", "waits_until")]
    assert waits[1] - waits[0] == timedelta(days=7)
    assert change in (await other.get("/api/rule-changes")).json()

    assert (await decide(other, change["id"], "approve")).status_code == 204
    assert await pay() == "hold"
    after = await rule.now(admin)
    assert (after["version"], after["outcome"]) == (3, "hold")
    assert after["name"] == change["after"]["name"]
    assert change["id"] not in {c["id"] for c in (await other.get("/api/rule-changes")).json()}
    await rule.turn(admin, False, apply_now=True)

    async with AsyncSession(app.state.engine) as session:
        found = await session.scalars(select(AuditLog).where(AuditLog.target_id == rule.id))
        entries = {entry.action: entry for entry in found}
    question, answer = entries["rule.asked"], entries["rule.approved"]
    assert question.actor_id != answer.actor_id
    assert question.details["after"] == answer.details["after"] == change["after"]
    assert question.details["before"] == answer.details["before"] == change["before"]
    assert question.details["reason"] == answer.details["reason"] == WHY
    assert (question.details["version"], answer.details["version"]) == (2, 3)
    assert answer.details["asked_by"] == await email(admin)


async def test_what_needs_approval(admin: AsyncClient) -> None:
    """Only what affects payments."""
    rule = await saved(admin)
    # It's off, so nothing it says counts.
    assert (await rule.edit(admin, 1, outcome="block", reason=None)).status_code == 200
    assert (await rule.turn(admin, True)).status_code == 202
    assert (await rule.turn(admin, True, apply_now=True)).status_code == 200
    # Only described in another way.
    described = {"name": f"Test {uuid4()}", "category": "promo_abuse"}
    response = await rule.edit(admin, 3, outcome="block", reason=None, **described)
    assert (response.status_code, response.json()["version"]) == (200, 4)
    # The same as it is.
    assert (await rule.edit(admin, 4, outcome="block", reason=None, **described)).status_code == 200
    assert (await rule.turn(admin, True, reason=None)).status_code == 200
    assert (await rule.now(admin))["version"] == 4

    for change in ({"outcome": "hold"}, {"condition": exactly(1)}):
        body = {"outcome": "block"} | described | change
        assert (await rule.edit(admin, 4, **body)).status_code == 202, change
        waiting = (await rule.changes(admin))[0]
        assert (await decide(admin, waiting["id"], "withdraw")).status_code == 204
    assert (await rule.turn(admin, False)).status_code == 202
    assert (await rule.now(admin))["version"] == 4

    logins = {"all": [{"field": "failed_logins_30m", "op": "gte", "value": 10**6}]}
    rule = await saved(admin, on=True, condition=logins)
    assert (await rule.edit(admin, 2, event_type="login")).status_code == 202


async def test_a_new_rule_is_off_until_it_is_approved(
    admin: AsyncClient, other: AsyncClient
) -> None:
    body = new_rule()
    refused = await admin.post("/api/rules", json=body)
    assert (refused.status_code, "Say why" in refused.json()["detail"]) == (422, True)
    rule = (await admin.post("/api/rules", json=body | {"reason": WHY})).json()
    assert (rule["enabled"], rule["version"]) == (False, 1)
    [change] = await SavedRule(rule["id"], body).changes(admin)
    assert change["before"] | {"enabled": True} == change["after"]
    assert change["mine"] is True
    assert (await decide(other, change["id"], "approve")).status_code == 204
    versions = await history(admin, rule["id"])
    assert [(row["version"], row["enabled"], row["reason"]) for row in versions] == [
        (2, True, WHY),
        (1, False, None),
    ]
    # The change is by the person who wanted it.
    assert [row["changed_by"] for row in versions] == [await email(admin)] * 2
    approval = versions[0]["approval"]
    assert (approval["by"], approval["applied_first"]) == (await email(other), False)
    assert approval["at"] == versions[0]["created_at"]
    assert versions[1]["approval"] is None
    await admin.patch(
        f"/api/rules/{rule['id']}/status",
        json={"enabled": False, "reason": WHY, "apply_now": True},
    )


async def test_the_reason_is_checked(admin: AsyncClient) -> None:
    rule = await saved(admin)
    for reason in (None, "", "  ", "x" * 301, "two\nlines", 5):
        response = await admin.patch(
            f"{rule.path}/status", json={"enabled": True, "reason": reason}
        )
        assert response.status_code == 422, reason
        now = {"enabled": True, "reason": reason, "apply_now": True}
        assert (await admin.patch(f"{rule.path}/status", json=now)).status_code == 422, reason
    assert await rule.changes(admin) == []
    assert (await rule.turn(admin, True, reason=f"  {'x' * 300} ")).status_code == 202
    assert (await rule.changes(admin))[0]["reason"] == "x" * 300


async def test_nobody_decides_on_their_own_change(admin: AsyncClient, other: AsyncClient) -> None:
    rule, change = await asked(admin)
    for what in ("approve", "reject"):
        response = await decide(admin, change, what, "I say so")
        assert (response.status_code, response.json()["detail"]) == (
            403,
            "Another admin has to decide on your change.",
        )
    response = await decide(other, change, "withdraw")
    assert (response.status_code, "Only the person who asked" in response.text) == (403, True)
    assert (await rule.changes(admin))[0]["status"] == "waiting"
    assert (await rule.now(admin))["enabled"] is False


async def test_access(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, admin: AsyncClient, other: AsyncClient
) -> None:
    rule, change = await asked(admin)
    assert [c["id"] for c in await rule.changes(analyst)] == [change]
    assert change in {c["id"] for c in (await analyst.get("/api/rule-changes")).json()}
    assert (await client.get("/api/rule-changes")).status_code == 401
    assert (await client.get(f"{rule.path}/changes")).status_code == 401
    for what in ("approve", "reject", "withdraw"):
        assert (await decide(client, change, what, "No")).status_code == 401
        assert (await decide(analyst, change, what, "No")).status_code == 403
        elsewhere = await other.post(
            f"/api/rule-changes/{change}/{what}",
            json={"reason": "No"},
            headers={"Origin": "https://evil.example"},
        )
        assert elsewhere.status_code == 403
        assert (await decide(other, str(uuid4()), what, "No")).status_code == 404
        assert (await decide(other, "x", what, "No")).status_code == 422
    assert (await admin.get(f"/api/rules/{uuid4()}/changes")).status_code == 404
    assert (await rule.changes(admin))[0]["status"] == "waiting"


async def test_a_rejected_change_says_why(admin: AsyncClient, other: AsyncClient) -> None:
    rule, change = await asked(admin)
    assert (await decide(other, change, "reject")).status_code == 422
    assert (await decide(other, change, "reject", " ")).status_code == 422
    assert (await decide(other, change, "reject", "Too many genuine ones")).status_code == 204
    [found] = await rule.changes(admin)
    assert (found["status"], found["note"]) == ("rejected", "Too many genuine ones")
    assert (found["decided_by"], found["waits_until"]) == (await email(other), None)
    assert (await rule.now(admin))["version"] == 1
    for what in ("approve", "reject"):
        response = await decide(other, change, what, "Again")
        assert (response.status_code, "was rejected already" in response.text) == (409, True)
    assert (await decide(admin, change, "withdraw")).status_code == 409
    assert (await rule.turn(admin, True)).status_code == 202  # so it can be asked again


async def test_a_withdrawn_change_cannot_be_approved(
    admin: AsyncClient, other: AsyncClient
) -> None:
    rule, change = await asked(admin)
    assert (await decide(admin, change, "withdraw")).status_code == 204
    [found] = await rule.changes(admin)
    assert (found["status"], found["decided_by"]) == ("withdrawn", None)
    response = await decide(other, change, "approve")
    assert (response.status_code, "has withdrawn" in response.text) == (409, True)


async def test_one_change_waits_at_a_time(admin: AsyncClient, other: AsyncClient) -> None:
    rule, change = await asked(admin)
    for who in (admin, other):
        response = await rule.turn(who, True)
        assert (response.status_code, "decided first" in response.text) == (409, True)
    assert [c["id"] for c in await rule.changes(admin)] == [change]


@pytest.mark.parametrize("who", ["the same admin", "another one"])
async def test_a_change_to_the_rule_ends_what_waits(
    admin: AsyncClient, other: AsyncClient, who: str
) -> None:
    """Or someone could approve another rule than the one they saw."""
    rule, change = await asked(admin)
    editor = admin if who == "the same admin" else other
    assert (await rule.edit(editor, 1, outcome="block")).status_code == 200
    assert (await rule.changes(admin))[0]["status"] == "outdated"
    response = await decide(other, change, "approve")
    assert (response.status_code, "changed in the meantime" in response.text) == (409, True)
    assert (await rule.now(admin))["enabled"] is False


async def test_a_change_waits_for_seven_days(
    app: FastAPI, admin: AsyncClient, other: AsyncClient
) -> None:
    rule, change = await asked(admin)

    async def make_older(**age: int) -> None:
        async with AsyncSession(app.state.engine) as session, session.begin():
            await session.execute(
                update(RuleChange)
                .where(RuleChange.id == change)
                .values(created_at=func.now() - timedelta(**age))
            )

    await make_older(days=6, hours=23)
    assert (await rule.changes(admin))[0]["status"] == "waiting"
    await make_older(days=7, minutes=1)
    [found] = await rule.changes(admin)
    assert (found["status"], found["waits_until"]) == ("expired", None)
    ended = datetime.fromisoformat(found["closed_at"])
    assert timedelta(0) < datetime.now(UTC) - ended < timedelta(minutes=2)
    assert change not in {c["id"] for c in (await admin.get("/api/rule-changes")).json()}
    for who, what in ((other, "approve"), (other, "reject"), (admin, "withdraw")):
        response = await decide(who, change, what, "Too late")
        assert (response.status_code, "more than 7 days" in response.text) == (409, True)

    # A new one takes its place, and what happened to the old one stays the same.
    assert (await rule.turn(admin, True)).status_code == 202
    assert [c["status"] for c in await rule.changes(admin)] == ["waiting", "expired"]
    assert (await rule.changes(admin))[1] == found


async def test_a_change_that_ran_out_stays_that_way(app: FastAPI, admin: AsyncClient) -> None:
    rule, change = await asked(admin)
    async with AsyncSession(app.state.engine) as session, session.begin():
        await session.execute(
            update(RuleChange)
            .where(RuleChange.id == change)
            .values(created_at=func.now() - timedelta(days=9))
        )
    [found] = await rule.changes(admin)
    assert (await rule.edit(admin, 1, outcome="block")).status_code == 200
    assert await rule.changes(admin) == [found]


async def test_an_emergency_change_counts_at_once_and_stays_marked(
    app: FastAPI, admin: AsyncClient, other: AsyncClient
) -> None:
    rule, waiting = await asked(other)
    assert (await rule.turn(admin, True, apply_now=True, reason="Attack")).status_code == 200
    assert (await rule.now(admin))["enabled"] is True

    change, before = await rule.changes(admin)
    assert (before["id"], before["status"]) == (waiting, "outdated")
    assert (change["status"], change["applied_first"]) == ("unapproved", True)
    assert (change["applied_version"], change["reason"]) == (2, "Attack")
    assert (change["closed_at"], change["waits_until"]) == (None, None)
    assert change["id"] in {c["id"] for c in (await other.get("/api/rule-changes")).json()}
    latest = (await history(admin, rule.id))[0]
    assert (latest["changed_by"], latest["reason"]) == (await email(admin), "Attack")
    assert latest["approval"] == {
        "by": None,
        "at": None,
        "applied_first": True,
        "maybe_one_person": None,
    }

    assert (await decide(admin, change["id"], "approve")).status_code == 403
    for who, what in ((other, "reject"), (admin, "withdraw")):
        response = await decide(who, change["id"], what, "No")
        assert (response.status_code, "counts already" in response.text) == (409, True)

    # It comes before newer ones that are closed.
    assert (await rule.turn(other, False)).status_code == 202
    newer = (await rule.changes(other))[0]
    assert (await decide(other, newer["id"], "withdraw")).status_code == 204
    assert [c["id"] for c in await rule.changes(admin)] == [change["id"], newer["id"], waiting]

    # It stays marked, also after the next change.
    assert (await rule.turn(admin, False, apply_now=True)).status_code == 200
    assert [c["status"] for c in await rule.changes(admin)][:2] == ["unapproved"] * 2
    assert (await decide(other, change["id"], "approve")).status_code == 204
    assert (await rule.now(admin))["version"] == 3  # looking at it changes nothing
    second = (await history(admin, rule.id))[1]["approval"]
    assert (second["by"], second["applied_first"]) == (await email(other), True)
    assert second["at"] is not None

    async with AsyncSession(app.state.engine) as session:
        entries = await session.execute(
            select(AuditLog.action, AuditLog.details)
            .where(AuditLog.target_id == rule.id)
            .order_by(AuditLog.id)
        )
        found = [(action, details) for action, details in entries]
    assert [action for action, _ in found] == [
        "rule.created",
        "rule.asked",
        "rule.enabled",
        "rule.asked",
        "rule.withdrawn",
        "rule.disabled",
        "rule.looked_at",
    ]
    assert found[2][1]["without_approval"] is True
    assert (found[-1][1]["checked_version"], found[-1][1]["asked_by"]) == (2, await email(admin))


@pytest.mark.parametrize("how", ["disabled", "analyst"])
async def test_a_change_ends_with_its_admin(
    admin: AsyncClient, other: AsyncClient, how: str
) -> None:
    rule, change = await asked(admin)
    person = (await admin.get("/api/auth/me")).json()["id"]
    if how == "disabled":
        assert (await other.post(f"/api/staff/{person}/disable")).status_code == 200
        assert (await other.post(f"/api/staff/{person}/enable")).status_code == 200
    else:
        for role in ("analyst", "admin"):
            response = await other.patch(f"/api/staff/{person}/role", json={"role": role})
            assert response.status_code == 200
    # Also now that they are back, because someone had a reason.
    assert (await rule.changes(other))[0]["status"] == "left"
    response = await decide(other, change, "approve")
    assert (response.status_code, "no longer an admin" in response.text) == (409, True)


async def test_two_admins_approve_at_the_same_moment(
    app: FastAPI, admin: AsyncClient, other: AsyncClient
) -> None:
    rule, change = await asked(admin)
    async with signed_in(app, "admin") as third:
        answers = await asyncio.gather(*(decide(who, change, "approve") for who in (other, third)))
    assert sorted(answer.status_code for answer in answers) == [204, 409]
    assert (await rule.now(admin))["version"] == 2


async def test_names_are_checked_when_asking_and_when_approving(
    admin: AsyncClient, other: AsyncClient
) -> None:
    rule, taken = await saved(admin, on=True), await saved(admin)
    name = f"Test {uuid4()}"
    refused = await rule.edit(admin, 2, outcome="block", name=taken.body["name"])
    assert (refused.status_code, "already uses this name" in refused.text) == (409, True)
    assert (await rule.edit(admin, 2, outcome="block", name=name)).status_code == 202
    await saved(admin, name=name)
    [change] = [c for c in await rule.changes(admin) if c["status"] == "waiting"]
    refused = await decide(other, change["id"], "approve")
    assert (refused.status_code, "already uses this name" in refused.text) == (409, True)
    assert (await rule.changes(admin))[0]["status"] == "waiting"  # so it can still be rejected
    assert (await decide(other, change["id"], "reject", "Taken")).status_code == 204


DAY = timedelta(days=1)


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ([], False),
        ([("asker", "staff.added", "approver", 29 * DAY)], True),
        ([("asker", "staff.added", "approver", 31 * DAY)], False),
        ([("approver", "staff.enabled", "asker", DAY)], True),
        ([("asker", "staff.role_changed", "approver", DAY)], True),
        ([("asker", "staff.disabled", "approver", DAY)], False),
        ([("third", "staff.added", "approver", DAY)], False),
        # Both have it from the same person, who may have used both.
        (
            [
                ("third", "staff.added", "approver", DAY),
                ("third", "password.reset", "asker", DAY),
            ],
            True,
        ),
        # Also through someone in between.
        ([("asker", "staff.added", "third", DAY), ("third", "staff.added", "approver", DAY)], True),
        ([(None, "password.reset", "approver", DAY)], False),  # with the command
        # Each gave the other a password, which must not go round for ever.
        (
            [
                ("third", "staff.added", "approver", DAY),
                ("approver", "password.reset", "third", DAY),
            ],
            False,
        ),
    ],
)
async def test_it_says_when_one_person_may_have_used_both_accounts(
    app: FastAPI,
    admin: AsyncClient,
    other: AsyncClient,
    analyst: AsyncClient,
    given: list[tuple[str | None, str, str, timedelta]],
    expected: bool,
) -> None:
    rule, change = await asked(admin)
    people = {"asker": admin, "approver": other, "third": analyst}
    async with AsyncSession(app.state.engine) as session, session.begin():
        ids = {
            name: UUID((await who.get("/api/auth/me")).json()["id"]) for name, who in people.items()
        }
        for giver, action, person, ago in given:
            session.add(
                AuditLog(
                    actor_id=ids[giver] if giver else None,
                    action=action,
                    target_type="user",
                    target_id=ids[person],
                    details={"after": "admin"} if action == "staff.role_changed" else {},
                    created_at=datetime.now(UTC) - ago,
                )
            )
    # Whoever can approve it hears that first. Others can't say yet who will.
    assert (await rule.changes(other))[0]["maybe_one_person"] is expected
    everything = {row["id"]: row for row in (await other.get("/api/rule-changes")).json()}
    assert everything[change]["maybe_one_person"] is expected
    for who in (admin, analyst):
        assert (await rule.changes(who))[0]["maybe_one_person"] is None
    assert (await decide(other, change, "approve")).status_code == 204
    assert (await rule.changes(admin))[0]["maybe_one_person"] is expected
    assert (await history(admin, rule.id))[0]["approval"]["maybe_one_person"] is expected

    # The same for a change that counts already, before anyone has looked at it.
    await rule.turn(admin, False, apply_now=True)
    assert (await rule.changes(other))[0]["maybe_one_person"] is expected
    assert (await rule.changes(admin))[0]["maybe_one_person"] is None


async def test_resetting_the_askers_password_shows(admin: AsyncClient, other: AsyncClient) -> None:
    """With what the staff page really records."""
    rule, change = await asked(admin)
    me = (await admin.get("/api/auth/me")).json()["id"]
    assert (await other.post(f"/api/staff/{me}/password")).status_code == 200
    assert (await decide(other, change, "approve")).status_code == 204
    assert (await rule.changes(other))[0]["maybe_one_person"] is True
    await rule.turn(other, False, apply_now=True)


async def test_without_approvals_a_change_counts_at_once(app: FastAPI, admin: AsyncClient) -> None:
    app.state.settings = app.state.settings.model_copy(update={"rule_approvals": False})
    body = new_rule(reason="New")
    rule = SavedRule((await admin.post("/api/rules", json=body)).json()["id"], new_rule())
    assert (await rule.edit(admin, 1, reason=None)).status_code == 200
    assert (await rule.turn(admin, False, apply_now=True)).status_code == 200
    versions = await history(admin, rule.id)
    assert [(row["enabled"], row["reason"]) for row in versions] == [
        (False, WHY),
        (True, None),
        (True, "New"),
    ]
    assert [row["approval"] for row in versions] == [None] * 3
    assert await rule.changes(admin) == []


async def test_the_form_knows_whether_someone_can_approve(
    app: FastAPI, admin: AsyncClient, analyst: AsyncClient
) -> None:
    options = (await admin.get("/api/rule-fields")).json()
    assert options["approvals"] is True
    async with signed_in(app, "admin"):
        more = (await admin.get("/api/rule-fields")).json()
        assert more["other_admins"] == options["other_admins"] + 1
        # An analyst is none of them.
        assert (await analyst.get("/api/rule-fields")).json()["other_admins"] == (
            more["other_admins"] + 1
        )
    app.state.settings = app.state.settings.model_copy(update={"rule_approvals": False})
    assert (await admin.get("/api/rule-fields")).json()["approvals"] is False


async def test_the_effect_of_turning_a_rule_off(
    client: AsyncClient, admin: AsyncClient, amount: int
) -> None:
    rule = await saved(admin, on=True, condition=exactly(amount), outcome="hold")
    for verdict in ("fraud", "genuine"):
        decision = await send(client, f"cust_{uuid4()}", amount_paise=amount)
        await report(client, decision, verdict)
    logic = {name: rule.body[name] for name in ("event_type", "condition", "outcome")}
    test = logic | {"rule_id": rule.id, "range": "24h"}

    as_it_is = (await admin.post("/api/rules/test", json=test)).json()
    assert (as_it_is["matched"], as_it_is["changed"]) == (2, 0)
    without = (await admin.post("/api/rules/test", json=test | {"enabled": False})).json()
    assert (without["matched"], without["changed"], without["case_change"]) == (2, 2, -2)
    assert [(c["before"], c["after"], c["events"]) for c in without["changes"]] == [
        ("hold", "allow", 2)
    ]
    assert without["verdicts"]["fraud_released"] == {"payments": 1, "amount_paise": amount}
    limits = test | {"condition_index": 0, "enabled": False}
    assert (await admin.post("/api/rules/limits", json=limits)).status_code == 422
    await rule.turn(admin, False, apply_now=True)
