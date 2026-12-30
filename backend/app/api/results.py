from fastapi import APIRouter, HTTPException, status

from app.api.dependencies import CurrentUser, SessionDep
from app.schemas.common import TimeRange
from app.schemas.results import ResultsResponse
from app.services import results as service
from app.services.time_limit import TooSlowError

router = APIRouter(tags=["results"])


@router.get("/results")
async def results(
    user: CurrentUser, session: SessionDep, range: TimeRange = TimeRange.MONTH
) -> ResultsResponse:
    """How payments from this period were decided, compared with how they turned out."""
    try:
        return await service.measure(session, range)
    except TooSlowError:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "This took too long. Please choose a shorter time range.",
        ) from None
