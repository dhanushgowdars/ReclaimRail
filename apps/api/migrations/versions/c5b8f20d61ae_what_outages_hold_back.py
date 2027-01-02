"""Count what the outage rule holds back (AR-09)

It switches nothing on, and nothing is filled in for outages from before.

Revision ID: c5b8f20d61ae
Revises: a7d3e95b14c6
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c5b8f20d61ae"
down_revision: str | Sequence[str] | None = "a7d3e95b14c6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "outage_holds"
CLASSES = "('only_outage', 'outage_and_person', 'other_reason')"


def _text(name: str, length: int, *, nullable: bool = False) -> sa.Column[str]:
    return sa.Column(name, sa.String(length=length), nullable=nullable)


def _moment(name: str, *, nullable: bool = False) -> sa.Column[sa.DateTime]:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("purchase_id", sa.UUID(), nullable=False),
        _text("account_id", 128, nullable=True),
        sa.Column("outage_id", sa.UUID(), nullable=False),
        _text("source", 32),
        _text("severity", 16),
        _text("match", 32),
        _text("method", 64, nullable=True),
        _text("rule", 16),
        _text("place", 16),
        _moment("first_at"),
        _moment("last_at"),
        sa.Column("refusals", sa.Integer(), nullable=False),
        _text("first_class", 24),
        _text("last_class", 24),
        sa.Column("only_outage_refusals", sa.Integer(), nullable=False),
        _moment("first_only_outage_at", nullable=True),
        _moment("last_only_outage_at", nullable=True),
        _moment("left_only_outage_at", nullable=True),
        sa.Column("other_reasons", postgresql.JSONB(), nullable=False),
        sa.Column("other_ways", postgresql.JSONB(), nullable=False),
        sa.CheckConstraint("rule IN ('outage', 'turn')", name="ck_outage_holds_rule"),
        sa.CheckConstraint(
            "place IN ('plan', 'approval', 'offer', 'message', 'reminder', 'page')",
            name="ck_outage_holds_place",
        ),
        sa.CheckConstraint(
            f"first_class IN {CLASSES} AND last_class IN {CLASSES}", name="ck_outage_holds_class"
        ),
        sa.CheckConstraint(
            "refusals >= 1 AND only_outage_refusals BETWEEN 0 AND refusals",
            name="ck_outage_holds_counts",
        ),
        sa.CheckConstraint(
            "last_at >= first_at AND "
            "(only_outage_refusals = 0) = (first_only_outage_at IS NULL) AND "
            "(first_only_outage_at IS NULL) = (last_only_outage_at IS NULL) AND "
            "(left_only_outage_at IS NULL OR first_only_outage_at IS NOT NULL)",
            name="ck_outage_holds_times",
        ),
        sa.ForeignKeyConstraint(
            ["purchase_id"], ["purchases.id"], name="fk_outage_holds_purchase", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "purchase_id", "outage_id", "rule", "place", name="uq_outage_holds_place"
        ),
    )
    op.create_index("ix_outage_holds_shop", TABLE, ["account_id", "first_at"])


def downgrade() -> None:
    op.drop_table(TABLE)
