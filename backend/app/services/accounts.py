from datetime import timedelta
from typing import Any

from fastapi import Request
from sqlalchemy import Select, exists, func, literal, or_, select, true
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AccountReview, Case, Customer, Decision, Event, Transfer, User
from app.models.enums import AccountVerdict, Outcome
from app.rules.fields import Facts, FieldName
from app.schemas.accounts import AccountReviewResponse
from app.services import audit

WINDOW = timedelta(hours=24)
CLEARED_FOR = timedelta(days=30)

# A challenge is counted as passed, because clients don't report how it ended.
MONEY_MOVES = {Outcome.ALLOW, Outcome.CHALLENGE}


AUDIT_ACTIONS = {
    AccountVerdict.MULE: "account.marked_mule",
    AccountVerdict.CLEARED: "account.cleared",
}


class AccountNotFoundError(Exception):
    """No customer or payee has this ID, so it is most likely a typing mistake."""


async def account_exists(session: AsyncSession, account_ref: str) -> bool:
    """Whether any event has mentioned it, as the customer or as the payee."""
    found = await session.scalar(
        select(
            or_(
                exists().where(Customer.external_ref == account_ref),
                exists().where(Event.payee_ref == account_ref),
            )
        )
    )
    return bool(found)


async def review_account(
    session: AsyncSession,
    request: Request,
    user: User,
    account_ref: str,
    verdict: AccountVerdict,
    note: str,
) -> AccountReviewResponse:
    """Save a verdict. Earlier ones stay as history, and payments use the new one at once."""
    if not await account_exists(session, account_ref):
        raise AccountNotFoundError

    review = AccountReview(
        account_ref=account_ref,
        verdict=verdict,
        note=note,
        reviewed_by=user.id,
        expires_at=func.now() + CLEARED_FOR if verdict == AccountVerdict.CLEARED else None,
    )
    session.add(review)
    await session.flush()
    await session.refresh(review)
    audit.record(
        session,
        request,
        AUDIT_ACTIONS[verdict],
        actor_id=user.id,
        target_type="account_review",
        target_id=review.id,
        details={"account_id": account_ref},
    )
    response = AccountReviewResponse(
        account_id=account_ref,
        verdict=verdict,
        note=note,
        reviewed_by=user.email,
        created_at=review.created_at,
        expires_at=review.expires_at,
    )
    await session.commit()
    return response


async def account_facts(session: AsyncSession, event: Event, payer_ref: str) -> Facts:
    """How money has flowed through the payer's account, and what staff decided about it."""
    since = event.received_at - WINDOW
    # Grouped by sender first, which is much faster than count(DISTINCT) for a busy shop.
    senders = (
        select(func.sum(Transfer.amount_paise).label("amount"))
        .where(Transfer.payee_ref == payer_ref, Transfer.moved_at > since)
        .group_by(Transfer.payer_ref)
        .subquery()
    )
    received = (
        select(
            func.count().label("senders"),
            func.coalesce(func.sum(senders.c.amount), 0).label("amount"),
        )
        .select_from(senders)
        .subquery()
    )
    sent = (
        select(func.coalesce(func.sum(Transfer.amount_paise), 0).label("amount"))
        .where(Transfer.payer_ref == payer_ref, Transfer.moved_at > since)
        .subquery()
    )
    row = (
        await session.execute(
            select(
                received.c.senders,
                received.c.amount.label("received"),
                sent.c.amount.label("sent"),
                current_verdict(payer_ref).scalar_subquery().label("payer"),
                current_verdict(event.payee_ref).scalar_subquery().label("payee"),
            ).select_from(received.join(sent, true()))
        )
    ).one()

    received_paise = int(row.received)
    sent_paise = int(row.sent)
    if event.payee_ref != payer_ref:
        sent_paise += event.amount_paise or 0
    return {
        FieldName.SENDERS_24H: row.senders,
        FieldName.RECEIVED_24H_PAISE: received_paise,
        FieldName.PASSED_ON_PERCENT_24H: percent(sent_paise, received_paise),
        FieldName.PAYER_CLEARED: int(row.payer == AccountVerdict.CLEARED),
        FieldName.CONFIRMED_MULE: int(AccountVerdict.MULE in (row.payer, row.payee)),
    }


def percent(part: int, whole: int) -> float:
    """To one decimal, rounded down so 79.99% never reaches an 80% limit. 0 of nothing is 0."""
    return part * 1000 // whole / 10 if whole else 0


def current_verdict(account_ref: Any) -> Select[tuple[str | None]]:
    """The latest verdict. An expired one means no verdict, not the one before it."""
    latest = (
        select(AccountReview.verdict, AccountReview.expires_at)
        .where(AccountReview.account_ref == account_ref)
        .order_by(AccountReview.created_at.desc(), AccountReview.id.desc())
        .limit(1)
        .subquery()
    )
    return select(latest.c.verdict).where(
        or_(latest.c.expires_at.is_(None), latest.c.expires_at > func.now())
    )


async def record_transfer(session: AsyncSession, decision: Decision, event: Event) -> None:
    """Note that an allowed or challenged payment moved money."""
    if Outcome(decision.outcome) in MONEY_MOVES:
        await _save_transfer(session, decision, event.received_at)


async def record_approved_transfer(session: AsyncSession, case: Case) -> None:
    """Note that a held or blocked payment went ahead after staff approved it."""
    decision = await session.get_one(Decision, case.decision_id)
    await _save_transfer(session, decision, case.resolved_at)


async def _save_transfer(session: AsyncSession, decision: Decision, moved_at: Any) -> None:
    columns = ["decision_id", "payer_ref", "payee_ref", "amount_paise", "moved_at"]
    payment = (
        select(
            literal(decision.id),
            Customer.external_ref,
            Event.payee_ref,
            Event.amount_paise,
            literal(moved_at),
        )
        .join(Customer, Customer.id == Event.customer_id)
        # Paying yourself moves nothing.
        .where(Event.id == decision.event_id, Event.payee_ref != Customer.external_ref)
    )
    await session.execute(insert(Transfer).from_select(columns, payment))
