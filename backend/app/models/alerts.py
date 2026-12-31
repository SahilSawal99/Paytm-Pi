from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, Index, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAt, UuidPk, one_of
from app.models.enums import AlertKind


class Alert(Base):
    """Something that needs a person. Saved first and then sent to Slack, so none gets lost."""

    __tablename__ = "alerts"
    __table_args__ = (
        CheckConstraint(one_of("kind", AlertKind), name="kind"),
        Index(None, "created_at"),
    )

    id: Mapped[UuidPk]
    kind: Mapped[str] = mapped_column(String(30))
    # As sent to Slack, so without full account IDs, staff names, notes or amounts.
    message: Mapped[str] = mapped_column(Text)
    # What it is about, for the dashboard. Has IDs of rows instead of account IDs.
    details: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[CreatedAt]
    # Empty until Slack has accepted it.
    sent_at: Mapped[datetime | None]
