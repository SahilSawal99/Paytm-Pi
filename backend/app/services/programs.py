"""The programs that run beside the API."""

from sqlalchemy import column, exists, func, select, table
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

UNDEFINED = {"42P01", "42703"}  # a table or a column


async def is_running(session: AsyncSession, program: str) -> bool:
    """Whether the program has this database open, under this name. Each one keeps it open for as
    long as it runs, so nothing has to be saved every minute only to know this.
    """
    connected = table("pg_stat_activity", column("datname"), column("application_name"))
    query = select(
        exists().where(
            connected.c.datname == func.current_database(),
            connected.c.application_name == program,
        )
    )
    return bool(await session.scalar(query))


async def keep_connected(engine: AsyncEngine) -> None:
    """For a program that is switched off, so that it still counts as running."""
    async with engine.connect():
        pass


def explain(error: Exception) -> str:
    """For the log of a program."""
    if getattr(getattr(error, "orig", None), "sqlstate", None) in UNDEFINED:
        return "The database isn't up to date. Run: uv run alembic upgrade head"
    # No more than its name, because the rest may show what was in the database.
    return type(error).__name__
