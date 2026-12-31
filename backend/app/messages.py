"""Tell the payment system when it can ask about a held payment, within seconds:

    uv run python -m app.messages

    --test     only send a test message
    --check    only say whether this is running already

Runs beside the API, so staff never wait for the payment system.
"""

import argparse
import asyncio
import sys
import time
from collections import Counter
from datetime import UTC, datetime
from uuid import uuid4

import httpx
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.config import MessageSettings, get_settings
from app.core.database import create_engine
from app.core.logging import log
from app.services.messages import (
    PROGRAM,
    Message,
    body_of,
    claim_messages,
    save_result,
    signed_headers,
)
from app.services.programs import is_running

LOOK_EVERY_SECONDS = 2
# After a problem with the database.
PAUSE_SECONDS = 10
TIME_LIMIT_SECONDS = 15
UNDEFINED = {"42P01", "42703"}  # a table or a column


class NotArrivedError(Exception):
    """The reason is fit to show, so it never has the address in it."""


async def send_messages(
    engine: AsyncEngine, client: httpx.AsyncClient, settings: MessageSettings
) -> None:
    """All that are due now."""
    while True:
        async with AsyncSession(engine) as session, session.begin():
            messages = await claim_messages(session)
        if not messages:
            return
        problems = await asyncio.gather(
            *(send(engine, client, settings, message) for message in messages)
        )
        if arrived := problems.count(None):
            log(f"Told the payment system about {_payments(arrived)}")
        for problem, times in Counter(filter(None, problems)).items():
            log(f"FAILED for {_payments(times)}, trying again later. {problem}")


async def send(
    engine: AsyncEngine, client: httpx.AsyncClient, settings: MessageSettings, message: Message
) -> str | None:
    """What went wrong, if anything."""
    problem = None
    body = body_of(
        "staff_decision.ready", message.decided_at, {"decision_id": str(message.decision_id)}
    )
    try:
        # The same ID every time, so the payment system can tell that it's a repeat.
        await post(client, settings, f"msg_{message.case_id.hex}", body)
    except NotArrivedError as error:
        problem = str(error)
    async with AsyncSession(engine) as session, session.begin():
        await save_result(session, message, arrived=problem is None)
    return problem


async def post(
    client: httpx.AsyncClient, settings: MessageSettings, message_id: str, body: bytes
) -> None:
    secret = settings.payment_system_secret.get_secret_value()
    headers = signed_headers(secret, message_id, int(time.time()), body)
    address = settings.payment_system_url.get_secret_value()
    try:
        # Only the status matters, so the rest of its answer isn't read. The library would give up
        # after 5 seconds, so its own limit is off.
        async with (
            asyncio.timeout(TIME_LIMIT_SECONDS),
            client.stream("POST", address, content=body, headers=headers, timeout=None) as response,
        ):
            status = response.status_code
    except (httpx.HTTPError, TimeoutError) as error:
        reason = f"The payment system can't be reached ({type(error).__name__})."
        raise NotArrivedError(reason) from None
    if not httpx.codes.is_success(status):
        raise NotArrivedError(f"The payment system answered {status}.")


def _payments(number: int) -> str:
    return f"{number} held payment{'' if number == 1 else 's'}"


def explain(error: Exception) -> str:
    if getattr(getattr(error, "orig", None), "sqlstate", None) in UNDEFINED:
        return "The database isn't up to date. Run: uv run alembic upgrade head"
    # No more than its name, because the rest may show what was in the database.
    return type(error).__name__


async def run() -> None:
    settings = MessageSettings()
    has_address = bool(settings.payment_system_url.get_secret_value())
    log(
        "Telling the payment system when it can ask about a held payment"
        if has_address
        else "PAYMENT_SYSTEM_URL is empty, so the payment system isn't told when it can ask"
    )
    engine = create_engine(get_settings().database_url, PROGRAM)
    problem = ""
    try:
        async with httpx.AsyncClient() as client:
            while True:
                try:
                    # The connection stays open, which shows that this is running.
                    await (send_messages(engine, client, settings) if has_address else ping(engine))
                    if problem:
                        log("Working again")
                    problem = ""
                except Exception as error:
                    # Said once, because this tries again all the time.
                    if problem != (problem := explain(error)):
                        log(f"FAILED, trying again. {problem}")
                await asyncio.sleep(PAUSE_SECONDS if problem else LOOK_EVERY_SECONDS)
    finally:
        await engine.dispose()


async def ping(engine: AsyncEngine) -> None:
    async with engine.connect():
        pass


async def send_test(settings: MessageSettings) -> None:
    if not settings.payment_system_url.get_secret_value():
        raise NotArrivedError("PAYMENT_SYSTEM_URL in .env is empty.")
    async with httpx.AsyncClient() as client:
        body = body_of("test", datetime.now(UTC), {})
        await post(client, settings, f"msg_test_{uuid4().hex}", body)


async def check() -> bool:
    engine = create_engine(get_settings().database_url)
    try:
        async with AsyncSession(engine) as session:
            return await is_running(session, PROGRAM)
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.messages")
    only = parser.add_mutually_exclusive_group()
    only.add_argument("--test", action="store_true", help="only send a test message")
    only.add_argument("--check", action="store_true", help="only say whether this is running")
    args = parser.parse_args()
    try:
        if args.test:
            asyncio.run(send_test(MessageSettings()))
            print("Sent, and the payment system accepted it.")
        elif args.check:
            if not asyncio.run(check()):
                sys.exit("Nothing is sending messages to the payment system.")
            print("Running.")
        else:
            asyncio.run(run())
    except NotArrivedError as error:
        sys.exit(f"It didn't arrive. {error}")
    except ValidationError as error:
        sys.exit(f"Please check .env. {error}")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
