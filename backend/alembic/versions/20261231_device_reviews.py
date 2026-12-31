"""device reviews

Revision ID: d47a0c9e65b1
Revises: 8b2e6f41a9c3
Create Date: 2026-12-31 18:30:00

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d47a0c9e65b1"
down_revision: str | Sequence[str] | None = "8b2e6f41a9c3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "device_reviews",
        sa.Column("id", sa.Uuid(), server_default=sa.text("uuidv7()"), nullable=False),
        sa.Column("device_id", sa.Uuid(), nullable=False),
        sa.Column("verdict", sa.String(length=20), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("reviewed_by", sa.Uuid(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(verdict = 'cleared') = (expires_at IS NOT NULL)",
            name=op.f("ck_device_reviews_expiry"),
        ),
        sa.CheckConstraint(
            "verdict IN ('fraud', 'cleared')", name=op.f("ck_device_reviews_verdict")
        ),
        sa.ForeignKeyConstraint(
            ["device_id"], ["devices.id"], name=op.f("fk_device_reviews_device_id_devices")
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by"], ["users.id"], name=op.f("fk_device_reviews_reviewed_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_device_reviews")),
    )
    op.create_index(
        op.f("ix_device_reviews_device_id_created_at"),
        "device_reviews",
        ["device_id", "created_at"],
        unique=False,
    )

    op.add_column("payment_reviews", sa.Column("device_id", sa.Uuid(), nullable=True))
    op.execute(
        """
        UPDATE payment_reviews SET device_id = events.device_id
        FROM decisions JOIN events ON events.id = decisions.event_id
        WHERE decisions.id = payment_reviews.decision_id
        """
    )
    op.alter_column("payment_reviews", "device_id", nullable=False)
    op.create_foreign_key(
        op.f("fk_payment_reviews_device_id_devices"),
        "payment_reviews",
        "devices",
        ["device_id"],
        ["id"],
    )
    op.create_index(
        op.f("ix_payment_reviews_device_id_verdict_created_at"),
        "payment_reviews",
        ["device_id", "verdict", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(
        op.f("ix_payment_reviews_device_id_verdict_created_at"), table_name="payment_reviews"
    )
    op.drop_constraint(
        op.f("fk_payment_reviews_device_id_devices"), "payment_reviews", type_="foreignkey"
    )
    op.drop_column("payment_reviews", "device_id")
    op.drop_index(op.f("ix_device_reviews_device_id_created_at"), table_name="device_reviews")
    op.drop_table("device_reviews")
