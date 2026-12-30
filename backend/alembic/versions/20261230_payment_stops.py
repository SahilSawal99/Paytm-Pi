"""payment stops

Revision ID: e94b1d6a27c3
Revises: 7b2e90d4c1fa
Create Date: 2026-12-30 23:45:00

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e94b1d6a27c3"
down_revision: str | Sequence[str] | None = "7b2e90d4c1fa"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "payment_stops",
        sa.Column("id", sa.Uuid(), server_default=sa.text("uuidv7()"), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("stopped", sa.Boolean(), nullable=False),
        sa.Column("api_key_id", sa.Uuid(), nullable=True),
        sa.Column("changed_by", sa.Uuid(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(api_key_id IS NULL) <> (changed_by IS NULL)",
            name=op.f("ck_payment_stops_one_source"),
        ),
        sa.CheckConstraint(
            "stopped OR changed_by IS NOT NULL", name=op.f("ck_payment_stops_allowed_by_staff")
        ),
        sa.CheckConstraint("stopped = (note IS NULL)", name=op.f("ck_payment_stops_note")),
        sa.ForeignKeyConstraint(
            ["customer_id"], ["customers.id"], name=op.f("fk_payment_stops_customer_id_customers")
        ),
        sa.ForeignKeyConstraint(
            ["api_key_id"], ["api_keys.id"], name=op.f("fk_payment_stops_api_key_id_api_keys")
        ),
        sa.ForeignKeyConstraint(
            ["changed_by"], ["users.id"], name=op.f("fk_payment_stops_changed_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payment_stops")),
    )
    op.create_index(
        op.f("ix_payment_stops_customer_id_id"),
        "payment_stops",
        ["customer_id", "id"],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f("ix_payment_stops_customer_id_id"), table_name="payment_stops")
    op.drop_table("payment_stops")
