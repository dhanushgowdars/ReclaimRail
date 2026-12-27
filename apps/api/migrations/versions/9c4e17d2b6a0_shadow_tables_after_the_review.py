"""Shadow tables after an independent review: no lock on product rows, and stricter guards

Nothing writes these tables before this version, so they are empty. If they are not, nothing is
changed. They lose their foreign keys to tables of the product: such a key holds the row of a
purchase, and a payment for it would have to wait for a part.

Revision ID: 9c4e17d2b6a0
Revises: 3d5a9e71c84b
Create Date: 2026-12-27 17:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "9c4e17d2b6a0"
down_revision: str | Sequence[str] | None = "3d5a9e71c84b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHANGED = (
    "failure_diagnoses",
    "failure_hypotheses",
    "provider_downtime_notices",
    "learning_settings",
    "experiment_assignments",
    "purchase_outcomes",
    "strategy_choices",
)
PRODUCT_KEYS = (
    ("failure_diagnoses", "purchase_id", "purchases"),
    ("experiment_assignments", "purchase_id", "purchases"),
    ("strategy_choices", "purchase_id", "purchases"),
    ("strategy_choices", "recovery_decision_id", "recovery_decisions"),
    ("provider_downtime_notices", "webhook_event_id", "webhook_events"),
)
PARTS = "'after_failed_payment', 'after_decision', 'after_downtime_event'"

# One at a time for each purchase: a second one would not see the first.
DIAGNOSIS = """
    PERFORM pg_advisory_xact_lock(hashtextextended('diagnosis:' || NEW.purchase_id::text, 0));
    SELECT * INTO before FROM failure_diagnoses
    WHERE purchase_id = NEW.purchase_id ORDER BY number DESC LIMIT 1;
    IF NEW.number <> coalesce(before.number, 0) + 1 THEN
        RAISE EXCEPTION 'The next diagnosis has the next number' USING ERRCODE = '23514';
    END IF;
    IF (NEW.rules_version, NEW.table_version, NEW.facts_sha256)
       = (before.rules_version, before.table_version, before.facts_sha256) THEN
        RAISE EXCEPTION 'Nothing has changed since the last diagnosis' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
"""
HYPOTHESIS = """
    SELECT * INTO asked FROM failure_diagnoses WHERE id = NEW.diagnosis_id;
    IF asked.answer <> 'hypothesis'
       OR (NEW.cause IS NOT NULL AND NOT asked.causes ? NEW.cause) THEN
        RAISE EXCEPTION 'The rules did not leave this cause open' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
"""
OLD_SETTING = """
    SELECT * INTO before FROM learning_settings
    WHERE account_id = NEW.account_id ORDER BY version DESC LIMIT 1;
    IF NOT FOUND THEN
        RETURN NEW;
    END IF;
    IF NEW.version <= before.version OR NEW.generation < before.generation
       OR (NEW.control_ppm <> before.control_ppm AND NEW.generation = before.generation) THEN
        RAISE EXCEPTION 'A changed share needs a new generation' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
"""
# A shop without a row is generation 1 with nobody left alone.
SETTING = """
    PERFORM pg_advisory_xact_lock(hashtextextended('learning:' || NEW.account_id, 0));
    SELECT * INTO before FROM learning_settings
    WHERE account_id = NEW.account_id ORDER BY version DESC LIMIT 1;
    IF NEW.version <> coalesce(before.version, 0) + 1
       OR NEW.generation < coalesce(before.generation, 1)
       OR (NEW.control_ppm <> coalesce(before.control_ppm, 0)
           AND NEW.generation = coalesce(before.generation, 1)) THEN
        RAISE EXCEPTION 'A changed share needs a new generation' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
"""
OUTCOME = """
    SELECT * INTO assigned FROM experiment_assignments WHERE purchase_id = NEW.purchase_id;
    SELECT * INTO before FROM purchase_outcomes
    WHERE purchase_id = NEW.purchase_id ORDER BY version DESC LIMIT 1;
    IF (NEW.price_minor, NEW.currency) IS DISTINCT FROM (assigned.price_minor, assigned.currency)
       OR NEW.due_at <= assigned.assigned_at
       OR NEW.version <> coalesce(before.version, 0) + 1
       OR NEW.due_at <> coalesce(before.due_at, NEW.due_at)
       OR NEW.read_at < coalesce(before.read_at, NEW.read_at) THEN
        RAISE EXCEPTION 'The outcome does not fit its assignment' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
"""
OLD_CHOICE = """
    IF TG_OP = 'UPDATE' THEN
        IF OLD.policy_answer IS NULL
           AND to_jsonb(NEW) - 'policy_answer' = to_jsonb(OLD) - 'policy_answer' THEN
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'A choice is never changed or drawn again' USING ERRCODE = '23514';
    END IF;
    SELECT count(*), sum(value::numeric), min(value::numeric), bool_and(value::numeric % 1 = 0)
    INTO listed, together, smallest, whole
    FROM jsonb_each_text(NEW.options);
    IF listed = 0 THEN
        IF NEW.drawn IS NOT NULL THEN
            RAISE EXCEPTION 'Nothing was allowed, so nothing was drawn' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;
    IF listed > 4 OR together <> 1000000 OR smallest < 0 OR NOT whole
       OR NEW.arm = 'control' OR NEW.drawn IS NULL OR NEW.drawn_ppm <= 0
       OR (NEW.options ->> NEW.drawn)::numeric IS DISTINCT FROM NEW.drawn_ppm
       OR NOT NEW.options ? NEW.fixed_option
       OR (NEW.state = 'fixed' AND NEW.drawn <> NEW.fixed_option) THEN
        RAISE EXCEPTION 'The stored options do not explain this choice' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
"""
# DEC-201: exactly the stored probabilities were used. The option follows from them and the draw.
CHOICE = """
    IF TG_OP = 'UPDATE' THEN
        IF OLD.policy_answer IS NULL
           AND to_jsonb(NEW) - 'policy_answer' = to_jsonb(OLD) - 'policy_answer' THEN
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'A choice is never changed or drawn again' USING ERRCODE = '23514';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM experiment_assignments
        WHERE (purchase_id, account_id, arm) = (NEW.purchase_id, NEW.account_id, NEW.arm)
    ) THEN
        RAISE EXCEPTION 'The group was not drawn like this' USING ERRCODE = '23514';
    END IF;
    IF jsonb_array_length(NEW.options) = 0 THEN
        IF NEW.drawn IS NOT NULL THEN
            RAISE EXCEPTION 'Nothing was allowed, so nothing was drawn' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;
    FOR pair IN
        SELECT value FROM jsonb_array_elements(NEW.options) WITH ORDINALITY ORDER BY ordinality
    LOOP
        IF jsonb_typeof(pair) <> 'array' OR jsonb_array_length(pair) <> 2
           OR jsonb_typeof(pair -> 0) <> 'string' OR jsonb_typeof(pair -> 1) <> 'number'
           OR (pair ->> 1)::numeric < 0 OR (pair ->> 1)::numeric % 1 <> 0
           OR pair ->> 0 = ANY(keys) THEN
            RAISE EXCEPTION 'An option is its name and its probability' USING ERRCODE = '23514';
        END IF;
        keys := keys || (pair ->> 0);
        IF NEW.draw >= together AND NEW.draw < together + (pair ->> 1)::numeric THEN
            follows := pair;
        END IF;
        together := together + (pair ->> 1)::numeric;
    END LOOP;
    IF cardinality(keys) > 4 OR together <> 1000000 OR NEW.arm = 'control' OR follows IS NULL
       OR (NEW.drawn, NEW.drawn_ppm) IS DISTINCT FROM (follows ->> 0, (follows ->> 1)::int)
       OR NEW.fixed_option <> ALL(keys)
       OR (NEW.state = 'fixed' AND NEW.drawn <> NEW.fixed_option) THEN
        RAISE EXCEPTION 'The stored options do not explain this choice' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
"""
NEW_GUARDS = {
    "failure_diagnoses": (DIAGNOSIS, "DECLARE before failure_diagnoses%ROWTYPE;\n"),
    "failure_hypotheses": (HYPOTHESIS, "DECLARE asked failure_diagnoses%ROWTYPE;\n"),
    "purchase_outcomes": (
        OUTCOME,
        "DECLARE assigned experiment_assignments%ROWTYPE; before purchase_outcomes%ROWTYPE;\n",
    ),
}
FORMS = "jsonb_typeof(beliefs) = 'object' AND jsonb_typeof(wins) = 'array' AND amount_minor > 0"
SHORT_CERTAINTY = (
    "CASE answer WHEN 'known_cause' THEN jsonb_array_length(causes) = 1 "
    "AND jsonb_array_length(cited_facts) >= 1 "
    "WHEN 'hypothesis' THEN jsonb_array_length(causes) >= 1 {}"
    "ELSE jsonb_array_length(causes) = 0 END"
)


def _function(name: str, body: str, declare: str) -> str:
    return (
        f"CREATE OR REPLACE FUNCTION {name}() RETURNS trigger LANGUAGE plpgsql AS $guard$\n"
        f"{declare}BEGIN{body}END\n$guard$"
    )


def _shared_guards(setting: str, choice: str, declare_choice: str) -> None:
    op.execute(
        _function("guard_learning_settings", setting, "DECLARE before learning_settings%ROWTYPE;\n")
    )
    op.execute(_function("guard_strategy_choices", choice, declare_choice))


def _check(table: str, name: str, rule: str) -> None:
    op.drop_constraint(op.f(name), table, type_="check")
    op.create_check_constraint(op.f(name), table, rule)


def _only_when_empty(tables: Sequence[str]) -> None:
    connection = op.get_bind()
    # Nobody adds a row between the look and the end.
    op.execute(f"LOCK TABLE {', '.join(tables)} IN ACCESS EXCLUSIVE MODE")
    held = [
        table
        for table in tables
        if connection.scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {table})"))
    ]
    if held:
        raise RuntimeError(
            f"These tables change their form and hold rows: {', '.join(held)}. "
            "Nothing was changed. Save them first, or stay on this version"
        )


def upgrade() -> None:
    """Upgrade schema."""
    _only_when_empty(CHANGED)
    # Notes of work of parts that never existed.
    op.execute("DELETE FROM shadow_jobs")
    for table, column, target in PRODUCT_KEYS:
        op.drop_constraint(op.f(f"fk_{table}_{column}_{target}"), table, type_="foreignkey")

    op.add_column("failure_diagnoses", sa.Column("number", sa.Integer(), nullable=False))
    op.drop_constraint("uq_failure_diagnoses_same_facts", "failure_diagnoses", type_="unique")
    op.create_unique_constraint(
        "uq_failure_diagnoses_number", "failure_diagnoses", ["purchase_id", "number"]
    )
    op.create_check_constraint(
        op.f("ck_failure_diagnoses_number"), "failure_diagnoses", "number >= 1"
    )
    _check(
        "failure_diagnoses",
        "ck_failure_diagnoses_certainty",
        SHORT_CERTAINTY.format("AND jsonb_array_length(cited_facts) >= 1 "),
    )
    op.alter_column("provider_downtimes", "method", type_=sa.String(length=64))
    op.add_column(
        "strategy_choices",
        sa.Column("settings_used", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    )
    _check(
        "strategy_choices",
        "ck_strategy_choices_forms",
        f"jsonb_typeof(options) = 'array' AND jsonb_typeof(settings_used) = 'object' AND {FORMS}",
    )
    _jobs(("part", "subject_id", "happened_at"), "'diagnosis_every_hour', 'learning_every_hour'")

    _shared_guards(
        SETTING,
        CHOICE,
        "DECLARE pair jsonb; follows jsonb; keys text[] := '{}'; together numeric := 0;\n",
    )
    for table, (body, declare) in NEW_GUARDS.items():
        op.execute(_function(f"guard_{table}", body, declare))
        op.execute(
            f"CREATE TRIGGER guard_{table} BEFORE INSERT ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION guard_{table}()"
        )


def _jobs(key: Sequence[str], hourly: str) -> None:
    op.drop_constraint("uq_shadow_jobs_subject", "shadow_jobs", type_="unique")
    op.create_unique_constraint("uq_shadow_jobs_subject", "shadow_jobs", list(key))
    _check("shadow_jobs", "ck_shadow_jobs_part", f"part IN ({PARTS}, {hourly})")


def downgrade() -> None:
    """Downgrade schema. Refused once a table holds anything: the older form cannot keep it."""
    _only_when_empty((*CHANGED, "provider_downtimes"))
    for table in NEW_GUARDS:
        op.execute(f"DROP TRIGGER guard_{table} ON {table}")
        op.execute(f"DROP FUNCTION guard_{table}()")
    _shared_guards(
        OLD_SETTING,
        OLD_CHOICE,
        "DECLARE listed int; together numeric; smallest numeric; whole boolean;\n",
    )
    op.execute("DELETE FROM shadow_jobs")
    _jobs(("part", "subject_id"), "'every_hour'")
    _check(
        "strategy_choices",
        "ck_strategy_choices_forms",
        f"jsonb_typeof(options) = 'object' AND {FORMS}",
    )
    op.drop_column("strategy_choices", "settings_used")
    op.alter_column("provider_downtimes", "method", type_=sa.String(length=32))
    _check("failure_diagnoses", "ck_failure_diagnoses_certainty", SHORT_CERTAINTY.format(""))
    op.drop_constraint(op.f("ck_failure_diagnoses_number"), "failure_diagnoses", type_="check")
    op.drop_constraint("uq_failure_diagnoses_number", "failure_diagnoses", type_="unique")
    op.drop_column("failure_diagnoses", "number")
    op.create_unique_constraint(
        "uq_failure_diagnoses_same_facts",
        "failure_diagnoses",
        ["purchase_id", "rules_version", "table_version", "facts_sha256"],
    )
    for table, column, target in PRODUCT_KEYS:
        op.create_foreign_key(
            op.f(f"fk_{table}_{column}_{target}"),
            table,
            target,
            [column],
            ["id"],
            ondelete="RESTRICT",
        )
