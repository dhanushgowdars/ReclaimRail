"""Orders that a shop registers before checkout, with their history

Revision ID: 06267259ad60
Revises: d58b3e6f1a24
Create Date: 2026-12-24 14:16:00.349173

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "06267259ad60"
down_revision: str | Sequence[str] | None = "d58b3e6f1a24"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "merchant_order_registrations",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("account_id", sa.String(length=128), nullable=False),
        sa.Column("provider_order_id", sa.String(length=128), nullable=False),
        sa.Column("merchant_reference", sa.String(length=128), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("review_reason", sa.String(length=32), nullable=True),
        sa.Column("review_opened_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by", sa.String(length=128), nullable=True),
        sa.Column(
            "other_claims",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "other_amount_accepted", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column("purchase_id", sa.UUID(), nullable=True),
        sa.Column("registered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("payments_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("checking_since", sa.DateTime(timezone=True), nullable=False),
        sa.Column("next_check_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("consecutive_failures", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("check_problem", sa.String(length=32), nullable=True),
        sa.Column("claim_token", sa.UUID(), nullable=True),
        sa.Column("claim_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(status = 'verified') = (verified_at IS NOT NULL) "
            "AND (status <> 'verified' OR purchase_id IS NOT NULL) "
            "AND (status <> 'refused' OR review_reason IS NOT NULL) "
            "AND (payments_checked_at IS NULL OR status = 'verified')",
            name="ck_merchant_order_registrations_lifecycle",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'verified', 'refused')",
            name="ck_merchant_order_registrations_status",
        ),
        sa.CheckConstraint(
            "(claim_token IS NULL) = (claim_expires_at IS NULL)",
            name="ck_merchant_order_registrations_claim",
        ),
        sa.CheckConstraint(
            "(review_reason IS NULL) = (review_opened_at IS NULL) "
            "AND (reviewed_at IS NULL) = (reviewed_by IS NULL) "
            "AND (reviewed_at IS NULL OR review_reason IS NOT NULL)",
            name="ck_merchant_order_registrations_review",
        ),
        sa.CheckConstraint("amount_minor > 0", name="ck_merchant_order_registrations_amount"),
        sa.CheckConstraint(
            "attempt_count >= 0 AND consecutive_failures >= 0",
            name="ck_merchant_order_registrations_attempts",
        ),
        sa.ForeignKeyConstraint(
            ["purchase_id"],
            ["purchases.id"],
            name=op.f("fk_merchant_order_registrations_purchase_id_purchases"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_merchant_order_registrations")),
        sa.UniqueConstraint(
            "provider",
            "account_id",
            "provider_order_id",
            name="uq_merchant_order_registrations_order",
        ),
    )
    op.create_index(
        "ix_merchant_order_registrations_due",
        "merchant_order_registrations",
        ["next_check_at"],
        unique=False,
        postgresql_where=sa.text("next_check_at IS NOT NULL"),
    )
    op.create_index(
        "ix_merchant_order_registrations_number",
        "merchant_order_registrations",
        ["account_id", "merchant_reference"],
        unique=False,
    )
    op.create_index(
        "ix_merchant_order_registrations_purchase",
        "merchant_order_registrations",
        ["purchase_id"],
        unique=False,
    )
    op.create_index(
        "ix_merchant_order_registrations_review",
        "merchant_order_registrations",
        ["review_opened_at"],
        unique=False,
        postgresql_where=sa.text("review_reason IS NOT NULL AND reviewed_at IS NULL"),
    )
    op.create_table(
        "merchant_order_registration_events",
        sa.Column("registration_id", sa.UUID(), nullable=False),
        sa.Column("sequence_number", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("event_data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("previous_event_hash", sa.String(length=64), nullable=True),
        sa.Column("event_hash", sa.String(length=64), nullable=False),
        sa.CheckConstraint(
            "sequence_number >= 1 AND (sequence_number = 1) = (previous_event_hash IS NULL)",
            name="ck_merchant_order_registration_events_chain",
        ),
        sa.ForeignKeyConstraint(
            ["registration_id"],
            ["merchant_order_registrations.id"],
            name="fk_order_registration_events_registration",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "registration_id", "sequence_number", name=op.f("pk_merchant_order_registration_events")
        ),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("merchant_order_registration_events")
    op.drop_index(
        "ix_merchant_order_registrations_review",
        table_name="merchant_order_registrations",
        postgresql_where=sa.text("review_reason IS NOT NULL AND reviewed_at IS NULL"),
    )
    op.drop_index(
        "ix_merchant_order_registrations_purchase", table_name="merchant_order_registrations"
    )
    op.drop_index(
        "ix_merchant_order_registrations_number", table_name="merchant_order_registrations"
    )
    op.drop_index(
        "ix_merchant_order_registrations_due",
        table_name="merchant_order_registrations",
        postgresql_where=sa.text("next_check_at IS NOT NULL"),
    )
    op.drop_table("merchant_order_registrations")
