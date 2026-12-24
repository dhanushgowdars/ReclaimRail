"""Store why a purchase was recovered, held, handed to a person or left alone.

Revision ID: 0cfdc6963c81
Revises: e049da1dc89e
Create Date: 2026-12-24 15:54:12.817726

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0cfdc6963c81"
down_revision: str | Sequence[str] | None = "e049da1dc89e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "recovery_decisions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("recovery_case_id", sa.UUID(), nullable=False),
        sa.Column("purchase_id", sa.UUID(), nullable=True),
        sa.Column("agent_run_id", sa.UUID(), nullable=True),
        sa.Column("sequence_number", sa.Integer(), nullable=False),
        sa.Column("noticed_by", sa.String(length=24), nullable=False),
        sa.Column("intervention", sa.String(length=40), nullable=False),
        sa.Column("reasons", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("evidence_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("hold", sa.String(length=24), nullable=True),
        sa.Column("holds", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("alternatives", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("uncertainty", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("required_approval", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("recovery_action", sa.String(length=40), nullable=True),
        sa.Column("reconsider_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reconsider_when", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("verified_facts", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("customer_claims", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("ai_advice", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("policy_answers", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("evidence_version", sa.String(length=64), nullable=False),
        sa.Column("basis_sha256", sa.String(length=64), nullable=False),
        sa.Column("rules_version", sa.String(length=40), nullable=False),
        sa.Column("case_version", sa.Integer(), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_confirmed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_count", sa.Integer(), nullable=False),
        sa.Column("plans_avoided", sa.Integer(), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(recovery_action IS NOT NULL) = "
            "(intervention IN ('suggest_recovery_link', 'suggest_message'))",
            name="ck_recovery_decision_action",
        ),
        sa.CheckConstraint("confirmed_count > 0", name="ck_recovery_decision_confirmed"),
        sa.CheckConstraint(
            "last_confirmed_at >= decided_at AND (ended_at IS NULL OR ended_at >= decided_at)",
            name="ck_recovery_decision_times",
        ),
        sa.CheckConstraint("sequence_number > 0", name="ck_recovery_decision_number"),
        sa.ForeignKeyConstraint(
            ["agent_run_id"],
            ["recovery_agent_runs.id"],
            name=op.f("fk_recovery_decisions_agent_run_id_recovery_agent_runs"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["purchase_id"],
            ["purchases.id"],
            name=op.f("fk_recovery_decisions_purchase_id_purchases"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["recovery_case_id"],
            ["recovery_cases.id"],
            name=op.f("fk_recovery_decisions_recovery_case_id_recovery_cases"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recovery_decisions")),
        sa.UniqueConstraint(
            "recovery_case_id", "sequence_number", name="uq_recovery_decision_number"
        ),
    )
    op.create_index(
        "ix_recovery_decisions_decided", "recovery_decisions", ["decided_at"], unique=False
    )
    op.create_index(
        "uq_recovery_decision_current",
        "recovery_decisions",
        ["recovery_case_id"],
        unique=True,
        postgresql_where=sa.text("ended_at IS NULL"),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(
        "uq_recovery_decision_current",
        table_name="recovery_decisions",
        postgresql_where=sa.text("ended_at IS NULL"),
    )
    op.drop_index("ix_recovery_decisions_decided", table_name="recovery_decisions")
    op.drop_table("recovery_decisions")
