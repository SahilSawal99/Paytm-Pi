import hashlib
import time
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Case, Customer, CustomerDevice, Decision, Device, Event, Rule
from app.models.enums import EventType, Outcome
from app.rules.counters import Counters
from app.rules.engine import evaluate
from app.rules.fields import Facts, FieldName
from app.schemas.decisions import DecisionRequest, LoginEvent, PaymentEvent, PromoEvent
from app.services.accounts import account_facts, record_transfer

NEEDS_REVIEW = {Outcome.HOLD, Outcome.BLOCK}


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
    customer_id = await _save_reference(session, Customer, request.customer_id)
    device_id = await _save_reference(session, Device, request.device_id)
    first_seen_at = await _save_customer_device(session, customer_id, device_id)

    event = await session.scalar(
        insert(Event)
        .values(
            api_key_id=api_key_id,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            type=request.type,
            customer_id=customer_id,
            device_id=device_id,
            amount_paise=request.amount_paise if isinstance(request, PaymentEvent) else None,
            payee_ref=request.payee_id if isinstance(request, PaymentEvent) else None,
            promo_code=request.promo_code if isinstance(request, PromoEvent) else None,
            login_success=request.success if isinstance(request, LoginEvent) else None,
            ip=str(request.ip) if request.ip else None,
            occurred_at=request.occurred_at,
        )
        .on_conflict_do_nothing(index_elements=[Event.api_key_id, Event.idempotency_key])
        .returning(Event)
    )
    if event is None:
        await session.rollback()
        return await _earlier_decision(session, api_key_id, idempotency_key, request_hash)

    device_age = (event.received_at - first_seen_at).total_seconds() / 3600
    facts: Facts = {
        FieldName.DEVICE_AGE_HOURS: round(max(device_age, 0), 2),
        **await counters.count(session, event),
    }
    if event.amount_paise is not None:
        facts[FieldName.AMOUNT_PAISE] = event.amount_paise
        facts |= await account_facts(session, event, request.customer_id)

    rules = await session.scalars(
        select(Rule).where(Rule.enabled, Rule.event_type == event.type).order_by(Rule.name)
    )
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
        session.add(Case(decision_id=decision.id))
    elif event.type == EventType.PAYMENT:
        record_transfer(session, decision, event, request.customer_id)
    await session.commit()
    return decision


async def _save_reference(
    session: AsyncSession, model: type[Customer] | type[Device], external_ref: str
) -> UUID:
    statement = insert(model).values(external_ref=external_ref)
    row_id: UUID = (
        await session.execute(
            # Updating the row to the same value is what returns and locks an existing one.
            statement.on_conflict_do_update(
                index_elements=[model.external_ref],
                set_={"external_ref": statement.excluded.external_ref},
            ).returning(model.id)
        )
    ).scalar_one()
    return row_id


async def _save_customer_device(
    session: AsyncSession, customer_id: UUID, device_id: UUID
) -> datetime:
    """Returns when this customer first used this device."""
    first_seen_at: datetime = (
        await session.execute(
            insert(CustomerDevice)
            .values(customer_id=customer_id, device_id=device_id)
            .on_conflict_do_update(
                index_elements=[CustomerDevice.customer_id, CustomerDevice.device_id],
                set_={"last_seen_at": func.now()},
            )
            .returning(CustomerDevice.first_seen_at)
        )
    ).scalar_one()
    return first_seen_at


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
