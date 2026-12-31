"""Let the mode "assist" be kept, for the reader of messages only

It switches nothing on. Without its gates a stored "assist" has no effect.

Revision ID: a4d7e1c95b38
Revises: f7c2b9e4a815
Create Date: 2026-12-30 23:30:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a4d7e1c95b38"
down_revision: str | Sequence[str] | None = "f7c2b9e4a815"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MODES, KEPT_MODES = "ai_part_modes", "ck_ai_part_modes_not_live"
ANSWERS, ANSWER_VALUES = "ai_part_answers", "ck_ai_part_answers_values"
KNOWN = "mode IN ('off', 'recorded', 'shadow')"
VALUES = (
    "part IN ('message_reader', 'promise_reader', 'failure_explanation', "
    "'purchase_investigator') AND mode IN ('off', 'recorded', 'shadow', {}'live') "
    "AND fate IN ('used', 'refused', 'no_answer') AND mode_version >= 0"
)


def _check(table: str, name: str, rule: str, *, old_rows_too: bool = True) -> None:
    op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, rule, postgresql_not_valid=not old_rows_too)


def upgrade() -> None:
    _check(MODES, KEPT_MODES, f"{KNOWN} OR (mode = 'assist' AND part = 'message_reader')")
    _check(ANSWERS, ANSWER_VALUES, VALUES.format("'assist', "))


def downgrade() -> None:
    """The older code knows no "assist". The part goes back to asking without an effect.

    What became of earlier answers is history and is not rewritten. The older code reads only the
    ones of "live", so these rows stay, and the older rule holds for every new one.
    One word does change: the older code tells a model from the rules by "shadow" alone, so the
    readings of models get it. Otherwise the words of a model would count as those of the rules.
    A receipt that was made with such a reading then says that this record has changed.
    """
    op.execute(
        f"UPDATE {MODES} SET mode = 'shadow', reason = 'The older version cannot assist', "
        "version = version + 1 WHERE mode = 'assist'"
    )
    op.execute(
        "UPDATE customer_message_readings SET shadow = true WHERE reader <> 'rules' AND NOT shadow"
    )
    _check(MODES, KEPT_MODES, KNOWN)
    _check(ANSWERS, ANSWER_VALUES, VALUES.format(""), old_rows_too=False)
