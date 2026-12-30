from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, String, UniqueConstraint, func, text, true
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAt, UuidPk, one_of
from app.models.enums import EventType, Outcome, RuleCategory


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
    created_at: Mapped[CreatedAt]
