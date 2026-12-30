"""Adding people to the staff, and changing what they may do."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack
from datetime import UTC, datetime, timedelta
from typing import Any, NamedTuple
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password
from app.models import AuditLog, StaffSession, User

OLD = "correct horse battery"
NEW = "one of my very own"


class Person(NamedTuple):
    id: UUID
    email: str
    client: AsyncClient

    @property
    def path(self) -> str:
        return f"/api/staff/{self.id}"

    async def sign_in(self, password: str) -> Response:
        self.client.cookies.clear()
        body = {"email": self.email, "password": password}
        return await self.client.post("/api/auth/login", json=body)

    async def signed_in(self) -> bool:
        return (await self.client.get("/api/auth/me")).status_code == 200


Hire = Callable[..., Awaitable[Person]]


@pytest.fixture
async def hire(app: FastAPI) -> AsyncIterator[Hire]:
    """Someone with a browser of their own, signed in unless they are disabled."""
    async with AsyncExitStack() as stack:

        async def add(role: str = "analyst", *, is_active: bool = True) -> Person:
            async with AsyncSession(app.state.engine, expire_on_commit=False) as session:
                user = User(
                    email=f"{uuid4()}@example.com",
                    password_hash=await hash_password(OLD),
                    role=role,
                    is_active=is_active,
                )
                session.add(user)
                await session.commit()
            client = AsyncClient(transport=ASGITransport(app), base_url="http://test")
            person = Person(user.id, user.email, await stack.enter_async_context(client))
            assert (await person.sign_in(OLD)).status_code == (200 if is_active else 401)
            return person

        yield add


@pytest.fixture
async def boss(hire: Hire) -> Person:
    return await hire("admin")


async def saved(app: FastAPI, person_id: UUID) -> User:
    async with AsyncSession(app.state.engine) as session:
        return await session.get_one(User, person_id)


async def sessions_of(app: FastAPI, person: Person) -> int:
    async with AsyncSession(app.state.engine) as session:
        query = select(func.count()).where(StaffSession.user_id == person.id)
        return await session.scalar(query) or 0


async def entries(app: FastAPI, email: str, prefix: str = "staff.") -> list[AuditLog]:
    async with AsyncSession(app.state.engine) as session:
        found = await session.scalars(
            select(AuditLog)
            .where(AuditLog.details["email"].astext == email, AuditLog.action.startswith(prefix))
            .order_by(AuditLog.created_at)
        )
        return list(found)


def changes(person: Person) -> list[tuple[str, str, dict[str, Any] | None]]:
    """Everything an admin can do to someone."""
    return [
        ("PATCH", f"{person.path}/role", {"role": "admin"}),
        ("POST", f"{person.path}/password", None),
        ("POST", f"{person.path}/disable", None),
        ("POST", f"{person.path}/enable", None),
    ]


async def test_a_new_person_gets_a_temporary_password(
    app: FastAPI, boss: Person, client: AsyncClient
) -> None:
    email = f"{uuid4()}@example.com"
    body = {"email": f"  {email.upper()} ", "role": "analyst"}
    response = await boss.client.post("/api/staff", json=body)
    assert response.status_code == 201
    assert response.headers["cache-control"] == "no-store"
    given = response.json()
    assert given["email"] == email
    left = datetime.fromisoformat(given["expires_at"]) - datetime.now(UTC)
    assert timedelta(days=2, hours=23) < left <= timedelta(days=3)

    sign_in = {"email": email, "password": given["password"]}
    signed_in = (await client.post("/api/auth/login", json=sign_in)).json()
    assert (signed_in["role"], signed_in["must_change_password"]) == ("analyst", True)
    own = {"current_password": given["password"], "new_password": NEW}
    assert (await client.post("/api/auth/password", json=own)).status_code == 204
    assert (await client.get("/api/cases")).status_code == 200
    assert (await client.get("/api/staff")).status_code == 403

    (added,) = await entries(app, email)
    assert (added.action, added.actor_id, str(added.target_id)) == (
        "staff.added",
        boss.id,
        signed_in["id"],
    )
    assert added.details == {"email": email, "role": "analyst"}


async def test_an_email_can_be_added_once(boss: Person, hire: Hire) -> None:
    there, disabled = await hire(), await hire(is_active=False)
    for email in (there.email, there.email.upper(), disabled.email, boss.email):
        body = {"email": email, "role": "admin"}
        response = await boss.client.post("/api/staff", json=body)
        assert response.status_code == 409
        assert "on the list already" in response.json()["detail"]
    assert await there.signed_in()
    assert (await there.sign_in(OLD)).json()["role"] == "analyst"


async def test_adding_someone_twice_at_the_same_moment(boss: Person) -> None:
    body = {"email": f"{uuid4()}@example.com", "role": "analyst"}
    tried = await asyncio.gather(*(boss.client.post("/api/staff", json=body) for _ in range(5)))
    assert sorted(response.status_code for response in tried) == [201, 409, 409, 409, 409]


@pytest.mark.parametrize(
    "email",
    [
        "",
        "someone",
        "@example.com",
        "someone@",
        "someone@example",
        "someone@example.",
        "someone@-example.com",
        "some one@example.com",
        "someone@example.com, other@example.com",
        "someone@example.com\nother@example.com",
        "some\u0000one@example.com",
        "s\u043emeone@example.com",  # a Cyrillic letter that looks the same
        "\u212aaren@example.com",  # a sign for Kelvin, which becomes an ordinary k
        "some\ud800one@example.com",  # half a character
        "x" * 243 + "@example.com",
        None,
        7,
    ],
)
async def test_an_invalid_email_is_refused(boss: Person, email: object) -> None:
    # The test client can't encode half a character itself.
    response = await boss.client.post(
        "/api/staff",
        content=json.dumps({"email": email, "role": "analyst"}),
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422


async def test_ordinary_emails_are_accepted(boss: Person) -> None:
    name = uuid4().hex
    longest = f"{name}{'x' * (254 - len(name) - len('@example.com'))}@example.com"
    for email in (f"{name}.o'neil+risk@mail.my-bank.co.in", f"{name}@123.example", longest):
        response = await boss.client.post("/api/staff", json={"email": email, "role": "analyst"})
        assert (response.status_code, response.json().get("email")) == (201, email)


@pytest.mark.parametrize("role", ["owner", "", None, "Admin"])
async def test_only_the_two_roles_exist(boss: Person, hire: Hire, role: object) -> None:
    person = await hire()
    body = {"email": f"{uuid4()}@example.com", "role": role}
    assert (await boss.client.post("/api/staff", json=body)).status_code == 422
    response = await boss.client.patch(f"{person.path}/role", json={"role": role})
    assert response.status_code == 422


async def test_the_list_shows_who_can_sign_in(app: FastAPI, boss: Person, hire: Hire) -> None:
    person, late, gone = await hire(), await hire(), await hire(is_active=False)
    for someone in (person, late):
        await boss.client.post(f"{someone.path}/password")
    async with AsyncSession(app.state.engine) as session, session.begin():
        await session.execute(
            update(User).where(User.id == late.id).values(password_expires_at=datetime.now(UTC))
        )

    response = await boss.client.get("/api/staff")
    assert response.status_code == 200
    everyone = response.json()
    by_email = {member["email"]: member for member in everyone}
    assert len(by_email) == len(everyone)
    assert set(by_email[boss.email]) == {
        "id",
        "email",
        "role",
        "is_active",
        "password_expires_at",
        "password_expired",
        "created_at",
    }
    assert (by_email[boss.email]["id"], by_email[boss.email]["role"]) == (str(boss.id), "admin")
    assert by_email[boss.email]["password_expires_at"] is None
    assert by_email[person.email]["password_expires_at"] is not None
    assert [by_email[one.email]["password_expired"] for one in (boss, person, late)] == [
        False,
        False,
        True,
    ]
    assert by_email[gone.email]["is_active"] is False
    # Whoever can sign in comes first, and then it goes by email.
    active = [member["is_active"] for member in everyone]
    assert active == sorted(active, reverse=True)
    mine = [email for email in by_email if email in {boss.email, person.email, late.email}]
    assert mine == sorted(mine)


async def test_a_new_role_counts_at_once(app: FastAPI, boss: Person, hire: Hire) -> None:
    person = await hire()
    assert (await person.client.get("/api/audit-log")).status_code == 403
    response = await boss.client.patch(f"{person.path}/role", json={"role": "admin"})
    assert (response.status_code, response.json()["role"]) == (200, "admin")
    # Without signing in again.
    assert (await person.client.get("/api/audit-log")).status_code == 200
    await boss.client.patch(f"{person.path}/role", json={"role": "analyst"})
    assert (await person.client.get("/api/audit-log")).status_code == 403
    # Nothing left to change, so there is nothing to record.
    again = await boss.client.patch(f"{person.path}/role", json={"role": "analyst"})
    assert again.status_code == 200

    up, down = await entries(app, person.email)
    assert (up.action, up.actor_id, up.target_id) == ("staff.role_changed", boss.id, person.id)
    assert up.details == {"email": person.email, "before": "analyst", "after": "admin"}
    assert down.details == {"email": person.email, "before": "admin", "after": "analyst"}


async def test_a_reset_replaces_the_password(app: FastAPI, boss: Person, hire: Hire) -> None:
    person = await hire()
    response = await boss.client.post(f"{person.path}/password")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert not await person.signed_in()
    assert (await person.sign_in(OLD)).status_code == 401
    signed_in = await person.sign_in(response.json()["password"])
    assert signed_in.json()["must_change_password"] is True

    (reset,) = await entries(app, person.email, "password.")
    assert (reset.action, reset.actor_id) == ("password.reset", boss.id)
    assert reset.details == {"email": person.email}


async def test_disabling_ends_all_access(app: FastAPI, boss: Person, hire: Hire) -> None:
    person = await hire()
    response = await boss.client.post(f"{person.path}/disable")
    assert (response.status_code, response.json()["is_active"]) == (200, False)
    assert not await person.signed_in()
    assert await sessions_of(app, person) == 0
    refused = await person.sign_in(OLD)
    assert refused.json() == {"detail": "The email or password is incorrect."}

    assert (await boss.client.post(f"{person.path}/disable")).status_code == 200
    reset = await boss.client.post(f"{person.path}/password")
    assert reset.status_code == 409
    assert "Enable them instead" in reset.json()["detail"]
    (disabled,) = await entries(app, person.email)
    assert (disabled.action, disabled.actor_id) == ("staff.disabled", boss.id)


async def test_enabling_gives_a_new_password(app: FastAPI, boss: Person, hire: Hire) -> None:
    person = await hire("admin")
    old_cookies = dict(person.client.cookies)
    await boss.client.post(f"{person.path}/disable")
    # While they are out, their role can already be made smaller.
    await boss.client.patch(f"{person.path}/role", json={"role": "analyst"})
    response = await boss.client.post(f"{person.path}/enable")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"

    # Neither the cookie nor the password from before works.
    person.client.cookies.update(old_cookies)
    assert not await person.signed_in()
    assert (await person.sign_in(OLD)).status_code == 401
    signed_in = (await person.sign_in(response.json()["password"])).json()
    assert (signed_in["role"], signed_in["must_change_password"]) == ("analyst", True)

    # A second admin who still sees them as disabled doesn't end the password just given out.
    again = await boss.client.post(f"{person.path}/enable")
    assert again.status_code == 409
    assert await person.signed_in()
    actions = [entry.action for entry in await entries(app, person.email)]
    assert actions == ["staff.disabled", "staff.role_changed", "staff.enabled"]
    assert (await entries(app, person.email))[-1].details == {
        "email": person.email,
        "role": "analyst",
    }


async def test_enabling_ends_sessions_from_before(app: FastAPI, boss: Person, hire: Hire) -> None:
    """Such as when they were disabled in the database itself, which leaves them there."""
    person = await hire()
    async with AsyncSession(app.state.engine) as session, session.begin():
        await session.execute(update(User).where(User.id == person.id).values(is_active=False))
    assert await sessions_of(app, person) == 1
    assert (await boss.client.post(f"{person.path}/enable")).status_code == 200
    assert not await person.signed_in()


@pytest.mark.parametrize("how", ["add", "enable", "reset"])
async def test_a_new_password_ends_a_block(
    boss: Person, hire: Hire, client: AsyncClient, how: str
) -> None:
    """Guesses at someone's email count before they are added, too."""
    person = await hire(is_active=how != "enable")
    email = f"{uuid4()}@example.com" if how == "add" else person.email

    async def sign_in(password: str) -> int:
        body = {"email": email, "password": password}
        return (await client.post("/api/auth/login", json=body)).status_code

    assert [await sign_in("a guess") for _ in range(6)][-1] == 429
    if how == "add":
        body = {"email": email, "role": "analyst"}
        response = await boss.client.post("/api/staff", json=body)
    else:
        path = "enable" if how == "enable" else "password"
        response = await boss.client.post(f"{person.path}/{path}")
    assert await sign_in(response.json()["password"]) == 200


async def test_only_admins_can_see_or_change_the_staff(
    app: FastAPI, hire: Hire, client: AsyncClient
) -> None:
    analyst, person = await hire(), await hire()
    new = {"email": f"{uuid4()}@example.com", "role": "admin"}
    every = [("GET", "/api/staff", None), ("POST", "/api/staff", new), *changes(person)]
    for method, path, body in every:
        for someone, code in ((client, 401), (analyst.client, 403)):
            response = await someone.request(method, path, json=body)
            assert response.status_code == code, (method, path)
    # Not to themselves either.
    for method, path, body in changes(analyst):
        assert (await analyst.client.request(method, path, json=body)).status_code == 403
    assert await person.signed_in()
    assert (await saved(app, analyst.id)).role == "analyst"
    assert await entries(app, person.email) == await entries(app, analyst.email) == []


async def test_another_website_cannot_change_the_staff(boss: Person, hire: Hire) -> None:
    person = await hire()
    evil = {"Origin": "https://evil.example"}
    new = {"email": f"{uuid4()}@example.com", "role": "admin"}
    for method, path, body in [("POST", "/api/staff", new), *changes(person)]:
        response = await boss.client.request(method, path, json=body, headers=evil)
        assert response.json() == {"detail": "This request came from another site."}
    assert await person.signed_in()


async def test_admins_cannot_change_their_own_account(app: FastAPI, boss: Person) -> None:
    down = ("PATCH", f"{boss.path}/role", {"role": "analyst"})
    for method, path, body in [*changes(boss), down]:
        response = await boss.client.request(method, path, json=body)
        assert response.status_code == 403
        assert "your own account" in response.json()["detail"]
    assert await boss.signed_in()
    assert (await saved(app, boss.id)).role == "admin"
    assert await entries(app, boss.email) == await entries(app, boss.email, "password.") == []


async def test_unknown_people(boss: Person) -> None:
    nobody = Person(uuid4(), "", boss.client)
    for method, path, body in changes(nobody):
        response = await boss.client.request(method, path, json=body)
        assert response.status_code == 404
        assert response.json() == {"detail": "This person isn't on the staff."}
    assert (await boss.client.post("/api/staff/not-an-id/disable")).status_code == 422


@pytest.mark.parametrize("weapon", ["role", "password", "disable"])
@pytest.mark.parametrize("answer", ["role", "password", "disable"])
async def test_two_admins_cannot_lock_each_other_out(
    app: FastAPI, hire: Hire, weapon: str, answer: str
) -> None:
    """Whoever is first wins, and the other can't do anything any more."""

    async def attack(attacker: Person, victim: Person, how: str) -> int:
        method, body = ("PATCH", {"role": "analyst"}) if how == "role" else ("POST", None)
        path = f"{victim.path}/{how}"
        return (await attacker.client.request(method, path, json=body)).status_code

    for _ in range(4):
        one, two = await hire("admin"), await hire("admin")
        codes = await asyncio.gather(attack(one, two, weapon), attack(two, one, answer))
        assert sorted(codes)[0] == 200
        assert sorted(codes)[1] in {401, 403}
        winner = one if codes[0] == 200 else two
        assert await winner.signed_in()
        user = await saved(app, winner.id)
        assert (user.is_active, user.role, user.password_expires_at) == (True, "admin", None)


async def test_nobody_gets_in_while_being_disabled(app: FastAPI, boss: Person, hire: Hire) -> None:
    person = await hire()

    async def sign_in() -> None:
        async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as other:
            body = {"email": person.email, "password": OLD}
            await other.post("/api/auth/login", json=body)

    before, after = [sign_in() for _ in range(3)], [sign_in() for _ in range(3)]
    disabled = boss.client.post(f"{person.path}/disable")
    response = (await asyncio.gather(*before, disabled, *after))[3]
    assert isinstance(response, Response)
    assert response.status_code == 200
    assert await sessions_of(app, person) == 0


async def test_a_reset_beats_a_change_at_the_same_moment(boss: Person, hire: Hire) -> None:
    """The admin hands out the password they see, so that has to be the one that works."""
    for _ in range(3):
        person = await hire()
        own = {"current_password": OLD, "new_password": NEW}
        changed, reset = await asyncio.gather(
            person.client.post("/api/auth/password", json=own),
            boss.client.post(f"{person.path}/password"),
        )
        assert changed.status_code in {204, 401}
        assert (await person.sign_in(reset.json()["password"])).status_code == 200
        assert (await person.sign_in(NEW)).status_code == 401


async def test_passwords_are_not_kept_anywhere(
    app: FastAPI, boss: Person, hire: Hire, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    person, gone = await hire(), await hire(is_active=False)
    new = {"email": f"{uuid4()}@example.com", "role": "analyst"}
    given = [
        (await boss.client.post(path, json=body)).json()
        for path, body in (
            ("/api/staff", new),
            (f"{person.path}/password", None),
            (f"{gone.path}/enable", None),
        )
    ]
    assert len({one["password"] for one in given}) == 3
    everyone = (await boss.client.get("/api/staff")).text
    log = (await boss.client.get("/api/audit-log?page_size=100")).text
    async with AsyncSession(app.state.engine) as session:
        hashes = await session.scalars(
            select(User.password_hash).where(User.email.in_([one["email"] for one in given]))
        )
        stored = hashes.all()
    assert all(one.startswith("$argon2id$") for one in stored)
    for one in given:
        for text in (everyone, log, caplog.text, *stored):
            assert one["password"] not in text


async def test_the_audit_log_can_show_only_staff_changes(boss: Person, hire: Hire) -> None:
    person = await hire()
    await boss.client.post(f"{person.path}/disable")
    shown = (await boss.client.get("/api/audit-log?category=staff")).json()["items"]
    assert (shown[0]["actor"], shown[0]["details"]["email"]) == (boss.email, person.email)
    assert {entry["action"].split(".")[0] for entry in shown} == {"staff"}
