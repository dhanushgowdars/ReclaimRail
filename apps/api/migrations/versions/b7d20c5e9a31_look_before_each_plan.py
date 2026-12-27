"""A look right before each plan, a draw that needs no decision yet, and payments that are missing

`decision_looks` says what was known before a plan was made and what the parts would have said. A
choice can now stand before the decision: then it names the plan instead. A downtime says when we
last changed it, so that older decisions are looked at again. `missing_payment_checks` holds the
limit of the questions about a payment that only our link names.

Going back is refused while one of the new rows exists: the older form cannot keep it.

Revision ID: b7d20c5e9a31
Revises: 9c4e17d2b6a0
Create Date: 2026-12-27 21:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "b7d20c5e9a31"
down_revision: str | Sequence[str] | None = "9c4e17d2b6a0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)
JSONB = postgresql.JSONB(astext_type=sa.Text())
MOMENT = sa.DateTime(timezone=True)


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "decision_looks",
        sa.Column("id", UUID, nullable=False),
        sa.Column("recovery_case_id", UUID, nullable=False),
        sa.Column("purchase_id", UUID, nullable=True),
        sa.Column("account_id", sa.String(length=128), nullable=True),
        sa.Column("decided_for", MOMENT, nullable=False),
        sa.Column("looked_at", MOMENT, nullable=False),
        sa.Column("diagnosis", sa.String(length=16), nullable=False),
        sa.Column("diagnosis_id", UUID, nullable=True),
        sa.Column("cause", sa.String(length=32), nullable=False),
        sa.Column("cause_is_certain", sa.Boolean(), nullable=False),
        sa.Column("outage", sa.String(length=16), nullable=False),
        sa.Column("outages", JSONB, nullable=False),
        sa.Column("outage_pauses", sa.Boolean(), nullable=False),
        sa.Column("strategy", sa.String(length=16), nullable=False),
        sa.Column("options", JSONB, nullable=False),
        sa.Column("policy_answer", sa.String(length=32), nullable=True),
        sa.Column(
            "decided_by",
            sa.String(length=16),
            server_default=sa.text("'fixed_rule'"),
            nullable=False,
        ),
        sa.Column("problems", JSONB, nullable=False),
        sa.Column("took_ms", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "diagnosis IN ('off', 'fresh', 'none', 'late', 'failed') "
            "AND (diagnosis = 'fresh') = (diagnosis_id IS NOT NULL) "
            "AND (diagnosis = 'fresh' OR (cause = 'unclear' AND NOT cause_is_certain))",
            name=op.f("ck_decision_looks_diagnosis"),
        ),
        sa.CheckConstraint(
            "outage IN ('read', 'late', 'failed') "
            "AND (outage = 'read' OR (jsonb_array_length(outages) = 0 AND NOT outage_pauses))",
            name=op.f("ck_decision_looks_outage"),
        ),
        sa.CheckConstraint(
            "strategy IN ('off', 'drawn', 'drawn_before', 'not_eligible', 'late', 'failed')",
            name=op.f("ck_decision_looks_strategy"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(outages) = 'array' AND jsonb_typeof(options) = 'array' "
            "AND jsonb_typeof(problems) = 'array' AND took_ms >= 0",
            name=op.f("ck_decision_looks_forms"),
        ),
        sa.CheckConstraint("decided_by = 'fixed_rule'", name=op.f("ck_decision_looks_shadow")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_decision_looks")),
    )
    op.create_index("ix_decision_looks_case", "decision_looks", ["recovery_case_id", "looked_at"])
    op.create_index("ix_decision_looks_purchase", "decision_looks", ["purchase_id", "looked_at"])
    op.execute(
        "CREATE FUNCTION guard_decision_looks() RETURNS trigger LANGUAGE plpgsql AS $guard$\n"
        "BEGIN\n"
        "    RAISE EXCEPTION 'A look is never rewritten' USING ERRCODE = '23514';\n"
        "END\n$guard$"
    )
    op.execute(
        "CREATE TRIGGER guard_decision_looks BEFORE UPDATE ON decision_looks "
        "FOR EACH ROW EXECUTE FUNCTION guard_decision_looks()"
    )

    op.alter_column("strategy_choices", "recovery_decision_id", existing_type=UUID, nullable=True)
    op.add_column("strategy_choices", sa.Column("agent_run_id", UUID, nullable=True))
    op.create_check_constraint(
        op.f("ck_strategy_choices_for"),
        "strategy_choices",
        "num_nonnulls(recovery_decision_id, agent_run_id) = 1",
    )

    op.add_column(
        "provider_downtimes",
        sa.Column("changed_at", MOMENT, server_default=sa.text("now()"), nullable=False),
    )

    op.create_table(
        "missing_payment_checks",
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("provider_payment_id", sa.String(length=128), nullable=False),
        sa.Column("purchase_id", UUID, nullable=False),
        sa.Column("noted_at", MOMENT, nullable=False),
        sa.Column("tries", sa.Integer(), server_default="0", nullable=False),
        sa.Column("next_try_at", MOMENT, nullable=True),
        sa.Column("last_problem", sa.String(length=64), nullable=True),
        sa.Column("found_at", MOMENT, nullable=True),
        sa.Column("given_up_at", MOMENT, nullable=True),
        sa.CheckConstraint("tries >= 0", name=op.f("ck_missing_payment_checks_tries")),
        sa.CheckConstraint(
            "num_nonnulls(found_at, given_up_at) <= 1 "
            "AND (next_try_at IS NULL) = (num_nonnulls(found_at, given_up_at) = 1)",
            name=op.f("ck_missing_payment_checks_state"),
        ),
        sa.CheckConstraint(
            "given_up_at IS NULL OR last_problem IS NOT NULL",
            name=op.f("ck_missing_payment_checks_reason"),
        ),
        sa.PrimaryKeyConstraint(
            "provider", "provider_payment_id", name=op.f("pk_missing_payment_checks")
        ),
    )
    op.create_index(
        "ix_missing_payment_checks_waiting",
        "missing_payment_checks",
        ["next_try_at"],
        postgresql_where=sa.text("next_try_at IS NOT NULL"),
    )


def downgrade() -> None:
    """Downgrade schema. Refused while a row exists that the older form cannot keep."""
    connection = op.get_bind()
    op.execute(
        "LOCK TABLE decision_looks, missing_payment_checks, strategy_choices "
        "IN ACCESS EXCLUSIVE MODE"
    )
    held = [
        name
        for name, rows in (
            ("decision_looks", "decision_looks"),
            ("missing_payment_checks", "missing_payment_checks"),
            ("strategy_choices", "strategy_choices WHERE recovery_decision_id IS NULL"),
        )
        if connection.scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {rows})"))
    ]
    if held:
        raise RuntimeError(
            f"These tables hold rows that the older form cannot keep: {', '.join(held)}. "
            "Nothing was changed. Save them first, or stay on this version"
        )
    op.drop_table("missing_payment_checks")
    op.drop_column("provider_downtimes", "changed_at")
    op.drop_constraint(op.f("ck_strategy_choices_for"), "strategy_choices", type_="check")
    op.drop_column("strategy_choices", "agent_run_id")
    op.alter_column("strategy_choices", "recovery_decision_id", existing_type=UUID, nullable=False)
    op.drop_table("decision_looks")
    op.execute("DROP FUNCTION guard_decision_looks()")
