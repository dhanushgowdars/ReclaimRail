"""Store evidence connections and investigations that a person asked for.

Revision ID: 8f3b6a1d4c72
Revises: 42229615d32f
Create Date: 2026-12-25 12:10:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "8f3b6a1d4c72"
down_revision: str | Sequence[str] | None = "42229615d32f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SESSIONS, STEPS = "recovery_investigation_sessions", "recovery_investigation_steps"
UNIQUE = "uq_investigation_case_evidence_version"
SAME_EVIDENCE = ["recovery_case_id", "case_version", "evidence_version"]


def _connections() -> sa.Column[object]:
    return sa.Column(
        "evidence_connections",
        postgresql.JSONB(astext_type=sa.Text()),
        server_default="[]",
        nullable=False,
    )


def upgrade() -> None:
    """Upgrade schema."""
    # Older decisions and investigations keep an empty list: nothing is explained afterwards.
    op.add_column("recovery_decisions", _connections())
    op.add_column(SESSIONS, _connections())
    op.add_column(
        SESSIONS,
        sa.Column("started_by", sa.String(length=16), server_default="planning", nullable=False),
    )
    op.add_column(SESSIONS, sa.Column("requested_by", sa.String(length=128), nullable=True))
    op.add_column(SESSIONS, sa.Column("request_reason", sa.String(length=500), nullable=True))
    op.create_check_constraint(
        "ck_investigation_started_by", SESSIONS, "started_by IN ('planning','operator')"
    )
    op.create_check_constraint(
        "ck_investigation_requested_by",
        SESSIONS,
        "(started_by = 'operator') = (requested_by IS NOT NULL)",
    )
    op.drop_constraint(UNIQUE, SESSIONS, type_="unique")
    op.create_unique_constraint(UNIQUE, SESSIONS, [*SAME_EVIDENCE, "started_by"])
    op.add_column(
        STEPS, sa.Column("read_by", sa.String(length=8), server_default="model", nullable=False)
    )
    op.create_check_constraint(
        "ck_investigation_step_read_by", STEPS, "read_by IN ('code','model')"
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint("ck_investigation_step_read_by", STEPS, type_="check")
    op.drop_column(STEPS, "read_by")
    # The older version allows one investigation per state of the evidence. Where a person asked
    # for a second one, only the rules' view stays.
    op.execute(
        f"DELETE FROM {SESSIONS} AS asked USING {SESSIONS} AS planned "
        "WHERE asked.started_by = 'operator' AND planned.started_by = 'planning' "
        "AND asked.recovery_case_id = planned.recovery_case_id "
        "AND asked.case_version = planned.case_version "
        "AND asked.evidence_version = planned.evidence_version"
    )
    op.drop_constraint(UNIQUE, SESSIONS, type_="unique")
    op.create_unique_constraint(UNIQUE, SESSIONS, SAME_EVIDENCE)
    op.drop_constraint("ck_investigation_requested_by", SESSIONS, type_="check")
    op.drop_constraint("ck_investigation_started_by", SESSIONS, type_="check")
    for column in ("request_reason", "requested_by", "started_by", "evidence_connections"):
        op.drop_column(SESSIONS, column)
    op.drop_column("recovery_decisions", "evidence_connections")
