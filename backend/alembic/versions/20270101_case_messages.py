"""messages to the payment system

Revision ID: 9c1f4e6a2d70
Revises: 5e93b7d1c2a8
Create Date: 2027-01-01 09:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "9c1f4e6a2d70"
down_revision: str | Sequence[str] | None = "5e93b7d1c2a8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "case_messages",
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("tries", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("next_try_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("tries > 0", name=op.f("ck_case_messages_tries")),
        sa.ForeignKeyConstraint(
            ["case_id"], ["cases.id"], name=op.f("fk_case_messages_case_id_cases")
        ),
        sa.PrimaryKeyConstraint("case_id", name=op.f("pk_case_messages")),
    )
    op.create_index(
        "ix_cases_not_asked_about",
        "cases",
        [sa.literal_column("COALESCE(resolved_at, decide_by)")],
        unique=False,
        postgresql_where=sa.text("decide_by IS NOT NULL AND answered_at IS NULL"),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_cases_not_asked_about", table_name="cases")
    op.drop_table("case_messages")
