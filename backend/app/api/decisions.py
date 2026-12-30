import hashlib
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Security, status
from fastapi.security import APIKeyHeader
from sqlalchemy import bindparam, select

from app.api.dependencies import SessionDep
from app.core.rate_limit import RateLimiter
from app.models import ApiKey
from app.schemas.decisions import DecisionRequest, DecisionResponse, Reason
from app.services.decisions import IdempotencyConflictError, decide

router = APIRouter(prefix="/v1", tags=["decisions"])

ACTIVE_KEY = select(ApiKey.id).where(ApiKey.key_hash == bindparam("hash"), ApiKey.is_active)

_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def hash_api_key(key: str) -> str:
    # Keys are long and random, so a fast hash is safe here, unlike for passwords.
    return hashlib.sha256(key.encode()).hexdigest()


async def get_api_key_id(
    request: Request,
    session: SessionDep,
    key: Annotated[str | None, Security(_api_key_header)],
) -> UUID:
    if key:
        key_id = await session.scalar(ACTIVE_KEY, {"hash": hash_api_key(key)})
        if key_id:
            _check_rate(request, key_id)
            return key_id
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, "A valid X-API-Key header is required.")


def _check_rate(request: Request, api_key_id: UUID) -> None:
    limiter: RateLimiter = request.app.state.rate_limiter
    if wait := limiter.wait_seconds(api_key_id):
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many requests with this API key. Please slow down and try again.",
            headers={"Retry-After": str(wait)},
        )


@router.post(
    "/decisions",
    responses={
        409: {"description": "Idempotency key reused"},
        429: {"description": "Too many requests. Wait for the seconds in Retry-After"},
    },
)
async def create_decision(
    body: DecisionRequest,
    request: Request,
    session: SessionDep,
    api_key_id: Annotated[UUID, Depends(get_api_key_id)],
    idempotency_key: Annotated[str, Header(pattern=r"^[\x21-\x7E]{1,255}$")],
) -> DecisionResponse:
    """Score an event. Send the same Idempotency-Key again to retry safely."""
    try:
        decision = await decide(
            session, request.app.state.counters, api_key_id, idempotency_key, body
        )
    except IdempotencyConflictError:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This Idempotency-Key was already used for a different request.",
        ) from None
    return DecisionResponse(
        decision_id=decision.id,
        outcome=decision.outcome,
        reasons=[Reason.model_validate(reason) for reason in decision.reasons],
    )
