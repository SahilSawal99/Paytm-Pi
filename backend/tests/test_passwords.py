"""Choosing a new password, and temporary passwords for people who don't have one that works."""

import asyncio
import json
import re
from collections.abc import AsyncIterator, Callable, Coroutine
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app import reset_password
from app.core.config import Settings
from app.core.security import hash_password
from app.models import AuditLog, StaffSession, User
from app.services.auth import lock_email
from app.services.passwords import TEMPORARY_FOR, give_temporary_password, temporary_password

OLD = "correct horse battery"
NEW = "a much better one"


@pytest.fixture
async def user(app: FastAPI) -> User:
    async with AsyncSession(app.state.engine, expire_on_commit=False) as session:
        user = User(
            email=f"{uuid4()}@example.com", password_hash=await hash_password(OLD), role="admin"
        )
        session.add(user)
        await session.commit()
        return user


@pytest.fixture
async def device(app: FastAPI) -> AsyncIterator[AsyncClient]:
    """Another one than the client, with cookies of its own."""
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:
        yield client


async def sign_in(client: AsyncClient, user: User, password: str) -> Response:
    client.cookies.clear()
    body = {"email": user.email, "password": password}
    return await client.post("/api/auth/login", json=body)


async def change(client: AsyncClient, current: str, new: str) -> Response:
    body = {"current_password": current, "new_password": new}
    return await client.post("/api/auth/password", json=body)


async def signed_in(client: AsyncClient) -> bool:
    return (await client.get("/api/auth/me")).status_code == 200


async def entries(app: FastAPI, user: User) -> list[AuditLog]:
    async with AsyncSession(app.state.engine) as session:
        found = await session.scalars(
            select(AuditLog)
            .where(AuditLog.details["email"].astext == user.email)
            .order_by(AuditLog.created_at)
        )
        return list(found)


async def give_temporary(app: FastAPI, user: User) -> str:
    async with AsyncSession(app.state.engine) as session:
        await lock_email(session, user.email)
        found = await session.get_one(User, user.id)
        given = await give_temporary_password(session, None, found)
        await session.commit()
    return given.password


async def test_a_new_password_replaces_the_old_one_everywhere(
    app: FastAPI, client: AsyncClient, device: AsyncClient, user: User
) -> None:
    await sign_in(client, user, OLD)
    await sign_in(device, user, OLD)
    response = await change(client, OLD, NEW)
    assert (response.status_code, response.content) == (204, b"")

    assert await signed_in(client)
    assert not await signed_in(device)
    assert (await sign_in(device, user, OLD)).status_code == 401
    assert (await sign_in(device, user, NEW)).status_code == 200
    # Signing in elsewhere doesn't end this one.
    assert await signed_in(client)

    changed = (await entries(app, user))[2]
    assert (changed.action, changed.actor_id, changed.target_id) == (
        "password.changed",
        user.id,
        user.id,
    )
    assert changed.details == {"email": user.email}


async def test_only_the_owner_of_a_session_can_use_it(client: AsyncClient, user: User) -> None:
    assert (await change(client, OLD, NEW)).status_code == 401
    await sign_in(client, user, OLD)
    body = {"current_password": OLD, "new_password": NEW}
    evil = {"Origin": "https://evil.example"}
    response = await client.post("/api/auth/password", json=body, headers=evil)
    assert response.status_code == 403
    assert (await sign_in(client, user, OLD)).status_code == 200


async def test_a_wrong_current_password_changes_nothing(
    app: FastAPI, client: AsyncClient, device: AsyncClient, user: User
) -> None:
    await sign_in(client, user, OLD)
    await sign_in(device, user, OLD)
    response = await change(client, "not this one", NEW)
    assert response.status_code == 403
    assert response.json() == {"detail": "Your current password is incorrect."}
    assert await signed_in(client)
    assert await signed_in(device)
    assert (await sign_in(client, user, OLD)).status_code == 200
    assert [entry.action for entry in await entries(app, user)][2] == "password.refused"


async def test_wrong_current_passwords_and_failed_sign_ins_count_together(
    client: AsyncClient, device: AsyncClient, user: User
) -> None:
    await sign_in(client, user, OLD)
    for _ in range(3):
        assert (await sign_in(device, user, "a guess")).status_code == 401
    for _ in range(2):
        assert (await change(client, "a guess", NEW)).status_code == 403
    # Now even the right one is refused, in both places.
    for response in (await change(client, OLD, NEW), await sign_in(device, user, OLD)):
        assert response.status_code == 429
        assert response.headers["retry-after"] == "900"
    # Nobody who is signed in already is thrown out by someone else's guesses.
    assert await signed_in(client)


async def test_a_change_ends_a_row_of_guesses(client: AsyncClient, user: User) -> None:
    await sign_in(client, user, OLD)
    for current, new in ((OLD, NEW), (NEW, OLD)):
        for _ in range(4):
            assert (await change(client, "a guess", new)).status_code == 403
        assert (await change(client, current, new)).status_code == 204


async def test_parallel_guesses_cannot_pass_the_limit(
    app: FastAPI, client: AsyncClient, user: User
) -> None:
    await sign_in(client, user, OLD)
    await asyncio.gather(*(change(client, "a guess", NEW) for _ in range(20)))
    refused = [entry for entry in await entries(app, user) if entry.action == "password.refused"]
    assert 1 <= len(refused) <= 5


async def test_nobody_stays_signed_in_with_the_old_password(
    app: FastAPI, client: AsyncClient, user: User
) -> None:
    """Not even someone who signs in at the very same moment."""
    await sign_in(client, user, OLD)

    async def intruder() -> None:
        async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as other:
            await sign_in(other, user, OLD)

    before = [intruder() for _ in range(3)]
    after = [intruder() for _ in range(3)]
    results = await asyncio.gather(*before, change(client, OLD, NEW), *after)
    response = results[3]
    assert isinstance(response, Response)
    assert response.status_code == 204
    async with AsyncSession(app.state.engine) as session:
        left = select(func.count()).where(StaffSession.user_id == user.id)
        assert await session.scalar(left) == 1
    assert await signed_in(client)


@pytest.mark.parametrize(
    ("new", "message"),
    [
        ("elevenchars", "Use at least 12 characters."),
        (OLD, "Choose a password that differs from your current one."),
        ("the email", "Your password can't be your email."),
    ],
)
async def test_an_unsuitable_password_is_refused(
    app: FastAPI, client: AsyncClient, user: User, new: str, message: str
) -> None:
    await sign_in(client, user, OLD)
    new = user.email.upper() if new == "the email" else new
    response = await change(client, OLD, new)
    assert (response.status_code, response.json()) == (422, {"detail": message})
    assert (await sign_in(client, user, OLD)).status_code == 200
    # That is no guess at the current one.
    assert {entry.action for entry in await entries(app, user)} == {"login.succeeded"}


async def test_twelve_characters_are_enough(client: AsyncClient, user: User) -> None:
    await sign_in(client, user, OLD)
    assert (await change(client, OLD, "twelve chars")).status_code == 204


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"new_password": NEW},
        {"current_password": OLD},
        {"current_password": "", "new_password": NEW},
        {"current_password": OLD, "new_password": "x" * 257},
        {"current_password": OLD, "new_password": [NEW]},
        {"current_password": OLD, "new_password": "\ud800" * 12},  # half a character
    ],
)
async def test_invalid_input_is_rejected(
    client: AsyncClient, user: User, body: dict[str, Any]
) -> None:
    await sign_in(client, user, OLD)
    # The test client can't encode half a character itself.
    headers = {"Content-Type": "application/json"}
    response = await client.post("/api/auth/password", content=json.dumps(body), headers=headers)
    assert response.status_code == 422


async def test_a_temporary_password_only_lets_them_choose_their_own(
    app: FastAPI, client: AsyncClient, user: User
) -> None:
    temporary = await give_temporary(app, user)
    response = await sign_in(client, user, temporary)
    assert response.status_code == 200
    assert response.json()["must_change_password"] is True
    assert (await client.get("/api/auth/me")).json()["must_change_password"] is True

    # Everything else there is, whatever it is and whatever is sent.
    tried = 0
    allowed = {"/api/auth/login", "/api/auth/logout", "/api/auth/me", "/api/auth/password"}
    for path, methods in app.openapi()["paths"].items():
        if not path.startswith("/api/") or path in allowed:
            continue
        for method in methods:
            url = re.sub(r"{\w+}", str(uuid4()), path)
            refused = await client.request(method.upper(), url, json={})
            assert refused.status_code == 403, (method, path)
            assert refused.json() == {"detail": "Please choose your own password first."}
            tried += 1
    assert tried >= 20

    # It can't become their own.
    assert (await change(client, temporary, temporary)).status_code == 422
    assert (await change(client, temporary, NEW)).status_code == 204
    assert (await client.get("/api/auth/me")).json()["must_change_password"] is False
    assert (await client.get("/api/audit-log")).status_code == 200
    assert (await sign_in(client, user, temporary)).status_code == 401
    assert (await sign_in(client, user, NEW)).json()["must_change_password"] is False


async def test_someone_with_a_temporary_password_can_sign_out(
    app: FastAPI, client: AsyncClient, user: User
) -> None:
    await sign_in(client, user, await give_temporary(app, user))
    assert (await client.post("/api/auth/logout")).status_code == 204
    assert not await signed_in(client)


async def test_a_temporary_password_works_for_three_days(
    app: FastAPI, client: AsyncClient, user: User
) -> None:
    temporary = await give_temporary(app, user)

    async def given(ago: timedelta) -> None:
        async with AsyncSession(app.state.engine) as session, session.begin():
            expires_at = datetime.now(UTC) + timedelta(days=3) - ago
            await session.execute(
                update(User).where(User.id == user.id).values(password_expires_at=expires_at)
            )

    async with AsyncSession(app.state.engine) as session:
        saved = await session.get_one(User, user.id)
        assert saved.password_expires_at is not None
        left = saved.password_expires_at - datetime.now(UTC)
        assert timedelta(days=3) - timedelta(minutes=1) < left <= TEMPORARY_FOR

    await given(timedelta(days=2, hours=23))
    assert (await sign_in(client, user, temporary)).status_code == 200
    await given(timedelta(days=3, seconds=1))
    response = await sign_in(client, user, temporary)
    assert response.status_code == 401
    assert "no longer works" in response.json()["detail"]
    assert "set-cookie" not in response.headers
    # Only someone who knows it is told.
    wrong = await sign_in(client, user, "a guess")
    assert wrong.json() == {"detail": "The email or password is incorrect."}
    assert [entry.action for entry in await entries(app, user)][-2:] == ["login.failed"] * 2


async def test_a_disabled_person_is_not_told_that_their_password_expired(
    app: FastAPI, client: AsyncClient, user: User
) -> None:
    temporary = await give_temporary(app, user)
    async with AsyncSession(app.state.engine) as session, session.begin():
        await session.execute(
            update(User)
            .where(User.id == user.id)
            .values(is_active=False, password_expires_at=datetime.now(UTC))
        )
    response = await sign_in(client, user, temporary)
    assert response.json() == {"detail": "The email or password is incorrect."}


async def test_a_temporary_password_ends_all_access_and_every_block(
    app: FastAPI, client: AsyncClient, device: AsyncClient, user: User
) -> None:
    await sign_in(client, user, OLD)
    for _ in range(5):
        await sign_in(device, user, "a guess")
    assert (await sign_in(device, user, OLD)).status_code == 429

    temporary = await give_temporary(app, user)
    assert not await signed_in(client)
    assert (await sign_in(device, user, temporary)).status_code == 200
    assert (await sign_in(client, user, OLD)).status_code == 401


def test_temporary_passwords_are_long_random_and_easy_to_read_out() -> None:
    many = {temporary_password() for _ in range(1_000)}
    assert len(many) == 1_000
    for password in many:
        assert re.fullmatch(r"[a-z2-9]{4}(-[a-z2-9]{4}){3}", password)
        assert not set(password) & set("ilo01")
    assert len(set("".join(many))) == 32  # every letter, and the dash


Reset = Callable[[str], Coroutine[Any, Any, str]]


@pytest.fixture
def reset(settings: Settings) -> Reset:
    return lambda email: reset_password.reset(settings, email)


async def test_the_command_gives_a_temporary_password(
    app: FastAPI, client: AsyncClient, user: User, reset: Reset
) -> None:
    await sign_in(client, user, OLD)
    text = await reset(f" {user.email.upper()} ")
    assert not await signed_in(client)
    found = re.search(rf"^Temporary password for {re.escape(user.email)}: (\S+)$", text, re.M)
    assert found
    response = await sign_in(client, user, found[1])
    assert response.json()["must_change_password"] is True

    entry = (await entries(app, user))[-2]
    assert (entry.action, entry.actor_id, entry.ip) == ("password.reset", None, None)
    assert entry.target_id == user.id
    assert entry.details == {"email": user.email}
    last_day = (datetime.now(UTC) + TEMPORARY_FOR).astimezone()
    assert f"It works until {last_day:%-d %B %Y}" in text


async def test_the_command_explains_why_it_cannot(
    app: FastAPI, client: AsyncClient, user: User, reset: Reset
) -> None:
    with pytest.raises(reset_password.CannotResetError, match="Nobody on the staff has the email"):
        await reset("nobody@example.com")
    async with AsyncSession(app.state.engine) as session, session.begin():
        await session.execute(update(User).where(User.id == user.id).values(is_active=False))
    with pytest.raises(reset_password.CannotResetError, match="is disabled"):
        await reset(user.email)
    assert await entries(app, user) == []


async def test_the_audit_log_can_show_only_passwords(
    admin: AsyncClient, client: AsyncClient, user: User
) -> None:
    await sign_in(client, user, OLD)
    await change(client, OLD, NEW)
    shown = (await admin.get("/api/audit-log?category=password")).json()["items"]
    assert shown[0]["actor"] == user.email
    assert {entry["action"].split(".")[0] for entry in shown} == {"password"}
