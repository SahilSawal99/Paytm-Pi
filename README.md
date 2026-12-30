# RiskShield

A fraud decision platform. It scores payment, login, signup and promo events and
returns allow, challenge, hold or block, with reasons. All data is synthetic.

Version 1 is being built in steps. So far: database, migrations and a health check.

## What you need

- Docker, running
- [uv](https://docs.astral.sh/uv/) (installs Python 3.13 for you)

## Start

```bash
cp .env.example .env          # then set POSTGRES_PASSWORD
docker compose up -d --wait   # PostgreSQL on 5434, Redis on 6380
cd backend
uv sync
uv run alembic upgrade head
uv run uvicorn --factory app.main:create_app --reload --port 8000
```

Open <http://127.0.0.1:8000/health>. API docs are at <http://127.0.0.1:8000/docs>.

| Status | Meaning |
| --- | --- |
| `ok` | PostgreSQL and Redis both respond |
| `degraded` | Redis is down; the service still works |
| `unavailable` (HTTP 503) | PostgreSQL is down |

## Test

From `backend/`, with Docker running:

```bash
uv run pytest
uv run ruff check . && uv run ruff format --check . && uv run mypy
```

Tests use their own databases (`riskshield_test*`) and never touch your data.

## Stop

`docker compose down` keeps your data. Adding `-v` deletes it.
