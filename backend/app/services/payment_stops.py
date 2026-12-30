"""The kill switch: stopping every payment one customer makes, and allowing them again.

Each change locks the customer's row, as deciding on a payment does. So once a stop is confirmed,
earlier payments have finished and later ones are blocked, even those sent at the same moment.
"""

from uuid import UUID

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Customer, Decision, Event, PaymentStop, User
from app.schemas.accounts import PaymentStopResponse
from app.services import audit
from app.services.accounts import AccountNotFoundError, account_exists, payments_stopped
from app.services.decisions import SAVE_CUSTOMER


class NothingToChangeError(Exception):
    """Payments are already stopped, or already allowed."""


class PaymentsStoppedError(Exception):
    """The payment can't go ahead while the customer's payments are stopped."""


async def stop_for_client(
    session: AsyncSession, api_key_id: UUID, customer_ref: str
) -> PaymentStop:
    """Stop a customer's payments, even if they haven't made any yet.

    If they are stopped already, nothing changes and the earlier stop is returned.
    """
    customer_id = await _lock_customer(session, customer_ref)
    latest = await session.scalar(
        select(PaymentStop)
        .where(PaymentStop.customer_id == customer_id)
        .order_by(PaymentStop.id.desc())
        .limit(1)
    )
    if latest is not None and latest.stopped:
        return latest
    stop = PaymentStop(customer_id=customer_id, stopped=True, api_key_id=api_key_id)
    session.add(stop)
    await session.commit()
    return stop


async def change_by_staff(
    session: AsyncSession, request: Request, user: User, account_ref: str, *, note: str | None
) -> PaymentStopResponse:
    """With a note, allow payments again. Without one, stop them."""
    if not await account_exists(session, account_ref):
        raise AccountNotFoundError
    # Saves an account that has only ever been paid as a customer, so its first payment is
    # blocked too.
    customer_id = await _lock_customer(session, account_ref)
    stopped = note is None
    if bool(await session.scalar(payments_stopped(customer_id))) == stopped:
        raise NothingToChangeError

    change = PaymentStop(customer_id=customer_id, stopped=stopped, changed_by=user.id, note=note)
    session.add(change)
    await session.flush()
    audit.record(
        session,
        request,
        "account.payments_stopped" if stopped else "account.payments_allowed",
        actor_id=user.id,
        target_type="payment_stop",
        target_id=change.id,
        details={"account_id": account_ref},
    )
    await session.commit()
    return PaymentStopResponse(
        stopped=stopped, note=note, changed_by=user.email, created_at=change.created_at
    )


async def require_payments_allowed(session: AsyncSession, decision_id: UUID) -> None:
    """For approving a held payment. Nobody can stop the customer's payments until commit."""
    customer_id = await session.scalar(
        select(Customer.id)
        .join(Event, Event.customer_id == Customer.id)
        .join(Decision, Decision.event_id == Event.id)
        .where(Decision.id == decision_id)
        .with_for_update(of=Customer, key_share=True)
    )
    if await session.scalar(payments_stopped(customer_id)):
        raise PaymentsStoppedError


async def _lock_customer(session: AsyncSession, customer_ref: str) -> UUID:
    return (await session.execute(SAVE_CUSTOMER, {"external_ref": customer_ref})).scalar_one()
