from datetime import timedelta

from fastapi import APIRouter, HTTPException, Request, Response, status

from app.api.dependencies import (
    SESSION_COOKIE,
    SessionDep,
    SessionId,
    SettingsDep,
    SignedInUser,
)
from app.core.security import create_session_token
from app.models import User
from app.schemas.auth import CurrentUserResponse, LoginRequest, PasswordChange
from app.services.auth import (
    FAILURE_WINDOW,
    InvalidCredentialsError,
    PasswordExpiredError,
    SessionEndedError,
    SignInBusyError,
    TooManyAttemptsError,
    sign_in,
    sign_out,
    start_session,
)
from app.services.passwords import UnsuitablePasswordError, change_password

router = APIRouter(prefix="/auth", tags=["auth"])


def _refused(error: TooManyAttemptsError | SignInBusyError) -> HTTPException:
    if isinstance(error, TooManyAttemptsError):
        detail = "Too many attempts. Please try again in 15 minutes."
        wait = int(FAILURE_WINDOW.total_seconds())
    else:
        detail, wait = "Another attempt for this email is in progress. Please try again.", 1
    return HTTPException(
        status.HTTP_429_TOO_MANY_REQUESTS, detail, headers={"Retry-After": str(wait)}
    )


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
    except PasswordExpiredError:
        await session.commit()
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "This temporary password no longer works. Please ask an admin for a new one.",
        ) from None
    except (TooManyAttemptsError, SignInBusyError) as error:
        raise _refused(error) from None
    lifetime = timedelta(hours=settings.session_hours)
    started = await start_session(session, user, lifetime)
    await session.commit()

    response.set_cookie(
        SESSION_COOKIE,
        create_session_token(
            started.id, settings.jwt_secret.get_secret_value(), started.expires_at
        ),
        max_age=int(lifetime.total_seconds()),
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
    )
    return user


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request,
    response: Response,
    user: SignedInUser,
    session_id: SessionId,
    session: SessionDep,
) -> None:
    await sign_out(session, request, user, session_id)
    await session.commit()
    response.delete_cookie(SESSION_COOKIE)


@router.get("/me", response_model=CurrentUserResponse)
async def me(user: SignedInUser) -> User:
    return user


@router.post("/password", status_code=status.HTTP_204_NO_CONTENT)
async def change_own_password(
    body: PasswordChange,
    request: Request,
    user: SignedInUser,
    session_id: SessionId,
    session: SessionDep,
) -> None:
    """Also signs them out everywhere else. A wrong current password counts as a failed sign-in."""
    try:
        await change_password(
            session, request, user, session_id, body.current_password, body.new_password
        )
    except UnsuitablePasswordError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    except InvalidCredentialsError:
        await session.commit()  # keep the record of the failed attempt
        # Not 401, because they are still signed in.
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Your current password is incorrect."
        ) from None
    except SessionEndedError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Please sign in.") from None
    except (TooManyAttemptsError, SignInBusyError) as error:
        raise _refused(error) from None
    await session.commit()
