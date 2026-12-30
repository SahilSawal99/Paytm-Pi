"""mule account rules

Revision ID: 5d0e7c3b81f2
Revises: 92c58c46a9cb
Create Date: 2026-12-30 19:05:00

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "5d0e7c3b81f2"
down_revision: str | Sequence[str] | None = "92c58c46a9cb"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BEFORE = "category IN ('account_takeover', 'promo_abuse', 'transaction_fraud')"
AFTER = "category IN ('account_takeover', 'promo_abuse', 'transaction_fraud', 'mule_account')"


def upgrade() -> None:
    """Upgrade schema."""
    op.drop_constraint(op.f("ck_rules_category"), "rules", type_="check")
    op.create_check_constraint(op.f("ck_rules_category"), "rules", AFTER)
    op.create_index(
        op.f("ix_events_payee_ref"),
        "events",
        ["payee_ref"],
        unique=False,
        postgresql_where=sa.text("payee_ref IS NOT NULL"),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(
        op.f("ix_events_payee_ref"),
        table_name="events",
        postgresql_where=sa.text("payee_ref IS NOT NULL"),
    )
    op.drop_constraint(op.f("ck_rules_category"), "rules", type_="check")
    # The rules themselves keep working, so they move to the closest older category.
    op.execute("UPDATE rules SET category = 'transaction_fraud' WHERE category = 'mule_account'")
    op.create_check_constraint(op.f("ck_rules_category"), "rules", BEFORE)
