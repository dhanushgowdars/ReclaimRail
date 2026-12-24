"""Deadlines for language pauses, limits, and a durable queue for AI readings

Revision ID: d58b3e6f1a24
Revises: a4d2c7f09e31
Create Date: 2026-12-24 14:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "d58b3e6f1a24"
down_revision: str | Sequence[str] | None = "a4d2c7f09e31"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MOMENT = sa.DateTime(timezone=True)


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "customer_messages",
        sa.Column(
            "ai_review_reasons",
            postgresql.ARRAY(sa.String(length=32)),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
    )
    op.add_column(
        "customer_messages",
        sa.Column("pause_state", sa.String(length=16), server_default="none", nullable=False),
    )
    op.add_column("customer_messages", sa.Column("pause_due_at", MOMENT, nullable=True))
    op.add_column("customer_messages", sa.Column("pause_escalated_at", MOMENT, nullable=True))
    # Messages from before get the state they are in. A language pause also gets its deadline.
    op.execute(
        "UPDATE customer_messages SET pause_state = CASE "
        "WHEN resolved_at IS NOT NULL THEN 'resolved' ELSE 'waiting' END, "
        "pause_due_at = CASE WHEN resolved_at IS NULL AND review_reasons = "
        "ARRAY['not_understood']::varchar[] THEN received_at + interval '24 hours' END "
        "WHERE cardinality(review_reasons) > 0"
    )
    op.create_check_constraint(
        "ck_customer_messages_pause_state",
        "customer_messages",
        "pause_state IN ('none', 'waiting', 'escalated', 'overdue', 'resolved') "
        "AND (cardinality(review_reasons) = 0) = (pause_state = 'none') "
        "AND (resolved_at IS NOT NULL) = (pause_state = 'resolved') "
        "AND (pause_state NOT IN ('escalated', 'overdue') OR pause_escalated_at IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_customer_messages_ai_reasons",
        "customer_messages",
        "ai_review_reasons <@ review_reasons",
    )
    op.create_index(
        "ix_customer_messages_pause_due",
        "customer_messages",
        ["pause_due_at"],
        unique=False,
        postgresql_where=sa.text(
            "pause_due_at IS NOT NULL AND pause_state IN ('waiting', 'escalated')"
        ),
    )
    op.create_table(
        "customer_message_ai_jobs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("message_id", sa.UUID(), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.String(length=200), nullable=True),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("next_attempt_at", MOMENT, nullable=False),
        sa.Column("give_up_at", MOMENT, nullable=False),
        sa.Column("lease_token", sa.UUID(), nullable=True),
        sa.Column("lease_expires_at", MOMENT, nullable=True),
        sa.Column("receipt", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", MOMENT, nullable=False),
        sa.Column("finished_at", MOMENT, nullable=True),
        sa.CheckConstraint(
            "state IN ('queued', 'running', 'compared', 'fell_back')",
            name="ck_customer_message_ai_jobs_state",
        ),
        sa.CheckConstraint(
            "(state = 'running') = (lease_token IS NOT NULL) "
            "AND (lease_token IS NULL) = (lease_expires_at IS NULL) "
            "AND (state IN ('compared', 'fell_back')) = (finished_at IS NOT NULL) "
            "AND (state <> 'fell_back' OR reason IS NOT NULL) "
            "AND (state = 'compared') = (receipt IS NOT NULL)",
            name="ck_customer_message_ai_jobs_lifecycle",
        ),
        sa.CheckConstraint("attempt_count >= 0", name="ck_customer_message_ai_jobs_attempts"),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["customer_messages.id"],
            name=op.f("fk_customer_message_ai_jobs_message_id_customer_messages"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_customer_message_ai_jobs")),
        sa.UniqueConstraint("message_id", name="uq_customer_message_ai_jobs_message"),
    )
    op.create_index(
        "ix_customer_message_ai_jobs_due",
        "customer_message_ai_jobs",
        ["next_attempt_at"],
        unique=False,
        postgresql_where=sa.text("state IN ('queued', 'running')"),
    )
    op.create_table(
        "customer_message_ai_attempts",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("job_id", sa.UUID(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("requested_model", sa.String(length=128), nullable=False),
        sa.Column("served_model", sa.String(length=128), nullable=True),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("failure", sa.String(length=200), nullable=True),
        sa.Column("reserved_tokens", sa.Integer(), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("started_at", MOMENT, nullable=False),
        sa.Column("finished_at", MOMENT, nullable=True),
        sa.CheckConstraint(
            "outcome IN ('started', 'answered', 'failed', 'unknown')",
            name="ck_customer_message_ai_attempts_outcome",
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["customer_message_ai_jobs.id"],
            name=op.f("fk_customer_message_ai_attempts_job_id_customer_message_ai_jobs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_customer_message_ai_attempts")),
        sa.UniqueConstraint("job_id", "number", name="uq_customer_message_ai_attempts_number"),
    )
    op.create_table(
        "customer_message_usage",
        sa.Column("scope", sa.String(length=16), nullable=False),
        sa.Column("subject", sa.String(length=128), nullable=False),
        sa.Column("what", sa.String(length=16), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("used", sa.BigInteger(), nullable=False),
        sa.CheckConstraint("used >= 0", name="ck_customer_message_usage_used"),
        sa.CheckConstraint(
            "scope IN ('purchase', 'shop', 'provider') "
            "AND what IN ('messages', 'ai_calls', 'ai_tokens')",
            name="ck_customer_message_usage_names",
        ),
        sa.PrimaryKeyConstraint(
            "scope", "subject", "what", "day", name=op.f("pk_customer_message_usage")
        ),
    )
    op.create_table(
        "ai_provider_circuits",
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("failures", sa.Integer(), nullable=False),
        sa.Column("open_until", MOMENT, nullable=True),
        sa.Column("reason", sa.String(length=200), nullable=True),
        sa.Column("needs_operator", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("updated_at", MOMENT, nullable=False),
        sa.CheckConstraint("failures >= 0", name="ck_ai_provider_circuits_failures"),
        sa.CheckConstraint(
            "needs_operator = false OR reason IS NOT NULL", name="ck_ai_provider_circuits_reason"
        ),
        sa.PrimaryKeyConstraint("provider", name=op.f("pk_ai_provider_circuits")),
    )


def downgrade() -> None:
    """Downgrade schema. Every open pause stays open, because its review reasons stay."""
    op.drop_table("ai_provider_circuits")
    op.drop_table("customer_message_usage")
    op.drop_table("customer_message_ai_attempts")
    op.drop_table("customer_message_ai_jobs")
    op.drop_index("ix_customer_messages_pause_due", table_name="customer_messages")
    op.drop_constraint("ck_customer_messages_ai_reasons", "customer_messages", type_="check")
    op.drop_constraint("ck_customer_messages_pause_state", "customer_messages", type_="check")
    op.drop_column("customer_messages", "pause_escalated_at")
    op.drop_column("customer_messages", "pause_due_at")
    op.drop_column("customer_messages", "pause_state")
    op.drop_column("customer_messages", "ai_review_reasons")
