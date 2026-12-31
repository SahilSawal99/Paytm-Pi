"""AI summaries

Revision ID: e6a31f58d0c7
Revises: b27d85c0e914
Create Date: 2027-01-03 09:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e6a31f58d0c7"
down_revision: str | Sequence[str] | None = "b27d85c0e914"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "ai_summaries",
        sa.Column("id", sa.Uuid(), server_default=sa.text("uuidv7()"), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("requested_by", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("claimed_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("requests", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("input_tokens", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("output_tokens", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("model", sa.String(length=100), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "content", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True
        ),
        sa.Column("problem", sa.String(length=20), nullable=True),
        sa.Column("case_ids", postgresql.ARRAY(sa.Uuid()), nullable=True),
        sa.Column(
            "names", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True
        ),
        sa.CheckConstraint(
            "problem IN ('nothing_open', 'private_data', 'limit_reached', 'key_refused', 'request_refused', 'unreachable', 'declined', 'check_failed', 'too_late')",
            name=op.f("ck_ai_summaries_problem"),
        ),
        sa.CheckConstraint(
            "(finished_at IS NULL) = (content IS NULL AND problem IS NULL) AND (content IS NULL OR problem IS NULL)",
            name=op.f("ck_ai_summaries_result"),
        ),
        sa.CheckConstraint(
            "(content IS NULL) = (case_ids IS NULL) AND (content IS NULL) = (names IS NULL)",
            name=op.f("ck_ai_summaries_about"),
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"], ["customers.id"], name=op.f("fk_ai_summaries_customer_id_customers")
        ),
        sa.ForeignKeyConstraint(
            ["requested_by"], ["users.id"], name=op.f("fk_ai_summaries_requested_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_summaries")),
    )
    op.create_index(
        op.f("ix_ai_summaries_created_at"), "ai_summaries", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_ai_summaries_customer_id_created_at"),
        "ai_summaries",
        ["customer_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "uq_ai_summaries_waiting",
        "ai_summaries",
        ["customer_id"],
        unique=True,
        postgresql_where=sa.text("finished_at IS NULL"),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("ai_summaries")
