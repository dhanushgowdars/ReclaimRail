"""Store receipts of whole recoveries.

Revision ID: 7bdc34f4c31c
Revises: 8f3b6a1d4c72
Create Date: 2026-12-25 10:43:50.185923

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "7bdc34f4c31c"
down_revision: str | Sequence[str] | None = "8f3b6a1d4c72"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # Starts empty: no receipt is written afterwards for cases that were finished before.
    op.create_table(
        "recovery_receipts",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("account_id", sa.String(length=128), nullable=True),
        sa.Column("purchase_id", sa.UUID(), nullable=True),
        sa.Column("recovery_case_id", sa.UUID(), nullable=True),
        sa.Column("receipt_number", sa.Integer(), nullable=False),
        sa.Column("schema_version", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("stage", sa.String(length=16), nullable=False),
        sa.Column("missing", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("document", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("document_sha256", sa.String(length=64), nullable=False),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("previous_receipt_sha256", sa.String(length=64), nullable=True),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("seen_case_version", sa.Integer(), nullable=True),
        sa.Column("seen_purchase_version", sa.Integer(), nullable=True),
        sa.Column("seen_decision_id", sa.UUID(), nullable=True),
        sa.Column("seen_audit_sequence", sa.Integer(), nullable=True),
        sa.Column("superseded_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "document_sha256 ~ '^[0-9a-f]{64}$' AND content_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_recovery_receipts_hashes",
        ),
        sa.CheckConstraint("stage IN ('in_progress', 'closed')", name="ck_recovery_receipts_stage"),
        sa.CheckConstraint("receipt_number >= 1", name="ck_recovery_receipts_number"),
        sa.CheckConstraint(
            "recovery_case_id IS NOT NULL OR purchase_id IS NOT NULL",
            name="ck_recovery_receipts_subject",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recovery_receipts")),
        sa.UniqueConstraint("document_sha256", name="uq_recovery_receipts_document"),
    )
    op.create_index(
        "ix_recovery_receipts_account",
        "recovery_receipts",
        ["account_id", "issued_at"],
        unique=False,
    )
    op.create_index(
        "ix_recovery_receipts_purchase", "recovery_receipts", ["purchase_id"], unique=False
    )
    op.create_index(
        "uq_recovery_receipts_case_newest",
        "recovery_receipts",
        ["recovery_case_id"],
        unique=True,
        postgresql_where=sa.text("recovery_case_id IS NOT NULL AND superseded_at IS NULL"),
    )
    op.create_index(
        "uq_recovery_receipts_case_number",
        "recovery_receipts",
        ["recovery_case_id", "receipt_number"],
        unique=True,
        postgresql_where=sa.text("recovery_case_id IS NOT NULL"),
    )
    op.create_index(
        "uq_recovery_receipts_purchase_newest",
        "recovery_receipts",
        ["purchase_id"],
        unique=True,
        postgresql_where=sa.text("recovery_case_id IS NULL AND superseded_at IS NULL"),
    )
    op.create_index(
        "uq_recovery_receipts_purchase_number",
        "recovery_receipts",
        ["purchase_id", "receipt_number"],
        unique=True,
        postgresql_where=sa.text("recovery_case_id IS NULL"),
    )


def downgrade() -> None:
    """Downgrade schema."""
    # The receipts are lost. Everything that they were written from stays.
    op.drop_index(
        "uq_recovery_receipts_purchase_number",
        table_name="recovery_receipts",
        postgresql_where=sa.text("recovery_case_id IS NULL"),
    )
    op.drop_index(
        "uq_recovery_receipts_purchase_newest",
        table_name="recovery_receipts",
        postgresql_where=sa.text("recovery_case_id IS NULL AND superseded_at IS NULL"),
    )
    op.drop_index(
        "uq_recovery_receipts_case_number",
        table_name="recovery_receipts",
        postgresql_where=sa.text("recovery_case_id IS NOT NULL"),
    )
    op.drop_index(
        "uq_recovery_receipts_case_newest",
        table_name="recovery_receipts",
        postgresql_where=sa.text("recovery_case_id IS NOT NULL AND superseded_at IS NULL"),
    )
    op.drop_index("ix_recovery_receipts_purchase", table_name="recovery_receipts")
    op.drop_index("ix_recovery_receipts_account", table_name="recovery_receipts")
    op.drop_table("recovery_receipts")
