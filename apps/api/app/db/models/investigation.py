"""Durable reviewer-safe transcript for the Phase 17 investigator."""
# ruff: noqa: E501

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PostgreSQLUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class RecoveryInvestigationSession(Base):
    __tablename__ = "recovery_investigation_sessions"
    __table_args__ = (
        # New evidence about any order or payment of the purchase allows another investigation.
        # The rules' own view from planning does not stand in the way of one a person asks for.
        UniqueConstraint(
            "recovery_case_id",
            "case_version",
            "evidence_version",
            "started_by",
            name="uq_investigation_case_evidence_version",
        ),
        CheckConstraint(
            "started_by IN ('planning','operator')", name="ck_investigation_started_by"
        ),
        CheckConstraint(
            "(started_by = 'operator') = (requested_by IS NOT NULL)",
            name="ck_investigation_requested_by",
        ),
        CheckConstraint(
            "status IN ('running','completed','abstained','fallback','failed_safe')",
            name="ck_investigation_session_status",
        ),
        CheckConstraint("case_version >= 0", name="ck_investigation_case_version"),
        CheckConstraint("truth_version >= 1", name="ck_investigation_truth_version"),
        CheckConstraint("max_tool_calls >= 1", name="ck_investigation_tool_budget"),
        CheckConstraint("max_model_retries >= 0", name="ck_investigation_retry_budget"),
        CheckConstraint("max_total_tokens >= 256", name="ck_investigation_token_budget"),
        CheckConstraint("max_duration_ms >= 1000", name="ck_investigation_duration_budget"),
        CheckConstraint("tool_call_count >= 0", name="ck_investigation_tool_count"),
        Index("ix_investigation_case_started", "recovery_case_id", "started_at"),
        Index("ix_investigation_status_started", "status", "started_at"),
    )
    id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True, default=uuid4)
    recovery_case_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("recovery_cases.id", ondelete="CASCADE"),
        nullable=False,
    )
    payment_attempt_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("payment_attempts.id", ondelete="CASCADE"),
        nullable=False,
    )
    truth_snapshot_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("payment_truth_snapshots.id", ondelete="RESTRICT"),
        nullable=False,
    )
    case_version: Mapped[int] = mapped_column(Integer, nullable=False)
    truth_version: Mapped[int] = mapped_column(Integer, nullable=False)
    evidence_cutoff_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    purchase_id: Mapped[UUID | None] = mapped_column(
        PostgreSQLUUID(as_uuid=True), ForeignKey("purchases.id", ondelete="SET NULL"), nullable=True
    )
    # Fingerprint of everything known about the purchase. Empty for investigations of one payment.
    evidence_version: Mapped[str] = mapped_column(
        String(64), nullable=False, default="", server_default=""
    )
    # What the purchase looked like at the start: counts, amounts, states and visibility.
    purchase_overview: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    started_by: Mapped[str] = mapped_column(
        String(16), nullable=False, default="planning", server_default="planning"
    )
    # The person who asked for it, and why.
    requested_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    request_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # What rules had connected before a model was asked.
    evidence_connections: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    offered_tools: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    # What the existing rules answered to each recovery action at that moment.
    policy_decision: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    # The model's own words. Never checked as a whole, so never shown as the result.
    model_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    answer_problems: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="running", server_default="running"
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    model_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    model_version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    prompt_version: Mapped[str] = mapped_column(String(64), nullable=False)
    tool_registry_version: Mapped[str] = mapped_column(String(64), nullable=False)
    shadow_mode: Mapped[bool] = mapped_column(nullable=False, default=True, server_default="true")
    max_tool_calls: Mapped[int] = mapped_column(Integer, nullable=False)
    max_model_retries: Mapped[int] = mapped_column(Integer, nullable=False)
    max_total_tokens: Mapped[int] = mapped_column(Integer, nullable=False)
    max_duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    tool_call_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    input_token_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    output_token_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    terminal_reason: Mapped[str | None] = mapped_column(String(128), nullable=True)
    result_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    result_evidence_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    result_digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class RecoveryInvestigationStep(Base):
    __tablename__ = "recovery_investigation_steps"
    __table_args__ = (
        UniqueConstraint("session_id", "sequence_number", name="uq_investigation_step_sequence"),
        CheckConstraint("sequence_number >= 1", name="ck_investigation_step_sequence"),
        CheckConstraint(
            "outcome IN ('succeeded','unavailable','rejected','failed')",
            name="ck_investigation_step_outcome",
        ),
        CheckConstraint("cumulative_tool_calls >= 1", name="ck_investigation_step_tool_count"),
        CheckConstraint("read_by IN ('code','model')", name="ck_investigation_step_read_by"),
        CheckConstraint("cumulative_total_tokens >= 0", name="ck_investigation_step_tokens"),
        CheckConstraint("elapsed_ms >= 0", name="ck_investigation_step_elapsed"),
        Index("ix_investigation_steps_session_sequence", "session_id", "sequence_number"),
    )
    id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("recovery_investigation_sessions.id", ondelete="CASCADE"),
        nullable=False,
    )
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    tool_name: Mapped[str] = mapped_column(String(80), nullable=False)
    # Code reads what is needed in any case. A model asks for the rest.
    read_by: Mapped[str] = mapped_column(
        String(8), nullable=False, default="model", server_default="model"
    )
    arguments: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False, default=dict)
    outcome: Mapped[str] = mapped_column(String(24), nullable=False)
    evidence_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    output_payload: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    error_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    model_response_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    input_token_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_token_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cumulative_tool_calls: Mapped[int] = mapped_column(Integer, nullable=False)
    cumulative_total_tokens: Mapped[int] = mapped_column(Integer, nullable=False)
    elapsed_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class RecoveryInvestigationProviderAttempt(Base):
    """Sanitized provider-call receipt; never stores provider payloads or errors."""

    __tablename__ = "recovery_investigation_provider_attempts"
    __table_args__ = (
        UniqueConstraint("session_id", "sequence_number", name="uq_investigation_provider_attempt"),
        CheckConstraint("sequence_number >= 1", name="ck_investigation_provider_attempt_sequence"),
        CheckConstraint("latency_ms >= 0", name="ck_investigation_provider_attempt_latency"),
        CheckConstraint(
            "input_token_count >= 0", name="ck_investigation_provider_attempt_input_tokens"
        ),
        CheckConstraint(
            "output_token_count >= 0", name="ck_investigation_provider_attempt_output_tokens"
        ),
    )
    id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("recovery_investigation_sessions.id", ondelete="CASCADE"),
        nullable=False,
    )
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    requested_model: Mapped[str] = mapped_column(String(128), nullable=False)
    returned_model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    model_version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    failure_kind: Mapped[str | None] = mapped_column(String(64), nullable=True)
    http_status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    input_token_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    output_token_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    selected_result: Mapped[bool] = mapped_column(
        nullable=False, default=False, server_default="false"
    )


class RecoveryInvestigationHypothesis(Base):
    __tablename__ = "recovery_investigation_hypotheses"
    __table_args__ = (
        UniqueConstraint("session_id", "hypothesis_key", name="uq_investigation_hypothesis_key"),
        CheckConstraint(
            "status IN ('open','supported','contradicted','unresolved','rejected')",
            name="ck_investigation_hypothesis_status",
        ),
        CheckConstraint("first_step >= 0", name="ck_investigation_hypothesis_first_step"),
        CheckConstraint("last_step >= first_step", name="ck_investigation_hypothesis_last_step"),
        CheckConstraint("version >= 1", name="ck_investigation_hypothesis_version"),
    )
    id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("recovery_investigation_sessions.id", ondelete="CASCADE"),
        nullable=False,
    )
    hypothesis_key: Mapped[str] = mapped_column(String(80), nullable=False)
    claim: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    supporting_evidence_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    contradicting_evidence_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    missing_questions: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    next_observation: Mapped[str | None] = mapped_column(Text, nullable=True)
    first_step: Mapped[int] = mapped_column(Integer, nullable=False)
    last_step: Mapped[int] = mapped_column(Integer, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class RecoveryInvestigationGap(Base):
    """Something missing, old or contradictory that rules found before the model ran."""

    __tablename__ = "recovery_investigation_gaps"
    __table_args__ = (
        UniqueConstraint("session_id", "gap_key", name="uq_investigation_gap_key"),
        CheckConstraint(
            "status IN ('not_examined','evidence_read','said_unresolved','passed_over')",
            name="ck_investigation_gap_status",
        ),
    )
    id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("recovery_investigation_sessions.id", ondelete="CASCADE"),
        nullable=False,
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    gap_key: Mapped[str] = mapped_column(String(240), nullable=False)
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    subject: Mapped[str] = mapped_column(String(200), nullable=False)
    must_be_said: Mapped[bool] = mapped_column(nullable=False)
    wanted_evidence_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)


class RecoveryInvestigationFinding(Base):
    """One conclusion of the model with the verdict of the code that checked it."""

    __tablename__ = "recovery_investigation_findings"
    __table_args__ = (
        UniqueConstraint("session_id", "position", name="uq_investigation_finding_position"),
        CheckConstraint(
            "accepted = (jsonb_array_length(refusals) = 0)",
            name="ck_investigation_finding_verdict",
        ),
    )
    id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("recovery_investigation_sessions.id", ondelete="CASCADE"),
        nullable=False,
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    says: Mapped[str] = mapped_column(String(16), nullable=False)
    subject: Mapped[str | None] = mapped_column(String(160), nullable=True)
    other_subject: Mapped[str | None] = mapped_column(String(160), nullable=True)
    amount_minor: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    evidence_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    accepted: Mapped[bool] = mapped_column(nullable=False)
    refusals: Mapped[list[str]] = mapped_column(JSONB, nullable=False)


class RecoveryInvestigationAdvice(Base):
    """A next step that fits or does not fit, from the rules or from the model. Advice only."""

    __tablename__ = "recovery_investigation_advice"
    __table_args__ = (
        UniqueConstraint("session_id", "source", "position", name="uq_investigation_advice"),
        CheckConstraint("source IN ('rules','model')", name="ck_investigation_advice_source"),
    )
    id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("recovery_investigation_sessions.id", ondelete="CASCADE"),
        nullable=False,
    )
    source: Mapped[str] = mapped_column(String(8), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    step: Mapped[str] = mapped_column(String(40), nullable=False)
    # Rules: the step fits the facts. Model: the rules agree with the suggestion.
    accepted: Mapped[bool] = mapped_column(nullable=False)
    # Why it fits, or why it does not.
    reasons: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    evidence_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    recovery_action: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # Only from the model: its words, and the other steps it did not choose.
    model_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    not_chosen: Mapped[list[dict[str, str]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
