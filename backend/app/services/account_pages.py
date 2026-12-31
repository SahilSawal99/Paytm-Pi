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
from app.services.accounts import (
    WINDOW,
    AccountNotFoundError,
    account_exists,
    count_senders,
    percent,
)

# How many accounts the graph can show around the one in the middle.
NETWORK_SIZE = 50

RECENT = Transfer.moved_at > func.now() - WINDOW
RECEIVED = (
    count_senders().label("senders"),
    func.coalesce(func.sum(Transfer.amount_paise), 0).label("received"),
)


async def list_accounts(
    session: AsyncSession, page: PageParams, *, show: AccountFilter, starts_with: str | None
) -> Page[AccountSummary]:
    """The accounts paid by the most people come first."""
    found = _received(show)
    if starts_with:
        found = found.where(found.selected_columns.ref.startswith(starts_with, autoescape=True))
    refs = found.subquery()
    total = await session.scalar(select(func.count()).select_from(refs))
    # Only what decides the order is worked out for all of them.
    shown = (
        select(refs)
        .order_by(refs.c.senders.desc(), refs.c.received.desc(), refs.c.ref)
        .offset(page.offset)
        .limit(page.page_size)
        .subquery()
    )
    rows = await session.execute(
        _summaries(shown).order_by(shown.c.senders.desc(), shown.c.received.desc(), shown.c.ref)
    )
    return Page(
        items=[_summary(row) for row in rows],
        total=total or 0,
        page=page.page,
        page_size=page.page_size,
    )


async def get_account(session: AsyncSession, account_ref: str) -> AccountDetail:
    await _require_account(session, account_ref)
    account = (
        select(literal(account_ref).label("ref"), *RECEIVED)
        .where(Transfer.payee_ref == account_ref, RECENT)
        .subquery()
    )
    row = (await session.execute(_summaries(account))).one()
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


def _received(show: AccountFilter) -> Select[*tuple[Any, ...]]:
    """The accounts to list, each with what it received in the last 24 hours."""
    received = (
        select(Transfer.payee_ref.label("ref"), *RECEIVED)
        .where(RECENT)
        .group_by(Transfer.payee_ref)
    )
    if show == AccountFilter.ACTIVE:
        return received
    refs = _refs(show)
    totals = received.subquery()
    return select(
        refs.c.ref,
        func.coalesce(totals.c.senders, 0).label("senders"),
        func.coalesce(totals.c.received, 0).label("received"),
    ).outerjoin_from(refs, totals, totals.c.ref == refs.c.ref)


def _refs(show: AccountFilter) -> Subquery:
    """The IDs of the accounts to list, in a column called ref. Not for active ones."""
    if show == AccountFilter.ALL:
        return union(
            select(Customer.external_ref.label("ref")),
            select(Event.payee_ref).where(Event.payee_ref.is_not(None)),
        ).subquery()
    if show == AccountFilter.STOPPED:
        return _stopped()
    verdicts = _current_verdicts()
    return select(verdicts.c.ref).where(verdicts.c.verdict == AccountVerdict(show)).subquery()


def _summaries(accounts: Subquery) -> Select[*tuple[Any, ...]]:
    """Adds the rest to accounts that already have what they received. Meant for a few of them."""
    sent = select(func.coalesce(func.sum(Transfer.amount_paise), 0)).where(
        Transfer.payer_ref == accounts.c.ref, RECENT
    )
    verdicts = _current_verdicts()
    stopped = _stopped()
    return (
        select(
            accounts,
            sent.scalar_subquery().label("sent"),
            verdicts.c.verdict,
            stopped.c.ref.is_not(None).label("stopped"),
        )
        .outerjoin(verdicts, verdicts.c.ref == accounts.c.ref)
        .outerjoin(stopped, stopped.c.ref == accounts.c.ref)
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
