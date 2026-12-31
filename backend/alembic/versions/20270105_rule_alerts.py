"""alerts about changes to rules

Revision ID: c5d80f3b9e27
Revises: a94c2e7d1b36
Create Date: 2027-01-05 09:00:00

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c5d80f3b9e27"
down_revision: str | Sequence[str] | None = "a94c2e7d1b36"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KIND = "ck_alerts_kind"


def upgrade() -> None:
    """Upgrade schema."""
    op.drop_constraint(op.f(KIND), "alerts", type_="check")
    op.create_check_constraint(
        op.f(KIND),
        "alerts",
        "kind IN ('many_stopped', 'kill_switch', 'cases_waiting', 'rule_waiting', 'rule_applied')",
    )


def downgrade() -> None:
    """Downgrade schema. The older version can't show the alerts about rules."""
    op.execute("DELETE FROM alerts WHERE kind IN ('rule_waiting', 'rule_applied')")
    op.drop_constraint(op.f(KIND), "alerts", type_="check")
    op.create_check_constraint(
        op.f(KIND), "alerts", "kind IN ('many_stopped', 'kill_switch', 'cases_waiting')"
    )
