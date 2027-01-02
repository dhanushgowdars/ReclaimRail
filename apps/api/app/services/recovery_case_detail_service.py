from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from typing import Final
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.investigation import (
    RecoveryInvestigationHypothesis,
    RecoveryInvestigationProviderAttempt,
    RecoveryInvestigationSession,
    RecoveryInvestigationStep,
)
from app.db.models.payment import PaymentAttempt, PaymentStateTransition
from app.db.models.payment_truth import PaymentEvidenceRecord, PaymentTruthSnapshotRecord
from app.db.models.recovery import (
    RecoveryAction,
    RecoveryAgentRun,
    RecoveryApproval,
    RecoveryCase,
)
from app.db.models.recovery_outcome import RecoveryOutcome
from app.domain.customer_messages.ai_modes import AIMode
from app.services.blind_messages import (
    COMPARED_EVENT,
    blind_messages_of_case,
)
from app.services.decision_source import DecisionSource, investigation_source, plan_source
from app.services.recovery_ai_trace import RecoveryAiTrace, build_recovery_ai_trace
from app.services.recovery_audit import (
    RecoveryAuditChainEntry,
    RecoveryAuditVerification,
)
from app.services.recovery_audit_store import (
    load_recovery_audit_chain,
    verify_persisted_recovery_audit_chain,
)

MAX_AGENT_RUN_SUMMARIES: Final = 10
MAX_ACTION_SUMMARIES: Final = 50
MAX_PAYMENT_TRANSITIONS: Final = 50
MAX_PAYMENT_EVIDENCE: Final = 100
MAX_TRUTH_SNAPSHOTS: Final = 25
MAX_AUDIT_EVENTS: Final = 100
MAX_INVESTIGATION_SESSIONS: Final = 10
MAX_INVESTIGATION_STEPS: Final = 100


class RecoveryCaseDetailNotFoundError(LookupError):
    pass


@dataclass(frozen=True, slots=True)
class RecoveryCaseSnapshot:
    recovery_case_id: UUID
    status: str
    amount_minor: int
    currency: str
    payment_method: str | None
    source_incident_id: UUID | None
    recovery_attempt_count: int
    active_payment_link_id: str | None
    next_action_at: datetime | None
    late_authorization_detected_at: datetime | None
    opened_at: datetime
    recovered_at: datetime | None
    closed_at: datetime | None
    close_reason: str | None


@dataclass(frozen=True, slots=True)
class PaymentLifecycleSnapshot:
    payment_attempt_id: UUID
    current_state: str
    state_version: int
    amount_minor: int
    currency: str
    payment_method: str | None
    error_code: str | None
    error_source: str | None
    error_step: str | None
    error_reason: str | None
    recovery_eligible: bool
    recovery_stopped_at: datetime | None
    recovery_stop_reason: str | None
    late_authorization_detected_at: datetime | None


@dataclass(frozen=True, slots=True)
class RecoveryAgentRunSummary:
    agent_run_id: UUID
    run_number: int
    status: str
    planner_provider: str
    model_name: str | None
    prompt_version: str
    reasoning_summary: str | None
    proposed_action_count: int
    failure_code: str | None
    started_at: datetime
    completed_at: datetime | None
    ai_trace: RecoveryAiTrace
    decision_source: DecisionSource


@dataclass(frozen=True, slots=True)
class RecoveryActionSummary:
    recovery_action_id: UUID
    agent_run_id: UUID
    sequence_number: int
    action_type: str
    status: str
    proposal_reason: str
    amount_minor: int | None
    currency: str | None
    channel: str | None
    target_payment_method: str | None
    execute_after: datetime | None
    policy_outcome: str
    policy_guardrails: tuple[str, ...]
    policy_check_results: tuple[dict[str, str], ...]
    policy_explanation: str
    policy_version: str
    policy_evaluated_at: datetime
    execution_attempt_count: int
    provider_action_id: str | None
    provider_action_status: str | None
    provider_action_url: str | None
    provider_action_expires_at: datetime | None
    last_error: str | None
    started_at: datetime | None
    completed_at: datetime | None


@dataclass(frozen=True, slots=True)
class RecoveryApprovalSummary:
    approval_id: UUID
    recovery_action_id: UUID
    status: str
    request_reason: str
    amount_minor: int
    currency: str
    threshold_minor: int | None
    request_context: dict[str, object]
    requested_at: datetime
    expires_at: datetime
    decided_at: datetime | None
    decided_by: str | None
    decision_reason: str | None
    version: int


@dataclass(frozen=True, slots=True)
class RecoveryOutcomeSummary:
    recovery_outcome_id: UUID
    status: str
    attribution: str
    recovery_action_id: UUID | None
    payment_link_id: str | None
    gross_recovered_minor: int
    reversed_minor: int
    duplicate_collection_prevented_minor: int
    evidence_event_count: int
    occurred_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class PaymentTransitionSummary:
    event_type: str
    previous_state: str
    incoming_state: str
    resulting_state: str
    resulting_version: int
    outcome: str
    reason: str
    evidence_source: str
    delivery_classification: str
    delivery_latency_ms: int
    late_authorization: bool
    stop_recovery: bool
    event_created_at: datetime
    processed_at: datetime


@dataclass(frozen=True, slots=True)
class PaymentEvidenceSummary:
    evidence_id: UUID
    source: str
    source_reference: str
    fact_name: str
    fact_value: str
    content_sha256: str
    observed_at: datetime
    event_at: datetime | None
    fresh_until: datetime | None
    verified: bool
    signature_verified: bool | None
    normalized_fields: dict[str, object]
    reliability: str
    unavailable_reason: str | None


@dataclass(frozen=True, slots=True)
class PaymentTruthSummary:
    truth_snapshot_id: UUID
    version: int
    state: str
    evidence_refs: tuple[str, ...]
    conflict_codes: tuple[str, ...]
    evidence_digest: str
    resolver_version: str
    resolved_at: datetime


@dataclass(frozen=True, slots=True)
class InvestigationStepSummary:
    sequence_number: int
    tool_name: str
    outcome: str
    evidence_ids: tuple[str, ...]
    error_code: str | None
    started_at: datetime
    completed_at: datetime
    cumulative_tool_calls: int
    cumulative_total_tokens: int
    elapsed_ms: int


@dataclass(frozen=True, slots=True)
class InvestigationHypothesisSummary:
    hypothesis_key: str
    claim: str
    status: str
    supporting_evidence_ids: tuple[str, ...]
    contradicting_evidence_ids: tuple[str, ...]
    missing_questions: tuple[str, ...]
    next_observation: str | None
    first_step: int
    last_step: int
    version: int


@dataclass(frozen=True, slots=True)
class InvestigationProviderAttemptSummary:
    sequence_number: int
    provider: str
    requested_model: str
    returned_model: str | None
    model_version: str | None
    started_at: datetime
    completed_at: datetime | None
    latency_ms: int
    status: str
    failure_kind: str | None
    http_status_code: int | None
    input_token_count: int
    output_token_count: int
    selected_result: bool


@dataclass(frozen=True, slots=True)
class InvestigationSessionSummary:
    session_id: UUID
    case_version: int
    truth_version: int
    evidence_cutoff_at: datetime
    status: str
    provider: str
    model_name: str | None
    model_version: str | None
    prompt_version: str
    tool_registry_version: str
    shadow_mode: bool
    tool_call_count: int
    input_token_count: int
    output_token_count: int
    terminal_reason: str | None
    result_summary: str | None
    result_evidence_ids: tuple[str, ...]
    result_digest: str | None
    started_at: datetime
    completed_at: datetime | None
    decision_source: DecisionSource
    steps: tuple[InvestigationStepSummary, ...]
    hypotheses: tuple[InvestigationHypothesisSummary, ...]
    provider_attempts: tuple[InvestigationProviderAttemptSummary, ...] = ()


@dataclass(frozen=True, slots=True)
class RecoveryAuditEventSummary:
    sequence_number: int
    event_type: str
    actor_type: str
    recovery_action_id: UUID | None
    previous_event_hash: str | None
    event_hash: str
    hash_algorithm: str
    occurred_at: datetime
    provider_status: str | None = None
    outcome_status: str | None = None


@dataclass(frozen=True, slots=True)
class RecoveryAuditChainSummary:
    valid: bool
    reason: str
    checked_event_count: int
    broken_sequence_number: int | None
    total_event_count: int
    timeline_truncated: bool
    events: tuple[RecoveryAuditEventSummary, ...]


@dataclass(frozen=True, slots=True)
class RecoveryCaseDetail:
    recovery_case: RecoveryCaseSnapshot
    payment_lifecycle: PaymentLifecycleSnapshot
    agent_runs: tuple[RecoveryAgentRunSummary, ...]
    actions: tuple[RecoveryActionSummary, ...]
    outcome: RecoveryOutcomeSummary | None
    payment_transitions: tuple[PaymentTransitionSummary, ...]
    audit_chain: RecoveryAuditChainSummary
    approvals: tuple[RecoveryApprovalSummary, ...] = ()
    payment_evidence: tuple[PaymentEvidenceSummary, ...] = ()
    payment_truth: tuple[PaymentTruthSummary, ...] = ()
    investigations: tuple[InvestigationSessionSummary, ...] = ()


def build_recovery_case_snapshot(case: RecoveryCase) -> RecoveryCaseSnapshot:
    return RecoveryCaseSnapshot(
        recovery_case_id=case.id,
        status=case.status,
        amount_minor=case.amount_minor,
        currency=case.currency,
        payment_method=case.payment_method,
        source_incident_id=case.source_incident_id,
        recovery_attempt_count=case.recovery_attempt_count,
        active_payment_link_id=case.active_payment_link_id,
        next_action_at=case.next_action_at,
        late_authorization_detected_at=case.late_authorization_detected_at,
        opened_at=case.opened_at,
        recovered_at=case.recovered_at,
        closed_at=case.closed_at,
        close_reason=case.close_reason,
    )


def build_payment_lifecycle_snapshot(
    payment_attempt: PaymentAttempt,
) -> PaymentLifecycleSnapshot:
    return PaymentLifecycleSnapshot(
        payment_attempt_id=payment_attempt.id,
        current_state=payment_attempt.current_state,
        state_version=payment_attempt.state_version,
        amount_minor=payment_attempt.amount_minor,
        currency=payment_attempt.currency,
        payment_method=payment_attempt.method,
        error_code=payment_attempt.error_code,
        error_source=payment_attempt.error_source,
        error_step=payment_attempt.error_step,
        error_reason=payment_attempt.error_reason,
        recovery_eligible=payment_attempt.recovery_eligible,
        recovery_stopped_at=payment_attempt.recovery_stopped_at,
        recovery_stop_reason=payment_attempt.recovery_stop_reason,
        late_authorization_detected_at=payment_attempt.late_authorization_detected_at,
    )


def build_agent_run_summary(agent_run: RecoveryAgentRun) -> RecoveryAgentRunSummary:
    trace = build_recovery_ai_trace(agent_run.evidence)
    return RecoveryAgentRunSummary(
        agent_run_id=agent_run.id,
        run_number=agent_run.run_number,
        status=agent_run.status,
        planner_provider=agent_run.planner_provider,
        model_name=agent_run.model_name,
        prompt_version=agent_run.prompt_version,
        reasoning_summary=agent_run.reasoning_summary,
        proposed_action_count=agent_run.proposed_action_count,
        failure_code=agent_run.failure_code,
        started_at=agent_run.started_at,
        completed_at=agent_run.completed_at,
        ai_trace=trace,
        decision_source=plan_source(
            planner_provider=agent_run.planner_provider,
            model_name=agent_run.model_name,
            fallback_used=trace.fallback_used,
            fallback_reason=trace.fallback_reason,
        ),
    )


def build_action_summary(action: RecoveryAction) -> RecoveryActionSummary:
    return RecoveryActionSummary(
        recovery_action_id=action.id,
        agent_run_id=action.agent_run_id,
        sequence_number=action.sequence_number,
        action_type=action.action_type,
        status=action.status,
        proposal_reason=action.proposal_reason,
        amount_minor=action.amount_minor,
        currency=action.currency,
        channel=action.channel,
        target_payment_method=action.target_payment_method,
        execute_after=action.execute_after,
        policy_outcome=action.policy_outcome,
        policy_guardrails=tuple(action.policy_guardrails),
        policy_check_results=tuple(action.policy_check_results),
        policy_explanation=action.policy_explanation,
        policy_version=action.policy_version,
        policy_evaluated_at=action.policy_evaluated_at,
        execution_attempt_count=action.execution_attempt_count,
        provider_action_id=action.provider_action_id,
        provider_action_status=action.provider_action_status,
        provider_action_url=action.provider_action_url,
        provider_action_expires_at=action.provider_action_expires_at,
        last_error=action.last_error,
        started_at=action.started_at,
        completed_at=action.completed_at,
    )


def build_approval_summary(approval: RecoveryApproval) -> RecoveryApprovalSummary:
    return RecoveryApprovalSummary(
        approval_id=approval.id,
        recovery_action_id=approval.recovery_action_id,
        status=approval.status,
        request_reason=approval.request_reason,
        amount_minor=approval.amount_minor,
        currency=approval.currency,
        threshold_minor=approval.threshold_minor,
        request_context=approval.request_context,
        requested_at=approval.requested_at,
        expires_at=approval.expires_at,
        decided_at=approval.decided_at,
        decided_by=approval.decided_by,
        decision_reason=approval.decision_reason,
        version=approval.version,
    )


def build_outcome_summary(outcome: RecoveryOutcome) -> RecoveryOutcomeSummary:
    return RecoveryOutcomeSummary(
        recovery_outcome_id=outcome.id,
        status=outcome.status,
        attribution=outcome.attribution,
        recovery_action_id=outcome.recovery_action_id,
        payment_link_id=outcome.payment_link_id,
        gross_recovered_minor=outcome.gross_recovered_minor,
        reversed_minor=outcome.reversed_minor,
        duplicate_collection_prevented_minor=(outcome.duplicate_collection_prevented_minor),
        evidence_event_count=len(outcome.evidence_event_ids),
        occurred_at=outcome.occurred_at,
        updated_at=outcome.updated_at,
    )


def build_payment_transition_summary(
    transition: PaymentStateTransition,
) -> PaymentTransitionSummary:
    return PaymentTransitionSummary(
        event_type=transition.event_type,
        previous_state=transition.previous_state,
        incoming_state=transition.incoming_state,
        resulting_state=transition.resulting_state,
        resulting_version=transition.resulting_version,
        outcome=transition.outcome,
        reason=transition.reason,
        evidence_source=transition.evidence_source,
        delivery_classification=transition.delivery_classification,
        delivery_latency_ms=transition.delivery_latency_ms,
        late_authorization=transition.late_authorization,
        stop_recovery=transition.stop_recovery,
        event_created_at=transition.event_created_at,
        processed_at=transition.processed_at,
    )


def build_payment_evidence_summary(evidence: PaymentEvidenceRecord) -> PaymentEvidenceSummary:
    return PaymentEvidenceSummary(
        evidence_id=evidence.id,
        source=evidence.source,
        source_reference=evidence.source_reference,
        fact_name=evidence.fact_name,
        fact_value=evidence.fact_value,
        content_sha256=evidence.content_sha256,
        observed_at=evidence.observed_at,
        event_at=evidence.event_at,
        fresh_until=evidence.fresh_until,
        verified=evidence.verified,
        signature_verified=evidence.signature_verified,
        normalized_fields=evidence.normalized_fields,
        reliability=evidence.reliability,
        unavailable_reason=evidence.unavailable_reason,
    )


def build_payment_truth_summary(snapshot: PaymentTruthSnapshotRecord) -> PaymentTruthSummary:
    return PaymentTruthSummary(
        truth_snapshot_id=snapshot.id,
        version=snapshot.version,
        state=snapshot.state,
        evidence_refs=tuple(snapshot.evidence_refs),
        conflict_codes=tuple(snapshot.conflict_codes),
        evidence_digest=snapshot.evidence_digest,
        resolver_version=snapshot.resolver_version,
        resolved_at=snapshot.resolved_at,
    )


def build_audit_chain_summary(
    *,
    entries: tuple[RecoveryAuditChainEntry, ...],
    verification: RecoveryAuditVerification,
    blind: Collection[UUID] = (),
) -> RecoveryAuditChainSummary:
    """``blind``: messages about which a person decides before a model's reading is shown.

    While there is one, the event of a comparison is left out, and so is what would show the gap:
    the events are counted as they are listed, and none names the one before it. Each keeps its own
    hash. The chain is checked in full, as always.
    """
    waits = bool(blind)
    not_shown_yet = {str(item) for item in blind}
    shown = [
        entry
        for entry in entries
        if not (
            entry.event_type == COMPARED_EVENT
            and entry.event_data.get("mode") != AIMode.ASSIST.value
            and entry.event_data.get("message_id") in not_shown_yet
        )
    ]
    timeline_entries = shown[:MAX_AUDIT_EVENTS]

    def event_string(entry: RecoveryAuditChainEntry, key: str) -> str | None:
        value = entry.event_data.get(key)
        return value if isinstance(value, str) else None

    return RecoveryAuditChainSummary(
        valid=verification.valid,
        reason=verification.reason.value,
        checked_event_count=(
            verification.checked_event_count - (len(entries) - len(shown))
            if verification.valid
            else verification.checked_event_count
        ),
        broken_sequence_number=verification.broken_sequence_number,
        total_event_count=len(shown),
        timeline_truncated=len(shown) > MAX_AUDIT_EVENTS,
        events=tuple(
            RecoveryAuditEventSummary(
                sequence_number=place if waits else entry.sequence_number,
                event_type=entry.event_type,
                actor_type=entry.actor_type,
                recovery_action_id=entry.recovery_action_id,
                previous_event_hash=None if waits else entry.previous_event_hash,
                event_hash=entry.event_hash,
                hash_algorithm=entry.hash_algorithm,
                occurred_at=entry.occurred_at,
                provider_status=event_string(entry, "provider_status"),
                outcome_status=event_string(entry, "outcome_status"),
            )
            for place, entry in enumerate(timeline_entries, start=1)
        ),
    )


async def load_recovery_case_detail(
    session: AsyncSession,
    *,
    recovery_case_id: UUID,
) -> RecoveryCaseDetail:
    case_result = await session.execute(
        select(RecoveryCase, PaymentAttempt, RecoveryOutcome)
        .join(
            PaymentAttempt,
            PaymentAttempt.id == RecoveryCase.payment_attempt_id,
        )
        .outerjoin(
            RecoveryOutcome,
            RecoveryOutcome.recovery_case_id == RecoveryCase.id,
        )
        .where(RecoveryCase.id == recovery_case_id),
    )
    row = case_result.one_or_none()

    if row is None:
        raise RecoveryCaseDetailNotFoundError(
            f"Recovery case {recovery_case_id} does not exist",
        )

    recovery_case, payment_attempt, outcome = row

    agent_runs_result = await session.execute(
        select(RecoveryAgentRun)
        .where(RecoveryAgentRun.recovery_case_id == recovery_case_id)
        .order_by(RecoveryAgentRun.run_number.desc())
        .limit(MAX_AGENT_RUN_SUMMARIES),
    )
    actions_result = await session.execute(
        select(RecoveryAction)
        .where(RecoveryAction.recovery_case_id == recovery_case_id)
        .order_by(RecoveryAction.sequence_number)
        .limit(MAX_ACTION_SUMMARIES),
    )
    approvals_result = await session.execute(
        select(RecoveryApproval)
        .where(RecoveryApproval.recovery_case_id == recovery_case_id)
        .order_by(RecoveryApproval.requested_at, RecoveryApproval.id),
    )
    transitions_result = await session.execute(
        select(PaymentStateTransition)
        .where(PaymentStateTransition.payment_attempt_id == payment_attempt.id)
        .order_by(
            PaymentStateTransition.event_created_at,
            PaymentStateTransition.id,
        )
        .limit(MAX_PAYMENT_TRANSITIONS),
    )
    evidence_result = await session.execute(
        select(PaymentEvidenceRecord)
        .where(PaymentEvidenceRecord.payment_attempt_id == payment_attempt.id)
        .order_by(
            PaymentEvidenceRecord.observed_at.desc(),
            # One answer often brings several facts with the same time. IDs are random.
            PaymentEvidenceRecord.fact_name,
            PaymentEvidenceRecord.source,
            PaymentEvidenceRecord.fact_value,
            PaymentEvidenceRecord.id,
        )
        .limit(MAX_PAYMENT_EVIDENCE),
    )
    truth_result = await session.execute(
        select(PaymentTruthSnapshotRecord)
        .where(PaymentTruthSnapshotRecord.payment_attempt_id == payment_attempt.id)
        .order_by(PaymentTruthSnapshotRecord.version.desc())
        .limit(MAX_TRUTH_SNAPSHOTS),
    )
    investigation_result = await session.execute(
        select(RecoveryInvestigationSession)
        .where(RecoveryInvestigationSession.recovery_case_id == recovery_case_id)
        .order_by(RecoveryInvestigationSession.started_at.desc())
        .limit(MAX_INVESTIGATION_SESSIONS),
    )
    investigation_sessions = tuple(investigation_result.scalars().all())
    investigation_ids = tuple(item.id for item in investigation_sessions)
    steps_by_session: dict[UUID, list[RecoveryInvestigationStep]] = {}
    hypotheses_by_session: dict[UUID, list[RecoveryInvestigationHypothesis]] = {}
    attempts_by_session: dict[UUID, list[RecoveryInvestigationProviderAttempt]] = {}
    if investigation_ids:
        steps_result = await session.execute(
            select(RecoveryInvestigationStep)
            .where(RecoveryInvestigationStep.session_id.in_(investigation_ids))
            .order_by(
                RecoveryInvestigationStep.session_id, RecoveryInvestigationStep.sequence_number
            )
            .limit(MAX_INVESTIGATION_STEPS),
        )
        for step in steps_result.scalars().all():
            steps_by_session.setdefault(step.session_id, []).append(step)
        hypotheses_result = await session.execute(
            select(RecoveryInvestigationHypothesis)
            .where(RecoveryInvestigationHypothesis.session_id.in_(investigation_ids))
            .order_by(
                RecoveryInvestigationHypothesis.session_id,
                RecoveryInvestigationHypothesis.hypothesis_key,
            ),
        )
        for hypothesis in hypotheses_result.scalars().all():
            hypotheses_by_session.setdefault(hypothesis.session_id, []).append(hypothesis)
        attempts_result = await session.execute(
            select(RecoveryInvestigationProviderAttempt)
            .where(RecoveryInvestigationProviderAttempt.session_id.in_(investigation_ids))
            .order_by(
                RecoveryInvestigationProviderAttempt.session_id,
                RecoveryInvestigationProviderAttempt.sequence_number,
            )
        )
        for attempt in attempts_result.scalars().all():
            attempts_by_session.setdefault(attempt.session_id, []).append(attempt)

    audit_entries = await load_recovery_audit_chain(
        session,
        recovery_case_id=recovery_case_id,
    )
    audit_verification = await verify_persisted_recovery_audit_chain(
        session,
        recovery_case_id=recovery_case_id,
    )

    return RecoveryCaseDetail(
        recovery_case=build_recovery_case_snapshot(recovery_case),
        payment_lifecycle=build_payment_lifecycle_snapshot(payment_attempt),
        agent_runs=tuple(
            build_agent_run_summary(agent_run) for agent_run in agent_runs_result.scalars().all()
        ),
        actions=tuple(build_action_summary(action) for action in actions_result.scalars().all()),
        approvals=tuple(
            build_approval_summary(approval) for approval in approvals_result.scalars().all()
        ),
        outcome=build_outcome_summary(outcome) if outcome is not None else None,
        payment_transitions=tuple(
            build_payment_transition_summary(transition)
            for transition in transitions_result.scalars().all()
        ),
        payment_evidence=tuple(
            build_payment_evidence_summary(evidence) for evidence in evidence_result.scalars().all()
        ),
        payment_truth=tuple(
            build_payment_truth_summary(snapshot) for snapshot in truth_result.scalars().all()
        ),
        investigations=tuple(
            InvestigationSessionSummary(
                session_id=item.id,
                case_version=item.case_version,
                truth_version=item.truth_version,
                evidence_cutoff_at=item.evidence_cutoff_at,
                status=item.status,
                provider=item.provider,
                model_name=item.model_name,
                model_version=item.model_version,
                prompt_version=item.prompt_version,
                tool_registry_version=item.tool_registry_version,
                shadow_mode=item.shadow_mode,
                tool_call_count=item.tool_call_count,
                input_token_count=item.input_token_count,
                output_token_count=item.output_token_count,
                terminal_reason=item.terminal_reason,
                result_summary=item.result_summary,
                result_evidence_ids=tuple(item.result_evidence_ids),
                result_digest=item.result_digest,
                started_at=item.started_at,
                completed_at=item.completed_at,
                decision_source=investigation_source(
                    provider=item.provider, model_name=item.model_name, status=item.status
                ),
                steps=tuple(
                    InvestigationStepSummary(
                        sequence_number=step.sequence_number,
                        tool_name=step.tool_name,
                        outcome=step.outcome,
                        evidence_ids=tuple(step.evidence_ids),
                        error_code=step.error_code,
                        started_at=step.started_at,
                        completed_at=step.completed_at,
                        cumulative_tool_calls=step.cumulative_tool_calls,
                        cumulative_total_tokens=step.cumulative_total_tokens,
                        elapsed_ms=step.elapsed_ms,
                    )
                    for step in steps_by_session.get(item.id, [])
                ),
                hypotheses=tuple(
                    InvestigationHypothesisSummary(
                        hypothesis_key=hypothesis.hypothesis_key,
                        claim=hypothesis.claim,
                        status=hypothesis.status,
                        supporting_evidence_ids=tuple(hypothesis.supporting_evidence_ids),
                        contradicting_evidence_ids=tuple(hypothesis.contradicting_evidence_ids),
                        missing_questions=tuple(hypothesis.missing_questions),
                        next_observation=hypothesis.next_observation,
                        first_step=hypothesis.first_step,
                        last_step=hypothesis.last_step,
                        version=hypothesis.version,
                    )
                    for hypothesis in hypotheses_by_session.get(item.id, [])
                ),
                provider_attempts=tuple(
                    InvestigationProviderAttemptSummary(
                        sequence_number=attempt.sequence_number,
                        provider=attempt.provider,
                        requested_model=attempt.requested_model,
                        returned_model=attempt.returned_model,
                        model_version=attempt.model_version,
                        started_at=attempt.started_at,
                        completed_at=attempt.completed_at,
                        latency_ms=attempt.latency_ms,
                        status=attempt.status,
                        failure_kind=attempt.failure_kind,
                        http_status_code=attempt.http_status_code,
                        input_token_count=attempt.input_token_count,
                        output_token_count=attempt.output_token_count,
                        selected_result=attempt.selected_result,
                    )
                    for attempt in attempts_by_session.get(item.id, [])
                ),
            )
            for item in investigation_sessions
        ),
        audit_chain=build_audit_chain_summary(
            entries=audit_entries,
            verification=audit_verification,
            blind=await blind_messages_of_case(session, recovery_case_id),
        ),
    )
