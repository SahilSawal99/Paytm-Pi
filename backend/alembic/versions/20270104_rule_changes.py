"""changes to rules that another admin approves

Revision ID: a94c2e7d1b36
Revises: e6a31f58d0c7
Create Date: 2027-01-04 09:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a94c2e7d1b36"
down_revision: str | Sequence[str] | None = "e6a31f58d0c7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("rule_versions", sa.Column("reason", sa.String(length=300), nullable=True))
    op.create_table(
        "rule_changes",
        sa.Column("id", sa.Uuid(), server_default=sa.text("uuidv7()"), nullable=False),
        sa.Column("rule_id", sa.Uuid(), nullable=False),
        sa.Column("rule_version", sa.Integer(), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("reason", sa.String(length=300), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("asked_by", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("applied_first", sa.Boolean(), nullable=False),
        sa.Column("applied_version", sa.Integer(), nullable=True),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("note", sa.String(length=300), nullable=True),
        sa.Column("maybe_one_person", sa.Boolean(), nullable=True),
        sa.CheckConstraint(
            "status IN ('waiting', 'unapproved', 'approved', 'rejected', 'withdrawn', 'outdated', 'left', 'expired')",
            name=op.f("ck_rule_changes_status"),
        ),
        sa.CheckConstraint("decided_by <> asked_by", name=op.f("ck_rule_changes_another_admin")),
        sa.CheckConstraint(
            "(status IN ('approved', 'rejected')) = (decided_by IS NOT NULL)",
            name=op.f("ck_rule_changes_decided"),
        ),
        sa.CheckConstraint(
            "(status IN ('waiting', 'unapproved')) = (closed_at IS NULL)",
            name=op.f("ck_rule_changes_closed"),
        ),
        sa.CheckConstraint(
            "(status IN ('approved', 'unapproved')) = (applied_version IS NOT NULL)",
            name=op.f("ck_rule_changes_applied"),
        ),
        sa.CheckConstraint(
            "(status = 'rejected') = (note IS NOT NULL)", name=op.f("ck_rule_changes_note")
        ),
        sa.CheckConstraint(
            "(decided_by IS NULL) = (maybe_one_person IS NULL)",
            name=op.f("ck_rule_changes_maybe_one_person"),
        ),
        sa.ForeignKeyConstraint(
            ["asked_by"], ["users.id"], name=op.f("fk_rule_changes_asked_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["decided_by"], ["users.id"], name=op.f("fk_rule_changes_decided_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["rule_id"], ["rules.id"], name=op.f("fk_rule_changes_rule_id_rules")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rule_changes")),
        sa.UniqueConstraint(
            "rule_id", "applied_version", name=op.f("uq_rule_changes_rule_id_applied_version")
        ),
    )
    op.create_index(
        "uq_rule_changes_waiting",
        "rule_changes",
        ["rule_id"],
        unique=True,
        postgresql_where=sa.text("status = 'waiting'"),
    )


def downgrade() -> None:
    """Downgrade schema. The changes that count stay in the rules and their versions."""
    op.drop_table("rule_changes")
    op.drop_column("rule_versions", "reason")
