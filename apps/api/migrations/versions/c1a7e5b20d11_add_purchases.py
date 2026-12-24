"""add purchases and one active recovery case per purchase

Revision ID: c1a7e5b20d11
Revises: b17b9c3d4e5f
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c1a7e5b20d11"
down_revision: str | Sequence[str] | None = "b17b9c3d4e5f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ACTIVE_CASE = "status NOT IN ('recovered', 'exhausted', 'cancelled')"

BACKFILL_PURCHASES = """
WITH attempts AS (
    SELECT
        id,
        provider,
        CASE WHEN COALESCE(provider_order_id, '') <> '' THEN 'order' ELSE 'payment' END
            AS reference_type,
        COALESCE(NULLIF(provider_order_id, ''), provider_payment_id) AS reference,
        account_id,
        amount_minor,
        currency,
        provider_payment_id,
        payment_created_at,
        created_at,
        CASE
            WHEN current_state IN ('authorized', 'captured', 'refunded')
                OR late_authorization_detected_at IS NOT NULL
            THEN COALESCE(late_authorization_detected_at, state_event_created_at)
        END AS succeeded_at,
        current_state
    FROM payment_attempts
),
firsts AS (
    SELECT DISTINCT ON (provider, reference) *
    FROM attempts
    ORDER BY provider, reference, payment_created_at, id
),
wins AS (
    SELECT
        provider,
        reference,
        (array_agg(provider_payment_id ORDER BY succeeded_at, id))[1] AS paid_payment_id,
        min(succeeded_at) AS paid_at,
        (array_agg(provider_payment_id ORDER BY succeeded_at, id)
            FILTER (WHERE current_state <> 'refunded'))[2] AS second_payment_id,
        (array_agg(succeeded_at ORDER BY succeeded_at, id)
            FILTER (WHERE current_state <> 'refunded'))[2] AS second_paid_at
    FROM attempts
    WHERE succeeded_at IS NOT NULL
    GROUP BY provider, reference
)
INSERT INTO purchases (
    id, provider, reference_type, provider_reference, account_id, amount_minor, currency,
    status, paid_at, paid_source, paid_provider_payment_id,
    possible_double_payment_at, possible_double_payment_id, version, created_at, updated_at
)
SELECT
    gen_random_uuid(), f.provider, f.reference_type, f.reference, f.account_id,
    f.amount_minor, f.currency,
    CASE WHEN w.paid_at IS NULL THEN 'unpaid' ELSE 'paid' END,
    w.paid_at,
    CASE WHEN w.paid_at IS NULL THEN NULL ELSE 'customer_payment' END,
    w.paid_payment_id, w.second_paid_at, w.second_payment_id, 0, f.created_at, now()
FROM firsts f
LEFT JOIN wins w ON w.provider = f.provider AND w.reference = f.reference
"""

LINK_ATTEMPTS = """
UPDATE payment_attempts a
SET purchase_id = p.id
FROM purchases p
WHERE p.provider = a.provider
  AND p.provider_reference = COALESCE(NULLIF(a.provider_order_id, ''), a.provider_payment_id)
"""

LINK_CASES = """
UPDATE recovery_cases c
SET purchase_id = a.purchase_id
FROM payment_attempts a
WHERE a.id = c.payment_attempt_id
"""

# A recovered case proves the purchase was paid through its recovery link.
MARK_RECOVERED = """
UPDATE purchases p
SET status = 'paid', paid_at = c.recovered_at, paid_source = 'recovery_link'
FROM recovery_cases c
WHERE c.purchase_id = p.id AND c.status = 'recovered' AND p.status = 'unpaid'
"""

FIND_DUPLICATES = f"""
SELECT string_agg(id::text, ', ' ORDER BY opened_at, id)
FROM recovery_cases
WHERE {ACTIVE_CASE}
GROUP BY purchase_id
HAVING count(*) > 1
"""


def upgrade() -> None:
    op.create_table(
        "purchases",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("reference_type", sa.String(16), nullable=False),
        sa.Column("provider_reference", sa.String(128), nullable=False),
        sa.Column("account_id", sa.String(128), nullable=True),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("status", sa.String(16), server_default="unpaid", nullable=False),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paid_source", sa.String(32), nullable=True),
        sa.Column("paid_provider_payment_id", sa.String(128), nullable=True),
        sa.Column("possible_double_payment_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("possible_double_payment_id", sa.String(128), nullable=True),
        sa.Column("version", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "reference_type IN ('order', 'payment')", name="ck_purchases_reference_type"
        ),
        sa.CheckConstraint("status IN ('unpaid', 'paid')", name="ck_purchases_status"),
        sa.CheckConstraint(
            "paid_source IS NULL OR paid_source IN ('customer_payment', 'recovery_link')",
            name="ck_purchases_paid_source",
        ),
        sa.CheckConstraint(
            "(status = 'unpaid' AND paid_at IS NULL AND paid_source IS NULL "
            "AND paid_provider_payment_id IS NULL "
            "AND possible_double_payment_at IS NULL) "
            "OR (status = 'paid' AND paid_at IS NOT NULL AND paid_source IS NOT NULL)",
            name="ck_purchases_lifecycle",
        ),
        sa.CheckConstraint("amount_minor >= 0", name="ck_purchases_amount_minor"),
        sa.CheckConstraint("version >= 0", name="ck_purchases_version"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "provider", "provider_reference", name="uq_purchases_provider_reference"
        ),
    )
    op.create_index("ix_purchases_status_updated", "purchases", ["status", "updated_at"])

    for table in ("payment_attempts", "recovery_cases"):
        op.add_column(table, sa.Column("purchase_id", postgresql.UUID(as_uuid=True), nullable=True))
        op.create_foreign_key(
            f"fk_{table}_purchase_id_purchases",
            table,
            "purchases",
            ["purchase_id"],
            ["id"],
            ondelete="RESTRICT",
        )
    op.create_index("ix_payment_attempts_purchase_id", "payment_attempts", ["purchase_id"])

    for statement in (BACKFILL_PURCHASES, LINK_ATTEMPTS, LINK_CASES, MARK_RECOVERED):
        op.execute(statement)

    duplicates = [row[0] for row in op.get_bind().execute(sa.text(FIND_DUPLICATES))]
    if duplicates:
        # Closing one here could abandon a payment link that is still live.
        raise RuntimeError(
            "Several active recovery cases exist for one purchase. Close the extra "
            "cases, then run this migration again. Case groups: " + " | ".join(duplicates)
        )

    op.create_index(
        "uq_recovery_cases_active_purchase",
        "recovery_cases",
        ["purchase_id"],
        unique=True,
        postgresql_where=sa.text(ACTIVE_CASE),
    )


def downgrade() -> None:
    op.drop_index("uq_recovery_cases_active_purchase", table_name="recovery_cases")
    op.drop_index("ix_payment_attempts_purchase_id", table_name="payment_attempts")
    for table in ("recovery_cases", "payment_attempts"):
        op.drop_constraint(f"fk_{table}_purchase_id_purchases", table, type_="foreignkey")
        op.drop_column(table, "purchase_id")
    op.drop_index("ix_purchases_status_updated", table_name="purchases")
    op.drop_table("purchases")
