"""Keep each sentence that a pay page gave after another failure (AR-02, AR-03)

It switches nothing on and changes no address. Nothing is filled in for addresses from before.

Revision ID: a7d3e95b14c6
Revises: e4a91c7d52b8
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a7d3e95b14c6"
down_revision: str | Sequence[str] | None = "e4a91c7d52b8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "resume_session_hints"
GUARD = f"""CREATE FUNCTION guard_{TABLE}() RETURNS trigger
LANGUAGE plpgsql AS $guard$
BEGIN
    PERFORM 1
    FROM resume_sessions AS address
    JOIN failure_diagnoses AS known
      ON known.id = NEW.diagnosis_id AND known.purchase_id = address.purchase_id
     AND known.answer = 'known_cause'
    WHERE address.id = NEW.resume_session_id AND address.state = 'opened'
      AND NEW.given_at >= address.opened_at AND NEW.given_at < address.expires_at;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'A sentence needs an open page and a known cause of its purchase'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$guard$"""


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("resume_session_id", sa.UUID(), nullable=False),
        sa.Column("diagnosis_id", sa.UUID(), nullable=False),
        sa.Column("hint", sa.String(length=24), nullable=False),
        sa.Column("given_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "hint IN ('other_method', 'correct_details')", name="ck_resume_session_hints_hint"
        ),
        sa.ForeignKeyConstraint(
            ["resume_session_id"],
            ["resume_sessions.id"],
            name="fk_resume_session_hints_address",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["diagnosis_id"],
            ["failure_diagnoses.id"],
            name="fk_resume_session_hints_diagnosis",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_resume_session_hints")),
        sa.UniqueConstraint(
            "resume_session_id", "diagnosis_id", name="uq_resume_session_hints_diagnosis"
        ),
    )
    op.execute(GUARD)
    op.execute(
        f"CREATE TRIGGER guard_{TABLE} BEFORE INSERT ON {TABLE} "
        f"FOR EACH ROW EXECUTE FUNCTION guard_{TABLE}()"
    )
    op.execute(
        f"CREATE TRIGGER refuse_rewrite_{TABLE} BEFORE UPDATE ON {TABLE} "
        "FOR EACH ROW EXECUTE FUNCTION refuse_rewrite()"
    )


def downgrade() -> None:
    """Refused once a page gave a sentence: the older version has no place for it."""
    # Nobody adds a row between the look and the end.
    op.execute(f"LOCK TABLE {TABLE} IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {TABLE})")):  # noqa: S608
        raise RuntimeError(
            "The older version cannot keep: sentences that a page gave. Nothing was changed. "
            "Save them first, or stay on this version"
        )
    op.drop_table(TABLE)
    op.execute(f"DROP FUNCTION guard_{TABLE}()")
