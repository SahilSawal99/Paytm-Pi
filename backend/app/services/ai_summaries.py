"""Summaries of a customer's open cases, which Claude writes when staff ask for one.

The API only saves that someone asked, and shows what came of it. app/summaries.py does the rest, so
a decision never waits for Claude. A summary says what happened and what to check. Staff decide.

Everyone sees the same one. It counts as out of date once other cases are open than when it was
written, and only then can anyone ask for a new one, because each costs money.
"""

from collections.abc import Sequence
from datetime import timedelta
from typing import NamedTuple
from uuid import UUID

from fastapi import Request
from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AiSummary, Case, Customer, User
from app.models.enums import SummaryProblem
from app.schemas.dashboard import AiSummaryResponse, AiSummaryState
from app.services import audit
from app.services.case_status import is_open
from app.services.cases import CaseNotFoundError
from app.services.programs import is_running
from app.services.summary_facts import MOST_PAYMENTS, CustomerFacts, SummaryText

# What the program calls itself in PostgreSQL. With a key it has another name, so the API can tell
# whether staff can ask for summaries without knowing the key.
PROGRAM = "riskshield summaries"
PROGRAM_WITH_KEY = "riskshield summaries, with a key"

# For each summary: the first one, and another if something was wrong with it.
MOST_REQUESTS = 2
# Nobody else works on a summary for this long after it was claimed. Longer than writing one takes.
CLAIMED_FOR = timedelta(minutes=2)
# After that, whoever asked has stopped waiting.
GIVE_UP_AFTER = timedelta(minutes=5)
# How long the page says that it didn't work.
SHOW_PROBLEM_FOR = timedelta(hours=1)
# Any number that nothing else in this database locks.
COUNTING = 7_204_114


class SwitchedOffError(Exception):
    """The program isn't running, or it has no key."""


class NothingOpenError(Exception):
    """Staff have decided on everything, so there is nothing to summarise."""


async def get_summary(session: AsyncSession, case_id: UUID) -> AiSummaryState:
    """Of all open cases of this case's customer."""
    customer_id = await session.scalar(select(Case.customer_id).where(Case.id == case_id))
    if customer_id is None:
        raise CaseNotFoundError
    return await _state(session, customer_id, case_id)


async def ask_for_summary(
    session: AsyncSession, request: Request, user: User, case_id: UUID
) -> AiSummaryState:
    """Does nothing if there is one that is up to date, or if someone has just asked for one."""
    before = await get_summary(session, case_id)
    if before.waiting or (before.summary and not before.summary.out_of_date):
        return before
    if not await is_running(session, PROGRAM_WITH_KEY):
        raise SwitchedOffError
    if not before.can_ask:
        raise NothingOpenError
    customer_id, customer_ref = (
        await session.execute(
            select(Customer.id, Customer.external_ref)
            .join(Case, Case.customer_id == Customer.id)
            .where(Case.id == case_id)
        )
    ).one()
    await _give_up(session, customer_id)
    added = await session.scalar(
        insert(AiSummary)
        .values(customer_id=customer_id, requested_by=user.id)
        # Someone else asked at the same moment.
        .on_conflict_do_nothing(
            index_elements=[AiSummary.customer_id], index_where=AiSummary.finished_at.is_(None)
        )
        .returning(AiSummary.id)
    )
    if added:
        audit.record(
            session,
            request,
            "case.summary_requested",
            actor_id=user.id,
            target_type="case",
            target_id=case_id,
            details={"customer_id": customer_ref},
        )
    await session.commit()
    return await _state(session, customer_id, case_id)


async def _state(session: AsyncSession, customer_id: UUID, case_id: UUID) -> AiSummaryState:
    open_ids = set(
        await session.scalars(select(Case.id).where(Case.customer_id == customer_id, is_open()))
    )
    of_customer = AiSummary.customer_id == customer_id
    newest_first = (AiSummary.created_at.desc(), AiSummary.id.desc())
    written = (
        await session.execute(
            select(AiSummary, User.email)
            .join(User, User.id == AiSummary.requested_by)
            .where(
                of_customer,
                # Not one about cases that were closed long ago.
                AiSummary.case_ids.overlap([case_id, *open_ids]),
            )
            .order_by(*newest_first)
            .limit(1)
        )
    ).one_or_none()
    latest = (
        await session.execute(
            select(
                AiSummary.finished_at,
                AiSummary.problem,
                AiSummary.created_at <= func.now() - GIVE_UP_AFTER,
                AiSummary.created_at <= func.now() - SHOW_PROBLEM_FOR,
            )
            .where(of_customer)
            .order_by(*newest_first)
            .limit(1)
        )
    ).one_or_none()
    waiting, problem = False, None
    if latest:
        finished_at, problem, late, old = latest
        waiting = finished_at is None and not late
        if finished_at is None and late:
            problem = SummaryProblem.TOO_LATE
        if old:
            problem = None
    summary = _response(*written, open_ids) if written else None
    return AiSummaryState(
        can_ask=bool(open_ids)
        and not waiting
        and (summary is None or summary.out_of_date)
        and await is_running(session, PROGRAM_WITH_KEY),
        waiting=waiting,
        problem=problem,
        summary=summary,
    )


def _response(summary: AiSummary, requested_by: str, open_ids: set[UUID]) -> AiSummaryResponse:
    text = SummaryText.model_validate(summary.content)
    case_ids = set(summary.case_ids or [])
    return AiSummaryResponse(
        id=summary.id,
        requested_by=requested_by,
        written_at=summary.finished_at or summary.created_at,
        what_happened=text.what_happened,
        unusual=text.unusual,
        check_first=text.check_first,
        names=summary.names or {},
        payments=min(len(case_ids), MOST_PAYMENTS),
        open_payments=len(case_ids),
        out_of_date=case_ids != open_ids,
    )


async def _give_up(session: AsyncSession, customer_id: UUID | None = None) -> None:
    """On what nobody has written in time, for this customer or for all."""
    late = update(AiSummary).where(
        AiSummary.finished_at.is_(None), AiSummary.created_at <= func.now() - GIVE_UP_AFTER
    )
    if customer_id:
        late = late.where(AiSummary.customer_id == customer_id)
    await session.execute(late.values(finished_at=func.now(), problem=SummaryProblem.TOO_LATE))


# --- For the program that writes them ---


class Claimed(NamedTuple):
    id: UUID
    customer_id: UUID
    # Already sent, if the program was stopped in the middle.
    requests: int


async def claim_summaries(session: AsyncSession, most: int) -> Sequence[Claimed]:
    """The next ones to write, longest wait first. If the program runs twice, only one gets each."""
    await _give_up(session)
    due = (
        select(AiSummary.id)
        .where(
            AiSummary.finished_at.is_(None),
            or_(AiSummary.claimed_until.is_(None), AiSummary.claimed_until <= func.now()),
        )
        .order_by(AiSummary.created_at, AiSummary.id)
        .limit(most)
        .with_for_update(skip_locked=True)
        # Not a subquery, which PostgreSQL may run for each row, each time with other results.
        .cte("due")
    )
    rows = await session.execute(
        update(AiSummary)
        .where(AiSummary.id == due.c.id)
        .values(claimed_until=func.now() + CLAIMED_FOR)
        .returning(AiSummary.id, AiSummary.customer_id, AiSummary.requests)
        .execution_options(synchronize_session=False)
    )
    return [Claimed(*row) for row in rows]


async def count_request(session: AsyncSession, summary_id: UUID, per_day: int) -> bool:
    """Before it is sent, so that it counts even if the program is stopped right after. False if
    there were too many in the last 24 hours, and then nothing may be sent.
    """
    # One after the other, or two could each see room for one more.
    await session.execute(select(func.pg_advisory_xact_lock(COUNTING)))
    sent = await session.scalar(
        select(func.coalesce(func.sum(AiSummary.requests), 0)).where(
            AiSummary.created_at > func.now() - timedelta(hours=24)
        )
    )
    if (sent or 0) >= per_day:
        return False
    await session.execute(
        update(AiSummary)
        .where(AiSummary.id == summary_id)
        .values(requests=AiSummary.requests + 1)
        .execution_options(synchronize_session=False)
    )
    return True


async def save_result(
    session: AsyncSession,
    summary_id: UUID,
    result: SummaryText | SummaryProblem,
    facts: CustomerFacts | None,
    *,
    model: str,
    input_tokens: int,
    output_tokens: int,
) -> None:
    values: dict[str, object] = {
        "finished_at": func.clock_timestamp(),
        "model": model,
        "input_tokens": AiSummary.input_tokens + input_tokens,
        "output_tokens": AiSummary.output_tokens + output_tokens,
    }
    if isinstance(result, SummaryProblem):
        values["problem"] = result
    elif facts:
        values |= {
            "content": result.model_dump(),
            "case_ids": facts.case_ids,
            "names": facts.names,
        }
    await session.execute(
        update(AiSummary)
        # Unless someone gave up on it.
        .where(AiSummary.id == summary_id, AiSummary.finished_at.is_(None))
        .values(values)
        .execution_options(synchronize_session=False)
    )
