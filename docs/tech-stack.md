# RiskShield tech stack

Fraud decision platform inspired by Paytm Pi · 30 December 2026

## Summary

Use **FastAPI + PostgreSQL + Redis** for the backend and **Next.js** for the dashboard, all running in Docker. RiskShield is a working name.

| Layer | Choice | Why |
| --- | --- | --- |
| Language | Python 3.13 | Mature library support for APIs and ML |
| API | FastAPI, Pydantic v2, Uvicorn | Fast, typed, automatic API docs |
| Database | PostgreSQL 18 or 19 | Transactions, strong constraints, JSONB for rule definitions |
| Cache and counters | Redis 8 | Counts like “payments in the last 10 minutes” |
| Event queue | Redis Streams first, Kafka later | You already have Redis |
| Data access | SQLAlchemy 2 (async), asyncpg, Alembic | Queries and versioned migrations |
| ML | scikit-learn, XGBoost, SHAP | Scoring, anomalies and explanations |
| Frontend | Next.js 16, TypeScript, Node 26 LTS | Server rendering and routing |
| Tests | pytest, httpx, Playwright, k6 | Unit, API, browser and load tests |
| Quality and delivery | Ruff, mypy, GitHub Actions | Checks on every push |

## Database design

PostgreSQL is the source of truth. Redis holds only data you can rebuild. A Paytm risk engineering job listing also names Postgres, along with MySQL and Cassandra, but you do not need the last two.

| Table | Holds |
| --- | --- |
| users, devices | Customers and the devices they use |
| events | Sign-ups, logins, offers and payments, partitioned by date |
| rules, rule\_versions | Rule definitions and their history |
| decisions | Allow, challenge, hold or block, with reasons |
| cases, case\_notes | Analyst review queue |
| labels | Confirmed fraud or genuine, used for retraining |
| account\_links | Who pays whom and who shares a device |
| audit\_log | Append-only record of every change |

Fintech rules to follow from day one:

- Store money as integer paise or `NUMERIC`, never as a float.
- Require an idempotency key so a retried request is not processed twice.
- Store times in UTC.
- Mask phone numbers and account IDs in logs.

## How a payment flows

1. A client sends an event to `POST /v1/decisions` with a signed API key.
2. FastAPI validates it and reads counters from Redis.
3. The rule engine and ML model score it.
4. The API returns the decision and reasons.
5. A background worker reads the stream, saves data, opens cases and sends alerts.

Target a p99 response under 50 ms and measure it with k6. Keep every external API and LLM call out of this path. Device and location data should be collected earlier or cached.

Build rules as JSON conditions with your own safe evaluator. Never run user-written rules with `eval`.

## Third-party services

Start with free or mock versions. Check current pricing and limits before signing up.

| Need | Suggested | Notes |
| --- | --- | --- |
| Staff login and roles | Keycloak | Runs in Docker. Roles: admin, leader, manager, analyst |
| Device fingerprint | FingerprintJS open-source library | Check its licence for your version |
| IP location | MaxMind GeoLite2 | Local lookup, free account needed |
| SMS OTP | MSG91 or Twilio | Mock it in development. Real SMS in India needs DLT registration |
| Email | Resend or Amazon SES | Alerts and reports |
| Team alerts | Slack incoming webhook | Simple to set up |
| Test payments | Razorpay test mode or Paytm’s staging gateway | Never use real money |
| Case summaries and rule drafts | [Claude API](https://docs.claude.com/en/api/overview) | `claude-haiku-5-5` for cheap summaries, `claude-sonnet-5-6` for rule drafting |
| Error tracking | Sentry | Backend and frontend |
| Metrics | Prometheus and Grafana | Run in Docker |

Send the LLM only masked data, and have a person approve any rule it drafts.

## UI and UX

I found no published Paytm design system and could not confirm which frontend framework Paytm uses. The colours below follow a [Paytm-inspired student project](https://github.com/sakthinathan/Paytm-Suraksha-AI/pull/9), not an official guide.

Match the feel, but use your own name and logo. A copy of Paytm’s branding or login page could be mistaken for phishing.

| Token | Value |
| --- | --- |
| Primary blue | `#00BAF2` |
| Navy (header and text) | `#002970` |
| Page background | `#F5F7FA` |
| Cards | `#FFFFFF` |
| Status | Green allow, amber challenge, orange hold, red block |

The blue is light, so put navy text on blue buttons to keep them readable.

**Frontend libraries:** Tailwind CSS, shadcn/ui, lucide-react icons, TanStack Query and Table, React Hook Form with Zod, Recharts for charts, React Flow for the rule builder and mule-account graph.

**Screens:**

1. Login
2. Overview: fraud blocked, approval rate, false positives, latency
3. Live transactions
4. Case queue and case detail
5. Rule builder with shadow testing
6. Account network graph
7. Reports and audit log
8. Settings, users and API keys

Design rules: left sidebar, clear cards, dense but readable tables, a reason shown beside every decision, confirmation before blocking, and loading, empty and error states on every screen.

## Set up your PC

You already have Docker, PostgreSQL and Redis.

**Install:** Git, VS Code, [uv](https://docs.astral.sh/uv/) for Python, Node 26 LTS, DBeaver, Redis Insight, Bruno or Postman, k6 and Claude Code.

**VS Code extensions:** Python, Pylance, Ruff, Container Tools, PostgreSQL, ESLint, Prettier, Tailwind CSS IntelliSense, GitLens.

Your local PostgreSQL and Redis may already use ports 5432 and 6379, so this file uses 5433 and 6380.

```yaml
services:
  db:
    image: postgres:19
    environment:
      POSTGRES_DB: riskshield
      POSTGRES_USER: risk
      POSTGRES_PASSWORD: ${DB_PASSWORD}
    ports: ["127.0.0.1:5433:5432"]
    volumes: ["pgdata:/var/lib/postgresql"]
  redis:
    image: redis:8
    ports: ["127.0.0.1:6380:6379"]
volumes:
  pgdata:
```

Put `DB_PASSWORD` in a `.env` file and add that file to `.gitignore`.

```bash
uv init backend && cd backend
uv python pin 3.13
uv add fastapi "uvicorn[standard]" pydantic-settings "sqlalchemy[asyncio]" asyncpg alembic redis scikit-learn xgboost shap anthropic
uv add --dev pytest httpx ruff mypy
cd .. && npx create-next-app@latest frontend
```

## Project layout

```text
riskshield/
  backend/app/
    api/        routes
    rules/      rule engine
    ml/         training and scoring
    models/     database models
    services/   decisions, cases, alerts
    workers/    stream consumers
  backend/tests/
  frontend/
  simulator/    fake UPI-style traffic
  infra/        compose and monitoring
  docs/
```

## Production-ready checklist

- [ ] Role checks on every endpoint
- [ ] Rate limits and signed API requests
- [ ] Secrets kept out of Git
- [ ] HTTPS in any hosted environment
- [ ] Database backups, with a tested restore
- [ ] Health checks, structured logs and metrics
- [ ] A defined fallback when Redis or the model is down
- [ ] Automated tests and CI passing
- [ ] Load test results in the README
- [ ] Only synthetic or public data

## Build order

1. Setup, database and login
2. Event API, rule engine and decisions
3. Simulator and the three fraud types
4. Dashboard and case queue
5. Rule builder and shadow testing
6. ML scoring and mule graph
7. LLM analyst help, monitoring and hardening

## Prompt to give Claude

> Read this document and build RiskShield one phase at a time, following the build order. Before writing code, show the plan, database schema and API contract for the current phase. Include tests, run them, and stop for my review after each phase. Ask before adding a paid service or changing the stack.
