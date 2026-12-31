from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAt, UuidPk, one_of
from app.models.enums import CaseStatus, CheckResult, Outcome, PaymentVerdict, ReviewSource


class Decision(Base):
    """The engine's answer for one event. Never changed after it is written."""

    __tablename__ = "decisions"
    __table_args__ = (
        CheckConstraint(one_of("outcome", Outcome), name="outcome"),
        CheckConstraint("latency_ms IS NOT NULL OR facts = '{}'", name="decided"),
        Index(None, "created_at"),
        Index(None, "outcome", "created_at"),
    )

    id: Mapped[UuidPk]
    event_id: Mapped[UUID] = mapped_column(ForeignKey("events.id"), unique=True)
    outcome: Mapped[str] = mapped_column(String(20))
    reasons: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    facts: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # Empty for made-up history, which RiskShield never decided on. Such a decision has no facts.
    latency_ms: Mapped[float | None]
    created_at: Mapped[CreatedAt]


class ExtraCheck(Base):
    """How the extra check of a challenged payment ended, once the client has said so."""

    __tablename__ = "extra_checks"
    __table_args__ = (
        CheckConstraint(one_of("result", CheckResult), name="result"),
        CheckConstraint("result = 'passed' OR NOT went_ahead", name="went_ahead"),
        # Finds a customer's recent ones, for each payment they make.
        Index(None, "customer_id", "created_at"),
    )

    decision_id: Mapped[UUID] = mapped_column(ForeignKey("decisions.id"), primary_key=True)
    # The one who made the payment. Repeated here, because finding it takes two more tables.
    customer_id: Mapped[UUID] = mapped_column(ForeignKey("customers.id"))
    result: Mapped[str] = mapped_column(String(20))
    # No if the customer stopped their payments during the check, even if it was passed.
    went_ahead: Mapped[bool]
    # Not now(), for the same reason as in PaymentStop.
    created_at: Mapped[datetime] = mapped_column(server_default=text("clock_timestamp()"))


class Case(Base):
    """A held or blocked payment waiting for, or resolved by, an analyst.

    Only a held one can still go ahead, and only until decide_by. The payment system asks what was
    decided: see held_payments.py.
    """

    __tablename__ = "cases"
    __table_args__ = (
        CheckConstraint(
            one_of("status", (CaseStatus.OPEN, CaseStatus.APPROVED, CaseStatus.REJECTED)),
            name="status",
        ),
        CheckConstraint(
            "(status = 'open') = (resolved_by IS NULL)"
            " AND (status = 'open') = (resolved_at IS NULL)",
            name="resolution",
        ),
        CheckConstraint(
            "(answered_at IS NULL) = (go_ahead IS NULL)"
            " AND (go_ahead IS NULL OR decide_by IS NOT NULL)"
            " AND (go_ahead IS NOT TRUE OR status = 'approved')",
            name="answer",
        ),
        Index(None, "status", "created_at"),
        Index(None, "customer_id", "created_at"),
        # Finds what the payment system still has to be told: see messages.py.
        Index(
            "ix_cases_not_asked_about",
            text("COALESCE(resolved_at, decide_by)"),
            postgresql_where=text("decide_by IS NOT NULL AND answered_at IS NULL"),
        ),
    )

    id: Mapped[UuidPk]
    decision_id: Mapped[UUID] = mapped_column(ForeignKey("decisions.id"), unique=True)
    # The one who made the payment. Repeated here, because finding it takes two more tables.
    customer_id: Mapped[UUID] = mapped_column(ForeignKey("customers.id"))
    status: Mapped[str] = mapped_column(String(20), server_default=text("'open'"))
    resolved_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    resolved_at: Mapped[datetime | None]
    # When the payment system stops waiting. Empty after a block, because that payment is over.
    decide_by: Mapped[datetime | None]
    # The first final answer that the payment system got, and whether it may send the money.
    answered_at: Mapped[datetime | None]
    go_ahead: Mapped[bool | None]
    created_at: Mapped[CreatedAt]


class CaseHolder(Base):
    """Who is working on a customer's open cases, also those that are still to come. Only until
    then, and only while they can sign in: see is_holder() in cases.py.
    """

    __tablename__ = "case_holders"

    customer_id: Mapped[UUID] = mapped_column(ForeignKey("customers.id"), primary_key=True)
    taken_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    taken_until: Mapped[datetime]


class CaseMessage(Base):
    """Telling the payment system that it can ask about a held payment. Added with the first try."""

    __tablename__ = "case_messages"
    __table_args__ = (CheckConstraint("tries > 0", name="tries"),)

    case_id: Mapped[UUID] = mapped_column(ForeignKey("cases.id"), primary_key=True)
    tries: Mapped[int] = mapped_column(server_default=text("1"))
    next_try_at: Mapped[datetime]
    # Empty until the payment system has accepted it.
    sent_at: Mapped[datetime | None]


class CaseNote(Base):
    __tablename__ = "case_notes"
    __table_args__ = (Index(None, "case_id", "created_at"),)

    id: Mapped[UuidPk]
    case_id: Mapped[UUID] = mapped_column(ForeignKey("cases.id"))
    author_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[CreatedAt]


class PaymentReview(Base):
    """A verdict on a payment, for measuring decisions. The latest one, by ID, counts."""

    __tablename__ = "payment_reviews"
    __table_args__ = (
        CheckConstraint(one_of("verdict", PaymentVerdict), name="verdict"),
        CheckConstraint(one_of("source", ReviewSource), name="source"),
        CheckConstraint("(source = 'client') = (reviewed_by IS NULL)", name="reviewer"),
        # A case has notes of its own.
        CheckConstraint("(source = 'staff') = (note IS NOT NULL)", name="note"),
        Index(None, "decision_id", "id"),
        # Finds recent fraud from a device, for each payment it sends.
        Index(None, "device_id", "verdict", "created_at"),
    )

    id: Mapped[UuidPk]
    decision_id: Mapped[UUID] = mapped_column(ForeignKey("decisions.id"))
    # The one the payment came from. Repeated here, because finding it takes two more tables.
    device_id: Mapped[UUID] = mapped_column(ForeignKey("devices.id"))
    verdict: Mapped[str] = mapped_column(String(20))
    source: Mapped[str] = mapped_column(String(20))
    note: Mapped[str | None] = mapped_column(Text)
    reviewed_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[CreatedAt]
