"""Keep the hint of an address, and the mode of the strategist (T-159)

It switches nothing on. Addresses from before have no hint. A mode of the strategist can be
stored, and its gates still refuse every request.

Revision ID: e4a91c7d52b8
Revises: b6e1d84f27a9
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e4a91c7d52b8"
down_revision: str | Sequence[str] | None = "b6e1d84f27a9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

HINT = (
    "(hint IS NULL) = (hint_diagnosis_id IS NULL) "
    "AND (hint IS NULL OR hint IN ('other_method', 'correct_details'))"
)
PARTS = "'message_reader', 'promise_reader', 'failure_explanation', 'purchase_investigator'"
MODES, MODE_PARTS = "ai_part_modes", "ck_ai_part_modes_part"
ANSWERS, ANSWER_VALUES = "ai_part_answers", "ck_ai_part_answers_values"
# What only this version can store.
NEW_FACTS = {
    "addresses with a hint": "resume_sessions WHERE hint IS NOT NULL",
    "a mode of the strategist": "ai_part_modes WHERE part = 'recovery_strategist'",
    "answers of the strategist": "ai_part_answers WHERE part = 'recovery_strategist'",
}


def guard(*, made: str = "", new: str = "", old: str = "") -> str:
    """The rules of an address. Without words of its own it is the one of 5b2e7c9a4d13."""
    return f"""CREATE OR REPLACE FUNCTION guard_resume_sessions() RETURNS trigger
LANGUAGE plpgsql AS $guard$
BEGIN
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
{made}        RETURN NEW;
    END IF;
    IF (NEW.id, NEW.token_sha256, NEW.purchase_id, NEW.recovery_case_id, NEW.recovery_action_id,
        NEW.provider, NEW.account_id, NEW.provider_order_id, NEW.amount_minor, NEW.currency,
        NEW.created_at, NEW.expires_at{new})
       IS DISTINCT FROM
       (OLD.id, OLD.token_sha256, OLD.purchase_id, OLD.recovery_case_id, OLD.recovery_action_id,
        OLD.provider, OLD.account_id, OLD.provider_order_id, OLD.amount_minor, OLD.currency,
        OLD.created_at, OLD.expires_at{old}) THEN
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
END
$guard$"""


KNOWN_CAUSE_ONLY = """        IF NEW.hint IS NOT NULL THEN
            PERFORM 1 FROM failure_diagnoses AS known
            WHERE known.id = NEW.hint_diagnosis_id AND known.purchase_id = NEW.purchase_id
              AND known.answer = 'known_cause';
            IF NOT FOUND THEN
                RAISE EXCEPTION 'A hint needs a known cause of this purchase'
                    USING ERRCODE = '23514';
            END IF;
        END IF;
"""


def _parts(known: str) -> None:
    op.drop_constraint(MODE_PARTS, MODES, type_="check")
    op.create_check_constraint(MODE_PARTS, MODES, f"part IN ({known})")
    op.drop_constraint(ANSWER_VALUES, ANSWERS, type_="check")
    op.create_check_constraint(
        ANSWER_VALUES,
        ANSWERS,
        f"part IN ({known}) AND mode IN ('off', 'recorded', 'shadow', 'assist', 'live') "
        "AND fate IN ('used', 'refused', 'no_answer') AND mode_version >= 0",
    )


def upgrade() -> None:
    op.add_column("resume_sessions", sa.Column("hint", sa.String(length=24), nullable=True))
    op.add_column("resume_sessions", sa.Column("hint_diagnosis_id", sa.UUID(), nullable=True))
    op.create_check_constraint("ck_resume_sessions_hint", "resume_sessions", HINT)
    op.execute(
        guard(
            made=KNOWN_CAUSE_ONLY,
            new=", NEW.hint, NEW.hint_diagnosis_id",
            old=", OLD.hint, OLD.hint_diagnosis_id",
        )
    )
    _parts(f"{PARTS}, 'recovery_strategist'")


def downgrade() -> None:
    """Refused once something is stored that the older version cannot keep."""
    connection = op.get_bind()
    held = [
        name
        for name, rows in NEW_FACTS.items()
        if connection.scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {rows})"))  # noqa: S608
    ]
    if held:
        raise RuntimeError(
            f"The older version cannot keep: {', '.join(held)}. Nothing was changed. "
            "Save them first, or stay on this version"
        )
    _parts(PARTS)
    op.execute(guard())
    op.drop_constraint("ck_resume_sessions_hint", "resume_sessions", type_="check")
    op.drop_column("resume_sessions", "hint_diagnosis_id")
    op.drop_column("resume_sessions", "hint")
