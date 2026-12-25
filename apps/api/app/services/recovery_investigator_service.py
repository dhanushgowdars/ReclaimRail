"""Bounded, durable, read-only recovery evidence investigation."""

import asyncio
import hashlib
import json
import random
import time
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.investigation import (
    RecoveryInvestigationAdvice,
    RecoveryInvestigationFinding,
    RecoveryInvestigationGap,
    RecoveryInvestigationHypothesis,
    RecoveryInvestigationProviderAttempt,
    RecoveryInvestigationSession,
    RecoveryInvestigationStep,
)
from app.db.models.payment_truth import PaymentTruthSnapshotRecord
from app.db.models.recovery import RecoveryCase
from app.domain.investigation import (
    HypothesisStatus,
    InvestigationBudgets,
    InvestigationStatus,
    InvestigationToolObservation,
    InvestigationTurnAction,
    InvestigatorProviderResponse,
    InvestigatorTurn,
    NextStep,
)
from app.domain.purchase_investigation.advice import StepAssessment, assess_steps
from app.domain.purchase_investigation.connections import EvidenceConnection, find_connections
from app.domain.purchase_investigation.facts import (
    ORDER_VISIBILITY,
    ForeignEvidenceError,
    PurchaseFacts,
)
from app.domain.purchase_investigation.gaps import SHOWN_GAPS, EvidenceGap, Lookup, find_gaps
from app.domain.purchase_investigation.review import (
    GapStatus,
    ReviewedAnswer,
    ReviewedGap,
    review_answer,
    review_gaps,
)
from app.integrations.investigator import (
    EvidenceInvestigatorFailureKind,
    EvidenceInvestigatorProvider,
    EvidenceInvestigatorProviderError,
)
from app.integrations.purchase_investigation_task import PURCHASE_PROMPT_VERSION
from app.services.purchase_evidence import PurchaseTooLargeError, load_purchase_facts
from app.services.purchase_investigation_tools import (
    PURCHASE_TOOL_NAMES,
    offered_tools,
    refused_lookup,
    run_purchase_tool,
)
from app.services.recovery_investigation_tools import (
    PURCHASE_REGISTRY_VERSION,
    TOOL_TIMEOUT_SECONDS,
    InvestigationToolRejectedError,
    PagedCaseArguments,
    execute_investigation_tool,
    parse_tool_arguments,
)

SessionFactory = async_sessionmaker[AsyncSession]

# Evidence of a purchase can change often, for example while a provider comes and goes. So many
# investigations of one case version are enough; after that the last one stands.
MAXIMUM_INVESTIGATIONS_PER_CASE_VERSION: Final = 3
MOST_CONNECTIONS: Final = 50
# One number for the whole database: requests are counted one after the other.
_DAILY_LIMIT_LOCK: Final = 7_170_170


class DailyInvestigationLimitError(RuntimeError):
    """So many investigations were asked for in 24 hours. Nothing was started."""


@dataclass(frozen=True, slots=True)
class AskedBy:
    """The person who asks for an investigation, why, and how many may be asked for in a day."""

    name: str
    reason: str
    daily_limit: int


async def _refuse_above_daily_limit(
    session: AsyncSession, asked: AskedBy, *, now: datetime
) -> None:
    await session.execute(select(func.pg_advisory_xact_lock(_DAILY_LIMIT_LOCK)))
    used = await session.scalar(
        select(func.count())
        .select_from(RecoveryInvestigationSession)
        .where(
            RecoveryInvestigationSession.started_by == "operator",
            RecoveryInvestigationSession.started_at > now - timedelta(days=1),
        )
    )
    if (used or 0) >= asked.daily_limit:
        raise DailyInvestigationLimitError("The daily number of investigations is used up")


@dataclass(frozen=True, slots=True)
class RecoveryInvestigationResult:
    session_id: UUID
    status: InvestigationStatus
    terminal_reason: str
    result_summary: str | None
    evidence_ids: tuple[str, ...]


def _digest(value: object) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    return hashlib.sha256(encoded).hexdigest()


def _parse_turn(response: InvestigatorProviderResponse) -> InvestigatorTurn:
    if isinstance(response.turn, InvestigatorTurn):
        return response.turn
    if isinstance(response.turn, str):
        return InvestigatorTurn.model_validate_json(response.turn)
    return InvestigatorTurn.model_validate(response.turn)


def _as_result(record: RecoveryInvestigationSession) -> RecoveryInvestigationResult:
    return RecoveryInvestigationResult(
        session_id=record.id,
        status=InvestigationStatus(record.status),
        terminal_reason=record.terminal_reason or "running",
        result_summary=record.result_summary,
        evidence_ids=tuple(record.result_evidence_ids),
    )


async def _start_provider_attempt(
    session_factory: SessionFactory, *, session_id: UUID, provider: EvidenceInvestigatorProvider
) -> UUID:
    """Allocate one durable receipt before egress; the session lock serializes sequences."""
    async with session_factory.begin() as session:
        await session.get(RecoveryInvestigationSession, session_id, with_for_update=True)
        latest_sequence = await session.scalar(
            select(
                func.coalesce(func.max(RecoveryInvestigationProviderAttempt.sequence_number), 0)
            ).where(RecoveryInvestigationProviderAttempt.session_id == session_id)
        )
        sequence = (latest_sequence or 0) + 1
        attempt = RecoveryInvestigationProviderAttempt(
            session_id=session_id,
            sequence_number=sequence,
            provider=getattr(provider, "provider_name", "unknown"),
            requested_model=str(getattr(provider, "model_name", "unknown")),
            started_at=datetime.now(UTC),
            status="started",
        )
        session.add(attempt)
        await session.flush()
        return attempt.id


async def _finalize_provider_attempt(
    session_factory: SessionFactory,
    *,
    attempt_id: UUID | None,
    response: InvestigatorProviderResponse | None = None,
    error: EvidenceInvestigatorProviderError | None = None,
) -> None:
    """Idempotently close an attempt without persisting raw error data."""
    if attempt_id is None:
        return
    async with session_factory.begin() as session:
        attempt = await session.get(
            RecoveryInvestigationProviderAttempt, attempt_id, with_for_update=True
        )
        if attempt is None or attempt.completed_at is not None:
            return
        completed = datetime.now(UTC)
        attempt.completed_at = completed
        attempt.latency_ms = max(0, int((completed - attempt.started_at).total_seconds() * 1000))
        if response is not None:
            attempt.status = "succeeded"
            attempt.returned_model = response.model_name
            attempt.model_version = response.model_version
            attempt.input_token_count = response.input_token_count or 0
            attempt.output_token_count = response.output_token_count or 0
            attempt.selected_result = True
            record = await session.get(
                RecoveryInvestigationSession, attempt.session_id, with_for_update=True
            )
            if record is not None:
                record.provider = response.provider
                record.model_name = response.model_name
                record.model_version = response.model_version or response.model_name
        else:
            attempt.status = "failed_safe"
            attempt.failure_kind = error.kind.value if error else "interrupted"
            attempt.http_status_code = error.status_code if error else None


async def _load_existing(
    session: AsyncSession,
    recovery_case_id: UUID,
    case_version: int,
    evidence_version: str,
    started_by: str,
) -> RecoveryInvestigationSession | None:
    """The investigation of exactly this evidence, or the last one when there were enough."""
    earlier = (
        await session.scalars(
            select(RecoveryInvestigationSession)
            .where(
                RecoveryInvestigationSession.recovery_case_id == recovery_case_id,
                RecoveryInvestigationSession.case_version == case_version,
                RecoveryInvestigationSession.started_by == started_by,
            )
            .order_by(
                RecoveryInvestigationSession.started_at.desc(), RecoveryInvestigationSession.id
            ),
        )
    ).all()
    same = next((item for item in earlier if item.evidence_version == evidence_version), None)
    if same is None and len(earlier) >= MAXIMUM_INVESTIGATIONS_PER_CASE_VERSION:
        return earlier[0]
    return same


@dataclass(frozen=True, slots=True)
class _Purchase:
    """What code knows about the purchase before a model is asked."""

    facts: PurchaseFacts
    gaps: tuple[EvidenceGap, ...]
    steps: Mapping[NextStep, StepAssessment]
    connections: tuple[EvidenceConnection, ...]

    @classmethod
    def of(cls, facts: PurchaseFacts) -> "_Purchase":
        gaps = find_gaps(facts)
        return cls(facts, gaps, assess_steps(facts, gaps), find_connections(facts))

    def overview(self) -> dict[str, object]:
        facts = self.facts
        return {
            "orders": len(facts.orders),
            "payments": len(facts.payments),
            "payment_statuses": dict(
                Counter(payment.status.value for payment in facts.payments),
            ),
            "amount_minor": facts.amount_minor,
            "currency": facts.currency,
            "marked_paid": facts.marked_paid,
            "possible_double_payment_open": facts.double_payment_open,
            "case_status": facts.case_status,
            "order_visibility": ORDER_VISIBILITY,
        }


def _store_rules_view(
    session: AsyncSession, record: RecoveryInvestigationSession, purchase: _Purchase
) -> None:
    """The gaps and the rules' own advice. They exist even when no model ever answers."""
    session.add_all(
        RecoveryInvestigationGap(
            session_id=record.id,
            position=position,
            gap_key=gap.key,
            kind=gap.kind.value,
            subject=gap.subject,
            must_be_said=gap.must_be_said,
            wanted_evidence_ids=sorted(gap.wanted),
            status=GapStatus.NOT_EXAMINED.value,
        )
        for position, gap in enumerate(purchase.gaps, start=1)
    )
    session.add_all(
        RecoveryInvestigationAdvice(
            session_id=record.id,
            source="rules",
            position=position,
            step=item.step.value,
            accepted=item.fits,
            reasons=list(item.reasons),
            evidence_ids=list(item.evidence_ids),
            recovery_action=item.recovery_action,
        )
        for position, item in enumerate(purchase.steps.values(), start=1)
    )


async def _store_gap_status(
    session: AsyncSession, session_id: UUID, reviewed: Sequence[ReviewedGap]
) -> None:
    if not reviewed:
        return
    status = {item.gap.key: item.status.value for item in reviewed}
    for row in await session.scalars(
        select(RecoveryInvestigationGap).where(RecoveryInvestigationGap.session_id == session_id),
    ):
        row.status = status[row.gap_key]


async def _store_answer(
    session: AsyncSession,
    record: RecoveryInvestigationSession,
    turn: InvestigatorTurn,
    answer: ReviewedAnswer,
) -> None:
    """Every part of the answer with its verdict, the refused parts too."""
    await _store_gap_status(session, record.id, answer.gaps)
    for position, item in enumerate(answer.findings, start=1):
        session.add(
            RecoveryInvestigationFinding(
                session_id=record.id,
                position=position,
                kind=item.finding.kind.value,
                says=item.finding.says.value,
                subject=item.finding.subject,
                other_subject=item.finding.other_subject,
                amount_minor=item.finding.amount_minor,
                currency=item.finding.currency,
                evidence_ids=list(item.finding.evidence_ids),
                accepted=item.accepted,
                refusals=[refusal.value for refusal in item.refusals],
            ),
        )
    for position, step in enumerate(answer.steps, start=1):
        session.add(
            RecoveryInvestigationAdvice(
                session_id=record.id,
                source="model",
                position=position,
                step=step.proposed.step.value,
                accepted=step.accepted,
                reasons=list(step.refusals),
                evidence_ids=list(step.proposed.evidence_ids),
                recovery_action=step.proposed.recovery_action,
                model_reason=step.proposed.reason,
                not_chosen=[
                    {"step": other.step.value, "reason": other.reason}
                    for other in step.proposed.not_chosen
                ],
            ),
        )
    record.model_summary = turn.summary or turn.abstention_reason
    record.answer_problems = [problem.value for problem in answer.problems]


async def _create_or_load_session(
    session_factory: SessionFactory,
    *,
    recovery_case_id: UUID,
    provider: EvidenceInvestigatorProvider | None,
    started_at: datetime,
    budgets: InvestigationBudgets,
    purchase: _Purchase | None,
    prompt_version: str = PURCHASE_PROMPT_VERSION,
    asked: "AskedBy | None" = None,
) -> tuple[RecoveryInvestigationSession, bool]:
    started_by = "planning" if asked is None else "operator"
    evidence_version = purchase.facts.version if purchase is not None else ""
    try:
        async with session_factory.begin() as session:
            case_result = await session.execute(
                select(RecoveryCase).where(RecoveryCase.id == recovery_case_id).with_for_update(),
            )
            recovery_case = case_result.scalar_one()
            existing = await _load_existing(
                session, recovery_case_id, recovery_case.version, evidence_version, started_by
            )
            if existing is not None:
                return existing, False
            if asked is not None:
                await _refuse_above_daily_limit(session, asked, now=started_at)
            truth_result = await session.execute(
                select(PaymentTruthSnapshotRecord)
                .where(
                    PaymentTruthSnapshotRecord.payment_attempt_id
                    == recovery_case.payment_attempt_id,
                    PaymentTruthSnapshotRecord.resolved_at <= started_at,
                )
                .order_by(PaymentTruthSnapshotRecord.version.desc())
                .limit(1),
            )
            truth = truth_result.scalar_one()
            record = RecoveryInvestigationSession(
                recovery_case_id=recovery_case.id,
                payment_attempt_id=recovery_case.payment_attempt_id,
                truth_snapshot_id=truth.id,
                case_version=recovery_case.version,
                truth_version=truth.version,
                evidence_cutoff_at=started_at,
                purchase_id=recovery_case.purchase_id,
                evidence_version=evidence_version,
                purchase_overview=purchase.overview() if purchase is not None else {},
                offered_tools=[
                    tool["name"]
                    for tool in (offered_tools(purchase.facts) if purchase is not None else ())
                ],
                policy_decision={
                    action: {"outcome": item.outcome, "guardrails": list(item.guardrails)}
                    for action, item in (
                        (purchase.facts.policy or {}) if purchase is not None else {}
                    ).items()
                },
                status=InvestigationStatus.RUNNING.value,
                provider=(
                    getattr(provider, "provider_name", "unknown")
                    if provider
                    else "deterministic_fallback"
                ),
                model_name=None,
                model_version=None,
                prompt_version=prompt_version,
                started_by=started_by,
                requested_by=asked.name if asked is not None else None,
                request_reason=asked.reason if asked is not None else None,
                evidence_connections=(
                    [item.as_dict() for item in purchase.connections[:MOST_CONNECTIONS]]
                    if purchase is not None
                    else []
                ),
                tool_registry_version=PURCHASE_REGISTRY_VERSION,
                shadow_mode=True,
                max_tool_calls=budgets.max_tool_calls,
                max_model_retries=budgets.max_model_retries,
                max_total_tokens=budgets.max_total_tokens,
                max_duration_ms=int(budgets.max_duration.total_seconds() * 1000),
                started_at=started_at,
            )
            session.add(record)
            await session.flush()
            if purchase is not None:
                _store_rules_view(session, record, purchase)
            return record, True
    except IntegrityError:
        async with session_factory() as session:
            case_version = await session.scalar(
                select(RecoveryCase.version).where(RecoveryCase.id == recovery_case_id),
            )
            if case_version is None:
                raise RuntimeError(
                    "Recovery case disappeared during investigation claim",
                ) from None
            existing = await _load_existing(
                session, recovery_case_id, case_version, evidence_version, started_by
            )
            if existing is None:
                raise
            return existing, False


async def _finish(
    session_factory: SessionFactory,
    *,
    session_id: UUID,
    status: InvestigationStatus,
    reason: str,
    completed_at: datetime,
    summary: str | None = None,
    evidence_ids: tuple[str, ...] = (),
) -> RecoveryInvestigationResult:
    async with session_factory.begin() as session:
        record = await session.get(RecoveryInvestigationSession, session_id, with_for_update=True)
        if record is None:
            raise RuntimeError("Investigation session disappeared")
        if record.status != InvestigationStatus.RUNNING.value:
            return _as_result(record)
        record.status = status.value
        record.terminal_reason = reason
        record.result_summary = summary
        record.result_evidence_ids = list(evidence_ids)
        record.result_digest = _digest(
            {
                "status": status.value,
                "reason": reason,
                "summary": summary,
                "evidence": evidence_ids,
            },
        )
        record.completed_at = completed_at
        await session.flush()
        return _as_result(record)


def _validate_citations(turn: InvestigatorTurn, known_evidence: set[str]) -> None:
    cited = set(turn.evidence_ids)
    for hypothesis in turn.hypotheses:
        cited.update(hypothesis.supporting_evidence_ids)
        cited.update(hypothesis.contradicting_evidence_ids)
    if cited.difference(known_evidence):
        raise ValueError("Model cited evidence that was not returned by a tool")


def _retry_delay_seconds(
    budgets: InvestigationBudgets,
    attempt: int,
    *,
    jitter_fraction: float | None = None,
) -> float:
    base_delay: float = min(
        float(budgets.retry_max_seconds),
        float(budgets.retry_base_seconds) * (2.0 ** max(0, attempt - 1)),
    )
    fraction = random.random() if jitter_fraction is None else jitter_fraction
    jitter = budgets.retry_jitter_ratio * ((2.0 * fraction) - 1.0)
    return max(0.0, base_delay * (1.0 + jitter))


async def _persist_hypotheses(
    session: AsyncSession,
    session_id: UUID,
    sequence_number: int,
    turn: InvestigatorTurn,
) -> None:
    for update in turn.hypotheses:
        # A working idea is not checked by code, so it is never stored as proven. What the
        # evidence supports is a finding.
        status = (
            HypothesisStatus.UNRESOLVED
            if update.status is HypothesisStatus.SUPPORTED
            else update.status
        )
        result = await session.execute(
            select(RecoveryInvestigationHypothesis).where(
                RecoveryInvestigationHypothesis.session_id == session_id,
                RecoveryInvestigationHypothesis.hypothesis_key == update.key,
            ),
        )
        record = result.scalar_one_or_none()
        if record is None:
            record = RecoveryInvestigationHypothesis(
                session_id=session_id,
                hypothesis_key=update.key,
                claim=update.claim,
                status=status.value,
                first_step=sequence_number,
                last_step=sequence_number,
                version=1,
            )
            session.add(record)
        else:
            record.version += 1
        record.claim = update.claim
        record.status = status.value
        record.supporting_evidence_ids = list(update.supporting_evidence_ids)
        record.contradicting_evidence_ids = list(update.contradicting_evidence_ids)
        record.missing_questions = list(update.missing_questions)
        record.next_observation = update.next_observation
        record.last_step = sequence_number


async def _look_up(
    session: AsyncSession,
    *,
    recovery_case_id: UUID,
    facts: PurchaseFacts,
    offered: Collection[str],
    turn: InvestigatorTurn,
    started_at: datetime,
) -> InvestigationToolObservation:
    """One read-only lookup. Everything it can reach belongs to the purchase of this case."""
    name, arguments = turn.tool_name or "", turn.tool_arguments or {}
    parsed = parse_tool_arguments(name, arguments)
    if parsed.case_id != recovery_case_id:
        raise InvestigationToolRejectedError("Tool arguments do not belong to this recovery case")
    if name not in offered:
        # It exists but has nothing to say here. That is an answer, not a reason to stop.
        return refused_lookup(
            name, "tool_not_offered", try_instead=sorted(offered), started_at=started_at
        )
    if name not in PURCHASE_TOOL_NAMES:
        return await execute_investigation_tool(
            session,
            recovery_case_id=recovery_case_id,
            evidence_cutoff_at=facts.as_of,
            tool_name=name,
            arguments=arguments,
            started_at=started_at,
        )
    if not isinstance(parsed, PagedCaseArguments):
        raise InvestigationToolRejectedError("Tool arguments failed strict validation")
    return run_purchase_tool(facts, tool_name=name, arguments=parsed, started_at=started_at)


def _gaps_left(gaps: Sequence[EvidenceGap], shown: set[str]) -> list[dict[str, object]]:
    return [
        {"gap": gap.key, "must_be_reported_unresolved": gap.must_be_said}
        for gap in gaps[:SHOWN_GAPS]
        if gap.must_be_said or not gap.was_read(shown)
    ]


def build_request(
    facts: PurchaseFacts,
    gaps: Sequence[EvidenceGap],
    *,
    case: dict[str, object],
    conversation_id: str,
    tools: Sequence[dict[str, object]],
    observations: Sequence[dict[str, object]],
    tool_calls_left: int,
    tokens_left: int,
) -> dict[str, object]:
    """What a model is told at each turn. The evaluation measures and plays exactly this."""
    return {
        "objective": (
            "Determine what the evidence about this whole purchase supports, contradicts, or "
            "leaves unresolved."
        ),
        "conversation_id": conversation_id,
        "case": case,
        "purchase": {
            "known_orders": len(facts.orders),
            "known_payments": len(facts.payments),
            "order_visibility": ORDER_VISIBILITY,
        },
        "evidence_gaps": [gap.for_model() for gap in gaps[:SHOWN_GAPS]],
        "tools": tools,
        "observations": observations,
        "budgets_remaining": {
            "tool_calls": tool_calls_left,
            "provider_retries": 0,
            "tokens": tokens_left,
        },
        "response_contract": "call one tool, or report the investigation",
    }


def build_observation(
    sequence: int,
    observation: InvestigationToolObservation,
    gaps: Sequence[EvidenceGap],
    shown: set[str],
) -> dict[str, object]:
    """One tool result as the model sees it."""
    return {
        "sequence": sequence,
        "tool": observation.tool_name,
        "outcome": observation.outcome.value,
        "evidence_ids": observation.evidence_ids,
        "payload": observation.payload,
        "gaps_left": _gaps_left(gaps, shown),
    }


class WholePurchaseMethod:
    """How a model is asked. This is version 1, word for word: planning and the pilot use it."""

    prompt_version = PURCHASE_PROMPT_VERSION

    def read_first(self, purchase: "_Purchase", *, most: int) -> tuple[Lookup, ...]:
        """What code reads before the first turn."""
        return ()

    def tools(
        self, facts: PurchaseFacts, already_read: Sequence[dict[str, object]]
    ) -> tuple[dict[str, object], ...]:
        return offered_tools(facts)

    def request(
        self,
        purchase: "_Purchase",
        *,
        already_read: Sequence[dict[str, object]],
        case: dict[str, object],
        conversation_id: str,
        tools: Sequence[dict[str, object]],
        observations: Sequence[dict[str, object]],
        tool_calls_left: int,
        tokens_left: int,
    ) -> dict[str, object] | None:
        """None: another turn cannot fit into the budget, so none is asked for."""
        return build_request(
            purchase.facts,
            purchase.gaps,
            case=case,
            conversation_id=conversation_id,
            tools=tools,
            observations=observations,
            tool_calls_left=tool_calls_left,
            tokens_left=tokens_left,
        )

    def observation(
        self,
        sequence: int,
        seen: InvestigationToolObservation,
        gaps: Sequence[EvidenceGap],
        shown: set[str],
    ) -> dict[str, object]:
        return build_observation(sequence, seen, gaps, shown)

    def answered(
        self, turn: InvestigatorTurn, facts: PurchaseFacts, *, shown: Collection[str]
    ) -> InvestigatorTurn:
        """The answer before it is reviewed."""
        return turn


WHOLE_PURCHASE: Final = WholePurchaseMethod()


async def _refuse_foreign_evidence(
    session_factory: SessionFactory,
    *,
    recovery_case_id: UUID,
    provider: EvidenceInvestigatorProvider | None,
    began: datetime,
    budgets: InvestigationBudgets,
    error: Exception,
    prompt_version: str,
    asked: AskedBy | None,
) -> RecoveryInvestigationResult:
    """Record why nothing was investigated. No model hears about it."""
    record, claimed = await _create_or_load_session(
        session_factory,
        recovery_case_id=recovery_case_id,
        provider=provider,
        started_at=began,
        budgets=budgets,
        purchase=None,
        prompt_version=prompt_version,
        asked=asked,
    )
    if not claimed:
        return _as_result(record)
    foreign = isinstance(error, ForeignEvidenceError)
    return await _finish(
        session_factory,
        session_id=record.id,
        status=InvestigationStatus.FAILED_SAFE,
        reason="foreign_evidence" if foreign else "purchase_too_large",
        completed_at=datetime.now(UTC),
        summary=f"{error}. Nothing was investigated; a person has to look.",
    )


async def _read_first(
    session_factory: SessionFactory,
    method: WholePurchaseMethod,
    purchase: _Purchase,
    *,
    record: RecoveryInvestigationSession,
    most: int,
    known_evidence: set[str],
    clock: float,
) -> list[dict[str, object]]:
    """Read what is needed in any case, and record it like every other lookup."""
    lookups = method.read_first(purchase, most=most)
    if not lookups:
        return []
    results = []
    async with session_factory.begin() as session:
        current = await session.get_one(
            RecoveryInvestigationSession, record.id, with_for_update=True
        )
        for number, lookup in enumerate(lookups, start=1):
            arguments = {"case_id": str(record.recovery_case_id), **dict(lookup.arguments)}
            parsed = parse_tool_arguments(lookup.tool, arguments)
            assert isinstance(parsed, PagedCaseArguments)
            seen = run_purchase_tool(
                purchase.facts,
                tool_name=lookup.tool,
                arguments=parsed,
                started_at=datetime.now(UTC),
            )
            known_evidence.update(seen.evidence_ids)
            results.append(method.observation(number, seen, purchase.gaps, known_evidence))
            session.add(
                RecoveryInvestigationStep(
                    session_id=current.id,
                    sequence_number=number,
                    tool_name=seen.tool_name,
                    read_by="code",
                    arguments=arguments,
                    outcome=seen.outcome.value,
                    evidence_ids=list(seen.evidence_ids),
                    output_payload=seen.payload,
                    error_code=seen.error_code,
                    model_response_digest=_digest("read by code before the first turn"),
                    cumulative_tool_calls=number,
                    cumulative_total_tokens=0,
                    elapsed_ms=int((time.monotonic() - clock) * 1000),
                    started_at=seen.started_at,
                    completed_at=seen.completed_at,
                )
            )
        current.tool_call_count = len(lookups)
        await _store_gap_status(
            session, current.id, review_gaps(purchase.gaps, shown=known_evidence)
        )
    return results


async def run_shadow_investigation(
    session_factory: SessionFactory,
    *,
    recovery_case_id: UUID,
    provider: EvidenceInvestigatorProvider | None,
    started_at: datetime | None = None,
    budgets: InvestigationBudgets | None = None,
    method: WholePurchaseMethod = WHOLE_PURCHASE,
    asked: AskedBy | None = None,
) -> RecoveryInvestigationResult:
    """Investigate the whole purchase once per state of its evidence, without any side effect.

    Rules load the facts, find the gaps and write their own advice first, so that exists with or
    without a model. A model may then look things up and answer. Its answer counts only if every
    part of it survives the check in ``review_answer``. Nothing here is read by planning,
    approval or execution.
    """
    clock = time.monotonic()
    began = started_at or datetime.now(UTC)
    budgets = budgets or InvestigationBudgets()
    if began.tzinfo is None or began.utcoffset() is None:
        raise ValueError("Investigation start time must be timezone-aware")

    def time_left() -> float:
        return budgets.max_duration.total_seconds() - (time.monotonic() - clock)

    try:
        async with session_factory.begin() as session:
            facts = await load_purchase_facts(
                session, recovery_case_id=recovery_case_id, as_of=began
            )
    except (ForeignEvidenceError, PurchaseTooLargeError) as error:
        return await _refuse_foreign_evidence(
            session_factory,
            recovery_case_id=recovery_case_id,
            provider=provider,
            began=began,
            budgets=budgets,
            error=error,
            prompt_version=method.prompt_version,
            asked=asked,
        )
    purchase = _Purchase.of(facts)
    record, claimed = await _create_or_load_session(
        session_factory,
        recovery_case_id=recovery_case_id,
        provider=provider,
        started_at=began,
        budgets=budgets,
        purchase=purchase,
        prompt_version=method.prompt_version,
        asked=asked,
    )
    if not claimed or record.status != InvestigationStatus.RUNNING.value:
        return _as_result(record)

    observations: list[dict[str, object]] = []
    known_evidence: set[str] = set()
    tool_calls = total_tokens = sequence = 0

    async def stop(reason: str, summary: str) -> RecoveryInvestigationResult:
        """End without an answer. The rules' view of the purchase is already stored."""
        return await _finish(
            session_factory,
            session_id=record.id,
            status=InvestigationStatus.FALLBACK,
            reason=reason,
            completed_at=datetime.now(UTC),
            summary=summary,
            evidence_ids=tuple(sorted(known_evidence)),
        )

    if provider is None:
        return await stop(
            "provider_unavailable",
            "No model investigation ran; deterministic policy remains authoritative.",
        )
    out_of_time = "Investigation stopped safely at its wall-clock budget."
    malformed = "Model output was malformed; deterministic policy remains authoritative."
    already_read = await _read_first(
        session_factory,
        method,
        purchase,
        record=record,
        most=budgets.max_tool_calls - 1,
        known_evidence=known_evidence,
        clock=clock,
    )
    # Lookups by code count as well, so the limit on lookups means the same as before.
    tool_calls = sequence = len(already_read)
    tools = method.tools(facts, already_read)
    offered = {str(tool["name"]) for tool in tools}
    while True:
        if time_left() <= 0:
            return await stop("duration_budget_exhausted", out_of_time)
        request = method.request(
            purchase,
            already_read=already_read,
            case={
                "id": str(recovery_case_id),
                "version": record.case_version,
                "truth_snapshot_id": str(record.truth_snapshot_id),
                "truth_version": record.truth_version,
                "evidence_cutoff_at": record.evidence_cutoff_at.isoformat(),
            },
            conversation_id=str(record.id),
            tools=tools,
            observations=observations,
            tool_calls_left=budgets.max_tool_calls - tool_calls,
            tokens_left=budgets.max_total_tokens - total_tokens,
        )
        if request is None:
            return await stop(
                "token_budget_exhausted",
                "Another turn would not fit into the token budget, so none was asked for.",
            )
        attempt_id = await _start_provider_attempt(
            session_factory, session_id=record.id, provider=provider
        )
        try:
            async with asyncio.timeout(max(0.001, time_left())):
                response = await provider.next_turn(request)
        except TimeoutError:
            await _finalize_provider_attempt(session_factory, attempt_id=attempt_id)
            return await stop("duration_budget_exhausted", out_of_time)
        except EvidenceInvestigatorProviderError as error:
            await _finalize_provider_attempt(session_factory, attempt_id=attempt_id, error=error)
            if error.kind is EvidenceInvestigatorFailureKind.MALFORMED_RESPONSE:
                return await stop("malformed_model_output", malformed)
            return await stop(
                f"provider_{error.kind.value}",
                "The model provider was unavailable; deterministic policy remains authoritative.",
            )
        except Exception as error:  # noqa: BLE001 - provider implementations are untrusted
            await _finalize_provider_attempt(session_factory, attempt_id=attempt_id)
            return await stop(
                f"provider_unclassified:{type(error).__name__}",
                "The model provider failed safely; deterministic policy remains authoritative.",
            )

        await _finalize_provider_attempt(session_factory, attempt_id=attempt_id, response=response)

        if response.input_token_count is None or response.output_token_count is None:
            return await stop(
                "usage_metadata_incomplete",
                "Model usage evidence was incomplete; deterministic policy remains authoritative.",
            )
        total_tokens += response.input_token_count + response.output_token_count
        if total_tokens > budgets.max_total_tokens:
            return await stop(
                "token_budget_exhausted", "Investigation stopped safely at its token budget."
            )
        try:
            turn = _parse_turn(response)
        except Exception:  # noqa: BLE001 - strict Pydantic boundary
            return await stop("malformed_model_output", malformed)
        turn = method.answered(turn, facts, shown=known_evidence)
        citations_known = True
        try:
            _validate_citations(turn, known_evidence)
        except ValueError:
            citations_known = False
            if turn.action is InvestigationTurnAction.CALL_TOOL:
                return await stop(
                    "invalid_model_citation",
                    "Model citations were invalid; deterministic policy remains authoritative.",
                )

        async with session_factory.begin() as session:
            current = await session.get(
                RecoveryInvestigationSession, record.id, with_for_update=True
            )
            if current is None:
                raise RuntimeError("Investigation session disappeared")
            current_case_version = await session.scalar(
                select(RecoveryCase.version).where(RecoveryCase.id == recovery_case_id),
            )
            # The model reasoned about one state of the purchase. If a payment, an order, an
            # approval or a message changed anywhere in it, that reasoning is about the past.
            now = began + timedelta(seconds=time.monotonic() - clock)
            try:
                latest = await load_purchase_facts(
                    session, recovery_case_id=recovery_case_id, as_of=now
                )
                unchanged = latest.version == facts.version
            except (ForeignEvidenceError, PurchaseTooLargeError):
                unchanged = False
            if current_case_version != record.case_version or not unchanged:
                current.status = InvestigationStatus.FAILED_SAFE.value
                current.terminal_reason = "superseded_by_new_evidence"
                current.result_summary = "The evidence changed during the investigation."
                current.completed_at = datetime.now(UTC)
                await session.flush()
                return _as_result(current)
            current.model_name = response.model_name
            current.model_version = response.model_version or response.model_name
            current.provider = response.provider
            current.input_token_count += response.input_token_count or 0
            current.output_token_count += response.output_token_count or 0

            if turn.action is not InvestigationTurnAction.CALL_TOOL:
                answer = review_answer(
                    turn, facts, purchase.gaps, purchase.steps, shown=known_evidence
                )
                await _store_answer(session, current, turn, answer)
                if citations_known:
                    await _persist_hypotheses(session, current.id, sequence, turn)
                if answer.refused or not citations_known:
                    current.status = InvestigationStatus.FALLBACK.value
                    current.terminal_reason = (
                        "conclusion_refused" if citations_known else "invalid_model_citation"
                    )
                elif turn.action is InvestigationTurnAction.COMPLETE:
                    current.status = InvestigationStatus.COMPLETED.value
                    current.terminal_reason = "evidence_conclusion"
                else:
                    current.status = InvestigationStatus.ABSTAINED.value
                    current.terminal_reason = "model_abstained"
                current.result_summary = (
                    answer.summary
                    if citations_known
                    else "Model citations were invalid; deterministic policy remains authoritative."
                )
                current.result_evidence_ids = (
                    list(turn.evidence_ids) if citations_known else sorted(known_evidence)
                )
                current.result_digest = _digest(
                    {
                        "turn": turn.model_dump(mode="json"),
                        "status": current.status,
                        "reason": current.terminal_reason,
                        "problems": answer.problems,
                        "findings": [item.refusals for item in answer.findings],
                        "steps": [item.refusals for item in answer.steps],
                        "gaps": {item.gap.key: item.status for item in answer.gaps},
                        "evidence_version": facts.version,
                    },
                )
                current.completed_at = datetime.now(UTC)
                await session.flush()
                return _as_result(current)

            if tool_calls >= budgets.max_tool_calls:
                current.status = InvestigationStatus.FALLBACK.value
                current.terminal_reason = "tool_budget_exhausted"
                current.result_summary = "Investigation stopped safely at its tool-call budget."
                current.result_evidence_ids = sorted(known_evidence)
                current.result_digest = _digest(current.result_evidence_ids)
                current.completed_at = datetime.now(UTC)
                await session.flush()
                return _as_result(current)

            sequence += 1
            tool_calls += 1
            tool_started = datetime.now(UTC)
            failure: tuple[str, str] | None = None
            try:
                async with asyncio.timeout(max(0.001, min(TOOL_TIMEOUT_SECONDS, time_left()))):
                    observation = await _look_up(
                        session,
                        recovery_case_id=recovery_case_id,
                        facts=facts,
                        offered=offered,
                        turn=turn,
                        started_at=tool_started,
                    )
            except InvestigationToolRejectedError as error:
                failure = ("tool_request_rejected", str(error))
            except TimeoutError:
                failure = ("tool_timeout", "Read-only evidence tool timed out.")
            except Exception as error:  # noqa: BLE001 - fail closed at the tool boundary
                failure = (
                    f"tool_failed:{type(error).__name__}",
                    "Read-only evidence retrieval failed safely.",
                )
            if failure is not None:
                current.status = InvestigationStatus.FAILED_SAFE.value
                current.terminal_reason, current.result_summary = failure
                current.completed_at = datetime.now(UTC)
                await session.flush()
                return _as_result(current)

            current.tool_call_count = tool_calls
            await _persist_hypotheses(session, current.id, sequence, turn)
            session.add(
                RecoveryInvestigationStep(
                    session_id=current.id,
                    sequence_number=sequence,
                    tool_name=observation.tool_name,
                    arguments=turn.tool_arguments or {},
                    outcome=observation.outcome.value,
                    evidence_ids=list(observation.evidence_ids),
                    output_payload=observation.payload,
                    error_code=observation.error_code,
                    model_response_digest=_digest(turn.model_dump(mode="json")),
                    input_token_count=response.input_token_count,
                    output_token_count=response.output_token_count,
                    cumulative_tool_calls=tool_calls,
                    cumulative_total_tokens=total_tokens,
                    elapsed_ms=int((time.monotonic() - clock) * 1000),
                    started_at=observation.started_at,
                    completed_at=observation.completed_at,
                ),
            )
            known_evidence.update(observation.evidence_ids)
            await _store_gap_status(
                session, current.id, review_gaps(purchase.gaps, shown=known_evidence)
            )
            observations.append(
                method.observation(sequence, observation, purchase.gaps, known_evidence)
            )
