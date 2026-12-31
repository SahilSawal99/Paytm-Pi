"""Replace the database with a backup: uv run python -m app.restore ../backups/FILE.dump

Stop the API first. Nothing changes until the whole backup is loaded beside the current database
and you have agreed. The current data is then saved as a backup of its own, so you can go back.

Who can get in stays as it is now: the staff, their roles and passwords, and the API keys. Otherwise
a password or key that leaked, or someone who was disabled, would work again. Add --with-staff to
take those from the backup too, for example because you restored an older one first.
"""

import argparse
import asyncio
import json
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple

import asyncpg
from alembic.util import CommandError
from redis.exceptions import RedisError

from alembic import command
from app.backup import BACKUPS, BackupError, check_backup, run_postgres_tool, save_backup
from app.core.config import Settings, get_settings
from app.core.migrations import alembic_config
from app.core.redis import create_redis
from app.rules.counters import COUNTING_SINCE_KEY

SUMMARY = """
SELECT (SELECT count(*) FROM events) AS "Events",
       (SELECT max(received_at) FROM events) AS "Latest event",
       (SELECT count(*) FROM cases) AS "Cases",
       (SELECT count(*) FROM rules) AS "Rules",
       (SELECT count(*) FROM users) AS "Staff"
"""

# As it says in app/services/payment_stops.py, the latest one counts.
STOPPED_CUSTOMERS = """
SELECT external_ref
FROM customers
JOIN (
    SELECT DISTINCT ON (customer_id) customer_id, stopped
    FROM payment_stops
    ORDER BY customer_id, id DESC
) latest ON latest.customer_id = customers.id
WHERE stopped
"""

# As JSON, so a database from before a column was added can be read too.
ALL_ROWS = "SELECT to_jsonb(t) AS row FROM {table} t"

# What is there now wins. Whoever was added since the backup comes along, because they may be the
# only admin left. Everyone in the backup is still there now, because nobody is ever deleted.
KEEP_STAFF = """
WITH current AS (SELECT * FROM jsonb_populate_recordset(NULL::users, $1::jsonb)),
kept AS (
    UPDATE users
    SET role = current.role,
        is_active = current.is_active,
        password_hash = current.password_hash,
        password_expires_at = current.password_expires_at
    FROM current WHERE users.id = current.id
    RETURNING users.id
)
INSERT INTO users SELECT * FROM current WHERE id NOT IN (SELECT id FROM kept)
"""
KEEP_API_KEYS = """
WITH current AS (SELECT * FROM jsonb_populate_recordset(NULL::api_keys, $1::jsonb)),
kept AS (
    UPDATE api_keys
    SET is_active = current.is_active,
        key_hash = current.key_hash,
        old_key_hash = current.old_key_hash,
        old_key_until = current.old_key_until
    FROM current WHERE api_keys.id = current.id
    RETURNING api_keys.id
)
INSERT INTO api_keys SELECT * FROM current WHERE id NOT IN (SELECT id FROM kept)
"""

Summary = dict[str, Any]


class Plan(NamedTuple):
    """What would change, to decide whether to go ahead."""

    # What is in the backup, and what is there now.
    backup: Summary
    now: Summary
    # Customers whose payments are stopped now, but not in the backup.
    can_pay_again: list[str]
    # Who can get in stays as it is now. If not, the backup decides that too, because that was asked
    # for, or because what is there now is empty or was set up separately.
    access_stays: bool


class Restored(NamedTuple):
    # The data from before, as a backup.
    previous: Path | None
    can_pay_again: list[str]
    access_stays: bool


class Access(NamedTuple):
    """Everyone and everything that can get in, as rows of JSON."""

    staff: list[dict[str, Any]]
    api_keys: list[dict[str, Any]]


def restore(
    settings: Settings,
    file: Path,
    agree: Callable[[Plan], bool],
    folder: Path = BACKUPS,
    with_staff: bool = False,
) -> Restored | None:
    """Returns None if not agreed. If anything fails, the current database stays in place."""
    check_backup(settings, file)
    asyncio.run(_check_unused(settings))

    current = settings.postgres_db
    stamp = f"{datetime.now(UTC):%Y%m%d%H%M%S}"
    loading, replaced = f"{current}_restoring_{stamp}", f"{current}_replaced_{stamp}"
    asyncio.run(_run(settings, f"CREATE DATABASE {_quoted(loading)}"))
    try:
        _load(settings, file, loading)
        can_pay_again = sorted(
            asyncio.run(_stopped_customers(settings, current))
            - asyncio.run(_stopped_customers(settings, loading))
        )
        access = asyncio.run(_access(settings, current))
        plan = Plan(
            asyncio.run(_summary(settings, loading)),
            asyncio.run(_summary(settings, current)),
            can_pay_again,
            not with_staff and _same_staff(access, asyncio.run(_access(settings, loading))),
        )
        if not agree(plan):
            return None
        if plan.access_stays:
            asyncio.run(_keep(settings, loading, access))
        asyncio.run(_distrust_redis_counts(settings))
        had_data = asyncio.run(_swap(settings, loading, replaced))
    finally:
        # Does nothing after the swap, when it has its new name.
        asyncio.run(_run(settings, f"DROP DATABASE IF EXISTS {_quoted(loading)} WITH (FORCE)"))
    if not had_data:
        return Restored(None, can_pay_again, plan.access_stays)

    try:
        previous = save_backup(settings, replaced, folder, suffix="-before-restore")
    except (BackupError, KeyboardInterrupt) as error:
        reason = str(error) or "It was stopped."
        raise BackupError(
            f"The backup is restored, but saving the data from before failed. ({reason}) "
            f"That data is still in PostgreSQL, in a database named {replaced}."
            f"{_stop_again(can_pay_again)}"
        ) from error
    asyncio.run(_run(settings, f"DROP DATABASE {_quoted(replaced)} WITH (FORCE)"))
    return Restored(previous, can_pay_again, plan.access_stays)


def _load(settings: Settings, file: Path, database: str) -> None:
    with file.open("rb") as source:
        run_postgres_tool(
            settings,
            "pg_restore",
            "--dbname",
            database,
            "--single-transaction",
            "--exit-on-error",
            "--no-owner",
            "--no-privileges",
            source=source,
        )
    if not asyncio.run(_has_table(settings, database, "alembic_version")):
        raise BackupError("This file isn't a RiskShield backup.")
    try:
        # A backup from an older version of the code gets the changes made since.
        command.upgrade(
            alembic_config(settings.model_copy(update={"postgres_db": database})), "head"
        )
    except CommandError as error:
        raise BackupError(
            f"This backup doesn't fit this version of the code, which may be older. ({error})"
        ) from error
    # PostgreSQL would do this by itself, but only after a while, and be slow until then.
    asyncio.run(_run(settings, "VACUUM (ANALYZE)", database=database))


@asynccontextmanager
async def _connect(settings: Settings, database: str) -> AsyncIterator[Any]:
    try:
        connection = await asyncpg.connect(
            host=settings.postgres_host,
            port=settings.postgres_port,
            user=settings.postgres_user,
            password=settings.postgres_password.get_secret_value(),
            database=database,
            timeout=5,
            server_settings={"timezone": "UTC"},
        )
    except OSError as error:
        raise BackupError(
            "PostgreSQL isn't responding. Start it with: docker compose up -d --wait"
        ) from error
    try:
        yield connection
    finally:
        await connection.close()


async def _run(settings: Settings, statement: str, database: str = "postgres") -> None:
    async with _connect(settings, database) as connection:
        await connection.execute(statement)


async def _exists(connection: Any, database: str) -> bool:
    query = "SELECT EXISTS (SELECT FROM pg_database WHERE datname = $1)"
    return bool(await connection.fetchval(query, database))


async def _has_table(settings: Settings, database: str, table: str) -> bool:
    async with _connect(settings, database) as connection:
        return await connection.fetchval("SELECT to_regclass($1)", table) is not None


async def _check_unused(settings: Settings) -> None:
    async with _connect(settings, "postgres") as connection:
        users = await connection.fetchval(
            "SELECT count(*) FROM pg_stat_activity"
            " WHERE datname = $1 AND backend_type = 'client backend'",
            settings.postgres_db,
        )
    if users:
        raise BackupError(IN_USE)


IN_USE = (
    "The database is in use. Stop the API, the programs beside it and anything else connected to"
    " it, then try again."
)


async def _summary(settings: Settings, database: str) -> Summary:
    """Empty if there is no database, or nothing in it yet."""
    rows = await _read(settings, database, "events", SUMMARY)
    return dict(rows[0]) if rows else {}


async def _stopped_customers(settings: Settings, database: str) -> set[str]:
    """Empty if the database is from before payments could be stopped."""
    rows = await _read(settings, database, "payment_stops", STOPPED_CUSTOMERS)
    return {row["external_ref"] for row in rows}


async def _access(settings: Settings, database: str) -> Access:
    async def rows(table: str) -> list[dict[str, Any]]:
        found = await _read(settings, database, table, ALL_ROWS.format(table=table))
        return [json.loads(row["row"]) for row in found]

    return Access(await rows("users"), await rows("api_keys"))


def _same_staff(one: Access, other: Access) -> bool:
    """False for two databases that were set up separately, even with the same emails."""
    return not {person["id"] for person in one.staff}.isdisjoint(
        person["id"] for person in other.staff
    )


async def _keep(settings: Settings, database: str, access: Access) -> None:
    async with _connect(settings, database) as connection, connection.transaction():
        await connection.execute(KEEP_STAFF, json.dumps(access.staff))
        await connection.execute(KEEP_API_KEYS, json.dumps(access.api_keys))


async def _read(settings: Settings, database: str, table: str, query: str) -> list[Any]:
    """No rows if there is no such database, or no such table in it yet."""
    async with _connect(settings, "postgres") as connection:
        if not await _exists(connection, database):
            return []
    if not await _has_table(settings, database, table):
        return []
    async with _connect(settings, database) as connection:
        return list(await connection.fetch(query))


async def _distrust_redis_counts(settings: Settings) -> None:
    """Redis may have counted events that the backup doesn't have.

    Without this key, PostgreSQL does the counting until Redis has a full window again.
    """
    redis = create_redis(settings.redis_url)
    try:
        await redis.delete(COUNTING_SINCE_KEY)
    except (RedisError, OSError, TimeoutError) as error:
        raise BackupError(
            "Redis isn't responding. Start it with: docker compose up -d --wait"
        ) from error
    finally:
        await redis.aclose()


async def _swap(settings: Settings, loaded: str, replaced: str) -> bool:
    """Both renames happen, or neither. Returns whether there was a database to replace."""
    current = settings.postgres_db
    async with _connect(settings, "postgres") as connection:
        existed = await _exists(connection, current)
        try:
            async with connection.transaction():
                if existed:
                    await connection.execute(
                        f"ALTER DATABASE {_quoted(current)} RENAME TO {_quoted(replaced)}"
                    )
                await connection.execute(
                    f"ALTER DATABASE {_quoted(loaded)} RENAME TO {_quoted(current)}"
                )
        except asyncpg.ObjectInUseError as error:
            raise BackupError(IN_USE) from error
    return existed


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def comparison(backup: Summary, now: Summary) -> str:
    def show(value: Any) -> str:
        if isinstance(value, datetime):
            return f"{value:%Y-%m-%d %H:%M} UTC"
        return "none" if value is None else f"{value:,}"

    lines = [f"{'':<14}{'In the backup':>22}{'Now':>22}"]
    for name, value in backup.items():
        lines.append(f"{name:<14}{show(value):>22}{show(now.get(name)):>22}")
    return "\n".join(lines)


def ask(plan: Plan) -> bool:
    print(comparison(plan.backup, plan.now))
    if plan.access_stays:
        print("\nThe staff, their roles and passwords, and the API keys stay as they are now.")
    elif plan.now:
        print("\nWARNING: the backup's staff, passwords and API keys replace the ones here.")
    if plan.can_pay_again:
        print(
            f"\nWARNING: {_customers(plan.can_pay_again)} stopped payments now, but not in the"
            " backup.\nRestoring lets them pay again. You get a list of them afterwards."
        )
    try:
        answer = input('\nReplace everything with the backup? Type "yes" to go ahead: ')
    except EOFError:
        answer = ""
    return answer.strip().lower() == "yes"


def _customers(ids: list[str]) -> str:
    return "1 customer has" if len(ids) == 1 else f"{len(ids):,} customers have"


def _stop_again(customers: list[str]) -> str:
    if not customers:
        return ""
    return (
        "\n\nWARNING: these customers had stopped payments, and can pay again now. Stop them\n"
        "again on their account page, or with POST /v1/payment-stops:\n"
    ) + "\n".join(f"  {customer}" for customer in customers)


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="python -m app.restore", description="Replace the database with a backup."
    )
    parser.add_argument("file", type=Path, help="a file made by python -m app.backup")
    parser.add_argument("--yes", action="store_true", help="don't ask first")
    parser.add_argument(
        "--with-staff",
        action="store_true",
        help="take the staff, passwords and API keys from the backup too",
    )
    args = parser.parse_args()
    agree = (lambda _: True) if args.yes else ask
    try:
        restored = restore(get_settings(), args.file, agree, with_staff=args.with_staff)
    except BackupError as error:
        sys.exit(str(error))
    except KeyboardInterrupt:
        sys.exit(130)
    if restored is None:
        sys.exit("Nothing was changed.")
    message = "Restored. Start the API again. Everyone needs to sign in again."
    if restored.previous:
        message += f"\nTo go back, restore the data from before: {restored.previous}"
    if not restored.access_stays:
        message += (
            "\n\nThe staff, passwords and API keys are the ones from the backup. Look at them under"
            "\nSettings, because anyone who was disabled after it was made can sign in again."
        )
    print(message + _stop_again(restored.can_pay_again))


if __name__ == "__main__":
    main()
