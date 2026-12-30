"""extra checks

Revision ID: c27d94a5f0e3
Revises: b81f6d0c92e5
Create Date: 2026-12-30 23:59:00

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c27d94a5f0e3"
down_revision: str | Sequence[str] | None = "b81f6d0c92e5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "extra_checks",
        sa.Column("decision_id", sa.Uuid(), nullable=False),
        sa.Column("result", sa.String(length=20), nullable=False),
        sa.Column("went_ahead", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "result IN ('passed', 'failed', 'no_answer')", name=op.f("ck_extra_checks_result")
        ),
        sa.CheckConstraint(
            "result = 'passed' OR NOT went_ahead", name=op.f("ck_extra_checks_went_ahead")
        ),
        sa.ForeignKeyConstraint(
            ["decision_id"], ["decisions.id"], name=op.f("fk_extra_checks_decision_id_decisions")
        ),
        sa.PrimaryKeyConstraint("decision_id", name=op.f("pk_extra_checks")),
    )


def downgrade() -> None:
    """Downgrade schema."""
    # Older versions count every extra check as passed.
    op.execute("""
        INSERT INTO transfers (decision_id, payer_ref, payee_ref, amount_paise, moved_at)
        SELECT d.id, c.external_ref, e.payee_ref, e.amount_paise, e.received_at
        FROM extra_checks x
        JOIN decisions d ON d.id = x.decision_id
        JOIN events e ON e.id = d.event_id
        JOIN customers c ON c.id = e.customer_id
        WHERE NOT x.went_ahead AND e.payee_ref <> c.external_ref
    """)
    op.drop_table("extra_checks")
