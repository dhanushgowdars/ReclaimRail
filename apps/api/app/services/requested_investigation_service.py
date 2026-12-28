"""One investigation of one case, because a person asked for it.

This is the only way in which a model can investigate a purchase in the product. It needs the
switch, a configured provider, an operator, and room in the daily limit. The result is advice in
shadow mode: nothing that plans, approves, pays or sends reads it.

The shop also has to have the part switched on (contracts, section 43). A provider on the network
needs the mode shadow, and that needs a budget that the owner approved. None has passed, so no
request reaches one today. Off means that nobody is asked, also in the middle of an investigation.
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.db.models.investigation import (
    RecoveryInvestigationProviderAttempt,
    RecoveryInvestigationSession,
)
from app.db.models.payment import PaymentAttempt
from app.db.models.recovery import RecoveryCase
from app.domain.customer_messages.ai_modes import AIMode, AIPart, AnswerFate, PartMode
from app.domain.investigation import (
    InvestigationBudgets,
    InvestigationStatus,
    InvestigatorProviderResponse,
)
from app.integrations.focused_investigation_task import FOCUSED_PROMPT_VERSION
from app.integrations.investigator import EvidenceInvestigatorProvider
from app.integrations.recorded_answers import RECORDED_PROVIDER
from app.services.customer_message_ai_modes import (
    AIModes,
    AnswerRecord,
    Gates,
    no_gate_has_passed,
)
from app.services.focused_investigation import FOCUSED
from app.services.payment_promise_store import StoredModes
from app.services.recovery_investigator_service import (
    AskedBy,
    RecoveryInvestigationResult,
    run_shadow_investigation,
)

LOGGER = logging.getLogger("reclaimrail.requested-investigation")
PART = AIPart.PURCHASE_INVESTIGATOR
SessionFactory = async_sessionmaker[AsyncSession]


class InvestigationNotAvailableError(RuntimeError):
    """Switched off here or for this shop, or no provider is configured. Nothing was sent."""


class InvestigatedCaseNotFoundError(LookupError):
    pass


def investigation_budgets(settings: Settings) -> InvestigationBudgets:
    return InvestigationBudgets(
        max_tool_calls=settings.recovery_investigator_max_tool_calls,
        max_model_retries=settings.recovery_investigator_max_model_retries,
        max_total_tokens=settings.recovery_investigator_max_total_tokens,
        max_duration=timedelta(seconds=settings.recovery_investigator_max_duration_seconds),
        retry_base_seconds=settings.recovery_investigator_retry_base_seconds,
        retry_max_seconds=settings.recovery_investigator_retry_max_seconds,
        retry_jitter_ratio=settings.recovery_investigator_retry_jitter_ratio,
    )


def investigator_version(provider: EvidenceInvestigatorProvider) -> str:
    """What a mode is given to. Another model or another instruction has to earn its own."""
    model = getattr(provider, "model_name", "unknown")
    return f"{provider.provider_name}/{model}/{FOCUSED_PROMPT_VERSION}"[:200]


def investigator_ceiling(
    settings: Settings, provider: EvidenceInvestigatorProvider | None
) -> AIMode:
    """How far the settings let this part go. Never live: its answers are advice."""
    if provider is None or not settings.recovery_investigator_on_request_enabled:
        return AIMode.OFF
    return AIMode.RECORDED if provider.provider_name == RECORDED_PROVIDER else AIMode.SHADOW


# The answer came and could not be used, or no answer came within what the model may use up.
_REFUSED = frozenset(
    {
        "conclusion_refused",
        "invalid_model_citation",
        "malformed_model_output",
        "tool_budget_exhausted",
        "token_budget_exhausted",
        "tool_request_rejected",
    }
)


def fate_of_investigation(status: InvestigationStatus, reason: str) -> AnswerFate:
    """An abstention is a proper answer. For an outage, a time limit, a failed lookup or evidence
    that changed in between, the model is not to blame."""
    if status in {InvestigationStatus.COMPLETED, InvestigationStatus.ABSTAINED}:
        return AnswerFate.USED
    return AnswerFate.REFUSED if reason in _REFUSED else AnswerFate.NO_ANSWER


class SwitchedOffError(RuntimeError):
    """The mode changed before a turn. The investigation keeps this name as its reason."""


@dataclass
class _WhileSwitchedOn:
    """Asks for the mode again before every turn, so that "off" ends a running investigation.

    That investigation is over for its evidence: the next request returns it as it is. New evidence
    gives a new one.
    """

    provider: EvidenceInvestigatorProvider
    switch: "_Switch"
    began: PartMode
    provider_name: str = field(init=False)
    model_name: str = field(init=False)

    def __post_init__(self) -> None:
        self.provider_name = self.provider.provider_name
        self.model_name = str(getattr(self.provider, "model_name", "unknown"))

    async def next_turn(self, request: dict[str, object]) -> InvestigatorProviderResponse:
        now = await self.switch.mode()
        if (now.mode, now.version) != (self.began.mode, self.began.version):
            raise SwitchedOffError("Switched off or changed in the meantime")
        return await self.provider.next_turn(request)


@dataclass(frozen=True, slots=True)
class _Switch:
    session_factory: SessionFactory
    account_id: str
    reader_version: str
    ceiling: AIMode
    gates: Gates

    async def mode(self) -> PartMode:
        async with self.session_factory() as session:
            return await AIModes(
                StoredModes(session), ceiling=self.ceiling, gates=self.gates
            ).current(self.account_id, PART, reader_version=self.reader_version)


async def investigate_on_request(
    session_factory: SessionFactory,
    *,
    settings: Settings,
    provider: EvidenceInvestigatorProvider | None,
    recovery_case_id: UUID,
    requested_by: str,
    reason: str,
    requested_at: datetime,
    gates: Gates = no_gate_has_passed,
) -> RecoveryInvestigationResult:
    """Asking again about the same evidence returns the stored investigation."""
    if not settings.recovery_investigator_on_request_enabled:
        raise InvestigationNotAvailableError("Investigations on request are switched off")
    if provider is None:
        raise InvestigationNotAvailableError("No investigator is configured")
    async with session_factory() as session:
        recovery_case = await session.get(RecoveryCase, recovery_case_id)
        if recovery_case is None:
            raise InvestigatedCaseNotFoundError(str(recovery_case_id))
        attempt = await session.get_one(PaymentAttempt, recovery_case.payment_attempt_id)
        account_id = attempt.account_id
    if account_id is None:
        raise InvestigationNotAvailableError("This purchase belongs to no known shop")
    ceiling = investigator_ceiling(settings, provider)
    switch = _Switch(session_factory, account_id, investigator_version(provider), ceiling, gates)
    began = await switch.mode()
    # Recorded answers need "recorded", a provider on the network needs "shadow". No other fits.
    if began.mode is not ceiling:
        raise InvestigationNotAvailableError("The investigator is off for this shop")
    result = await run_shadow_investigation(
        session_factory,
        recovery_case_id=recovery_case_id,
        provider=_WhileSwitchedOn(provider, switch, began),
        started_at=requested_at,
        budgets=investigation_budgets(settings),
        method=FOCUSED,
        asked=AskedBy(
            name=requested_by,
            reason=reason,
            daily_limit=settings.recovery_investigator_daily_requests,
        ),
    )
    try:
        await _note_the_answer(session_factory, result=result, account_id=account_id, began=began)
    except Exception as error:
        # The investigation is stored. The next request for it notes the answer.
        LOGGER.error("The fate of an answer was not kept: %s", type(error).__name__)
    return result


async def _note_the_answer(
    session_factory: SessionFactory,
    *,
    result: RecoveryInvestigationResult,
    account_id: str,
    began: PartMode,
) -> None:
    if result.status is InvestigationStatus.RUNNING:
        return
    async with session_factory.begin() as session:
        asked = await session.scalar(
            select(func.count())
            .select_from(RecoveryInvestigationProviderAttempt)
            .where(RecoveryInvestigationProviderAttempt.session_id == result.session_id)
        )
        stored = await session.get_one(RecoveryInvestigationSession, result.session_id)
        if asked and result.terminal_reason.endswith(SwitchedOffError.__name__):
            # The turn that found the mode off has a row as well. Nobody was asked for it.
            asked -= 1
        # An investigation from before this mode belongs to no mode that we know.
        if not asked or (began.changed_at is not None and stored.started_at < began.changed_at):
            return
        await AIModes(StoredModes(session)).answered(
            AnswerRecord(
                call_id=f"investigation:{result.session_id}",
                account_id=account_id,
                part=PART,
                mode=began.mode,
                mode_version=began.version,
                fate=fate_of_investigation(result.status, result.terminal_reason),
                reason=result.terminal_reason[:200],
                answered_at=stored.completed_at or stored.started_at,
            )
        )
