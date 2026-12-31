"""Cases, and who is working on them.

There is one for each held or blocked payment, but staff work on all of a customer's open cases
together. Someone who takes them keeps them for a few hours, with those that come in meanwhile, and
each note they add restarts that time. Until then, others have to take them over before they can
decide. Cases that nobody has can be decided at once.

Changes lock the cases first, in the order of their IDs, then the customer, then who has them.
"""

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from fastapi import Request
from sqlalchemy import ColumnElement, Select, and_, delete, exists, func, join, select, update
from sqlalchemy.dialects.postgresql import aggregate_order_by, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models import Case, CaseHolder, CaseNote, Customer, Decision, Event, User
from app.models.enums import CaseStatus, Outcome, TakenBy
from app.schemas.common import Page, PageParams
from app.schemas.dashboard import (
    MOST_TOGETHER,
    CaseDetail,
    CaseNoteResponse,
    CasesRejected,
    CaseSummary,
    WaitingCustomer,
)
from app.services import audit
from app.services.accounts import payments_stopped, record_approved_transfer
from app.services.case_status import CLOCK, current_status, is_expired, is_open
from app.services.extra_checks import clear_checks
from app.services.payment_reviews import record_case_verdict
from app.services.payment_stops import PaymentsStoppedError, payments_allowed
from app.services.transactions import get_transaction

# On the page of a case, about the same customer.
LATELY = timedelta(days=30)
MOST_OPEN = MOST_TOGETHER - 1  # With the case itself, all of them can be rejected at once.
MOST_CLOSED = 20

# When someone decided, or when the time to do so ran out.
CLOSED_AT = func.coalesce(Case.resolved_at, Case.decide_by)

# The shortest time left first. Nothing runs out for a blocked payment.
URGENT_FIRST = (Case.decide_by.asc().nulls_last(), Case.created_at.asc(), Case.id.asc())
NEWEST_FIRST = (Case.created_at.desc(), Case.id.desc())
LAST_CLOSED_FIRST = (CLOSED_AT.desc(), Case.id.desc())


class CaseNotFoundError(Exception):
    pass


class CaseAlreadyResolvedError(Exception):
    pass


class CaseExpiredError(Exception):
    """Nobody decided in time, so the payment didn't go ahead."""


class CaseTakenError(Exception):
    """Someone else is working on it."""

    def __init__(self, holder: str) -> None:
        super().__init__()
        self.holder = holder


class CaseNotYoursError(Exception):
    """Only the person who has a case can give it back."""


class SeveralCustomersError(Exception):
    """Cases can only be decided together if they are about the same customer."""


Holder = aliased(User)
# To join with is_holder().
HOLDERS = join(CaseHolder, Holder, Holder.id == CaseHolder.taken_by)


def is_holder(now: datetime | ColumnElement[Any] | None = None) -> ColumnElement[bool]:
    """Whether Holder has the case now. Nothing has to change when their time runs out, when the
    case expires, or when their account is disabled.
    """
    now = func.now() if now is None else now
    return and_(
        is_open(now),
        CaseHolder.customer_id == Case.customer_id,
        CaseHolder.taken_until > now,
        Holder.id == CaseHolder.taken_by,
        Holder.is_active.is_(True),
    )


async def list_cases(
    session: AsyncSession,
    page: PageParams,
    *,
    status: CaseStatus | None,
    outcome: Outcome | None,
) -> Page[CaseSummary]:
    # Which ones to show, joining only what the filters need, as in list_transactions.
    found = select(Case.id)
    if status == CaseStatus.OPEN:
        found = found.where(is_open())
    elif status == CaseStatus.EXPIRED:
        found = found.where(is_expired())
    elif status:
        found = found.where(Case.status == status)
    if outcome:
        found = found.join(Decision, Decision.id == Case.decision_id).where(
            Decision.outcome == outcome
        )
    total = await session.scalar(found.with_only_columns(func.count(), maintain_column_froms=True))
    # Open cases: longest wait first. Otherwise: newest first.
    order = (Case.created_at.asc(), Case.id.asc()) if status == CaseStatus.OPEN else NEWEST_FIRST
    shown = found.order_by(*order).offset(page.offset).limit(page.page_size)
    return Page(
        items=await _summaries(session, shown, order),
        total=total or 0,
        page=page.page,
        page_size=page.page_size,
    )


async def list_waiting(
    session: AsyncSession,
    page: PageParams,
    user: User,
    *,
    outcome: Literal[Outcome.HOLD, Outcome.BLOCK] | None,
    taken: TakenBy | None,
) -> Page[WaitingCustomer]:
    """Customers with open cases. The filters choose which customers, and each is shown with all of
    their open cases.
    """
    # Only held payments have a decide_by.
    held, all_cases = func.count(Case.decide_by), func.count()
    found = select(
        Case.customer_id,
        held.label("held"),
        (all_cases - held).label("blocked"),
        func.min(Case.created_at).label("created_at"),
        func.min(Case.decide_by).label("decide_by"),
    ).where(is_open())
    if outcome == Outcome.HOLD:
        found = found.having(held > 0)
    elif outcome:
        found = found.having(all_cases > held)
    if taken == TakenBy.ME:
        found = found.where(exists().where(is_holder(), Holder.id == user.id))
    elif taken == TakenBy.NOBODY:
        found = found.where(~exists().where(is_holder()))
    customers = found.group_by(Case.customer_id).subquery()
    total = await session.scalar(select(func.count()).select_from(customers))
    order = (
        customers.c.decide_by.asc().nulls_last(),
        customers.c.created_at.asc(),
        customers.c.customer_id.asc(),
    )
    shown = (
        select(customers).order_by(*order).offset(page.offset).limit(page.page_size)
    ).subquery()
    rule = Decision.reasons[0]["rule"].astext
    rows = await session.execute(
        select(
            Customer.external_ref.label("customer_id"),
            shown.c.held,
            shown.c.blocked,
            shown.c.created_at,
            shown.c.decide_by,
            # Everyone in a group has the same one.
            func.min(Holder.email).label("taken_by"),
            func.sum(Event.amount_paise).label("amount_paise"),
            func.array_agg(rule.distinct()).label("rules"),
            func.array_agg(aggregate_order_by(Case.id, *URGENT_FIRST)).label("case_ids"),
        )
        .join(Case, and_(Case.customer_id == shown.c.customer_id, is_open()))
        .join(Decision, Decision.id == Case.decision_id)
        .join(Event, Event.id == Decision.event_id)
        .join(Customer, Customer.id == shown.c.customer_id)
        .outerjoin(HOLDERS, is_holder())
        .group_by(Customer.external_ref, *shown.c)
        .order_by(
            shown.c.decide_by.asc().nulls_last(),
            shown.c.created_at.asc(),
            shown.c.customer_id.asc(),
        )
    )
    return Page(
        items=[
            WaitingCustomer(
                customer_id=row.customer_id,
                case_id=row.case_ids[0],
                held=row.held,
                blocked=row.blocked,
                amount_paise=int(row.amount_paise),
                rules=row.rules,
                created_at=row.created_at,
                decide_by=row.decide_by,
                taken_by=row.taken_by,
            )
            for row in rows
        ],
        total=total or 0,
        page=page.page,
        page_size=page.page_size,
    )


async def _summaries(
    session: AsyncSession, ids: Select[UUID], order: Sequence[ColumnElement[Any]]
) -> list[CaseSummary]:
    shown = ids.subquery()
    rows = await session.execute(
        select(
            Case,
            current_status(),
            Decision,
            Event.amount_paise,
            Customer.external_ref,
            User.email,
            Holder.email,
        )
        .join(shown, shown.c.id == Case.id)
        .join(Decision, Decision.id == Case.decision_id)
        .join(Event, Event.id == Decision.event_id)
        .join(Customer, Customer.id == Event.customer_id)
        .outerjoin(User, User.id == Case.resolved_by)
        .outerjoin(HOLDERS, is_holder())
        .order_by(*order)
    )
    return [
        CaseSummary(
            id=case.id,
            status=current,
            outcome=decision.outcome,
            customer_id=customer_ref,
            amount_paise=amount_paise,
            rule=decision.reasons[0]["rule"],
            created_at=case.created_at,
            decide_by=case.decide_by,
            resolved_by=resolver,
            resolved_at=case.resolved_at,
            taken_by=holder,
        )
        for case, current, decision, amount_paise, customer_ref, resolver, holder in rows
    ]


async def get_case(session: AsyncSession, case_id: UUID) -> CaseDetail:
    row = (
        await session.execute(
            select(
                Case,
                current_status(),
                User.email,
                Holder.email,
                CaseHolder.taken_until,
                payments_stopped(Case.customer_id).scalar_subquery(),
            )
            .outerjoin(User, User.id == Case.resolved_by)
            .outerjoin(HOLDERS, is_holder())
            .where(Case.id == case_id)
        )
    ).one_or_none()
    if row is None:
        raise CaseNotFoundError
    case, status, resolver, holder, taken_until, stopped = row
    others = select(Case.id).where(Case.customer_id == case.customer_id, Case.id != case.id)
    still_open = others.where(is_open()).order_by(*URGENT_FIRST).limit(MOST_OPEN)
    closed_lately = (
        others.where(~is_open(), CLOSED_AT > func.now() - LATELY)
        .order_by(*LAST_CLOSED_FIRST)
        .limit(MOST_CLOSED)
    )
    notes = await session.execute(
        select(CaseNote, User.email)
        .join(User, User.id == CaseNote.author_id)
        .where(CaseNote.case_id == case_id)
        .order_by(CaseNote.created_at, CaseNote.id)
    )
    return CaseDetail(
        id=case.id,
        status=status,
        created_at=case.created_at,
        decide_by=case.decide_by,
        resolved_by=resolver,
        resolved_at=case.resolved_at,
        answered_at=case.answered_at,
        go_ahead=case.go_ahead,
        taken_by=holder,
        taken_until=taken_until,
        transaction=await get_transaction(session, case.decision_id),
        payments_stopped=bool(stopped),
        open_cases=await _count_open(session, case.customer_id),
        notes=[
            CaseNoteResponse(id=note.id, author=author, body=note.body, created_at=note.created_at)
            for note, author in notes
        ],
        others=[
            *await _summaries(session, still_open, URGENT_FIRST),
            *await _summaries(session, closed_lately, LAST_CLOSED_FIRST),
        ],
    )


async def _count_open(session: AsyncSession, customer_id: UUID) -> int:
    count = await session.scalar(
        select(func.count()).where(Case.customer_id == customer_id, is_open())
    )
    return count or 0


async def take_case(
    session: AsyncSession,
    request: Request,
    user: User,
    case_id: UUID,
    *,
    hours: int,
    take_over_from: str | None,
) -> CaseDetail:
    """Take all of the customer's open cases, or take them over from the person named. If someone
    else has got them since, they keep them.
    """
    # Two people may each start from another case of the same customer.
    case, holder = await _begin_change(session, case_id, lock_customer=True)
    if holder is not None and holder.id == user.id:
        return await get_case(session, case_id)
    if holder is not None and holder.email != take_over_from:
        raise CaseTakenError(holder.email)
    taken = {"taken_by": user.id, "taken_until": func.now() + timedelta(hours=hours)}
    await session.execute(
        insert(CaseHolder)
        .values(customer_id=case.customer_id, **taken)
        .on_conflict_do_update(index_elements=[CaseHolder.customer_id], set_=taken)
    )
    details: dict[str, Any] = {"cases": await _count_open(session, case.customer_id)}
    if holder is None:
        return await _save(session, request, user, case_id, "case.taken", details)
    details["from"] = holder.email
    return await _save(session, request, user, case_id, "case.taken_over", details)


async def give_back_case(
    session: AsyncSession, request: Request, user: User, case_id: UUID
) -> CaseDetail:
    case, holder = await _begin_change(session, case_id)
    if holder is None or holder.id != user.id:
        raise CaseNotYoursError
    await session.execute(
        delete(CaseHolder).where(
            CaseHolder.customer_id == case.customer_id, CaseHolder.taken_by == user.id
        )
    )
    details = {"cases": await _count_open(session, case.customer_id)}
    return await _save(session, request, user, case_id, "case.given_back", details)


async def resolve_case(
    session: AsyncSession,
    request: Request,
    user: User,
    case_id: UUID,
    status: Literal[CaseStatus.APPROVED, CaseStatus.REJECTED],
) -> CaseDetail:
    case, holder = await _begin_change(session, case_id)
    if holder is not None and holder.id != user.id:
        raise CaseTakenError(holder.email)
    if status == CaseStatus.APPROVED:
        # A blocked payment is over, so approving it only says that it was genuine.
        if case.decide_by is not None:
            if not await payments_allowed(session, case.decision_id):
                raise PaymentsStoppedError
            await record_approved_transfer(session, case.decision_id)
        # Otherwise their next payment would be held again, for the same reason.
        await clear_checks(session, case.decision_id)
    await _close(session, user, [case], status)
    return await _save(session, request, user, case_id, f"case.{status}")


async def reject_cases(
    session: AsyncSession, request: Request, user: User, case_ids: Sequence[UUID]
) -> CasesRejected:
    """Reject several cases of one customer. Leaves out those that can't be decided any more."""
    ids = set(case_ids)
    cases = {
        case.id: case
        for case in await session.scalars(
            select(Case).where(Case.id.in_(ids)).order_by(Case.id).with_for_update(key_share=True)
        )
    }
    if len(cases) < len(ids):
        raise CaseNotFoundError
    if len({case.customer_id for case in cases.values()}) > 1:
        raise SeveralCustomersError
    # On its own, as in _begin_change.
    found = await session.execute(
        select(Case.id, Holder)
        .outerjoin(HOLDERS, is_holder(CLOCK))
        .where(Case.id.in_(ids), is_open(CLOCK))
    )
    still_open = {case_id: holder for case_id, holder in found}
    for holder in still_open.values():
        if holder is not None and holder.id != user.id:
            raise CaseTakenError(holder.email)

    await _close(session, user, [cases[case_id] for case_id in still_open], CaseStatus.REJECTED)
    all_of_them = await _summaries(session, select(Case.id).where(Case.id.in_(ids)), URGENT_FIRST)
    rejected = [case for case in all_of_them if case.id in still_open]
    for case in rejected:
        _record(
            session,
            request,
            user,
            case.id,
            "case.rejected",
            {
                "customer_id": case.customer_id,
                "amount_paise": case.amount_paise,
                "outcome": case.outcome,
            },
        )
    await session.commit()
    return CasesRejected(
        rejected=[case.id for case in rejected],
        left_out=[case for case in all_of_them if case.id not in still_open],
    )


async def _close(
    session: AsyncSession,
    user: User,
    cases: Sequence[Case],
    status: Literal[CaseStatus.APPROVED, CaseStatus.REJECTED],
) -> None:
    """All of them are about the same customer."""
    for case in cases:
        case.status = status
        case.resolved_by = user.id
        case.resolved_at = func.now()
        record_case_verdict(session, case)
    await session.flush()
    for customer_id in {case.customer_id for case in cases}:
        # Once nothing is left to do, a case that comes in later is free for anyone.
        await session.execute(
            delete(CaseHolder)
            .where(
                CaseHolder.customer_id == customer_id,
                CaseHolder.taken_by == user.id,
                ~exists().where(Case.customer_id == customer_id, is_open()),
            )
            .execution_options(synchronize_session=False)
        )


async def add_note(
    session: AsyncSession, request: Request, user: User, case_id: UUID, body: str, *, hours: int
) -> CaseDetail:
    case = await session.get(Case, case_id)
    if case is None:
        raise CaseNotFoundError
    note = CaseNote(case_id=case_id, author_id=user.id, body=body)
    session.add(note)
    await session.flush()
    await session.execute(
        update(CaseHolder)
        .where(
            CaseHolder.customer_id == case.customer_id,
            CaseHolder.taken_by == user.id,
            CaseHolder.taken_until > func.now(),
        )
        .values(taken_until=func.now() + timedelta(hours=hours))
    )
    _record(session, request, user, case_id, "case.note_added", {"note_id": str(note.id)})
    await session.commit()
    return await get_case(session, case_id)


async def _begin_change(
    session: AsyncSession, case_id: UUID, *, lock_customer: bool = False
) -> tuple[Case, User | None]:
    """An open case, and who has it. Nobody else can change it until this one is saved, so only the
    first of two people who act at the same moment succeeds.
    """
    case = await session.scalar(
        select(Case).where(Case.id == case_id).with_for_update(key_share=True)
    )
    if case is None:
        raise CaseNotFoundError
    if case.status != CaseStatus.OPEN:
        raise CaseAlreadyResolvedError
    if lock_customer:
        await session.execute(
            select(Customer.id)
            .where(Customer.id == case.customer_id)
            .with_for_update(key_share=True)
        )
    # On its own, because a query that waits for a lock still joins what it found before waiting.
    expired, holder = (
        await session.execute(
            select(is_expired(CLOCK), Holder)
            .select_from(Case)
            .outerjoin(HOLDERS, is_holder(CLOCK))
            .where(Case.id == case_id)
        )
    ).one()
    if expired:
        raise CaseExpiredError
    return case, holder


async def _save(
    session: AsyncSession,
    request: Request,
    user: User,
    case_id: UUID,
    action: str,
    details: dict[str, Any] | None = None,
) -> CaseDetail:
    case = await get_case(session, case_id)
    payment = {
        "customer_id": case.transaction.customer_id,
        "amount_paise": case.transaction.amount_paise,
        "outcome": case.transaction.outcome,
    }
    _record(session, request, user, case_id, action, payment | (details or {}))
    await session.commit()
    return case


def _record(
    session: AsyncSession,
    request: Request,
    user: User,
    case_id: UUID,
    action: str,
    details: dict[str, Any],
) -> None:
    audit.record(
        session,
        request,
        action,
        actor_id=user.id,
        target_type="case",
        target_id=case_id,
        details=details,
    )
