"""Keep which payment a reading means, and what a person said about the message (AR-14, AR-17)

It switches nothing on, and nothing is filled in for messages from before.

Revision ID: d9e2a47b60c3
Revises: c5b8f20d61ae
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d9e2a47b60c3"
down_revision: str | Sequence[str] | None = "c5b8f20d61ae"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LINKS, REQUESTS, DECISIONS = (
    "message_payment_links",
    "message_review_requests",
    "message_decisions",
)
STEPS = "('stop', 'person', 'wait', 'nothing', 'go_on')"
KINDS = (
    "'money_debited', 'money_not_debited', 'payment_made', 'payment_not_made', "
    "'paid_another_way', 'stop_contact', 'promise_to_pay', 'dispute'"
)
MONEY = (
    "('kept', 'returned', 'partly_returned', 'may_still_arrive', 'did_not_arrive', "
    "'sources_disagree')"
)
# A cascade comes after its message is gone, so it passes.
STAYS = """CREATE FUNCTION stay_with_the_message() RETURNS trigger
LANGUAGE plpgsql AS $guard$
BEGIN
    IF EXISTS (SELECT 1 FROM customer_messages AS message WHERE message.id = OLD.message_id) THEN
        RAISE EXCEPTION 'This goes only together with its message' USING ERRCODE = '23514';
    END IF;
    RETURN OLD;
END
$guard$"""
OPENED_ONCE = """CREATE FUNCTION guard_message_review_requests() RETURNS trigger
LANGUAGE plpgsql AS $guard$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.opened_at IS NOT NULL THEN
            RAISE EXCEPTION 'A question is asked before it is opened' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.opened_at IS NOT NULL OR NEW.opened_at IS NULL
       OR (NEW.message_id, NEW.account_id, NEW.because, NEW.sample_rule, NEW.asked_at)
          IS DISTINCT FROM
          (OLD.message_id, OLD.account_id, OLD.because, OLD.sample_rule, OLD.asked_at) THEN
        RAISE EXCEPTION 'Only the first opening is written, and once' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$guard$"""
AFTER_OPENING = """CREATE FUNCTION guard_message_decisions() RETURNS trigger
LANGUAGE plpgsql AS $guard$
BEGIN
    PERFORM 1 FROM message_review_requests AS asked
    WHERE asked.message_id = NEW.message_id AND asked.opened_at <= NEW.decided_at
      AND (NEW.saw_the_model_first OR NOT asked.model_was_visible);
    IF NOT FOUND THEN
        RAISE EXCEPTION 'A decision follows an opening and never hides what was visible then'
            USING ERRCODE = '23514';
    END IF;
    IF NEW.number > 1 AND NOT EXISTS (
        SELECT 1 FROM message_decisions AS earlier
        WHERE earlier.message_id = NEW.message_id AND earlier.number = NEW.number - 1
          AND earlier.decided_at <= NEW.decided_at
          AND earlier.saw_the_model_first = NEW.saw_the_model_first
    ) THEN
        RAISE EXCEPTION 'A correction follows the decision before it' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$guard$"""


def _text(name: str, length: int, *, nullable: bool = False) -> sa.Column[str]:
    return sa.Column(name, sa.String(length=length), nullable=nullable)


def _words(name: str, length: int) -> sa.Column[list[str]]:
    return sa.Column(name, postgresql.ARRAY(sa.String(length=length)), nullable=False)


def _moment(name: str, *, nullable: bool = False) -> sa.Column[sa.DateTime]:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def _key() -> sa.Column[sa.UUID]:
    return sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False)


def _trigger(name: str, when: str, table: str, function: str) -> None:
    op.execute(
        f"CREATE TRIGGER {name}_{table} BEFORE {when} ON {table} "
        f"FOR EACH ROW EXECUTE FUNCTION {function}()"
    )


def upgrade() -> None:
    op.create_table(
        LINKS,
        _key(),
        _text("account_id", 128),
        sa.Column("message_id", sa.UUID(), nullable=False),
        _text("reader", 64),
        _text("reader_version", 64),
        _text("links_version", 64),
        sa.Column("claim_number", sa.SmallInteger(), nullable=False),
        _text("claim_kind", 32, nullable=True),
        _text("said_way", 16, nullable=True),
        _text("fits", 8),
        _text("why", 40),
        _words("doubts", 40),
        _words("payment_ids", 64),
        _text("money", 24, nullable=True),
        _text("step", 8),
        _moment("facts_as_of"),
        _moment("created_at"),
        sa.CheckConstraint(
            "(fits = 'one' AND cardinality(payment_ids) = 1) "
            "OR (fits = 'several' AND cardinality(payment_ids) >= 2) "
            "OR (fits = 'none' AND cardinality(payment_ids) = 0)",
            name="ck_message_payment_links_payments",
        ),
        sa.CheckConstraint(
            f"(money IS NOT NULL) = (fits = 'one') AND (money IS NULL OR money IN {MONEY})",
            name="ck_message_payment_links_money",
        ),
        sa.CheckConstraint(
            "claim_number >= 0 AND (claim_number = 0) = (claim_kind IS NULL) "
            "AND (claim_number > 0 OR (fits = 'none' AND why = 'about_no_payment')) "
            f"AND (claim_kind IS NULL OR claim_kind IN ({KINDS}))",
            name="ck_message_payment_links_claim",
        ),
        sa.CheckConstraint(
            "said_way IS NULL OR said_way IN ('upi', 'card', 'netbanking', 'wallet')",
            name="ck_message_payment_links_way",
        ),
        sa.CheckConstraint(f"step IN {STEPS}", name="ck_message_payment_links_step"),
        sa.ForeignKeyConstraint(
            ["message_id", "reader", "reader_version"],
            [
                "customer_message_readings.message_id",
                "customer_message_readings.reader",
                "customer_message_readings.reader_version",
            ],
            name="fk_message_payment_links_reading",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "message_id",
            "reader",
            "reader_version",
            "links_version",
            "claim_number",
            name="uq_message_payment_links_claim",
        ),
    )
    op.create_index("ix_message_payment_links_shop", LINKS, ["account_id", "created_at"])

    op.create_table(
        REQUESTS,
        sa.Column("message_id", sa.UUID(), nullable=False),
        _text("account_id", 128),
        _text("because", 8),
        _text("sample_rule", 32),
        _moment("asked_at"),
        _moment("opened_at", nullable=True),
        _text("opened_by", 128, nullable=True),
        sa.Column("model_was_visible", sa.Boolean(), nullable=True),
        sa.CheckConstraint(
            "because IN ('marked', 'sample')", name="ck_message_review_requests_why"
        ),
        sa.CheckConstraint(
            "(opened_at IS NULL) = (opened_by IS NULL) "
            "AND (opened_at IS NULL) = (model_was_visible IS NULL) "
            "AND (opened_at IS NULL OR opened_at >= asked_at)",
            name="ck_message_review_requests_opening",
        ),
        sa.ForeignKeyConstraint(["message_id"], ["customer_messages.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("message_id"),
    )
    op.create_index("ix_message_review_requests_shop", REQUESTS, ["account_id", "asked_at"])

    op.create_table(
        DECISIONS,
        _key(),
        sa.Column("message_id", sa.UUID(), nullable=False),
        sa.Column("number", sa.SmallInteger(), nullable=False),
        _words("meant", 32),
        _text("payment_answer", 16),
        _text("payment_id", 64, nullable=True),
        _text("step", 8),
        sa.Column("saw_the_model_first", sa.Boolean(), nullable=False),
        _text("decided_by", 128),
        _moment("decided_at"),
        sa.CheckConstraint("number >= 1", name="ck_message_decisions_number"),
        sa.CheckConstraint(
            f"meant <@ ARRAY[{KINDS}]::varchar[]", name="ck_message_decisions_meant"
        ),
        sa.CheckConstraint(
            "payment_answer IN ('one', 'none', 'cannot_be_told') "
            "AND (payment_answer = 'one') = (payment_id IS NOT NULL)",
            name="ck_message_decisions_payment",
        ),
        sa.CheckConstraint(f"step IN {STEPS}", name="ck_message_decisions_step"),
        sa.ForeignKeyConstraint(
            ["message_id"], ["message_review_requests.message_id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("message_id", "number", name="uq_message_decisions_number"),
    )

    for function in (STAYS, OPENED_ONCE, AFTER_OPENING):
        op.execute(function)
    for table in (LINKS, REQUESTS, DECISIONS):
        _trigger("stay", "DELETE", table, "stay_with_the_message")
    for table in (LINKS, DECISIONS):
        _trigger("refuse_rewrite", "UPDATE", table, "refuse_rewrite")
    _trigger("guard", "INSERT OR UPDATE", REQUESTS, "guard_message_review_requests")
    _trigger("guard", "INSERT", DECISIONS, "guard_message_decisions")


def downgrade() -> None:
    """Refused once a row exists: payments change, and nobody decides a second time."""
    op.execute(f"LOCK TABLE {LINKS}, {REQUESTS}, {DECISIONS} IN ACCESS EXCLUSIVE MODE")
    connection = op.get_bind()
    held = [
        table
        for table in (LINKS, REQUESTS, DECISIONS)
        if connection.scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {table})"))  # noqa: S608
    ]
    if held:
        raise RuntimeError(
            f"The older version cannot keep: {', '.join(held)}. Nothing was changed. "
            "Save them first, or stay on this version"
        )
    for table in (DECISIONS, REQUESTS, LINKS):
        op.drop_table(table)
    for function in (
        "guard_message_decisions",
        "guard_message_review_requests",
        "stay_with_the_message",
    ):
        op.execute(f"DROP FUNCTION {function}()")
