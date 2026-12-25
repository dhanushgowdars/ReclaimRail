"""Store who an outage concerns, where it comes from, its history, and the steps after it.

Revision ID: 42229615d32f
Revises: 0cfdc6963c81
Create Date: 2026-12-25 04:12:05.784958

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "42229615d32f"
down_revision: str | Sequence[str] | None = "0cfdc6963c81"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCOPES = "'global', 'payment_method', 'error_signature'"
TABLES = (
    ("revenue_incidents", "ck_revenue_incidents_scope"),
    ("incident_detection_observations", "ck_incident_observations_scope"),
)


def _allow_scopes(scopes: str) -> None:
    for table, name in TABLES:
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, f"scope IN ({scopes})")


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "incident_events",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("incident_id", sa.UUID(), nullable=False),
        sa.Column("sequence_number", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("effect", sa.String(length=32), nullable=False),
        sa.Column("reasons", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "effect IN ('pauses_recovery', 'keeps_pausing_recovery', "
            "'resumes_recovery_in_steps', 'recovery_continues')",
            name="ck_incident_events_effect",
        ),
        sa.CheckConstraint(
            "kind IN ('opened', 'seen_again', 'older_window', 'good_window', 'unclear_window', "
            "'ended', 'resumption_planned', 'joined_resumption')",
            name="ck_incident_events_kind",
        ),
        sa.CheckConstraint("sequence_number >= 1", name="ck_incident_events_sequence"),
        sa.ForeignKeyConstraint(
            ["incident_id"],
            ["revenue_incidents.id"],
            name=op.f("fk_incident_events_incident_id_revenue_incidents"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_incident_events")),
        sa.UniqueConstraint("incident_id", "sequence_number", name="uq_incident_events_sequence"),
    )
    op.create_table(
        "recovery_resumptions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("incident_id", sa.UUID(), nullable=False),
        sa.Column("recovery_case_id", sa.UUID(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("step", sa.Integer(), nullable=False),
        sa.Column("release_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("planned_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("position >= 0", name="ck_recovery_resumptions_position"),
        sa.CheckConstraint("step >= 0", name="ck_recovery_resumptions_step"),
        sa.ForeignKeyConstraint(
            ["incident_id"],
            ["revenue_incidents.id"],
            name=op.f("fk_recovery_resumptions_incident_id_revenue_incidents"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["recovery_case_id"],
            ["recovery_cases.id"],
            name=op.f("fk_recovery_resumptions_recovery_case_id_recovery_cases"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recovery_resumptions")),
        sa.UniqueConstraint("incident_id", "position", name="uq_recovery_resumptions_position"),
        sa.UniqueConstraint("incident_id", "recovery_case_id", name="uq_recovery_resumptions_case"),
    )
    op.create_index(
        "ix_recovery_resumptions_case",
        "recovery_resumptions",
        ["recovery_case_id", "release_at"],
        unique=False,
    )
    op.create_index(
        "ix_payment_state_transitions_event_created",
        "payment_state_transitions",
        ["event_created_at"],
        unique=False,
    )
    op.add_column(
        "revenue_incidents", sa.Column("account_id", sa.String(length=128), nullable=True)
    )
    op.add_column(
        "revenue_incidents",
        sa.Column(
            "evidence_kind", sa.String(length=24), server_default="unverified", nullable=False
        ),
    )
    op.create_check_constraint(
        "ck_revenue_incidents_evidence_kind",
        "revenue_incidents",
        "evidence_kind IN ('provider_events', 'simulated_events', 'drill', 'unverified')",
    )
    _allow_scopes(f"{SCOPES}, 'bank'")
    # Drills can be told by their name. The old detector mixed made-up payments with real ones,
    # so its records stay "unverified" and are never shown as provider evidence.
    op.execute(
        "UPDATE revenue_incidents SET evidence_kind = 'drill' "
        "WHERE fingerprint LIKE 'test-mode-drill:%'"
    )


def downgrade() -> None:
    """Downgrade schema."""
    # The older version cannot say "one bank" or "simulated". Kept, such a record would pause
    # everybody, so it goes. Cases keep their history and only lose the link to it.
    op.execute("DELETE FROM incident_detection_observations WHERE scope = 'bank'")
    op.execute(
        "DELETE FROM revenue_incidents WHERE scope = 'bank' OR evidence_kind = 'simulated_events'"
    )
    _allow_scopes(SCOPES)
    op.drop_constraint("ck_revenue_incidents_evidence_kind", "revenue_incidents", type_="check")
    op.drop_column("revenue_incidents", "evidence_kind")
    op.drop_column("revenue_incidents", "account_id")
    op.drop_index(
        "ix_payment_state_transitions_event_created", table_name="payment_state_transitions"
    )
    op.drop_index("ix_recovery_resumptions_case", table_name="recovery_resumptions")
    op.drop_table("recovery_resumptions")
    op.drop_table("incident_events")
