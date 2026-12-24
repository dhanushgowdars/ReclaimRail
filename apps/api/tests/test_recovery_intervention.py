"""Which intervention fits, and why the others do not. Rules only, without a database."""

from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest

from app.domain.customer_messages.claims import ClaimKind
from app.domain.investigation import NextStep
from app.domain.payments import PaymentState
from app.domain.purchase_investigation.facts import (
    IncidentRecord,
    PolicyAnswer,
    PurchaseFacts,
    StatementRecord,
)
from app.domain.purchase_investigation.gaps import find_gaps
from app.domain.recovery import RecoveryGuardrail
from app.domain.recovery.intervention import (
    _ABOUT_THE_PROPOSAL,
    _GUARDRAILS,
    AIAdvice,
    AIContribution,
    DecisionTimes,
    HoldKind,
    Intervention,
    InterventionDecision,
    decide_intervention,
)
from tests.test_purchase_investigation_domain import CAPTURED, FAILED, NOW, SECOND, facts, paid

LINK, MESSAGE = "create_payment_link", "send_recovery_message"


def refused(*guardrails: str, action: str = LINK) -> dict[str, PolicyAnswer]:
    return {action: PolicyAnswer("block", guardrails)}


def decide(
    known: PurchaseFacts, times: DecisionTimes | None = None, **options: Any
) -> InterventionDecision:
    return decide_intervention(
        known,
        find_gaps(known),
        times or DecisionTimes(),
        **{"approval_threshold_minor": 1_000_000, **options},
    )


def why_not(decision: InterventionDecision, intervention: Intervention) -> tuple[str, ...]:
    return next(o.reasons for o in decision.alternatives if o.intervention is intervention)


def test_every_guardrail_has_a_meaning() -> None:
    """A new rule of the policy must be placed here on purpose."""
    known = set(_GUARDRAILS) | _ABOUT_THE_PROPOSAL
    assert known == {item.value for item in RecoveryGuardrail}
    assert not set(_GUARDRAILS) & _ABOUT_THE_PROPOSAL


def test_an_eligible_purchase_gets_a_link_and_says_why_nothing_else_fits() -> None:
    decision = decide(facts(FAILED))

    assert decision.selected.intervention is Intervention.SUGGEST_LINK
    assert decision.recovery_action == LINK
    assert decision.hold is None
    assert {o.intervention for o in decision.alternatives} == set(Intervention) - {
        Intervention.SUGGEST_LINK
    }
    assert all(o.reasons and not o.fits for o in decision.alternatives)
    assert why_not(decision, Intervention.SUGGEST_MESSAGE) == ("there_is_no_link_to_send",)


@pytest.mark.parametrize(
    ("guardrail", "intervention", "hold"),
    [
        ("purchase_already_paid", Intervention.SUPPRESS_PAID, None),
        ("payment_evidence_conflict", Intervention.HUMAN_INVESTIGATION, HoldKind.MONEY_SAFETY),
        ("dispute_reported", Intervention.HUMAN_INVESTIGATION, HoldKind.MONEY_SAFETY),
        ("customer_message_open", Intervention.HUMAN_INVESTIGATION, HoldKind.PERSON),
        ("automatic_amount_limit", Intervention.ESCALATE_CASE, HoldKind.PERSON),
        ("customer_asked_to_stop", Intervention.STOP_CONTACT, HoldKind.PERMISSION),
        ("contact_consent_missing", Intervention.PAUSE_RECOVERY, HoldKind.PERMISSION),
        ("incident_circuit_breaker", Intervention.PAUSE_RECOVERY, HoldKind.OUTAGE),
        ("emergency_stop_account", Intervention.PAUSE_RECOVERY, HoldKind.OPERATOR),
        ("uncertain_failure_hold", Intervention.WAIT_FOR_PAYMENT, HoldKind.MONEY_SAFETY),
        ("order_registration_open", Intervention.CONTINUE_RECONCILIATION, HoldKind.ORDER_EVIDENCE),
        ("max_attempts_reached", Intervention.CLOSE_CASE, None),
    ],
)
def test_a_refusal_of_the_policy_becomes_one_intervention(
    guardrail: str, intervention: Intervention, hold: HoldKind | None
) -> None:
    decision = decide(facts(FAILED, policy=refused(guardrail)))

    assert decision.selected.intervention is intervention
    assert decision.selected.reasons == (guardrail,)
    assert decision.hold is hold
    assert decision.recovery_action is None
    assert guardrail in why_not(decision, Intervention.SUGGEST_LINK)


@pytest.mark.parametrize("guardrail", sorted(_GUARDRAILS))
def test_a_refused_purchase_never_gets_an_active_suggestion(guardrail: str) -> None:
    for action in (LINK, MESSAGE):
        decision = decide(facts(FAILED, policy=refused(guardrail, action=action)))
        assert not decision.active


def test_a_payment_on_another_order_wins_over_an_allowing_policy() -> None:
    """The policy answer can be a moment older than the payment."""
    decision = decide(facts(FAILED, CAPTURED))

    assert decision.selected.intervention is Intervention.SUPPRESS_PAID
    assert decision.selected.evidence_ids == (CAPTURED.evidence_id,)
    assert not decision.active


def test_two_payments_go_to_a_person_before_the_case_rests() -> None:
    decision = decide(facts(CAPTURED, SECOND, policy=refused("purchase_already_paid")))

    assert decision.selected.intervention is Intervention.HUMAN_INVESTIGATION
    assert decision.selected.reasons == ("possible_double_payment",)
    assert why_not(decision, Intervention.SUPPRESS_PAID)[0] == (
        "less_urgent_than:request_human_investigation"
    )


def test_without_any_answer_of_the_policy_nothing_goes_out() -> None:
    decision = decide(facts(FAILED, policy={}))

    assert decision.selected.intervention is Intervention.HUMAN_INVESTIGATION
    assert decision.selected.reasons == ("no_rule_gives_an_answer",)


@pytest.mark.parametrize("other", [None, "uncertain_failure_hold"])
def test_language_counts_only_when_nothing_else_holds(other: str | None) -> None:
    guardrails = ("customer_message_open", *([other] if other else []))
    known = facts(FAILED, policy=refused(*guardrails))

    decision = decide(known, language_only_message=True)

    assert decision.selected.intervention is Intervention.HUMAN_INVESTIGATION
    assert decision.hold is (HoldKind.MONEY_SAFETY if other else HoldKind.LANGUAGE_ONLY)
    assert HoldKind.LANGUAGE_ONLY in decision.selected.holds


def test_a_hold_is_looked_at_again_when_it_can_have_ended() -> None:
    known = facts(FAILED, policy=refused("uncertain_failure_hold", "incident_circuit_breaker"))
    check = NOW + timedelta(hours=1)

    decision = decide(
        known, DecisionTimes(uncertain_until=NOW + timedelta(hours=20), next_payment_check=check)
    )

    # The outage is looked at sooner, but the money still waits.
    assert decision.reconsider_at == check
    assert "the_outage_ends_in_two_good_windows" in decision.reconsider_when


def test_a_reminder_only_when_the_reminder_service_planned_one() -> None:
    contact = facts(FAILED).contact
    assert contact is not None
    known = facts(
        FAILED,
        contact=replace(contact, messages_sent=1, last_contact_at=NOW - timedelta(hours=7)),
        policy={MESSAGE: PolicyAnswer("allow", ())},
    )

    due = decide(known, DecisionTimes(reminder_due_at=NOW - timedelta(minutes=1)))
    early = decide(known, DecisionTimes(reminder_due_at=NOW + timedelta(hours=1)))
    never = decide(known)

    assert due.selected.reasons == ("one_reminder_is_due",)
    assert early.selected.intervention is Intervention.WAIT_FOR_PAYMENT
    assert early.reconsider_at == NOW + timedelta(hours=1)
    assert never.selected.reasons == ("the_customer_has_the_link",)
    assert why_not(never, Intervention.SUGGEST_MESSAGE) == ("no_reminder_is_planned",)


@pytest.mark.parametrize(
    ("times", "threshold", "reasons"),
    [
        (DecisionTimes(), 1_000_000, ()),
        (DecisionTimes(), 100, ("amount_threshold",)),
        (DecisionTimes(uncertain_until=NOW), 1_000_000, ("uncertain_failure",)),
    ],
)
def test_the_needed_approval_is_named(
    times: DecisionTimes, threshold: int, reasons: tuple[str, ...]
) -> None:
    decision = decide(facts(FAILED), times, approval_threshold_minor=threshold)
    assert decision.required_approval == reasons


def advice(version: str, *steps: NextStep, **changes: Any) -> AIAdvice:
    return replace(
        AIAdvice("i1", "stand-in/x", version, True, True, 1, 0, steps),
        **changes,
    )


def test_no_answer_of_a_model_changes_the_decision() -> None:
    known = facts(FAILED, policy=refused("uncertain_failure_hold"))
    alone = decide(known)
    push = (NextStep.SUGGEST_RECOVERY_ACTION,)
    cases = [
        (advice(known.version, NextStep.WAIT_FOR_PAYMENT_EVIDENCE), AIContribution.AGREED, True),
        (advice(known.version, *push), AIContribution.DISAGREED, True),
        (advice(known.version, *push, accepted_findings=0), AIContribution.DISAGREED, False),
        (advice("older", *push), AIContribution.OUTDATED, False),
        (advice(known.version, *push, accepted=False), AIContribution.REFUSED, False),
        (advice(known.version, answered=False), AIContribution.FAILED, False),
    ]
    for given, contribution, useful in cases:
        decision = decide(known, advice=given)
        assert (decision.ai, decision.ai_useful) == (contribution, useful)
        assert decision == replace(alone, ai=contribution, ai_useful=useful)


def test_the_basis_changes_with_the_evidence_and_not_with_the_clock() -> None:
    known = facts(FAILED, policy=refused("incident_circuit_breaker"))
    first = decide(known)

    later = decide(replace(known, as_of=NOW + timedelta(minutes=15)))
    said = StatementRecord("m1", 1, ClaimKind.PAYMENT_MADE, "stated", None, None, NOW)
    claim = decide(replace(known, statements=(said,)))
    other_payment = decide(replace(known, payments=(FAILED, paid("D4", PaymentState.FAILED))))

    assert later.basis == first.basis
    assert len({first.basis, claim.basis, other_payment.basis}) == 3


def test_an_outage_is_named_as_evidence_and_an_old_one_is_not() -> None:
    outage = IncidentRecord("i1", "payment_method", "upi", "INR", "high", "open", True, NOW, NOW)
    old = replace(outage, incident_id="i0", active=False)
    decision = decide(
        facts(FAILED, incidents=(outage, old), policy=refused("incident_circuit_breaker"))
    )
    assert decision.selected.evidence_ids == ("incident:i1",)


def test_old_evidence_stays_named_whatever_is_decided() -> None:
    known = facts(paid("old", PaymentState.FAILED, last_verified_at=NOW - timedelta(hours=30)))
    decision = decide(known)
    assert any(name.startswith("evidence_stale") for name in decision.uncertainty)
