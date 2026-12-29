from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final

from app.domain.incidents import IncidentSeverity
from app.domain.payments import STOP_RECOVERY_STATES
from app.domain.recovery.models import (
    RecoveryActionProposal,
    RecoveryActionType,
    RecoveryCaseSnapshot,
    RecoveryCaseStatus,
    RecoveryChannel,
)
from app.domain.recovery.policy import DEFAULT_RECOVERY_POLICY

# So long may a charge of another agent stay without an answer of Razorpay.
CHARGE_WITHOUT_ANSWER: Final = timedelta(hours=24)


class RecoveryPlanDecision(StrEnum):
    RECOVER = "recover"
    WAIT = "wait"
    ESCALATE = "escalate"
    STOP = "stop"


@dataclass(frozen=True, slots=True)
class PaymentFailureEvidence:
    error_code: str | None
    error_source: str | None
    error_step: str | None
    error_reason: str | None
    failure_count: int
    first_failed_at: datetime
    last_failed_at: datetime

    def __post_init__(self) -> None:
        if self.failure_count < 1:
            raise ValueError("Failure evidence requires at least one failure")

        for field_name, timestamp in (
            ("First failure", self.first_failed_at),
            ("Last failure", self.last_failed_at),
        ):
            if timestamp.tzinfo is None or timestamp.utcoffset() is None:
                raise ValueError(f"{field_name} must be timezone-aware")

        if self.last_failed_at < self.first_failed_at:
            raise ValueError("Last failure cannot be earlier than first failure")

        for attribute in (
            "error_code",
            "error_source",
            "error_step",
            "error_reason",
        ):
            value = getattr(self, attribute)
            if value is not None:
                normalized = value.strip().casefold()
                object.__setattr__(self, attribute, normalized or None)


@dataclass(frozen=True, slots=True)
class RecoveryPlanningContext:
    case: RecoveryCaseSnapshot
    failure: PaymentFailureEvidence
    available_channels: tuple[RecoveryChannel, ...]
    alternate_payment_methods: tuple[str, ...]
    planned_at: datetime
    # The checked order of the shop that the customer can still pay, or None.
    original_order_id: str | None = None
    # Off in a setup where only the original order may be used. Then a person takes over.
    payment_link_allowed: bool = True

    def __post_init__(self) -> None:
        if self.planned_at.tzinfo is None or self.planned_at.utcoffset() is None:
            raise ValueError("Planning time must be timezone-aware")

        normalized_channels = tuple(dict.fromkeys(self.available_channels))
        object.__setattr__(self, "available_channels", normalized_channels)

        normalized_methods = tuple(
            dict.fromkeys(
                method.strip().casefold()
                for method in self.alternate_payment_methods
                if method.strip()
            ),
        )
        object.__setattr__(self, "alternate_payment_methods", normalized_methods)


@dataclass(frozen=True, slots=True)
class RecoveryPlannerPolicy:
    maximum_recovery_attempts: int = 3
    # This is the hard automation boundary, not the human-review threshold.
    # Amounts below this boundary may still be held by the approval service.
    automatic_amount_limit_minor: int = 5_000_000
    incident_recheck_delay: timedelta = timedelta(minutes=15)
    maximum_plan_actions: int = 3

    def __post_init__(self) -> None:
        if self.maximum_recovery_attempts < 1:
            raise ValueError("Maximum recovery attempts must be positive")
        if self.automatic_amount_limit_minor < 1:
            raise ValueError("Automatic amount limit must be positive")
        if self.incident_recheck_delay <= timedelta(0):
            raise ValueError("Incident recheck delay must be positive")
        if not 1 <= self.maximum_plan_actions <= 3:
            raise ValueError("Maximum plan actions must be between one and three")


@dataclass(frozen=True, slots=True)
class RecoveryPlan:
    decision: RecoveryPlanDecision
    reasoning_summary: str
    proposals: tuple[RecoveryActionProposal, ...]
    evidence_codes: tuple[str, ...]
    generated_at: datetime
    planner_version: str = "deterministic-v1"

    def __post_init__(self) -> None:
        reasoning_summary = self.reasoning_summary.strip()
        planner_version = self.planner_version.strip()

        if not reasoning_summary:
            raise ValueError("Recovery plan requires a reasoning summary")
        if not planner_version:
            raise ValueError("Recovery plan requires a planner version")
        if not self.proposals:
            raise ValueError("Recovery plan requires at least one proposal")
        if len(self.proposals) > 3:
            raise ValueError("Recovery plan cannot contain more than three proposals")
        if not self.evidence_codes:
            raise ValueError("Recovery plan requires evidence codes")
        if self.generated_at.tzinfo is None or self.generated_at.utcoffset() is None:
            raise ValueError("Plan generation time must be timezone-aware")

        object.__setattr__(self, "reasoning_summary", reasoning_summary)
        object.__setattr__(self, "planner_version", planner_version)
        object.__setattr__(
            self,
            "evidence_codes",
            tuple(dict.fromkeys(code.strip() for code in self.evidence_codes if code.strip())),
        )


DEFAULT_RECOVERY_PLANNER_POLICY: Final = RecoveryPlannerPolicy()

TERMINAL_CASE_STATUSES: Final = frozenset(
    {
        RecoveryCaseStatus.RECOVERED,
        RecoveryCaseStatus.EXHAUSTED,
        RecoveryCaseStatus.CANCELLED,
    },
)

CIRCUIT_BREAKER_SEVERITIES: Final = frozenset(
    {
        IncidentSeverity.HIGH,
        IncidentSeverity.CRITICAL,
    },
)


def build_recovery_evidence_codes(
    context: RecoveryPlanningContext,
) -> tuple[str, ...]:
    evidence = [
        f"payment_state:{context.case.payment_state.value}",
        f"failure_count:{context.failure.failure_count}",
        f"contact_consent:{str(context.case.customer_contact_allowed).lower()}",
    ]

    if context.failure.error_code is not None:
        evidence.append(f"error_code:{context.failure.error_code}")
    if context.failure.error_reason is not None:
        evidence.append(f"error_reason:{context.failure.error_reason}")
    if context.case.active_incident_severity is not None:
        evidence.append(f"incident:{context.case.active_incident_severity.value}")
    if context.case.active_payment_link_id is not None:
        evidence.append("active_payment_link:true")
    if context.original_order_id is not None:
        evidence.append("original_order:payable")

    return tuple(evidence)


def _bounded_plan(
    *,
    decision: RecoveryPlanDecision,
    reasoning_summary: str,
    proposals: tuple[RecoveryActionProposal, ...],
    context: RecoveryPlanningContext,
    policy: RecoveryPlannerPolicy,
) -> RecoveryPlan:
    return RecoveryPlan(
        decision=decision,
        reasoning_summary=reasoning_summary,
        proposals=proposals[: policy.maximum_plan_actions],
        evidence_codes=build_recovery_evidence_codes(context),
        generated_at=context.planned_at,
    )


def _escalation(
    context: RecoveryPlanningContext,
    policy: RecoveryPlannerPolicy,
    *,
    summary: str = "Automation boundary reached; require human review",
    reason: str = "Escalate because bounded automation limits were reached",
) -> RecoveryPlan:
    return _bounded_plan(
        decision=RecoveryPlanDecision.ESCALATE,
        reasoning_summary=summary,
        proposals=(
            RecoveryActionProposal(action_type=RecoveryActionType.ESCALATE_HUMAN, reason=reason),
        ),
        context=context,
        policy=policy,
    )


def _held_back(
    context: RecoveryPlanningContext, policy: RecoveryPlannerPolicy
) -> tuple[str, datetime] | None:
    """What the shop, the customer or another agent said that makes a step wrong for now."""
    case, now = context.case, context.planned_at
    if case.purchase_amount_changed:
        return "Wait because the shop reported another amount", now + timedelta(hours=6)
    if case.customer_named_a_day and (case.promise_until is None or now < case.promise_until):
        look = now + timedelta(hours=1)
        return (
            "Wait for the day that the customer named for paying",
            min(look, case.promise_until or look),
        )
    if case.another_agent_charge_open or (
        case.another_agent_until is not None and now < case.another_agent_until
    ):
        return (
            "Wait because another agent of the shop may be collecting",
            now + policy.incident_recheck_delay,
        )
    return None


def wait_is_over(before: RecoveryPlanningContext, now: RecoveryPlanningContext) -> bool:
    """The step was held back when the plan was made, and no longer when it is stored."""
    held, holds = (_held_back(facts, DEFAULT_RECOVERY_PLANNER_POLICY) for facts in (before, now))
    return held is not None and holds is None


def _nobody_answers_for_a_charge(context: RecoveryPlanningContext) -> bool:
    """Razorpay never answered about that charge. Nobody but a person would ever notice."""
    case = context.case
    return (
        case.another_agent_charge_open
        and case.another_agent_until is not None
        and context.planned_at >= case.another_agent_until + CHARGE_WITHOUT_ANSWER
    )


def build_deterministic_recovery_plan(
    context: RecoveryPlanningContext,
    *,
    policy: RecoveryPlannerPolicy = DEFAULT_RECOVERY_PLANNER_POLICY,
) -> RecoveryPlan:
    case = context.case

    if (
        case.status in TERMINAL_CASE_STATUSES
        or case.payment_state in STOP_RECOVERY_STATES
        or case.late_authorization_detected_at is not None
        or case.purchase_ended
    ):
        return _bounded_plan(
            decision=RecoveryPlanDecision.STOP,
            reasoning_summary=(
                "The shop ended this purchase; stop intervention"
                if case.purchase_ended
                else "Payment or recovery case is already terminal; stop intervention"
            ),
            proposals=(
                RecoveryActionProposal(
                    action_type=RecoveryActionType.STOP_RECOVERY,
                    reason=(
                        "Stop recovery because the shop ended this purchase"
                        if case.purchase_ended
                        else "Stop recovery because terminal payment evidence is present"
                    ),
                ),
            ),
            context=context,
            policy=policy,
        )

    if (
        case.status is RecoveryCaseStatus.ESCALATED
        or case.recovery_attempt_count >= policy.maximum_recovery_attempts
    ):
        return _escalation(context, policy)

    if case.dispute_reported:
        # Before every wait: none of them settles a dispute. Nothing new is sent. A Payment Link
        # that the customer has already stays payable.
        return _escalation(
            context,
            policy,
            summary="A payment of this purchase is disputed; require human review",
            reason="Escalate because a dispute is settled between people",
        )

    if case.active_incident_severity in CIRCUIT_BREAKER_SEVERITIES:
        return _bounded_plan(
            decision=RecoveryPlanDecision.WAIT,
            reasoning_summary="Payment rail is degraded; pause customer intervention",
            proposals=(
                RecoveryActionProposal(
                    action_type=RecoveryActionType.WAIT,
                    reason="Wait for the active payment incident to recover",
                    execute_after=context.planned_at + policy.incident_recheck_delay,
                ),
            ),
            context=context,
            policy=policy,
        )

    if case.uncertain_failure_until is not None and (
        context.planned_at < case.uncertain_failure_until
    ):
        return _bounded_plan(
            decision=RecoveryPlanDecision.WAIT,
            reasoning_summary="The failed payment may still succeed; wait before asking again",
            proposals=(
                RecoveryActionProposal(
                    action_type=RecoveryActionType.WAIT,
                    reason="Wait because it is not certain that the failed payment is over",
                    execute_after=case.failure_policy.next_check(
                        case.uncertain_failure_until,
                        now=context.planned_at,
                    ),
                ),
            ),
            context=context,
            policy=policy,
        )

    if case.outage_resume_at is not None and context.planned_at < case.outage_resume_at:
        return _bounded_plan(
            decision=RecoveryPlanDecision.WAIT,
            reasoning_summary="The outage is over; recovery starts again in steps",
            proposals=(
                RecoveryActionProposal(
                    action_type=RecoveryActionType.WAIT,
                    reason="Wait for the turn of this purchase after the outage",
                    execute_after=case.outage_resume_at,
                ),
            ),
            context=context,
            policy=policy,
        )

    if case.pay_address_live:
        return _bounded_plan(
            decision=RecoveryPlanDecision.WAIT,
            reasoning_summary="The customer still has an open address on the original order",
            proposals=(
                RecoveryActionProposal(
                    action_type=RecoveryActionType.WAIT,
                    reason="Wait until the open address is paid, closed or over",
                    execute_after=context.planned_at + policy.incident_recheck_delay,
                ),
            ),
            context=context,
            policy=policy,
        )

    new_order_active = (
        case.new_order_until is not None and context.planned_at < case.new_order_until
    )
    paused = (
        case.emergency_stops
        or case.purchase_join_pending
        or case.order_registration_open
        or new_order_active
    )
    held = _held_back(context, policy)
    if (held is not None or paused) and _nobody_answers_for_a_charge(context):
        return _escalation(context, policy)
    if held is not None:
        reason, look_again = held
        return _bounded_plan(
            decision=RecoveryPlanDecision.WAIT,
            reasoning_summary="Recovery is paused; check again later",
            proposals=(
                RecoveryActionProposal(
                    action_type=RecoveryActionType.WAIT, reason=reason, execute_after=look_again
                ),
            ),
            context=context,
            policy=policy,
        )
    if paused:
        return _bounded_plan(
            decision=RecoveryPlanDecision.WAIT,
            reasoning_summary="Recovery is paused; check again later",
            proposals=(
                RecoveryActionProposal(
                    action_type=RecoveryActionType.WAIT,
                    reason=(
                        "Wait because an operator stopped recovery"
                        if case.emergency_stops
                        else "Wait for another order of this purchase to be joined"
                        if case.purchase_join_pending
                        else "Wait until an order that the shop reported is checked"
                        if case.order_registration_open
                        else "Wait because the customer has just been given a new order"
                    ),
                    execute_after=context.planned_at + policy.incident_recheck_delay,
                ),
            ),
            context=context,
            policy=policy,
        )

    if (
        case.messages_by_another_agent > 0
        and case.customer_message_count >= DEFAULT_RECOVERY_POLICY.maximum_customer_messages
        and case.active_payment_link_id is None
    ):
        # A way to pay that nobody may announce helps nobody.
        return _bounded_plan(
            decision=RecoveryPlanDecision.STOP,
            reasoning_summary="Other agents of the shop used up the messages for this purchase",
            proposals=(
                RecoveryActionProposal(
                    action_type=RecoveryActionType.STOP_RECOVERY,
                    reason="Stop because the customer may get no further message",
                ),
            ),
            context=context,
            policy=policy,
        )

    # Asked last: while the case waits anyway, a person could not do anything with it yet, and
    # many payments settle by themselves in that time.
    if case.amount_minor > policy.automatic_amount_limit_minor:
        return _escalation(context, policy)

    preferred_channel = context.available_channels[0] if context.available_channels else None

    if case.active_payment_link_id is not None:
        if case.customer_contact_allowed and preferred_channel is not None:
            return _bounded_plan(
                decision=RecoveryPlanDecision.RECOVER,
                reasoning_summary="Reuse the existing payment link and send one bounded reminder",
                proposals=(
                    RecoveryActionProposal(
                        action_type=RecoveryActionType.SEND_RECOVERY_MESSAGE,
                        reason="Send the existing recovery link through an approved channel",
                        channel=preferred_channel,
                    ),
                ),
                context=context,
                policy=policy,
            )

        return _bounded_plan(
            decision=RecoveryPlanDecision.WAIT,
            reasoning_summary="A payment link exists but no approved contact channel is available",
            proposals=(
                RecoveryActionProposal(
                    action_type=RecoveryActionType.WAIT,
                    reason="Wait for an approved customer recovery channel",
                    execute_after=context.planned_at + policy.incident_recheck_delay,
                ),
            ),
            context=context,
            policy=policy,
        )

    if context.original_order_id is not None:
        # One order, one payment: nothing new to pay on, and no message of ours. The shop writes.
        return _bounded_plan(
            decision=RecoveryPlanDecision.RECOVER,
            reasoning_summary="The original order can still be paid; let the customer finish it",
            proposals=(
                RecoveryActionProposal(
                    action_type=RecoveryActionType.RESUME_ORIGINAL_ORDER,
                    reason="Offer one address on the original order for the original amount",
                    amount_minor=case.amount_minor,
                    currency=case.currency,
                ),
            ),
            context=context,
            policy=policy,
        )

    if not context.payment_link_allowed:
        return _escalation(context, policy)

    proposals: list[RecoveryActionProposal] = [
        RecoveryActionProposal(
            action_type=RecoveryActionType.CREATE_PAYMENT_LINK,
            reason="Create one idempotent payment link for the original amount",
            amount_minor=case.amount_minor,
            currency=case.currency,
        ),
    ]

    alternate_method = next(
        (method for method in context.alternate_payment_methods if method != case.payment_method),
        None,
    )

    if (
        case.customer_contact_allowed
        and preferred_channel is not None
        and alternate_method is not None
    ):
        proposals.append(
            RecoveryActionProposal(
                action_type=RecoveryActionType.OFFER_ALTERNATE_METHOD,
                reason="Offer one alternate payment method after the original failure",
                channel=preferred_channel,
                target_payment_method=alternate_method,
            ),
        )

    if case.customer_contact_allowed and preferred_channel is not None:
        proposals.append(
            RecoveryActionProposal(
                action_type=RecoveryActionType.SEND_RECOVERY_MESSAGE,
                reason="Send one recovery message through an approved channel",
                channel=preferred_channel,
            ),
        )

    return _bounded_plan(
        decision=RecoveryPlanDecision.RECOVER,
        reasoning_summary="Payment remains failed and is eligible for bounded recovery",
        proposals=tuple(proposals),
        context=context,
        policy=policy,
    )
