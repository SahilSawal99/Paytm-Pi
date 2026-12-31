"""Look for what needs a person once a minute, and tell the team on Slack:

    uv run python -m app.alerts

    --test     only send a test message to Slack
    --check    only say whether this is running already

Runs beside the API, so a payment decision never waits for Slack.
"""

import argparse
import asyncio
import re
import sys
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from functools import partial

import httpx
from pydantic import SecretStr, ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.config import AlertSettings, get_settings
from app.core.database import create_engine
from app.core.logging import log
from app.models import Alert
from app.models.enums import AlertKind
from app.services.alerts import (
    KEEP_TRYING,
    PROGRAM,
    TITLES,
    cases_waiting,
    kill_switch_used,
    many_payments_stopped,
)
from app.services.programs import is_running
from app.services.time_limit import time_limit

EVERY = timedelta(minutes=1)
# Slack accepts about one message a second.
PAUSE_SECONDS = 1
TIME_LIMIT_MS = 5_000
# Any number that nothing else in this database locks.
CHECKING = 7_204_113
UNDEFINED_TABLE = "42P01"
# Slack's answers when an address was never right, or no longer is.
WRONG_ADDRESS = {403, 404, 410}

Check = Callable[[AsyncSession, datetime], Awaitable[Alert | None]]


class SlackError(Exception):
    """The message is fit to show, so it never has Slack's address in it."""


async def look_and_send(
    engine: AsyncEngine, client: httpx.AsyncClient, alerts: AlertSettings, dashboard: str
) -> None:
    checks: list[Check] = [
        many_payments_stopped,
        kill_switch_used,
        partial(cases_waiting, hours=alerts.alert_case_hours),
    ]
    steps = [partial(find_alert, engine, check) for check in checks]
    if alerts.slack_webhook_url.get_secret_value():
        steps.append(partial(send_alerts, engine, client, alerts.slack_webhook_url, dashboard))
    problems = []
    for step in steps:
        try:
            await step()
        except Exception as error:
            # Whatever it is, the other steps may work, and so may the next round.
            problems.append(explain(error))
    for problem in dict.fromkeys(problems):
        log(f"FAILED, trying again in a minute. {problem}")


async def find_alert(engine: AsyncEngine, check: Check) -> None:
    async with AsyncSession(engine, expire_on_commit=False) as session:
        async with session.begin(), time_limit(session, TIME_LIMIT_MS):
            # If this program runs twice, the second one waits here, and then sees the alert.
            await session.execute(select(func.pg_advisory_xact_lock(CHECKING)))
            now = (await session.execute(select(func.clock_timestamp()))).scalar_one()
            alert = await check(session, now)
            await session.flush()
    if alert:
        log(f"{TITLES[AlertKind(alert.kind)]}: {alert.message}")


async def send_alerts(
    engine: AsyncEngine, client: httpx.AsyncClient, address: SecretStr, dashboard: str
) -> None:
    """Oldest first. Stops at the first one that fails, and the next round tries it again."""
    while True:
        async with AsyncSession(engine) as session, session.begin():
            # Locked while it is being sent, so that a second program can't send it too.
            alert = await session.scalar(
                select(Alert)
                .where(Alert.sent_at.is_(None), Alert.created_at > func.now() - KEEP_TRYING)
                .order_by(Alert.created_at, Alert.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if alert is None:
                return
            await post(client, address, slack_text(alert, dashboard))
            alert.sent_at = func.clock_timestamp()
        log("Sent to Slack")
        await asyncio.sleep(PAUSE_SECONDS)


def slack_text(alert: Alert, dashboard: str) -> str:
    # Without this, a rule's name could notify everyone in the channel or hide a link.
    message = alert.message.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    title = TITLES[AlertKind(alert.kind)]
    return f"*{title}:* {message} <{dashboard}/alerts|Open in RiskShield>"


async def post(client: httpx.AsyncClient, address: SecretStr, text: str) -> None:
    try:
        response = await client.post(address.get_secret_value(), json={"text": text})
    except httpx.HTTPError as error:
        raise SlackError(f"Slack can't be reached ({type(error).__name__}).") from None
    if response.status_code != httpx.codes.OK:
        # Slack explains itself in a word, such as no_service.
        reason = response.text if re.fullmatch(r"[a-z_]{1,50}", response.text) else ""
        message = f"Slack answered {response.status_code} {reason}".strip() + "."
        if response.status_code in WRONG_ADDRESS:
            message += " Is SLACK_WEBHOOK_URL in .env still right?"
        raise SlackError(message)


def explain(error: Exception) -> str:
    if isinstance(error, SlackError):
        return str(error)
    if getattr(getattr(error, "orig", None), "sqlstate", None) == UNDEFINED_TABLE:
        return "The database isn't up to date. Run: uv run alembic upgrade head"
    # No more than its name, because the rest may show what was in the database.
    return type(error).__name__


async def run() -> None:
    settings, alerts = get_settings(), AlertSettings()
    if not alerts.slack_webhook_url.get_secret_value():
        log("SLACK_WEBHOOK_URL is empty, so alerts are only saved and shown here")
    engine = create_engine(settings.database_url, PROGRAM)
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            log("Looking for alerts every minute")
            while True:
                await look_and_send(engine, client, alerts, settings.allowed_origins[0])
                await asyncio.sleep(EVERY.total_seconds())
    finally:
        await engine.dispose()


async def send_test(alerts: AlertSettings) -> None:
    if not alerts.slack_webhook_url.get_secret_value():
        raise SlackError("SLACK_WEBHOOK_URL in .env is empty.")
    async with httpx.AsyncClient(timeout=10) as client:
        await post(
            client,
            alerts.slack_webhook_url,
            "*Test message:* RiskShield can reach this channel. Its alerts will appear here.",
        )


async def check() -> bool:
    engine = create_engine(get_settings().database_url)
    try:
        async with AsyncSession(engine) as session:
            return await is_running(session, PROGRAM)
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.alerts")
    only = parser.add_mutually_exclusive_group()
    only.add_argument("--test", action="store_true", help="only send a test message to Slack")
    only.add_argument("--check", action="store_true", help="only say whether this is running")
    args = parser.parse_args()
    try:
        if args.test:
            asyncio.run(send_test(AlertSettings()))
            print("Sent. The test message should be in your Slack channel now.")
        elif args.check:
            if not asyncio.run(check()):
                sys.exit("Nothing is looking for alerts.")
            print("Running.")
        else:
            asyncio.run(run())
    except SlackError as error:
        sys.exit(f"Not sent. {error}")
    except ValidationError as error:
        sys.exit(f"Please check .env. {error}")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
