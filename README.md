# RiskShield

A fraud decision platform. It scores payment, login, signup and promo events and
returns allow, challenge, hold or block, with reasons. All data is synthetic.

Version 1 is being built in steps. So far: database, health check and staff login.

## What you need

- Docker, running
- [uv](https://docs.astral.sh/uv/) (installs Python 3.13 for you)
- Node 24 or later

## Set up once

From the repository root. The first line creates `.env` with random secrets and
does nothing if you already have one.

```bash
[ -f .env ] || perl -pe 's/=change-me/"=".substr(`openssl rand -hex 24`,0,48)/e' .env.example > .env
docker compose up -d --wait   # PostgreSQL on 5434, Redis on 6380

cd backend
uv sync
uv run alembic upgrade head
uv run python -m app.seed     # creates one admin and one analyst

cd ../frontend
npm ci
```

## Start

Run each in its own terminal, with Docker running:

```bash
cd backend && uv run uvicorn --factory app.main:create_app --reload --port 8000
```

```bash
cd frontend && npm run dev
```

Open <http://localhost:3000>. The emails and passwords are the `SEED_` lines in `.env`:

```bash
grep SEED_ .env
```

API docs are at <http://127.0.0.1:8000/docs>.

## Good to know

- Five wrong passwords in a row lock an email for up to 15 minutes.
- A session lasts 8 hours. Disabling a user ends their access at once.
- Changing a `SEED_` password in `.env` doesn't change an account that already exists.
- `/health` returns `ok`, `degraded` (Redis is down, the service still works) or
  `unavailable` with HTTP 503 (PostgreSQL is down).

## Test

With Docker running. Tests use their own databases (`riskshield_test*`) and never
touch your data.

```bash
cd backend
uv run pytest
uv run ruff check . && uv run ruff format --check . && uv run mypy
```

```bash
cd frontend
npm run lint && npm run typecheck
npx playwright install chromium   # first time only
npm run test:e2e
```

## Stop

`docker compose down` keeps your data. Adding `-v` deletes it.
