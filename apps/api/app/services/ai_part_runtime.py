"""Which reader stands behind each part of the AI here, and how far the settings let it go."""

from app.core.config import Settings
from app.domain.customer_messages.ai_modes import MAY_ASSIST, AIMode, AIPart, lower_of
from app.integrations.groq import create_groq_evidence_investigator
from app.integrations.investigator import EvidenceInvestigatorProvider
from app.services import payment_intelligence, shadow_diagnosis
from app.services.customer_message_ai_service import reader_from
from app.services.payment_ai import asked_version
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

    Naming a provider here asks nobody.
    """
    if part is AIPart.PURCHASE_INVESTIGATOR:
        investigator = _investigator(settings)
        return investigator_version(investigator) if investigator is not None else None
    if part is AIPart.RECOVERY_STRATEGIST:
        return asked_version(settings, part)
    if part is AIPart.FAILURE_EXPLANATION:
        explaining = payment_intelligence.reader_of(settings)
        if explaining is not None:
            return shadow_diagnosis.version_of(explaining)
        return asked_version(settings, part)
    # Both work with the same reading of a message, and each has its own mode.
    reader = reader_from(settings)
    return reader.version if reader is not None else None


def ceiling_of(part: AIPart, settings: Settings) -> AIMode:
    if part is AIPart.PURCHASE_INVESTIGATOR:
        return investigator_ceiling(settings, _investigator(settings))
    if part is AIPart.FAILURE_EXPLANATION:
        return shadow_diagnosis.explanation_ceiling(settings)
    if part is AIPart.RECOVERY_STRATEGIST:
        return AIMode(settings.recovery_strategist_mode)
    allowed = AIMode(settings.customer_message_ai_mode)
    # Both parts share the setting. Only the reader of messages can assist.
    return allowed if part in MAY_ASSIST else lower_of(allowed, AIMode.SHADOW)


def has_use_of(part: AIPart, mode: AIMode, settings: Settings) -> bool:
    """Whether this part does anything in this mode here. A part whose reader asks a provider has
    no saved answers, so "recorded" would look switched on and nothing would run."""
    return mode is not AIMode.RECORDED or not ceiling_of(part, settings).asks_a_provider
