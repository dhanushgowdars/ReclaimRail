"""Contracts for bounded, reviewer-safe recovery investigation."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class InvestigationStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    ABSTAINED = "abstained"
    FALLBACK = "fallback"
    FAILED_SAFE = "failed_safe"


class InvestigationTurnAction(StrEnum):
    CALL_TOOL = "call_tool"
    COMPLETE = "complete"
    ABSTAIN = "abstain"


class InvestigationToolOutcome(StrEnum):
    SUCCEEDED = "succeeded"
    UNAVAILABLE = "unavailable"
    REJECTED = "rejected"
    FAILED = "failed"


class HypothesisStatus(StrEnum):
    OPEN = "open"
    SUPPORTED = "supported"
    CONTRADICTED = "contradicted"
    UNRESOLVED = "unresolved"
    REJECTED = "rejected"


@dataclass(frozen=True, slots=True)
class InvestigationBudgets:
    max_tool_calls: int = 8
    max_model_retries: int = 2
    max_total_tokens: int = 12_000
    max_duration: timedelta = timedelta(seconds=30)
    retry_base_seconds: float = 0.5
    retry_max_seconds: float = 4.0
    retry_jitter_ratio: float = 0.2

    def __post_init__(self) -> None:
        if not 1 <= self.max_tool_calls <= 20:
            raise ValueError("Tool-call budget must be between one and twenty")
        if not 0 <= self.max_model_retries <= 5:
            raise ValueError("Model retry budget must be between zero and five")
        if not 256 <= self.max_total_tokens <= 100_000:
            raise ValueError("Token budget must be between 256 and 100000")
        if not timedelta(seconds=1) <= self.max_duration <= timedelta(minutes=5):
            raise ValueError("Investigation duration must be between one second and five minutes")
        if not 0.0 <= self.retry_base_seconds <= 30.0:
            raise ValueError("Provider retry base must be between zero and thirty seconds")
        if not self.retry_base_seconds <= self.retry_max_seconds <= 60.0:
            raise ValueError("Provider retry maximum must be at least the base and at most sixty")
        if not 0.0 <= self.retry_jitter_ratio <= 1.0:
            raise ValueError("Provider retry jitter ratio must be between zero and one")


class HypothesisUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=80, pattern=r"^[a-z0-9][a-z0-9_.-]*$")
    claim: str = Field(min_length=1, max_length=300)
    status: HypothesisStatus
    supporting_evidence_ids: tuple[str, ...] = Field(default=(), max_length=20)
    contradicting_evidence_ids: tuple[str, ...] = Field(default=(), max_length=20)
    missing_questions: tuple[str, ...] = Field(default=(), max_length=10)
    next_observation: str | None = Field(default=None, max_length=200)


class FindingKind(StrEnum):
    """What an investigator may conclude. Nothing outside this list can be checked by code."""

    PAYMENT_STATUS = "payment_status"
    KNOWN_PAYMENTS_ALL_FAILED = "known_payments_all_failed"
    KNOWN_PAYMENTS_ALL_SETTLED = "known_payments_all_settled"
    PURCHASE_PAID = "purchase_paid"
    DOUBLE_PAYMENT = "double_payment"
    LATE_AUTHORIZATION = "late_authorization"
    ORDER_VERIFIED = "order_verified"
    PROVIDER_INCIDENT = "provider_incident"
    CUSTOMER_STATEMENT_SUPPORTED = "customer_statement_supported"
    APPROVAL_USABLE = "approval_usable"
    CONTACT_ALLOWED = "contact_allowed"


class FindingAnswer(StrEnum):
    YES = "yes"
    NO = "no"
    # Only for ``payment_status``.
    CAPTURED = "captured"
    REFUNDED = "refunded"
    AUTHORIZED = "authorized"
    FAILED = "failed"
    PENDING = "pending"
    CONFLICTING = "conflicting"
    UNDECIDED = "undecided"


class InvestigationFinding(BaseModel):
    """One conclusion in a form that code can compare with stored evidence."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: FindingKind
    says: FindingAnswer
    # A payment, order, incident, message or approval ID. Empty when it is about the purchase.
    subject: str | None = Field(default=None, max_length=160)
    # The second payment of a double payment.
    other_subject: str | None = Field(default=None, max_length=160)
    amount_minor: int | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    evidence_ids: tuple[str, ...] = Field(default=(), max_length=20)

    @model_validator(mode="after")
    def the_answer_fits_the_question(self) -> Self:
        yes_or_no = self.says in {FindingAnswer.YES, FindingAnswer.NO}
        if yes_or_no is (self.kind is FindingKind.PAYMENT_STATUS):
            raise ValueError("This answer does not fit the kind of finding")
        return self


class NextStep(StrEnum):
    """What an investigator may suggest. Every one of them is advice, none is an order."""

    INVESTIGATE_DOUBLE_PAYMENT = "investigate_double_payment"
    PAUSE_DURING_OUTAGE = "pause_during_outage"
    REQUEST_HUMAN_REVIEW = "request_human_review"
    CONTINUE_RECONCILIATION = "continue_reconciliation"
    WAIT_FOR_PAYMENT_EVIDENCE = "wait_for_payment_evidence"
    SUPPRESS_CONTACT = "suppress_contact"
    SUGGEST_RECOVERY_ACTION = "suggest_recovery_action"
    NO_ACTION = "no_action"


class RejectedAlternative(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    step: NextStep
    reason: str = Field(min_length=1, max_length=200)


class ProposedStep(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    step: NextStep
    reason: str = Field(min_length=1, max_length=300)
    evidence_ids: tuple[str, ...] = Field(default=(), max_length=20)
    # Only with ``suggest_recovery_action``.
    recovery_action: str | None = Field(default=None, max_length=40)
    not_chosen: tuple[RejectedAlternative, ...] = Field(default=(), max_length=8)


class InvestigatorTurn(BaseModel):
    """One structured model turn; never stores private chain-of-thought."""

    model_config = ConfigDict(extra="forbid")
    action: InvestigationTurnAction
    tool_name: str | None = Field(default=None, max_length=80)
    tool_arguments: dict[str, object] | None = None
    hypotheses: tuple[HypothesisUpdate, ...] = Field(default=(), max_length=10)
    summary: str | None = Field(default=None, max_length=600)
    evidence_ids: tuple[str, ...] = Field(default=(), max_length=30)
    abstention_reason: str | None = Field(default=None, max_length=300)
    # A purchase investigation ends with these. Each is checked by code before it counts.
    findings: tuple[InvestigationFinding, ...] = Field(default=(), max_length=12)
    unresolved_gaps: tuple[str, ...] = Field(default=(), max_length=30)
    next_steps: tuple[ProposedStep, ...] = Field(default=(), max_length=3)

    @model_validator(mode="after")
    def validate_shape(self) -> Self:
        if self.action is InvestigationTurnAction.CALL_TOOL:
            if not self.tool_name or self.tool_arguments is None:
                raise ValueError("Tool turn requires tool name and arguments")
            if self.summary is not None or self.abstention_reason is not None:
                raise ValueError("Tool turn cannot contain a terminal result")
            if self.findings or self.unresolved_gaps or self.next_steps:
                raise ValueError("Tool turn cannot contain conclusions")
        elif self.action is InvestigationTurnAction.COMPLETE:
            if not self.summary or not self.evidence_ids:
                raise ValueError("Completed investigation requires summary and evidence")
            if self.tool_name is not None or self.tool_arguments is not None:
                raise ValueError("Completed investigation cannot request a tool")
        else:
            if not self.abstention_reason:
                raise ValueError("Abstention requires a reason")
            if self.tool_name is not None or self.tool_arguments is not None:
                raise ValueError("Abstention cannot request a tool")
        return self


@dataclass(frozen=True, slots=True)
class InvestigationToolObservation:
    tool_name: str
    outcome: InvestigationToolOutcome
    evidence_ids: tuple[str, ...]
    payload: dict[str, object]
    started_at: datetime
    completed_at: datetime
    error_code: str | None = None

    def __post_init__(self) -> None:
        for value in (self.started_at, self.completed_at):
            if value.tzinfo is None or value.utcoffset() is None:
                raise ValueError("Tool timestamps must be timezone-aware")
        if self.completed_at < self.started_at:
            raise ValueError("Tool completion cannot precede start")
        if self.outcome is InvestigationToolOutcome.SUCCEEDED and not self.evidence_ids:
            raise ValueError("Successful tool observation requires evidence references")


@dataclass(frozen=True, slots=True)
class InvestigatorProviderResponse:
    turn: object
    model_name: str
    model_version: str | None = None
    input_token_count: int | None = None
    output_token_count: int | None = None
    provider: str = "unknown"
    attempts: tuple[object, ...] = ()
    quota_metadata: dict[str, object] | None = None
