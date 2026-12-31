from datetime import timedelta
from typing import Any, NamedTuple
from uuid import UUID

from fastapi import Request
from sqlalchemy import DateTime, Select, String, Uuid, bindparam, exists, func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession
from sqlalchemy.sql.functions import Function

from app.models import (
    AccountReview,
    Customer,
    Decision,
    Event,
    ExtraCheck,
    PaymentStop,
    Transfer,
    User,
)
from app.models.enums import AccountVerdict, CheckResult, DeviceVerdict, EventType, Outcome
from app.rules.engine import enabled_rules
from app.rules.fields import Facts, FieldName
from app.schemas.accounts import AccountReviewResponse
from app.services import audit, devices
from app.services.usual_payments import (
    HISTORY,
    is_known_payee,
    sent_to_new_payees,
    usual_payments,
)

WINDOW = timedelta(hours=24)
CLEARED_FOR = timedelta(days=30)

# A challenge counts until the client says it didn't end well. See extra_checks.py. Otherwise, a
# client that never says how checks end would hide money from the rules.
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


def payments_stopped(customer_id: Any) -> Select[bool]:
    """Whether the customer's payments are stopped now. Nothing means they never were."""
    return (
        select(PaymentStop.stopped)
        .where(PaymentStop.customer_id == customer_id)
        .order_by(PaymentStop.id.desc())
        .limit(1)
    )


def checks_not_passed(customer_id: Any, since: Any) -> Select[int]:
    """How many extra checks the customer failed or didn't answer, unless they were cleared since.

    See clear_checks in extra_checks.py.
    """
    cleared_at = select(Customer.checks_cleared_at).where(Customer.id == customer_id)
    return select(func.count()).where(
        ExtraCheck.customer_id == customer_id,
        ExtraCheck.result != CheckResult.PASSED,
        # Ignores the second one while it is empty.
        ExtraCheck.created_at > func.greatest(since, cleared_at.scalar_subquery()),
    )


def count_senders() -> Function[int]:
    """How many people the payments in a query came from."""
    # Counting 64-bit hashes takes half as long as counting the IDs themselves, which matters for
    # a busy shop. The chance that two of 50,000 IDs share a hash is about 1 in 10 billion.
    return func.count(func.hashtextextended(Transfer.payer_ref, 0).distinct())


def _about_payment(
    customer_id: Any,
    device_id: Any,
    payer: Any,
    payee: Any,
    since: Any,
    device_since: Any,
    history_start: Any,
) -> Select[*tuple[Any, ...]]:
    received = (
        select(
            count_senders().label("senders"),
            func.coalesce(func.sum(Transfer.amount_paise), 0).label("amount"),
        )
        .where(Transfer.payee_ref == payer, Transfer.moved_at > since)
        .subquery()
    )
    sent = (
        select(func.coalesce(func.sum(Transfer.amount_paise), 0).label("amount"))
        .where(Transfer.payer_ref == payer, Transfer.moved_at > since)
        .subquery()
    )
    usual = usual_payments(payer, history_start, since)
    return select(
        received.c.senders,
        received.c.amount.label("received"),
        sent.c.amount.label("sent"),
        current_verdict(payer).scalar_subquery().label("payer"),
        current_verdict(payee).scalar_subquery().label("payee"),
        payments_stopped(customer_id).scalar_subquery().label("stopped"),
        checks_not_passed(customer_id, since).scalar_subquery().label("checks_not_passed"),
        devices.current_verdict(device_id).scalar_subquery().label("device"),
        devices.others_with_fraud(device_id, customer_id, device_since)
        .scalar_subquery()
        .label("others_with_fraud"),
        is_known_payee(payer, payee, since).label("known_payee"),
        sent_to_new_payees(payer, since).label("sent_to_new_payees"),
        usual.c.payments.label("earlier_payments"),
        usual.c.largest.label("largest_payment"),
        # Has nothing to do with accounts, but asking for it separately would take another trip.
        enabled_rules(EventType.PAYMENT).scalar_subquery().label("rules"),
    ).select_from(received.join(sent, true()).join(usual, true()))


# Built once, because building it again for every payment takes noticeable time.
ABOUT_PAYMENT = _about_payment(
    bindparam("customer_id", type_=Uuid),
    bindparam("device_id", type_=Uuid),
    bindparam("payer", type_=String),
    bindparam("payee", type_=String),
    bindparam("since", type_=DateTime(timezone=True)),
    bindparam("device_since", type_=DateTime(timezone=True)),
    bindparam("history_start", type_=DateTime(timezone=True)),
)


class PaymentLookup(NamedTuple):
    facts: Facts
    # The payer's payments are stopped. Not a fact for rules.
    stopped: bool
    rules: str


async def look_up_payment(
    connection: AsyncConnection, event: Event, payer_ref: str
) -> PaymentLookup:
    """How money has flowed through the payer's account, and what staff decided about it.

    Also how this payment compares with what is usual for the payer, how their extra checks ended,
    whether the device was used for fraud, and the rules to check the payment with.
    """
    row = (
        await connection.execute(
            ABOUT_PAYMENT,
            {
                "customer_id": event.customer_id,
                "device_id": event.device_id,
                "payer": payer_ref,
                "payee": event.payee_ref,
                "since": event.received_at - WINDOW,
                "device_since": event.received_at - devices.RECENT,
                "history_start": event.received_at - HISTORY,
            },
        )
    ).one()

    received_paise = int(row.received)
    sent_paise = int(row.sent)
    to_new_payees_paise = int(row.sent_to_new_payees)
    new_payee = False
    if event.payee_ref != payer_ref:
        amount_paise = event.amount_paise or 0
        sent_paise += amount_paise
        new_payee = not row.known_payee
        if new_payee:
            to_new_payees_paise += amount_paise
    facts: Facts = {
        FieldName.SENDERS_24H: row.senders,
        FieldName.RECEIVED_24H_PAISE: received_paise,
        FieldName.PASSED_ON_PERCENT_24H: percent(sent_paise, received_paise),
        FieldName.PAYER_CLEARED: int(row.payer == AccountVerdict.CLEARED),
        FieldName.CONFIRMED_MULE: int(AccountVerdict.MULE in (row.payer, row.payee)),
        FieldName.NEW_PAYEE: int(new_payee),
        FieldName.SENT_TO_NEW_PAYEES_24H_PAISE: to_new_payees_paise,
        FieldName.TIMES_LARGEST_PAYMENT_90D: times(to_new_payees_paise, row.largest_payment or 0),
        FieldName.EARLIER_PAYMENTS_90D: row.earlier_payments,
        FieldName.CHECKS_NOT_PASSED_24H: row.checks_not_passed,
        FieldName.FRAUD_DEVICE: int(row.device == DeviceVerdict.FRAUD),
        FieldName.OTHERS_WITH_FRAUD_ON_DEVICE_30D: (
            0 if row.device == DeviceVerdict.CLEARED else row.others_with_fraud
        ),
    }
    return PaymentLookup(facts, bool(row.stopped), row.rules)


def percent(part: int, whole: int) -> float:
    """To one decimal, rounded down so 79.99% never reaches an 80% limit. 0 of nothing is 0."""
    return part * 1000 // whole / 10 if whole else 0


def times(part: int, whole: int) -> float:
    """To one decimal, rounded down like a percentage. 0 if there is nothing to compare with."""
    return part * 10 // whole / 10 if whole else 0


async def record_approved_transfer(session: AsyncSession, decision_id: UUID) -> None:
    """Note that a held or blocked payment goes ahead now that staff approved it.

    For allowed and challenged ones, see SAVE_DECISION in decisions.py.
    """
    event, payer_ref = (
        await session.execute(
            select(Event, Customer.external_ref)
            .join(Decision, Decision.event_id == Event.id)
            .join(Customer, Customer.id == Event.customer_id)
            .where(Decision.id == decision_id)
        )
    ).one()
    if event.payee_ref == payer_ref:
        return  # Paying yourself moves nothing.
    session.add(
        Transfer(
            decision_id=decision_id,
            payer_ref=payer_ref,
            payee_ref=event.payee_ref,
            amount_paise=event.amount_paise,
            moved_at=func.now(),
        )
    )
