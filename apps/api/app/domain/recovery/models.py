from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Final
from uuid import UUID

from app.domain.incidents import IncidentSeverity
from app.domain.payments import DEFAULT_FAILURE_POLICY, FailurePolicy, PaymentState


class RecoveryCaseStatus(StrEnum):
    OPEN = "open"
    PLANNING = "planning"
    READY = "ready"
    AWAITING_APPROVAL = "awaiting_approval"
    EXECUTING = "executing"
    WAITING = "waiting"
    RECOVERED = "recovered"
    EXHAUSTED = "exhausted"
    CANCELLED = "cancelled"
    ESCALATED = "escalated"


class RecoveryActionType(StrEnum):
    CREATE_PAYMENT_LINK = "create_payment_link"
    # An address on the order that already exists. Only the rules may choose it, never a model.
    RESUME_ORIGINAL_ORDER = "resume_original_order"
    SEND_RECOVERY_MESSAGE = "send_recovery_message"
    OFFER_ALTERNATE_METHOD = "offer_alternate_method"
    WAIT = "wait"
    ESCALATE_HUMAN = "escalate_human"
    STOP_RECOVERY = "stop_recovery"


class RecoveryChannel(StrEnum):
    EMAIL = "email"
    SMS = "sms"
    WHATSAPP = "whatsapp"


class RecoveryPolicyOutcome(StrEnum):
    ALLOW = "allow"
    BLOCK = "block"
    ESCALATE = "escalate"
    STOP = "stop"


class RecoveryGuardrail(StrEnum):
    PAYMENT_ALREADY_COMPLETED = "payment_already_completed"
    PURCHASE_ALREADY_PAID = "purchase_already_paid"
    # The shop said in a signed report: cancelled, or expired.
    PURCHASE_ENDED = "purchase_ended"
    # The shop said that it costs something else now, or gave two amounts at once.
    PURCHASE_AMOUNT_CHANGED = "purchase_amount_changed"
    CUSTOMER_NAMED_A_DAY = "customer_named_a_day"
    ANOTHER_AGENT_COLLECTS = "another_agent_collects"
    LATE_AUTHORIZATION_DETECTED = "late_authorization_detected"
    CASE_TERMINAL = "case_terminal"
    CASE_ALREADY_ESCALATED = "case_already_escalated"
    MAX_ATTEMPTS_REACHED = "max_attempts_reached"
    QUIET_PERIOD_ACTIVE = "quiet_period_active"
    INCIDENT_CIRCUIT_BREAKER = "incident_circuit_breaker"
    OUTAGE_RESUMING = "outage_resuming"
    EMERGENCY_STOP_GLOBAL = "emergency_stop_global"
    EMERGENCY_STOP_ACCOUNT = "emergency_stop_account"
    UNCERTAIN_FAILURE_HOLD = "uncertain_failure_hold"
    PURCHASE_JOIN_PENDING = "purchase_join_pending"
    DUPLICATE_PAYMENT_LINK = "duplicate_payment_link"
    PAY_ADDRESS_LIVE = "pay_address_live"
    CONTACT_CONSENT_MISSING = "contact_consent_missing"
    CONTACT_LIMIT_REACHED = "contact_limit_reached"
    DISPUTE_REPORTED = "dispute_reported"
    CUSTOMER_MESSAGE_OPEN = "customer_message_open"
    PAYMENT_EVIDENCE_CONFLICT = "payment_evidence_conflict"
    ORDER_REGISTRATION_OPEN = "order_registration_open"
    NEW_ORDER_STARTED = "new_order_started"
    CUSTOMER_ASKED_TO_STOP = "customer_asked_to_stop"
    AMOUNT_MISMATCH = "amount_mismatch"
    CURRENCY_MISMATCH = "currency_mismatch"
    AUTOMATIC_AMOUNT_LIMIT = "automatic_amount_limit"
    AGENT_REQUESTED_ESCALATION = "agent_requested_escalation"
    AGENT_REQUESTED_STOP = "agent_requested_stop"


# Refusals that end by themselves or when an operator releases a stop or answers a message.
TEMPORARY_GUARDRAILS: Final = frozenset(
    {
        RecoveryGuardrail.QUIET_PERIOD_ACTIVE,
        RecoveryGuardrail.INCIDENT_CIRCUIT_BREAKER,
        RecoveryGuardrail.OUTAGE_RESUMING,
        RecoveryGuardrail.EMERGENCY_STOP_GLOBAL,
        RecoveryGuardrail.EMERGENCY_STOP_ACCOUNT,
        RecoveryGuardrail.UNCERTAIN_FAILURE_HOLD,
        RecoveryGuardrail.PURCHASE_JOIN_PENDING,
        RecoveryGuardrail.CUSTOMER_MESSAGE_OPEN,
        RecoveryGuardrail.PAYMENT_EVIDENCE_CONFLICT,
        RecoveryGuardrail.ORDER_REGISTRATION_OPEN,
        RecoveryGuardrail.NEW_ORDER_STARTED,
        RecoveryGuardrail.PAY_ADDRESS_LIVE,
        RecoveryGuardrail.PURCHASE_AMOUNT_CHANGED,
        RecoveryGuardrail.CUSTOMER_NAMED_A_DAY,
        RecoveryGuardrail.ANOTHER_AGENT_COLLECTS,
    },
)

CUSTOMER_CONTACT_ACTIONS: Final = frozenset(
    {
        RecoveryActionType.SEND_RECOVERY_MESSAGE,
        RecoveryActionType.OFFER_ALTERNATE_METHOD,
    },
)
# Both ask the customer for the money of the purchase, so both follow the same rules about amount,
# approval, stop and a second way to pay (T-41).
MONEY_REQUEST_ACTIONS: Final = frozenset(
    {
        RecoveryActionType.CREATE_PAYMENT_LINK,
        RecoveryActionType.RESUME_ORIGINAL_ORDER,
    },
)
# The shop writes to its customer about an address, so an address counts as contact. It has no
# channel, because the shop chooses it.
CONTACT_RULE_ACTIONS: Final = CUSTOMER_CONTACT_ACTIONS | {RecoveryActionType.RESUME_ORIGINAL_ORDER}


def _require_timezone_aware(
    value: datetime,
    *,
    field_name: str,
) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(
            f"{field_name} must be timezone-aware",
        )


def _normalize_required_text(
    value: str,
    *,
    field_name: str,
) -> str:
    normalized = value.strip()

    if not normalized:
        raise ValueError(f"{field_name} cannot be empty")

    return normalized


@dataclass(frozen=True, slots=True)
class RecoveryCaseSnapshot:
    case_id: UUID
    payment_attempt_id: UUID
    provider_payment_id: str

    payment_state: PaymentState
    amount_minor: int
    currency: str
    payment_method: str | None

    status: RecoveryCaseStatus
    recovery_attempt_count: int
    customer_contact_allowed: bool

    last_customer_contact_at: datetime | None = None
    active_payment_link_id: str | None = None
    active_incident_severity: IncidentSeverity | None = None
    late_authorization_detected_at: datetime | None = None
    recovered_at: datetime | None = None
    # True when any payment for the purchase succeeded, not only this one.
    purchase_paid: bool = False
    # Attempts and contact above are counted across the purchase, not only this case.
    emergency_stops: tuple[str, ...] = ()
    # End of the hold after an uncertain or unknown failure on any payment for the purchase.
    uncertain_failure_until: datetime | None = None
    # Says when to look again during that hold.
    failure_policy: FailurePolicy = DEFAULT_FAILURE_POLICY
    # Another order was found to belong to this purchase and is not merged in yet.
    purchase_join_pending: bool = False
    # Messages that reached, or may have reached, the customer about this purchase.
    customer_message_count: int = 0
    # Razorpay reported a dispute about one of the purchase's payments.
    dispute_reported: bool = False
    # The customer wrote something that a person has to read first.
    customer_message_open: bool = False
    # The shop reported an order of this purchase that is not checked or not settled yet.
    order_registration_open: bool = False
    # The sources of a payment disagree, or a payment of another shop is attached. Somebody may
    # have paid, so nobody is asked for money until that is clear.
    payment_evidence_conflict: bool = False
    # The customer was given a new order a moment ago and may be paying on it.
    new_order_until: datetime | None = None
    # An outage is over and this purchase waits for its turn, so that not everybody starts at once.
    outage_resume_at: datetime | None = None
    # The last answer about contact is a stop. A missing yes alone is not one.
    customer_asked_to_stop: bool = False
    # An address on the original order can still be used or has a payment on its way.
    pay_address_live: bool = False
    # The shop said that nobody may be asked for this money any more. It never comes back.
    purchase_ended: bool = False
    # The shop said that this case asks for the wrong amount. A newer report can change that.
    purchase_amount_changed: bool = False
    # A day that the customer named for paying holds contact back. None: until a person or an
    # answer about the payment comes.
    customer_named_a_day: bool = False
    promise_until: datetime | None = None
    # Another agent of the shop was told that it may collect, and may be doing it.
    another_agent_until: datetime | None = None
    # It may have charged, and Razorpay has not answered since.
    another_agent_charge_open: bool = False
    # Part of ``customer_message_count``: what other agents were told they may send.
    messages_by_another_agent: int = 0

    def __post_init__(self) -> None:
        provider_payment_id = _normalize_required_text(
            self.provider_payment_id,
            field_name="Provider payment ID",
        )
        object.__setattr__(
            self,
            "provider_payment_id",
            provider_payment_id,
        )

        if self.amount_minor <= 0:
            raise ValueError(
                "Payment amount must be positive",
            )

        currency = self.currency.strip().upper()

        if len(currency) != 3:
            raise ValueError(
                "Currency must be a three-letter code",
            )

        object.__setattr__(
            self,
            "currency",
            currency,
        )

        if self.payment_method is not None:
            normalized_method = self.payment_method.strip().casefold()

            object.__setattr__(
                self,
                "payment_method",
                normalized_method or None,
            )

        if self.recovery_attempt_count < 0:
            raise ValueError(
                "Recovery attempt count cannot be negative",
            )

        if self.active_payment_link_id is not None:
            normalized_link_id = self.active_payment_link_id.strip()

            object.__setattr__(
                self,
                "active_payment_link_id",
                normalized_link_id or None,
            )

        timestamp_fields = (
            (
                "Last customer contact",
                self.last_customer_contact_at,
            ),
            (
                "Late authorization detection",
                self.late_authorization_detected_at,
            ),
            (
                "Recovery timestamp",
                self.recovered_at,
            ),
            (
                "Uncertain failure hold end",
                self.uncertain_failure_until,
            ),
        )

        for field_name, timestamp in timestamp_fields:
            if timestamp is not None:
                _require_timezone_aware(
                    timestamp,
                    field_name=field_name,
                )

        if self.status is RecoveryCaseStatus.RECOVERED and self.recovered_at is None:
            raise ValueError(
                "Recovered case requires recovery timestamp",
            )


@dataclass(frozen=True, slots=True)
class RecoveryActionProposal:
    action_type: RecoveryActionType
    reason: str

    amount_minor: int | None = None
    currency: str | None = None
    channel: RecoveryChannel | None = None
    target_payment_method: str | None = None
    execute_after: datetime | None = None

    def __post_init__(self) -> None:
        reason = _normalize_required_text(
            self.reason,
            field_name="Proposal reason",
        )
        object.__setattr__(
            self,
            "reason",
            reason,
        )

        if self.amount_minor is not None and self.amount_minor <= 0:
            raise ValueError(
                "Proposed amount must be positive",
            )

        if self.currency is not None:
            currency = self.currency.strip().upper()

            if len(currency) != 3:
                raise ValueError(
                    "Currency must be a three-letter code",
                )

            object.__setattr__(
                self,
                "currency",
                currency,
            )

        if self.target_payment_method is not None:
            target_method = self.target_payment_method.strip().casefold()

            object.__setattr__(
                self,
                "target_payment_method",
                target_method or None,
            )

        if self.execute_after is not None:
            _require_timezone_aware(
                self.execute_after,
                field_name="Execution time",
            )

        if self.action_type in MONEY_REQUEST_ACTIONS and (
            self.amount_minor is None or self.currency is None
        ):
            raise ValueError(
                "A proposal that asks for money requires amount and currency",
            )

        if self.action_type in CUSTOMER_CONTACT_ACTIONS and self.channel is None:
            raise ValueError(
                "Customer-contact proposal requires a channel",
            )

        if self.action_type is RecoveryActionType.WAIT and self.execute_after is None:
            raise ValueError(
                "Wait proposal requires execution time",
            )


@dataclass(frozen=True, slots=True)
class RecoveryPolicyDecision:
    outcome: RecoveryPolicyOutcome
    guardrails: tuple[RecoveryGuardrail, ...]
    explanation: str
    evaluated_at: datetime

    def __post_init__(self) -> None:
        explanation = _normalize_required_text(
            self.explanation,
            field_name="Policy explanation",
        )
        object.__setattr__(
            self,
            "explanation",
            explanation,
        )

        _require_timezone_aware(
            self.evaluated_at,
            field_name="Policy evaluation time",
        )

        if self.outcome is RecoveryPolicyOutcome.ALLOW and self.guardrails:
            raise ValueError(
                "Allowed decision cannot contain guardrail violations",
            )

        if self.outcome is not RecoveryPolicyOutcome.ALLOW and not self.guardrails:
            raise ValueError(
                "Non-allowed decision requires guardrail evidence",
            )
