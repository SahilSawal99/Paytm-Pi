import hashlib
import time
from uuid import UUID

from sqlalchemy import bindparam, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.dml import ReturningInsert

from app.models import Case, Customer, CustomerDevice, Decision, Device, Event, Rule
from app.models.enums import EventType, Outcome
from app.rules.counters import Counters
from app.rules.engine import PAYMENTS_STOPPED, evaluate
from app.rules.fields import Facts, FieldName
from app.schemas.decisions import DecisionRequest, LoginEvent, PaymentEvent, PromoEvent
from app.services.accounts import look_up_accounts, record_transfer

NEEDS_REVIEW = {Outcome.HOLD, Outcome.BLOCK}


def _save_reference(model: type[Customer] | type[Device]) -> ReturningInsert[UUID]:
    statement = insert(model)
    # Updating the row to the same value is what returns and locks an existing one.
    return statement.on_conflict_do_update(
        index_elements=[model.external_ref],
        set_={"external_ref": statement.excluded.external_ref},
    ).returning(model.id)


# Built once, because building them again for every payment takes noticeable time.
SAVE_CUSTOMER = _save_reference(Customer)
SAVE_DEVICE = _save_reference(Device)
SAVE_CUSTOMER_DEVICE = (
    insert(CustomerDevice)
    .on_conflict_do_update(
        index_elements=[CustomerDevice.customer_id, CustomerDevice.device_id],
        set_={"last_seen_at": func.now()},
    )
    # When this customer first used this device.
    .returning(CustomerDevice.first_seen_at)
)
SAVE_EVENT = (
    insert(Event)
    .on_conflict_do_nothing(index_elements=[Event.api_key_id, Event.idempotency_key])
    .returning(Event)
)
ENABLED_RULES = (
    select(Rule).where(Rule.enabled, Rule.event_type == bindparam("type")).order_by(Rule.name)
)


class IdempotencyConflictError(Exception):
    """The key was already used for a different request."""


async def decide(
    session: AsyncSession,
    counters: Counters,
    api_key_id: UUID,
    idempotency_key: str,
    request: DecisionRequest,
) -> Decision:
    """Score one event and save everything about it together.

    A repeat of the same request returns the first decision.
    """
    started = time.perf_counter()
    request_hash = hashlib.sha256(request.model_dump_json().encode()).hexdigest()

    # These two lock the customer and device rows until commit, always in this order. So
    # events for one customer are counted one after another, even when sent in parallel.
    customer_id = (
        await session.execute(SAVE_CUSTOMER, {"external_ref": request.customer_id})
    ).scalar_one()
    device_id = (
        await session.execute(SAVE_DEVICE, {"external_ref": request.device_id})
    ).scalar_one()
    first_seen_at = (
        await session.execute(
            SAVE_CUSTOMER_DEVICE, {"customer_id": customer_id, "device_id": device_id}
        )
    ).scalar_one()

    event = await session.scalar(
        SAVE_EVENT,
        {
            "api_key_id": api_key_id,
            "idempotency_key": idempotency_key,
            "request_hash": request_hash,
            "type": request.type,
            "customer_id": customer_id,
            "device_id": device_id,
            "amount_paise": request.amount_paise if isinstance(request, PaymentEvent) else None,
            "payee_ref": request.payee_id if isinstance(request, PaymentEvent) else None,
            "promo_code": request.promo_code if isinstance(request, PromoEvent) else None,
            "login_success": request.success if isinstance(request, LoginEvent) else None,
            "ip": str(request.ip) if request.ip else None,
            "occurred_at": request.occurred_at,
        },
    )
    if event is None:
        await session.rollback()
        return await _earlier_decision(session, api_key_id, idempotency_key, request_hash)

    device_age = (event.received_at - first_seen_at).total_seconds() / 3600
    facts: Facts = {
        FieldName.DEVICE_AGE_HOURS: round(max(device_age, 0), 2),
        **await counters.count(session, event),
    }
    stopped = False
    if event.amount_paise is not None:
        facts[FieldName.AMOUNT_PAISE] = event.amount_paise
        account_facts, stopped = await look_up_accounts(session, event, request.customer_id)
        facts |= account_facts

    if stopped:
        outcome, reasons = PAYMENTS_STOPPED
    else:
        rules = await session.scalars(ENABLED_RULES, {"type": event.type})
        outcome, reasons = evaluate(rules, facts)

    decision = Decision(
        event_id=event.id,
        outcome=outcome,
        reasons=reasons,
        facts=facts,
        latency_ms=round((time.perf_counter() - started) * 1000, 2),
    )
    session.add(decision)
    await session.flush()
    if event.type == EventType.PAYMENT and outcome in NEEDS_REVIEW:
        if not stopped:  # The customer asked for the block, so there is nothing to review.
            session.add(Case(decision_id=decision.id))
    elif event.type == EventType.PAYMENT:
        record_transfer(session, decision, event, request.customer_id)
    await session.commit()
    return decision


async def _earlier_decision(
    session: AsyncSession, api_key_id: UUID, idempotency_key: str, request_hash: str
) -> Decision:
    decision, earlier_hash = (
        await session.execute(
            select(Decision, Event.request_hash)
            .join(Event, Event.id == Decision.event_id)
            .where(Event.api_key_id == api_key_id, Event.idempotency_key == idempotency_key)
        )
    ).one()
    if earlier_hash != request_hash:
        raise IdempotencyConflictError
    return decision
