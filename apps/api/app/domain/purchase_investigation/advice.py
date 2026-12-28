"""Which next steps fit the facts, decided by rules.

The same function serves two purposes. It writes the rules' own advice, with or without a model,
and it checks what a model suggests. Neither result can start, allow or release anything: the
existing policy, approval and execution paths do not read it.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from app.domain.investigation import NextStep, ProposedStep
from app.domain.purchase_investigation.facts import PaymentStatus, PurchaseFacts
from app.domain.purchase_investigation.gaps import EvidenceGap, GapKind

CLOSED_CASES: Final = frozenset({"recovered", "exhausted", "cancelled"})
CONTACT_STOPPERS: Final = frozenset(
    {
        "contact_consent_missing",
        "contact_limit_reached",
        "customer_asked_to_stop",
        "customer_message_open",
        "dispute_reported",
        "new_order_started",
        "order_registration_open",
        "payment_already_completed",
        "purchase_already_paid",
        "purchase_ended",
        "purchase_amount_changed",
        "customer_named_a_day",
        "another_agent_collects",
        "late_authorization_detected",
        "quiet_period_active",
        "uncertain_failure_hold",
        "emergency_stop_global",
        "emergency_stop_account",
        "case_terminal",
    },
)
PERSON_GUARDRAILS: Final = frozenset(
    {"case_already_escalated", "customer_message_open", "dispute_reported"}
)


class StepRefusal(StrEnum):
    NO_EVIDENCE = "no_evidence_cited"
    UNKNOWN_EVIDENCE = "evidence_not_read_in_this_investigation"
    OTHER_EVIDENCE = "evidence_does_not_support_this_step"
    NOT_A_RECOVERY_ACTION = "not_a_known_recovery_action"
    CONCLUSION_REFUSED = "conclusion_was_refused"


@dataclass(frozen=True, slots=True)
class StepAssessment:
    """Whether one step fits the facts, and why or why not."""

    step: NextStep
    fits: bool
    reasons: tuple[str, ...]
    evidence_ids: tuple[str, ...] = ()
    # Only for a recovery action: the one the existing policy allows.
    recovery_action: str | None = None


@dataclass(frozen=True, slots=True)
class ReviewedStep:
    proposed: ProposedStep
    refusals: tuple[str, ...]

    @property
    def accepted(self) -> bool:
        return not self.refusals


def _gap_reasons(gaps: Sequence[EvidenceGap], *kinds: GapKind) -> tuple[list[str], list[str]]:
    chosen = [gap for gap in gaps if gap.kind in kinds]
    return (
        [gap.key for gap in chosen],
        list(dict.fromkeys(item for gap in chosen for item in sorted(gap.wanted))),
    )


def _recovery_action(facts: PurchaseFacts) -> StepAssessment:
    """Only an action that the existing policy allows right now, and only without a doubt."""
    step = NextStep.SUGGEST_RECOVERY_ACTION
    evidence = tuple(payment.evidence_id for payment in facts.payments)
    doubts = [
        f"payment_not_settled:{payment.payment_id}"
        for payment in facts.open_payments
        if payment.status is not PaymentStatus.FAILED
    ]
    if facts.money_kept:
        doubts.append("a_payment_already_succeeded")
    refused: list[str] = []
    for action, answer in (facts.policy or {}).items():
        if answer.outcome == "allow" and not doubts:
            return StepAssessment(step, True, ("policy_allows",), evidence, action)
        refused += [f"{action}:{reason}" for reason in answer.guardrails]
    return StepAssessment(
        step, False, tuple(dict.fromkeys([*doubts, *refused])) or ("no_policy_answer",)
    )


def assess_steps(
    facts: PurchaseFacts, gaps: Sequence[EvidenceGap]
) -> Mapping[NextStep, StepAssessment]:
    """Every possible step with the reason why it fits or does not. In order of urgency."""
    guardrails = {item for answer in (facts.policy or {}).values() for item in answer.guardrails}
    payments = [payment.evidence_id for payment in facts.payments]

    def assess(
        step: NextStep, found: tuple[list[str], list[str]], otherwise: str
    ) -> StepAssessment:
        reasons, evidence = found
        return StepAssessment(
            step, bool(reasons), tuple(reasons) or (otherwise,), tuple(evidence) if reasons else ()
        )

    unread = _gap_reasons(
        gaps,
        GapKind.CONFLICTING_EVIDENCE,
        GapKind.CAPTURE_UNCERTAIN,
        GapKind.PAYMENT_UNDECIDED,
        GapKind.ORDER_NOT_VERIFIED,
        GapKind.ORDER_PAYMENTS_NOT_CHECKED,
        GapKind.PROVIDER_UNAVAILABLE,
        GapKind.EVIDENCE_MISSING,
        GapKind.EVIDENCE_STALE,
    )
    pending = _gap_reasons(gaps, GapKind.CAPTURE_UNCERTAIN, GapKind.PAYMENT_UNDECIDED)
    # Outages of one payment or order, and outages of a payment method.
    outage = _gap_reasons(gaps, GapKind.PROVIDER_UNAVAILABLE, GapKind.PROVIDER_INCIDENT)
    person = _gap_reasons(
        gaps,
        GapKind.POSSIBLE_DOUBLE_PAYMENT,
        GapKind.CONFLICTING_EVIDENCE,
        GapKind.CUSTOMER_CLAIM_UNSUPPORTED,
        GapKind.APPROVAL_OUTDATED,
    )
    for order in facts.orders:
        if order.needs_person:
            person[0].append(f"order_needs_person:{order.order_id}")
            person[1].append(order.evidence_id)
    for reason in sorted(guardrails & PERSON_GUARDRAILS):
        person[0].append(reason)
        person[1].extend(payments)
    paid = [payment.evidence_id for payment in facts.money_kept]
    stoppers = sorted(guardrails & CONTACT_STOPPERS)
    if paid and "purchase_already_paid" not in stoppers:
        stoppers.append("a_payment_already_succeeded")
    contact_evidence = [
        *payments,
        *(order.evidence_id for order in facts.open_orders),
        *(statement.evidence_id for statement in facts.statements),
        facts.view_id("get_customer_statements"),
    ]
    # Doing nothing is a decision too. It needs a closed case or a payment, and nothing open.
    finished = ["case_is_closed"] if facts.case_status in CLOSED_CASES else []
    if paid:
        finished.append("a_payment_already_succeeded")
    nothing = (
        ([], [])
        if gaps and any(gap.kind is not GapKind.LATE_AUTHORIZATION for gap in gaps)
        else (finished, paid or payments)
    )

    assessed = [
        assess(
            NextStep.INVESTIGATE_DOUBLE_PAYMENT,
            _gap_reasons(gaps, GapKind.POSSIBLE_DOUBLE_PAYMENT),
            "no_second_successful_payment_is_known",
        ),
        assess(NextStep.PAUSE_DURING_OUTAGE, outage, "no_outage_is_on_record"),
        assess(NextStep.REQUEST_HUMAN_REVIEW, person, "nothing_needs_a_person"),
        assess(NextStep.CONTINUE_RECONCILIATION, unread, "every_known_payment_is_settled"),
        assess(NextStep.WAIT_FOR_PAYMENT_EVIDENCE, pending, "no_payment_is_pending"),
        assess(
            NextStep.SUPPRESS_CONTACT,
            (stoppers, contact_evidence),
            "no_rule_forbids_contact",
        ),
        _recovery_action(facts),
        assess(
            NextStep.NO_ACTION,
            nothing,
            "questions_are_still_open" if gaps else "the_purchase_is_not_paid_and_the_case_is_open",
        ),
    ]
    return {item.step: item for item in assessed}


def review_step(
    proposed: ProposedStep,
    assessed: Mapping[NextStep, StepAssessment],
    *,
    shown: Collection[str],
) -> ReviewedStep:
    """A suggestion counts only if the rules agree that it fits and it cites why."""
    assessment = assessed[proposed.step]
    refusals: list[str] = []
    if not assessment.fits:
        refusals += assessment.reasons
    if proposed.step is NextStep.SUGGEST_RECOVERY_ACTION:
        if proposed.recovery_action is None or (
            assessment.fits and proposed.recovery_action != assessment.recovery_action
        ):
            refusals.append(StepRefusal.NOT_A_RECOVERY_ACTION.value)
    elif proposed.recovery_action is not None:
        refusals.append(StepRefusal.NOT_A_RECOVERY_ACTION.value)
    if not proposed.evidence_ids:
        refusals.append(StepRefusal.NO_EVIDENCE.value)
    elif not set(proposed.evidence_ids) <= set(shown):
        refusals.append(StepRefusal.UNKNOWN_EVIDENCE.value)
    elif assessment.fits and not set(proposed.evidence_ids) & set(assessment.evidence_ids):
        refusals.append(StepRefusal.OTHER_EVIDENCE.value)
    return ReviewedStep(proposed, tuple(dict.fromkeys(refusals)))
