"""Who made a proposal, in words that are true for the stored record.

The pages show this text and never guess. A model is named only when its answer is stored.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from app.domain.payments.reliability import PROVIDER_API_EVIDENCE_LABEL


class DecisionSourceKind(StrEnum):
    RULES = "rules"
    FALLBACK_RULES = "fallback_rules"
    AI_PROPOSAL = "ai_proposal"
    AI_INVESTIGATION = "ai_investigation"
    AI_READING = "ai_reading"
    NO_AI_INVESTIGATION = "no_ai_investigation"
    TEST_MODE = "test_mode"


@dataclass(frozen=True, slots=True)
class DecisionSource:
    kind: DecisionSourceKind
    label: str
    detail: str
    # Only for a kind that names a model.
    provider: str | None = None
    model: str | None = None


NAMES: Final = {
    "gemini": "Gemini",
    "groq": "Groq",
    "mistral": "Mistral",
    "openai": "OpenAI",
    "recorded": "Recorded answer",
}
# An investigation without a provider is stored with one of these.
NO_PROVIDER: Final = frozenset({"deterministic_fallback", "unknown", ""})
NOBODY_WAS_ASKED: Final = "not_configured"


def provider_name(stored: str) -> str:
    return NAMES.get(stored.lower(), stored.replace("_", " ").title())


def _named(provider: str, model: str | None) -> str:
    return f"{provider_name(provider)}, {model}" if model else provider_name(provider)


def plan_source(
    *,
    planner_provider: str,
    model_name: str | None,
    fallback_used: bool | None,
    fallback_reason: str | None,
) -> DecisionSource:
    if planner_provider == "deterministic" or fallback_used:
        if fallback_reason not in {None, NOBODY_WAS_ASKED}:
            reason = str(fallback_reason).replace("_", " ")
            return DecisionSource(
                DecisionSourceKind.FALLBACK_RULES,
                "Fallback rules",
                f"An AI was asked and its answer was not used ({reason}). "
                "Fixed rules made this plan.",
            )
        return DecisionSource(
            DecisionSourceKind.RULES,
            "Decided by rules",
            "Fixed rules made this plan. No AI was asked.",
        )
    return DecisionSource(
        DecisionSourceKind.AI_PROPOSAL,
        f"Proposed by AI ({_named(planner_provider, model_name)})",
        "A model proposed this plan. Fixed rules decided whether it may happen.",
        planner_provider,
        model_name,
    )


def investigation_source(*, provider: str, model_name: str | None, status: str) -> DecisionSource:
    if provider.lower() in NO_PROVIDER:
        return DecisionSource(
            DecisionSourceKind.NO_AI_INVESTIGATION,
            "No AI investigation ran",
            "Fixed rules and stored payment facts decided everything.",
        )
    name = _named(provider, model_name)
    detail = {
        "running": f"{provider_name(provider)} has not finished yet.",
        "abstained": f"{provider_name(provider)} gave no conclusion, because the facts were "
        "too few or did not agree.",
        "fallback": f"{provider_name(provider)} gave no usable answer. Fixed rules decided.",
        "failed_safe": "A safety limit stopped the investigation. It changed nothing.",
    }.get(
        status,
        f"{provider_name(provider)} read stored facts and gave advice. It changed nothing.",
    )
    return DecisionSource(
        DecisionSourceKind.AI_INVESTIGATION,
        f"AI-assisted investigation, advice only ({name})",
        detail,
        provider,
        model_name,
    )


def razorpay_test_mode_source(evidence_source: str | None) -> DecisionSource | None:
    """Only for a payment whose Test Mode evidence was checked: signed or read by us."""
    how = {
        "signed_webhook": "Razorpay sent a signed notice.",
        PROVIDER_API_EVIDENCE_LABEL: "We asked Razorpay ourselves.",
    }.get(evidence_source or "")
    if how is None:
        return None
    return DecisionSource(DecisionSourceKind.TEST_MODE, "Razorpay Test Mode, verified", how)


def reading_source(
    *, rules: bool, receipt: Mapping[str, object] | None, failure: str | None
) -> DecisionSource:
    """Who read a customer message. The served model is named, not the one asked for."""
    if rules:
        return DecisionSource(
            DecisionSourceKind.RULES, "Read by rules", "Written rules read this message."
        )
    asked = receipt or {}
    provider = str(asked.get("provider") or "an unnamed reader")
    model = asked.get("served_model") or asked.get("requested_model")
    name = _named(provider, str(model) if model else None)
    if failure is not None:
        return DecisionSource(
            DecisionSourceKind.FALLBACK_RULES,
            "Read by rules, AI gave no usable answer",
            f"{name} was asked and gave no usable answer ({failure.replace('_', ' ')}). "
            "The written rules apply alone.",
        )
    return DecisionSource(
        DecisionSourceKind.AI_READING,
        f"Also read by AI ({name})",
        "A model read this message. It can only ask for more care, and the rules stay in force.",
        provider,
        str(model) if model else None,
    )
