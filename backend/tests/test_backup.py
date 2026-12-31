"""Backups are made and restored for real, on a database of their own."""

import asyncio
import re
from collections.abc import AsyncIterator, Iterator
from contextlib import ExitStack, asynccontextmanager, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from alembic import command
from app import restore as restore_module
from app.backup import BackupError, check_backup, run_postgres_tool, save_backup
from app.core.config import Settings
from app.core.migrations import alembic_config
from app.core.security import hash_password
from app.main import create_app
from app.models import AiSummary, Alert, Case, CaseMessage, Customer, ExtraCheck, User
from app.restore import Plan, Restored, comparison, restore
from app.rules.counters import COUNTING_SINCE_KEY
from app.seed import seed_api_key, seed_rules
from tests.conftest import API_KEY
from tests.databases import recreate_database

PASSWORD = "correct horse battery"  # noqa: S105
ADMIN = "admin@example.com"
NOTE = 'ग्राहक said: "it\'s\tmine"\n\\. ₹500'  # characters that are easy to get wrong


def yes(plan: Plan) -> bool:
    return True


@asynccontextmanager
async def database(settings: Settings, name: str) -> AsyncIterator[Any]:
    connection = await asyncpg.connect(
        host=settings.postgres_host,
        port=settings.postgres_port,
        user=settings.postgres_user,
        password=settings.postgres_password.get_secret_value(),
        database=name,
    )
    try:
        yield connection
    finally:
        await connection.close()


@contextmanager
def in_use(settings: Settings) -> Iterator[None]:
    """As if the API is running."""
    with asyncio.Runner() as runner:
        connected = database(settings, settings.postgres_db)
        runner.run(connected.__aenter__())
        yield
        runner.run(connected.__aexit__(None, None, None))


def run(settings: Settings, name: str, *statements: str) -> None:
    async def execute() -> None:
        async with database(settings, name) as connection:
            for statement in statements:
                await connection.execute(statement)

    asyncio.run(execute())


def contents(settings: Settings) -> dict[str, list[str]]:
    """Every row of every table, as text."""

    async def read() -> dict[str, list[str]]:
        async with database(settings, settings.postgres_db) as connection:
            tables = await connection.fetch(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
            )
            return {
                name: [
                    row[0]
                    for row in await connection.fetch(f'SELECT t::text FROM "{name}" t ORDER BY 1')  # noqa: S608
                ]
                for (name,) in tables
            }

    return asyncio.run(read())


def structure(settings: Settings, folder: Path) -> str:
    """Tables, constraints, indexes, functions and triggers."""
    file = folder / uuid4().hex
    with file.open("wb") as output:
        run_postgres_tool(settings, "pg_dump", "--schema-only", settings.postgres_db, output=output)
    lines = []
    for line in file.read_text().splitlines():
        if line.startswith(("\\restrict", "\\unrestrict")):
            continue  # contains a random code
        if " CHECK (" in line:
            # PostgreSQL writes 'a'::character varying as ('a'::character varying)::text after a
            # reload. The meaning is the same, so leave out types and brackets.
            line = re.sub(r"::(character varying|text)(\[\])?|[()]", "", line)
        lines.append(line)
    return "\n".join(lines)


def leftovers(settings: Settings) -> list[str]:
    async def read() -> list[str]:
        async with database(settings, "postgres") as connection:
            rows = await connection.fetch(
                "SELECT datname FROM pg_database WHERE starts_with(datname, $1)",
                f"{settings.postgres_db}_",
            )
            return [row[0] for row in rows]

    return asyncio.run(read())


@asynccontextmanager
async def running_app(settings: Settings) -> AsyncIterator[AsyncClient]:
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app), base_url="http://test") as client,
    ):
        yield client


async def pay(client: AsyncClient, customer: str, rupees: int) -> dict[str, Any]:
    response = await client.post(
        "/v1/decisions",
        headers={"X-API-Key": API_KEY, "Idempotency-Key": uuid4().hex},
        json={
            "type": "payment",
            "customer_id": customer,
            "device_id": f"dev_{customer}",
            "occurred_at": "2026-01-01T10:00:00Z",
            "amount_paise": rupees * 100,
            "payee_id": "payee_1",
        },
    )
    assert response.status_code == 200
    result: dict[str, Any] = response.json()
    return result


async def use_every_table(settings: Settings) -> None:
    app = create_app(settings.model_copy(update={"rule_approvals": True}))
    async with app.router.lifespan_context(app):
        async with AsyncSession(app.state.engine) as session, session.begin():
            await seed_api_key(session, SecretStr(API_KEY))
            await seed_rules(session)
            session.add(
                User(email=ADMIN, password_hash=await hash_password(PASSWORD), role="admin")
            )
            session.add(Alert(kind="many_stopped", message=NOTE, details={"rule": NOTE}))
        async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:
            allowed = await pay(client, "cust_a", 100)
            assert allowed["outcome"] == "allow"
            assert (await pay(client, "cust_b", 25_000))["outcome"] == "hold"
            signed_in = await client.post(
                "/api/auth/login", json={"email": ADMIN, "password": PASSWORD}
            )
            assert signed_in.status_code == 200
            case = (await client.get("/api/cases")).json()["items"][0]["id"]
            noted = await client.post(f"/api/cases/{case}/notes", json={"body": NOTE})
            reviewed = await client.post(
                "/api/accounts/cust_a/review", json={"verdict": "mule", "note": "Seen before"}
            )
            marked = await client.post(
                "/api/devices/dev_cust_a/review", json={"verdict": "fraud", "note": NOTE}
            )
            assert noted.status_code == reviewed.status_code == marked.status_code == 201
            assert (await client.post(f"/api/cases/{case}/take", json={})).status_code == 200
            reported = await client.post(
                "/v1/reports",
                headers={"X-API-Key": API_KEY},
                json={"decision_id": allowed["decision_id"], "verdict": "fraud"},
            )
            stopped = await client.post(
                "/v1/payment-stops",
                headers={"X-API-Key": API_KEY},
                json={"customer_id": "cust_stopped"},
            )
            assert reported.status_code == stopped.status_code == 200
            rule = (await client.get("/api/rules")).json()[0]["id"]
            asked = await client.patch(
                f"/api/rules/{rule}/status", json={"enabled": False, "reason": "₹500 is too low"}
            )
            assert asked.status_code == 202
        # Added directly, because a payment from a device this new is held instead of challenged.
        async with AsyncSession(app.state.engine) as session, session.begin():
            payer = select(Customer.id).where(Customer.external_ref == "cust_a").scalar_subquery()
            session.add(
                ExtraCheck(
                    decision_id=allowed["decision_id"],
                    customer_id=payer,
                    result="passed",
                    went_ahead=True,
                )
            )
            # Only the program that sends messages adds these.
            session.add(CaseMessage(case_id=case, next_try_at=datetime.now(UTC)))
            # Only the program that asks Claude finishes these.
            session.add(
                AiSummary(
                    customer_id=select(Case.customer_id).where(Case.id == case).scalar_subquery(),
                    requested_by=select(User.id).where(User.email == ADMIN).scalar_subquery(),
                    finished_at=datetime.now(UTC),
                    content={"what_happened": NOTE, "unusual": NOTE, "check_first": NOTE},
                    case_ids=[UUID(case)],
                    names={"payee A": NOTE},
                )
            )


@pytest.fixture(scope="module")
def own(settings: Settings) -> Settings:
    """A database with something in every table. Failed restores must leave it as it is.

    With a Redis database number of its own too, so these tests can run beside the others.
    """
    own = settings.model_copy(
        update={
            "postgres_db": "riskshield_test_backup",
            "redis_url": settings.redis_url.rsplit("/", 1)[0] + "/12",
        }
    )
    for name in leftovers(own):
        run(own, "postgres", f'DROP DATABASE "{name}"')
    recreate_database(own)
    command.upgrade(alembic_config(own), "head")
    asyncio.run(use_every_table(own))
    empty = [table for table, rows in contents(own).items() if not rows]
    assert empty == []
    return own


@pytest.fixture(scope="module")
def backup(own: Settings, tmp_path_factory: pytest.TempPathFactory) -> Path:
    return save_backup(own, folder=tmp_path_factory.mktemp("backup"))


@pytest.fixture
def unchanged(own: Settings, tmp_path: Path) -> Iterator[None]:
    """After the test, the data is the same and nothing is left behind."""
    before = contents(own)
    yield
    assert contents(own) == before
    assert leftovers(own) == []
    assert not (tmp_path / "saved").exists()


def test_a_restored_copy_matches_the_original_and_can_be_undone(
    own: Settings, tmp_path: Path
) -> None:
    original, original_structure = contents(own), structure(own, tmp_path)
    file = save_backup(own, folder=tmp_path / "saved")

    async def carry_on() -> None:
        async with running_app(own) as client:
            await pay(client, "cust_later", 60_000)

    asyncio.run(carry_on())
    run(own, own.postgres_db, "UPDATE rules SET enabled = false", "DROP TABLE account_reviews")
    later, later_structure = contents(own), structure(own, tmp_path)
    assert later != original
    assert later_structure != original_structure

    shown: list[Plan] = []

    def look_and_agree(plan: Plan) -> bool:
        shown.append(plan)
        return True

    result = restore(own, file, look_and_agree, folder=tmp_path / "saved")
    assert result
    assert result.previous
    assert [(plan.backup["Events"], plan.now["Events"]) for plan in shown] == [(2, 3)]
    # Nobody stays signed in. Otherwise a session that was signed out could come back.
    assert contents(own) == original | {"staff_sessions": []}
    assert structure(own, tmp_path) == original_structure
    assert leftovers(own) == []

    # Only the two finished files, which nobody else on this computer can read.
    assert sorted((tmp_path / "saved").iterdir()) == sorted([file, result.previous])
    assert {path.stat().st_mode & 0o777 for path in (file, result.previous)} == {0o600}

    assert restore(own, result.previous, yes, folder=tmp_path / "undo")
    assert contents(own) == later | {"staff_sessions": []}
    assert structure(own, tmp_path) == later_structure

    assert restore(own, file, yes, folder=tmp_path / "again")
    assert contents(own) == original | {"staff_sessions": []}


def test_customers_who_stopped_payments_after_the_backup_are_listed(
    own: Settings, tmp_path: Path
) -> None:
    """Otherwise a thief could carry on, and nobody would know."""

    async def outcomes(*customers: str) -> list[str]:
        async with running_app(own) as client:
            return [(await pay(client, customer, 100))["outcome"] for customer in customers]

    async def stop(*customers: str) -> None:
        async with running_app(own) as client:
            for customer in customers:
                response = await client.post(
                    "/v1/payment-stops",
                    headers={"X-API-Key": API_KEY},
                    json={"customer_id": customer},
                )
                assert response.status_code == 200

    file = save_backup(own, folder=tmp_path / "saved")
    asyncio.run(stop("cust_b", "cust_after"))
    # This one was allowed again, so restoring doesn't change anything for them.
    asyncio.run(stop("cust_c"))
    run(
        own,
        own.postgres_db,
        "INSERT INTO payment_stops (customer_id, stopped, changed_by, note)"
        " SELECT c.id, false, u.id, 'n' FROM customers c, users u WHERE external_ref = 'cust_c'",
    )
    assert asyncio.run(outcomes("cust_b", "cust_after", "cust_stopped")) == ["block"] * 3

    warned: list[list[str]] = []

    def look_and_agree(plan: Plan) -> bool:
        warned.append(plan.can_pay_again)
        return True

    result = restore(own, file, look_and_agree, folder=tmp_path / "saved")
    assert result
    # Not cust_stopped, whose stop is in the backup too.
    assert warned == [["cust_after", "cust_b"]] == [result.can_pay_again]
    assert asyncio.run(outcomes("cust_b", "cust_after", "cust_stopped")) == [
        "allow",
        "allow",
        "block",
    ]

    # A database from before payments could be stopped has nobody to warn about.
    command.downgrade(alembic_config(own), "7b2e90d4c1fa")
    result = restore(own, file, yes, folder=tmp_path / "end")
    assert result
    assert result.can_pay_again == []


def test_the_warning_comes_before_the_question_and_the_list_after(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("builtins.input", lambda question: "yes")
    plan = Plan({"Events": 1}, {"Events": 2}, can_pay_again=[], access_stays=True)
    assert restore_module.ask(plan)
    printed = capsys.readouterr().out
    assert "WARNING" not in printed
    assert "the API keys stay as they are now" in printed
    assert restore_module.ask(plan._replace(can_pay_again=["cust_a"]))
    assert "WARNING: 1 customer has stopped payments now" in capsys.readouterr().out
    assert restore_module.ask(plan._replace(can_pay_again=["cust_a"] * 1200))
    assert "WARNING: 1,200 customers have stopped payments now" in capsys.readouterr().out
    assert restore_module.ask(plan._replace(access_stays=False))
    printed = capsys.readouterr().out
    assert "WARNING: the backup's staff, passwords and API keys replace" in printed
    assert "stay as they are now" not in printed
    # Nothing there yet, so there is nothing to lose.
    assert restore_module.ask(plan._replace(now={}, access_stays=False))
    assert "WARNING" not in capsys.readouterr().out

    # Without the question too.
    monkeypatch.setattr("sys.argv", ["restore", "some.dump", "--yes"])
    for customers in ([], ["cust_a", "cust_b"]):
        restored = Restored(previous=None, can_pay_again=customers, access_stays=True)
        monkeypatch.setattr(restore_module, "restore", lambda *_, result=restored, **__: result)
        restore_module.main()
        printed = capsys.readouterr().out
        assert ("WARNING" in printed) == bool(customers)
        assert "from the backup" not in printed
    assert printed.endswith("payment-stops:\n  cust_a\n  cust_b\n")
    restored = Restored(previous=None, can_pay_again=[], access_stays=False)
    monkeypatch.setattr(restore_module, "restore", lambda *_, **__: restored)
    restore_module.main()
    assert "disabled after it was made can sign in again" in capsys.readouterr().out


def table(settings: Settings, name: str) -> list[dict[str, Any]]:
    async def read() -> list[dict[str, Any]]:
        async with database(settings, settings.postgres_db) as connection:
            rows = await connection.fetch(f'SELECT * FROM "{name}" ORDER BY id')  # noqa: S608
            return [dict(row) for row in rows]

    return asyncio.run(read())


def test_who_can_get_in_stays_as_it_is_now(own: Settings, tmp_path: Path) -> None:
    """Otherwise a leaked password or key would work again, and so would people who left."""
    run(
        own,
        own.postgres_db,
        "INSERT INTO users (email, password_hash, role, password_expires_at) VALUES"
        " ('left@example.com', 'old', 'admin', NULL), ('same@example.com', 'h', 'analyst', NULL),"
        " ('chosen@example.com', 'old', 'analyst', now()),"
        " ('back@example.com', 'old', 'admin', NULL)",
        "UPDATE users SET is_active = false WHERE email = 'back@example.com'",
        "INSERT INTO api_keys (name, key_hash) VALUES"
        " ('leaked', repeat('1', 64)), ('off', repeat('2', 64)), ('calm', repeat('3', 64))",
    )
    start = contents(own)
    file = save_backup(own, folder=tmp_path / "saved")
    run(
        own,
        own.postgres_db,
        "UPDATE users SET is_active = false, role = 'analyst' WHERE email = 'left@example.com'",
        "UPDATE users SET password_hash = 'new', password_expires_at = NULL"
        " WHERE email = 'chosen@example.com'",
        # The only two admins left: one was let in again, and one is new.
        "UPDATE users SET is_active = true, password_hash = 'temporary',"
        " password_expires_at = '2030-01-02 03:04:05.678901+05:30'"
        " WHERE email = 'back@example.com'",
        "INSERT INTO users (email, password_hash, role) VALUES ('new@example.com', 'h2', 'admin')",
        "UPDATE users SET is_active = false WHERE email = 'admin@example.com'",
        "UPDATE api_keys SET key_hash = repeat('4', 64), old_key_hash = repeat('1', 64),"
        " old_key_until = now() + interval '1 day' WHERE name = 'leaked'",
        "UPDATE api_keys SET is_active = false WHERE name = 'off'",
        "INSERT INTO api_keys (name, key_hash) VALUES ('ग्राहक \"app\" \\ 1', repeat('5', 64))",
        "UPDATE rules SET enabled = false",
    )
    staff, keys = table(own, "users"), table(own, "api_keys")
    asked: list[Plan] = []

    def look_and_agree(plan: Plan) -> bool:
        asked.append(plan)
        return True

    result = restore(own, file, look_and_agree, folder=tmp_path / "saved")
    assert result
    assert result.access_stays
    assert asked[0].access_stays
    assert table(own, "users") == staff
    assert table(own, "api_keys") == keys
    # Everything else is as it was.
    access = {"users", "api_keys", "staff_sessions"}
    after = contents(own)
    assert {name: after[name] for name in after.keys() - access} == {
        name: start[name] for name in start.keys() - access
    }

    # Unless it is asked for.
    result = restore(own, file, look_and_agree, folder=tmp_path / "again", with_staff=True)
    assert result
    assert (asked[1].access_stays, result.access_stays) == (False, False)
    assert contents(own) == start | {"staff_sessions": []}

    run(
        own,
        own.postgres_db,
        "DELETE FROM users WHERE email NOT LIKE 'admin@%'",
        "DELETE FROM api_keys WHERE name <> 'simulator'",
        "UPDATE users SET is_active = true",
    )


def test_a_backup_from_another_installation_brings_its_own_staff(
    own: Settings, backup: Path, tmp_path: Path
) -> None:
    """Such as on a new server, which was just set up with the passwords from an old .env."""
    before = contents(own)
    run(own, "postgres", f'DROP DATABASE "{own.postgres_db}" WITH (FORCE)')
    recreate_database(own)
    command.upgrade(alembic_config(own), "head")
    run(
        own,
        own.postgres_db,
        "INSERT INTO users (email, password_hash, role) VALUES"
        " ('admin@example.com', 'from .env', 'admin'), ('extra@example.com', 'x', 'admin')",
        "INSERT INTO api_keys (name, key_hash) VALUES ('simulator', repeat('a', 64)),"
        " ('extra', repeat('b', 64))",
    )
    asked: list[Plan] = []

    def look_and_agree(plan: Plan) -> bool:
        asked.append(plan)
        return True

    result = restore(own, backup, look_and_agree, folder=tmp_path)
    assert result
    assert (asked[0].access_stays, result.access_stays) == (False, False)
    assert contents(own) == before | {"staff_sessions": []}


def test_payments_from_after_the_backup_are_not_counted(own: Settings, tmp_path: Path) -> None:
    async def payments_counted(customer: str, times: int) -> int:
        async with running_app(own) as client:
            for _ in range(times):
                decision = await pay(client, customer, 100)
        async with database(own, own.postgres_db) as connection:
            query = "SELECT facts->>'payments_10m' FROM decisions WHERE id = $1::uuid"
            return int(await connection.fetchval(query, decision["decision_id"]))

    async def trust_redis() -> None:
        app = create_app(own)
        async with app.router.lifespan_context(app):
            await app.state.redis.set(COUNTING_SINCE_KEY, 0)

    start = save_backup(own, folder=tmp_path / "start")
    asyncio.run(trust_redis())
    assert asyncio.run(payments_counted("cust_count", 1)) == 1
    file = save_backup(own, folder=tmp_path)
    assert asyncio.run(payments_counted("cust_count", 5)) == 6

    assert restore(own, file, yes, folder=tmp_path / "saved")
    assert asyncio.run(payments_counted("cust_count", 1)) == 2
    assert restore(own, start, yes, folder=tmp_path / "end")


def test_an_older_backup_is_brought_up_to_date(own: Settings, tmp_path: Path) -> None:
    before, before_structure = contents(own), structure(own, tmp_path)
    file = save_backup(own, folder=tmp_path / "now")
    command.downgrade(alembic_config(own), "5d0e7c3b81f2")
    old = save_backup(own, folder=tmp_path / "old")
    assert restore(own, old, yes, folder=tmp_path / "saved")
    # That version had none of these, so there are none to bring back.
    newer = (
        "ai_summaries",
        "alerts",
        "case_holders",
        "case_messages",
        "device_reviews",
        "extra_checks",
        "payment_reviews",
        "payment_stops",
        "rule_changes",
    )
    gone: dict[str, list[str]] = {table: [] for table in ("staff_sessions", *newer)}
    assert contents(own) == before | gone
    assert structure(own, tmp_path) == before_structure
    assert restore(own, file, yes, folder=tmp_path / "end")


def test_a_lost_database_can_be_restored(own: Settings, backup: Path, tmp_path: Path) -> None:
    before = contents(own)
    run(own, "postgres", f'DROP DATABASE "{own.postgres_db}" WITH (FORCE)')
    result = restore(own, backup, lambda plan: plan[1:] == ({}, [], False), folder=tmp_path)
    assert result
    assert result.previous is None
    assert contents(own) == before | {"staff_sessions": []}


@pytest.mark.usefixtures("unchanged")
def test_saying_no_changes_nothing(own: Settings, backup: Path, tmp_path: Path) -> None:
    assert restore(own, backup, lambda *_: False, folder=tmp_path / "saved") is None


@pytest.mark.usefixtures("unchanged")
@pytest.mark.parametrize("damage", ["cut short", "one byte changed", "another file", "missing"])
def test_damaged_files_are_refused(
    own: Settings, backup: Path, tmp_path: Path, damage: str
) -> None:
    data = bytearray(backup.read_bytes())
    if damage == "cut short":
        data = data[: len(data) * 2 // 3]
    elif damage == "one byte changed":
        # In the compressed rows of a table.
        data[data.index(b"\x78", len(data) // 2) + 20] ^= 0xFF
    elif damage == "another file":
        data = bytearray(b"just some text")
    file = tmp_path / "damaged.dump"
    if damage != "missing":
        file.write_bytes(data)
    message = "Can't read" if damage == "missing" else "is damaged, or isn't a backup"
    with pytest.raises(BackupError, match=message):
        restore(own, file, yes, folder=tmp_path / "saved")


@pytest.mark.usefixtures("unchanged")
def test_other_databases_and_newer_backups_are_refused(own: Settings, tmp_path: Path) -> None:
    other = own.model_copy(update={"postgres_db": "riskshield_test_other"})
    recreate_database(other)
    run(other, other.postgres_db, "CREATE TABLE recipes (name text)")
    with pytest.raises(BackupError, match="isn't a RiskShield backup"):
        restore(own, save_backup(other, folder=tmp_path / "a"), yes, folder=tmp_path / "saved")

    run(
        other,
        other.postgres_db,
        "CREATE TABLE alembic_version (version_num text)",
        "INSERT INTO alembic_version VALUES ('from_the_future')",
    )
    with pytest.raises(BackupError, match="doesn't fit this version"):
        restore(own, save_backup(other, folder=tmp_path / "b"), yes, folder=tmp_path / "saved")


@pytest.mark.usefixtures("unchanged")
def test_a_database_in_use_is_refused(own: Settings, backup: Path, tmp_path: Path) -> None:
    with in_use(own), pytest.raises(BackupError, match="Stop the API"):
        restore(own, backup, yes, folder=tmp_path / "saved")

    # Also when the API is started again just before the swap.
    with ExitStack() as stack:

        def start_the_api(plan: Plan) -> bool:
            stack.enter_context(in_use(own))
            return True

        with pytest.raises(BackupError, match="Stop the API"):
            restore(own, backup, start_the_api, folder=tmp_path / "saved")


def test_the_earlier_data_is_kept_if_it_cannot_be_saved(
    own: Settings, backup: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run(
        own,
        own.postgres_db,
        "INSERT INTO payment_stops (customer_id, stopped, changed_by)"
        " SELECT c.id, true, u.id FROM customers c, users u WHERE external_ref = 'cust_b'",
    )
    before = contents(own)

    def full_disk(*_: Any, **__: Any) -> Path:
        raise BackupError("No space left on device")

    monkeypatch.setattr(restore_module, "save_backup", full_disk)
    with pytest.raises(BackupError, match="The backup is restored, but") as error:
        restore(own, backup, yes, folder=tmp_path)
    [kept] = leftovers(own)
    assert kept in str(error.value)
    # The backup is in place, so this customer can pay again, and staff have to know.
    assert str(error.value).endswith("payment-stops:\n  cust_b")
    assert contents(own.model_copy(update={"postgres_db": kept})) == before
    run(own, "postgres", f'DROP DATABASE "{kept}"')


def test_a_failed_backup_leaves_no_file(own: Settings, tmp_path: Path) -> None:
    with pytest.raises(BackupError, match="does not exist"):
        save_backup(own, "riskshield_test_nowhere", folder=tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_a_folder_that_cannot_be_written_is_explained(own: Settings, tmp_path: Path) -> None:
    (tmp_path / "locked").mkdir(mode=0o500)
    for folder in (tmp_path / "locked", tmp_path / "locked" / "new"):
        with pytest.raises(BackupError, match="Can't write to"):
            save_backup(own, folder=folder)


def test_docker_problems_are_not_blamed_on_the_file(
    own: Settings, backup: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("COMPOSE_PROJECT_NAME", "riskshield-not-running")
    with pytest.raises(BackupError, match="Couldn't run pg_restore: service"):
        check_backup(own, backup)
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(BackupError, match="The docker command wasn't found"):
        check_backup(own, backup)


def test_the_comparison_is_readable() -> None:
    text = comparison({"Events": 1234, "Latest event": None}, {})
    assert [line.split() for line in text.splitlines()] == [
        ["In", "the", "backup", "Now"],
        ["Events", "1,234", "none"],
        ["Latest", "event", "none", "none"],
    ]
