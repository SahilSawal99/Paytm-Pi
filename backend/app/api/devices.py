from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from app.api.dependencies import CurrentUser, SessionDep
from app.schemas.common import Page, PageParams
from app.schemas.decisions import Reference
from app.schemas.devices import (
    DeviceDetail,
    DeviceFilter,
    DeviceReviewCreate,
    DeviceReviewResponse,
    DeviceSummary,
)
from app.services import device_pages as pages
from app.services import devices as service

router = APIRouter(prefix="/devices", tags=["devices"])

NOT_FOUND = HTTPException(status.HTTP_404_NOT_FOUND, "No event has come from this device.")


@router.get("")
async def list_devices(
    user: CurrentUser,
    session: SessionDep,
    page: Annotated[PageParams, Depends()],
    show: DeviceFilter = DeviceFilter.SUSPECT,
    device: Annotated[str | None, Query(max_length=100, pattern=r"^[^\x00]*$")] = None,
) -> Page[DeviceSummary]:
    """Devices with fraud against the most customers first. `device` matches the start of the ID."""
    return await pages.list_devices(session, page, show=show, starts_with=device)


@router.get("/{device_id}")
async def get_device(device_id: Reference, user: CurrentUser, session: SessionDep) -> DeviceDetail:
    try:
        return await pages.get_device(session, device_id)
    except service.DeviceNotFoundError:
        raise NOT_FOUND from None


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
