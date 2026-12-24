"""Store purchase-level investigations with their gaps, findings and advice.

Revision ID: e049da1dc89e
Revises: 06267259ad60
Create Date: 2026-12-24 15:08:57.007584

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "e049da1dc89e"
down_revision: str | Sequence[str] | None = "06267259ad60"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "recovery_investigation_advice",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("session_id", sa.UUID(), nullable=False),
        sa.Column("source", sa.String(length=8), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("step", sa.String(length=40), nullable=False),
        sa.Column("accepted", sa.Boolean(), nullable=False),
        sa.Column("reasons", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("evidence_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("recovery_action", sa.String(length=40), nullable=True),
        sa.Column("model_reason", sa.Text(), nullable=True),
        sa.Column(
            "not_chosen",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.CheckConstraint("source IN ('rules','model')", name="ck_investigation_advice_source"),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["recovery_investigation_sessions.id"],
            name=op.f(
                "fk_recovery_investigation_advice_session_id_recovery_investigation_sessions"
            ),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recovery_investigation_advice")),
        sa.UniqueConstraint("session_id", "source", "position", name="uq_investigation_advice"),
    )
    op.create_table(
        "recovery_investigation_findings",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("session_id", sa.UUID(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("says", sa.String(length=16), nullable=False),
        sa.Column("subject", sa.String(length=160), nullable=True),
        sa.Column("other_subject", sa.String(length=160), nullable=True),
        sa.Column("amount_minor", sa.BigInteger(), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=True),
        sa.Column("evidence_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("accepted", sa.Boolean(), nullable=False),
        sa.Column("refusals", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.CheckConstraint(
            "accepted = (jsonb_array_length(refusals) = 0)", name="ck_investigation_finding_verdict"
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["recovery_investigation_sessions.id"],
            name=op.f(
                "fk_recovery_investigation_findings_session_id_recovery_investigation_sessions"
            ),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recovery_investigation_findings")),
        sa.UniqueConstraint("session_id", "position", name="uq_investigation_finding_position"),
    )
    op.create_table(
        "recovery_investigation_gaps",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("session_id", sa.UUID(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("gap_key", sa.String(length=240), nullable=False),
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("subject", sa.String(length=200), nullable=False),
        sa.Column("must_be_said", sa.Boolean(), nullable=False),
        sa.Column("wanted_evidence_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.CheckConstraint(
            "status IN ('not_examined','evidence_read','said_unresolved','passed_over')",
            name="ck_investigation_gap_status",
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["recovery_investigation_sessions.id"],
            name=op.f("fk_recovery_investigation_gaps_session_id_recovery_investigation_sessions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recovery_investigation_gaps")),
        sa.UniqueConstraint("session_id", "gap_key", name="uq_investigation_gap_key"),
    )
    op.add_column(
        "recovery_investigation_sessions", sa.Column("purchase_id", sa.UUID(), nullable=True)
    )
    op.add_column(
        "recovery_investigation_sessions",
        sa.Column("evidence_version", sa.String(length=64), server_default="", nullable=False),
    )
    op.add_column(
        "recovery_investigation_sessions",
        sa.Column(
            "purchase_overview",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
    )
    op.add_column(
        "recovery_investigation_sessions",
        sa.Column(
            "offered_tools",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
    )
    op.add_column(
        "recovery_investigation_sessions",
        sa.Column(
            "policy_decision",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
    )
    op.add_column(
        "recovery_investigation_sessions", sa.Column("model_summary", sa.Text(), nullable=True)
    )
    op.add_column(
        "recovery_investigation_sessions",
        sa.Column(
            "answer_problems",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
    )
    op.drop_constraint(
        op.f("uq_investigation_case_version"), "recovery_investigation_sessions", type_="unique"
    )
    op.create_unique_constraint(
        "uq_investigation_case_evidence_version",
        "recovery_investigation_sessions",
        ["recovery_case_id", "case_version", "evidence_version"],
    )
    op.create_foreign_key(
        op.f("fk_recovery_investigation_sessions_purchase_id_purchases"),
        "recovery_investigation_sessions",
        "purchases",
        ["purchase_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(
        op.f("fk_recovery_investigation_sessions_purchase_id_purchases"),
        "recovery_investigation_sessions",
        type_="foreignkey",
    )
    # The older schema holds one investigation per case version, so only the latest one stays.
    op.execute(
        """
        DELETE FROM recovery_investigation_sessions AS older
        USING recovery_investigation_sessions AS newer
        WHERE older.recovery_case_id = newer.recovery_case_id
          AND older.case_version = newer.case_version
          AND (older.started_at, older.id) < (newer.started_at, newer.id)
        """
    )
    op.drop_constraint(
        "uq_investigation_case_evidence_version", "recovery_investigation_sessions", type_="unique"
    )
    op.create_unique_constraint(
        op.f("uq_investigation_case_version"),
        "recovery_investigation_sessions",
        ["recovery_case_id", "case_version"],
        postgresql_nulls_not_distinct=False,
    )
    op.drop_column("recovery_investigation_sessions", "answer_problems")
    op.drop_column("recovery_investigation_sessions", "model_summary")
    op.drop_column("recovery_investigation_sessions", "policy_decision")
    op.drop_column("recovery_investigation_sessions", "offered_tools")
    op.drop_column("recovery_investigation_sessions", "purchase_overview")
    op.drop_column("recovery_investigation_sessions", "evidence_version")
    op.drop_column("recovery_investigation_sessions", "purchase_id")
    op.drop_table("recovery_investigation_gaps")
    op.drop_table("recovery_investigation_findings")
    op.drop_table("recovery_investigation_advice")
