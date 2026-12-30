"""made-up history

Revision ID: b81f6d0c92e5
Revises: 3fa8c07b51de
Create Date: 2026-12-30 23:58:00

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b81f6d0c92e5"
down_revision: str | Sequence[str] | None = "3fa8c07b51de"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.alter_column("decisions", "latency_ms", existing_type=sa.Float(), nullable=True)
    op.create_check_constraint(
        op.f("ck_decisions_decided"), "decisions", "latency_ms IS NOT NULL OR facts = '{}'"
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(op.f("ck_decisions_decided"), "decisions", type_="check")
    op.execute("UPDATE decisions SET latency_ms = 0 WHERE latency_ms IS NULL")
    op.alter_column("decisions", "latency_ms", existing_type=sa.Float(), nullable=False)
