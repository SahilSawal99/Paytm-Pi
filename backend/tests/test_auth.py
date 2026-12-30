import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import SESSION_COOKIE
from app.core.config import SeedSettings, Settings
from app.core.security import create_session_token, hash_password
from app.models import AuditLog, StaffSession, User
from app.seed import seed_users
from app.services.auth import start_session
from tests.conftest import API_KEY

PASSWORD = "correct horse battery"  # noqa: S105


@pytest.fixture
async def user(app: FastAPI) -> AsyncIterator[User]:
    """A saved analyst. Each test gets its own email, since the audit log cannot be cleared."""
    async with AsyncSession(app.state.engine, expire_on_commit=False) as session:
        password_hash = await hash_password(PASSWORD)
        user = User(email=f"{uuid4()}@example.com", password_hash=password_hash, role="analyst")
        session.add(user)
        await session.commit()
        yield user


async def login(client: AsyncClient, email: str, password: str = PASSWORD) -> Response:
    return await client.post("/api/auth/login", json={"email": email, "password": password})


async def audit_actions(app: FastAPI, email: str) -> list[str]:
    async with AsyncSession(app.state.engine) as session:
        rows = await session.scalars(
            select(AuditLog.action)
            .where(AuditLog.details["email"].astext == email)
            .order_by(AuditLog.created_at)
        )
        return list(rows)


async def test_login_sets_a_protected_cookie_and_identifies_the_user(
    client: AsyncClient, user: User
) -> None:
    response = await login(client, f"  {user.email.upper()} ")
    assert response.status_code == 200
    assert response.json() == {
        "id": str(user.id),
        "email": user.email,
        "role": "analyst",
        "must_change_password": False,
    }

    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "samesite=lax" in cookie

    me = await client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == user.email


async def test_cookie_is_secure_when_configured(app: FastAPI, client: AsyncClient) -> None:
    settings: Settings = app.state.settings
    app.state.settings = settings.model_copy(update={"cookie_secure": True})
    async with AsyncSession(app.state.engine) as session:
        email = f"{uuid4()}@example.com"
        session.add(User(email=email, password_hash=await hash_password(PASSWORD), role="admin"))
        await session.commit()
    assert "secure" in (await login(client, email)).headers["set-cookie"].lower()


async def test_wrong_password_and_unknown_email_look_the_same(
    client: AsyncClient, user: User
) -> None:
    wrong = await login(client, user.email, "wrong")
    unknown = await login(client, f"{uuid4()}@example.com")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    assert "set-cookie" not in wrong.headers


async def test_logins_are_audited(app: FastAPI, client: AsyncClient, user: User) -> None:
    await login(client, user.email, "wrong")
    await login(client, user.email)
    assert await audit_actions(app, user.email) == ["login.failed", "login.succeeded"]


async def test_five_failures_lock_the_email_even_for_the_right_password(
    client: AsyncClient, user: User
) -> None:
    for _ in range(5):
        assert (await login(client, user.email, "wrong")).status_code == 401
    response = await login(client, user.email)
    assert response.status_code == 429
    assert response.headers["retry-after"] == "900"


async def test_unknown_emails_are_limited_too(client: AsyncClient) -> None:
    email = f"{uuid4()}@example.com"
    statuses = [(await login(client, email)).status_code for _ in range(6)]
    assert statuses == [401] * 5 + [429]


async def test_a_successful_login_resets_the_count(client: AsyncClient, user: User) -> None:
    for _ in range(4):
        await login(client, user.email, "wrong")
    assert (await login(client, user.email)).status_code == 200
    for _ in range(4):
        await login(client, user.email, "wrong")
    assert (await login(client, user.email)).status_code == 200


async def test_parallel_guesses_cannot_pass_the_limit(
    app: FastAPI, client: AsyncClient, user: User
) -> None:
    await asyncio.gather(*(login(client, user.email, "wrong") for _ in range(20)))
    assert (await audit_actions(app, user.email)).count("login.failed") <= 5


async def test_simultaneous_sign_ins_to_one_account_all_work(
    client: AsyncClient, user: User
) -> None:
    responses = await asyncio.gather(*(login(client, user.email) for _ in range(5)))
    assert [response.status_code for response in responses] == [200] * 5


async def test_disabled_user_loses_access_at_once(
    app: FastAPI, client: AsyncClient, user: User
) -> None:
    await login(client, user.email)
    async with AsyncSession(app.state.engine) as session:
        await session.execute(update(User).where(User.id == user.id).values(is_active=False))
        await session.commit()
    assert (await client.get("/api/auth/me")).status_code == 401
    assert (await login(client, user.email)).status_code == 401


async def test_logout_clears_the_session(client: AsyncClient, user: User) -> None:
    await login(client, user.email)
    assert (await client.post("/api/auth/logout")).status_code == 204
    assert SESSION_COOKIE not in client.cookies
    assert (await client.get("/api/auth/me")).status_code == 401


async def test_a_copied_cookie_stops_working_after_logout(client: AsyncClient, user: User) -> None:
    await login(client, user.email)
    copied = {"Cookie": f"{SESSION_COOKIE}={client.cookies[SESSION_COOKIE]}"}
    client.cookies.clear()
    assert (await client.get("/api/auth/me", headers=copied)).status_code == 200

    assert (await client.post("/api/auth/logout", headers=copied)).status_code == 204
    for method, path in [("GET", "/auth/me"), ("GET", "/cases"), ("POST", "/auth/logout")]:
        response = await client.request(method, f"/api{path}", headers=copied)
        assert response.status_code == 401, path


async def test_logout_leaves_the_users_other_sessions_alone(
    client: AsyncClient, user: User
) -> None:
    await login(client, user.email)
    phone = {"Cookie": f"{SESSION_COOKIE}={client.cookies[SESSION_COOKIE]}"}
    client.cookies.clear()
    await login(client, user.email)
    await client.post("/api/auth/logout")
    assert (await client.get("/api/auth/me", headers=phone)).status_code == 200


async def test_signing_in_removes_only_that_users_expired_sessions(
    app: FastAPI, client: AsyncClient, user: User
) -> None:
    async with AsyncSession(app.state.engine, expire_on_commit=False) as session:
        expired = await start_session(session, user, timedelta(seconds=-1))
        current = await start_session(session, user, timedelta(hours=1))
        await session.commit()
        await login(client, user.email)
        left = await session.scalars(select(StaffSession.id).where(StaffSession.user_id == user.id))
        ids = set(left)
    assert expired.id not in ids
    assert current.id in ids
    assert len(ids) == 2


async def test_expired_forged_and_unsigned_tokens_are_refused(
    app: FastAPI, client: AsyncClient, user: User
) -> None:
    secret = app.state.settings.jwt_secret.get_secret_value()
    now = datetime.now(UTC)
    async with AsyncSession(app.state.engine, expire_on_commit=False) as session:
        started = await start_session(session, user, timedelta(hours=1))
        await session.commit()
    claims = {"jti": str(started.id), "exp": now + timedelta(hours=1)}
    tokens = [
        create_session_token(started.id, secret, now - timedelta(seconds=1)),
        create_session_token(started.id, "x" * 32, now + timedelta(hours=1)),
        create_session_token(uuid4(), secret, now + timedelta(hours=1)),
        jwt.encode(claims, "", algorithm="none"),
        jwt.encode({"jti": str(started.id)}, secret, algorithm="HS256"),
        # What the cookie held before sessions were stored.
        jwt.encode({"sub": str(user.id), "exp": claims["exp"]}, secret, algorithm="HS256"),
        "nonsense",
    ]
    for token in tokens:
        response = await client.get("/api/auth/me", headers={"Cookie": f"{SESSION_COOKIE}={token}"})
        assert response.status_code == 401, token
    # The same session with a proper token works, so each refusal was for its own reason.
    good = create_session_token(started.id, secret, started.expires_at)
    response = await client.get("/api/auth/me", headers={"Cookie": f"{SESSION_COOKIE}={good}"})
    assert response.status_code == 200


async def test_writes_from_another_site_are_refused(client: AsyncClient, user: User) -> None:
    body = {"email": user.email, "password": PASSWORD}
    for origin, status in [("https://evil.example", 403), ("http://localhost:3000", 200)]:
        response = await client.post("/api/auth/login", json=body, headers={"Origin": origin})
        assert response.status_code == status


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"email": "a@example.com"},
        {"email": "a@example.com", "password": ""},
        {"email": "a@example.com", "password": "x" * 257},
        {"email": "a\x00@example.com", "password": "x"},
        {"email": ["a@example.com"], "password": "x"},
    ],
)
async def test_invalid_login_input_is_rejected(client: AsyncClient, body: object) -> None:
    assert (await client.post("/api/auth/login", json=body)).status_code == 422


HALF = "\ud800"  # half of a character, which can be sent as JSON but not saved or sent back


@pytest.mark.parametrize(
    ("path", "body", "wrong"),
    [
        ("/api/auth/login", {"email": "a@b.c", "password": f"my secret{HALF}"}, "password"),
        ("/api/auth/login", {"email": HALF, "password": "my secret"}, "email"),
        ("/v1/decisions", {"type": "login", HALF: "my secret"}, "login"),
        ("/v1/decisions", {"type": HALF, "device_id": "my secret"}, "body"),
    ],
)
@pytest.mark.usefixtures("seeded")
async def test_refused_input_is_explained_but_never_repeated(
    client: AsyncClient, path: str, body: dict[str, str], wrong: str
) -> None:
    headers = {"Content-Type": "application/json", "X-API-Key": API_KEY, "Idempotency-Key": "1"}
    response = await client.post(path, content=json.dumps(body), headers=headers)
    assert response.status_code == 422
    assert "secret" not in response.text
    problems = response.json()["detail"]
    assert wrong in {problem["loc"][-1] for problem in problems}
    assert all(set(problem) == {"type", "loc", "msg"} for problem in problems)


async def test_seed_creates_both_roles_once(session: AsyncSession) -> None:
    seed = SeedSettings(
        seed_admin_email="Seed-Admin@example.com",
        seed_admin_password=PASSWORD,
        seed_analyst_email="seed-analyst@example.com",
        seed_analyst_password=PASSWORD,
        seed_api_key="k" * 32,
    )
    assert set((await seed_users(session, seed)).values()) == {True}
    assert set((await seed_users(session, seed)).values()) == {False}
    roles = await session.scalars(
        select(User.role).where(User.email.like("seed-%")).order_by(User.role)
    )
    assert list(roles) == ["admin", "analyst"]
