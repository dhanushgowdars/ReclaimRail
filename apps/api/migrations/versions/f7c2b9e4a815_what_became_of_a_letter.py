"""Keep what a shop says about its letter, and two more reasons for the end of an address

Revision ID: f7c2b9e4a815
Revises: e6a4c1d95b70
Create Date: 2026-12-30 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f7c2b9e4a815"
down_revision: str | Sequence[str] | None = "e6a4c1d95b70"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_REASONS = (
    "'purchase_paid', 'customer_stopped', 'dispute', 'newer_order', 'purchase_joined', "
    "'needs_person', 'recovery_ended', 'purchase_ended', 'amount_changed'"
)
NEW_REASONS = "'too_little_time', 'not_written'"
CLOSE = "close_reason IS NULL OR close_reason IN ({})"
COLUMNS = (
    ("outcome", sa.String(16)),
    ("outcome_reason", sa.String(32)),
    ("outcome_at", sa.DateTime(timezone=True)),
    ("outcome_conflict_at", sa.DateTime(timezone=True)),
    ("returned_contact_at", sa.DateTime(timezone=True)),
)
CHECKS = {
    "ck_merchant_deliveries_outcome": (
        "outcome IS NULL OR (outcome IN ('written', 'not_written', 'unclear') "
        "AND kind = 'recovery.intent' AND attempt_count >= 1)"
    ),
    "ck_merchant_deliveries_outcome_parts": (
        "(outcome IS NULL) = (outcome_at IS NULL) "
        "AND (outcome IS NOT DISTINCT FROM 'not_written') = (outcome_reason IS NOT NULL) "
        "AND (outcome_conflict_at IS NULL OR outcome IS NOT NULL)"
    ),
    "ck_merchant_deliveries_returned_contact": (
        "returned_contact_at IS NULL "
        "OR (outcome IS NOT DISTINCT FROM 'not_written' AND outcome_conflict_at IS NULL)"
    ),
}
# A shop that says what became of its letter has the message, whatever became of our tries.
HEARD = """\
        OR (OLD.status IN ('waiting', 'needs_person') AND NEW.status = 'confirmed'
            AND OLD.outcome IS NULL AND NEW.outcome IS NOT NULL)
"""
FIRST_WORD_STAYS = """\
    IF (OLD.outcome IS NOT NULL
        AND (NEW.outcome, NEW.outcome_reason, NEW.outcome_at)
            IS DISTINCT FROM (OLD.outcome, OLD.outcome_reason, OLD.outcome_at))
       OR (OLD.outcome_conflict_at IS NOT NULL
           AND NEW.outcome_conflict_at IS DISTINCT FROM OLD.outcome_conflict_at)
       -- A contact is given back together with the word that proves it, and never later.
       OR (NEW.returned_contact_at IS NOT NULL
           AND NEW.returned_contact_at IS DISTINCT FROM OLD.returned_contact_at
           AND OLD.outcome IS NOT NULL) THEN
        RAISE EXCEPTION 'What a shop said about its letter is not rewritten'
            USING ERRCODE = '23514';
    END IF;
"""


def guard(*, heard: str = "", first_word: str = "") -> str:
    """The function of 5b2e7c9a4d13. Only the two inserted parts are new."""
    return f"""CREATE OR REPLACE FUNCTION guard_merchant_deliveries() RETURNS trigger
LANGUAGE plpgsql AS $guard$
BEGIN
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
{first_word}    IF NEW.claim_token IS NOT NULL AND NEW.claim_token IS DISTINCT FROM OLD.claim_token
       AND NEW.attempt_count <> OLD.attempt_count + 1 THEN
        RAISE EXCEPTION 'A worker that takes a message counts its try' USING ERRCODE = '23514';
    END IF;
    IF NEW.status <> OLD.status AND NOT (
        (OLD.status = 'waiting' AND NEW.status IN ('sending', 'needs_person', 'cancelled'))
        OR (OLD.status = 'sending'
            AND NEW.status IN ('waiting', 'confirmed', 'needs_person', 'cancelled'))
        OR (OLD.status = 'needs_person' AND NEW.status IN ('waiting', 'cancelled'))
{heard}    ) THEN
        RAISE EXCEPTION 'A message cannot go from % to %', OLD.status, NEW.status
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$guard$"""


def _close_reasons(allowed: str) -> None:
    op.drop_constraint("ck_resume_sessions_close_reason", "resume_sessions", type_="check")
    op.create_check_constraint(
        "ck_resume_sessions_close_reason", "resume_sessions", CLOSE.format(allowed)
    )


def upgrade() -> None:
    """Upgrade schema."""
    for name, kind in COLUMNS:
        op.add_column("merchant_deliveries", sa.Column(name, kind, nullable=True))
    for name, rule in CHECKS.items():
        op.create_check_constraint(name, "merchant_deliveries", rule)
    _close_reasons(f"{OLD_REASONS}, {NEW_REASONS}")
    op.execute(guard(heard=HEARD, first_word=FIRST_WORD_STAYS))


def downgrade() -> None:
    """Downgrade schema. Refused while a row exists that the older form cannot keep."""
    connection = op.get_bind()
    op.execute("LOCK TABLE merchant_deliveries, resume_sessions IN ACCESS EXCLUSIVE MODE")
    held = [
        name
        for name in (
            "merchant_deliveries WHERE outcome IS NOT NULL",
            f"resume_sessions WHERE close_reason IN ({NEW_REASONS})",
        )
        if connection.scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {name})"))
    ]
    if held:
        raise RuntimeError(
            f"These tables hold rows that the older form cannot keep: {', '.join(held)}. "
            "Nothing was changed. Save them first, or stay on this version"
        )
    op.execute(guard())
    _close_reasons(OLD_REASONS)
    for name in reversed(CHECKS):
        op.drop_constraint(name, "merchant_deliveries", type_="check")
    for name, _ in reversed(COLUMNS):
        op.drop_column("merchant_deliveries", name)
