"""The programs that run beside the API."""

from sqlalchemy import column, exists, func, select, table
from sqlalchemy.ext.asyncio import AsyncSession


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
