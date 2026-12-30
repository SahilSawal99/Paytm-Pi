"""Give someone a temporary password, for when no admin can sign in:

    uv run python -m app.reset_password EMAIL

Whoever can run this can read the whole database anyway, so it asks for nothing else.
"""

import argparse
import asyncio
import sys

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.database import create_engine
from app.models import User
from app.services.auth import lock_email
from app.services.passwords import give_temporary_password


class CannotResetError(Exception):
    """The message says why, and is fit to show."""


async def reset(settings: Settings, email: str) -> str:
    """What to tell the person who ran it."""
    email = email.strip().lower()
    engine = create_engine(settings.database_url)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            await lock_email(session, email)
            user = await session.scalar(select(User).where(User.email == email))
            if user is None:
                raise CannotResetError(f"Nobody on the staff has the email {email}.")
            if not user.is_active:
                raise CannotResetError(f"{email} is disabled, so a new password wouldn't help.")
            password = await give_temporary_password(session, None, user)
            expires_at = user.password_expires_at
            await session.commit()
    finally:
        await engine.dispose()
    assert expires_at is not None  # noqa: S101  # just set
    return (
        f"Temporary password for {email}: {password}\n"
        f"It works until {expires_at.astimezone():%-d %B %Y, %H:%M %Z}. "
        "After signing in, they have to choose their own.\n"
        "This account has been signed out everywhere."
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="python -m app.reset_password", description="Give someone a temporary password."
    )
    parser.add_argument("email")
    try:
        print(asyncio.run(reset(get_settings(), parser.parse_args().email)))
    except CannotResetError as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()
