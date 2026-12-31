"""Remember with the job that contact waits for its reading

Until now this was worked out from the mode of the shop, so a change of the mode could end the wait.

Revision ID: c3f8a2d61e07
Revises: a4d7e1c95b38
Create Date: 2026-12-31 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c3f8a2d61e07"
down_revision: str | Sequence[str] | None = "a4d7e1c95b38"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JOBS = "customer_message_ai_jobs"


def upgrade() -> None:
    op.add_column(
        JOBS, sa.Column("holds_contact", sa.Boolean(), server_default=sa.false(), nullable=False)
    )
    # What waited by the older rule still waits.
    op.execute(
        f"UPDATE {JOBS} AS job SET holds_contact = true "
        "FROM customer_messages AS message, ai_part_modes AS mode "
        "WHERE message.id = job.message_id AND mode.account_id = message.account_id "
        "AND mode.part = 'message_reader' AND job.state IN ('queued', 'running') "
        "AND (mode.mode = 'assist' "
        "OR (mode.open_notice IS NOT NULL AND job.created_at <= mode.changed_at))"
    )
    op.create_index(
        "ix_customer_message_ai_jobs_holding",
        JOBS,
        ["give_up_at"],
        postgresql_where=sa.text("holds_contact AND state IN ('queued', 'running')"),
    )


def downgrade() -> None:
    """The older code works the wait out from the mode of the shop, and forgets it with "assist".

    The step before this one takes "assist" away. So what still waits is given to a person first.
    """
    op.execute(
        "UPDATE customer_messages AS message SET "
        "review_reasons = message.review_reasons || ARRAY['not_understood']::varchar[], "
        "ai_review_reasons = message.ai_review_reasons || ARRAY['not_understood']::varchar[], "
        "pause_due_at = CASE WHEN message.pause_state = 'none' "
        "THEN now() + interval '24 hours' ELSE message.pause_due_at END, "
        "pause_state = CASE WHEN message.pause_state = 'none' "
        "THEN 'waiting' ELSE message.pause_state END "
        f"FROM {JOBS} AS job WHERE job.message_id = message.id AND job.holds_contact "
        "AND job.state IN ('queued', 'running') AND message.resolved_at IS NULL "
        "AND NOT message.contact_stopped "
        "AND NOT message.review_reasons && ARRAY['not_understood', 'unsure_stop']::varchar[]"
    )
    op.drop_index("ix_customer_message_ai_jobs_holding", table_name=JOBS)
    op.drop_column(JOBS, "holds_contact")
