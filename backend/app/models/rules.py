from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    func,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAt, UuidPk, one_of
from app.models.enums import EventType, Outcome, RuleCategory, RuleChangeStatus

MAX_REASON = 300


class Rule(Base):
    __tablename__ = "rules"
    __table_args__ = (
        CheckConstraint(one_of("category", RuleCategory), name="category"),
        CheckConstraint(one_of("event_type", EventType), name="event_type"),
        CheckConstraint(one_of("outcome", Outcome), name="outcome"),
        CheckConstraint("version > 0", name="version_positive"),
    )

    id: Mapped[UuidPk]
    name: Mapped[str] = mapped_column(String(100), unique=True)
    category: Mapped[str] = mapped_column(String(30))
    event_type: Mapped[str] = mapped_column(String(20))
    condition: Mapped[dict[str, Any]] = mapped_column(JSONB)
    outcome: Mapped[str] = mapped_column(String(20))
    enabled: Mapped[bool] = mapped_column(server_default=true())
    version: Mapped[int] = mapped_column(server_default=text("1"))
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now())


class RuleVersion(Base):
    """A full copy of a rule at each version. changed_by is empty for seeded rules."""

    __tablename__ = "rule_versions"
    __table_args__ = (UniqueConstraint("rule_id", "version"),)

    id: Mapped[UuidPk]
    rule_id: Mapped[UUID] = mapped_column(ForeignKey("rules.id"))
    version: Mapped[int]
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    changed_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    # Why, in their words.
    reason: Mapped[str | None] = mapped_column(String(MAX_REASON))
    created_at: Mapped[CreatedAt]


class RuleChange(Base):
    """A change that another admin has to approve, before or after it counts. The rule itself knows
    nothing of the ones that wait."""

    __tablename__ = "rule_changes"
    __table_args__ = (
        UniqueConstraint("rule_id", "applied_version"),
        CheckConstraint(one_of("status", RuleChangeStatus), name="status"),
        CheckConstraint("decided_by <> asked_by", name="another_admin"),
        CheckConstraint(
            "(status IN ('approved', 'rejected')) = (decided_by IS NOT NULL)", name="decided"
        ),
        CheckConstraint(
            "(status IN ('waiting', 'unapproved')) = (closed_at IS NULL)", name="closed"
        ),
        CheckConstraint(
            "(status IN ('approved', 'unapproved')) = (applied_version IS NOT NULL)",
            name="applied",
        ),
        CheckConstraint("(status = 'rejected') = (note IS NOT NULL)", name="note"),
        CheckConstraint(
            "(decided_by IS NULL) = (maybe_one_person IS NULL)", name="maybe_one_person"
        ),
        Index(
            "uq_rule_changes_waiting",
            "rule_id",
            unique=True,
            postgresql_where=text("status = 'waiting'"),
        ),
    )

    id: Mapped[UuidPk]
    rule_id: Mapped[UUID] = mapped_column(ForeignKey("rules.id"))
    # The version it changes. It can't be approved for any other.
    rule_version: Mapped[int]
    # The whole rule as it will be, like in RuleVersion.
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    reason: Mapped[str] = mapped_column(String(MAX_REASON))
    status: Mapped[str] = mapped_column(String(20))
    asked_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[CreatedAt]
    # In an emergency, a change counts first and is looked at afterwards.
    applied_first: Mapped[bool]
    applied_version: Mapped[int | None]
    # Empty if it ended without another admin.
    decided_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    closed_at: Mapped[datetime | None]
    # Why it was rejected.
    note: Mapped[str | None] = mapped_column(String(MAX_REASON))
    # Whether one person may have used both accounts, because they gave someone their password.
    maybe_one_person: Mapped[bool | None]
