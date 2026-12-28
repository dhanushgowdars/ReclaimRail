"""What shops, people and other agents say: reports, notices, promises, modes and questions

Tables for the parts of batches B3 and C3 (contracts, sections 38 to 43): signed reports that a
purchase ended or costs something else, late payments, abandoned checkouts, the second opinion
about approvals, notices with a link, days that customers named, the mode of each AI part with what
became of its answers, reviews of a "stop" that only a reading saw, and questions of other agents.

What was said is never rewritten: guards of the database refuse it. No AI part can be set to
"live" here, and no promise can hold contact back until a day that no person confirmed.

Going back is refused while one of the new tables holds a row.

Revision ID: c3f81a6d2e47
Revises: b7d20c5e9a31
Create Date: 2026-12-28 04:40:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "c3f81a6d2e47"
down_revision: str | Sequence[str] | None = "b7d20c5e9a31"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = (
    "purchase_status_reports",
    "late_payments",
    "abandoned_checkouts",
    "exception_shadow_answers",
    "approval_notices",
    "payment_promises",
    "ai_part_modes",
    "ai_part_answers",
    "noticed_stop_reviews",
    "guard_queries",
)
_OLD_CLOSE = (
    "'purchase_paid', 'customer_stopped', 'dispute', 'newer_order', 'purchase_joined', "
    "'needs_person', 'recovery_ended'"
)
_CLOSE = "close_reason IS NULL OR close_reason IN ({})"
_USAGE = (
    "scope IN ('purchase', 'shop', 'provider') AND what IN ('messages', 'ai_calls', 'ai_tokens'{})"
)
_PROMISE_REASONS = (
    "'three_readings_agree', "
    "'a_person_confirmed_the_day', "
    "'a_person_saw_no_promise', "
    "'fewer_than_three_readings', "
    "'a_reading_failed', "
    "'the_readings_differ', "
    "'the_promise_is_not_certain', "
    "'not_everything_was_understood', "
    "'no_certain_day', "
    "'several_days_named', "
    "'no_such_day', "
    "'the_day_is_over', "
    "'the_day_is_too_far_away', "
    "'too_many_promises_for_this_purchase', "
    "'readings_have_no_effect_in_this_mode', "
    "'no_answer_about_the_payment_on_the_day', "
    "'customer_asked_to_stop', "
    "'customer_disputes', "
    "'customer_says_paid', "
    "'purchase_is_paid', "
    "'the_shop_ended_the_purchase', "
    "'a_newer_promise_counts', "
    "'every_known_payment_failed_on_the_day'"
)

# For each table: when the guard looks, and what it refuses.
GUARDS = {
    "purchase_status_reports": ("UPDATE OR DELETE", "true"),
    "ai_part_answers": ("UPDATE", "true"),
    "noticed_stop_reviews": ("UPDATE", "true"),
    # An allow counts as long as the purchase lives. The other answers may be forgotten.
    "guard_queries": ("UPDATE OR DELETE", "TG_OP = 'UPDATE' OR OLD.verdict = 'allow'"),
    # A person says once what was done. The payment as it was noticed stays.
    "late_payments": (
        "UPDATE",
        "OLD.resolved_at IS NOT NULL OR (to_jsonb(NEW) - ARRAY['resolved_at', 'resolved_by', "
        "'resolution']) <> (to_jsonb(OLD) - ARRAY['resolved_at', 'resolved_by', 'resolution'])",
    ),
    # Tried, then ended, then paid. Never back.
    "abandoned_checkouts": (
        "UPDATE",
        "(to_jsonb(NEW) - ARRAY['later', 'later_at']) <> (to_jsonb(OLD) - ARRAY['later', "
        "'later_at']) OR coalesce(array_position(ARRAY['tried', 'ended', 'paid'], "
        "NEW.later::text), 0) <= coalesce(array_position(ARRAY['tried', 'ended', 'paid'], "
        "OLD.later::text), 0)",
    ),
    "exception_shadow_answers": (
        "UPDATE",
        "(to_jsonb(NEW) - 'looked_at') <> (to_jsonb(OLD) - 'looked_at') "
        "OR NEW.looked_at < OLD.looked_at",
    ),
    # A link works once and only for the question it was made for. The use is noted after the
    # decision, and a worker may have ended the notice in between.
    "approval_notices": (
        "UPDATE",
        "OLD.state = 'used' OR (OLD.state = 'ended' AND NEW.state <> 'used') OR "
        "(NEW.notice_id, NEW.approval_id, NEW.approval_version, "
        "NEW.evidence_sha256, NEW.token_sha256, NEW.amount_minor, NEW.currency, NEW.expires_at, "
        "NEW.created_at) IS DISTINCT FROM (OLD.notice_id, OLD.approval_id, OLD.approval_version, "
        "OLD.evidence_sha256, OLD.token_sha256, OLD.amount_minor, OLD.currency, OLD.expires_at, "
        "OLD.created_at)",
    ),
    "payment_promises": (
        "UPDATE",
        "NEW.version <> OLD.version + 1 OR (NEW.promise_id, NEW.account_id, NEW.message_id, "
        "NEW.sent_at, NEW.created_at) IS DISTINCT FROM (OLD.promise_id, OLD.account_id, "
        "OLD.message_id, OLD.sent_at, OLD.created_at)",
    ),
    "ai_part_modes": ("UPDATE", "NEW.version <> OLD.version + 1"),
}


def _change_check(table: str, name: str, rule: str) -> None:
    op.drop_constraint(op.f(name), table, type_="check")
    op.create_check_constraint(op.f(name), table, rule)


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "abandoned_checkouts",
        sa.Column("account_id", sa.String(length=128), nullable=False),
        sa.Column("purchase_number", sa.String(length=256), nullable=False),
        sa.Column("order_id", sa.String(length=128), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("order_registered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("waited_seconds", sa.Integer(), nullable=False),
        sa.Column("noticed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("later", sa.String(length=16), nullable=True),
        sa.Column("later_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(later IS NULL) = (later_at IS NULL) AND (later IS NULL OR later IN ('tried', "
            "'ended', 'paid'))",
            name=op.f("ck_abandoned_checkouts_later"),
        ),
        sa.CheckConstraint(
            "amount_minor > 0 AND currency ~ '^[A-Z]{3}$' AND waited_seconds BETWEEN 300 AND "
            "518400",
            name=op.f("ck_abandoned_checkouts_order"),
        ),
        sa.PrimaryKeyConstraint(
            "account_id", "purchase_number", "order_id", name=op.f("pk_abandoned_checkouts")
        ),
    )
    op.create_index(
        "ix_abandoned_checkouts_noticed", "abandoned_checkouts", ["noticed_at"], unique=False
    )
    op.create_table(
        "ai_part_answers",
        sa.Column("call_id", sa.String(length=200), nullable=False),
        sa.Column("account_id", sa.String(length=128), nullable=False),
        sa.Column("part", sa.String(length=32), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("mode_version", sa.Integer(), nullable=False),
        sa.Column("fate", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.String(length=200), nullable=True),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "part IN ('message_reader', 'promise_reader', 'failure_explanation', "
            "'purchase_investigator') AND mode IN ('off', 'recorded', 'shadow', 'live') AND "
            "fate IN ('used', 'refused', 'no_answer') AND mode_version >= 0",
            name=op.f("ck_ai_part_answers_values"),
        ),
        sa.PrimaryKeyConstraint("call_id", name=op.f("pk_ai_part_answers")),
    )
    op.create_index(
        "ix_ai_part_answers_part",
        "ai_part_answers",
        ["account_id", "part", "answered_at"],
        unique=False,
    )
    op.create_table(
        "ai_part_modes",
        sa.Column("account_id", sa.String(length=128), nullable=False),
        sa.Column("part", sa.String(length=32), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("reader_version", sa.String(length=200), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("changed_by", sa.String(length=128), nullable=False),
        sa.Column("reason", sa.String(length=1000), nullable=False),
        sa.Column("open_notice", sa.String(length=64), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "mode IN ('off', 'recorded', 'shadow')", name=op.f("ck_ai_part_modes_not_live")
        ),
        sa.CheckConstraint(
            "part IN ('message_reader', 'promise_reader', 'failure_explanation', "
            "'purchase_investigator')",
            name=op.f("ck_ai_part_modes_part"),
        ),
        sa.CheckConstraint("version >= 1", name=op.f("ck_ai_part_modes_version")),
        sa.PrimaryKeyConstraint("account_id", "part", name=op.f("pk_ai_part_modes")),
    )
    op.create_table(
        "guard_queries",
        sa.Column("record_id", sa.UUID(), nullable=False),
        sa.Column("account_id", sa.String(length=128), nullable=False),
        sa.Column("agent", sa.String(length=64), nullable=False),
        sa.Column("question_id", sa.String(length=128), nullable=True),
        sa.Column("asked_order_id", sa.String(length=128), nullable=True),
        sa.Column("asked_purchase_number", sa.String(length=256), nullable=True),
        sa.Column("intended_action", sa.String(length=32), nullable=False),
        sa.Column("channel", sa.String(length=16), nullable=True),
        sa.Column("verdict", sa.String(length=8), nullable=False),
        sa.Column("reason", sa.String(length=64), nullable=False),
        sa.Column("details", postgresql.ARRAY(sa.String(length=200)), nullable=False),
        sa.Column("truth_version", sa.Integer(), nullable=True),
        sa.Column("evidence_digest", sa.String(length=64), nullable=True),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("try_again_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("route_order_id", sa.String(length=128), nullable=True),
        sa.Column("purchase_id", sa.UUID(), nullable=True),
        sa.Column("allow_number", sa.Integer(), nullable=True),
        sa.Column("rules_version", sa.String(length=32), nullable=False),
        sa.Column("visibility", sa.String(length=32), nullable=False),
        sa.CheckConstraint(
            "num_nonnulls(asked_order_id, asked_purchase_number) = 1 AND intended_action IN "
            "('charge', 'send_payment_link', 'send_reminder') AND (channel IS NULL OR channel "
            "IN ('email', 'sms', 'whatsapp')) AND (intended_action = 'charge' OR channel IS "
            "NOT NULL)",
            name=op.f("ck_guard_queries_asked"),
        ),
        sa.CheckConstraint(
            "verdict IN ('allow', 'wait', 'deny') AND (verdict = 'allow') = (allow_number IS "
            "NOT NULL) AND (verdict = 'allow') = (route_order_id IS NOT NULL) AND (verdict <> "
            "'allow' OR (purchase_id IS NOT NULL AND truth_version IS NOT NULL AND "
            "evidence_digest IS NOT NULL AND allow_number >= 1))",
            name=op.f("ck_guard_queries_allow"),
        ),
        sa.PrimaryKeyConstraint("record_id", name=op.f("pk_guard_queries")),
        sa.UniqueConstraint(
            "account_id", "agent", "question_id", name=op.f("uq_guard_queries_question")
        ),
        sa.UniqueConstraint("purchase_id", "allow_number", name=op.f("uq_guard_queries_allow")),
    )
    op.create_index(
        "ix_guard_queries_not_allowed",
        "guard_queries",
        ["answered_at"],
        unique=False,
        postgresql_where=sa.text("verdict <> 'allow'"),
    )
    op.create_index(
        "ix_guard_queries_allowed_charge",
        "guard_queries",
        ["valid_until"],
        unique=False,
        postgresql_where=sa.text("verdict = 'allow' AND intended_action = 'charge'"),
    )
    op.create_table(
        "late_payments",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("account_id", sa.String(length=128), nullable=False),
        sa.Column("purchase_number", sa.String(length=256), nullable=False),
        sa.Column("payment_id", sa.String(length=128), nullable=False),
        sa.Column("payment_state", sa.String(length=32), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("refunded_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("reason", sa.String(length=32), nullable=False),
        sa.Column("noticed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_by", sa.String(length=128), nullable=True),
        sa.Column("resolution", sa.String(length=1000), nullable=True),
        sa.CheckConstraint(
            "payment_state IN ('authorized', 'captured') AND amount_minor > 0 AND "
            "refunded_minor >= 0 AND currency ~ '^[A-Z]{3}$'",
            name=op.f("ck_late_payments_payment"),
        ),
        sa.CheckConstraint(
            "reason IN ('paid_and_cancelled', 'paid_and_expired', 'paid_another_amount', "
            "'paid_while_amount_unclear')",
            name=op.f("ck_late_payments_reason"),
        ),
        sa.CheckConstraint(
            "num_nonnulls(resolved_at, resolved_by, resolution) IN (0, 3)",
            name=op.f("ck_late_payments_resolution"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_late_payments")),
        sa.UniqueConstraint("account_id", "payment_id", name=op.f("uq_late_payments_payment")),
    )
    op.create_index(
        "ix_late_payments_open",
        "late_payments",
        ["noticed_at"],
        unique=False,
        postgresql_where=sa.text("resolved_at IS NULL"),
    )
    op.create_table(
        "purchase_status_reports",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("account_id", sa.String(length=128), nullable=False),
        sa.Column("purchase_number", sa.String(length=256), nullable=False),
        sa.Column("event_id", sa.UUID(), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("contradicts", sa.Boolean(), nullable=False),
        sa.CheckConstraint(
            "(status = 'amount_changed') = (amount_minor IS NOT NULL) AND (amount_minor IS "
            "NULL) = (currency IS NULL) AND (amount_minor IS NULL OR (amount_minor > 0 AND "
            "currency ~ '^[A-Z]{3}$'))",
            name=op.f("ck_purchase_status_reports_amount"),
        ),
        sa.CheckConstraint(
            "status IN ('cancelled', 'expired', 'amount_changed')",
            name=op.f("ck_purchase_status_reports_status"),
        ),
        sa.CheckConstraint(
            "sequence >= 1 AND length(account_id) > 0 AND length(purchase_number) > 0",
            name=op.f("ck_purchase_status_reports_names"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_purchase_status_reports")),
        sa.UniqueConstraint(
            "account_id",
            "purchase_number",
            "event_id",
            "sequence",
            "status",
            "amount_minor",
            "currency",
            "occurred_at",
            name=op.f("uq_purchase_status_reports_content"),
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_table(
        "noticed_stop_reviews",
        sa.Column("message_id", sa.UUID(), nullable=False),
        sa.Column("account_id", sa.String(length=128), nullable=False),
        sa.Column("seen_by", postgresql.ARRAY(sa.String(length=300)), nullable=False),
        sa.Column("decision", sa.String(length=16), nullable=False),
        sa.Column("reviewed_by", sa.String(length=128), nullable=False),
        sa.Column("note", sa.String(length=1000), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "decision IN ('stop', 'no_stop') AND length(trim(reviewed_by)) > 0 AND "
            "length(trim(note)) >= 3",
            name=op.f("ck_noticed_stop_reviews_decision"),
        ),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["customer_messages.id"],
            name=op.f("fk_noticed_stop_reviews_message_id_customer_messages"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("message_id", name=op.f("pk_noticed_stop_reviews")),
    )
    op.create_table(
        "payment_promises",
        sa.Column("promise_id", sa.UUID(), nullable=False),
        sa.Column("account_id", sa.String(length=128), nullable=False),
        sa.Column("purchase_id", sa.UUID(), nullable=False),
        sa.Column("message_id", sa.UUID(), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.String(length=64), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("day", sa.Date(), nullable=True),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_look_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("looks", sa.Integer(), nullable=False),
        sa.Column("asked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by", sa.String(length=128), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("noticed", sa.String(length=64), nullable=True),
        sa.Column("call_ids", postgresql.ARRAY(sa.String(length=200)), nullable=False),
        sa.Column("rules_version", sa.String(length=32), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "(state NOT IN ('waiting', 'looking') OR (day IS NOT NULL AND due_at IS NOT NULL "
            "AND next_look_at IS NOT NULL)) AND (state <> 'looking' OR asked_at IS NOT NULL)",
            name=op.f("ck_payment_promises_waiting"),
        ),
        sa.CheckConstraint(
            f"reason IN ({_PROMISE_REASONS}) AND (noticed IS NULL OR noticed IN "
            f"({_PROMISE_REASONS}))",
            name=op.f("ck_payment_promises_reason"),
        ),
        sa.CheckConstraint(
            "state IN ('needs_person', 'waiting', 'looking', 'proposed', 'paid', 'not_paid', "
            "'overruled', 'replaced', 'refused')",
            name=op.f("ck_payment_promises_state"),
        ),
        sa.CheckConstraint(
            "state NOT IN ('waiting', 'looking', 'not_paid') OR decided_by IS NOT NULL",
            name=op.f("ck_payment_promises_person"),
        ),
        sa.CheckConstraint("version >= 1 AND looks >= 0", name=op.f("ck_payment_promises_version")),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["customer_messages.id"],
            name=op.f("fk_payment_promises_message_id_customer_messages"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["purchase_id"],
            ["purchases.id"],
            name=op.f("fk_payment_promises_purchase_id_purchases"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("promise_id", name=op.f("pk_payment_promises")),
        sa.UniqueConstraint("message_id", name=op.f("uq_payment_promises_message")),
    )
    op.create_index(
        "ix_payment_promises_due",
        "payment_promises",
        ["next_look_at"],
        unique=False,
        postgresql_where=sa.text("state IN ('waiting', 'looking')"),
    )
    op.create_index(
        "ix_payment_promises_purchase", "payment_promises", ["purchase_id"], unique=False
    )
    op.create_table(
        "exception_shadow_answers",
        sa.Column("action_id", sa.UUID(), nullable=False),
        sa.Column("evidence_sha256", sa.String(length=64), nullable=False),
        sa.Column("limit_minor", sa.BigInteger(), nullable=False),
        sa.Column("rule_version", sa.String(length=32), nullable=False),
        sa.Column("approval_id", sa.UUID(), nullable=True),
        sa.Column("person_decides", sa.Boolean(), nullable=False),
        sa.Column("today_reasons", postgresql.ARRAY(sa.String(length=64)), nullable=False),
        sa.Column("shadow_reasons", postgresql.ARRAY(sa.String(length=64)), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("asked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_looked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("looked_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "evidence_sha256 ~ '^[0-9a-f]{64}$' AND amount_minor > 0 AND limit_minor > 0 AND "
            "currency ~ '^[A-Z]{3}$'",
            name=op.f("ck_exception_shadow_answers_step"),
        ),
        sa.CheckConstraint(
            "approval_id IS NULL OR person_decides", name=op.f("ck_exception_shadow_answers_asked")
        ),
        sa.CheckConstraint(
            "first_looked_at <= looked_at", name=op.f("ck_exception_shadow_answers_looked")
        ),
        sa.ForeignKeyConstraint(
            ["action_id"],
            ["recovery_actions.id"],
            name=op.f("fk_exception_shadow_answers_action_id_recovery_actions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "action_id",
            "evidence_sha256",
            "limit_minor",
            "rule_version",
            name=op.f("pk_exception_shadow_answers"),
        ),
    )
    op.create_index(
        "ix_exception_shadow_answers_looked",
        "exception_shadow_answers",
        ["looked_at"],
        unique=False,
    )
    op.create_table(
        "approval_notices",
        sa.Column("notice_id", sa.UUID(), nullable=False),
        sa.Column("approval_id", sa.UUID(), nullable=False),
        sa.Column("approval_version", sa.Integer(), nullable=False),
        sa.Column("evidence_sha256", sa.String(length=64), nullable=False),
        sa.Column("token_sha256", sa.String(length=64), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("reasons", postgresql.ARRAY(sa.String(length=64)), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("tries", sa.Integer(), nullable=False),
        sa.Column("next_try_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claimed_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("used_for", sa.String(length=16), nullable=True),
        sa.Column("used_by", sa.String(length=128), nullable=True),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(state = 'sending') = (claimed_until IS NOT NULL) AND (next_try_at IS NULL OR "
            "state = 'waiting') AND (state <> 'sent' OR sent_at IS NOT NULL)",
            name=op.f("ck_approval_notices_sending"),
        ),
        sa.CheckConstraint(
            "num_nonnulls(used_for, used_by, used_at) IN (0, 3) AND (state = 'used') = "
            "(used_at IS NOT NULL) AND (used_for IS NULL OR used_for IN ('approve', 'reject'))",
            name=op.f("ck_approval_notices_use"),
        ),
        sa.CheckConstraint(
            "state IN ('waiting', 'sending', 'sent', 'unclear', 'failed', 'used', 'ended')",
            name=op.f("ck_approval_notices_state"),
        ),
        sa.CheckConstraint(
            "token_sha256 ~ '^[0-9a-f]{64}$' AND evidence_sha256 ~ '^[0-9a-f]{64}$' AND "
            "amount_minor > 0 AND currency ~ '^[A-Z]{3}$' AND approval_version >= 0 AND tries "
            ">= 0",
            name=op.f("ck_approval_notices_question"),
        ),
        sa.ForeignKeyConstraint(
            ["approval_id"],
            ["recovery_approvals.id"],
            name=op.f("fk_approval_notices_approval_id_recovery_approvals"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("notice_id", name=op.f("pk_approval_notices")),
        sa.UniqueConstraint("token_sha256", name=op.f("uq_approval_notices_token")),
    )
    op.create_index(
        "ix_approval_notices_due",
        "approval_notices",
        ["state", "next_try_at", "claimed_until"],
        unique=False,
    )
    op.create_index(
        "uq_approval_notices_question",
        "approval_notices",
        ["approval_id", "approval_version", "evidence_sha256"],
        unique=True,
        postgresql_where=sa.text("state <> 'ended'"),
    )
    for table, (when, refused) in GUARDS.items():
        op.execute(
            f"CREATE FUNCTION guard_{table}() RETURNS trigger LANGUAGE plpgsql AS $guard$\n"
            "BEGIN\n"
            f"    IF {refused} THEN\n"
            f"        RAISE EXCEPTION 'This change of {table} is not allowed' "
            "USING ERRCODE = '23514';\n"
            "    END IF;\n"
            "    IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;\n"
            "    RETURN NEW;\n"
            "END\n$guard$"
        )
        op.execute(
            f"CREATE TRIGGER guard_{table} BEFORE {when} ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION guard_{table}()"
        )

    op.add_column(
        "customer_messages",
        sa.Column("promise_looked_at", sa.DateTime(timezone=True), nullable=True),
    )
    # Older messages were never meant to be read for a day.
    op.execute("UPDATE customer_messages SET promise_looked_at = now()")
    op.create_index(
        "ix_customer_messages_promise_waits",
        "customer_messages",
        ["received_at"],
        unique=False,
        postgresql_where=sa.text("promise_looked_at IS NULL AND text IS NOT NULL"),
    )
    _change_check(
        "resume_sessions",
        "ck_resume_sessions_close_reason",
        _CLOSE.format(f"{_OLD_CLOSE}, 'purchase_ended', 'amount_changed'"),
    )
    _change_check(
        "customer_message_usage",
        "ck_customer_message_usage_names",
        _USAGE.format(", 'guard_questions'"),
    )


def downgrade() -> None:
    """Downgrade schema. Refused while a row exists that the older form cannot keep."""
    connection = op.get_bind()
    op.execute(f"LOCK TABLE {', '.join(TABLES)}, resume_sessions IN ACCESS EXCLUSIVE MODE")
    held = [
        name
        for name in (
            *TABLES,
            "resume_sessions WHERE close_reason IN ('purchase_ended', 'amount_changed')",
        )
        if connection.scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {name})"))
    ]
    if held:
        raise RuntimeError(
            f"These tables hold rows that the older form cannot keep: {', '.join(held)}. "
            "Nothing was changed. Save them first, or stay on this version"
        )
    op.execute("DELETE FROM customer_message_usage WHERE what = 'guard_questions'")
    _change_check("customer_message_usage", "ck_customer_message_usage_names", _USAGE.format(""))
    _change_check("resume_sessions", "ck_resume_sessions_close_reason", _CLOSE.format(_OLD_CLOSE))
    op.drop_index("ix_customer_messages_promise_waits", table_name="customer_messages")
    op.drop_column("customer_messages", "promise_looked_at")
    for table in reversed(TABLES):
        op.drop_table(table)
        op.execute(f"DROP FUNCTION guard_{table}()")
