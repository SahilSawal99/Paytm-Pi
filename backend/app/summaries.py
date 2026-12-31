"""Let Claude write the summaries of open cases that staff ask for, within seconds:

    uv run python -m app.summaries

    --test     only write one about a made-up customer, which costs as much as a real one
    --check    only say whether this is running already

Runs beside the API, so a decision never waits for Claude. Nothing else knows the key.
"""

import argparse
import asyncio
import sys
from collections.abc import Awaitable, Callable
from typing import NamedTuple
from uuid import UUID

import anthropic
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.config import Settings, SummarySettings, get_settings
from app.core.database import create_engine
from app.core.logging import log
from app.models.enums import SummaryProblem
from app.services.ai_summaries import (
    MOST_REQUESTS,
    PROGRAM,
    PROGRAM_WITH_KEY,
    Claimed,
    claim_summaries,
    count_request,
    save_result,
)
from app.services.programs import explain, is_running, keep_connected
from app.services.summary_facts import (
    CustomerFacts,
    SummaryText,
    collect_facts,
    has_private_data,
    mistakes_in,
)

LOOK_EVERY_SECONDS = 1
# After a problem with the database.
PAUSE_SECONDS = 10
# Before a second request, if Claude was too busy for the first one.
BUSY_SECONDS = 3
TIME_LIMIT_SECONDS = 40
AT_ONCE = 5
# Includes what Claude thinks before it writes. Limits what one request can cost.
MOST_TOKENS = 2_000

INSTRUCTIONS = """\
You help the staff of a payment company. Fraud rules have stopped some payments of one customer, \
and a person now decides on each of them. You get the facts, and write a short summary for that \
person.

Write three parts, each with one to three short sentences in plain English:
- what_happened: which payments were stopped, and why.
- unusual: how they differ from what was usual for this customer. If they don't, say so.
- check_first: what the person should find out before deciding, because the facts don't say it.

Follow these rules:
- Use only the facts you get. Don't guess who anyone is, or why someone did something.
- Write numbers exactly as in the facts, in digits, with ₹ or % where the facts have it. Don't \
round, add up or work out anything. A program throws the summary away if it has a number that \
isn't in the facts.
- Tell payments apart by their amount and payee. Call payees and devices what the facts call them, \
such as payee A.
- Never say whether to approve or reject a payment, or whether it is fraud. The person decides.
- Write plain sentences, without lists, headings or bold text."""

# What the answer has to look like.
SHAPE: dict[str, object] = {
    "type": "object",
    "properties": {name: {"type": "string"} for name in SummaryText.model_fields},
    "required": list(SummaryText.model_fields),
    "additionalProperties": False,
}

EXAMPLE = CustomerFacts(
    text="""\
<customer>
Waiting for a decision by staff: 2 payments, together ₹74,000: 2 held, so the money waits for staff
No other payments of the customer needed a decision by staff in the last 30 days
</customer>
<payment>
₹49,000 to payee A from device A, held
Why it was stopped:
- Large payment from a new device (Amount ₹49,000, device first used 3 hours ago)
What was known when it came in:
- device first used 3 hours ago
- new payee, which means never paid before or first paid less than 24 hours ago
What was usual for the customer:
- 14 payments in 90 days, before the last 24 hours
- the largest of those was ₹3,500, and this one is 14 times that
- never paid payee A before
</payment>
<payment>
₹25,000 to payee A from device A, held
Came in 6 minutes after the one above
Why it was stopped:
- Large payment from a new device (Amount ₹25,000, device first used 3 hours ago)
What was usual for the customer:
- the largest of those was ₹3,500, and this one is 7.1 times that
- never paid payee A before
</payment>""",
    case_ids=[],
    names={"payee A": "", "device A": ""},
    private=frozenset(),
)


class Answer(NamedTuple):
    result: SummaryText | SummaryProblem
    # For the log. Also for the next request, if this one failed the check.
    reason: str = ""
    # Whether another request may go better.
    again: bool = False
    input_tokens: int = 0
    output_tokens: int = 0


def new_claude(settings: SummarySettings) -> anthropic.AsyncAnthropic:
    return anthropic.AsyncAnthropic(
        api_key=settings.claude_api_key.get_secret_value(),
        base_url=settings.claude_url,
        timeout=TIME_LIMIT_SECONDS,
        # This program tries again itself, because it counts every request.
        max_retries=0,
    )


async def ask_claude(
    claude: anthropic.AsyncAnthropic, model: str, facts: CustomerFacts, mistakes: str = ""
) -> Answer:
    """One request."""
    text = f"<facts>\n{facts.text}\n</facts>"
    if mistakes:
        text += f"\n\nAn earlier summary was thrown away. {mistakes} Write a better one."
    try:
        async with asyncio.timeout(TIME_LIMIT_SECONDS):
            message = await claude.messages.create(
                model=model,
                max_tokens=MOST_TOKENS,
                system=INSTRUCTIONS,
                messages=[{"role": "user", "content": text}],
                output_config={
                    "effort": "low",
                    "format": {"type": "json_schema", "schema": SHAPE},
                },
            )
    except (anthropic.APIConnectionError, TimeoutError) as error:
        reason = f"Claude can't be reached ({type(error).__name__})."
        return Answer(SummaryProblem.UNREACHABLE, reason, again=True)
    except anthropic.APIStatusError as error:
        return _refused(error, claude.api_key or "")
    except anthropic.APIError as error:
        reason = f"Claude's answer can't be read ({type(error).__name__})."
        return Answer(SummaryProblem.UNREACHABLE, reason, again=True)
    answer = _read(message, facts)
    return answer._replace(
        input_tokens=message.usage.input_tokens, output_tokens=message.usage.output_tokens
    )


def _refused(error: anthropic.APIStatusError, key: str) -> Answer:
    status = error.status_code
    # Anthropic's own words, because they say what to do, such as adding credit.
    told = " ".join((error.api_message or "").split())[:300]
    reason = f"Anthropic answered {status}. {told}".replace(key or "\0", "***").strip()
    if status in (401, 403):
        return Answer(SummaryProblem.KEY_REFUSED, f"{reason} Is CLAUDE_API_KEY in .env right?")
    if status in (408, 409, 429) or status >= 500:
        return Answer(SummaryProblem.UNREACHABLE, reason, again=True)
    return Answer(SummaryProblem.REQUEST_REFUSED, reason)


def _read(message: anthropic.types.Message, facts: CustomerFacts) -> Answer:
    if message.stop_reason == "refusal":
        return Answer(SummaryProblem.DECLINED, "Claude declined to write it.")
    unusable = Answer(SummaryProblem.CHECK_FAILED, "It wasn't complete.", again=True)
    if message.stop_reason != "end_turn":
        return unusable
    text = "".join(block.text for block in message.content if block.type == "text")
    try:
        summary = SummaryText.model_validate_json(text)
    except ValidationError:
        return unusable
    if mistakes := mistakes_in(summary, facts):
        return unusable._replace(reason=" ".join(mistakes))
    return Answer(summary)


async def write(
    engine: AsyncEngine,
    claude: anthropic.AsyncAnthropic,
    settings: SummarySettings,
    claimed: Claimed,
) -> None:
    """One summary, or the reason why there is none."""

    async def count() -> bool:
        async with AsyncSession(engine) as session, session.begin():
            return await count_request(session, claimed.id, settings.claude_requests_per_day)

    async with AsyncSession(engine) as session:
        # All of the facts are from the same moment, even if someone decides on a payment now.
        await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        facts = await collect_facts(session, claimed.customer_id)
    if facts is None:
        answer = Answer(SummaryProblem.NOTHING_OPEN)
    elif has_private_data(facts):
        reason = "An ID was in the text, so nothing was sent. Is one in the name of a rule?"
        answer = Answer(SummaryProblem.PRIVATE_DATA, reason)
    else:
        answer = await try_twice(
            claude, settings.claude_model, facts, count, MOST_REQUESTS - claimed.requests
        )
    async with AsyncSession(engine) as session, session.begin():
        await save_result(
            session,
            claimed.id,
            answer.result,
            facts,
            model=settings.claude_model,
            input_tokens=answer.input_tokens,
            output_tokens=answer.output_tokens,
        )
    tokens = f"{answer.input_tokens:,} tokens sent, {answer.output_tokens:,} received"
    if isinstance(answer.result, SummaryText):
        log(f"Wrote a summary ({tokens})")
    elif answer.result != SummaryProblem.NOTHING_OPEN:
        log(f"FAILED to write a summary ({tokens}). {answer.reason}")


async def try_twice(
    claude: anthropic.AsyncAnthropic,
    model: str,
    facts: CustomerFacts,
    count: Callable[[], Awaitable[bool]],
    tries: int = MOST_REQUESTS,
) -> Answer:
    """The first answer that passes the checks, or the last problem. Adds up all their tokens."""
    answer = Answer(SummaryProblem.TOO_LATE, "The program was stopped while it was being written.")
    sent = received = 0
    for _ in range(tries):
        if answer.result == SummaryProblem.UNREACHABLE:
            await asyncio.sleep(BUSY_SECONDS)
        if not await count():
            reason = "CLAUDE_REQUESTS_PER_DAY in .env allows no more requests for now."
            answer = Answer(SummaryProblem.LIMIT_REACHED, reason)
            break
        failed_check = answer.result == SummaryProblem.CHECK_FAILED
        answer = await ask_claude(claude, model, facts, answer.reason if failed_check else "")
        sent += answer.input_tokens
        received += answer.output_tokens
        if not answer.again:
            break
    return answer._replace(input_tokens=sent, output_tokens=received)


async def start_writing(
    engine: AsyncEngine,
    claude: anthropic.AsyncAnthropic,
    settings: SummarySettings,
    writing: dict[UUID, asyncio.Task[None]],
) -> None:
    """All that are due, without waiting for them. One that takes long doesn't hold up others."""
    async with AsyncSession(engine) as session, session.begin():
        due = await claim_summaries(session, AT_ONCE - len(writing))

    async def write_one(claimed: Claimed) -> None:
        try:
            await write(engine, claude, settings, claimed)
        except Exception as error:
            # Nobody works on it for now, so it is tried again a little later.
            log(f"FAILED to write a summary, trying again. {explain(error)}")
        finally:
            del writing[claimed.id]

    for claimed in due:
        writing[claimed.id] = asyncio.create_task(write_one(claimed))


async def run(database: Settings, settings: SummarySettings) -> None:
    has_key = bool(settings.claude_api_key.get_secret_value())
    log(
        f"Writing summaries with {settings.claude_model} when staff ask for them, with at most"
        f" {settings.claude_requests_per_day} requests in 24 hours"
        if has_key
        else "CLAUDE_API_KEY is empty, so staff can't ask for summaries"
    )
    engine = create_engine(database.database_url, PROGRAM_WITH_KEY if has_key else PROGRAM)
    writing: dict[UUID, asyncio.Task[None]] = {}
    problem = ""
    try:
        # Without a key, there is nobody to ask.
        claude = new_claude(settings) if has_key else None
        while True:
            try:
                # The connection stays open, which shows that this is running.
                if claude:
                    await start_writing(engine, claude, settings, writing)
                else:
                    await keep_connected(engine)
                if problem:
                    log("Working again")
                problem = ""
            except Exception as error:
                # Said once, because this tries again all the time.
                if problem != (problem := explain(error)):
                    log(f"FAILED, trying again. {problem}")
            await asyncio.sleep(PAUSE_SECONDS if problem else LOOK_EVERY_SECONDS)
    finally:
        for task in writing.values():
            task.cancel()
        await asyncio.gather(*writing.values(), return_exceptions=True)
        await engine.dispose()


async def write_test(settings: SummarySettings) -> Answer:
    async def count() -> bool:
        return True

    if not settings.claude_api_key.get_secret_value():
        return Answer(SummaryProblem.KEY_REFUSED, "CLAUDE_API_KEY in .env is empty.")
    async with new_claude(settings) as claude:
        return await try_twice(claude, settings.claude_model, EXAMPLE, count)


async def check() -> bool:
    engine = create_engine(get_settings().database_url)
    try:
        async with AsyncSession(engine) as session:
            return await is_running(session, PROGRAM) or await is_running(session, PROGRAM_WITH_KEY)
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.summaries")
    only = parser.add_mutually_exclusive_group()
    only.add_argument("--test", action="store_true", help="only write one about made-up payments")
    only.add_argument("--check", action="store_true", help="only say whether this is running")
    args = parser.parse_args()
    try:
        if args.test:
            answer = asyncio.run(write_test(SummarySettings()))
            if isinstance(answer.result, SummaryProblem):
                sys.exit(f"There is no summary. {answer.reason}")
            print(f"What happened: {answer.result.what_happened}")
            print(f"Unusual for this customer: {answer.result.unusual}")
            print(f"Check before deciding: {answer.result.check_first}")
            print(f"({answer.input_tokens:,} tokens sent, {answer.output_tokens:,} received)")
        elif args.check:
            if not asyncio.run(check()):
                sys.exit("Nothing is writing summaries.")
            print("Running.")
        else:
            asyncio.run(run(get_settings(), SummarySettings()))
    except ValidationError as error:
        sys.exit(f"Please check .env. {error}")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
