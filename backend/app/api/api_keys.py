from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response, status

from app.api.dependencies import CurrentAdmin, SessionDep, SessionId
from app.api.refusals import ADMIN_CHANGES, Refusals, explained, keep_out_of_caches
from app.models import ApiKey
from app.schemas.api_keys import ApiKeyCreate, ApiKeyReplace, ApiKeySummary, NewApiKey
from app.services import api_keys as service
from app.services.time_limit import TooSlowError

router = APIRouter(prefix="/api-keys", tags=["API keys"])

REFUSALS: Refusals = {
    **ADMIN_CHANGES,
    service.KeyNotFoundError: (404, "This API key doesn't exist."),
    service.KeyNameTakenError: (409, "Another API key already has this name."),
    service.KeyReplacedError: (
        409,
        "Someone else has just replaced this key. Ask them for the new one, or try again.",
    ),
    service.KeyOffError: (
        409,
        "This key is switched off. Switch it on instead, which gives you a new one.",
    ),
    service.KeyOnError: (409, "Someone else has switched this key on already."),
}


@router.get("", response_model=list[ApiKeySummary])
async def list_keys(admin: CurrentAdmin, session: SessionDep) -> Sequence[ApiKey]:
    return await service.list_keys(session)


@router.get("/last-events")
async def last_events(admin: CurrentAdmin, session: SessionDep) -> dict[UUID, datetime | None]:
    """Separate from the list, so that a slow answer never delays switching off a key."""
    try:
        return await service.last_events(session)
    except TooSlowError:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Finding the last events took too long."
        ) from None


@router.post("", status_code=status.HTTP_201_CREATED)
async def add_key(
    body: ApiKeyCreate,
    request: Request,
    response: Response,
    admin: CurrentAdmin,
    session_id: SessionId,
    session: SessionDep,
) -> NewApiKey:
    keep_out_of_caches(response)
    with explained(REFUSALS):
        return await service.add_key(session, request, session_id, body.name)


@router.post("/{key_id}/replace")
async def replace_key(
    key_id: UUID,
    body: ApiKeyReplace,
    request: Request,
    response: Response,
    admin: CurrentAdmin,
    session_id: SessionId,
    session: SessionDep,
) -> NewApiKey:
    """The new key can report on what the old one sent."""
    keep_out_of_caches(response)
    with explained(REFUSALS):
        return await service.replace_key(
            session, request, session_id, key_id, body.version, body.old_key_stops
        )


@router.post("/{key_id}/disable", response_model=ApiKeySummary)
async def switch_off(
    key_id: UUID,
    request: Request,
    admin: CurrentAdmin,
    session_id: SessionId,
    session: SessionDep,
) -> ApiKey:
    with explained(REFUSALS):
        return await service.switch_off(session, request, session_id, key_id)


@router.post("/{key_id}/enable")
async def switch_on(
    key_id: UUID,
    request: Request,
    response: Response,
    admin: CurrentAdmin,
    session_id: SessionId,
    session: SessionDep,
) -> NewApiKey:
    keep_out_of_caches(response)
    with explained(REFUSALS):
        return await service.switch_on(session, request, session_id, key_id)
