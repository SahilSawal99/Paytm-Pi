from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.main import create_app

UNUSED_PORT = 1


async def get_health(settings: Settings) -> tuple[int, dict[str, object]]:
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app), base_url="http://test") as client,
    ):
        response = await client.get("/health")
    return response.status_code, response.json()


async def test_health_is_ok_when_both_services_respond(client: AsyncClient) -> None:
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "checks": {"database": "ok", "redis": "ok"}}


async def test_health_is_degraded_without_redis(settings: Settings, migrated: None) -> None:
    broken = settings.model_copy(update={"redis_url": f"redis://127.0.0.1:{UNUSED_PORT}/0"})
    status, body = await get_health(broken)
    assert status == 200
    assert body == {"status": "degraded", "checks": {"database": "ok", "redis": "unavailable"}}


async def test_health_fails_without_database(settings: Settings) -> None:
    broken = settings.model_copy(update={"postgres_port": UNUSED_PORT})
    status, body = await get_health(broken)
    assert status == 503
    assert body == {"status": "unavailable", "checks": {"database": "unavailable", "redis": "ok"}}
