"""What diagnosis, outages, control group and learning store (docs/contracts.md, section 37).

Every table here is written in the shadow: nothing that plans, approves, executes or credits reads
it. The one exception is behind a switch that is off: a notice of an outage can hold a recovery
back. The columns follow the types of the parts themselves: `domain/payments/sequence.py`,
`domain/incidents/downtime.py`, `domain/experiments/` and `domain/strategy/`. Their words stand
here as text, because those files are built apart. `decision_looks` is written before each plan.

Records of what was known, drawn or answered are added and never rewritten. A downtime, the pace
of its reads, a table of beliefs and a job have a current state. The guards are in 3d5a9e71c84b,
9c4e17d2b6a0 and b7d20c5e9a31.

No table here has a foreign key to a table of the product. Such a key would hold the row of a
purchase while a part works, and a payment for it would have to wait.
"""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PostgreSQLUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.domain.payments.diagnosis import FailureCause

CAUSES = ", ".join(f"'{cause.value}'" for cause in FailureCause)
CAUSE_LIST = "[" + ", ".join(f'"{cause.value}"' for cause in FailureCause) + "]"
SHA256 = "'^[0-9a-f]{64}$'"
# Probabilities are whole numbers in a million, so that they add up exactly.
ONE = 1_000_000


def _id() -> Mapped[UUID]:
    return mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True, default=uuid4)


def _belongs_to(column: str) -> Mapped[UUID]:
    return mapped_column(
        PostgreSQLUUID(as_uuid=True), ForeignKey(column, ondelete="RESTRICT"), nullable=False
    )


def _named() -> Mapped[UUID]:
    """The ID of a row of the product, without a foreign key."""
    return mapped_column(PostgreSQLUUID(as_uuid=True), nullable=False)


def _maybe_named() -> Mapped[UUID | None]:
    return mapped_column(PostgreSQLUUID(as_uuid=True), nullable=True)


def _moment() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), nullable=False)


def _maybe_moment() -> Mapped[datetime | None]:
    return mapped_column(DateTime(timezone=True), nullable=True)


def _word(length: int) -> Mapped[str]:
    return mapped_column(String(length), nullable=False)


def _maybe_word(length: int) -> Mapped[str | None]:
    return mapped_column(String(length), nullable=True)


def _count() -> Mapped[int]:
    return mapped_column(Integer, nullable=False, server_default=text("0"))


def _list() -> Mapped[list[Any]]:
    return mapped_column(JSONB, nullable=False)


# --- Why payments failed. -------------------------------------------------------------------------


class FailureDiagnosis(Base):
    """The answer of the rules for one purchase at one time. About words, not about money.

    A new row for each change of the facts or the rules, not for each look. The database refuses
    one that repeats the newest, but facts may come back to what they were before.
    """

    __tablename__ = "failure_diagnoses"
    __table_args__ = (
        UniqueConstraint("purchase_id", "number", name="uq_failure_diagnoses_number"),
        CheckConstraint("number >= 1", name="ck_failure_diagnoses_number"),
        CheckConstraint(
            "answer IN ('known_cause', 'hypothesis', 'evidence_missing', 'cannot_be_known', "
            "'nothing_failed')",
            name="ck_failure_diagnoses_answer",
        ),
        CheckConstraint(
            "jsonb_typeof(causes) = 'array' AND jsonb_typeof(cited_facts) = 'array' "
            "AND jsonb_typeof(gaps) = 'array' AND jsonb_typeof(records) = 'object'",
            name="ck_failure_diagnoses_forms",
        ),
        # A known cause is exactly one, and it rests on a stored fact. No answer hides a cause.
        CheckConstraint(
            "CASE answer WHEN 'known_cause' THEN jsonb_array_length(causes) = 1 "
            "AND jsonb_array_length(cited_facts) >= 1 "
            "WHEN 'hypothesis' THEN jsonb_array_length(causes) >= 1 "
            "AND jsonb_array_length(cited_facts) >= 1 "
            "ELSE jsonb_array_length(causes) = 0 END",
            name="ck_failure_diagnoses_certainty",
        ),
        CheckConstraint(
            f"causes <@ '{CAUSE_LIST}'::jsonb "
            "AND (favoured_cause IS NULL OR causes @> to_jsonb(favoured_cause::text))",
            name="ck_failure_diagnoses_causes",
        ),
        CheckConstraint(f"facts_sha256 ~ {SHA256}", name="ck_failure_diagnoses_facts"),
    )

    id: Mapped[UUID] = _id()
    purchase_id: Mapped[UUID] = _named()
    # 1, 2, 3 and so on for each purchase.
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    as_of: Mapped[datetime] = _moment()
    rules_version: Mapped[str] = _word(64)
    # The version of the table of Razorpay's published reasons.
    table_version: Mapped[str] = _word(64)
    # The hash of everything the rules read.
    facts_sha256: Mapped[str] = _word(64)
    answer: Mapped[str] = _word(24)
    reason: Mapped[str] = _word(40)
    causes: Mapped[list[str]] = _list()
    favoured_cause: Mapped[str | None] = _maybe_word(32)
    # The label of the attempt that the answer is about.
    about: Mapped[str | None] = _maybe_word(64)
    cited_facts: Mapped[list[dict[str, Any]]] = _list()
    gaps: Mapped[list[str]] = _list()
    # From our label to the stored record. Never part of a question to a model.
    records: Mapped[dict[str, str]] = mapped_column(JSONB, nullable=False)
    simulated: Mapped[bool] = mapped_column(Boolean, nullable=False)
    diagnosed_at: Mapped[datetime] = _moment()


class FailureHypothesis(Base):
    """What a model answered to one diagnosis. Kept apart, so that nobody takes it for a fact.

    A question that was not needed or not sent has no row. The guard compares the cause with those
    that the diagnosis left open.
    """

    __tablename__ = "failure_hypotheses"
    __table_args__ = (
        UniqueConstraint(
            "diagnosis_id", "model", "prompt_sha256", name="uq_failure_hypotheses_same_question"
        ),
        CheckConstraint(
            "outcome IN ('citations_exist', 'discarded', 'failed')",
            name="ck_failure_hypotheses_outcome",
        ),
        CheckConstraint(
            f"cause IS NULL OR cause IN ({CAUSES})", name="ck_failure_hypotheses_cause"
        ),
        # Only a checked answer is kept in words, and a cause without a fact behind it is none.
        CheckConstraint(
            "jsonb_typeof(citations) = 'array' AND CASE outcome WHEN 'citations_exist' "
            "THEN sentence IS NOT NULL AND (cause IS NULL OR jsonb_array_length(citations) >= 1) "
            "ELSE cause IS NULL AND sentence IS NULL AND problem IS NOT NULL END",
            name="ck_failure_hypotheses_checked",
        ),
        CheckConstraint(f"prompt_sha256 ~ {SHA256}", name="ck_failure_hypotheses_prompt"),
        CheckConstraint(
            "coalesce(input_tokens, 0) >= 0 AND coalesce(output_tokens, 0) >= 0",
            name="ck_failure_hypotheses_tokens",
        ),
    )

    id: Mapped[UUID] = _id()
    diagnosis_id: Mapped[UUID] = _belongs_to("failure_diagnoses.id")
    outcome: Mapped[str] = _word(24)
    cause: Mapped[str | None] = _maybe_word(32)
    citations: Mapped[list[dict[str, Any]]] = _list()
    # A model's own words. Their content is not checked. Shown only as an assumption.
    sentence: Mapped[str | None] = _maybe_word(240)
    problem: Mapped[str | None] = _maybe_word(64)
    # "recorded" for a saved answer. No live model without the owner's approval.
    provider: Mapped[str] = _word(32)
    model: Mapped[str] = _word(128)
    prompt_sha256: Mapped[str] = _word(64)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    answered_at: Mapped[datetime] = _moment()


# --- Downtimes that the payment provider names. ---------------------------------------------------

ORIGINS = "('provider_live', 'provider_test_mode', 'replay')"


class ProviderDowntimeRecord(Base):
    """The current record of one downtime for one shop. `apply_notice` decides what it says."""

    __tablename__ = "provider_downtimes"
    __table_args__ = (
        UniqueConstraint(
            "provider", "account_id", "origin", "downtime_id", name="uq_provider_downtimes_id"
        ),
        Index(
            "ix_provider_downtimes_not_over",
            "account_id",
            "origin",
            postgresql_where=text("status NOT IN ('resolved', 'cancelled') AND gone_at IS NULL"),
        ),
        CheckConstraint(f"origin IN {ORIGINS}", name="ck_provider_downtimes_origin"),
        CheckConstraint(
            "status IN ('scheduled', 'started', 'updated', 'resolved', 'cancelled')",
            name="ck_provider_downtimes_status",
        ),
        CheckConstraint(
            "severity IN ('low', 'medium', 'high')", name="ck_provider_downtimes_severity"
        ),
        CheckConstraint(
            "jsonb_typeof(instrument) = 'object' AND jsonb_typeof(unknown_fields) = 'array' "
            "AND jsonb_typeof(severities) = 'array' AND jsonb_array_length(severities) >= 1",
            name="ck_provider_downtimes_forms",
        ),
        CheckConstraint("asks >= 0", name="ck_provider_downtimes_asks"),
    )

    id: Mapped[UUID] = _id()
    provider: Mapped[str] = _word(32)
    account_id: Mapped[str] = _word(128)
    origin: Mapped[str] = _word(24)
    downtime_id: Mapped[str] = _word(128)
    method: Mapped[str] = _word(64)
    # Bank, network, app and so on, only what the notice names.
    instrument: Mapped[dict[str, str]] = mapped_column(JSONB, nullable=False)
    unknown_fields: Mapped[list[str]] = _list()
    status: Mapped[str] = _word(16)
    severity: Mapped[str] = _word(16)
    # Every severity with the provider's time of it, so that a later one does not rewrite the past.
    severities: Mapped[list[Any]] = _list()
    scheduled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    begins_at: Mapped[datetime] = _moment()
    ends_at: Mapped[datetime | None] = _maybe_moment()
    # The provider's own clock.
    updated_at: Mapped[datetime] = _moment()
    # When the provider last told us that this is so.
    confirmed_at: Mapped[datetime] = _moment()
    # The provider answered and knows it no more. The exact end is unknown.
    gone_at: Mapped[datetime | None] = _maybe_moment()
    # Reads by ID that brought no end, since the last notice. The stored limit of the reads.
    asks: Mapped[int] = _count()
    last_asked_at: Mapped[datetime | None] = _maybe_moment()
    stored_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # By our clock: when it last said something new, not when it was last confirmed. A decision
    # that is older is looked at again.
    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ProviderDowntimeNotice(Base):
    """One signed event about a downtime, once, and what it changed."""

    __tablename__ = "provider_downtime_notices"
    __table_args__ = (
        UniqueConstraint("webhook_event_id", name="uq_provider_downtime_notices_event"),
        Index("ix_provider_downtime_notices_downtime", "provider_downtime_id"),
        CheckConstraint(
            "effect IN ('new', 'changed', 'confirmed', 'ignored')",
            name="ck_provider_downtime_notices_effect",
        ),
    )

    id: Mapped[UUID] = _id()
    webhook_event_id: Mapped[UUID] = _named()
    provider_downtime_id: Mapped[UUID] = _belongs_to("provider_downtimes.id")
    effect: Mapped[str] = _word(16)
    handled_at: Mapped[datetime] = _moment()


class DowntimeReadProgress(Base):
    """Pace and health of the reads for one shop and origin. It survives a restart."""

    __tablename__ = "downtime_read_states"
    __table_args__ = (
        CheckConstraint(f"origin IN {ORIGINS}", name="ck_downtime_read_states_origin"),
        CheckConstraint(
            "failures_in_a_row >= 0 AND incomplete_in_a_row >= 0 "
            "AND jsonb_typeof(given_up) = 'array'",
            name="ck_downtime_read_states_counts",
        ),
    )

    account_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    origin: Mapped[str] = mapped_column(String(24), primary_key=True)
    next_read_at: Mapped[datetime | None] = _maybe_moment()
    last_success_at: Mapped[datetime | None] = _maybe_moment()
    failures_in_a_row: Mapped[int] = _count()
    last_failure: Mapped[str | None] = _maybe_word(64)
    incomplete_in_a_row: Mapped[int] = _count()
    given_up: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )


# --- Control group and learned choice. ------------------------------------------------------------


class LearningSetting(Base):
    """How one shop learns, by version. A change is a new row, so an old draw can be explained."""

    __tablename__ = "learning_settings"
    __table_args__ = (
        UniqueConstraint("account_id", "version", name="uq_learning_settings_version"),
        CheckConstraint(
            "version >= 1 AND generation >= 1 AND control_ppm BETWEEN 0 AND 500000",
            name="ck_learning_settings_control",
        ),
        CheckConstraint(
            "state IN ('fixed', 'exploring', 'learned')", name="ck_learning_settings_state"
        ),
        # At most four options, and all floors together stay below one.
        CheckConstraint("floor_ppm > 0 AND floor_ppm < 250000", name="ck_learning_settings_floor"),
        # The owner's yes names the state, the person and the time, or there is none.
        CheckConstraint(
            "num_nulls(allowed_state, allowed_by, allowed_at) IN (0, 3) "
            "AND (allowed_state IS NULL OR allowed_state IN ('exploring', 'learned'))",
            name="ck_learning_settings_allowed",
        ),
    )

    id: Mapped[UUID] = _id()
    account_id: Mapped[str] = _word(128)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    control_ppm: Mapped[int] = _count()
    # Grows with every change of the share: a new share is a new calculation. 1 is a shop without
    # any row: nobody is left alone.
    generation: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'fixed'"))
    floor_ppm: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("50000"))
    allowed_state: Mapped[str | None] = _maybe_word(16)
    allowed_by: Mapped[str | None] = _maybe_word(128)
    allowed_at: Mapped[datetime | None] = _maybe_moment()
    changed_by: Mapped[str] = _word(128)
    changed_at: Mapped[datetime] = _moment()


class ExperimentAssignment(Base):
    """Left alone or not, drawn once for a purchase, with its chance and its draw."""

    __tablename__ = "experiment_assignments"
    __table_args__ = (
        UniqueConstraint("purchase_id", name="uq_experiment_assignments_purchase"),
        Index("ix_experiment_assignments_group", "account_id", "generation", "assigned_at"),
        CheckConstraint(
            f"control_ppm BETWEEN 0 AND 500000 AND draw >= 0 AND draw < {ONE} "
            "AND arm = CASE WHEN draw < control_ppm THEN 'control' ELSE 'contacted' END",
            name="ck_experiment_assignments_drawn",
        ),
        CheckConstraint(
            "generation >= 1 AND price_minor > 0 AND currency ~ '^[A-Z]{3}$'",
            name="ck_experiment_assignments_values",
        ),
        # Nobody is left alone because of this table until the owner switches it on.
        CheckConstraint("NOT in_force", name="ck_experiment_assignments_shadow"),
    )

    id: Mapped[UUID] = _id()
    purchase_id: Mapped[UUID] = _named()
    account_id: Mapped[str] = _word(128)
    generation: Mapped[int] = mapped_column(Integer, nullable=False)
    arm: Mapped[str] = _word(16)
    # The chance of the control group, whichever group was drawn.
    control_ppm: Mapped[int] = mapped_column(Integer, nullable=False)
    draw: Mapped[int] = mapped_column(Integer, nullable=False)
    # Known at the assignment, so it cannot depend on the group.
    price_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = _word(3)
    in_force: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    assigned_at: Mapped[datetime] = _moment()


class PurchaseOutcome(Base):
    """What became of an assigned purchase after its waiting time. A later return is a new row.

    The guard compares amount, currency and wait with the assignment, and versions with each other.
    """

    __tablename__ = "purchase_outcomes"
    __table_args__ = (
        UniqueConstraint("purchase_id", "version", name="uq_purchase_outcomes_version"),
        CheckConstraint(
            "result IN ('paid', 'returned', 'not_paid', 'unknown')",
            name="ck_purchase_outcomes_result",
        ),
        CheckConstraint(
            "price_minor > 0 AND kept_minor BETWEEN 0 AND price_minor "
            "AND (result = 'paid') = (kept_minor > 0) AND currency ~ '^[A-Z]{3}$'",
            name="ck_purchase_outcomes_money",
        ),
        CheckConstraint("version >= 1 AND read_at >= due_at", name="ck_purchase_outcomes_waited"),
    )

    id: Mapped[UUID] = _id()
    # Only purchases that were assigned are counted.
    purchase_id: Mapped[UUID] = _belongs_to("experiment_assignments.purchase_id")
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    result: Mapped[str] = _word(16)
    kept_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    price_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = _word(3)
    # The end of the waiting time, the same for both groups.
    due_at: Mapped[datetime] = _moment()
    read_at: Mapped[datetime] = _moment()


class StrategyChoice(Base):
    """How the step for one purchase was chosen, with the exact probabilities that were used."""

    __tablename__ = "strategy_choices"
    __table_args__ = (
        UniqueConstraint("purchase_id", name="uq_strategy_choices_purchase"),
        Index("ix_strategy_choices_learning", "account_id", "chosen_at"),
        CheckConstraint("arm IN ('control', 'contacted')", name="ck_strategy_choices_arm"),
        CheckConstraint(
            "state IN ('fixed', 'exploring', 'learned')", name="ck_strategy_choices_state"
        ),
        # The guard also looks into the options, at the draw and at the assignment.
        CheckConstraint(
            "jsonb_typeof(options) = 'array' AND jsonb_typeof(settings_used) = 'object' "
            "AND jsonb_typeof(beliefs) = 'object' AND jsonb_typeof(wins) = 'array' "
            "AND amount_minor > 0",
            name="ck_strategy_choices_forms",
        ),
        CheckConstraint(
            "num_nulls(fixed_option, drawn, drawn_ppm, draw) IN (0, 4) "
            f"AND (draw IS NULL OR (draw >= 0 AND draw < {ONE}))",
            name="ck_strategy_choices_drawn",
        ),
        CheckConstraint(f"basis ~ {SHA256}", name="ck_strategy_choices_basis"),
        # It decides nothing: the step of today is carried out and stands beside it.
        CheckConstraint("NOT in_force", name="ck_strategy_choices_shadow"),
        CheckConstraint(
            "num_nonnulls(recovery_decision_id, agent_run_id) = 1", name="ck_strategy_choices_for"
        ),
    )

    id: Mapped[UUID] = _id()
    purchase_id: Mapped[UUID] = _named()
    # What the product really decided, to compare: the decision, if the choice was made up after
    # it, or the plan that followed a choice made before. A decision names its plan.
    recovery_decision_id: Mapped[UUID | None] = _maybe_named()
    agent_run_id: Mapped[UUID | None] = _maybe_named()
    account_id: Mapped[str] = _word(128)
    version: Mapped[str] = _word(64)
    arm: Mapped[str] = _word(16)
    state: Mapped[str] = _word(16)
    why_fixed: Mapped[str | None] = _maybe_word(48)
    cause: Mapped[str] = _word(32)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # [option, probability in a million] in the order of the draw. PostgreSQL sorts the keys of an
    # object, so a list. `wins` has the same order. Empty: left alone, or nothing was allowed.
    options: Mapped[list[list[Any]]] = _list()
    # Floor, costs, version of the settings: what is needed to work the probabilities out again.
    settings_used: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    fixed_option: Mapped[str | None] = _maybe_word(128)
    drawn: Mapped[str | None] = _maybe_word(128)
    drawn_ppm: Mapped[int | None] = mapped_column(Integer, nullable=True)
    draw: Mapped[int | None] = mapped_column(Integer, nullable=True)
    beliefs: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    wins: Mapped[list[int]] = _list()
    basis: Mapped[str] = _word(64)
    value_status: Mapped[str] = _word(32)
    eligible: Mapped[str | None] = _maybe_word(48)
    half: Mapped[str | None] = _maybe_word(16)
    ruling: Mapped[str] = _word(48)
    strategist_option: Mapped[str | None] = _maybe_word(128)
    failed: Mapped[str | None] = _maybe_word(128)
    # The answer of the second policy check. It comes after the choice and is filled in once.
    policy_answer: Mapped[str | None] = _maybe_word(32)
    in_force: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    chosen_at: Mapped[datetime] = _moment()


class OptionBelief(Base):
    """The newest table of beliefs for a page. Always worked out from all rows, never added to."""

    __tablename__ = "option_beliefs"
    __table_args__ = (
        UniqueConstraint("account_id", "cause", "band", name="uq_option_beliefs_group"),
        CheckConstraint(
            f"jsonb_typeof(beliefs) = 'object' AND basis ~ {SHA256}", name="ck_option_beliefs_form"
        ),
    )

    id: Mapped[UUID] = _id()
    account_id: Mapped[str] = _word(128)
    cause: Mapped[str] = _word(32)
    band: Mapped[str] = _word(32)
    beliefs: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    basis: Mapped[str] = _word(64)
    computed_at: Mapped[datetime] = _moment()


class DecisionLook(Base):
    """What was known right before a plan was made, and what the parts would have said (A3).

    One row for each plan, stored before it, and never changed. The fixed rule made the plan. A
    part that was late or failed says so here, and the plan went on without it.
    """

    __tablename__ = "decision_looks"
    __table_args__ = (
        Index("ix_decision_looks_case", "recovery_case_id", "looked_at"),
        Index("ix_decision_looks_purchase", "purchase_id", "looked_at"),
        CheckConstraint(
            "diagnosis IN ('off', 'fresh', 'none', 'late', 'failed') "
            "AND (diagnosis = 'fresh') = (diagnosis_id IS NOT NULL) "
            "AND (diagnosis = 'fresh' OR (cause = 'unclear' AND NOT cause_is_certain))",
            name="ck_decision_looks_diagnosis",
        ),
        CheckConstraint(
            "outage IN ('read', 'late', 'failed') "
            "AND (outage = 'read' OR (jsonb_array_length(outages) = 0 AND NOT outage_pauses))",
            name="ck_decision_looks_outage",
        ),
        CheckConstraint(
            "strategy IN ('off', 'drawn', 'drawn_before', 'not_eligible', 'late', 'failed')",
            name="ck_decision_looks_strategy",
        ),
        CheckConstraint(
            "jsonb_typeof(outages) = 'array' AND jsonb_typeof(options) = 'array' "
            "AND jsonb_typeof(problems) = 'array' AND took_ms >= 0",
            name="ck_decision_looks_forms",
        ),
        # The step of today is carried out, whatever stands here.
        CheckConstraint("decided_by = 'fixed_rule'", name="ck_decision_looks_shadow"),
    )

    # Also the ID of the plan. If that plan does not exist, it was not finished after this look.
    id: Mapped[UUID] = _id()
    recovery_case_id: Mapped[UUID] = _named()
    # The whole purchase. None: it could not be read.
    purchase_id: Mapped[UUID | None] = _maybe_named()
    account_id: Mapped[str | None] = _maybe_word(128)
    # The time of the decision, and the real time of this look right before it.
    decided_for: Mapped[datetime] = _moment()
    looked_at: Mapped[datetime] = _moment()
    diagnosis: Mapped[str] = _word(16)
    diagnosis_id: Mapped[UUID | None] = _maybe_named()
    cause: Mapped[str] = _word(32)
    cause_is_certain: Mapped[bool] = mapped_column(Boolean, nullable=False)
    outage: Mapped[str] = _word(16)
    # Notices about the way this payment took, and our own incidents, each with its source.
    outages: Mapped[list[dict[str, Any]]] = _list()
    # Whether one of them holds the plan back, with the settings of that moment.
    outage_pauses: Mapped[bool] = mapped_column(Boolean, nullable=False)
    strategy: Mapped[str] = _word(16)
    # The steps that the policy allowed. Empty: none, or nobody asked.
    options: Mapped[list[str]] = _list()
    policy_answer: Mapped[str | None] = _maybe_word(32)
    decided_by: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'fixed_rule'")
    )
    # Only the kind of each error. Its text may hold values of the purchase.
    problems: Mapped[list[str]] = _list()
    took_ms: Mapped[int] = mapped_column(Integer, nullable=False)


# --- Work to do. ----------------------------------------------------------------------------------


class ShadowJob(Base):
    """Something a part in the shadow should look at. Noted with the payment, done after it."""

    __tablename__ = "shadow_jobs"
    __table_args__ = (
        # The same thing may happen again later, for example a second report about one attempt.
        UniqueConstraint("part", "subject_id", "happened_at", name="uq_shadow_jobs_subject"),
        Index("ix_shadow_jobs_waiting", "next_try_at", postgresql_where=text("done_at IS NULL")),
        CheckConstraint(
            "part IN ('after_failed_payment', 'after_decision', 'after_downtime_event', "
            "'diagnosis_every_hour', 'learning_every_hour')",
            name="ck_shadow_jobs_part",
        ),
    )

    id: Mapped[UUID] = _id()
    part: Mapped[str] = _word(32)
    # A payment attempt, a decision, an event or an hour. No foreign key: a note never holds a row.
    subject_id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), nullable=False)
    happened_at: Mapped[datetime] = _moment()
    tries: Mapped[int] = _count()
    next_try_at: Mapped[datetime] = _moment()
    done_at: Mapped[datetime | None] = _maybe_moment()
    last_error: Mapped[str | None] = _maybe_word(128)
