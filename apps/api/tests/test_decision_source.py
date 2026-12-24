"""Each label is true for the stored record and names a model only when one answered."""

import pytest

from app.services.decision_source import (
    DecisionSourceKind,
    investigation_source,
    plan_source,
    razorpay_test_mode_source,
)

Kind = DecisionSourceKind


def test_a_plan_without_any_ai_says_so() -> None:
    for reason in ("not_configured", None):
        source = plan_source(
            planner_provider="deterministic",
            model_name=None,
            fallback_used=True,
            fallback_reason=reason,
        )
        assert (source.kind, source.label) == (Kind.RULES, "Decided by rules")
        assert "No AI was asked" in source.detail
        assert (source.provider, source.model) == (None, None)


@pytest.mark.parametrize("provider", ["deterministic", "gemini"])
def test_an_unused_answer_is_a_fallback_with_its_reason(provider: str) -> None:
    source = plan_source(
        planner_provider=provider,
        model_name="gemini-x",
        fallback_used=True,
        fallback_reason="policy_conflict",
    )
    assert (source.kind, source.label) == (Kind.FALLBACK_RULES, "Fallback rules")
    assert "policy conflict" in source.detail


def test_an_older_gemini_plan_keeps_its_true_label() -> None:
    source = plan_source(
        planner_provider="gemini", model_name="gemini-x", fallback_used=False, fallback_reason=None
    )
    assert (source.kind, source.label) == (Kind.AI_PROPOSAL, "Proposed by AI (Gemini, gemini-x)")


@pytest.mark.parametrize(
    "status", ["running", "completed", "abstained", "fallback", "failed_safe", "new_status"]
)
def test_a_groq_investigation_says_groq(status: str) -> None:
    source = investigation_source(provider="groq", model_name="model-x", status=status)
    assert source.kind is Kind.AI_INVESTIGATION
    assert source.label == "AI-assisted investigation, advice only (Groq, model-x)"
    assert "Gemini" not in source.label + source.detail


def test_no_provider_means_no_investigation() -> None:
    for provider in ("deterministic_fallback", "unknown", ""):
        source = investigation_source(provider=provider, model_name=None, status="fallback")
        assert source.label == "No AI investigation ran"


def test_only_checked_evidence_is_called_razorpay_test_mode_source() -> None:
    for source in ("signed_webhook", "razorpay_api_verification"):
        found = razorpay_test_mode_source(source)
        assert found is not None and found.label == "Razorpay Test Mode, verified"
    for source in (None, "", "controlled_synthetic", "browser"):
        assert razorpay_test_mode_source(source) is None
