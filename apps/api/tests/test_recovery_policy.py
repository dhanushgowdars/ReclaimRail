from dataclasses import fields, replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from app.domain.incidents import IncidentSeverity
from app.domain.payments import PaymentState
from app.domain.recovery import (
    RecoveryActionProposal,
    RecoveryActionType,
    RecoveryCaseSnapshot,
    RecoveryCaseStatus,
    RecoveryChannel,
    RecoveryGuardrail,
    RecoveryPolicy,
    RecoveryPolicyOutcome,
    build_recovery_policy_checks,
    evaluate_recovery_proposal,
)

NOW = datetime(
    2026,
    8,
    25,
    10,
    0,
    tzinfo=UTC,
)


def create_case() -> RecoveryCaseSnapshot:
    return RecoveryCaseSnapshot(
        case_id=UUID(
            "70000000-0000-0000-0000-000000000001",
        ),
        payment_attempt_id=UUID(
            "70000000-0000-0000-0000-000000000002",
        ),
        provider_payment_id="pay_recovery_001",
        payment_state=PaymentState.FAILED,
        amount_minor=250_000,
        currency="INR",
        payment_method="upi",
        status=RecoveryCaseStatus.OPEN,
        recovery_attempt_count=0,
        customer_contact_allowed=True,
    )


def create_payment_link_proposal(
    *,
    amount_minor: int = 250_000,
    currency: str = "INR",
) -> RecoveryActionProposal:
    return RecoveryActionProposal(
        action_type=RecoveryActionType.CREATE_PAYMENT_LINK,
        reason="Create a bounded recovery link",
        amount_minor=amount_minor,
        currency=currency,
    )


def create_message_proposal() -> RecoveryActionProposal:
    return RecoveryActionProposal(
        action_type=RecoveryActionType.SEND_RECOVERY_MESSAGE,
        reason="Notify the customer once",
        channel=RecoveryChannel.EMAIL,
    )


def resume_proposal() -> RecoveryActionProposal:
    return replace(
        create_payment_link_proposal(), action_type=RecoveryActionType.RESUME_ORIGINAL_ORDER
    )


def test_allows_safe_payment_link_proposal() -> None:
    decision = evaluate_recovery_proposal(
        create_case(),
        create_payment_link_proposal(),
        evaluated_at=NOW,
    )

    assert decision.outcome is RecoveryPolicyOutcome.ALLOW
    assert decision.guardrails == ()
    assert "passed" in decision.explanation


def test_persists_the_evidence_for_every_safe_payment_link_check() -> None:
    checks = build_recovery_policy_checks(
        create_case(),
        create_payment_link_proposal(),
        evaluated_at=NOW,
    )

    check_by_code = {check.code: check for check in checks}

    assert check_by_code["amount_matches_original"].result == "passed"
    assert check_by_code["amount_matches_original"].actual_value == (
        "Proposed 250000; original 250000"
    )
    assert check_by_code["customer_contact_consent"].result == "not_applicable"
    assert check_by_code["incident_circuit_breaker"].rule == (
        "High or critical rail incidents block automated recovery"
    )


def test_policy_checks_show_the_exact_active_quiet_period() -> None:
    checks = build_recovery_policy_checks(
        replace(
            create_case(),
            last_customer_contact_at=NOW - timedelta(hours=1),
        ),
        create_message_proposal(),
        evaluated_at=NOW,
    )

    check_by_code = {check.code: check for check in checks}

    assert check_by_code["customer_quiet_period"].result == "failed"
    assert "Active until" in check_by_code["customer_quiet_period"].actual_value


@pytest.mark.parametrize(
    "payment_state",
    [
        PaymentState.AUTHORIZED,
        PaymentState.CAPTURED,
        PaymentState.REFUNDED,
    ],
)
def test_stops_when_payment_is_already_complete(
    payment_state: PaymentState,
) -> None:
    case = replace(
        create_case(),
        payment_state=payment_state,
    )

    decision = evaluate_recovery_proposal(
        case,
        create_payment_link_proposal(),
        evaluated_at=NOW,
    )

    assert decision.outcome is RecoveryPolicyOutcome.STOP
    assert RecoveryGuardrail.PAYMENT_ALREADY_COMPLETED in (decision.guardrails)


def test_late_authorization_evidence_stops_recovery() -> None:
    case = replace(
        create_case(),
        late_authorization_detected_at=(NOW - timedelta(minutes=1)),
    )

    decision = evaluate_recovery_proposal(
        case,
        create_payment_link_proposal(),
        evaluated_at=NOW,
    )

    assert decision.outcome is RecoveryPolicyOutcome.STOP
    assert decision.guardrails == (RecoveryGuardrail.LATE_AUTHORIZATION_DETECTED,)


def test_terminal_case_stops_recovery() -> None:
    case = replace(
        create_case(),
        status=RecoveryCaseStatus.CANCELLED,
    )

    decision = evaluate_recovery_proposal(
        case,
        create_payment_link_proposal(),
        evaluated_at=NOW,
    )

    assert decision.outcome is RecoveryPolicyOutcome.STOP
    assert decision.guardrails == (RecoveryGuardrail.CASE_TERMINAL,)


def test_attempt_limit_stops_more_automation() -> None:
    case = replace(
        create_case(),
        recovery_attempt_count=3,
    )

    decision = evaluate_recovery_proposal(
        case,
        create_message_proposal(),
        evaluated_at=NOW,
    )

    assert decision.outcome is RecoveryPolicyOutcome.STOP
    assert decision.guardrails == (RecoveryGuardrail.MAX_ATTEMPTS_REACHED,)


def test_active_incident_blocks_automatic_intervention() -> None:
    case = replace(
        create_case(),
        active_incident_severity=IncidentSeverity.HIGH,
    )

    decision = evaluate_recovery_proposal(
        case,
        create_payment_link_proposal(),
        evaluated_at=NOW,
    )

    assert decision.outcome is RecoveryPolicyOutcome.BLOCK
    assert decision.guardrails == (RecoveryGuardrail.INCIDENT_CIRCUIT_BREAKER,)


def test_duplicate_payment_link_is_blocked() -> None:
    case = replace(
        create_case(),
        active_payment_link_id="plink_existing",
    )

    decision = evaluate_recovery_proposal(
        case,
        create_payment_link_proposal(),
        evaluated_at=NOW,
    )

    assert decision.outcome is RecoveryPolicyOutcome.BLOCK
    assert decision.guardrails == (RecoveryGuardrail.DUPLICATE_PAYMENT_LINK,)


@pytest.mark.parametrize(
    ("proposal", "expected_guardrail"),
    [
        (
            create_payment_link_proposal(
                amount_minor=200_000,
            ),
            RecoveryGuardrail.AMOUNT_MISMATCH,
        ),
        (
            create_payment_link_proposal(
                currency="USD",
            ),
            RecoveryGuardrail.CURRENCY_MISMATCH,
        ),
    ],
)
def test_payment_link_must_match_original_payment(
    proposal: RecoveryActionProposal,
    expected_guardrail: RecoveryGuardrail,
) -> None:
    decision = evaluate_recovery_proposal(
        create_case(),
        proposal,
        evaluated_at=NOW,
    )

    assert decision.outcome is RecoveryPolicyOutcome.BLOCK
    assert expected_guardrail in decision.guardrails


def test_action_above_hard_amount_limit_requires_human_escalation() -> None:
    case = replace(
        create_case(),
        amount_minor=5_000_001,
    )
    proposal = create_payment_link_proposal(
        amount_minor=5_000_001,
    )

    decision = evaluate_recovery_proposal(
        case,
        proposal,
        evaluated_at=NOW,
    )

    assert decision.outcome is RecoveryPolicyOutcome.ESCALATE
    assert decision.guardrails == (RecoveryGuardrail.AUTOMATIC_AMOUNT_LIMIT,)


def test_the_hard_amount_limit_itself_is_still_automatic() -> None:
    limit = RecoveryPolicy().automatic_amount_limit_minor
    case, link = replace(create_case(), amount_minor=limit), create_payment_link_proposal
    decision = evaluate_recovery_proposal(case, link(amount_minor=limit), evaluated_at=NOW)
    assert decision.outcome is RecoveryPolicyOutcome.ALLOW
    checks = build_recovery_policy_checks(case, link(amount_minor=limit), evaluated_at=NOW)
    assert {item.code: item.result for item in checks}["automatic_amount_limit"] == "passed"


@pytest.mark.parametrize(
    ("situation", "code"),
    [
        ({"purchase_paid": True}, "purchase_not_paid"),
        ({"payment_evidence_conflict": True}, "payment_sources_agree"),
        ({"customer_named_a_day": True}, "no_day_named_by_customer"),
        ({"currency": "USD"}, "currency_matches_original"),
    ],
)
def test_the_list_for_a_person_names_what_stops_and_nothing_else(
    situation: dict[str, object], code: str
) -> None:
    def results(case: RecoveryCaseSnapshot) -> dict[str, str]:
        checks = build_recovery_policy_checks(
            case, create_payment_link_proposal(), evaluated_at=NOW
        )
        return {item.code: item.result for item in checks}

    free = results(create_case())
    stopped = results(replace(create_case(), **situation))  # type: ignore[arg-type]
    assert free[code] == "passed"
    assert {name: found for name, found in stopped.items() if found != free[name]} == {
        code: "failed"
    }


def test_missing_consent_and_quiet_period_are_both_audited() -> None:
    case = replace(
        create_case(),
        customer_contact_allowed=False,
        last_customer_contact_at=(NOW - timedelta(hours=1)),
    )

    decision = evaluate_recovery_proposal(
        case,
        create_message_proposal(),
        evaluated_at=NOW,
    )

    assert decision.outcome is RecoveryPolicyOutcome.BLOCK
    assert decision.guardrails == (
        RecoveryGuardrail.CONTACT_CONSENT_MISSING,
        RecoveryGuardrail.QUIET_PERIOD_ACTIVE,
    )


@pytest.mark.parametrize(
    ("minutes", "waits"),
    [(-1, False), (0, False), (1, True)],
)
def test_after_an_outage_a_purchase_waits_for_its_turn_and_no_longer(
    minutes: int, waits: bool
) -> None:
    case = replace(create_case(), outage_resume_at=NOW + timedelta(minutes=minutes))
    for proposal in (create_payment_link_proposal(), create_message_proposal()):
        decision = evaluate_recovery_proposal(case, proposal, evaluated_at=NOW)
        assert (RecoveryGuardrail.OUTAGE_RESUMING in decision.guardrails) is waits
        assert (decision.outcome is RecoveryPolicyOutcome.ALLOW) is not waits


def test_its_turn_after_an_outage_opens_no_other_lock() -> None:
    paid = replace(
        create_case(),
        payment_state=PaymentState.CAPTURED,
        outage_resume_at=NOW - timedelta(minutes=1),
    )
    decision = evaluate_recovery_proposal(paid, create_payment_link_proposal(), evaluated_at=NOW)
    assert decision.outcome is not RecoveryPolicyOutcome.ALLOW


def test_wait_is_safe_during_incident_and_quiet_period() -> None:
    case = replace(
        create_case(),
        active_incident_severity=IncidentSeverity.CRITICAL,
        last_customer_contact_at=(NOW - timedelta(minutes=30)),
    )
    proposal = RecoveryActionProposal(
        action_type=RecoveryActionType.WAIT,
        reason="Pause while the payment rail recovers",
        execute_after=NOW + timedelta(hours=1),
    )

    decision = evaluate_recovery_proposal(
        case,
        proposal,
        evaluated_at=NOW,
    )

    assert decision.outcome is RecoveryPolicyOutcome.ALLOW


@pytest.mark.parametrize(
    ("action_type", "expected_outcome", "guardrail"),
    [
        (
            RecoveryActionType.ESCALATE_HUMAN,
            RecoveryPolicyOutcome.ESCALATE,
            RecoveryGuardrail.AGENT_REQUESTED_ESCALATION,
        ),
        (
            RecoveryActionType.STOP_RECOVERY,
            RecoveryPolicyOutcome.STOP,
            RecoveryGuardrail.AGENT_REQUESTED_STOP,
        ),
    ],
)
def test_respects_bounded_agent_control_actions(
    action_type: RecoveryActionType,
    expected_outcome: RecoveryPolicyOutcome,
    guardrail: RecoveryGuardrail,
) -> None:
    proposal = RecoveryActionProposal(
        action_type=action_type,
        reason="Agent selected a bounded control action",
    )

    decision = evaluate_recovery_proposal(
        create_case(),
        proposal,
        evaluated_at=NOW,
    )

    assert decision.outcome is expected_outcome
    assert decision.guardrails == (guardrail,)


def test_rejects_invalid_policy_configuration() -> None:
    with pytest.raises(
        ValueError,
        match="attempts",
    ):
        RecoveryPolicy(
            maximum_recovery_attempts=0,
        )


def test_requires_timezone_aware_evaluation_time() -> None:
    with pytest.raises(
        ValueError,
        match="timezone-aware",
    ):
        evaluate_recovery_proposal(
            create_case(),
            create_payment_link_proposal(),
            evaluated_at=datetime(2026, 8, 25, 10, 0),
        )


@pytest.mark.parametrize(("sent", "allowed"), [(0, True), (1, True), (2, False), (3, False)])
def test_a_purchase_gets_at_most_two_messages(sent: int, allowed: bool) -> None:
    decision = evaluate_recovery_proposal(
        replace(create_case(), customer_message_count=sent, active_payment_link_id="plink_1"),
        create_message_proposal(),
        evaluated_at=NOW,
    )
    assert (decision.outcome is RecoveryPolicyOutcome.ALLOW) is allowed
    assert (RecoveryGuardrail.CONTACT_LIMIT_REACHED in decision.guardrails) is not allowed


@pytest.mark.parametrize(
    "proposal", [create_payment_link_proposal(), create_message_proposal()], ids=["link", "message"]
)
def test_a_dispute_goes_to_a_person(proposal: RecoveryActionProposal) -> None:
    decision = evaluate_recovery_proposal(
        replace(create_case(), dispute_reported=True), proposal, evaluated_at=NOW
    )
    assert decision.outcome is RecoveryPolicyOutcome.ESCALATE
    assert RecoveryGuardrail.DISPUTE_REPORTED in decision.guardrails


MONEY_SITUATIONS: tuple[dict[str, object], ...] = (
    {},
    {"payment_state": PaymentState.CAPTURED},
    {"purchase_paid": True},
    {"late_authorization_detected_at": NOW},
    {"status": RecoveryCaseStatus.CANCELLED},
    {"status": RecoveryCaseStatus.ESCALATED},
    {"recovery_attempt_count": 3},
    {"active_incident_severity": IncidentSeverity.HIGH},
    {"outage_resume_at": NOW + timedelta(minutes=5)},
    {"emergency_stops": ("global",)},
    {"emergency_stops": ("account",)},
    {"uncertain_failure_until": NOW + timedelta(hours=20)},
    {"purchase_join_pending": True},
    {"active_payment_link_id": "plink_existing"},
    {"pay_address_live": True},
    {"purchase_ended": True},
    {"purchase_amount_changed": True},
    {"customer_named_a_day": True},
    {"another_agent_until": NOW + timedelta(seconds=60)},
    {"another_agent_charge_open": True},
    {"dispute_reported": True},
    {"customer_message_open": True},
    {"payment_evidence_conflict": True},
    {"order_registration_open": True},
    {"new_order_until": NOW + timedelta(minutes=5)},
    {"customer_asked_to_stop": True},
    {"amount_minor": 250_001},
    {"currency": "USD"},
)


@pytest.mark.parametrize("situation", MONEY_SITUATIONS, ids=lambda item: next(iter(item), "free"))
def test_the_original_order_is_never_easier_than_a_link(situation: dict[str, object]) -> None:
    """Whatever stops a link stops the original order too, for the same reasons."""
    known = {field.name for field in fields(RecoveryCaseSnapshot)}
    assert set(situation) <= known
    case = replace(create_case(), **situation)  # type: ignore[arg-type]
    link = evaluate_recovery_proposal(case, create_payment_link_proposal(), evaluated_at=NOW)
    original = evaluate_recovery_proposal(case, resume_proposal(), evaluated_at=NOW)

    assert set(link.guardrails) <= set(original.guardrails)
    assert (link.outcome, bool(situation)) == (original.outcome, bool(link.guardrails))


@pytest.mark.parametrize(
    ("situation", "guardrail"),
    [
        ({"customer_contact_allowed": False}, RecoveryGuardrail.CONTACT_CONSENT_MISSING),
        ({"last_customer_contact_at": NOW}, RecoveryGuardrail.QUIET_PERIOD_ACTIVE),
        ({"customer_message_count": 2}, RecoveryGuardrail.CONTACT_LIMIT_REACHED),
    ],
)
def test_the_shop_writes_to_the_customer_so_the_rules_for_messages_hold(
    situation: dict[str, object], guardrail: RecoveryGuardrail
) -> None:
    case = replace(create_case(), **situation)  # type: ignore[arg-type]
    decision = evaluate_recovery_proposal(case, resume_proposal(), evaluated_at=NOW)
    assert decision.outcome is not RecoveryPolicyOutcome.ALLOW
    assert guardrail in decision.guardrails
