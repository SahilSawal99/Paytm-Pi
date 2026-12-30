"""checks not passed

Revision ID: d4e80b3c61f7
Revises: c27d94a5f0e3
Create Date: 2026-12-30 23:59:30

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d4e80b3c61f7"
down_revision: str | Sequence[str] | None = "c27d94a5f0e3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "customers", sa.Column("checks_cleared_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("extra_checks", sa.Column("customer_id", sa.Uuid(), nullable=True))
    op.execute("""
        UPDATE extra_checks x SET customer_id = e.customer_id
        FROM decisions d JOIN events e ON e.id = d.event_id
        WHERE d.id = x.decision_id
    """)
    op.alter_column("extra_checks", "customer_id", nullable=False)
    op.create_foreign_key(
        op.f("fk_extra_checks_customer_id_customers"),
        "extra_checks",
        "customers",
        ["customer_id"],
        ["id"],
    )
    op.create_index(
        op.f("ix_extra_checks_customer_id_created_at"),
        "extra_checks",
        ["customer_id", "created_at"],
    )
    # As if this version had been there all along.
    op.execute("""
        UPDATE customers SET checks_cleared_at = cleared.at
        FROM (
            SELECT customer_id, max(at) AS at
            FROM (
                SELECT customer_id, created_at AS at FROM extra_checks WHERE result = 'passed'
                UNION ALL
                SELECT e.customer_id, c.resolved_at
                FROM cases c
                JOIN decisions d ON d.id = c.decision_id
                JOIN events e ON e.id = d.event_id
                WHERE c.status = 'approved'
            ) each_time
            GROUP BY customer_id
        ) cleared
        WHERE customers.id = cleared.customer_id
    """)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f("ix_extra_checks_customer_id_created_at"), table_name="extra_checks")
    op.drop_constraint(
        op.f("fk_extra_checks_customer_id_customers"), "extra_checks", type_="foreignkey"
    )
    op.drop_column("extra_checks", "customer_id")
    op.drop_column("customers", "checks_cleared_at")
