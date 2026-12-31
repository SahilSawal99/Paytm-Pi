"""Devices used for fraud: what staff decided about them, and what came from them before.

A thief often uses one device for several stolen accounts. A device is only known by the ID that the
client sends, so one that gets a new ID isn't recognised.
"""

from datetime import timedelta
from typing import Any
from uuid import UUID

from fastapi import Request
from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Decision, Device, DeviceReview, Event, PaymentReview, User
from app.models.enums import DeviceVerdict, PaymentVerdict
from app.schemas.devices import DeviceReviewResponse
from app.services import audit
from app.services.verdicts import marked_as_fraud

# How long fraud from a device counts against other customers who use it.
RECENT = timedelta(days=30)
CLEARED_FOR = timedelta(days=30)

AUDIT_ACTIONS = {
    DeviceVerdict.FRAUD: "device.marked_fraud",
    DeviceVerdict.CLEARED: "device.cleared",
}


class DeviceNotFoundError(Exception):
    """No event came from this device, so the ID is most likely a typing mistake."""


async def review_device(
    session: AsyncSession,
    request: Request,
    user: User,
    device_ref: str,
    verdict: DeviceVerdict,
    note: str,
) -> DeviceReviewResponse:
    """Save a verdict. Earlier ones stay as history, and payments use the new one at once."""
    device_id = await find_device(session, device_ref)
    review = DeviceReview(
        device_id=device_id,
        verdict=verdict,
        note=note,
        reviewed_by=user.id,
        expires_at=func.now() + CLEARED_FOR if verdict == DeviceVerdict.CLEARED else None,
    )
    session.add(review)
    await session.flush()
    await session.refresh(review)
    audit.record(
        session,
        request,
        AUDIT_ACTIONS[verdict],
        actor_id=user.id,
        target_type="device_review",
        target_id=review.id,
        details={"device_id": device_ref},
    )
    response = DeviceReviewResponse(
        device_id=device_ref,
        verdict=verdict,
        note=note,
        reviewed_by=user.email,
        created_at=review.created_at,
        expires_at=review.expires_at,
    )
    await session.commit()
    return response


async def find_device(session: AsyncSession, device_ref: str) -> UUID:
    device_id = await session.scalar(select(Device.id).where(Device.external_ref == device_ref))
    if device_id is None:
        raise DeviceNotFoundError
    return device_id


def current_verdict(device_id: Any) -> Select[tuple[str | None]]:
    """The latest verdict. An expired one means no verdict, not the one before it."""
    latest = (
        select(DeviceReview.verdict, DeviceReview.expires_at)
        .where(DeviceReview.device_id == device_id)
        .order_by(DeviceReview.created_at.desc(), DeviceReview.id.desc())
        .limit(1)
        .subquery()
    )
    return select(latest.c.verdict).where(
        or_(latest.c.expires_at.is_(None), latest.c.expires_at > func.now())
    )


def customers_with_fraud(since: Any) -> Select[int]:
    """How many customers had a payment that turned out to be fraud. For all devices together."""
    return (
        select(func.count(Event.customer_id.distinct()))
        .select_from(PaymentReview)
        .join(Decision, Decision.id == PaymentReview.decision_id)
        .join(Event, Event.id == Decision.event_id)
        .where(
            # With the device, these two find the few that matter with the index. A payment comes
            # before its verdict, so no recent payment is left out.
            PaymentReview.verdict == PaymentVerdict.FRAUD,
            PaymentReview.created_at > since,
            Event.received_at > since,
            # The latest verdict decides. Someone may have found out later that it was genuine.
            marked_as_fraud(PaymentReview.decision_id),
        )
    )


def others_with_fraud(device_id: Any, customer_id: Any, since: Any) -> Select[int]:
    """How many other customers had such a payment from this device.

    Not the customer's own fraud, or a victim would be checked again and again on their own phone.
    """
    return customers_with_fraud(since).where(
        PaymentReview.device_id == device_id, Event.customer_id != customer_id
    )
