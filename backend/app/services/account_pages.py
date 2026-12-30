"""What the Accounts pages show. Deciding on payments uses services/accounts.py instead."""

from typing import Any

from sqlalchemy import Select, Subquery, func, literal, or_, select, union
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AccountReview, Customer, Event, PaymentStop, Transfer, User
from app.models.enums import AccountVerdict
from app.schemas.accounts import (
    AccountDetail,
    AccountFilter,
    AccountLink,
    AccountNetwork,
    AccountReviewResponse,
    AccountSummary,
    PaymentStopResponse,
)
from app.schemas.common import Page, PageParams, TimeRange
from app.services.accounts import WINDOW, AccountNotFoundError, account_exists, percent

# How many accounts the graph can show around the one in the middle.
NETWORK_SIZE = 50


async def list_accounts(
    session: AsyncSession, page: PageParams, *, show: AccountFilter, starts_with: str | None
) -> Page[AccountSummary]:
    """The accounts paid by the most people come first."""
    refs = _refs(show)
    if starts_with:
        refs = (
            select(refs.c.ref).where(refs.c.ref.startswith(starts_with, autoescape=True)).subquery()
        )
    total = await session.scalar(select(func.count()).select_from(refs))
    found = _summaries(refs).subquery()
    query = select(found).order_by(found.c.senders.desc(), found.c.received.desc(), found.c.ref)
    rows = await session.execute(query.offset(page.offset).limit(page.page_size))
    return Page(
        items=[_summary(row) for row in rows],
        total=total or 0,
        page=page.page,
        page_size=page.page_size,
    )


async def get_account(session: AsyncSession, account_ref: str) -> AccountDetail:
    await _require_account(session, account_ref)
    refs = select(literal(account_ref).label("ref")).subquery()
    row = (await session.execute(_summaries(refs, only=account_ref))).one()
    reviews = await session.execute(
        select(AccountReview, User.email)
        .join(User, User.id == AccountReview.reviewed_by)
        .where(AccountReview.account_ref == account_ref)
        .order_by(AccountReview.created_at.desc(), AccountReview.id.desc())
    )
    stops = await session.execute(
        select(PaymentStop, User.email)
        .join(Customer, Customer.id == PaymentStop.customer_id)
        .outerjoin(User, User.id == PaymentStop.changed_by)
        .where(Customer.external_ref == account_ref)
        .order_by(PaymentStop.id.desc())
    )
    return AccountDetail(
        **_summary(row).model_dump(),
        reviews=[
            AccountReviewResponse(
                account_id=account_ref,
                verdict=review.verdict,
                note=review.note,
                reviewed_by=email,
                created_at=review.created_at,
                expires_at=review.expires_at,
            )
            for review, email in reviews
        ],
        payment_stops=[
            PaymentStopResponse(
                stopped=stop.stopped, note=stop.note, changed_by=email, created_at=stop.created_at
            )
            for stop, email in stops
        ],
    )


async def get_network(
    session: AsyncSession, account_ref: str, time_range: TimeRange
) -> AccountNetwork:
    """Who paid this account and who it paid, largest amounts first."""
    await _require_account(session, account_ref)
    senders, senders_total = await _neighbours(
        session, account_ref, Transfer.payee_ref, Transfer.payer_ref, time_range
    )
    receivers, receivers_total = await _neighbours(
        session, account_ref, Transfer.payer_ref, Transfer.payee_ref, time_range
    )
    # Each side is sure of half the places, and can use any the other side leaves.
    half = NETWORK_SIZE // 2
    senders = senders[: max(half, NETWORK_SIZE - len(receivers))]
    receivers = receivers[: NETWORK_SIZE - len(senders)]
    return AccountNetwork(
        senders=senders,
        senders_total=senders_total,
        receivers=receivers,
        receivers_total=receivers_total,
    )


async def _neighbours(
    session: AsyncSession, account_ref: str, mine: Any, other: Any, time_range: TimeRange
) -> tuple[list[AccountLink], int]:
    links = (
        select(
            other.label("ref"),
            func.count().label("payments"),
            func.sum(Transfer.amount_paise).label("amount"),
            func.max(Transfer.moved_at).label("last_moved_at"),
            func.count().over().label("total"),
        )
        .where(mine == account_ref)
        .group_by(other)
        .order_by(func.sum(Transfer.amount_paise).desc(), other)
        .limit(NETWORK_SIZE)
    )
    if time_range.length:
        links = links.where(Transfer.moved_at > func.now() - time_range.length)
    largest = links.subquery()
    verdicts = _current_verdicts()
    rows = (
        await session.execute(
            select(largest, verdicts.c.verdict)
            .outerjoin(verdicts, verdicts.c.ref == largest.c.ref)
            .order_by(largest.c.amount.desc(), largest.c.ref)
        )
    ).all()
    return [
        AccountLink(
            account_id=row.ref,
            verdict=row.verdict,
            payments=row.payments,
            amount_paise=int(row.amount),
            last_moved_at=row.last_moved_at,
        )
        for row in rows
    ], rows[0].total if rows else 0


async def _require_account(session: AsyncSession, account_ref: str) -> None:
    if not await account_exists(session, account_ref):
        raise AccountNotFoundError


def _refs(show: AccountFilter) -> Subquery:
    """The IDs of the accounts to list, in a column called ref."""
    if show == AccountFilter.ACTIVE:
        return (
            select(Transfer.payee_ref.label("ref"))
            .where(Transfer.moved_at > func.now() - WINDOW)
            .distinct()
            .subquery()
        )
    if show == AccountFilter.ALL:
        return union(
            select(Customer.external_ref.label("ref")),
            select(Event.payee_ref).where(Event.payee_ref.is_not(None)),
        ).subquery()
    if show == AccountFilter.STOPPED:
        return _stopped()
    verdicts = _current_verdicts()
    return select(verdicts.c.ref).where(verdicts.c.verdict == AccountVerdict(show)).subquery()


def _summaries(refs: Subquery, only: str | None = None) -> Select[*tuple[Any, ...]]:
    """Each account's last 24 hours. `only` keeps the totals to one account, for speed."""
    recent = Transfer.moved_at > func.now() - WINDOW
    # Grouped by sender first, so each person counts once.
    paid_in = select(
        Transfer.payee_ref.label("ref"), func.sum(Transfer.amount_paise).label("amount")
    ).where(recent)
    paid_out = select(
        Transfer.payer_ref.label("ref"), func.sum(Transfer.amount_paise).label("amount")
    ).where(recent)
    if only:
        paid_in = paid_in.where(Transfer.payee_ref == only)
        paid_out = paid_out.where(Transfer.payer_ref == only)
    by_sender = paid_in.group_by(Transfer.payee_ref, Transfer.payer_ref).subquery()
    received = (
        select(
            by_sender.c.ref,
            func.count().label("senders"),
            func.sum(by_sender.c.amount).label("amount"),
        )
        .group_by(by_sender.c.ref)
        .subquery()
    )
    sent = paid_out.group_by(Transfer.payer_ref).subquery()
    verdicts = _current_verdicts()
    stopped = _stopped()
    return (
        select(
            refs.c.ref,
            verdicts.c.verdict,
            stopped.c.ref.is_not(None).label("stopped"),
            func.coalesce(received.c.senders, 0).label("senders"),
            func.coalesce(received.c.amount, 0).label("received"),
            func.coalesce(sent.c.amount, 0).label("sent"),
        )
        .select_from(refs)
        .outerjoin(received, received.c.ref == refs.c.ref)
        .outerjoin(sent, sent.c.ref == refs.c.ref)
        .outerjoin(verdicts, verdicts.c.ref == refs.c.ref)
        .outerjoin(stopped, stopped.c.ref == refs.c.ref)
    )


def _stopped() -> Subquery:
    """The IDs of all customers whose payments are stopped now, in a column called ref."""
    latest = (
        select(PaymentStop.customer_id, PaymentStop.stopped)
        .ext(distinct_on(PaymentStop.customer_id))
        .order_by(PaymentStop.customer_id, PaymentStop.id.desc())
        .subquery()
    )
    return (
        select(Customer.external_ref.label("ref"))
        .join(latest, latest.c.customer_id == Customer.id)
        .where(latest.c.stopped)
        .subquery()
    )


def _current_verdicts() -> Subquery:
    """Every account's latest verdict, leaving out those that have expired."""
    latest = (
        select(
            AccountReview.account_ref.label("ref"), AccountReview.verdict, AccountReview.expires_at
        )
        .ext(distinct_on(AccountReview.account_ref))
        .order_by(
            AccountReview.account_ref, AccountReview.created_at.desc(), AccountReview.id.desc()
        )
        .subquery()
    )
    return (
        select(latest.c.ref, latest.c.verdict)
        .where(or_(latest.c.expires_at.is_(None), latest.c.expires_at > func.now()))
        .subquery()
    )


def _summary(row: Any) -> AccountSummary:
    return AccountSummary(
        account_id=row.ref,
        verdict=row.verdict,
        payments_stopped=row.stopped,
        senders_24h=row.senders,
        received_24h_paise=int(row.received),
        sent_24h_paise=int(row.sent),
        passed_on_percent_24h=percent(int(row.sent), int(row.received)),
    )
