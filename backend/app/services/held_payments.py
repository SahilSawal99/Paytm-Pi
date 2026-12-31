"""What staff decided about held payments, for the payment system that holds them.

It asks, and sends the money only after a yes. The first final answer is saved, and asking again
gives the same one, whatever happens in between.

Like approving a case, this locks the case and then the customer's row. So a case can't be approved
once the payment system has heard that it expired. And once a stop of the customer's payments is
confirmed, no payment gets a first yes.
"""

from datetime import datetime
from typing import NamedTuple
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Case, Decision, Event, Transfer
from app.models.enums import CaseStatus
from app.services.case_status import CLOCK, current_status
from app.services.payment_stops import payments_allowed
from app.services.transactions import TransactionNotFoundError
from app.services.verdicts import marked_as_fraud


class NotHeldError(Exception):
    """RiskShield didn't hold this payment, so nobody is waiting for staff."""


class StaffAnswer(NamedTuple):
    status: CaseStatus
    go_ahead: bool
    decide_by: datetime


async def ask_about_payment(
    session: AsyncSession, api_key_id: UUID, decision_id: UUID
) -> StaffAnswer:
    """What staff decided about one of the client's own payments."""
    own = await session.scalar(
        select(Decision.id)
        .join(Event, Event.id == Decision.event_id)
        .where(Decision.id == decision_id, Event.api_key_id == api_key_id)
    )
    if own is None:
        raise TransactionNotFoundError
    case = await session.scalar(
        select(Case).where(Case.decision_id == decision_id).with_for_update(key_share=True)
    )
    if case is None or case.decide_by is None:
        raise NotHeldError

    status = CaseStatus(
        (
            await session.execute(select(current_status(CLOCK)).where(Case.id == case.id))
        ).scalar_one()
    )
    if status != CaseStatus.OPEN and case.go_ahead is None:
        case.go_ahead = status == CaseStatus.APPROVED and await _may_still_go(session, decision_id)
        case.answered_at = func.clock_timestamp()
        if status == CaseStatus.APPROVED and not case.go_ahead:
            # It counted as sent since staff approved it.
            await session.execute(delete(Transfer).where(Transfer.decision_id == decision_id))
        await session.commit()
    return StaffAnswer(status, bool(case.go_ahead), case.decide_by)


async def _may_still_go(session: AsyncSession, decision_id: UUID) -> bool:
    """Whether nothing has come up since staff approved it."""
    if not await payments_allowed(session, decision_id):
        return False
    return not await session.scalar(select(marked_as_fraud(decision_id)))
