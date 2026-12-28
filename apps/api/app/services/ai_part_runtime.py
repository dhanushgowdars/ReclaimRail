"""Which reader stands behind each part of the AI here, and how far the settings let it go."""

from app.core.config import Settings
from app.domain.customer_messages.ai_modes import AIMode, AIPart
from app.integrations.recorded_answers import RecordedTransport
from app.services.customer_message_ai_service import outside_reader

# Both work with the same reading of a message, and each has its own mode.
_MESSAGES = frozenset({AIPart.MESSAGE_READER, AIPart.PROMISE_READER})


def installed_reader(part: AIPart, settings: Settings) -> str | None:
    """Its name and version. None: no reader for this part runs here, so it can only be off.

    There is no setting that leads to a provider on the network.
    """
    if part not in _MESSAGES or settings.customer_message_ai_mode == "off":
        return None
    reader = outside_reader(RecordedTransport()).reader
    return f"{reader.name}/{reader.version}"


def ceiling_of(part: AIPart, settings: Settings) -> AIMode:
    return AIMode(settings.customer_message_ai_mode) if part in _MESSAGES else AIMode.OFF
