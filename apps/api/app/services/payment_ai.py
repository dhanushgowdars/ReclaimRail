"""The two parts of the AI beside the rules for payments: who would be asked, and for what.

The explanation of a failure asks from a step of the incident worker (`shadow_diagnosis.py`), the
strategist right before a plan (`decision_intelligence.py`). Both ask only through a `Desk`
(`provider_requests.py`). Both are off by default, refused in production and without a Test Mode
key, and closed by a gate that nobody has passed.
"""

import logging
from collections.abc import Callable
from typing import Final

import httpx2
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.domain.customer_messages.ai_modes import AIPart
from app.integrations.sequence_diagnosis_task import PROMPT_VERSION
from app.integrations.strategist_task import STRATEGIST_PROMPT_VERSION
from app.services.customer_message_ai_modes import Gates, ModeStore, no_gate_has_passed
from app.services.customer_message_limits import limits_from
from app.services.payment_promise_store import StoredModes
from app.services.provider_requests import Desk, connection_to

LOGGER = logging.getLogger("reclaimrail.payment-ai")
_INSTRUCTIONS: Final = {
    AIPart.FAILURE_EXPLANATION: PROMPT_VERSION,
    AIPart.RECOVERY_STRATEGIST: STRATEGIST_PROMPT_VERSION,
}


def part_version(provider: str, model: str, instructions: str) -> str:
    """What a mode and a gate are given to. Another model or another instruction has to earn its
    own."""
    return f"{provider}/{model}/{instructions}"[:200]


def _is_on(settings: Settings, part: AIPart) -> bool:
    if part is AIPart.FAILURE_EXPLANATION:
        return settings.payment_diagnosis_model == "shadow"
    return part is AIPart.RECOVERY_STRATEGIST and settings.recovery_strategist_mode == "shadow"


def asked_version(settings: Settings, part: AIPart) -> str | None:
    """Who would be asked. None: the part does not ask, or the settings do not fit together."""
    if not _is_on(settings, part) or settings.payment_ai_problems():
        return None
    return part_version(
        str(settings.payment_ai_provider), str(settings.payment_ai_model), _INSTRUCTIONS[part]
    )


def desk_of(
    settings: Settings,
    part: AIPart,
    *,
    gates: Gates = no_gate_has_passed,
    modes: Callable[[AsyncSession], ModeStore] = StoredModes,
    http: httpx2.AsyncBaseTransport | None = None,
) -> Desk | None:
    """None: the rules work alone. A desk is no permission: with the gates of today every question
    of it is refused before it leaves. ``gates``, ``modes`` and ``http`` are for tests."""
    if not _is_on(settings, part):
        return None
    version = asked_version(settings, part)
    if version is None:
        LOGGER.error("%s stays off: %s", part.value, "; ".join(settings.payment_ai_problems()))
        return None
    return Desk(
        part,
        version,
        connection_to(
            settings.payment_ai_provider,
            settings.payment_ai_model,
            settings.ai_provider_keys(),
            max_output_tokens=settings.payment_ai_max_output_tokens,
            timeout_seconds=settings.payment_ai_timeout_seconds,
            http=http,
        ),
        limits=limits_from(settings),
        max_output_tokens=settings.payment_ai_max_output_tokens,
        seconds=settings.payment_ai_timeout_seconds,
        gates=gates,
        modes=modes,
    )
