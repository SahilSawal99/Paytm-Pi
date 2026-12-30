"""Create the first admin and analyst: uv run python -m app.seed

Safe to run again. Accounts that already exist are left as they are.
"""

import asyncio

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import SeedSettings, get_settings
from app.core.database import create_engine
from app.core.security import hash_password
from app.models import User
from app.models.enums import Role


async def seed_users(session: AsyncSession, seed: SeedSettings) -> dict[str, bool]:
    """Returns each email and whether it was created."""
    accounts = [
        (seed.seed_admin_email, seed.seed_admin_password, Role.ADMIN),
        (seed.seed_analyst_email, seed.seed_analyst_password, Role.ANALYST),
    ]
    created: dict[str, bool] = {}
    for raw_email, password, role in accounts:
        email = raw_email.strip().lower()
        result = await session.scalar(
            insert(User)
            .values(
                email=email, password_hash=hash_password(password.get_secret_value()), role=role
            )
            .on_conflict_do_nothing(index_elements=[User.email])
            .returning(User.id)
        )
        created[email] = result is not None
    return created


async def main() -> None:
    engine = create_engine(get_settings().database_url)
    async with AsyncSession(engine) as session, session.begin():
        for email, created in (await seed_users(session, SeedSettings())).items():
            print(f"{email}: {'created' if created else 'already exists, unchanged'}")
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
