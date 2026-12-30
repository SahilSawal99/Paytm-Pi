from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.database import get_session
from app.core.security import read_session_token
from app.models import User
from app.models.enums import Role

SESSION_COOKIE = "riskshield_session"


def get_app_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


SessionDep = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]


async def get_current_user(request: Request, session: SessionDep, settings: SettingsDep) -> User:
    """Reads the user on every request, so disabling someone takes effect at once."""
    token = request.cookies.get(SESSION_COOKIE)
    user_id = read_session_token(token, settings.jwt_secret.get_secret_value()) if token else None
    user = await session.get(User, user_id) if user_id else None
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Please sign in.")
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
