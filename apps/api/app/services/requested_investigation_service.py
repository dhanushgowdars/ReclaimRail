"""One investigation of one case, because a person asked for it.

This is the only way in which a model can investigate a purchase in the product. It needs the
switch, a configured provider, an operator, and room in the daily limit. The result is advice in
shadow mode: nothing that plans, approves, pays or sends reads it.
"""

from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.db.models.recovery import RecoveryCase
from app.domain.investigation import InvestigationBudgets
from app.integrations.investigator import EvidenceInvestigatorProvider
from app.services.focused_investigation import FOCUSED
from app.services.recovery_investigator_service import (
    AskedBy,
    RecoveryInvestigationResult,
    run_shadow_investigation,
)

SessionFactory = async_sessionmaker[AsyncSession]


class InvestigationNotAvailableError(RuntimeError):
    """Switched off, or no provider is configured. Nothing was read, sent or stored."""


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


async def investigate_on_request(
    session_factory: SessionFactory,
    *,
    settings: Settings,
    provider: EvidenceInvestigatorProvider | None,
    recovery_case_id: UUID,
    requested_by: str,
    reason: str,
    requested_at: datetime,
) -> RecoveryInvestigationResult:
    """Asking again about the same evidence returns the stored investigation."""
    if not settings.recovery_investigator_on_request_enabled:
        raise InvestigationNotAvailableError("Investigations on request are switched off")
    if provider is None:
        raise InvestigationNotAvailableError("No investigator is configured")
    async with session_factory() as session:
        if await session.get(RecoveryCase, recovery_case_id) is None:
            raise InvestigatedCaseNotFoundError(str(recovery_case_id))
    return await run_shadow_investigation(
        session_factory,
        recovery_case_id=recovery_case_id,
        provider=provider,
        started_at=requested_at,
        budgets=investigation_budgets(settings),
        method=FOCUSED,
        asked=AskedBy(
            name=requested_by,
            reason=reason,
            daily_limit=settings.recovery_investigator_daily_requests,
        ),
    )
