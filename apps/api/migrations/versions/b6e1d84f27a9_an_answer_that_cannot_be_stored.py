"""Say that an answer of Razorpay could not be stored, when its tries are used up

Revision ID: b6e1d84f27a9
Revises: c3f8a2d61e07
"""

from collections.abc import Sequence

from alembic import op

revision: str = "b6e1d84f27a9"
down_revision: str | Sequence[str] | None = "c3f8a2d61e07"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "payment_truth_reconciliation_state"
NAME = "ck_truth_reconciliation_blocked_reason"
BEFORE = (
    "blocked_reason IS NULL OR blocked_reason IN ('controlled_synthetic', "
    "'retry_budget_exhausted', 'checks_complete', 'undecided_after_checks')"
)
AFTER = (
    "blocked_reason IS NULL OR blocked_reason IN ('controlled_synthetic', "
    "'retry_budget_exhausted', 'checks_complete', 'undecided_after_checks', "
    "'answer_not_stored')"
)


def upgrade() -> None:
    op.drop_constraint(NAME, TABLE, type_="check")
    op.create_check_constraint(NAME, TABLE, AFTER)


def downgrade() -> None:
    op.drop_constraint(NAME, TABLE, type_="check")
    # The older code knows only that the tries are used up. Its slow tries go on.
    op.execute(
        f"UPDATE {TABLE} SET blocked_reason = 'retry_budget_exhausted' "  # noqa: S608
        "WHERE blocked_reason = 'answer_not_stored'"
    )
    op.create_check_constraint(NAME, TABLE, BEFORE)
