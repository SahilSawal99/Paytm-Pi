"""payment reviews

Revision ID: 7b2e90d4c1fa
Revises: c41f6a9d7e05
Create Date: 2026-12-30 23:30:00

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "7b2e90d4c1fa"
down_revision: str | Sequence[str] | None = "c41f6a9d7e05"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "payment_reviews",
        sa.Column("id", sa.Uuid(), server_default=sa.text("uuidv7()"), nullable=False),
        sa.Column("decision_id", sa.Uuid(), nullable=False),
        sa.Column("verdict", sa.String(length=20), nullable=False),
        sa.Column("source", sa.String(length=20), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("reviewed_by", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "verdict IN ('fraud', 'genuine')", name=op.f("ck_payment_reviews_verdict")
        ),
        sa.CheckConstraint(
            "source IN ('client', 'staff', 'case')", name=op.f("ck_payment_reviews_source")
        ),
        sa.CheckConstraint(
            "(source = 'client') = (reviewed_by IS NULL)",
            name=op.f("ck_payment_reviews_reviewer"),
        ),
        sa.CheckConstraint(
            "(source = 'staff') = (note IS NOT NULL)", name=op.f("ck_payment_reviews_note")
        ),
        sa.ForeignKeyConstraint(
            ["decision_id"],
            ["decisions.id"],
            name=op.f("fk_payment_reviews_decision_id_decisions"),
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by"], ["users.id"], name=op.f("fk_payment_reviews_reviewed_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payment_reviews")),
    )
    op.create_index(
        op.f("ix_payment_reviews_decision_id_id"),
        "payment_reviews",
        ["decision_id", "id"],
        unique=False,
    )

    # Cases that staff resolved before this table existed.
    op.execute("""
        INSERT INTO payment_reviews (decision_id, verdict, source, reviewed_by, created_at)
        SELECT decision_id, CASE status WHEN 'rejected' THEN 'fraud' ELSE 'genuine' END,
               'case', resolved_by, resolved_at
        FROM cases
        WHERE status <> 'open'
    """)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f("ix_payment_reviews_decision_id_id"), table_name="payment_reviews")
    op.drop_table("payment_reviews")
