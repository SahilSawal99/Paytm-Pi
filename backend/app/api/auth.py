from datetime import timedelta

from fastapi import APIRouter, HTTPException, Request, Response, status

from app.api.dependencies import SESSION_COOKIE, CurrentUser, SessionDep, SettingsDep
from app.core.security import create_session_token
from app.models import User
from app.schemas.auth import CurrentUserResponse, LoginRequest
from app.services import audit
from app.services.auth import (
    FAILURE_WINDOW,
    InvalidCredentialsError,
    SignInBusyError,
    TooManyAttemptsError,
    sign_in,
)

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=CurrentUserResponse)
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
) -> User:
    try:
        user = await sign_in(session, request, body.email, body.password)
    except InvalidCredentialsError:
        await session.commit()  # keep the record of the failed attempt
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "The email or password is incorrect."
        ) from None
    except TooManyAttemptsError:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many attempts. Please try again in 15 minutes.",
            headers={"Retry-After": str(int(FAILURE_WINDOW.total_seconds()))},
        ) from None
    except SignInBusyError:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Another sign-in for this email is in progress. Please try again.",
            headers={"Retry-After": "1"},
        ) from None
    await session.commit()

    lifetime = timedelta(hours=settings.session_hours)
    response.set_cookie(
        SESSION_COOKIE,
        create_session_token(user.id, settings.jwt_secret.get_secret_value(), lifetime),
        max_age=int(lifetime.total_seconds()),
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
    )
    return user


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request, response: Response, user: CurrentUser, session: SessionDep
) -> None:
    audit.record(
        session, request, "logout", actor_id=user.id, target_type="user", target_id=user.id
    )
    await session.commit()
    response.delete_cookie(SESSION_COOKIE)


@router.get("/me", response_model=CurrentUserResponse)
async def me(user: CurrentUser) -> User:
    return user
