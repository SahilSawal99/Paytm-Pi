# RiskShield

A fraud decision platform. Send it a payment, login, signup or promo event and it answers
allow, challenge, hold or block, with reasons. Staff review stopped payments on a dashboard.

This is a learning project. All data is made up: never put real customer data in it.

## What you need

- Docker, running
- [uv](https://docs.astral.sh/uv/) (installs Python 3.13 for you)
- Node 24 or later
- Free ports: 3000, 5434, 6380 and 8000

## Set up once

From the repository root:

```bash
# Creates .env with random passwords. Does nothing if you already have one.
[ -f .env ] || perl -pe 's/=change-me/"=".substr(`openssl rand -hex 24`,0,48)/e' .env.example > .env
docker compose up -d --wait

cd backend
uv sync
uv run alembic upgrade head
uv run python -m app.seed

cd ../frontend
npm ci
```

The seed step adds one admin, one analyst, an API key, seven rules and 200 made-up customers.
It is safe to run again. After getting a newer version of the code, run it again to update
the packages and the database, and to add any new starter rules.

## Start

Use two terminals, each starting from the repository root:

```bash
cd backend && uv run python -m app --reload
```

```bash
cd frontend && npm run dev
```

Your sign-in details are the `SEED_` lines in `.env`:

```bash
grep SEED_ .env
```

Now open <http://localhost:3000>. After a restart of your computer, run
`docker compose up -d --wait` before these two.

## Try it

1. Sign in as the analyst and open **Transactions**.
2. In a third terminal, from the repository root, send about 40 seconds of traffic:

   ```bash
   uv run simulator/run.py
   ```

   Decisions appear on the page as they are made. At the end, the simulator reports how
   many attacks were caught and how much ordinary activity was stopped by mistake. The
   attacks include mule rings. The ordinary activity includes busy shops and shared dinner
   bills, which look a little like mules and should not be stopped.
3. Open **Cases**, choose a held payment, add a note, then approve or reject it.
4. Sign in as the admin to edit **Rules** and read the **Audit log**.

For more traffic: `uv run simulator/run.py --normal 1000 --attacks 20 --rate 25`. If you run
it again within half an hour, some ordinary customers may be stopped, because they were
attacked in the earlier run or their payments from both runs add up to too many.

| Page | What it's for |
| --- | --- |
| Overview | Total events, approval rate, blocked amount, open cases |
| Transactions | Every event, its decision and the reasons |
| Cases | Held and blocked payments to approve or reject, with notes |
| Accounts | Money in and out of each account, who it came from and went to, and mule reviews |
| Rules | Admins create, edit and turn rules on or off. Analysts can read them |
| Audit log | Sign-ins, rule changes, case actions and account reviews. Admins only |

## Test a rule before turning it on

Open a rule, or start a new one, and choose **Run test**. RiskShield replays the rule on past
events and shows how many would match, which decisions would change, how many cases that adds,
and how staff judged the matching payments they have reviewed. Nothing live changes.

To watch a rule on new traffic first, save it switched off and test it again later. Every
decision stores the facts the rules saw, so the result is what the rule would have decided.
Events from before RiskShield recorded a fact are left out of tests that use it, and the
result says how many.

Each test compares one rule with the decisions made at the time. It can't show how
customers or fraudsters would have reacted.

## Ask for a decision yourself

From the repository root:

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
Full API docs are at <http://127.0.0.1:8000/docs>.

## Starter rules

| Rule | When | Decision |
| --- | --- | --- |
| New device, large amount | Device used under 24 hours by this customer, ₹20,000 or more | Hold |
| Repeated failed logins | 5 or more in 30 minutes, then a payment | Hold |
| Many accounts on one device | Promo used, 5 or more accounts in 24 hours | Block |
| High amount | ₹50,000 or more | Challenge |
| Too many payments | More than 10 in 10 minutes | Block |
| Money passed on quickly | Paid by 5 or more people and ₹25,000 or more in 24 hours, 80% or more passed on, not cleared by staff | Hold |
| Confirmed mule | Staff marked the payer or the payee as a mule | Block |

If several rules match, the strongest wins: block, hold, challenge, allow. Held and
blocked payments open a case.

## Money through an account

A mule account takes in stolen money and quickly passes it on. For each payment, rules can
check how many people paid this customer in the last 24 hours, how much they received, and
what share of it they have passed on, including this payment.

- The same ID is the same account, whether it is a `customer_id` or a `payee_id`.
- Allowed and challenged payments count as money moved. Held and blocked ones count only
  once staff approve their case, from that moment.
- On an account's page, staff can mark it as a mule, or clear it for 30 days, with a note. The
  latest review counts, and every review is in the audit log.
- The graph shows up to 50 accounts, those with the largest amounts, and the table below it
  lists the same ones. On a phone there is only the table.
- The first part of the money gets through, because a hold starts only at 80%. A mule who waits
  longer than 24 hours isn't noticed.
- An honest person who collects ₹25,000 or more from 5 or more people, for a group trip for
  example, and passes on 80% of it is held too. Clearing the account prevents that for 30 days.
- RiskShield sees only the payments sent to it, so cash and other banks are invisible.

## Back up and restore

A backup is one file with everything in the database: events, decisions, cases, rules, staff,
reviews and the audit log. You can make one while the app is running:

```bash
cd backend
uv run python -m app.backup
```

It goes in the `backups` folder, which Git ignores. To put one back, stop the API, then:

```bash
cd backend
uv run python -m app.restore ../backups/FILE.dump
```

You see what is in the backup and what is there now, and nothing changes until you type "yes".
The data from before is then saved as a backup too, so you can go back. A backup from an older
version of RiskShield is brought up to date.

- Restoring undoes everything since the backup, including staff who were disabled, rules that
  were changed and accounts that were marked. Check those afterwards.
- Everyone has to sign in again.
- For up to 24 hours, PostgreSQL does the counting that Redis normally does.
- The file isn't encrypted. It holds customer activity and password hashes, so keep it private,
  and restore only files that you made yourself.
- `.env` isn't in the backup. Keep a copy of it somewhere safe.
- Backups are made only when you run the command, on this computer. Old ones are never deleted.
  A server makes them daily, as [docs/server.md](docs/server.md) explains.

## Good to know

- Approval rate is allowed payments ÷ all payments, at the moment of the decision.
  Approving a case later doesn't change it.
- Approving or rejecting a case is recorded here. Nothing is sent to the payment system.
- Five wrong passwords in a row lock an email for up to 15 minutes.
- A session lasts 8 hours. Signing out ends it on the server too, so a copied cookie stops
  working. Other devices stay signed in. Disabling a user ends their access at once.
- Each API key can ask for 100 decisions at once, then 100 per second. Over that, the answer is
  HTTP 429, with the seconds to wait in `Retry-After`. Nothing is saved, so send the same
  request again. Change the limit with `DECISIONS_PER_SECOND` in `.env`, then restart the API.
- Changing a `SEED_` password or key in `.env` doesn't change one that already exists.
- Counts such as "payments in 10 minutes" come from Redis. PostgreSQL takes over while
  Redis is down, and until Redis has a full window of data again.
- <http://127.0.0.1:8000/health> returns `ok`, `degraded` (Redis is down, decisions still
  work) or `unavailable` with HTTP 503 (PostgreSQL is down).

## Put it on a server

[docs/server.md](docs/server.md) explains how to run everything on one Linux server, with HTTPS,
daily backups and limits for each IP address. To try that setup on your own computer, on spare
ports and with made-up passwords:

```bash
uv run server/check/check.py
```

The limit on decisions is for each API key and each running copy of the API, so two copies allow
twice as much.

## Test

With Docker running. Tests use their own databases (`riskshield_test*`) and never
touch your data.

```bash
cd backend
uv run pytest
uv run ruff check --config pyproject.toml . ../simulator ../server
uv run mypy
```

```bash
cd frontend
npm run lint && npm run typecheck
npx playwright install chromium   # first time only
npm run test:e2e
```

## Speed

This measures how long a payment decision takes, in its own database with 250,000 made-up
payments, 50,000 of them to one busy shop today:

```bash
cd backend
uv run python -m tests.speed
```

Results on a laptop with other apps open. The target is 99% of decisions in under 50 ms.

| Payments | Half took under | 99% took under |
| --- | --- | --- |
| Ordinary, one at a time | 5.3 ms | 9.2 ms |
| Ordinary, 10 at once | 19.5 ms | 30.8 ms |
| Customers paying the busy shop | 5.4 ms | 7.9 ms |
| The busy shop paying a supplier | 16.9 ms | 23.5 ms |

These are the middle of three runs. The 99% figures depend on what else the computer is doing:
10 at once was usually between 27 and 45 ms, but reached 76 ms while a browser was busy.
A payment by an account takes longer the more payments that account received in the last 24
hours, because they are added up each time.

The API keeps up to 20 database connections open. Requests beyond that wait for a free one.

## Folders

| Folder | Contents |
| --- | --- |
| `backend/app` | API, rule engine and database models |
| `backend/alembic` | Database migrations |
| `frontend` | Dashboard |
| `simulator` | Made-up traffic |
| `server` | The server's proxy rules, and a check of the whole server setup |
| `docs` | Tech stack notes, including ideas for later versions |

## Stop

Press Ctrl+C in each terminal, then run `docker compose down`. Your data is kept. Adding
`-v` deletes it, but not the files in `backups`.
