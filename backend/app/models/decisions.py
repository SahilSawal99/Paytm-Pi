from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAt, UuidPk, one_of
from app.models.enums import CaseStatus, Outcome, PaymentVerdict, ReviewSource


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


class Case(Base):
    """A held or blocked payment waiting for, or resolved by, an analyst."""

    __tablename__ = "cases"
    __table_args__ = (
        CheckConstraint(one_of("status", CaseStatus), name="status"),
        CheckConstraint(
            "(status = 'open') = (resolved_by IS NULL)"
            " AND (status = 'open') = (resolved_at IS NULL)",
            name="resolution",
        ),
        Index(None, "status", "created_at"),
    )

    id: Mapped[UuidPk]
    decision_id: Mapped[UUID] = mapped_column(ForeignKey("decisions.id"), unique=True)
    status: Mapped[str] = mapped_column(String(20), server_default=text("'open'"))
    resolved_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    resolved_at: Mapped[datetime | None]
    created_at: Mapped[CreatedAt]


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
    )

    id: Mapped[UuidPk]
    decision_id: Mapped[UUID] = mapped_column(ForeignKey("decisions.id"))
    verdict: Mapped[str] = mapped_column(String(20))
    source: Mapped[str] = mapped_column(String(20))
    note: Mapped[str | None] = mapped_column(Text)
    reviewed_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[CreatedAt]
