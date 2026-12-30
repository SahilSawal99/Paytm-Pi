"""temporary passwords and old keys

Revision ID: e5a17c90d2b8
Revises: d4e80b3c61f7
Create Date: 2026-12-30 23:59:40

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e5a17c90d2b8"
down_revision: str | Sequence[str] | None = "d4e80b3c61f7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # Empty for everyone who is there already, so nothing changes for them.
    op.add_column(
        "users", sa.Column("password_expires_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("api_keys", sa.Column("old_key_hash", sa.String(length=64), nullable=True))
    op.add_column("api_keys", sa.Column("old_key_until", sa.DateTime(timezone=True), nullable=True))
    op.create_unique_constraint(op.f("uq_api_keys_old_key_hash"), "api_keys", ["old_key_hash"])
    op.create_check_constraint(
        op.f("ck_api_keys_old_key"),
        "api_keys",
        "(old_key_hash IS NULL) = (old_key_until IS NULL)",
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(op.f("ck_api_keys_old_key"), "api_keys", type_="check")
    op.drop_constraint(op.f("uq_api_keys_old_key_hash"), "api_keys", type_="unique")
    op.drop_column("api_keys", "old_key_until")
    op.drop_column("api_keys", "old_key_hash")
    op.drop_column("users", "password_expires_at")
