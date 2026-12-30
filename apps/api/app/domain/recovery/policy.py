from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

from app.domain.incidents import IncidentSeverity
from app.domain.payments import STOP_RECOVERY_STATES
from app.domain.recovery.models import (
    CONTACT_RULE_ACTIONS,
    MONEY_REQUEST_ACTIONS,
    RecoveryActionProposal,
    RecoveryActionType,
    RecoveryCaseSnapshot,
    RecoveryCaseStatus,
    RecoveryGuardrail,
    RecoveryPolicyDecision,
    RecoveryPolicyOutcome,
)

TERMINAL_CASE_STATUSES: Final = frozenset(
    {
        RecoveryCaseStatus.RECOVERED,
        RecoveryCaseStatus.EXHAUSTED,
        RecoveryCaseStatus.CANCELLED,
    },
)

AUTOMATED_INTERVENTION_ACTIONS: Final = frozenset(
    {
        RecoveryActionType.CREATE_PAYMENT_LINK,
        RecoveryActionType.RESUME_ORIGINAL_ORDER,
        RecoveryActionType.SEND_RECOVERY_MESSAGE,
        RecoveryActionType.OFFER_ALTERNATE_METHOD,
    },
)

# A link that is ready is not sent either while another way to pay for the purchase is open.
ONE_WAY_TO_PAY_ACTIONS: Final = MONEY_REQUEST_ACTIONS | {RecoveryActionType.SEND_RECOVERY_MESSAGE}


@dataclass(frozen=True, slots=True)
class RecoveryPolicy:
    maximum_recovery_attempts: int = 3
    customer_quiet_period: timedelta = timedelta(hours=4)
    # One first message and at most one reminder for a whole purchase.
    maximum_customer_messages: int = 2
    # Hard execution boundary. The lower, independently configured approval
    # threshold pauses an otherwise allowed action for operator review.
    automatic_amount_limit_minor: int = 5_000_000
    circuit_breaker_severities: tuple[IncidentSeverity, ...] = (
        IncidentSeverity.HIGH,
        IncidentSeverity.CRITICAL,
    )

    def __post_init__(self) -> None:
        if self.maximum_recovery_attempts < 1:
            raise ValueError(
                "Maximum recovery attempts must be positive",
            )

        if self.customer_quiet_period < timedelta(0):
            raise ValueError(
                "Customer quiet period cannot be negative",
            )

        if self.maximum_customer_messages < 1:
            raise ValueError("Maximum customer messages must be positive")

        if self.automatic_amount_limit_minor < 1:
            raise ValueError(
                "Automatic amount limit must be positive",
            )

        if not self.circuit_breaker_severities:
            raise ValueError(
                "Circuit breaker must include at least one severity",
            )


DEFAULT_RECOVERY_POLICY: Final = RecoveryPolicy()


@dataclass(frozen=True, slots=True)
class RecoveryPolicyCheck:
    """One display-safe, immutable evaluation performed by policy.

    Guardrail codes only describe failures.  This record also preserves the
    checks that passed or did not apply, so an Allow decision is explainable.
    """

    code: str
    label: str
    actual_value: str
    rule: str
    result: str

    def __post_init__(self) -> None:
        if self.result not in {
            "passed",
            "failed",
            "not_applicable",
            "requires_review",
        }:
            raise ValueError("Policy check result is invalid")

    def as_dict(self) -> dict[str, str]:
        return {
            "code": self.code,
            "label": self.label,
            "actual_value": self.actual_value,
            "rule": self.rule,
            "result": self.result,
        }


def _require_timezone_aware(
    value: datetime,
    *,
    field_name: str,
) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(
            f"{field_name} must be timezone-aware",
        )


def _ordered_unique_guardrails(
    guardrails: Sequence[RecoveryGuardrail],
) -> tuple[RecoveryGuardrail, ...]:
    return tuple(dict.fromkeys(guardrails))


def _build_decision(
    *,
    outcome: RecoveryPolicyOutcome,
    guardrails: Sequence[RecoveryGuardrail],
    evaluated_at: datetime,
) -> RecoveryPolicyDecision:
    ordered_guardrails = _ordered_unique_guardrails(
        guardrails,
    )

    if outcome is RecoveryPolicyOutcome.ALLOW:
        explanation = "All deterministic recovery guardrails passed"
    else:
        outcome_labels = {
            RecoveryPolicyOutcome.BLOCK: "Blocked",
            RecoveryPolicyOutcome.ESCALATE: "Escalated",
            RecoveryPolicyOutcome.STOP: "Stopped",
        }

        guardrail_codes = ", ".join(guardrail.value for guardrail in ordered_guardrails)

        explanation = f"{outcome_labels[outcome]} by deterministic guardrails: {guardrail_codes}"

    return RecoveryPolicyDecision(
        outcome=outcome,
        guardrails=ordered_guardrails,
        explanation=explanation,
        evaluated_at=evaluated_at,
    )


def _named_day_holds(case: RecoveryCaseSnapshot, at: datetime) -> bool:
    return case.customer_named_a_day and (case.promise_until is None or at < case.promise_until)


def _another_agent_collects(case: RecoveryCaseSnapshot, at: datetime) -> bool:
    return case.another_agent_charge_open or (
        case.another_agent_until is not None and at < case.another_agent_until
    )


def evaluate_recovery_proposal(
    case: RecoveryCaseSnapshot,
    proposal: RecoveryActionProposal,
    *,
    evaluated_at: datetime,
    policy: RecoveryPolicy = DEFAULT_RECOVERY_POLICY,
) -> RecoveryPolicyDecision:
    """Evaluate an agent proposal without trusting the agent itself."""

    _require_timezone_aware(
        evaluated_at,
        field_name="Policy evaluation time",
    )

    stop_guardrails: list[RecoveryGuardrail] = []

    if case.status in TERMINAL_CASE_STATUSES:
        stop_guardrails.append(
            RecoveryGuardrail.CASE_TERMINAL,
        )

    if case.payment_state in STOP_RECOVERY_STATES:
        stop_guardrails.append(
            RecoveryGuardrail.PAYMENT_ALREADY_COMPLETED,
        )

    if case.purchase_paid:
        stop_guardrails.append(
            RecoveryGuardrail.PURCHASE_ALREADY_PAID,
        )

    if case.late_authorization_detected_at is not None:
        stop_guardrails.append(
            RecoveryGuardrail.LATE_AUTHORIZATION_DETECTED,
        )

    if case.purchase_ended:
        stop_guardrails.append(RecoveryGuardrail.PURCHASE_ENDED)

    if stop_guardrails:
        return _build_decision(
            outcome=RecoveryPolicyOutcome.STOP,
            guardrails=stop_guardrails,
            evaluated_at=evaluated_at,
        )

    if proposal.action_type is RecoveryActionType.STOP_RECOVERY:
        return _build_decision(
            outcome=RecoveryPolicyOutcome.STOP,
            guardrails=(RecoveryGuardrail.AGENT_REQUESTED_STOP,),
            evaluated_at=evaluated_at,
        )

    if case.status is RecoveryCaseStatus.ESCALATED:
        return _build_decision(
            outcome=RecoveryPolicyOutcome.ESCALATE,
            guardrails=(RecoveryGuardrail.CASE_ALREADY_ESCALATED,),
            evaluated_at=evaluated_at,
        )

    if proposal.action_type is RecoveryActionType.ESCALATE_HUMAN:
        return _build_decision(
            outcome=RecoveryPolicyOutcome.ESCALATE,
            guardrails=(RecoveryGuardrail.AGENT_REQUESTED_ESCALATION,),
            evaluated_at=evaluated_at,
        )

    if case.dispute_reported and proposal.action_type in AUTOMATED_INTERVENTION_ACTIONS:
        # A dispute is settled between people. An automatic link or message could harm it.
        return _build_decision(
            outcome=RecoveryPolicyOutcome.ESCALATE,
            guardrails=(RecoveryGuardrail.DISPUTE_REPORTED,),
            evaluated_at=evaluated_at,
        )

    if case.recovery_attempt_count >= policy.maximum_recovery_attempts:
        return _build_decision(
            outcome=RecoveryPolicyOutcome.STOP,
            guardrails=(RecoveryGuardrail.MAX_ATTEMPTS_REACHED,),
            evaluated_at=evaluated_at,
        )

    block_guardrails: list[RecoveryGuardrail] = []
    escalate_guardrails: list[RecoveryGuardrail] = []

    if (
        proposal.action_type in AUTOMATED_INTERVENTION_ACTIONS
        and case.active_incident_severity in policy.circuit_breaker_severities
    ):
        block_guardrails.append(
            RecoveryGuardrail.INCIDENT_CIRCUIT_BREAKER,
        )

    if (
        proposal.action_type in AUTOMATED_INTERVENTION_ACTIONS
        and not block_guardrails
        and case.outage_resume_at is not None
        and evaluated_at < case.outage_resume_at
    ):
        block_guardrails.append(RecoveryGuardrail.OUTAGE_RESUMING)

    if proposal.action_type in AUTOMATED_INTERVENTION_ACTIONS:
        block_guardrails.extend(
            {
                "global": RecoveryGuardrail.EMERGENCY_STOP_GLOBAL,
                "account": RecoveryGuardrail.EMERGENCY_STOP_ACCOUNT,
            }[scope]
            for scope in case.emergency_stops
        )
        if case.purchase_join_pending:
            block_guardrails.append(RecoveryGuardrail.PURCHASE_JOIN_PENDING)
        if case.customer_message_open:
            block_guardrails.append(RecoveryGuardrail.CUSTOMER_MESSAGE_OPEN)
        if case.payment_evidence_conflict:
            block_guardrails.append(RecoveryGuardrail.PAYMENT_EVIDENCE_CONFLICT)
        if case.order_registration_open:
            block_guardrails.append(RecoveryGuardrail.ORDER_REGISTRATION_OPEN)
        if case.new_order_until is not None and evaluated_at < case.new_order_until:
            block_guardrails.append(RecoveryGuardrail.NEW_ORDER_STARTED)
        if case.uncertain_failure_until is not None and (
            evaluated_at < case.uncertain_failure_until
        ):
            block_guardrails.append(RecoveryGuardrail.UNCERTAIN_FAILURE_HOLD)
        if case.purchase_amount_changed:
            block_guardrails.append(RecoveryGuardrail.PURCHASE_AMOUNT_CHANGED)
        if _named_day_holds(case, evaluated_at):
            block_guardrails.append(RecoveryGuardrail.CUSTOMER_NAMED_A_DAY)
        if _another_agent_collects(case, evaluated_at):
            block_guardrails.append(RecoveryGuardrail.ANOTHER_AGENT_COLLECTS)

    if proposal.action_type in ONE_WAY_TO_PAY_ACTIONS and case.pay_address_live:
        block_guardrails.append(RecoveryGuardrail.PAY_ADDRESS_LIVE)

    if proposal.action_type in MONEY_REQUEST_ACTIONS:
        if case.customer_asked_to_stop:
            # The link was planned before the stop. Nobody could send it any more.
            block_guardrails.append(RecoveryGuardrail.CUSTOMER_ASKED_TO_STOP)

        if case.active_payment_link_id is not None:
            block_guardrails.append(
                RecoveryGuardrail.DUPLICATE_PAYMENT_LINK,
            )

        if proposal.amount_minor != case.amount_minor:
            block_guardrails.append(
                RecoveryGuardrail.AMOUNT_MISMATCH,
            )

        if proposal.currency != case.currency:
            block_guardrails.append(
                RecoveryGuardrail.CURRENCY_MISMATCH,
            )

        if (
            proposal.amount_minor is not None
            and proposal.amount_minor > policy.automatic_amount_limit_minor
        ):
            escalate_guardrails.append(
                RecoveryGuardrail.AUTOMATIC_AMOUNT_LIMIT,
            )

    if proposal.action_type in CONTACT_RULE_ACTIONS:
        if not case.customer_contact_allowed:
            block_guardrails.append(
                RecoveryGuardrail.CONTACT_CONSENT_MISSING,
            )

        if case.customer_message_count >= policy.maximum_customer_messages:
            block_guardrails.append(RecoveryGuardrail.CONTACT_LIMIT_REACHED)

        if (
            case.last_customer_contact_at is not None
            and evaluated_at < case.last_customer_contact_at + policy.customer_quiet_period
        ):
            block_guardrails.append(
                RecoveryGuardrail.QUIET_PERIOD_ACTIVE,
            )

    if block_guardrails:
        return _build_decision(
            outcome=RecoveryPolicyOutcome.BLOCK,
            guardrails=(
                *block_guardrails,
                *escalate_guardrails,
            ),
            evaluated_at=evaluated_at,
        )

    if escalate_guardrails:
        return _build_decision(
            outcome=RecoveryPolicyOutcome.ESCALATE,
            guardrails=escalate_guardrails,
            evaluated_at=evaluated_at,
        )

    return _build_decision(
        outcome=RecoveryPolicyOutcome.ALLOW,
        guardrails=(),
        evaluated_at=evaluated_at,
    )


def build_recovery_policy_checks(
    case: RecoveryCaseSnapshot,
    proposal: RecoveryActionProposal,
    *,
    evaluated_at: datetime,
    policy: RecoveryPolicy = DEFAULT_RECOVERY_POLICY,
) -> tuple[RecoveryPolicyCheck, ...]:
    """Describe every deterministic check evaluated for one proposal.

    This is deliberately derived from the same input snapshot as
    :func:`evaluate_recovery_proposal`; it is not a UI-side reconstruction.
    """

    _require_timezone_aware(
        evaluated_at,
        field_name="Policy evaluation time",
    )

    checks: list[RecoveryPolicyCheck] = []

    def append(
        code: str,
        label: str,
        actual_value: str,
        rule: str,
        passed: bool,
    ) -> None:
        checks.append(
            RecoveryPolicyCheck(
                code=code,
                label=label,
                actual_value=actual_value,
                rule=rule,
                result="passed" if passed else "failed",
            ),
        )

    def not_applicable(code: str, label: str, rule: str) -> None:
        checks.append(
            RecoveryPolicyCheck(
                code=code,
                label=label,
                actual_value="Not applicable to this action",
                rule=rule,
                result="not_applicable",
            ),
        )

    def one_way_to_pay() -> None:
        append(
            "no_live_pay_address",
            "No other open way to pay",
            "One is still open" if case.pay_address_live else "None open",
            "The customer never gets two ways to pay for one purchase at the same time",
            not case.pay_address_live,
        )

    append(
        "case_not_terminal",
        "Case remains recoverable",
        case.status.value,
        "Terminal or cancelled cases stop recovery",
        case.status not in TERMINAL_CASE_STATUSES,
    )
    append(
        "payment_not_completed",
        "Original payment is not completed",
        case.payment_state.value,
        "Completed payment evidence stops recovery",
        case.payment_state not in STOP_RECOVERY_STATES,
    )
    append(
        "purchase_not_paid",
        "Purchase is not already paid",
        "Already paid" if case.purchase_paid else "No successful payment recorded",
        "A successful payment on any attempt for the purchase stops recovery",
        not case.purchase_paid,
    )
    append(
        "purchase_not_ended",
        "The shop did not end the purchase",
        "Cancelled or expired" if case.purchase_ended else "No end reported",
        "Nobody is asked for the money of a purchase that the shop has ended",
        not case.purchase_ended,
    )
    append(
        "late_authorization_absent",
        "No late authorization detected",
        "Not detected" if case.late_authorization_detected_at is None else "Detected",
        "Late authorization stops unsafe recovery",
        case.late_authorization_detected_at is None,
    )
    append(
        "attempt_limit",
        "Recovery attempt limit",
        f"{case.recovery_attempt_count} of {policy.maximum_recovery_attempts}",
        f"Maximum {policy.maximum_recovery_attempts} recovery attempts",
        case.recovery_attempt_count < policy.maximum_recovery_attempts,
    )

    if proposal.action_type in AUTOMATED_INTERVENTION_ACTIONS:
        incident = case.active_incident_severity
        append(
            "incident_circuit_breaker",
            "Payment-rail incident circuit breaker",
            "No active incident" if incident is None else incident.value,
            "High or critical rail incidents block automated recovery",
            incident not in policy.circuit_breaker_severities,
        )
        resume = case.outage_resume_at
        append(
            "outage_resumption_turn",
            "Turn after an outage",
            (
                "Not waiting for a turn"
                if resume is None or incident in policy.circuit_breaker_severities
                else (
                    f"Turn at {resume.isoformat()}"
                    if evaluated_at < resume
                    else f"Turn came {resume.isoformat()}"
                )
            ),
            "After an outage recovery starts again in steps, not everywhere at once",
            resume is None
            or evaluated_at >= resume
            or incident in policy.circuit_breaker_severities,
        )
        append(
            "emergency_stop_clear",
            "Emergency stop",
            ", ".join(case.emergency_stops) or "None active",
            "An operator's global or account stop blocks links and messages",
            not case.emergency_stops,
        )
        append(
            "purchase_orders_joined",
            "Orders for the purchase are joined",
            "Another order is being joined" if case.purchase_join_pending else "Complete",
            "Every order with the same shop purchase number must be joined first",
            not case.purchase_join_pending,
        )
        hold = case.uncertain_failure_until
        append(
            "uncertain_failure_hold",
            "Hold after an uncertain failure",
            (
                "No uncertain failure"
                if hold is None
                else (
                    f"Active until {hold.isoformat()}"
                    if evaluated_at < hold
                    else f"Ended {hold.isoformat()}"
                )
            ),
            "A payment that may still succeed late is waited for before asking again",
            hold is None or evaluated_at >= hold,
        )
        append(
            "no_dispute_reported",
            "No dispute on the purchase",
            "Reported by Razorpay" if case.dispute_reported else "None reported",
            "A disputed purchase is handled by a person, never automatically",
            not case.dispute_reported,
        )
        append(
            "no_open_customer_message",
            "No customer message waiting for a person",
            "One is waiting" if case.customer_message_open else "None waiting",
            "A customer who says something important is read before being asked to pay again",
            not case.customer_message_open,
        )
        append(
            "reported_orders_checked",
            "Every order the shop reported is checked",
            "One is still open" if case.order_registration_open else "None open",
            "A reported order may already be paid, so Razorpay is asked about it first",
            not case.order_registration_open,
        )
        append(
            "payment_sources_agree",
            "Sources about every payment agree",
            "They disagree" if case.payment_evidence_conflict else "No conflict recorded",
            "Nobody is asked to pay while a source says that a payment may have succeeded",
            not case.payment_evidence_conflict,
        )
        new_order = case.new_order_until
        append(
            "no_new_order_started",
            "No new order started a moment ago",
            (
                "None"
                if new_order is None
                else (
                    f"Active until {new_order.isoformat()}"
                    if evaluated_at < new_order
                    else f"Ended {new_order.isoformat()}"
                )
            ),
            "A customer who has just been given a new order is left to pay in peace",
            new_order is None or evaluated_at >= new_order,
        )
        append(
            "purchase_amount_current",
            "The amount is the one the shop named last",
            "Changed or unclear" if case.purchase_amount_changed else "No other amount reported",
            "Nobody is asked for an amount that the shop has changed",
            not case.purchase_amount_changed,
        )
        named_day = _named_day_holds(case, evaluated_at)
        append(
            "no_day_named_by_customer",
            "No day that the customer named for paying",
            (
                "None"
                if not named_day
                else "Until it is settled"
                if case.promise_until is None
                else f"Until {case.promise_until.isoformat()}"
            ),
            "A customer who named a day is not asked again before it",
            not named_day,
        )
        outside = _another_agent_collects(case, evaluated_at)
        append(
            "no_other_agent_collects",
            "No other agent of the shop is collecting",
            "One may be collecting" if outside else "None",
            "An agent that was told it may collect counts as collecting until that is checked",
            not outside,
        )
    else:
        for code, label in (
            ("outage_resumption_turn", "Turn after an outage"),
            ("emergency_stop_clear", "Emergency stop"),
            ("purchase_orders_joined", "Orders for the purchase are joined"),
            ("uncertain_failure_hold", "Hold after an uncertain failure"),
            ("no_dispute_reported", "No dispute on the purchase"),
            ("no_open_customer_message", "No customer message waiting for a person"),
            ("reported_orders_checked", "Every order the shop reported is checked"),
            ("payment_sources_agree", "Sources about every payment agree"),
            ("no_new_order_started", "No new order started a moment ago"),
            ("purchase_amount_current", "The amount is the one the shop named last"),
            ("no_day_named_by_customer", "No day that the customer named for paying"),
            ("no_other_agent_collects", "No other agent of the shop is collecting"),
        ):
            not_applicable(
                code,
                label,
                "Applies to automated provider or customer interventions",
            )
        not_applicable(
            "incident_circuit_breaker",
            "Payment-rail incident circuit breaker",
            "Applies to automated provider or customer interventions",
        )

    if proposal.action_type in MONEY_REQUEST_ACTIONS:
        append(
            "customer_did_not_stop",
            "Customer did not ask us to stop",
            "Asked to stop" if case.customer_asked_to_stop else "No stop recorded",
            "A customer who asked us to stop is not asked for money again",
            not case.customer_asked_to_stop,
        )
        append(
            "no_duplicate_payment_link",
            "No existing payment link",
            "No active link" if case.active_payment_link_id is None else "Active link exists",
            "Only one active recovery payment link is permitted",
            case.active_payment_link_id is None,
        )
        one_way_to_pay()
        append(
            "amount_matches_original",
            "Recovery amount matches original payment",
            f"Proposed {proposal.amount_minor}; original {case.amount_minor}",
            "The amount must exactly match the original payment",
            proposal.amount_minor == case.amount_minor,
        )
        append(
            "currency_matches_original",
            "Recovery currency matches original payment",
            f"Proposed {proposal.currency}; original {case.currency}",
            "The currency must exactly match the original payment",
            proposal.currency == case.currency,
        )
        append(
            "automatic_amount_limit",
            "Automatic amount boundary",
            f"{proposal.amount_minor} minor units; limit {policy.automatic_amount_limit_minor}",
            "Amounts above the hard automatic limit require escalation",
            proposal.amount_minor is not None
            and proposal.amount_minor <= policy.automatic_amount_limit_minor,
        )
    else:
        not_applicable(
            "customer_did_not_stop",
            "Customer did not ask us to stop",
            "Applies only when asking for the money",
        )
        not_applicable(
            "no_duplicate_payment_link",
            "No existing payment link",
            "Applies only when asking for the money",
        )
        if proposal.action_type in ONE_WAY_TO_PAY_ACTIONS:
            one_way_to_pay()
        else:
            not_applicable(
                "no_live_pay_address",
                "No other open way to pay",
                "Applies only when asking for the money",
            )
        not_applicable(
            "amount_matches_original",
            "Recovery amount matches original payment",
            "Applies only when asking for the money",
        )
        not_applicable(
            "currency_matches_original",
            "Recovery currency matches original payment",
            "Applies only when asking for the money",
        )
        not_applicable(
            "automatic_amount_limit",
            "Automatic amount boundary",
            "Applies only when asking for the money",
        )

    if proposal.action_type in CONTACT_RULE_ACTIONS:
        append(
            "customer_contact_consent",
            "Customer contact consent",
            "Granted" if case.customer_contact_allowed else "Not granted",
            "Customer-contact actions require recorded consent",
            case.customer_contact_allowed,
        )
        append(
            "customer_message_limit",
            "Messages for this purchase",
            f"{case.customer_message_count} of {policy.maximum_customer_messages}",
            "One first message and at most one reminder for a purchase",
            case.customer_message_count < policy.maximum_customer_messages,
        )
        quiet_until = (
            case.last_customer_contact_at + policy.customer_quiet_period
            if case.last_customer_contact_at is not None
            else None
        )
        append(
            "customer_quiet_period",
            "Customer contact quiet period",
            (
                "No previous customer contact"
                if quiet_until is None
                else (
                    f"Active until {quiet_until.isoformat()}"
                    if evaluated_at < quiet_until
                    else "Elapsed"
                )
            ),
            "Wait four hours after the most recent customer contact",
            quiet_until is None or evaluated_at >= quiet_until,
        )
    else:
        not_applicable(
            "customer_contact_consent",
            "Customer contact consent",
            "This action does not contact the customer",
        )
        not_applicable(
            "customer_message_limit",
            "Messages for this purchase",
            "This action does not contact the customer",
        )
        not_applicable(
            "customer_quiet_period",
            "Customer contact quiet period",
            "This action does not contact the customer",
        )

    return tuple(checks)
