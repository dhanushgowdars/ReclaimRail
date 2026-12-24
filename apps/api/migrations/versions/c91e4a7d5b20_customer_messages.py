"""Customer messages, what readers made of them, and a stop written by the customer

Revision ID: c91e4a7d5b20
Revises: b3f7d21c6e58
Create Date: 2026-12-24 05:04:07.566552

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "c91e4a7d5b20"
down_revision: str | Sequence[str] | None = "b3f7d21c6e58"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "customer_messages",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("account_id", sa.String(length=128), nullable=False),
        sa.Column("shop_message_id", sa.String(length=128), nullable=False),
        sa.Column("purchase_id", sa.UUID(), nullable=False),
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column("text_sha256", sa.String(length=64), nullable=True),
        sa.Column("removed_details", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("text_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("contact_stopped", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "payment_check_requested", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column(
            "review_reasons",
            postgresql.ARRAY(sa.String(length=32)),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_by", sa.String(length=128), nullable=True),
        sa.Column("resolution", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "(text IS NULL) = (text_sha256 IS NULL)", name="ck_customer_messages_text_digest"
        ),
        sa.CheckConstraint(
            "resolved_at IS NULL OR (cardinality(review_reasons) > 0 "
            "AND resolved_by IS NOT NULL AND resolution IS NOT NULL)",
            name="ck_customer_messages_resolution",
        ),
        sa.CheckConstraint("text_expires_at > received_at", name="ck_customer_messages_retention"),
        sa.ForeignKeyConstraint(
            ["purchase_id"],
            ["purchases.id"],
            name=op.f("fk_customer_messages_purchase_id_purchases"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_customer_messages")),
        sa.UniqueConstraint(
            "account_id", "shop_message_id", name="uq_customer_messages_shop_message"
        ),
    )
    op.create_index(
        "ix_customer_messages_open",
        "customer_messages",
        ["received_at"],
        unique=False,
        postgresql_where=sa.text("cardinality(review_reasons) > 0 AND resolved_at IS NULL"),
    )
    op.create_index(
        "ix_customer_messages_purchase",
        "customer_messages",
        ["purchase_id", "received_at"],
        unique=False,
    )
    op.create_index(
        "ix_customer_messages_text_expiry",
        "customer_messages",
        ["text_expires_at"],
        unique=False,
        postgresql_where=sa.text("text IS NOT NULL"),
    )
    op.create_table(
        "customer_message_readings",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("message_id", sa.UUID(), nullable=False),
        sa.Column("reader", sa.String(length=64), nullable=False),
        sa.Column("reader_version", sa.String(length=64), nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.String(length=200), nullable=True),
        sa.Column("complete", sa.Boolean(), nullable=False),
        sa.Column("languages", postgresql.ARRAY(sa.String(length=16)), nullable=False),
        sa.Column("claims", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("shadow", sa.Boolean(), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "outcome IN ('read', 'abstained', 'failed')",
            name="ck_customer_message_readings_outcome",
        ),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["customer_messages.id"],
            name=op.f("fk_customer_message_readings_message_id_customer_messages"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_customer_message_readings")),
        sa.UniqueConstraint(
            "message_id", "reader", "reader_version", name="uq_customer_message_readings_reader"
        ),
    )
    op.drop_constraint("ck_contact_permissions_source", "contact_permissions", type_="check")
    op.create_check_constraint(
        "ck_contact_permissions_source",
        "contact_permissions",
        "source IN ('shop_order', 'operator', 'customer_message')",
    )
    op.create_check_constraint(
        "ck_contact_permissions_message_only_stops",
        "contact_permissions",
        "source <> 'customer_message' OR decision = 'withdrawn'",
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(
        "ck_contact_permissions_message_only_stops", "contact_permissions", type_="check"
    )
    # A customer's stop must survive the downgrade. Its evidence still names the message.
    op.execute(
        "UPDATE contact_permissions SET source = 'operator' WHERE source = 'customer_message'"
    )
    op.drop_constraint("ck_contact_permissions_source", "contact_permissions", type_="check")
    op.create_check_constraint(
        "ck_contact_permissions_source",
        "contact_permissions",
        "source IN ('shop_order', 'operator')",
    )
    op.drop_table("customer_message_readings")
    op.drop_index(
        "ix_customer_messages_text_expiry",
        table_name="customer_messages",
        postgresql_where=sa.text("text IS NOT NULL"),
    )
    op.drop_index("ix_customer_messages_purchase", table_name="customer_messages")
    op.drop_index(
        "ix_customer_messages_open",
        table_name="customer_messages",
        postgresql_where=sa.text("cardinality(review_reasons) > 0 AND resolved_at IS NULL"),
    )
    op.drop_table("customer_messages")
