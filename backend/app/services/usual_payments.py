"""What is usual for a customer: whom they pay, and how much.

Payments from the last 24 hours are never part of it. Otherwise a thief could make a large payment
look usual with a few smaller ones first. Nor are payments that were marked as fraud, or one theft
would make the next one look usual. That is the only way in which a verdict affects later payments.
"""

from datetime import timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, ScalarSelect, Select, Subquery, exists, func, or_, select
from sqlalchemy.orm import aliased

from app.models import Case, Transfer
from app.models.enums import CaseStatus
from app.services.verdicts import marked_as_fraud

HISTORY = timedelta(days=90)
# The latest ones. Plenty for a person, and it keeps decisions fast for a business that pays out
# thousands a day.
MOST_COMPARED = 1_000


def is_known_payee(payer: Any, payee: Any, day_ago: Any) -> ColumnElement[bool]:
    """Whether they were paid more than 24 hours ago, or staff approved a payment to them."""
    earlier = aliased(Transfer)
    approved = exists().where(
        Case.decision_id == earlier.decision_id, Case.status == CaseStatus.APPROVED
    )
    return exists().where(
        earlier.payer_ref == payer,
        earlier.payee_ref == payee,
        ~marked_as_fraud(earlier.decision_id),
        or_(earlier.moved_at <= day_ago, approved),
    )


def sent_to_new_payees(payer: Any, day_ago: Any) -> ScalarSelect[Any]:
    """In the last 24 hours."""
    recent = (
        select(Transfer.payee_ref, Transfer.amount_paise)
        .where(Transfer.payer_ref == payer, Transfer.moved_at > day_ago)
        .order_by(Transfer.moved_at.desc())
        .limit(MOST_COMPARED)
        .subquery()
    )
    # Added up first, so each payee is looked up once.
    payees = (
        select(recent.c.payee_ref, func.sum(recent.c.amount_paise).label("amount"))
        .group_by(recent.c.payee_ref)
        .subquery()
    )
    return (
        select(func.coalesce(func.sum(payees.c.amount), 0))
        .where(~is_known_payee(payer, payees.c.payee_ref, day_ago))
        .scalar_subquery()
    )


def earlier_payments(payer: Any, history_start: Any, day_ago: Any) -> Select[UUID, int]:
    return (
        select(Transfer.decision_id, Transfer.amount_paise)
        .where(
            Transfer.payer_ref == payer,
            Transfer.moved_at > history_start,
            Transfer.moved_at <= day_ago,
        )
        .order_by(Transfer.moved_at.desc())
        .limit(MOST_COMPARED)
    )


def usual_payments(payer: Any, history_start: Any, day_ago: Any) -> Subquery:
    """How many there are, and the largest one, which is empty if there are none.

    Marking fraud must only make later payments look more unusual, never less. So the number
    includes fraud, and if all of them were fraud, the largest of those counts.
    """
    earlier = earlier_payments(payer, history_start, day_ago).cte("earlier")
    # The offset changes nothing, but makes PostgreSQL sort before it looks up verdicts. It then
    # stops at the first payment that isn't fraud, instead of looking up every one.
    by_amount = select(earlier).order_by(earlier.c.amount_paise.desc()).offset(0).subquery()
    largest = (
        select(by_amount.c.amount_paise)
        .where(~marked_as_fraud(by_amount.c.decision_id))
        .order_by(by_amount.c.amount_paise.desc())
        .limit(1)
        .scalar_subquery()
    )
    return (
        select(
            func.count().label("payments"),
            func.coalesce(largest, func.max(earlier.c.amount_paise)).label("largest"),
        )
        .select_from(earlier)
        .subquery()
    )
