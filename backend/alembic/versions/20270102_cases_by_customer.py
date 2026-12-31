"""cases by customer

Revision ID: b27d85c0e914
Revises: 9c1f4e6a2d70
Create Date: 2027-01-02 09:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b27d85c0e914"
down_revision: str | Sequence[str] | None = "9c1f4e6a2d70"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("cases", sa.Column("customer_id", sa.Uuid(), nullable=True))
    op.execute(
        """
        UPDATE cases SET customer_id = events.customer_id
        FROM decisions JOIN events ON events.id = decisions.event_id
        WHERE decisions.id = cases.decision_id
        """
    )
    op.alter_column("cases", "customer_id", nullable=False)
    op.create_foreign_key(
        op.f("fk_cases_customer_id_customers"), "cases", "customers", ["customer_id"], ["id"]
    )
    op.create_index(op.f("ix_cases_customer_id_created_at"), "cases", ["customer_id", "created_at"])

    op.create_table(
        "case_holders",
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("taken_by", sa.Uuid(), nullable=False),
        sa.Column("taken_until", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["customer_id"], ["customers.id"], name=op.f("fk_case_holders_customer_id_customers")
        ),
        sa.ForeignKeyConstraint(
            ["taken_by"], ["users.id"], name=op.f("fk_case_holders_taken_by_users")
        ),
        sa.PrimaryKeyConstraint("customer_id", name=op.f("pk_case_holders")),
    )
    # If two people have cases of the same customer, the one who took theirs last keeps them all.
    op.execute(
        """
        INSERT INTO case_holders (customer_id, taken_by, taken_until)
        SELECT DISTINCT ON (customer_id) customer_id, taken_by, taken_until
        FROM cases
        WHERE status = 'open' AND taken_until > now()
        ORDER BY customer_id, taken_until DESC
        """
    )
    op.drop_constraint(op.f("ck_cases_taken"), "cases", type_="check")
    op.drop_column("cases", "taken_until")
    op.drop_column("cases", "taken_by")


def downgrade() -> None:
    """Downgrade schema."""
    op.add_column("cases", sa.Column("taken_by", sa.Uuid(), nullable=True))
    op.add_column("cases", sa.Column("taken_until", sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key(op.f("fk_cases_taken_by_users"), "cases", "users", ["taken_by"], ["id"])
    op.execute(
        """
        UPDATE cases SET taken_by = h.taken_by, taken_until = h.taken_until
        FROM case_holders h
        WHERE h.customer_id = cases.customer_id AND cases.status = 'open'
        """
    )
    op.create_check_constraint(
        op.f("ck_cases_taken"),
        "cases",
        "(taken_by IS NULL) = (taken_until IS NULL) AND (status = 'open' OR taken_by IS NULL)",
    )
    op.drop_table("case_holders")
    op.drop_index(op.f("ix_cases_customer_id_created_at"), table_name="cases")
    op.drop_constraint(op.f("fk_cases_customer_id_customers"), "cases", type_="foreignkey")
    op.drop_column("cases", "customer_id")
