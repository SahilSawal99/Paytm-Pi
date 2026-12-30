"""How extra checks ended. RiskShield asks for one by answering "challenge", and the client does it.

The client says how it went before it sends the money, and is told whether to go ahead. Like
deciding on a payment, that locks the customer's row. So once a stop is confirmed, no payment goes
ahead because of a check that ends later. And once a check that wasn't passed is confirmed, the
customer's next payment is decided with that in mind.
"""

from uuid import UUID

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Customer, Decision, Event, ExtraCheck, Transfer
from app.models.enums import CheckResult, EventType, Outcome
from app.services.accounts import payments_stopped
from app.services.transactions import TransactionNotFoundError


class NoExtraCheckError(Exception):
    """RiskShield didn't ask for an extra check, or not for a payment."""


class OtherResultError(Exception):
    """The check already ended differently. A customer who tries again makes a new payment."""


async def report_check(
    session: AsyncSession, api_key_id: UUID, decision_id: UUID, result: CheckResult
) -> ExtraCheck:
    """Save how the extra check of one of the client's own payments ended.

    A repeat of the same result returns the first answer.
    """
    row = (
        await session.execute(
            select(Customer.id, Event.type, Decision.outcome)
            .join(Event, Event.customer_id == Customer.id)
            .join(Decision, Decision.event_id == Event.id)
            .where(Decision.id == decision_id, Event.api_key_id == api_key_id)
            .with_for_update(of=Customer, key_share=True)
        )
    ).one_or_none()
    if row is None:
        raise TransactionNotFoundError
    if row.type != EventType.PAYMENT or row.outcome != Outcome.CHALLENGE:
        raise NoExtraCheckError

    earlier = await session.get(ExtraCheck, decision_id)
    if earlier is not None:
        if earlier.result != result:
            raise OtherResultError
        return earlier

    stopped = await session.scalar(payments_stopped(row.id))
    check = ExtraCheck(
        decision_id=decision_id,
        customer_id=row.id,
        result=result,
        went_ahead=result == CheckResult.PASSED and not stopped,
    )
    session.add(check)
    if result == CheckResult.PASSED:
        await clear_checks(session, decision_id)
    if not check.went_ahead:
        # It counted as sent until now. Removing it here means that deciding on later payments
        # needs no extra lookup.
        await session.execute(delete(Transfer).where(Transfer.decision_id == decision_id))
    await session.commit()
    return check


async def clear_checks(session: AsyncSession, decision_id: UUID) -> None:
    """Forget the checks that this payment's customer didn't pass, now that it is clear who pays."""
    customer = (
        select(Event.customer_id)
        .join(Decision, Decision.event_id == Event.id)
        .where(Decision.id == decision_id)
        .scalar_subquery()
    )
    await session.execute(
        update(Customer)
        .where(Customer.id == customer)
        # Not now(), which is when the request started. It may have waited for another check.
        .values(checks_cleared_at=func.clock_timestamp())
    )
