"""count "too many requests" answers apart from used attempts

Revision ID: b3f7d21c6e58
Revises: e7b2c4d90a16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b3f7d21c6e58"
down_revision: str | Sequence[str] | None = "e7b2c4d90a16"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Old rows keep a count of zero: how many of their attempts were throttled was not stored.
    # The worker hands those without attempts left to a person instead of guessing.
    op.add_column(
        "recovery_actions",
        sa.Column("rate_limit_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "recovery_actions",
        sa.Column("rate_limited_since", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        "ck_recovery_actions_rate_limit_count",
        "recovery_actions",
        "rate_limit_count >= 0 AND rate_limit_count <= execution_attempt_count",
    )


def downgrade() -> None:
    op.drop_constraint("ck_recovery_actions_rate_limit_count", "recovery_actions", type_="check")
    op.drop_column("recovery_actions", "rate_limited_since")
    op.drop_column("recovery_actions", "rate_limit_count")
