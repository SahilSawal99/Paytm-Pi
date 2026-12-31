from typing import Literal
from uuid import UUID

from fastapi import Request
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Case, CaseNote, Customer, Decision, Event, User
from app.models.enums import CaseStatus, Outcome
from app.schemas.common import Page, PageParams
from app.schemas.dashboard import CaseDetail, CaseNoteResponse, CaseSummary
from app.services import audit
from app.services.accounts import payments_stopped, record_approved_transfer
from app.services.extra_checks import clear_checks
from app.services.payment_reviews import record_case_verdict
from app.services.payment_stops import require_payments_allowed
from app.services.transactions import get_transaction


class CaseNotFoundError(Exception):
    pass


class CaseAlreadyResolvedError(Exception):
    pass


async def list_cases(
    session: AsyncSession, page: PageParams, *, status: CaseStatus | None, outcome: Outcome | None
) -> Page[CaseSummary]:
    # Which ones to show, joining only what the filters need, as in list_transactions.
    found = select(Case.id)
    if status:
        found = found.where(Case.status == status)
    if outcome:
        found = found.join(Decision, Decision.id == Case.decision_id).where(
            Decision.outcome == outcome
        )
    total = await session.scalar(found.with_only_columns(func.count(), maintain_column_froms=True))
    # Open cases: longest wait first. Otherwise: newest first.
    order = (
        (Case.created_at.asc(), Case.id.asc())
        if status == CaseStatus.OPEN
        else (Case.created_at.desc(), Case.id.desc())
    )
    shown = found.order_by(*order).offset(page.offset).limit(page.page_size).subquery()
    rows = await session.execute(
        select(Case, Decision, Event.amount_paise, Customer.external_ref, User.email)
        .join(shown, shown.c.id == Case.id)
        .join(Decision, Decision.id == Case.decision_id)
        .join(Event, Event.id == Decision.event_id)
        .join(Customer, Customer.id == Event.customer_id)
        .outerjoin(User, User.id == Case.resolved_by)
        .order_by(*order)
    )
    return Page(
        items=[
            CaseSummary(
                id=case.id,
                status=case.status,
                outcome=decision.outcome,
                customer_id=customer_ref,
                amount_paise=amount_paise,
                rule=decision.reasons[0]["rule"],
                created_at=case.created_at,
                resolved_by=resolver,
                resolved_at=case.resolved_at,
            )
            for case, decision, amount_paise, customer_ref, resolver in rows
        ],
        total=total or 0,
        page=page.page,
        page_size=page.page_size,
    )


async def get_case(session: AsyncSession, case_id: UUID) -> CaseDetail:
    row = (
        await session.execute(
            select(Case, User.email, payments_stopped(Event.customer_id).scalar_subquery())
            .join(Decision, Decision.id == Case.decision_id)
            .join(Event, Event.id == Decision.event_id)
            .outerjoin(User, User.id == Case.resolved_by)
            .where(Case.id == case_id)
        )
    ).one_or_none()
    if row is None:
        raise CaseNotFoundError
    case, resolver, stopped = row
    notes = await session.execute(
        select(CaseNote, User.email)
        .join(User, User.id == CaseNote.author_id)
        .where(CaseNote.case_id == case_id)
        .order_by(CaseNote.created_at, CaseNote.id)
    )
    return CaseDetail(
        id=case.id,
        status=case.status,
        created_at=case.created_at,
        resolved_by=resolver,
        resolved_at=case.resolved_at,
        transaction=await get_transaction(session, case.decision_id),
        payments_stopped=bool(stopped),
        notes=[
            CaseNoteResponse(id=note.id, author=author, body=note.body, created_at=note.created_at)
            for note, author in notes
        ],
    )


async def resolve_case(
    session: AsyncSession,
    request: Request,
    user: User,
    case_id: UUID,
    status: Literal[CaseStatus.APPROVED, CaseStatus.REJECTED],
) -> CaseDetail:
    # Matching on "open" means only the first of two simultaneous reviewers succeeds.
    resolved = await session.scalar(
        update(Case)
        .where(Case.id == case_id, Case.status == CaseStatus.OPEN)
        .values(status=status, resolved_by=user.id, resolved_at=func.now())
        .returning(Case)
    )
    if resolved is None:
        await _require_case(session, case_id)
        raise CaseAlreadyResolvedError
    if status == CaseStatus.APPROVED:
        await require_payments_allowed(session, resolved.decision_id)
        await record_approved_transfer(session, resolved.decision_id)
        # Otherwise their next payment would be held again, for the same reason.
        await clear_checks(session, resolved.decision_id)
    record_case_verdict(session, resolved)

    case = await get_case(session, case_id)
    audit.record(
        session,
        request,
        f"case.{status}",
        actor_id=user.id,
        target_type="case",
        target_id=case_id,
        details={
            "customer_id": case.transaction.customer_id,
            "amount_paise": case.transaction.amount_paise,
            "outcome": case.transaction.outcome,
        },
    )
    await session.commit()
    return case


async def add_note(
    session: AsyncSession, request: Request, user: User, case_id: UUID, body: str
) -> CaseDetail:
    await _require_case(session, case_id)
    note = CaseNote(case_id=case_id, author_id=user.id, body=body)
    session.add(note)
    await session.flush()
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


async def _require_case(session: AsyncSession, case_id: UUID) -> None:
    if await session.get(Case, case_id) is None:
        raise CaseNotFoundError
