from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.database import get_session
from app.core.security import read_session_token
from app.models import StaffSession, User
from app.models.enums import Role

SESSION_COOKIE = "riskshield_session"


def get_app_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


SessionDep = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]


def get_session_id(request: Request, settings: SettingsDep) -> UUID:
    """The session in the cookie. It may have ended, which get_signed_in_user checks."""
    token = request.cookies.get(SESSION_COOKIE)
    session_id = (
        read_session_token(token, settings.jwt_secret.get_secret_value()) if token else None
    )
    if session_id is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Please sign in.")
    return session_id


SessionId = Annotated[UUID, Depends(get_session_id)]


async def get_signed_in_user(session: SessionDep, session_id: SessionId) -> User:
    """Reads both on every request, so signing out or disabling someone takes effect at once."""
    user = await session.scalar(
        select(User)
        .join(StaffSession, StaffSession.user_id == User.id)
        .where(StaffSession.id == session_id, User.is_active)
    )
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Please sign in.")
    return user


# Only for what someone may do before they have chosen a password of their own.
SignedInUser = Annotated[User, Depends(get_signed_in_user)]


def get_current_user(user: SignedInUser) -> User:
    if user.must_change_password:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Please choose your own password first.")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_admin(user: CurrentUser) -> User:
    if user.role != Role.ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only an admin can do this.")
    return user


CurrentAdmin = Annotated[User, Depends(require_admin)]


def check_origin(request: Request, settings: SettingsDep) -> None:
    """Stop other websites from making changes with a signed-in user's cookie."""
    origin = request.headers.get("origin")
    if (
        request.method not in {"GET", "HEAD", "OPTIONS"}
        and origin is not None
        and origin not in settings.allowed_origins
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This request came from another site.")
