"""bind approvals to facts, track unconfirmed links, join orders, add stops

Revision ID: d5e8a1c94b72
Revises: c1a7e5b20d11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d5e8a1c94b72"
down_revision: str | Sequence[str] | None = "c1a7e5b20d11"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ACTIVE_CASE = "status NOT IN ('recovered', 'exhausted', 'cancelled')"
SLOT_HOLDER = f"{ACTIVE_CASE} AND link_withdrawal_reason IS NULL"

APPROVAL_LIFECYCLE = (
    "(status = 'pending' AND decided_at IS NULL "
    "AND decided_by IS NULL AND decision_reason IS NULL) "
    "OR (status IN ('approved', 'rejected') AND decided_at IS NOT NULL "
    "AND decided_by IS NOT NULL AND decision_reason IS NOT NULL) "
    "OR (status = 'expired' AND decided_at IS NOT NULL "
    "AND decided_by IS NULL AND decision_reason IS NOT NULL)"
)
APPROVAL_INVALIDATED = (
    " OR (status = 'invalidated' AND invalidated_at IS NOT NULL "
    "AND invalidation_reason IS NOT NULL)"
)


def _action_status(extra: str) -> str:
    return (
        "status IN ('allowed', 'approval_required', 'blocked', 'escalated', 'stopped', "
        f"'scheduled', 'executing', {extra}'succeeded', 'failed', 'cancelled')"
    )


def _policy_status(extra: str) -> str:
    return (
        "(policy_outcome = 'block' AND status = 'blocked') "
        "OR (policy_outcome = 'escalate' AND status = 'escalated') "
        "OR (policy_outcome = 'stop' AND status = 'stopped') "
        "OR (policy_outcome = 'allow' AND status IN "
        f"('allowed', 'approval_required', 'scheduled', 'executing', {extra}"
        "'succeeded', 'failed', 'cancelled'))"
    )


def _replace_check(table: str, name: str, condition: str) -> None:
    op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, condition)


def _replace_slot_index(condition: str) -> None:
    op.drop_index("uq_recovery_cases_active_purchase", table_name="recovery_cases")
    op.create_index(
        "uq_recovery_cases_active_purchase",
        "recovery_cases",
        ["purchase_id"],
        unique=True,
        postgresql_where=sa.text(condition),
    )


def _uuid() -> postgresql.UUID:
    return postgresql.UUID(as_uuid=True)


def _time() -> sa.DateTime:
    return sa.DateTime(timezone=True)


def upgrade() -> None:
    # Approvals bound to facts.
    for column in (
        sa.Column("approved_facts", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("facts_sha256", sa.String(64), nullable=True),
        sa.Column("invalidated_at", _time(), nullable=True),
        sa.Column("invalidation_reason", sa.String(64), nullable=True),
        sa.Column(
            "invalidation_changes",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    ):
        op.add_column("recovery_approvals", column)
    _replace_check(
        "recovery_approvals",
        "ck_recovery_approvals_status",
        "status IN ('pending', 'approved', 'rejected', 'expired', 'invalidated')",
    )
    _replace_check(
        "recovery_approvals",
        "ck_recovery_approvals_lifecycle",
        APPROVAL_LIFECYCLE + APPROVAL_INVALIDATED,
    )

    # Links whose creation was never confirmed.
    for column in (
        sa.Column("provider_order_id", sa.String(128), nullable=True),
        sa.Column("link_reference_action_id", _uuid(), nullable=True),
        sa.Column("provider_lookup_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("unconfirmed_since", _time(), nullable=True),
    ):
        op.add_column("recovery_actions", column)
    _replace_check(
        "recovery_actions", "ck_recovery_actions_status", _action_status("'needs_check', ")
    )
    _replace_check(
        "recovery_actions", "ck_recovery_actions_policy_status", _policy_status("'needs_check', ")
    )
    op.create_check_constraint(
        "ck_recovery_actions_unconfirmed",
        "recovery_actions",
        "status <> 'needs_check' OR unconfirmed_since IS NOT NULL",
    )
    op.create_check_constraint(
        "ck_recovery_actions_lookup_count", "recovery_actions", "provider_lookup_count >= 0"
    )

    # Several Razorpay orders, one shop purchase.
    for column in (
        sa.Column("merchant_reference", sa.String(128), nullable=True),
        sa.Column("recovery_action_id", _uuid(), nullable=True),
        sa.Column("amount_refunded_minor", sa.BigInteger(), server_default="0", nullable=False),
    ):
        op.add_column("payment_attempts", column)
    op.add_column(
        "recovery_cases", sa.Column("link_withdrawal_reason", sa.String(64), nullable=True)
    )
    _replace_slot_index(SLOT_HOLDER)

    op.alter_column("purchases", "provider_reference", type_=sa.String(300))
    for column in (
        sa.Column("paid_recovery_case_id", _uuid(), nullable=True),
        sa.Column("joined_into_id", _uuid(), nullable=True),
        sa.Column("joined_at", _time(), nullable=True),
        sa.Column("merchant_reference_checked_at", _time(), nullable=True),
    ):
        op.add_column("purchases", column)
    op.create_foreign_key(
        "fk_purchases_paid_recovery_case_id",
        "purchases",
        "recovery_cases",
        ["paid_recovery_case_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_purchases_joined_into_id",
        "purchases",
        "purchases",
        ["joined_into_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    _replace_check(
        "purchases",
        "ck_purchases_reference_type",
        "reference_type IN ('order', 'payment', 'merchant')",
    )
    op.execute(
        "UPDATE purchases p SET paid_recovery_case_id = c.id FROM recovery_cases c "
        "WHERE c.purchase_id = p.id AND c.status = 'recovered' "
        "AND p.paid_source = 'recovery_link'"
    )
    op.create_check_constraint(
        "ck_purchases_join",
        "purchases",
        "(joined_into_id IS NULL AND joined_at IS NULL) "
        "OR (joined_into_id IS NOT NULL AND joined_into_id <> id)",
    )
    op.create_check_constraint(
        "ck_purchases_paid_recovery_case",
        "purchases",
        "paid_recovery_case_id IS NULL OR paid_source = 'recovery_link'",
    )
    op.create_index(
        "ix_purchases_joined_into",
        "purchases",
        ["joined_into_id"],
        postgresql_where=sa.text("joined_into_id IS NOT NULL"),
    )

    # Emergency stops.
    op.create_table(
        "recovery_stops",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("scope", sa.String(16), nullable=False),
        sa.Column("account_id", sa.String(128), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("activated_by", sa.String(128), nullable=False),
        sa.Column("activated_at", _time(), nullable=False),
        sa.Column("release_reason", sa.Text(), nullable=True),
        sa.Column("released_by", sa.String(128), nullable=True),
        sa.Column("released_at", _time(), nullable=True),
        sa.CheckConstraint(
            "(scope = 'global' AND account_id IS NULL) "
            "OR (scope = 'account' AND account_id IS NOT NULL)",
            name="ck_recovery_stops_scope",
        ),
        sa.CheckConstraint(
            "(released_at IS NULL AND released_by IS NULL AND release_reason IS NULL) "
            "OR (released_at IS NOT NULL AND released_by IS NOT NULL "
            "AND release_reason IS NOT NULL)",
            name="ck_recovery_stops_release",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_recovery_stops_active",
        "recovery_stops",
        [sa.text("COALESCE(account_id, '')")],
        unique=True,
        postgresql_where=sa.text("released_at IS NULL"),
    )


def downgrade() -> None:
    joined = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT count(*) FROM purchases "
                "WHERE joined_into_id IS NOT NULL OR reference_type = 'merchant'"
            )
        )
        .scalar_one()
    )
    if joined:
        # Splitting a joined purchase would let each order be recovered again.
        raise RuntimeError(f"{joined} purchases share a shop purchase number; cannot downgrade")

    op.drop_table("recovery_stops")

    op.drop_index("ix_purchases_joined_into", table_name="purchases")
    op.drop_constraint("ck_purchases_paid_recovery_case", "purchases", type_="check")
    op.drop_constraint("ck_purchases_join", "purchases", type_="check")
    _replace_check(
        "purchases", "ck_purchases_reference_type", "reference_type IN ('order', 'payment')"
    )
    op.drop_constraint("fk_purchases_joined_into_id", "purchases", type_="foreignkey")
    op.drop_constraint("fk_purchases_paid_recovery_case_id", "purchases", type_="foreignkey")
    for name in (
        "merchant_reference_checked_at",
        "joined_at",
        "joined_into_id",
        "paid_recovery_case_id",
    ):
        op.drop_column("purchases", name)
    op.alter_column("purchases", "provider_reference", type_=sa.String(128))

    _replace_slot_index(ACTIVE_CASE)
    op.drop_column("recovery_cases", "link_withdrawal_reason")
    for name in ("amount_refunded_minor", "recovery_action_id", "merchant_reference"):
        op.drop_column("payment_attempts", name)

    # The older code looks an executing link up by reference before it retries.
    op.execute("UPDATE recovery_actions SET status = 'executing' WHERE status = 'needs_check'")
    op.drop_constraint("ck_recovery_actions_lookup_count", "recovery_actions", type_="check")
    op.drop_constraint("ck_recovery_actions_unconfirmed", "recovery_actions", type_="check")
    _replace_check("recovery_actions", "ck_recovery_actions_status", _action_status(""))
    _replace_check("recovery_actions", "ck_recovery_actions_policy_status", _policy_status(""))
    for name in (
        "unconfirmed_since",
        "provider_lookup_count",
        "link_reference_action_id",
        "provider_order_id",
    ):
        op.drop_column("recovery_actions", name)

    op.execute(
        "UPDATE recovery_approvals SET status = 'expired', decided_at = invalidated_at, "
        "decided_by = NULL, decision_reason = 'Invalidated: ' || invalidation_reason "
        "WHERE status = 'invalidated'"
    )
    _replace_check(
        "recovery_approvals",
        "ck_recovery_approvals_status",
        "status IN ('pending', 'approved', 'rejected', 'expired')",
    )
    _replace_check("recovery_approvals", "ck_recovery_approvals_lifecycle", APPROVAL_LIFECYCLE)
    for name in (
        "invalidation_changes",
        "invalidation_reason",
        "invalidated_at",
        "facts_sha256",
        "approved_facts",
    ):
        op.drop_column("recovery_approvals", name)
