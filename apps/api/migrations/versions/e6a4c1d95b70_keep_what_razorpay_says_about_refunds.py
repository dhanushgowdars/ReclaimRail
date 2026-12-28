"""Keep what Razorpay says about refunds

A refund counts as returned only when it was processed, and it can still fail afterwards
(contracts, section 45). Every signed word about a refund gets a row that is never changed. The
payment shows beside "returned" what is only started and what nobody can say. A late payment that
a person closed can open again when its refund fails: as a new row, so the old decision stays.

Old payments keep their amounts and are not worked out again.

Going back is refused while something stands here that the older form cannot say.

Revision ID: e6a4c1d95b70
Revises: c3f81a6d2e47
Create Date: 2026-12-28 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e6a4c1d95b70"
down_revision: str | Sequence[str] | None = "c3f81a6d2e47"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "payment_refund_notices"
COLUMNS = (
    "refund_started_minor",
    "refund_unclear_minor",
    "refund_unclear_reason",
    "refund_said_minor",
    "refund_said_at",
    "refund_changed_at",
)
# What the older form would read wrongly, not at all, or refuse.
HELD = {
    "refunds that Razorpay told us about": TABLE,
    "payments with a refund that is unclear": "payment_attempts WHERE refund_unclear_minor > 0",
    "payments that were refunded and are not any more": (
        "payment_state_transitions WHERE reason = 'refund_not_returned'"
    ),
    "late payments that were opened again": (
        "(SELECT 1 FROM late_payments GROUP BY account_id, payment_id HAVING count(*) > 1) AS twice"
    ),
}


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        TABLE,
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("payment_attempt_id", sa.UUID(), nullable=False),
        sa.Column("webhook_event_id", sa.UUID(), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("refund_id", sa.String(length=128), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("contradicts_itself", sa.Boolean(), nullable=False),
        sa.Column("refund_created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("happened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "kind IN ('created', 'processed', 'failed')",
            name=op.f("ck_payment_refund_notices_kind"),
        ),
        sa.CheckConstraint(
            "amount_minor > 0 AND char_length(currency) = 3",
            name=op.f("ck_payment_refund_notices_amount"),
        ),
        sa.ForeignKeyConstraint(
            ["payment_attempt_id"],
            ["payment_attempts.id"],
            name=op.f("fk_payment_refund_notices_payment_attempt_id_payment_attempts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["webhook_event_id"],
            ["webhook_events.id"],
            name=op.f("fk_payment_refund_notices_webhook_event_id_webhook_events"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payment_refund_notices")),
        sa.UniqueConstraint(
            "webhook_event_id", name=op.f("uq_payment_refund_notices_webhook_event_id")
        ),
    )
    op.create_index(
        "ix_payment_refund_notices_payment",
        TABLE,
        ["payment_attempt_id", "refund_id", "happened_at"],
        unique=False,
    )
    # A row goes only together with its payment, never by itself.
    op.execute(
        f"CREATE FUNCTION guard_{TABLE}() RETURNS trigger LANGUAGE plpgsql AS $guard$\n"
        "BEGIN\n"
        "    IF TG_OP = 'DELETE' AND pg_trigger_depth() > 1 THEN RETURN OLD; END IF;\n"
        f"    RAISE EXCEPTION 'This change of {TABLE} is not allowed' USING ERRCODE = '23514';\n"
        "END\n$guard$"
    )
    op.execute(
        f"CREATE TRIGGER guard_{TABLE} BEFORE UPDATE OR DELETE ON {TABLE} "
        f"FOR EACH ROW EXECUTE FUNCTION guard_{TABLE}()"
    )

    for name in ("refund_started_minor", "refund_unclear_minor"):
        op.add_column(
            "payment_attempts",
            sa.Column(name, sa.BigInteger(), server_default="0", nullable=False),
        )
    op.add_column(
        "payment_attempts", sa.Column("refund_unclear_reason", sa.String(length=32), nullable=True)
    )
    op.add_column(
        "payment_attempts", sa.Column("refund_said_minor", sa.BigInteger(), nullable=True)
    )
    for name in ("refund_said_at", "refund_changed_at"):
        op.add_column(
            "payment_attempts", sa.Column(name, sa.DateTime(timezone=True), nullable=True)
        )
    op.create_check_constraint(
        op.f("ck_payment_attempts_refunds"),
        "payment_attempts",
        "refund_started_minor >= 0 AND refund_unclear_minor >= 0 "
        "AND (refund_unclear_minor > 0) = (refund_unclear_reason IS NOT NULL) "
        "AND (refund_started_minor + refund_unclear_minor = 0 OR amount_refunded_minor "
        "+ refund_started_minor + refund_unclear_minor <= amount_minor)",
    )

    # The shop hears about a refund also long after the case ended.
    op.create_index(
        "ix_payment_attempts_refund_changed",
        "payment_attempts",
        ["refund_changed_at"],
        unique=False,
        postgresql_where=sa.text("refund_changed_at IS NOT NULL"),
    )

    op.drop_constraint(op.f("uq_late_payments_payment"), "late_payments", type_="unique")
    op.create_index(
        "uq_late_payments_open",
        "late_payments",
        ["account_id", "payment_id"],
        unique=True,
        postgresql_where=sa.text("resolved_at IS NULL"),
    )
    op.create_index(
        "ix_late_payments_payment", "late_payments", ["account_id", "payment_id"], unique=False
    )


def downgrade() -> None:
    """Downgrade schema. Refused while something stands here that the older form cannot say."""
    connection = op.get_bind()
    op.execute(
        f"LOCK TABLE {TABLE}, payment_attempts, payment_state_transitions, late_payments "
        "IN ACCESS EXCLUSIVE MODE"
    )
    held = [
        said
        for said, rows in HELD.items()
        if connection.scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {rows})"))
    ]
    if held:
        raise RuntimeError(
            f"The older form cannot keep these: {', '.join(held)}. "
            "Nothing was changed. Save them first, or stay on this version"
        )
    op.drop_index("ix_late_payments_payment", table_name="late_payments")
    op.drop_index("uq_late_payments_open", table_name="late_payments")
    op.create_unique_constraint(
        op.f("uq_late_payments_payment"), "late_payments", ["account_id", "payment_id"]
    )
    op.drop_index("ix_payment_attempts_refund_changed", table_name="payment_attempts")
    op.drop_constraint(op.f("ck_payment_attempts_refunds"), "payment_attempts", type_="check")
    for name in reversed(COLUMNS):
        op.drop_column("payment_attempts", name)
    op.drop_table(TABLE)
    op.execute(f"DROP FUNCTION guard_{TABLE}()")
