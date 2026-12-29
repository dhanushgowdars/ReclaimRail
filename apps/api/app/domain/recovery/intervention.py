"""Which intervention fits a purchase right now, why, and why the others do not.

This is not a second engine. The answers of the existing policy decide what is allowed, and this
module turns them into one decision that a person can read: verified facts, what the customer
says, what a model advised and what the rules decided are kept apart. A decision never starts,
allows or releases anything by itself.
"""

import hashlib
import json
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final

from app.domain.investigation import NextStep
from app.domain.purchase_investigation.facts import PolicyAnswer, PurchaseFacts
from app.domain.purchase_investigation.gaps import EvidenceGap, GapKind
from app.domain.recovery.contact_hours import ContactHours
from app.domain.recovery.reminder import (
    DEFAULT_REMINDER_POLICY,
)

DECISION_VERSION: Final = "interventions-v1"
LINK: Final = "create_payment_link"
MESSAGE: Final = "send_recovery_message"
LANGUAGE_ONLY: Final = "language_only"
CLOSED: Final = frozenset({"recovered", "exhausted", "cancelled"})
LOOK_AGAIN: Final = timedelta(minutes=15)


class Intervention(StrEnum):
    """What the product can already do. The order says which one wins when several fit."""

    SUPPRESS_PAID = "suppress_paid_purchase"
    CLOSE_CASE = "close_case"
    HUMAN_INVESTIGATION = "request_human_investigation"
    STOP_CONTACT = "stop_customer_contact"
    PAUSE_RECOVERY = "pause_recovery"
    WAIT_FOR_PAYMENT = "wait_for_payment"
    CONTINUE_RECONCILIATION = "continue_reconciliation"
    ESCALATE_CASE = "escalate_case"
    SUGGEST_LINK = "suggest_recovery_link"
    SUGGEST_MESSAGE = "suggest_message"


ACTIVE_INTERVENTIONS: Final = frozenset({Intervention.SUGGEST_LINK, Intervention.SUGGEST_MESSAGE})


class HoldKind(StrEnum):
    """What keeps a purchase from being recovered. Only the first could a better reader shorten."""

    LANGUAGE_ONLY = "language_only"
    MONEY_SAFETY = "money_safety"
    PERMISSION = "permission"
    OUTAGE = "outage"
    ORDER_EVIDENCE = "order_evidence"
    OPERATOR = "operator"
    PERSON = "person"
    CONTACT_TIMING = "contact_timing"


# Every refusal of the policy belongs to one intervention and one kind of hold.
_GUARDRAILS: Final[Mapping[str, tuple[Intervention, HoldKind | None]]] = {
    "payment_already_completed": (Intervention.SUPPRESS_PAID, None),
    "purchase_already_paid": (Intervention.SUPPRESS_PAID, None),
    "late_authorization_detected": (Intervention.SUPPRESS_PAID, None),
    "purchase_ended": (Intervention.CLOSE_CASE, None),
    "case_terminal": (Intervention.CLOSE_CASE, None),
    "max_attempts_reached": (Intervention.CLOSE_CASE, None),
    "payment_evidence_conflict": (Intervention.HUMAN_INVESTIGATION, HoldKind.MONEY_SAFETY),
    "dispute_reported": (Intervention.HUMAN_INVESTIGATION, HoldKind.MONEY_SAFETY),
    "customer_message_open": (Intervention.HUMAN_INVESTIGATION, HoldKind.PERSON),
    "case_already_escalated": (Intervention.ESCALATE_CASE, HoldKind.PERSON),
    "automatic_amount_limit": (Intervention.ESCALATE_CASE, HoldKind.PERSON),
    "customer_asked_to_stop": (Intervention.STOP_CONTACT, HoldKind.PERMISSION),
    "contact_limit_reached": (Intervention.STOP_CONTACT, HoldKind.CONTACT_TIMING),
    "contact_consent_missing": (Intervention.PAUSE_RECOVERY, HoldKind.PERMISSION),
    "incident_circuit_breaker": (Intervention.PAUSE_RECOVERY, HoldKind.OUTAGE),
    "outage_resuming": (Intervention.PAUSE_RECOVERY, HoldKind.OUTAGE),
    "emergency_stop_global": (Intervention.PAUSE_RECOVERY, HoldKind.OPERATOR),
    "emergency_stop_account": (Intervention.PAUSE_RECOVERY, HoldKind.OPERATOR),
    "quiet_period_active": (Intervention.WAIT_FOR_PAYMENT, HoldKind.CONTACT_TIMING),
    "uncertain_failure_hold": (Intervention.WAIT_FOR_PAYMENT, HoldKind.MONEY_SAFETY),
    "pay_address_live": (Intervention.WAIT_FOR_PAYMENT, HoldKind.MONEY_SAFETY),
    "new_order_started": (Intervention.WAIT_FOR_PAYMENT, HoldKind.MONEY_SAFETY),
    "customer_named_a_day": (Intervention.WAIT_FOR_PAYMENT, HoldKind.CONTACT_TIMING),
    "another_agent_collects": (Intervention.WAIT_FOR_PAYMENT, HoldKind.MONEY_SAFETY),
    "purchase_amount_changed": (Intervention.CONTINUE_RECONCILIATION, HoldKind.ORDER_EVIDENCE),
    "order_registration_open": (Intervention.CONTINUE_RECONCILIATION, HoldKind.ORDER_EVIDENCE),
    "purchase_join_pending": (Intervention.CONTINUE_RECONCILIATION, HoldKind.ORDER_EVIDENCE),
}
# They say that a link exists or that a proposal was wrong, not what to do with the purchase.
_ABOUT_THE_PROPOSAL: Final = frozenset(
    {
        "duplicate_payment_link",
        "amount_mismatch",
        "currency_mismatch",
        "agent_requested_stop",
        "agent_requested_escalation",
    }
)
_NOT_NEEDED: Final[Mapping[Intervention, str]] = {
    Intervention.SUPPRESS_PAID: "no_successful_payment_is_known",
    Intervention.CLOSE_CASE: "the_case_is_open_and_has_attempts_left",
    Intervention.HUMAN_INVESTIGATION: "nothing_needs_a_person",
    Intervention.STOP_CONTACT: "the_customer_did_not_ask_to_stop",
    Intervention.PAUSE_RECOVERY: "no_outage_stop_or_missing_permission",
    Intervention.WAIT_FOR_PAYMENT: "no_known_payment_is_expected",
    Intervention.CONTINUE_RECONCILIATION: "every_known_order_is_checked",
    Intervention.ESCALATE_CASE: "within_the_automatic_limits",
}
_SAME_AS_STEP: Final[Mapping[NextStep, frozenset[Intervention]]] = {
    NextStep.CONTINUE_RECONCILIATION: frozenset(
        {Intervention.CONTINUE_RECONCILIATION, Intervention.WAIT_FOR_PAYMENT}
    ),
    NextStep.WAIT_FOR_PAYMENT_EVIDENCE: frozenset(
        {Intervention.WAIT_FOR_PAYMENT, Intervention.CONTINUE_RECONCILIATION}
    ),
    NextStep.INVESTIGATE_DOUBLE_PAYMENT: frozenset({Intervention.HUMAN_INVESTIGATION}),
    NextStep.REQUEST_HUMAN_REVIEW: frozenset(
        {Intervention.HUMAN_INVESTIGATION, Intervention.ESCALATE_CASE}
    ),
    NextStep.PAUSE_DURING_OUTAGE: frozenset({Intervention.PAUSE_RECOVERY}),
    NextStep.SUPPRESS_CONTACT: frozenset({Intervention.STOP_CONTACT, Intervention.SUPPRESS_PAID}),
    NextStep.SUGGEST_RECOVERY_ACTION: ACTIVE_INTERVENTIONS,
    NextStep.NO_ACTION: frozenset({Intervention.SUPPRESS_PAID, Intervention.CLOSE_CASE}),
}


class AIContribution(StrEnum):
    NONE = "none"
    # A model was asked and gave no usable answer. The rules decided as always.
    FAILED = "failed"
    REFUSED = "refused"
    # Its answer was about an older state of the evidence.
    OUTDATED = "outdated"
    AGREED = "agreed"
    DISAGREED = "disagreed"


@dataclass(frozen=True, slots=True)
class AIAdvice:
    """What an investigation of this purchase ended with, after our code checked it."""

    investigation_id: str
    model: str
    evidence_version: str
    answered: bool
    accepted: bool
    accepted_findings: int
    refused_findings: int
    steps: tuple[NextStep, ...]


@dataclass(frozen=True, slots=True)
class DecisionTimes:
    """When a hold ends by itself, as far as we know."""

    uncertain_until: datetime | None = None
    new_order_until: datetime | None = None
    quiet_until: datetime | None = None
    outage_resume_at: datetime | None = None
    next_payment_check: datetime | None = None
    permission_wait_ends: datetime | None = None
    # None: no reminder is planned, because it was sent, refused or never set.
    reminder_due_at: datetime | None = None
    # The hours of the shop. None: the default hours for the reminder, and a first message is not
    # said to wait.
    contact_hours: ContactHours | None = None


@dataclass(frozen=True, slots=True)
class Option:
    intervention: Intervention
    fits: bool
    # Why it fits, or why it does not.
    reasons: tuple[str, ...]
    evidence_ids: tuple[str, ...] = ()
    holds: tuple[HoldKind, ...] = ()


@dataclass(frozen=True, slots=True)
class InterventionDecision:
    selected: Option
    # Every other intervention, with the reasons against it.
    alternatives: tuple[Option, ...]
    policy: Mapping[str, PolicyAnswer]
    # Gaps that stay open whatever is decided.
    uncertainty: tuple[str, ...]
    required_approval: tuple[str, ...]
    recovery_action: str | None
    reconsider_at: datetime | None
    reconsider_when: tuple[str, ...]
    ai: AIContribution
    ai_useful: bool
    evidence_version: str
    # The same digest means: the same decision for the same reasons.
    basis: str

    @property
    def active(self) -> bool:
        return self.selected.intervention in ACTIVE_INTERVENTIONS

    @property
    def hold(self) -> HoldKind | None:
        """The strongest reason to wait. Language counts only when nothing else holds."""
        others = [item for item in self.selected.holds if item is not HoldKind.LANGUAGE_ONLY]
        return next(iter(others or self.selected.holds), None)


def _evidence_for(reason: str, facts: PurchaseFacts, gaps: Sequence[EvidenceGap]) -> list[str]:
    payments = [payment.evidence_id for payment in facts.payments]
    if reason in {
        "order_registration_open",
        "purchase_join_pending",
        "new_order_started",
        "purchase_ended",
        "purchase_amount_changed",
    }:
        return [order.evidence_id for order in facts.orders if order.registration is not None] or [
            facts.view_id("get_purchase_orders")
        ]
    if reason in {
        "customer_message_open",
        "customer_asked_to_stop",
        "contact_consent_missing",
        "customer_named_a_day",
    }:
        return [
            *(statement.evidence_id for statement in facts.statements),
            facts.view_id("get_customer_statements"),
        ]
    if reason == "incident_circuit_breaker":
        return [incident.evidence_id for incident in facts.active_incidents]
    if reason == "outage_resuming":
        return [incident.evidence_id for incident in facts.incidents if not incident.active]
    if reason in {"contact_limit_reached", "quiet_period_active"}:
        return [action.evidence_id for action in facts.actions if action.may_have_reached_customer]
    if reason == "payment_evidence_conflict":
        wanted = [
            item
            for gap in gaps
            if gap.kind is GapKind.CONFLICTING_EVIDENCE
            for item in sorted(gap.wanted)
        ]
        return wanted or payments
    if reason in {
        "payment_already_completed",
        "purchase_already_paid",
        "late_authorization_detected",
        "a_payment_succeeded",
        "possible_double_payment",
    }:
        return [payment.evidence_id for payment in facts.money_kept] or payments
    if reason.startswith("emergency_stop"):
        return [f"stop:{reason}"]
    return payments


def _wake_ups(reasons: Collection[str]) -> tuple[str, ...]:
    """What makes the decision out of date, besides the clock."""
    told = {
        "customer_message_open": "a_person_answers_the_message",
        "contact_consent_missing": "the_shop_or_a_person_records_a_permission",
        "customer_asked_to_stop": "the_customer_allows_contact_again",
        "incident_circuit_breaker": "the_outage_ends_in_two_good_windows",
        "outage_resuming": "the_turn_of_this_purchase_after_the_outage",
        "emergency_stop_global": "an_operator_releases_the_stop",
        "emergency_stop_account": "an_operator_releases_the_stop",
        "order_registration_open": "razorpay_answers_about_the_reported_order",
        "purchase_join_pending": "the_other_order_is_joined",
        "purchase_amount_changed": "the_shop_reports_an_amount_that_fits",
        "customer_named_a_day": "the_named_day_is_over_or_a_person_decides",
        "another_agent_collects": "razorpay_answers_after_the_other_agent",
        "payment_evidence_conflict": "the_sources_agree_again",
    }
    return tuple(
        dict.fromkeys(
            ["any_new_payment_order_or_customer_evidence"]
            + [told[reason] for reason in sorted(reasons) if reason in told]
        )
    )


def _next_look(
    reasons: Collection[str],
    times: DecisionTimes,
    facts: PurchaseFacts,
    look_again: timedelta,
) -> datetime | None:
    """The first moment at which a hold can really have ended."""
    soon = facts.as_of + look_again
    moments = []
    for reason, moment in (
        ("uncertain_failure_hold", times.next_payment_check or times.uncertain_until),
        ("new_order_started", times.new_order_until),
        ("quiet_period_active", times.quiet_until),
        ("outage_resuming", times.outage_resume_at),
    ):
        if reason in reasons:
            moments.append(moment or soon)
    if "contact_consent_missing" in reasons and times.permission_wait_ends is not None:
        moments.append(times.permission_wait_ends)
    if set(reasons) & {
        "customer_message_open",
        "emergency_stop_account",
        "emergency_stop_global",
        "incident_circuit_breaker",
        "order_registration_open",
        "payment_evidence_conflict",
        "purchase_join_pending",
        "purchase_amount_changed",
        "customer_named_a_day",
        "another_agent_collects",
    }:
        moments.append(soon)
    return max(moments, default=None)


def _options(
    facts: PurchaseFacts,
    gaps: Sequence[EvidenceGap],
    *,
    language_only_message: bool,
    permission_needed: bool,
) -> tuple[dict[Intervention, list[str]], dict[str, HoldKind]]:
    """The reasons for each intervention, from the policy and from the evidence."""
    policy, contact = facts.policy or {}, facts.contact
    given: dict[Intervention, list[str]] = {}
    holds: dict[str, HoldKind] = {}

    def add(intervention: Intervention, reason: str, hold: HoldKind | None = None) -> None:
        reasons = given.setdefault(intervention, [])
        if reason not in reasons:
            reasons.append(reason)
        if hold is not None:
            holds[reason] = hold

    has_link = MESSAGE in policy
    if facts.double_payment_open or len(facts.money_kept) > 1:
        add(Intervention.HUMAN_INVESTIGATION, "possible_double_payment", HoldKind.MONEY_SAFETY)
    if facts.money_kept:
        add(Intervention.SUPPRESS_PAID, "a_payment_succeeded")
    if facts.case_status in CLOSED:
        add(Intervention.CLOSE_CASE, "case_terminal")
    # With a link, what counts is whether its message may go. A new link is not wanted.
    for reason in policy[MESSAGE if has_link else LINK].guardrails if policy else ():
        if reason in _ABOUT_THE_PROPOSAL:
            continue
        intervention, hold = _GUARDRAILS[reason]
        if reason == "customer_message_open" and language_only_message:
            hold = HoldKind.LANGUAGE_ONLY
        add(intervention, reason, hold)
    if contact is not None:
        if contact.asked_to_stop:
            add(Intervention.STOP_CONTACT, "customer_asked_to_stop", HoldKind.PERMISSION)
        elif permission_needed and not contact.allowed:
            add(Intervention.PAUSE_RECOVERY, "contact_consent_missing", HoldKind.PERMISSION)
    return given, holds


def _approval_reasons(
    facts: PurchaseFacts, times: DecisionTimes, threshold_minor: int
) -> tuple[str, ...]:
    """The same two triggers as the approval service."""
    reasons = []
    if facts.amount_minor >= threshold_minor:
        reasons.append("amount_threshold")
    if times.uncertain_until is not None:
        reasons.append("uncertain_failure")
    return tuple(reasons)


def judge_ai(
    advice: AIAdvice | None, *, selected: Intervention, evidence_version: str
) -> tuple[AIContribution, bool]:
    """How the model's checked answer relates to the decision. It never changed it.

    Useful means: about this evidence, accepted, and with at least one checked finding.
    """
    if advice is None:
        return AIContribution.NONE, False
    if not advice.answered:
        return AIContribution.FAILED, False
    if not advice.accepted:
        return AIContribution.REFUSED, False
    if advice.evidence_version != evidence_version:
        return AIContribution.OUTDATED, False
    agrees = any(selected in _SAME_AS_STEP.get(step, frozenset()) for step in advice.steps)
    return (
        AIContribution.AGREED if agrees else AIContribution.DISAGREED,
        advice.accepted_findings > 0,
    )


def decide_intervention(
    facts: PurchaseFacts,
    gaps: Sequence[EvidenceGap],
    times: DecisionTimes,
    *,
    approval_threshold_minor: int,
    language_only_message: bool = False,
    permission_needed: bool = True,
    advice: AIAdvice | None = None,
    message_needs_a_yes: bool = False,
    look_again: timedelta = LOOK_AGAIN,
) -> InterventionDecision:
    """One decision for one purchase. The same facts always give the same one.

    ``message_needs_a_yes``: a link exists, a payment failed unclearly, and nobody who knew of it
    said yes. Then the approval service asks a person before the message, too.

    ``look_again`` is for a hold whose end nobody knows. It moves the next look and nothing else.
    """
    policy = facts.policy or {}
    given, holds = _options(
        facts,
        gaps,
        language_only_message=language_only_message,
        permission_needed=permission_needed,
    )
    has_link = MESSAGE in policy
    contact = facts.contact
    sent = contact.messages_sent if contact is not None else 0
    reminder_at: datetime | None = None
    link_waits = False

    if has_link and policy[MESSAGE].outcome == "allow":
        if sent == 0:
            given[Intervention.SUGGEST_MESSAGE] = ["the_link_was_not_sent_yet"]
        elif times.reminder_due_at is None:
            link_waits = True
        else:
            # The reminder service set this time and checks everything again before it sends.
            reminder_at = max(
                times.reminder_due_at,
                (times.contact_hours or DEFAULT_REMINDER_POLICY.hours).next_open(facts.as_of),
            )
            if reminder_at <= facts.as_of:
                given[Intervention.SUGGEST_MESSAGE] = ["one_reminder_is_due"]
            else:
                link_waits = True
    elif has_link and not given:
        link_waits = True
    elif not has_link and policy and policy[LINK].outcome == "allow":
        given[Intervention.SUGGEST_LINK] = ["policy_allows"]
    if link_waits:
        given.setdefault(Intervention.WAIT_FOR_PAYMENT, []).append("the_customer_has_the_link")
    if not given:
        # Nothing is allowed and nothing explains it. That is never a reason to act.
        given[Intervention.HUMAN_INVESTIGATION] = ["no_rule_gives_an_answer"]
        holds["no_rule_gives_an_answer"] = HoldKind.PERSON

    order = [*Intervention]
    if "possible_double_payment" in given.get(Intervention.HUMAN_INVESTIGATION, ()):
        # Paid, but perhaps twice: a person has to look before the case can rest.
        order.sort(key=lambda item: item is not Intervention.HUMAN_INVESTIGATION)
    chosen = next(item for item in order if item in given)

    def option(intervention: Intervention) -> Option:
        reasons = tuple(given.get(intervention, ()))
        if intervention is chosen:
            evidence = [ref for reason in reasons for ref in _evidence_for(reason, facts, gaps)]
            return Option(
                intervention,
                True,
                reasons,
                tuple(dict.fromkeys(evidence)),
                tuple(dict.fromkeys(holds[reason] for reason in reasons if reason in holds)),
            )
        if reasons:
            return Option(intervention, False, (f"less_urgent_than:{chosen.value}", *reasons))
        if intervention is Intervention.SUGGEST_LINK:
            why = ["a_link_exists"] if has_link else [*policy[LINK].guardrails] if policy else []
        elif intervention is Intervention.SUGGEST_MESSAGE:
            why = [*policy[MESSAGE].guardrails] if has_link else ["there_is_no_link_to_send"]
            if has_link and not why and reminder_at is not None:
                why = [f"the_reminder_is_not_due_before:{reminder_at.isoformat()}"]
            elif has_link and not why:
                why = ["no_reminder_is_planned"]
        else:
            why = [_NOT_NEEDED[intervention]]
        return Option(intervention, False, tuple(why) or ("no_policy_answer",))

    selected = option(chosen)
    alternatives = tuple(option(item) for item in Intervention if item is not chosen)
    # Everything that holds the case counts, not only the reason that is shown first.
    waiting = {reason for item, reasons in given.items() for reason in reasons if reason in holds}
    reconsider_at = _next_look(waiting, times, facts, look_again)
    if chosen is Intervention.WAIT_FOR_PAYMENT and link_waits and reminder_at is not None:
        reconsider_at = reminder_at
    # The advice stays the same at night. Only the moment moves, so no new decision is stored.
    waits_for_hours = (
        chosen is Intervention.SUGGEST_MESSAGE
        and times.contact_hours is not None
        and not times.contact_hours.is_open(facts.as_of)
    )
    if waits_for_hours and times.contact_hours is not None:
        reconsider_at = times.contact_hours.next_open(facts.as_of)
    if chosen in {Intervention.SUPPRESS_PAID, Intervention.CLOSE_CASE}:
        reconsider_at = None
    elif reconsider_at is None:
        # Nothing here ends by itself. A regular look still notices what nobody reported.
        reconsider_at = facts.as_of + look_again
    if waiting:
        kinds = dict.fromkeys([*selected.holds, *(holds[reason] for reason in sorted(waiting))])
        selected = Option(chosen, True, selected.reasons, selected.evidence_ids, tuple(kinds))
    ai, useful = judge_ai(advice, selected=chosen, evidence_version=facts.version)
    uncertainty = tuple(gap.key for gap in gaps)
    return InterventionDecision(
        selected=selected,
        alternatives=alternatives,
        policy=policy,
        uncertainty=uncertainty,
        required_approval=(
            _approval_reasons(facts, times, approval_threshold_minor)
            if chosen is Intervention.SUGGEST_LINK
            else ("uncertain_failure",)
            if chosen is Intervention.SUGGEST_MESSAGE and sent == 0 and message_needs_a_yes
            else ()
        ),
        recovery_action=(
            LINK
            if chosen is Intervention.SUGGEST_LINK
            else MESSAGE
            if chosen is Intervention.SUGGEST_MESSAGE
            else None
        ),
        reconsider_at=reconsider_at,
        reconsider_when=(
            *_wake_ups(waiting),
            *(("the_contact_hours_of_the_shop_begin",) if waits_for_hours else ()),
        ),
        ai=ai,
        ai_useful=useful,
        evidence_version=facts.version,
        basis=_basis(facts, selected, uncertainty, times),
    )


def _basis(
    facts: PurchaseFacts, selected: Option, uncertainty: Sequence[str], times: DecisionTimes
) -> str:
    """What the decision rests on. Our own plans are left out: planning again changes nothing."""
    contact = facts.contact
    described = [
        selected.intervention.value,
        selected.reasons,
        selected.holds,
        uncertainty,
        [[p.evidence_id, p.truth_id, p.status.value, p.refunded_minor] for p in facts.payments],
        [[o.evidence_id, o.registration, o.open, o.check_problem] for o in facts.orders],
        [s.evidence_id for s in facts.statements],
        [i.evidence_id for i in facts.active_incidents],
        [contact.allowed, contact.asked_to_stop, contact.messages_sent] if contact else None,
        [str(item) for item in (times.uncertain_until, times.new_order_until)],
    ]
    return hashlib.sha256(json.dumps(described, separators=(",", ":")).encode()).hexdigest()


def undecidable(reason: str, *, evidence_id: str) -> InterventionDecision:
    """The records themselves cannot be trusted or read. A person looks, and nothing goes out."""
    return InterventionDecision(
        selected=Option(
            Intervention.HUMAN_INVESTIGATION, True, (reason,), (evidence_id,), (HoldKind.PERSON,)
        ),
        alternatives=tuple(
            Option(item, False, (reason,))
            for item in Intervention
            if item is not Intervention.HUMAN_INVESTIGATION
        ),
        policy={},
        uncertainty=(reason,),
        required_approval=(),
        recovery_action=None,
        reconsider_at=None,
        reconsider_when=("a_person_corrects_the_records",),
        ai=AIContribution.NONE,
        ai_useful=False,
        evidence_version="",
        basis=hashlib.sha256(f"{reason}|{evidence_id}".encode()).hexdigest(),
    )
