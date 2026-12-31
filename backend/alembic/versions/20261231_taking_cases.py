"""taking cases

Revision ID: 8b2e6f41a9c3
Revises: 3c8f5d10b7e4
Create Date: 2026-12-31 15:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "8b2e6f41a9c3"
down_revision: str | Sequence[str] | None = "3c8f5d10b7e4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("cases", sa.Column("taken_by", sa.Uuid(), nullable=True))
    op.add_column("cases", sa.Column("taken_until", sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key(op.f("fk_cases_taken_by_users"), "cases", "users", ["taken_by"], ["id"])
    op.create_check_constraint(
        op.f("ck_cases_taken"),
        "cases",
        "(taken_by IS NULL) = (taken_until IS NULL) AND (status = 'open' OR taken_by IS NULL)",
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(op.f("ck_cases_taken"), "cases", type_="check")
    op.drop_constraint(op.f("fk_cases_taken_by_users"), "cases", type_="foreignkey")
    op.drop_column("cases", "taken_until")
    op.drop_column("cases", "taken_by")
