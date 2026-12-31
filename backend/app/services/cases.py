"""Cases, and who is working on them.

Someone who takes a case keeps it for a few hours, and each note they add restarts that time. Until
then, others have to take it over before they can decide. A case nobody has can be decided at once.
"""

from datetime import datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from fastapi import Request
from sqlalchemy import ColumnElement, and_, exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models import Case, CaseNote, Customer, Decision, Event, User
from app.models.enums import CaseStatus, Outcome, TakenBy
from app.schemas.common import Page, PageParams
from app.schemas.dashboard import CaseDetail, CaseNoteResponse, CaseSummary
from app.services import audit
from app.services.accounts import payments_stopped, record_approved_transfer
from app.services.case_status import CLOCK, current_status, is_expired, is_open
from app.services.extra_checks import clear_checks
from app.services.payment_reviews import record_case_verdict
from app.services.payment_stops import PaymentsStoppedError, payments_allowed
from app.services.transactions import get_transaction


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


Holder = aliased(User)


def is_holder(now: datetime | None = None) -> ColumnElement[bool]:
    """Whether Holder has the case now. Nothing has to change when their time runs out, when the
    case expires, or when their account is disabled.
    """
    return and_(
        is_open(now or func.now()),
        Holder.id == Case.taken_by,
        Holder.is_active.is_(True),
        Case.taken_until > (now or func.now()),
    )


async def list_cases(
    session: AsyncSession,
    page: PageParams,
    user: User,
    *,
    status: CaseStatus | None,
    outcome: Outcome | None,
    taken: TakenBy | None,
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
    if taken == TakenBy.ME:
        found = found.where(exists().where(is_holder(), Holder.id == user.id))
    elif taken == TakenBy.NOBODY:
        found = found.where(is_open(), ~exists().where(is_holder()))
    total = await session.scalar(found.with_only_columns(func.count(), maintain_column_froms=True))
    # Open cases: longest wait first. Otherwise: newest first.
    order = (
        (Case.created_at.asc(), Case.id.asc())
        if status == CaseStatus.OPEN or taken
        else (Case.created_at.desc(), Case.id.desc())
    )
    shown = found.order_by(*order).offset(page.offset).limit(page.page_size).subquery()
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
        .outerjoin(Holder, is_holder())
        .order_by(*order)
    )
    return Page(
        items=[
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
        ],
        total=total or 0,
        page=page.page,
        page_size=page.page_size,
    )


async def get_case(session: AsyncSession, case_id: UUID) -> CaseDetail:
    row = (
        await session.execute(
            select(
                Case,
                current_status(),
                User.email,
                Holder.email,
                payments_stopped(Event.customer_id).scalar_subquery(),
            )
            .join(Decision, Decision.id == Case.decision_id)
            .join(Event, Event.id == Decision.event_id)
            .outerjoin(User, User.id == Case.resolved_by)
            .outerjoin(Holder, is_holder())
            .where(Case.id == case_id)
        )
    ).one_or_none()
    if row is None:
        raise CaseNotFoundError
    case, status, resolver, holder, stopped = row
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
        taken_until=case.taken_until if holder else None,
        transaction=await get_transaction(session, case.decision_id),
        payments_stopped=bool(stopped),
        notes=[
            CaseNoteResponse(id=note.id, author=author, body=note.body, created_at=note.created_at)
            for note, author in notes
        ],
    )


async def take_case(
    session: AsyncSession,
    request: Request,
    user: User,
    case_id: UUID,
    *,
    hours: int,
    take_over_from: str | None,
) -> CaseDetail:
    """Take a case nobody has, or take it over from the person named. If someone else has got it
    since, they keep it.
    """
    case, holder = await _begin_change(session, case_id)
    if holder is not None and holder.id == user.id:
        return await get_case(session, case_id)
    if holder is not None and holder.email != take_over_from:
        raise CaseTakenError(holder.email)
    case.taken_by = user.id
    case.taken_until = func.now() + timedelta(hours=hours)
    if holder is None:
        return await _save(session, request, user, case_id, "case.taken")
    return await _save(session, request, user, case_id, "case.taken_over", {"from": holder.email})


async def give_back_case(
    session: AsyncSession, request: Request, user: User, case_id: UUID
) -> CaseDetail:
    case, holder = await _begin_change(session, case_id)
    if holder is None or holder.id != user.id:
        raise CaseNotYoursError
    case.taken_by = case.taken_until = None
    return await _save(session, request, user, case_id, "case.given_back")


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
    case.status = status
    case.resolved_by = user.id
    case.resolved_at = func.now()
    case.taken_by = case.taken_until = None
    if status == CaseStatus.APPROVED:
        # A blocked payment is over, so approving it only says that it was genuine.
        if case.decide_by is not None:
            if not await payments_allowed(session, case.decision_id):
                raise PaymentsStoppedError
            await record_approved_transfer(session, case.decision_id)
        # Otherwise their next payment would be held again, for the same reason.
        await clear_checks(session, case.decision_id)
    record_case_verdict(session, case)
    return await _save(session, request, user, case_id, f"case.{status}")


async def add_note(
    session: AsyncSession, request: Request, user: User, case_id: UUID, body: str, *, hours: int
) -> CaseDetail:
    await _require_case(session, case_id)
    note = CaseNote(case_id=case_id, author_id=user.id, body=body)
    session.add(note)
    await session.flush()
    await session.execute(
        update(Case)
        .where(Case.id == case_id, Case.taken_by == user.id, Case.taken_until > func.now())
        .values(taken_until=func.now() + timedelta(hours=hours))
    )
    audit.record(
        session,
        request,
        "case.note_added",
        actor_id=user.id,
        target_type="case",
        target_id=case_id,
        details={"note_id": str(note.id)},
    )
    await session.commit()
    return await get_case(session, case_id)


async def _begin_change(session: AsyncSession, case_id: UUID) -> tuple[Case, User | None]:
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
    # On its own, because a query that waits for a lock still joins what it found before waiting.
    expired, holder = (
        await session.execute(
            select(is_expired(CLOCK), Holder)
            .select_from(Case)
            .outerjoin(Holder, is_holder())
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
    audit.record(
        session,
        request,
        action,
        actor_id=user.id,
        target_type="case",
        target_id=case_id,
        details={
            "customer_id": case.transaction.customer_id,
            "amount_paise": case.transaction.amount_paise,
            "outcome": case.transaction.outcome,
            **(details or {}),
        },
    )
    await session.commit()
    return case


async def _require_case(session: AsyncSession, case_id: UUID) -> None:
    if await session.get(Case, case_id) is None:
        raise CaseNotFoundError
