"""held payments wait for staff

Revision ID: 5e93b7d1c2a8
Revises: d47a0c9e65b1
Create Date: 2026-12-31 21:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "5e93b7d1c2a8"
down_revision: str | Sequence[str] | None = "d47a0c9e65b1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("cases", sa.Column("decide_by", sa.DateTime(timezone=True), nullable=True))
    op.add_column("cases", sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("cases", sa.Column("go_ahead", sa.Boolean(), nullable=True))
    # Staff have 24 hours, unless .env says otherwise. That is for payments held from now on.
    op.execute(
        """
        UPDATE cases SET decide_by = cases.created_at + interval '24 hours'
        FROM decisions
        WHERE decisions.id = cases.decision_id AND decisions.outcome = 'hold'
        """
    )
    op.create_check_constraint(
        op.f("ck_cases_answer"),
        "cases",
        "(answered_at IS NULL) = (go_ahead IS NULL)"
        " AND (go_ahead IS NULL OR decide_by IS NOT NULL)"
        " AND (go_ahead IS NOT TRUE OR status = 'approved')",
    )
    # Approving a blocked payment used to count its money as sent. Now that only says that it was
    # genuine, because the payment system never sends a blocked payment.
    op.execute(
        """
        DELETE FROM transfers USING decisions
        WHERE decisions.id = transfers.decision_id AND decisions.outcome = 'block'
        """
    )


def downgrade() -> None:
    """Downgrade schema."""
    # As it was: approved payments count as sent, whether they were held or blocked.
    op.execute(
        """
        INSERT INTO transfers (decision_id, payer_ref, payee_ref, amount_paise, moved_at)
        SELECT d.id, c.external_ref, e.payee_ref, e.amount_paise, k.resolved_at
        FROM cases k
        JOIN decisions d ON d.id = k.decision_id
        JOIN events e ON e.id = d.event_id
        JOIN customers c ON c.id = e.customer_id
        WHERE k.status = 'approved' AND e.payee_ref <> c.external_ref
        ON CONFLICT (decision_id) DO NOTHING
        """
    )
    op.drop_constraint(op.f("ck_cases_answer"), "cases", type_="check")
    op.drop_column("cases", "go_ahead")
    op.drop_column("cases", "answered_at")
    op.drop_column("cases", "decide_by")
