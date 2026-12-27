"""Addresses for the original order, one credit per purchase, and messages to the shop

Revision ID: 5b2e7c9a4d13
Revises: 7bdc34f4c31c
Create Date: 2026-12-27 07:47:13.201359

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "5b2e7c9a4d13"
down_revision: str | Sequence[str] | None = "7bdc34f4c31c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


OUTCOMES = ("recovery_outcomes", "recovery_outcome_observations")
OTHER_OUTCOMES = """
OR (status = 'duplicate_collection_prevented' AND gross_recovered_minor = 0
    AND reversed_minor = 0 AND duplicate_collection_prevented_minor > 0
    AND attribution = 'late_authorization_safety')
OR (status IN ('payment_link_pending', 'payment_link_expired', 'payment_link_cancelled',
    'unresolved') AND gross_recovered_minor = 0 AND reversed_minor = 0
    AND duplicate_collection_prevented_minor = 0 AND attribution = 'none')
"""


def money_came_back(proof: str) -> str:
    return (
        f"(status = 'recovered' AND gross_recovered_minor > 0 AND {proof}) "
        f"OR (status = 'reversed' AND gross_recovered_minor > 0 AND reversed_minor > 0 AND {proof})"
        + OTHER_OUTCOMES
    )


LINK = "attribution = 'direct_payment_link' AND payment_link_id IS NOT NULL"
ORDER = "attribution = 'original_order' AND payment_link_id IS NULL"
ACTIONS = (
    "'create_payment_link', 'send_recovery_message', 'offer_alternate_method', 'wait', "
    "'escalate_human', 'stop_recovery'"
)
ATTRIBUTIONS = "'direct_payment_link', 'late_authorization_safety', 'none'"

# Table, name of the check, what it said before, what it says now. Every old row fits the new text.
CHANGED = (
    (
        "recovery_actions",
        "ck_recovery_actions_type",
        f"action_type IN ({ACTIONS})",
        f"action_type IN ({ACTIONS}, 'resume_original_order')",
    ),
    (
        "recovery_actions",
        "ck_recovery_actions_payment_link_shape",
        "(action_type = 'create_payment_link' AND amount_minor IS NOT NULL "
        "AND currency IS NOT NULL) OR action_type <> 'create_payment_link'",
        "(action_type IN ('create_payment_link', 'resume_original_order') "
        "AND amount_minor IS NOT NULL AND currency IS NOT NULL) "
        "OR action_type NOT IN ('create_payment_link', 'resume_original_order')",
    ),
    (
        "purchases",
        "ck_purchases_paid_source",
        "paid_source IS NULL OR paid_source IN ('customer_payment', 'recovery_link')",
        "paid_source IS NULL "
        "OR paid_source IN ('customer_payment', 'recovery_link', 'resumed_order')",
    ),
    (
        "purchases",
        "ck_purchases_paid_recovery_case",
        "paid_recovery_case_id IS NULL OR paid_source = 'recovery_link'",
        "paid_recovery_case_id IS NULL OR paid_source IN ('recovery_link', 'resumed_order')",
    ),
    *(
        (
            table,
            f"ck_{table}_attribution",
            f"attribution IN ({ATTRIBUTIONS})",
            f"attribution IN ({ATTRIBUTIONS}, 'original_order')",
        )
        for table in OUTCOMES
    ),
    (
        "recovery_outcomes",
        "ck_recovery_outcomes_financial_semantics",
        money_came_back(f"recovery_action_id IS NOT NULL AND {LINK}"),
        money_came_back(f"recovery_action_id IS NOT NULL AND (({LINK}) OR ({ORDER}))"),
    ),
)

# A check sees only the new row. These compare it with the old one, or with another table.
TRIGGERS = {
    "resume_sessions": """
    IF TG_OP = 'INSERT' THEN
        IF NEW.state <> 'ready' THEN
            RAISE EXCEPTION 'A new address is ready and nothing else' USING ERRCODE = '23514';
        END IF;
        -- Locked, so a payment that arrives now is either seen here or finds the address.
        PERFORM 1 FROM purchases WHERE id = NEW.purchase_id FOR SHARE;
        PERFORM 1
        FROM purchases AS purchase
        JOIN recovery_cases AS recovery
          ON recovery.id = NEW.recovery_case_id AND recovery.purchase_id = purchase.id
        JOIN recovery_actions AS action
          ON action.id = NEW.recovery_action_id
         AND action.action_type = 'resume_original_order'
         AND action.amount_minor = NEW.amount_minor AND action.currency = NEW.currency
        JOIN merchant_order_registrations AS reported
          ON reported.provider = NEW.provider AND reported.account_id = NEW.account_id
         AND reported.provider_order_id = NEW.provider_order_id
         AND reported.status = 'verified' AND reported.payments_checked_at IS NOT NULL
         AND reported.amount_minor = NEW.amount_minor AND reported.currency = NEW.currency
        WHERE purchase.id = NEW.purchase_id
          AND purchase.status = 'unpaid' AND purchase.joined_into_id IS NULL
          AND purchase.id IN (
              WITH RECURSIVE belongs (id, joined_into_id) AS (
                  SELECT own.id, own.joined_into_id FROM purchases AS own
                  WHERE own.id = reported.purchase_id
                  UNION
                  SELECT next.id, next.joined_into_id
                  FROM purchases AS next JOIN belongs ON next.id = belongs.joined_into_id
              )
              SELECT id FROM belongs
          );
        IF NOT FOUND THEN
            RAISE EXCEPTION 'No unpaid purchase with this case, action and checked order'
                USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;
    IF (NEW.id, NEW.token_sha256, NEW.purchase_id, NEW.recovery_case_id, NEW.recovery_action_id,
        NEW.provider, NEW.account_id, NEW.provider_order_id, NEW.amount_minor, NEW.currency,
        NEW.created_at, NEW.expires_at)
       IS DISTINCT FROM
       (OLD.id, OLD.token_sha256, OLD.purchase_id, OLD.recovery_case_id, OLD.recovery_action_id,
        OLD.provider, OLD.account_id, OLD.provider_order_id, OLD.amount_minor, OLD.currency,
        OLD.created_at, OLD.expires_at) THEN
        RAISE EXCEPTION 'An address keeps its purchase, order and end' USING ERRCODE = '23514';
    END IF;
    IF (OLD.opened_at IS NOT NULL AND NEW.opened_at IS DISTINCT FROM OLD.opened_at)
       OR (OLD.payment_reported_at IS NOT NULL
           AND (NEW.payment_reported_at, NEW.reported_payment_id)
               IS DISTINCT FROM (OLD.payment_reported_at, OLD.reported_payment_id))
       OR (OLD.ended_at IS NOT NULL
           AND (NEW.ended_at, NEW.close_reason)
               IS DISTINCT FROM (OLD.ended_at, OLD.close_reason))
       OR (OLD.paid_at IS NOT NULL
           AND (NEW.paid_at, NEW.paid_payment_id)
               IS DISTINCT FROM (OLD.paid_at, OLD.paid_payment_id))
       OR NEW.provider_check_count < OLD.provider_check_count THEN
        RAISE EXCEPTION 'What happened to an address is not rewritten' USING ERRCODE = '23514';
    END IF;
    -- Whoever never had Checkout open cannot have paid through it later.
    IF OLD.opened_at IS NULL AND NEW.opened_at IS NOT NULL AND NEW.state <> 'opened' THEN
        RAISE EXCEPTION 'An address is opened only while it is ready' USING ERRCODE = '23514';
    END IF;
    IF NEW.state <> OLD.state AND NOT (
        (OLD.state = 'ready' AND NEW.state IN ('opened', 'closed', 'expired'))
        OR (OLD.state = 'opened' AND NEW.state IN ('payment_reported', 'paid', 'closed', 'expired'))
        OR (OLD.state = 'payment_reported' AND NEW.state IN ('paid', 'closed'))
        OR (OLD.state IN ('closed', 'expired') AND NEW.state = 'paid')
    ) THEN
        RAISE EXCEPTION 'An address cannot go from % to %', OLD.state, NEW.state
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
""",
    "recovery_credits": """
    IF TG_OP = 'UPDATE' THEN
        -- Two purchases can turn out to be one. Everything else about a credit is final.
        IF (to_jsonb(NEW) - 'purchase_id') IS DISTINCT FROM (to_jsonb(OLD) - 'purchase_id') THEN
            RAISE EXCEPTION 'A credit is not rewritten' USING ERRCODE = '23514';
        END IF;
        PERFORM 1 FROM purchases WHERE id = OLD.purchase_id AND joined_into_id IS NOT NULL;
        IF NEW.purchase_id <> OLD.purchase_id AND NOT FOUND THEN
            RAISE EXCEPTION 'A credit moves only when its purchase is joined'
                USING ERRCODE = '23514';
        END IF;
    ELSE
        -- Only money that Razorpay has taken, with the amount of that payment.
        PERFORM 1 FROM payment_attempts AS paid
        JOIN recovery_cases AS recovery
          ON recovery.id = NEW.recovery_case_id AND recovery.purchase_id = paid.purchase_id
        JOIN recovery_actions AS action
          ON action.id = NEW.recovery_action_id
         AND action.action_type = CASE NEW.route
             WHEN 'original_order' THEN 'resume_original_order' ELSE 'create_payment_link' END
        WHERE paid.provider = NEW.provider
          AND paid.provider_payment_id = NEW.provider_payment_id
          AND paid.purchase_id = NEW.purchase_id
          AND paid.current_state IN ('captured', 'refunded')
          AND paid.amount_minor = NEW.amount_minor AND paid.currency = NEW.currency
          AND (NEW.route <> 'original_order' OR EXISTS (
              SELECT 1 FROM resume_sessions AS address
              WHERE address.id = NEW.resume_session_id
                AND address.opened_at IS NOT NULL
                AND address.provider = paid.provider
                AND address.provider_order_id = paid.provider_order_id
                AND (NEW.basis <> 'reported_by_address'
                     OR address.reported_payment_id = paid.provider_payment_id)));
        IF NOT FOUND THEN
            RAISE EXCEPTION 'No captured payment fits this credit' USING ERRCODE = '23514';
        END IF;
    END IF;
    -- Locked first, against a join that happens at the same time.
    PERFORM 1 FROM purchases WHERE id = NEW.purchase_id FOR SHARE;
    PERFORM 1 FROM purchases WHERE id = NEW.purchase_id AND joined_at IS NOT NULL;
    IF FOUND THEN
        RAISE EXCEPTION 'The credit belongs to the purchase it was joined to'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
""",
    "merchant_deliveries": """
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'waiting' OR NEW.attempt_count <> 0 THEN
            RAISE EXCEPTION 'A new message waits and was never tried' USING ERRCODE = '23514';
        END IF;
        PERFORM 1 FROM resume_sessions AS address
        WHERE address.id = NEW.resume_session_id
          AND address.purchase_id = NEW.purchase_id AND address.account_id = NEW.account_id
          AND address.provider_order_id = NEW.message ->> 'order_id';
        IF NEW.kind = 'recovery.intent' AND NOT FOUND THEN
            RAISE EXCEPTION 'The message is about another purchase than its address'
                USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;
    IF (NEW.id, NEW.idempotency_key, NEW.kind, NEW.account_id, NEW.purchase_id,
        NEW.resume_session_id, NEW.sequence, NEW.message, NEW.body_sha256, NEW.created_at)
       IS DISTINCT FROM
       (OLD.id, OLD.idempotency_key, OLD.kind, OLD.account_id, OLD.purchase_id,
        OLD.resume_session_id, OLD.sequence, OLD.message, OLD.body_sha256, OLD.created_at)
       OR NEW.attempt_count < OLD.attempt_count THEN
        RAISE EXCEPTION 'A stored message is not rewritten' USING ERRCODE = '23514';
    END IF;
    IF NEW.claim_token IS NOT NULL AND NEW.claim_token IS DISTINCT FROM OLD.claim_token
       AND NEW.attempt_count <> OLD.attempt_count + 1 THEN
        RAISE EXCEPTION 'A worker that takes a message counts its try' USING ERRCODE = '23514';
    END IF;
    IF NEW.status <> OLD.status AND NOT (
        (OLD.status = 'waiting' AND NEW.status IN ('sending', 'needs_person', 'cancelled'))
        OR (OLD.status = 'sending'
            AND NEW.status IN ('waiting', 'confirmed', 'needs_person', 'cancelled'))
        OR (OLD.status = 'needs_person' AND NEW.status IN ('waiting', 'cancelled'))
    ) THEN
        RAISE EXCEPTION 'A message cannot go from % to %', OLD.status, NEW.status
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
""",
}

# What only this version can store. Going back would lose it or change what it says about money.
NEW_FACTS = {
    "addresses": "resume_sessions",
    "credits": "recovery_credits",
    "messages to a shop": "merchant_deliveries",
    "actions on an original order": "recovery_actions WHERE action_type = 'resume_original_order'",
    "purchases paid on a resumed order": "purchases WHERE paid_source = 'resumed_order'",
    "outcomes of an original order": "recovery_outcomes WHERE attribution = 'original_order'",
    "observations of an original order": (
        "recovery_outcome_observations WHERE attribution = 'original_order'"
    ),
}


def upgrade() -> None:
    """Upgrade schema."""
    op.create_unique_constraint(
        "uq_recovery_actions_id_case", "recovery_actions", ["id", "recovery_case_id"]
    )
    op.create_table(
        "resume_sessions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("token_sha256", sa.String(length=64), nullable=False),
        sa.Column("purchase_id", sa.UUID(), nullable=False),
        sa.Column("recovery_case_id", sa.UUID(), nullable=False),
        sa.Column("recovery_action_id", sa.UUID(), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("account_id", sa.String(length=128), nullable=False),
        sa.Column("provider_order_id", sa.String(length=128), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("state", sa.String(length=24), server_default="ready", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("payment_reported_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reported_payment_id", sa.String(length=128), nullable=True),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paid_payment_id", sa.String(length=128), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("close_reason", sa.String(length=32), nullable=True),
        sa.Column("provider_check_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_provider_check_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(state <> 'ready' OR opened_at IS NULL) AND (state NOT IN ('opened', "
            "'payment_reported', 'paid') OR opened_at IS NOT NULL) AND (payment_reported_at"
            " IS NULL) = (reported_payment_id IS NULL) AND (payment_reported_at IS NULL OR "
            "opened_at IS NOT NULL) AND (state <> 'payment_reported' OR payment_reported_at"
            " IS NOT NULL) AND (state <> 'opened' OR payment_reported_at IS NULL) AND "
            "(state = 'paid') = (paid_at IS NOT NULL) AND (paid_at IS NULL) = "
            "(paid_payment_id IS NULL)",
            name="ck_resume_sessions_progress",
        ),
        sa.CheckConstraint(
            "(state IN ('closed', 'expired', 'paid') OR ended_at IS NULL) AND (state NOT IN"
            " ('closed', 'expired') OR ended_at IS NOT NULL) AND (state <> 'closed' OR "
            "close_reason IS NOT NULL) AND (state <> 'expired' OR (close_reason IS NULL AND"
            " ended_at >= expires_at)) AND (close_reason IS NULL OR ended_at IS NOT NULL)",
            name="ck_resume_sessions_end",
        ),
        sa.CheckConstraint(
            "amount_minor > 0 AND currency ~ '^[A-Z]{3}$'", name="ck_resume_sessions_amount"
        ),
        sa.CheckConstraint(
            "close_reason IS NULL OR close_reason IN ('purchase_paid', 'customer_stopped', "
            "'dispute', 'newer_order', 'purchase_joined', 'needs_person', 'recovery_ended')",
            name="ck_resume_sessions_close_reason",
        ),
        sa.CheckConstraint(
            "expires_at > created_at AND expires_at <= created_at + INTERVAL '1 day'",
            name="ck_resume_sessions_lifetime",
        ),
        sa.CheckConstraint(
            "state IN ('ready', 'opened', 'payment_reported', 'paid', 'closed', 'expired')",
            name="ck_resume_sessions_state",
        ),
        sa.CheckConstraint("token_sha256 ~ '^[0-9a-f]{64}$'", name="ck_resume_sessions_token"),
        sa.CheckConstraint(
            "opened_at IS NULL OR (opened_at >= created_at AND opened_at < expires_at)",
            name="ck_resume_sessions_opened_in_time",
        ),
        sa.CheckConstraint(
            "provider_check_count >= 0 AND (provider_check_count = 0) = "
            "(last_provider_check_at IS NULL)",
            name="ck_resume_sessions_checks",
        ),
        sa.ForeignKeyConstraint(
            ["provider", "account_id", "provider_order_id"],
            [
                "merchant_order_registrations.provider",
                "merchant_order_registrations.account_id",
                "merchant_order_registrations.provider_order_id",
            ],
            name="fk_resume_sessions_reported_order",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["purchase_id"],
            ["purchases.id"],
            name=op.f("fk_resume_sessions_purchase_id_purchases"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["recovery_action_id", "recovery_case_id"],
            ["recovery_actions.id", "recovery_actions.recovery_case_id"],
            name="fk_resume_sessions_action",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_resume_sessions")),
        sa.UniqueConstraint("id", "recovery_action_id", name="uq_resume_sessions_id_action"),
        sa.UniqueConstraint("recovery_action_id", name="uq_resume_sessions_action"),
        sa.UniqueConstraint("token_sha256", name="uq_resume_sessions_token"),
    )
    op.create_index(
        "ix_resume_sessions_expiry",
        "resume_sessions",
        ["expires_at"],
        unique=False,
        postgresql_where=sa.text("state IN ('ready', 'opened')"),
    )
    op.create_index("ix_resume_sessions_purchase", "resume_sessions", ["purchase_id"], unique=False)
    op.create_index(
        "uq_resume_sessions_live_order",
        "resume_sessions",
        ["provider", "account_id", "provider_order_id"],
        unique=True,
        postgresql_where=sa.text("state IN ('ready', 'opened', 'payment_reported')"),
    )
    op.create_index(
        "uq_resume_sessions_live_purchase",
        "resume_sessions",
        ["purchase_id"],
        unique=True,
        postgresql_where=sa.text("state IN ('ready', 'opened', 'payment_reported')"),
    )
    op.create_table(
        "merchant_deliveries",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("account_id", sa.String(length=128), nullable=False),
        sa.Column("purchase_id", sa.UUID(), nullable=False),
        sa.Column("resume_session_id", sa.UUID(), nullable=True),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("message", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("body_sha256", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="waiting", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claim_token", sa.UUID(), nullable=True),
        sa.Column("claim_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("problem", sa.String(length=64), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(status = 'waiting') = (next_attempt_at IS NOT NULL) AND (status = 'sending') "
            "= (claim_token IS NOT NULL) AND (claim_token IS NULL) = (claim_expires_at IS "
            "NULL) AND (status = 'confirmed') = (confirmed_at IS NOT NULL) AND (status NOT "
            "IN ('needs_person', 'cancelled') OR problem IS NOT NULL)",
            name="ck_merchant_deliveries_lifecycle",
        ),
        sa.CheckConstraint(
            "NOT jsonb_exists(message, 'pay_url') AND (message - 'purchase_number')::text "
            "!~ '/r/[A-Za-z0-9_-]{43}'",
            name="ck_merchant_deliveries_no_address",
        ),
        sa.CheckConstraint(
            "attempt_count >= 0 AND (attempt_count = 0) = (last_attempt_at IS NULL) AND "
            "(status NOT IN ('sending', 'confirmed') OR attempt_count >= 1)",
            name="ck_merchant_deliveries_attempts",
        ),
        sa.CheckConstraint("body_sha256 ~ '^[0-9a-f]{64}$'", name="ck_merchant_deliveries_body"),
        sa.CheckConstraint(
            "kind IN ('recovery.intent', 'purchase.result') AND (kind <> 'recovery.intent' "
            "OR resume_session_id IS NOT NULL)",
            name="ck_merchant_deliveries_kind",
        ),
        sa.CheckConstraint(
            "message ->> 'type' IS NOT DISTINCT FROM kind AND message ->> 'event_id' IS NOT"
            " DISTINCT FROM id::text AND message ->> 'sequence' IS NOT DISTINCT FROM "
            "sequence::text",
            name="ck_merchant_deliveries_message",
        ),
        sa.CheckConstraint(
            "status IN ('waiting', 'sending', 'confirmed', 'needs_person', 'cancelled')",
            name="ck_merchant_deliveries_status",
        ),
        sa.CheckConstraint("sequence >= 1", name="ck_merchant_deliveries_sequence"),
        sa.ForeignKeyConstraint(
            ["purchase_id"],
            ["purchases.id"],
            name=op.f("fk_merchant_deliveries_purchase_id_purchases"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["resume_session_id"],
            ["resume_sessions.id"],
            name=op.f("fk_merchant_deliveries_resume_session_id_resume_sessions"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_merchant_deliveries")),
        sa.UniqueConstraint("idempotency_key", name="uq_merchant_deliveries_key"),
        sa.UniqueConstraint("purchase_id", "sequence", name="uq_merchant_deliveries_sequence"),
    )
    op.create_index(
        "ix_merchant_deliveries_claimed",
        "merchant_deliveries",
        ["claim_expires_at"],
        unique=False,
        postgresql_where=sa.text("status = 'sending'"),
    )
    op.create_index(
        "ix_merchant_deliveries_due",
        "merchant_deliveries",
        ["next_attempt_at"],
        unique=False,
        postgresql_where=sa.text("status = 'waiting'"),
    )
    op.create_index(
        "uq_merchant_deliveries_intent",
        "merchant_deliveries",
        ["resume_session_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'recovery.intent'"),
    )
    op.create_table(
        "recovery_credits",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("purchase_id", sa.UUID(), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("provider_payment_id", sa.String(length=128), nullable=False),
        sa.Column("recovery_case_id", sa.UUID(), nullable=False),
        sa.Column("recovery_action_id", sa.UUID(), nullable=False),
        sa.Column("route", sa.String(length=24), nullable=False),
        sa.Column("basis", sa.String(length=32), nullable=False),
        sa.Column("resume_session_id", sa.UUID(), nullable=True),
        sa.Column("payment_link_id", sa.String(length=128), nullable=True),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("credited_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(route = 'original_order' AND resume_session_id IS NOT NULL AND "
            "payment_link_id IS NULL AND basis IN ('reported_by_address', "
            "'paid_while_address_open')) OR (route = 'payment_link' AND resume_session_id "
            "IS NULL AND payment_link_id IS NOT NULL AND basis = 'paid_on_link')",
            name="ck_recovery_credits_route",
        ),
        sa.CheckConstraint(
            "amount_minor > 0 AND currency ~ '^[A-Z]{3}$'", name="ck_recovery_credits_amount"
        ),
        sa.ForeignKeyConstraint(
            ["provider", "provider_payment_id"],
            ["payment_attempts.provider", "payment_attempts.provider_payment_id"],
            name="fk_recovery_credits_payment",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["purchase_id"],
            ["purchases.id"],
            name=op.f("fk_recovery_credits_purchase_id_purchases"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["recovery_action_id", "recovery_case_id"],
            ["recovery_actions.id", "recovery_actions.recovery_case_id"],
            name="fk_recovery_credits_action",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["resume_session_id", "recovery_action_id"],
            ["resume_sessions.id", "resume_sessions.recovery_action_id"],
            name="fk_recovery_credits_session",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recovery_credits")),
        sa.UniqueConstraint("provider", "provider_payment_id", name="uq_recovery_credits_payment"),
        sa.UniqueConstraint("purchase_id", name="uq_recovery_credits_purchase"),
        sa.UniqueConstraint("recovery_action_id", name="uq_recovery_credits_action"),
    )
    op.create_check_constraint(
        "ck_recovery_actions_original_order_locked",
        "recovery_actions",
        "action_type <> 'resume_original_order' OR status IN ('blocked', 'escalated', 'stopped')",
    )
    for table, name, _, new in CHANGED:
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, new)
    for table, body in TRIGGERS.items():
        op.execute(
            f"CREATE FUNCTION guard_{table}() RETURNS trigger LANGUAGE plpgsql AS $guard$\n"
            f"BEGIN{body}END\n$guard$"
        )
        op.execute(
            f"CREATE TRIGGER guard_{table} BEFORE INSERT OR UPDATE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION guard_{table}()"
        )


def downgrade() -> None:
    """Downgrade schema. Refused once the new tables or values hold anything."""
    connection = op.get_bind()
    held = [
        name
        for name, rows in NEW_FACTS.items()
        if connection.scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {rows})"))
    ]
    if held:
        raise RuntimeError(
            f"The older version cannot keep: {', '.join(held)}. Nothing was changed. "
            "Save them first, or stay on this version"
        )
    for table, name, old, _ in CHANGED:
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, old)
    op.drop_constraint(
        "ck_recovery_actions_original_order_locked", "recovery_actions", type_="check"
    )
    op.drop_table("recovery_credits")
    op.drop_index(
        "uq_merchant_deliveries_intent",
        table_name="merchant_deliveries",
        postgresql_where=sa.text("kind = 'recovery.intent'"),
    )
    op.drop_index(
        "ix_merchant_deliveries_due",
        table_name="merchant_deliveries",
        postgresql_where=sa.text("status = 'waiting'"),
    )
    op.drop_index(
        "ix_merchant_deliveries_claimed",
        table_name="merchant_deliveries",
        postgresql_where=sa.text("status = 'sending'"),
    )
    op.drop_table("merchant_deliveries")
    op.drop_index(
        "uq_resume_sessions_live_purchase",
        table_name="resume_sessions",
        postgresql_where=sa.text("state IN ('ready', 'opened', 'payment_reported')"),
    )
    op.drop_index(
        "uq_resume_sessions_live_order",
        table_name="resume_sessions",
        postgresql_where=sa.text("state IN ('ready', 'opened', 'payment_reported')"),
    )
    op.drop_index("ix_resume_sessions_purchase", table_name="resume_sessions")
    op.drop_index(
        "ix_resume_sessions_expiry",
        table_name="resume_sessions",
        postgresql_where=sa.text("state IN ('ready', 'opened')"),
    )
    op.drop_table("resume_sessions")
    op.drop_constraint("uq_recovery_actions_id_case", "recovery_actions", type_="unique")
    for table in TRIGGERS:
        op.execute(f"DROP FUNCTION guard_{table}()")
