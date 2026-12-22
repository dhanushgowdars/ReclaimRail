from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.investigation import InvestigationToolOutcome
from app.services.recovery_investigation_tools import (
    TOOL_SPECS,
    InvestigationToolRejectedError,
    _redact,
    execute_investigation_tool,
    public_tool_catalog,
)

CASE_ID = UUID("91000000-0000-0000-0000-000000000001")
NOW = datetime(2026, 9, 25, 12, tzinfo=UTC)


def test_registry_is_versioned_read_only_and_has_strict_input_schemas() -> None:
    assert len(TOOL_SPECS) == 11
    catalog = public_tool_catalog()
    assert all(item["read_only"] is True for item in catalog)
    assert all(item["input_schema"]["additionalProperties"] is False for item in catalog)


def test_recursive_redaction_removes_sensitive_values() -> None:
    redacted = _redact(
        {
            "email": "person@example.test",
            "nested": {"phone_number": "+910000000000", "state": "failed"},
        },
    )
    assert redacted == {
        "email": "[REDACTED]",
        "nested": {"phone_number": "[REDACTED]", "state": "failed"},
    }


@pytest.mark.asyncio
async def test_tool_rejects_unknown_tool_cross_case_and_extra_arguments() -> None:
    session = AsyncMock(spec=AsyncSession)
    with pytest.raises(InvestigationToolRejectedError, match="allow-list"):
        await execute_investigation_tool(
            session,
            recovery_case_id=CASE_ID,
            evidence_cutoff_at=NOW,
            tool_name="create_payment_link",
            arguments={"case_id": str(CASE_ID)},
        )

    with pytest.raises(InvestigationToolRejectedError, match="do not belong"):
        await execute_investigation_tool(
            session,
            recovery_case_id=CASE_ID,
            evidence_cutoff_at=NOW,
            tool_name="get_truth_snapshot",
            arguments={"case_id": "92000000-0000-0000-0000-000000000001"},
        )

    with pytest.raises(InvestigationToolRejectedError, match="arguments"):
        await execute_investigation_tool(
            session,
            recovery_case_id=CASE_ID,
            evidence_cutoff_at=NOW,
            tool_name="get_truth_snapshot",
            arguments={"case_id": str(CASE_ID), "write": True},
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tool_name",
    [
        "get_provider_payment",
        "get_provider_order",
        "get_verified_webhooks",
        "get_internal_payment",
        "get_recovery_history",
        "get_payment_link_status",
    ],
)
async def test_ledger_backed_tools_return_only_stored_evidence(tool_name: str) -> None:
    recovery_case = MagicMock()
    recovery_case.id = CASE_ID
    recovery_case.payment_attempt_id = UUID("91000000-0000-0000-0000-000000000020")
    case_result = MagicMock()
    case_result.scalar_one_or_none.return_value = recovery_case

    evidence = MagicMock()
    evidence.id = UUID("91000000-0000-0000-0000-000000000021")
    evidence.source = "verified_webhook"
    evidence.fact_name = "payment.status"
    evidence.fact_value = "failed"
    evidence.event_at = NOW
    evidence.observed_at = NOW
    evidence.fresh_until = None
    evidence.verified = True
    evidence.signature_verified = True
    evidence.reliability = "authoritative"
    evidence.unavailable_reason = None
    evidence.normalized_fields = {"status": "failed", "email": "hidden@example.test"}
    evidence_result = MagicMock()
    evidence_result.scalars.return_value.all.return_value = [evidence]

    session = AsyncMock(spec=AsyncSession)
    session.execute.side_effect = [case_result, evidence_result]

    observation = await execute_investigation_tool(
        session,
        recovery_case_id=CASE_ID,
        evidence_cutoff_at=NOW,
        tool_name=tool_name,
        arguments={"case_id": str(CASE_ID)},
    )

    assert observation.outcome is InvestigationToolOutcome.SUCCEEDED
    assert observation.evidence_ids == (str(evidence.id),)
    assert observation.payload["observations"][0]["normalized_fields"]["email"] == "[REDACTED]"


@pytest.mark.asyncio
async def test_truth_route_and_contact_tools_return_case_owned_records() -> None:
    recovery_case = MagicMock()
    recovery_case.id = CASE_ID
    recovery_case.version = 4
    recovery_case.payment_attempt_id = UUID("91000000-0000-0000-0000-000000000030")
    recovery_case.source_incident_id = UUID("91000000-0000-0000-0000-000000000031")
    recovery_case.customer_contact_allowed = True
    case_result = MagicMock()
    case_result.scalar_one_or_none.return_value = recovery_case

    truth = MagicMock()
    truth.id = UUID("91000000-0000-0000-0000-000000000032")
    truth.version = 3
    truth.state = "payment_failed"
    truth.evidence_refs = ["ev-1"]
    truth.conflict_codes = []
    truth.resolved_at = NOW
    truth.resolver_version = "payment-truth-v1"
    truth_result = MagicMock()
    truth_result.scalar_one_or_none.return_value = truth

    incident = MagicMock()
    incident.id = recovery_case.source_incident_id
    incident.status = "active"
    incident.severity = "high"
    incident.scope = "payment_method"
    incident.dimension_value = "upi"
    incident.last_detected_at = NOW
    incident_result = MagicMock()
    incident_result.scalar_one_or_none.return_value = incident

    session = AsyncMock(spec=AsyncSession)
    session.execute.side_effect = [
        case_result,
        truth_result,
        case_result,
        incident_result,
        case_result,
    ]

    truth_observation = await execute_investigation_tool(
        session,
        recovery_case_id=CASE_ID,
        evidence_cutoff_at=NOW,
        tool_name="get_truth_snapshot",
        arguments={"case_id": str(CASE_ID)},
    )
    route_observation = await execute_investigation_tool(
        session,
        recovery_case_id=CASE_ID,
        evidence_cutoff_at=NOW,
        tool_name="get_route_health",
        arguments={"case_id": str(CASE_ID)},
    )
    contact_observation = await execute_investigation_tool(
        session,
        recovery_case_id=CASE_ID,
        evidence_cutoff_at=NOW,
        tool_name="get_customer_contact_capabilities",
        arguments={"case_id": str(CASE_ID)},
    )

    assert truth_observation.payload["state"] == "payment_failed"
    assert route_observation.payload["severity"] == "high"
    assert contact_observation.payload == {
        "contact_permitted": True,
        "raw_contact_data_exposed": False,
    }


@pytest.mark.asyncio
async def test_policy_tool_exposes_capabilities_not_a_decision() -> None:
    recovery_case = MagicMock()
    recovery_case.id = CASE_ID
    recovery_case.version = 4
    recovery_case.recovery_attempt_count = 1
    recovery_case.amount_minor = 125_00
    recovery_case.currency = "INR"
    recovery_case.customer_contact_allowed = False
    result = MagicMock()
    result.scalar_one_or_none.return_value = recovery_case
    session = AsyncMock(spec=AsyncSession)
    session.execute.return_value = result

    observation = await execute_investigation_tool(
        session,
        recovery_case_id=CASE_ID,
        evidence_cutoff_at=NOW,
        tool_name="get_merchant_policy_summary",
        arguments={"case_id": str(CASE_ID)},
    )

    assert observation.outcome is InvestigationToolOutcome.SUCCEEDED
    assert observation.payload["ai_can_authorize"] is False
    assert observation.payload["provider_mutation_allowed"] is False
    assert observation.payload["recovery_attempt_capacity_available"] is True
    assert observation.payload["amount_within_automatic_boundary"] is True
    assert observation.payload["exact_policy_thresholds_redacted"] is True
    assert "maximum_recovery_attempts" not in observation.payload
    assert "automatic_amount_limit_minor" not in observation.payload
    assert "decision" not in observation.payload


@pytest.mark.asyncio
async def test_similar_outcomes_are_account_scoped_aggregated_and_identifier_free() -> None:
    recovery_case = MagicMock()
    recovery_case.id = CASE_ID
    recovery_case.payment_attempt_id = UUID("91000000-0000-0000-0000-000000000010")

    case_result = MagicMock()
    case_result.scalar_one_or_none.return_value = recovery_case
    aggregate_result = MagicMock()
    aggregate_result.one.return_value = (8, 5, 1, 2)

    attempt = MagicMock()
    attempt.account_id = "acct_test_scope"
    attempt.currency = "INR"
    attempt.method = "upi"

    session = AsyncMock(spec=AsyncSession)
    session.execute.side_effect = [case_result, aggregate_result]
    session.get.return_value = attempt

    observation = await execute_investigation_tool(
        session,
        recovery_case_id=CASE_ID,
        evidence_cutoff_at=NOW,
        tool_name="get_similar_outcomes",
        arguments={"case_id": str(CASE_ID)},
    )

    assert observation.outcome is InvestigationToolOutcome.SUCCEEDED
    assert observation.payload["scope"] == "same_account_currency_payment_method"
    assert observation.payload["cohort_size"] == 8
    assert observation.payload["recovered_count"] == 5
    assert observation.payload["contains_case_or_customer_identifiers"] is False
    assert observation.evidence_ids[0].startswith("derived:similar-outcomes:")


@pytest.mark.asyncio
async def test_similar_outcomes_fail_closed_without_account_scope() -> None:
    recovery_case = MagicMock()
    recovery_case.id = CASE_ID
    recovery_case.payment_attempt_id = UUID("91000000-0000-0000-0000-000000000011")
    case_result = MagicMock()
    case_result.scalar_one_or_none.return_value = recovery_case
    attempt = MagicMock()
    attempt.account_id = None

    session = AsyncMock(spec=AsyncSession)
    session.execute.return_value = case_result
    session.get.return_value = attempt

    observation = await execute_investigation_tool(
        session,
        recovery_case_id=CASE_ID,
        evidence_cutoff_at=NOW,
        tool_name="get_similar_outcomes",
        arguments={"case_id": str(CASE_ID)},
    )

    assert observation.outcome is InvestigationToolOutcome.UNAVAILABLE
    assert observation.payload["reason"] == "account_scope_unavailable"
