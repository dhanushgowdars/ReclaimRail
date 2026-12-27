"""Actions on the original order may run, and a credit may gain its better reason

The lock of 5b2e7c9a4d13 goes together with the approval rule that made it necessary (T-41).

Revision ID: 8e41d0b7c2f6
Revises: 5b2e7c9a4d13
Create Date: 2026-12-27 14:10:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "8e41d0b7c2f6"
down_revision: str | Sequence[str] | None = "5b2e7c9a4d13"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LOCK = "ck_recovery_actions_original_order_locked"
REFUSED = "status IN ('blocked', 'escalated', 'stopped')"

ONLY_A_JOIN = """\
        IF (to_jsonb(NEW) - 'purchase_id') IS DISTINCT FROM (to_jsonb(OLD) - 'purchase_id') THEN
            RAISE EXCEPTION 'A credit is not rewritten' USING ERRCODE = '23514';
        END IF;
"""
# Razorpay's event usually arrives before the browser's answer. When the browser then names the
# same payment, "paid while the address was open" becomes "reported by the address". Never back.
A_JOIN_OR_THE_BROWSER = """\
        IF (to_jsonb(NEW) - 'purchase_id' - 'basis')
           IS DISTINCT FROM (to_jsonb(OLD) - 'purchase_id' - 'basis') THEN
            RAISE EXCEPTION 'A credit is not rewritten' USING ERRCODE = '23514';
        END IF;
        IF NEW.basis <> OLD.basis AND NOT (
            OLD.basis = 'paid_while_address_open' AND NEW.basis = 'reported_by_address'
            AND EXISTS (
                SELECT 1 FROM resume_sessions AS address
                WHERE address.id = OLD.resume_session_id
                  AND address.reported_payment_id = OLD.provider_payment_id)
        ) THEN
            RAISE EXCEPTION 'A credit is not rewritten' USING ERRCODE = '23514';
        END IF;
"""


def guard(update_rule: str) -> str:
    """The function of 5b2e7c9a4d13. Only what an update may change is different."""
    return f"""CREATE OR REPLACE FUNCTION guard_recovery_credits() RETURNS trigger
LANGUAGE plpgsql AS $guard$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        -- Two purchases can turn out to be one. Everything else about a credit is final.
{update_rule}        PERFORM 1 FROM purchases
        WHERE id = OLD.purchase_id AND joined_into_id IS NOT NULL;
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
END
$guard$"""


def upgrade() -> None:
    """Upgrade schema."""
    op.drop_constraint(LOCK, "recovery_actions", type_="check")
    op.execute(guard(A_JOIN_OR_THE_BROWSER))


def downgrade() -> None:
    """Downgrade schema. Refused once an action on an original order was allowed."""
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM recovery_actions "
            f"WHERE action_type = 'resume_original_order' AND NOT ({REFUSED}))"
        )
    ):
        raise RuntimeError(
            "The older version cannot keep: allowed actions on an original order. Nothing was "
            "changed. Save them first, or stay on this version"
        )
    op.execute(guard(ONLY_A_JOIN))
    op.create_check_constraint(
        LOCK, "recovery_actions", f"action_type <> 'resume_original_order' OR {REFUSED}"
    )
