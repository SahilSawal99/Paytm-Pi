from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, FastAPI

from app.api import auth, health
from app.api.dependencies import check_origin
from app.core.config import Settings, get_settings
from app.core.database import create_engine
from app.core.redis import create_redis


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.engine = create_engine(settings.database_url)
        app.state.redis = create_redis(settings.redis_url)
        try:
            yield
        finally:
            await app.state.redis.aclose()
            await app.state.engine.dispose()

    app = FastAPI(title="RiskShield API", version="1.0.0", lifespan=lifespan)
    app.state.settings = settings

    # Everything the dashboard calls. It signs in with a cookie, so writes check the origin.
    dashboard = APIRouter(prefix="/api", dependencies=[Depends(check_origin)])
    dashboard.include_router(auth.router)

    app.include_router(health.router)
    app.include_router(dashboard)
    return app
