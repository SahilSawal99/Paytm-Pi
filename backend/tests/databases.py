import asyncio

import asyncpg

from app.core.config import Settings


def recreate_database(settings: Settings) -> None:
    """Drop and create a test database. Refuses any name that does not look like one."""
    name = settings.postgres_db
    if not name.startswith("riskshield_test"):
        raise RuntimeError(f"Refusing to drop {name}: not a test database")

    async def run() -> None:
        connection = await asyncpg.connect(
            host=settings.postgres_host,
            port=settings.postgres_port,
            user=settings.postgres_user,
            password=settings.postgres_password.get_secret_value(),
            database="postgres",
        )
        try:
            await connection.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
            await connection.execute(f'CREATE DATABASE "{name}"')
        finally:
            await connection.close()

    asyncio.run(run())
