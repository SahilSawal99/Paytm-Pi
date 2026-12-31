from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.dependencies import CurrentUser, SessionDep
from app.models.enums import AlertKind
from app.schemas.alerts import AlertsResponse
from app.schemas.common import PageParams
from app.services.alert_pages import list_alerts

router = APIRouter(tags=["alerts"])


@router.get("/alerts")
async def alerts(
    user: CurrentUser,
    session: SessionDep,
    page: Annotated[PageParams, Depends()],
    kind: AlertKind | None = None,
) -> AlertsResponse:
    """What needed a person, newest first."""
    return await list_alerts(session, page, kind)
