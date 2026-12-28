"""Which reader stands behind each part of the AI here, and how far the settings let it go."""

from app.core.config import Settings
from app.domain.customer_messages.ai_modes import AIMode, AIPart
from app.integrations.groq import create_groq_evidence_investigator
from app.integrations.investigator import EvidenceInvestigatorProvider
from app.integrations.recorded_answers import RecordedTransport
from app.services import payment_intelligence, shadow_diagnosis
from app.services.customer_message_ai_service import outside_reader
from app.services.requested_investigation_service import (
    investigator_ceiling,
    investigator_version,
)


def _investigator(settings: Settings) -> EvidenceInvestigatorProvider | None:
    try:
        return create_groq_evidence_investigator(settings)
    except ValueError:
        return None  # A model that nobody reviewed for this task. It runs nowhere.


def installed_reader(part: AIPart, settings: Settings) -> str | None:
    """Its name and version. None: no reader for this part runs here, so it can only be off.

    Only the investigator has a provider on the network. Naming it here asks nobody.
    """
    if part is AIPart.PURCHASE_INVESTIGATOR:
        investigator = _investigator(settings)
        return investigator_version(investigator) if investigator is not None else None
    if part is AIPart.FAILURE_EXPLANATION:
        explaining = payment_intelligence.reader_of(settings)
        return shadow_diagnosis.version_of(explaining) if explaining is not None else None
    # Both work with the same reading of a message, and each has its own mode.
    if settings.customer_message_ai_mode == "off":
        return None
    reader = outside_reader(RecordedTransport()).reader
    return f"{reader.name}/{reader.version}"


def ceiling_of(part: AIPart, settings: Settings) -> AIMode:
    if part is AIPart.PURCHASE_INVESTIGATOR:
        return investigator_ceiling(settings, _investigator(settings))
    if part is AIPart.FAILURE_EXPLANATION:
        return shadow_diagnosis.explanation_ceiling(settings)
    return AIMode(settings.customer_message_ai_mode)


def has_use_of(part: AIPart, mode: AIMode, settings: Settings) -> bool:
    """Whether this part does anything in this mode here. The investigator has no saved answers in
    the product, so "recorded" would look switched on and nothing would run."""
    return not (
        part is AIPart.PURCHASE_INVESTIGATOR
        and mode is AIMode.RECORDED
        and ceiling_of(part, settings) is not AIMode.RECORDED
    )
