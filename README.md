# RiskShield

A fraud decision platform. It scores payment, login, signup and promo events and
returns allow, challenge, hold or block, with reasons. All data is synthetic.

Version 1 is being built in steps. So far: the decision API, rules, staff login
and the dashboard. The simulator comes next.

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
uv run python -m app.seed     # one admin, one analyst, an API key and five rules

cd ../frontend
npm ci
```

## Start

Run each in its own terminal, with Docker running:

```bash
cd backend && uv run python -m app --reload
```

```bash
cd frontend && npm run dev
```

Open <http://localhost:3000>. The emails and passwords are the `SEED_` lines in `.env`:

```bash
grep SEED_ .env
```

API docs are at <http://127.0.0.1:8000/docs>.

| Page | What it's for |
| --- | --- |
| Overview | Total events, approval rate, blocked amount, open cases |
| Transactions | Every event, its decision and the reasons |
| Cases | Held and blocked payments to approve or reject, with notes |
| Rules | Admins create, edit and turn rules on or off. Analysts can read them |
| Audit log | Sign-ins, rule changes and case actions. Admins only |

## Ask for a decision

From the repository root, with the API running:

```bash
KEY=$(grep '^SEED_API_KEY=' .env | cut -d= -f2)
curl -s http://127.0.0.1:8000/v1/decisions \
  -H "X-API-Key: $KEY" \
  -H "Idempotency-Key: demo-1" \
  -H "Content-Type: application/json" \
  -d '{"type": "payment", "customer_id": "cust_demo", "device_id": "dev_demo",
       "amount_paise": 2500000, "payee_id": "payee_7",
       "occurred_at": "2026-12-30T10:00:00Z"}'
```

The answer is `hold`, because ₹25,000 from a brand-new device matches a rule. Run it
again and you get the same `decision_id`. Change the amount but keep the key and you
get HTTP 409.

`type` can also be `login` (with `success`), `signup` or `promo` (with `promo_code`).

| Starter rule | When | Outcome |
| --- | --- | --- |
| New device, large amount | Device used under 24 hours by this customer, ₹20,000 or more | Hold |
| Repeated failed logins | 5 or more in 30 minutes, then a payment | Hold |
| Many accounts on one device | Promo used, 5 or more accounts in 24 hours | Block |
| High amount | ₹50,000 or more | Challenge |
| Too many payments | More than 10 in 10 minutes | Block |

If several rules match, the strongest wins: block, hold, challenge, allow. Held and
blocked payments open a case.

## Good to know

- Approval rate is allowed payments ÷ all payments, at the moment of the decision.
  Approving a case later doesn't change it.
- Approving or rejecting a case is recorded here. Nothing is sent to the payment system.
- Five wrong passwords in a row lock an email for up to 15 minutes.
- A session lasts 8 hours. Disabling a user ends their access at once.
- Changing a `SEED_` password or key in `.env` doesn't change one that already exists.
- Counts such as "payments in 10 minutes" come from Redis. PostgreSQL takes over while
  Redis is down, and until Redis has a full window of data again.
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
