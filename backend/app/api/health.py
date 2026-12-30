import asyncio
import logging
from collections.abc import Awaitable
from typing import Literal

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

logger = logging.getLogger(__name__)
router = APIRouter(tags=["health"])

CHECK_TIMEOUT_SECONDS = 2.0

CheckResult = Literal["ok", "unavailable"]


class HealthChecks(BaseModel):
    database: CheckResult
    redis: CheckResult


class Health(BaseModel):
    status: Literal["ok", "degraded", "unavailable"]
    checks: HealthChecks


async def _query_database(engine: AsyncEngine) -> None:
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))


async def _run_check(name: str, check: Awaitable[object]) -> CheckResult:
    try:
        async with asyncio.timeout(CHECK_TIMEOUT_SECONDS):
            await check
    except Exception as error:
        # Only the type is logged: driver messages can contain connection details.
        logger.warning("Health check failed: %s (%s)", name, type(error).__name__)
        return "unavailable"
    return "ok"


@router.get("/health", responses={503: {"model": Health}})
async def health(request: Request, response: Response) -> Health:
    """PostgreSQL is required. Without Redis the service still works, but is degraded."""
    database, redis = await asyncio.gather(
        _run_check("database", _query_database(request.app.state.engine)),
        _run_check("redis", request.app.state.redis.ping()),
    )
    checks = HealthChecks(database=database, redis=redis)
    if database != "ok":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return Health(status="unavailable", checks=checks)
    return Health(status="ok" if redis == "ok" else "degraded", checks=checks)
