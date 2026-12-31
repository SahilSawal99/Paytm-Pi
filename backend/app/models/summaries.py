from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Uuid, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAt, UuidPk, one_of
from app.models.enums import SummaryProblem


class AiSummary(Base):
    """What Claude wrote about a customer's open cases. Added when staff ask for it, and finished by
    app/summaries.py.
    """

    __tablename__ = "ai_summaries"
    __table_args__ = (
        CheckConstraint(one_of("problem", SummaryProblem), name="problem"),
        CheckConstraint(
            "(finished_at IS NULL) = (content IS NULL AND problem IS NULL)"
            " AND (content IS NULL OR problem IS NULL)",
            name="result",
        ),
        CheckConstraint(
            "(content IS NULL) = (case_ids IS NULL) AND (content IS NULL) = (names IS NULL)",
            name="about",
        ),
        Index(None, "customer_id", "created_at"),
        # Counts the requests of the last 24 hours.
        Index(None, "created_at"),
        # Only one at a time for each customer, whoever asks.
        Index(
            "uq_ai_summaries_waiting",
            "customer_id",
            unique=True,
            postgresql_where=text("finished_at IS NULL"),
        ),
    )

    id: Mapped[UuidPk]
    customer_id: Mapped[UUID] = mapped_column(ForeignKey("customers.id"))
    requested_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[CreatedAt]
    # Until then, nobody else works on it.
    claimed_until: Mapped[datetime | None]
    # How many were sent to Claude, counted before each of them. Every one may cost money.
    requests: Mapped[int] = mapped_column(server_default=text("0"))
    input_tokens: Mapped[int] = mapped_column(server_default=text("0"))
    output_tokens: Mapped[int] = mapped_column(server_default=text("0"))
    model: Mapped[str | None] = mapped_column(String(100))
    finished_at: Mapped[datetime | None]
    # Either what Claude wrote, or why there is nothing.
    content: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    problem: Mapped[str | None] = mapped_column(String(20))
    # All of the customer's open cases at that moment. With others, the summary is out of date.
    case_ids: Mapped[list[UUID] | None] = mapped_column(ARRAY(Uuid))
    # Who "payee A" is. Claude never gets this.
    names: Mapped[dict[str, str] | None] = mapped_column(JSONB(none_as_null=True))
