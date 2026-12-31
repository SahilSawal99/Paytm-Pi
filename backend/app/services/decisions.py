import hashlib
import time
from datetime import timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Boolean, Select, String, Text, bindparam, cast, func, select, true
from sqlalchemy.dialects.postgresql import INET, Insert, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute
from sqlalchemy.sql.dml import ReturningInsert

from app.models import Case, Customer, CustomerDevice, Decision, Device, Event, Transfer
from app.models.enums import Outcome
from app.rules.counters import Counters
from app.rules.engine import PAYMENTS_STOPPED, enabled_rules, evaluate, read_rules
from app.rules.fields import Facts, FieldName
from app.schemas.decisions import DecisionRequest, LoginEvent, PaymentEvent, PromoEvent
from app.services.accounts import MONEY_MOVES, look_up_payment

NEEDS_REVIEW = {Outcome.HOLD, Outcome.BLOCK}


def _save_reference(model: type[Customer] | type[Device], row: Insert) -> ReturningInsert[UUID]:
    # Updating the row to the same value is what returns and locks an existing one.
    return row.on_conflict_do_update(
        index_elements=[model.external_ref], set_={"external_ref": row.excluded.external_ref}
    ).returning(model.id)


def _values(*columns: InstrumentedAttribute[Any]) -> list[Any]:
    """A parameter for each column, with the same name."""
    # Text that is too long must be refused. A cast to the column's type would cut it off instead,
    # so only IP addresses get one, because PostgreSQL doesn't take those as text.
    return [
        cast(parameter, INET) if isinstance(parameter.type, INET) else parameter
        for parameter in (bindparam(column.key, type_=column.type) for column in columns)
    ]


def _save_event() -> Select[*tuple[Any, ...]]:
    """Saves the event, its customer and its device in one trip to the database.

    This locks the customer and device rows until commit. The device is saved from the customer's
    row, so they are always locked in this order. So events for one customer are counted one after
    another, even when sent in parallel.
    """
    customer_ref = select(bindparam("customer_ref", type_=String))
    customer = _save_reference(
        Customer, insert(Customer).from_select([Customer.external_ref], customer_ref)
    ).cte("customer")
    device_ref = select(bindparam("device_ref", type_=String)).select_from(customer)
    device = _save_reference(
        Device, insert(Device).from_select([Device.external_ref], device_ref)
    ).cte("device")
    both = customer.join(device, true())
    first_use = (
        insert(CustomerDevice)
        .from_select(
            [CustomerDevice.customer_id, CustomerDevice.device_id],
            select(customer.c.id, device.c.id).select_from(both),
        )
        .on_conflict_do_update(
            index_elements=[CustomerDevice.customer_id, CustomerDevice.device_id],
            set_={"last_seen_at": func.now()},
        )
        # When this customer first used this device.
        .returning(CustomerDevice.first_seen_at)
        .cte("first_use")
    )
    sent = (
        Event.api_key_id,
        Event.idempotency_key,
        Event.request_hash,
        Event.type,
        Event.amount_paise,
        Event.payee_ref,
        Event.promo_code,
        Event.login_success,
        Event.ip,
        Event.occurred_at,
    )
    event = (
        insert(Event)
        .from_select(
            [Event.customer_id, Event.device_id, *sent],
            select(customer.c.id, device.c.id, *_values(*sent)).select_from(both),
        )
        .on_conflict_do_nothing(index_elements=[Event.api_key_id, Event.idempotency_key])
        .returning(Event.id, Event.received_at)
        .cte("event")
    )
    return select(
        customer.c.id.label("customer_id"),
        device.c.id.label("device_id"),
        first_use.c.first_seen_at,
        # Both are empty if the idempotency key was used before.
        event.c.id.label("event_id"),
        event.c.received_at,
    ).select_from(both.join(first_use, true()).outerjoin(event, true()))


def _save_decision() -> Select[UUID]:
    """Saves the decision and what follows from it, a case or money that moved, in one trip."""
    decided = (
        Decision.event_id,
        Decision.outcome,
        Decision.reasons,
        Decision.facts,
        Decision.latency_ms,
    )
    decision = (
        insert(Decision)
        .from_select([*decided], select(*_values(*decided)))
        .returning(Decision.id)
        .cte("decision")
    )
    case = (
        insert(Case)
        .from_select(
            [Case.decision_id, Case.customer_id, Case.decide_by],
            select(decision.c.id, *_values(Case.customer_id, Case.decide_by)).where(
                bindparam("needs_review", type_=Boolean)
            ),
        )
        .cte("new_case")
    )
    money = (Transfer.payer_ref, Transfer.payee_ref, Transfer.amount_paise, Transfer.moved_at)
    transfer = (
        insert(Transfer)
        .from_select(
            [Transfer.decision_id, *money],
            select(decision.c.id, *_values(*money)).where(bindparam("money_moves", type_=Boolean)),
        )
        .cte("transfer")
    )
    return select(decision.c.id).add_cte(case, transfer)


# Built once, because building them again for every payment takes noticeable time.
SAVE_CUSTOMER = _save_reference(Customer, insert(Customer))
SAVE_EVENT = _save_event()
SAVE_DECISION = _save_decision()
RULES = enabled_rules(bindparam("type", type_=Text))


class IdempotencyConflictError(Exception):
    """The key was already used for a different request."""


async def decide(
    session: AsyncSession,
    counters: Counters,
    api_key_id: UUID,
    idempotency_key: str,
    request: DecisionRequest,
    *,
    decide_hours: int,
) -> Decision:
    """Score one event and save everything about it together.

    A repeat of the same request returns the first decision. Staff have decide_hours to say whether
    a held payment can go ahead.
    """
    started = time.perf_counter()
    request_hash = hashlib.sha256(request.model_dump_json().encode()).hexdigest()
    payment = request if isinstance(request, PaymentEvent) else None
    values = {
        "api_key_id": api_key_id,
        "idempotency_key": idempotency_key,
        "request_hash": request_hash,
        "type": request.type,
        "amount_paise": payment.amount_paise if payment else None,
        "payee_ref": payment.payee_id if payment else None,
        "promo_code": request.promo_code if isinstance(request, PromoEvent) else None,
        "login_success": request.success if isinstance(request, LoginEvent) else None,
        "ip": str(request.ip) if request.ip else None,
        "occurred_at": request.occurred_at,
    }
    # Straight to the connection, because objects that keep track of changes would take longer.
    connection = await session.connection()
    saved = (
        await connection.execute(
            SAVE_EVENT,
            {"customer_ref": request.customer_id, "device_ref": request.device_id, **values},
        )
    ).one()
    if saved.event_id is None:
        await session.rollback()
        return await _earlier_decision(session, api_key_id, idempotency_key, request_hash)
    event = Event(
        id=saved.event_id,
        customer_id=saved.customer_id,
        device_id=saved.device_id,
        received_at=saved.received_at,
        **values,
    )

    device_age = (event.received_at - saved.first_seen_at).total_seconds() / 3600
    facts: Facts = {
        FieldName.DEVICE_AGE_HOURS: round(max(device_age, 0), 2),
        **await counters.count(session, event),
    }
    stopped = False
    if payment:
        facts[FieldName.AMOUNT_PAISE] = payment.amount_paise
        looked_up = await look_up_payment(connection, event, request.customer_id)
        facts |= looked_up.facts
        stopped = looked_up.stopped
        rules = looked_up.rules
    else:
        rules = (await connection.execute(RULES, {"type": request.type})).scalar_one()

    outcome, reasons = PAYMENTS_STOPPED if stopped else evaluate(read_rules(rules), facts)
    decision = Decision(
        event_id=event.id,
        outcome=outcome,
        reasons=reasons,
        facts=facts,
        latency_ms=round((time.perf_counter() - started) * 1000, 2),
    )
    decision.id = (
        await connection.execute(
            SAVE_DECISION,
            {
                "event_id": event.id,
                "outcome": outcome,
                "reasons": reasons,
                "facts": facts,
                "latency_ms": decision.latency_ms,
                "customer_id": event.customer_id,
                # If the customer asked for the block, there is nothing to review.
                "needs_review": bool(payment) and outcome in NEEDS_REVIEW and not stopped,
                "decide_by": event.received_at + timedelta(hours=decide_hours)
                if outcome == Outcome.HOLD
                else None,
                # Paying yourself moves nothing.
                "money_moves": bool(payment)
                and outcome in MONEY_MOVES
                and event.payee_ref != request.customer_id,
                "payer_ref": request.customer_id,
                "payee_ref": event.payee_ref,
                "amount_paise": event.amount_paise,
                "moved_at": event.received_at,
            },
        )
    ).scalar_one()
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
