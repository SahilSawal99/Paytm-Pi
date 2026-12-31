from fastapi import APIRouter, HTTPException, Request, status

from app.api.dependencies import CurrentUser, SessionDep
from app.schemas.decisions import Reference
from app.schemas.devices import DeviceReviewCreate, DeviceReviewResponse
from app.services import devices as service

router = APIRouter(prefix="/devices", tags=["devices"])

NOT_FOUND = HTTPException(status.HTTP_404_NOT_FOUND, "No event has come from this device.")


@router.post("/{device_id}/review", status_code=status.HTTP_201_CREATED)
async def review_device(
    device_id: Reference,
    body: DeviceReviewCreate,
    request: Request,
    user: CurrentUser,
    session: SessionDep,
) -> DeviceReviewResponse:
    """Mark a device as used for fraud, or clear it for 30 days. The latest review counts."""
    try:
        return await service.review_device(
            session, request, user, device_id, body.verdict, body.note
        )
    except service.DeviceNotFoundError:
        raise NOT_FOUND from None
