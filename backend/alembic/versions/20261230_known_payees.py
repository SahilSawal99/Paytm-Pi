"""known payees

Revision ID: 3fa8c07b51de
Revises: e94b1d6a27c3
Create Date: 2026-12-30 23:55:00

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "3fa8c07b51de"
down_revision: str | Sequence[str] | None = "e94b1d6a27c3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_index(
        op.f("ix_transfers_payer_ref_payee_ref_moved_at"),
        "transfers",
        ["payer_ref", "payee_ref", "moved_at"],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f("ix_transfers_payer_ref_payee_ref_moved_at"), table_name="transfers")
