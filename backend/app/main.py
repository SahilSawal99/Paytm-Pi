import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, FastAPI, Request, Response, status
from fastapi.exceptions import RequestValidationError

from app.api import (
    accounts,
    alerts,
    api_keys,
    audit_log,
    auth,
    cases,
    decisions,
    devices,
    health,
    overview,
    results,
    rules,
    staff,
    transactions,
)
from app.api.dependencies import check_origin
from app.core.config import Settings, get_settings
from app.core.database import create_engine
from app.core.logging import hide_ids_in_request_log
from app.core.rate_limit import RateLimiter
from app.core.redis import create_redis
from app.rules.counters import Counters


async def explain_invalid_input(request: Request, error: RequestValidationError) -> Response:
    """Which part is wrong, and why. FastAPI's own answer also repeats what was sent, which may be
    a password, or text that can't be sent back.
    """
    problems = [{key: problem[key] for key in ("type", "loc", "msg")} for problem in error.errors()]
    # Escapes everything unusual, such as half a character in the name of a field.
    content = json.dumps({"detail": problems}, ensure_ascii=True)
    return Response(content, status.HTTP_422_UNPROCESSABLE_CONTENT, media_type="application/json")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    hide_ids_in_request_log()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.engine = create_engine(settings.database_url)
        app.state.redis = create_redis(settings.redis_url)
        app.state.counters = Counters(app.state.redis)
        try:
            yield
        finally:
            await app.state.redis.aclose()
            await app.state.engine.dispose()

    app = FastAPI(title="RiskShield API", version="1.0.0", lifespan=lifespan)
    app.exception_handler(RequestValidationError)(explain_invalid_input)
    app.state.settings = settings
    app.state.rate_limiter = RateLimiter(settings.decisions_per_second)
    # Separate, so a large batch of reports can't get payments refused.
    app.state.report_limiter = RateLimiter(settings.decisions_per_second)
    # Nor can anything else get the end of an extra check refused, while a customer waits.
    app.state.check_limiter = RateLimiter(settings.decisions_per_second)
    # Asking about many held payments at once can't get any of these refused either.
    app.state.staff_decision_limiter = RateLimiter(settings.decisions_per_second)
    # And nothing else can get an emergency stop refused.
    app.state.stop_limiter = RateLimiter(settings.decisions_per_second)

    # Everything the dashboard calls. It signs in with a cookie, so writes check the origin.
    dashboard = APIRouter(prefix="/api", dependencies=[Depends(check_origin)])
    pages = (
        *(auth, overview, transactions, cases, alerts, accounts, devices, rules, results),
        audit_log,
    )
    for page in pages:
        dashboard.include_router(page.router)
    for setting in (staff, api_keys):
        dashboard.include_router(setting.router)

    app.include_router(health.router)
    app.include_router(decisions.router)
    app.include_router(dashboard)
    return app
