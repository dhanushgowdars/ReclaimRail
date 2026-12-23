"""store contact permission, allow one reminder, end payment checks

Revision ID: e7b2c4d90a16
Revises: d5e8a1c94b72
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e7b2c4d90a16"
down_revision: str | Sequence[str] | None = "d5e8a1c94b72"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BLOCKED_BEFORE = (
    "blocked_reason IS NULL OR blocked_reason IN ('controlled_synthetic', 'retry_budget_exhausted')"
)
BLOCKED_AFTER = (
    "blocked_reason IS NULL OR blocked_reason IN ('controlled_synthetic', "
    "'retry_budget_exhausted', 'checks_complete', 'undecided_after_checks')"
)


def _replace_blocked_reason(condition: str) -> None:
    op.drop_constraint(
        "ck_truth_reconciliation_blocked_reason",
        "payment_truth_reconciliation_state",
        type_="check",
    )
    op.create_check_constraint(
        "ck_truth_reconciliation_blocked_reason",
        "payment_truth_reconciliation_state",
        condition,
    )


def upgrade() -> None:
    op.create_table(
        "contact_permissions",
        sa.Column("sequence", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("account_id", sa.String(128), nullable=True),
        sa.Column("purchase_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("contact_fingerprint", sa.String(64), nullable=True),
        sa.Column("fingerprint_key_id", sa.String(16), nullable=True),
        sa.Column("channel", sa.String(16), nullable=True),
        sa.Column("decision", sa.String(16), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("evidence", sa.Text(), nullable=False),
        sa.Column("recorded_by", sa.String(128), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(purchase_id IS NOT NULL AND contact_fingerprint IS NULL) "
            "OR (purchase_id IS NULL AND contact_fingerprint IS NOT NULL)",
            name="ck_contact_permissions_subject",
        ),
        sa.CheckConstraint(
            "(contact_fingerprint IS NULL) = (fingerprint_key_id IS NULL)",
            name="ck_contact_permissions_fingerprint_key",
        ),
        sa.CheckConstraint(
            "channel IS NULL OR channel IN ('email', 'sms')",
            name="ck_contact_permissions_channel",
        ),
        sa.CheckConstraint(
            "decision IN ('granted', 'withdrawn')",
            name="ck_contact_permissions_decision",
        ),
        sa.CheckConstraint(
            "source IN ('shop_order', 'operator')",
            name="ck_contact_permissions_source",
        ),
        sa.ForeignKeyConstraint(["purchase_id"], ["purchases.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("sequence"),
    )
    op.create_index(
        "ix_contact_permissions_purchase", "contact_permissions", ["purchase_id", "sequence"]
    )
    op.create_index(
        "ix_contact_permissions_person",
        "contact_permissions",
        ["contact_fingerprint", "sequence"],
    )
    op.create_index(
        "uq_contact_permissions_shop_order",
        "contact_permissions",
        ["purchase_id", "channel"],
        unique=True,
        postgresql_where=sa.text("source = 'shop_order'"),
    )

    op.add_column("recovery_cases", sa.Column("reminder_status", sa.String(16), nullable=True))
    op.add_column(
        "recovery_cases", sa.Column("reminder_due_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("recovery_cases", sa.Column("reminder_reason", sa.String(64), nullable=True))
    op.create_check_constraint(
        "ck_recovery_cases_reminder",
        "recovery_cases",
        "(reminder_status IS NULL AND reminder_due_at IS NULL AND reminder_reason IS NULL) "
        "OR (reminder_status = 'waiting' AND reminder_due_at IS NOT NULL) "
        "OR (reminder_status = 'sent' AND reminder_due_at IS NULL) "
        "OR (reminder_status = 'skipped' AND reminder_due_at IS NULL "
        "AND reminder_reason IS NOT NULL)",
    )
    op.create_index(
        "ix_recovery_cases_reminder_due",
        "recovery_cases",
        ["reminder_due_at"],
        postgresql_where=sa.text("reminder_status = 'waiting'"),
    )

    op.add_column(
        "recovery_actions",
        sa.Column("reminder_of_action_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_recovery_actions_reminder_of",
        "recovery_actions",
        "recovery_actions",
        ["reminder_of_action_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_unique_constraint(
        "uq_recovery_actions_reminder_of", "recovery_actions", ["reminder_of_action_id"]
    )
    op.create_check_constraint(
        "ck_recovery_actions_reminder",
        "recovery_actions",
        "reminder_of_action_id IS NULL OR action_type = 'send_recovery_message'",
    )
    op.add_column(
        "recovery_actions",
        sa.Column("delivery_started_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "recovery_actions",
        sa.Column("recipient_fingerprints", postgresql.ARRAY(sa.String(64)), nullable=True),
    )
    op.add_column("recovery_actions", sa.Column("recipient_key_id", sa.String(16), nullable=True))
    _replace_blocked_reason(BLOCKED_AFTER)


def downgrade() -> None:
    # Finished checks have no older name. Without one the older code checks them again.
    op.execute(
        "UPDATE payment_truth_reconciliation_state SET blocked_reason = NULL, "
        "exhausted_at = NULL "
        "WHERE blocked_reason IN ('checks_complete', 'undecided_after_checks')"
    )
    _replace_blocked_reason(BLOCKED_BEFORE)
    for name in ("recipient_key_id", "recipient_fingerprints", "delivery_started_at"):
        op.drop_column("recovery_actions", name)
    op.drop_constraint("ck_recovery_actions_reminder", "recovery_actions", type_="check")
    op.drop_constraint("uq_recovery_actions_reminder_of", "recovery_actions", type_="unique")
    op.drop_constraint("fk_recovery_actions_reminder_of", "recovery_actions", type_="foreignkey")
    op.drop_column("recovery_actions", "reminder_of_action_id")
    op.drop_index("ix_recovery_cases_reminder_due", table_name="recovery_cases")
    op.drop_constraint("ck_recovery_cases_reminder", "recovery_cases", type_="check")
    for name in ("reminder_reason", "reminder_due_at", "reminder_status"):
        op.drop_column("recovery_cases", name)
    op.drop_table("contact_permissions")
