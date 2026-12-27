"""Tables for diagnosis, downtimes, control group and learning, in the shadow

Nothing that plans, approves, executes or credits reads them. A recovery link also remembers when
Razorpay was last asked about it.

Revision ID: 3d5a9e71c84b
Revises: 8e41d0b7c2f6
Create Date: 2026-12-27 15:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "3d5a9e71c84b"
down_revision: str | Sequence[str] | None = "8e41d0b7c2f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Records of what was known, drawn or answered at one time. A correction is a new row.
NEVER_REWRITTEN = (
    "failure_diagnoses",
    "failure_hypotheses",
    "provider_downtime_notices",
    "learning_settings",
    "experiment_assignments",
    "purchase_outcomes",
)
# Going back would lose these. The other new tables hold only pace, a cache and notes of work.
KEPT = (*NEVER_REWRITTEN, "strategy_choices", "provider_downtimes")
NO_REWRITE = """
    RAISE EXCEPTION 'A row of % is never rewritten', TG_TABLE_NAME USING ERRCODE = '23514';
"""
# Notices arrive late and in any order. The code decides which one counts; this stops a mistake.
DOWNTIME = """
    IF (NEW.provider, NEW.account_id, NEW.origin, NEW.downtime_id) IS DISTINCT FROM
       (OLD.provider, OLD.account_id, OLD.origin, OLD.downtime_id) THEN
        RAISE EXCEPTION 'A downtime keeps its shop, origin and ID' USING ERRCODE = '23514';
    END IF;
    IF OLD.status IN ('resolved', 'cancelled') AND NEW.status NOT IN ('resolved', 'cancelled') THEN
        RAISE EXCEPTION 'A downtime that ended does not begin again' USING ERRCODE = '23514';
    END IF;
    IF NEW.confirmed_at < OLD.confirmed_at OR
       ((NEW.status IN ('resolved', 'cancelled')) = (OLD.status IN ('resolved', 'cancelled'))
        AND NEW.updated_at < OLD.updated_at) THEN
        RAISE EXCEPTION 'An older word about a downtime' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
"""
# A new share is a new calculation: groups drawn with different shares are never mixed.
SETTING = """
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
# DEC-201: exactly the stored probabilities were used, and together they are one.
CHOICE = """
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


def _function(name: str, body: str, declare: str = "") -> str:
    return (
        f"CREATE FUNCTION {name}() RETURNS trigger LANGUAGE plpgsql AS $guard$\n"
        f"{declare}BEGIN{body}END\n$guard$"
    )


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "downtime_read_states",
        sa.Column("account_id", sa.String(length=128), nullable=False),
        sa.Column("origin", sa.String(length=24), nullable=False),
        sa.Column("next_read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failures_in_a_row", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_failure", sa.String(length=64), nullable=True),
        sa.Column("incomplete_in_a_row", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "given_up",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "failures_in_a_row >= 0 AND incomplete_in_a_row >= 0 AND jsonb_typeof(given_up) = "
            "'array'",
            name="ck_downtime_read_states_counts",
        ),
        sa.CheckConstraint(
            "origin IN ('provider_live', 'provider_test_mode', 'replay')",
            name="ck_downtime_read_states_origin",
        ),
        sa.PrimaryKeyConstraint("account_id", "origin", name=op.f("pk_downtime_read_states")),
    )
    op.create_table(
        "learning_settings",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("account_id", sa.String(length=128), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("control_ppm", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(length=16), server_default=sa.text("'fixed'"), nullable=False),
        sa.Column("floor_ppm", sa.Integer(), server_default=sa.text("50000"), nullable=False),
        sa.Column("allowed_state", sa.String(length=16), nullable=True),
        sa.Column("allowed_by", sa.String(length=128), nullable=True),
        sa.Column("allowed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("changed_by", sa.String(length=128), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "num_nulls(allowed_state, allowed_by, allowed_at) IN (0, 3) AND (allowed_state IS "
            "NULL OR allowed_state IN ('exploring', 'learned'))",
            name="ck_learning_settings_allowed",
        ),
        sa.CheckConstraint(
            "state IN ('fixed', 'exploring', 'learned')", name="ck_learning_settings_state"
        ),
        sa.CheckConstraint(
            "floor_ppm > 0 AND floor_ppm < 250000", name="ck_learning_settings_floor"
        ),
        sa.CheckConstraint(
            "version >= 1 AND generation >= 1 AND control_ppm BETWEEN 0 AND 500000",
            name="ck_learning_settings_control",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_learning_settings")),
        sa.UniqueConstraint("account_id", "version", name="uq_learning_settings_version"),
    )
    op.create_table(
        "option_beliefs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("account_id", sa.String(length=128), nullable=False),
        sa.Column("cause", sa.String(length=32), nullable=False),
        sa.Column("band", sa.String(length=32), nullable=False),
        sa.Column("beliefs", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("basis", sa.String(length=64), nullable=False),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "jsonb_typeof(beliefs) = 'object' AND basis ~ '^[0-9a-f]{64}$'",
            name="ck_option_beliefs_form",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_option_beliefs")),
        sa.UniqueConstraint("account_id", "cause", "band", name="uq_option_beliefs_group"),
    )
    op.create_table(
        "provider_downtimes",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("account_id", sa.String(length=128), nullable=False),
        sa.Column("origin", sa.String(length=24), nullable=False),
        sa.Column("downtime_id", sa.String(length=128), nullable=False),
        sa.Column("method", sa.String(length=32), nullable=False),
        sa.Column("instrument", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("unknown_fields", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("severities", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("scheduled", sa.Boolean(), nullable=False),
        sa.Column("begins_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("gone_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("asks", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_asked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "stored_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.CheckConstraint(
            "jsonb_typeof(instrument) = 'object' AND jsonb_typeof(unknown_fields) = 'array' AND "
            "jsonb_typeof(severities) = 'array' AND jsonb_array_length(severities) >= 1",
            name="ck_provider_downtimes_forms",
        ),
        sa.CheckConstraint(
            "origin IN ('provider_live', 'provider_test_mode', 'replay')",
            name="ck_provider_downtimes_origin",
        ),
        sa.CheckConstraint(
            "severity IN ('low', 'medium', 'high')", name="ck_provider_downtimes_severity"
        ),
        sa.CheckConstraint(
            "status IN ('scheduled', 'started', 'updated', 'resolved', 'cancelled')",
            name="ck_provider_downtimes_status",
        ),
        sa.CheckConstraint("asks >= 0", name="ck_provider_downtimes_asks"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_provider_downtimes")),
        sa.UniqueConstraint(
            "provider", "account_id", "origin", "downtime_id", name="uq_provider_downtimes_id"
        ),
    )
    op.create_index(
        "ix_provider_downtimes_not_over",
        "provider_downtimes",
        ["account_id", "origin"],
        unique=False,
        postgresql_where=sa.text("status NOT IN ('resolved', 'cancelled') AND gone_at IS NULL"),
    )
    op.create_table(
        "shadow_jobs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("part", sa.String(length=32), nullable=False),
        sa.Column("subject_id", sa.UUID(), nullable=False),
        sa.Column("happened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tries", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("next_try_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("done_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(length=128), nullable=True),
        sa.CheckConstraint(
            "part IN ('after_failed_payment', 'after_decision', 'after_downtime_event', "
            "'every_hour')",
            name="ck_shadow_jobs_part",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shadow_jobs")),
        sa.UniqueConstraint("part", "subject_id", name="uq_shadow_jobs_subject"),
    )
    op.create_index(
        "ix_shadow_jobs_waiting",
        "shadow_jobs",
        ["next_try_at"],
        unique=False,
        postgresql_where=sa.text("done_at IS NULL"),
    )
    op.create_table(
        "experiment_assignments",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("purchase_id", sa.UUID(), nullable=False),
        sa.Column("account_id", sa.String(length=128), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("arm", sa.String(length=16), nullable=False),
        sa.Column("control_ppm", sa.Integer(), nullable=False),
        sa.Column("draw", sa.Integer(), nullable=False),
        sa.Column("price_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("in_force", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "control_ppm BETWEEN 0 AND 500000 AND draw >= 0 AND draw < 1000000 AND arm = CASE "
            "WHEN draw < control_ppm THEN 'control' ELSE 'contacted' END",
            name="ck_experiment_assignments_drawn",
        ),
        sa.CheckConstraint(
            "generation >= 1 AND price_minor > 0 AND currency ~ '^[A-Z]{3}$'",
            name="ck_experiment_assignments_values",
        ),
        sa.CheckConstraint("NOT in_force", name="ck_experiment_assignments_shadow"),
        sa.ForeignKeyConstraint(
            ["purchase_id"],
            ["purchases.id"],
            name=op.f("fk_experiment_assignments_purchase_id_purchases"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_experiment_assignments")),
        sa.UniqueConstraint("purchase_id", name="uq_experiment_assignments_purchase"),
    )
    op.create_index(
        "ix_experiment_assignments_group",
        "experiment_assignments",
        ["account_id", "generation", "assigned_at"],
        unique=False,
    )
    op.create_table(
        "failure_diagnoses",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("purchase_id", sa.UUID(), nullable=False),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("rules_version", sa.String(length=64), nullable=False),
        sa.Column("table_version", sa.String(length=64), nullable=False),
        sa.Column("facts_sha256", sa.String(length=64), nullable=False),
        sa.Column("answer", sa.String(length=24), nullable=False),
        sa.Column("reason", sa.String(length=40), nullable=False),
        sa.Column("causes", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("favoured_cause", sa.String(length=32), nullable=True),
        sa.Column("about", sa.String(length=64), nullable=True),
        sa.Column("cited_facts", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("gaps", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("records", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("simulated", sa.Boolean(), nullable=False),
        sa.Column("diagnosed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "CASE answer WHEN 'known_cause' THEN jsonb_array_length(causes) = 1 AND "
            "jsonb_array_length(cited_facts) >= 1 WHEN 'hypothesis' THEN "
            "jsonb_array_length(causes) >= 1 ELSE jsonb_array_length(causes) = 0 END",
            name="ck_failure_diagnoses_certainty",
        ),
        sa.CheckConstraint(
            "answer IN ('known_cause', 'hypothesis', 'evidence_missing', 'cannot_be_known', "
            "'nothing_failed')",
            name="ck_failure_diagnoses_answer",
        ),
        sa.CheckConstraint("facts_sha256 ~ '^[0-9a-f]{64}$'", name="ck_failure_diagnoses_facts"),
        sa.CheckConstraint(
            "jsonb_typeof(causes) = 'array' AND jsonb_typeof(cited_facts) = 'array' AND "
            "jsonb_typeof(gaps) = 'array' AND jsonb_typeof(records) = 'object'",
            name="ck_failure_diagnoses_forms",
        ),
        sa.CheckConstraint(
            'causes <@ \'["wrong_details", "insufficient_funds", "limit_reached", '
            '"instrument_unusable", "declined_by_bank", "risk_check", '
            '"cancelled_by_customer", "not_finished_in_time", "no_bank_answer", '
            '"bank_or_app_down", "provider_problem", "shop_setup", '
            '"order_already_paid"]\'::jsonb AND (favoured_cause IS NULL OR causes @> '
            "to_jsonb(favoured_cause::text))",
            name="ck_failure_diagnoses_causes",
        ),
        sa.ForeignKeyConstraint(
            ["purchase_id"],
            ["purchases.id"],
            name=op.f("fk_failure_diagnoses_purchase_id_purchases"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_failure_diagnoses")),
        sa.UniqueConstraint(
            "purchase_id",
            "rules_version",
            "table_version",
            "facts_sha256",
            name="uq_failure_diagnoses_same_facts",
        ),
    )
    op.create_table(
        "provider_downtime_notices",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("webhook_event_id", sa.UUID(), nullable=False),
        sa.Column("provider_downtime_id", sa.UUID(), nullable=False),
        sa.Column("effect", sa.String(length=16), nullable=False),
        sa.Column("handled_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "effect IN ('new', 'changed', 'confirmed', 'ignored')",
            name="ck_provider_downtime_notices_effect",
        ),
        sa.ForeignKeyConstraint(
            ["provider_downtime_id"],
            ["provider_downtimes.id"],
            name=op.f("fk_provider_downtime_notices_provider_downtime_id_provider_downtimes"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["webhook_event_id"],
            ["webhook_events.id"],
            name=op.f("fk_provider_downtime_notices_webhook_event_id_webhook_events"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_provider_downtime_notices")),
        sa.UniqueConstraint("webhook_event_id", name="uq_provider_downtime_notices_event"),
    )
    op.create_index(
        "ix_provider_downtime_notices_downtime",
        "provider_downtime_notices",
        ["provider_downtime_id"],
        unique=False,
    )
    op.create_table(
        "failure_hypotheses",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("diagnosis_id", sa.UUID(), nullable=False),
        sa.Column("outcome", sa.String(length=24), nullable=False),
        sa.Column("cause", sa.String(length=32), nullable=True),
        sa.Column("citations", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("sentence", sa.String(length=240), nullable=True),
        sa.Column("problem", sa.String(length=64), nullable=True),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=False),
        sa.Column("prompt_sha256", sa.String(length=64), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "cause IS NULL OR cause IN ('wrong_details', 'insufficient_funds', 'limit_reached', "
            "'instrument_unusable', 'declined_by_bank', 'risk_check', 'cancelled_by_customer', "
            "'not_finished_in_time', 'no_bank_answer', 'bank_or_app_down', 'provider_problem', "
            "'shop_setup', 'order_already_paid')",
            name="ck_failure_hypotheses_cause",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(citations) = 'array' AND CASE outcome WHEN 'citations_exist' THEN "
            "sentence IS NOT NULL AND (cause IS NULL OR jsonb_array_length(citations) >= 1) "
            "ELSE cause IS NULL AND sentence IS NULL AND problem IS NOT NULL END",
            name="ck_failure_hypotheses_checked",
        ),
        sa.CheckConstraint(
            "outcome IN ('citations_exist', 'discarded', 'failed')",
            name="ck_failure_hypotheses_outcome",
        ),
        sa.CheckConstraint("prompt_sha256 ~ '^[0-9a-f]{64}$'", name="ck_failure_hypotheses_prompt"),
        sa.CheckConstraint(
            "coalesce(input_tokens, 0) >= 0 AND coalesce(output_tokens, 0) >= 0",
            name="ck_failure_hypotheses_tokens",
        ),
        sa.ForeignKeyConstraint(
            ["diagnosis_id"],
            ["failure_diagnoses.id"],
            name=op.f("fk_failure_hypotheses_diagnosis_id_failure_diagnoses"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_failure_hypotheses")),
        sa.UniqueConstraint(
            "diagnosis_id", "model", "prompt_sha256", name="uq_failure_hypotheses_same_question"
        ),
    )
    op.create_table(
        "purchase_outcomes",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("purchase_id", sa.UUID(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("result", sa.String(length=16), nullable=False),
        sa.Column("kept_minor", sa.BigInteger(), nullable=False),
        sa.Column("price_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "price_minor > 0 AND kept_minor BETWEEN 0 AND price_minor AND (result = 'paid') = "
            "(kept_minor > 0) AND currency ~ '^[A-Z]{3}$'",
            name="ck_purchase_outcomes_money",
        ),
        sa.CheckConstraint(
            "result IN ('paid', 'returned', 'not_paid', 'unknown')",
            name="ck_purchase_outcomes_result",
        ),
        sa.CheckConstraint(
            "version >= 1 AND read_at >= due_at", name="ck_purchase_outcomes_waited"
        ),
        sa.ForeignKeyConstraint(
            ["purchase_id"],
            ["experiment_assignments.purchase_id"],
            name=op.f("fk_purchase_outcomes_purchase_id_experiment_assignments"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_purchase_outcomes")),
        sa.UniqueConstraint("purchase_id", "version", name="uq_purchase_outcomes_version"),
    )
    op.create_table(
        "strategy_choices",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("purchase_id", sa.UUID(), nullable=False),
        sa.Column("recovery_decision_id", sa.UUID(), nullable=False),
        sa.Column("account_id", sa.String(length=128), nullable=False),
        sa.Column("version", sa.String(length=64), nullable=False),
        sa.Column("arm", sa.String(length=16), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("why_fixed", sa.String(length=48), nullable=True),
        sa.Column("cause", sa.String(length=32), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("options", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("fixed_option", sa.String(length=128), nullable=True),
        sa.Column("drawn", sa.String(length=128), nullable=True),
        sa.Column("drawn_ppm", sa.Integer(), nullable=True),
        sa.Column("draw", sa.Integer(), nullable=True),
        sa.Column("beliefs", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("wins", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("basis", sa.String(length=64), nullable=False),
        sa.Column("value_status", sa.String(length=32), nullable=False),
        sa.Column("eligible", sa.String(length=48), nullable=True),
        sa.Column("half", sa.String(length=16), nullable=True),
        sa.Column("ruling", sa.String(length=48), nullable=False),
        sa.Column("strategist_option", sa.String(length=128), nullable=True),
        sa.Column("failed", sa.String(length=128), nullable=True),
        sa.Column("policy_answer", sa.String(length=32), nullable=True),
        sa.Column("in_force", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("chosen_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("arm IN ('control', 'contacted')", name="ck_strategy_choices_arm"),
        sa.CheckConstraint("basis ~ '^[0-9a-f]{64}$'", name="ck_strategy_choices_basis"),
        sa.CheckConstraint(
            "jsonb_typeof(options) = 'object' AND jsonb_typeof(beliefs) = 'object' AND "
            "jsonb_typeof(wins) = 'array' AND amount_minor > 0",
            name="ck_strategy_choices_forms",
        ),
        sa.CheckConstraint(
            "state IN ('fixed', 'exploring', 'learned')", name="ck_strategy_choices_state"
        ),
        sa.CheckConstraint("NOT in_force", name="ck_strategy_choices_shadow"),
        sa.CheckConstraint(
            "num_nulls(fixed_option, drawn, drawn_ppm, draw) IN (0, 4) AND (draw IS NULL OR "
            "(draw >= 0 AND draw < 1000000))",
            name="ck_strategy_choices_drawn",
        ),
        sa.ForeignKeyConstraint(
            ["purchase_id"],
            ["purchases.id"],
            name=op.f("fk_strategy_choices_purchase_id_purchases"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["recovery_decision_id"],
            ["recovery_decisions.id"],
            name=op.f("fk_strategy_choices_recovery_decision_id_recovery_decisions"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_strategy_choices")),
        sa.UniqueConstraint("purchase_id", name="uq_strategy_choices_purchase"),
    )
    op.create_index(
        "ix_strategy_choices_learning",
        "strategy_choices",
        ["account_id", "chosen_at"],
        unique=False,
    )
    op.add_column(
        "recovery_actions",
        sa.Column("outcome_checked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(_function("refuse_rewrite", NO_REWRITE))
    for table in NEVER_REWRITTEN:
        op.execute(
            f"CREATE TRIGGER refuse_rewrite_{table} BEFORE UPDATE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION refuse_rewrite()"
        )
    guards = {
        "provider_downtimes": ("UPDATE", DOWNTIME, ""),
        "learning_settings": ("INSERT", SETTING, "DECLARE before learning_settings%ROWTYPE;\n"),
        "strategy_choices": (
            "INSERT OR UPDATE",
            CHOICE,
            "DECLARE listed int; together numeric; smallest numeric; whole boolean;\n",
        ),
    }
    for table, (when, body, declare) in guards.items():
        op.execute(_function(f"guard_{table}", body, declare))
        op.execute(
            f"CREATE TRIGGER guard_{table} BEFORE {when} ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION guard_{table}()"
        )


def downgrade() -> None:
    """Downgrade schema. Refused once a table holds anything: a draw cannot be repeated."""
    connection = op.get_bind()
    # Nobody adds a row between the look and the end.
    op.execute(f"LOCK TABLE {', '.join(KEPT)} IN ACCESS EXCLUSIVE MODE")
    held = [
        table
        for table in KEPT
        if connection.scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {table})"))
    ]
    if held:
        raise RuntimeError(
            f"The older version cannot keep: {', '.join(held)}. Nothing was changed. "
            "Save them first, or stay on this version"
        )
    op.drop_column("recovery_actions", "outcome_checked_at")
    op.drop_index("ix_strategy_choices_learning", table_name="strategy_choices")
    op.drop_table("strategy_choices")
    op.drop_table("purchase_outcomes")
    op.drop_table("failure_hypotheses")
    op.drop_index("ix_provider_downtime_notices_downtime", table_name="provider_downtime_notices")
    op.drop_table("provider_downtime_notices")
    op.drop_table("failure_diagnoses")
    op.drop_index("ix_experiment_assignments_group", table_name="experiment_assignments")
    op.drop_table("experiment_assignments")
    op.drop_index(
        "ix_shadow_jobs_waiting",
        table_name="shadow_jobs",
        postgresql_where=sa.text("done_at IS NULL"),
    )
    op.drop_table("shadow_jobs")
    op.drop_index(
        "ix_provider_downtimes_not_over",
        table_name="provider_downtimes",
        postgresql_where=sa.text("status NOT IN ('resolved', 'cancelled') AND gone_at IS NULL"),
    )
    op.drop_table("provider_downtimes")
    op.drop_table("option_beliefs")
    op.drop_table("learning_settings")
    op.drop_table("downtime_read_states")
    for name in (
        "refuse_rewrite",
        "guard_provider_downtimes",
        "guard_learning_settings",
        "guard_strategy_choices",
    ):
        op.execute(f"DROP FUNCTION {name}()")
