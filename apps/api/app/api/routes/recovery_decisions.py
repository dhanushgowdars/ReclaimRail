from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.reviewer_access import require_reviewer_access
from app.core.config import Settings, get_settings
from app.core.database import get_database_session
from app.services.blind_messages import advice_without_readings, blind_messages_of_case
from app.services.recovery_decision_service import (
    DecisionCaseNotFoundError,
    load_decision_report,
    load_decisions,
)

DatabaseSessionDependency = Annotated[AsyncSession, Depends(get_database_session)]

router = APIRouter(
    prefix="/recovery/dashboard",
    tags=["recovery-decisions"],
    dependencies=[Depends(require_reviewer_access)],
)


class ResponseModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class AlternativeResponse(BaseModel):
    intervention: str
    # Why it was not chosen.
    reasons: list[str]


class DecisionResponse(ResponseModel):
    id: UUID
    sequence_number: int
    noticed_by: str
    intervention: str
    reasons: list[str]
    evidence_ids: list[str]
    hold: str | None
    holds: list[str]
    alternatives: list[AlternativeResponse]
    uncertainty: list[str]
    required_approval: list[str]
    recovery_action: str | None
    reconsider_at: datetime | None
    reconsider_when: list[str]
    # Four sources, kept apart.
    verified_facts: dict[str, object]
    customer_claims: list[dict[str, object]]
    ai_advice: dict[str, object]
    # Which records belong together, who vouches for each, and what stays uncertain.
    evidence_connections: list[dict[str, object]]
    policy_answers: dict[str, object]
    evidence_version: str
    basis_sha256: str
    rules_version: str
    case_version: int
    agent_run_id: UUID | None
    decided_at: datetime
    last_confirmed_at: datetime
    confirmed_count: int
    plans_avoided: int
    ended_at: datetime | None


class DecisionHistoryResponse(ResponseModel):
    # Whether the newest decision would be the same on the evidence of this moment.
    still_holds: bool | None
    decisions: list[DecisionResponse]


class HoldTotalsResponse(ResponseModel):
    cases: int
    hours: float
    ended_unpaid_cases: int
    ended_unpaid_minor: int


class DecisionReportResponse(ResponseModel):
    since: datetime
    until: datetime
    currency: str
    cases: int
    decisions: int
    truncated: bool
    interventions: dict[str, int]
    holds: dict[str, HoldTotalsResponse]
    person_reasons: dict[str, int]
    approval_reasons: dict[str, int]
    approvals_expired: int
    language_only_cases: int
    language_only_shadow: dict[str, int]
    ai_contribution: dict[str, int]
    repeated_plans_avoided: int
    outages: dict[str, list[UUID]]


@router.get(
    "/cases/{recovery_case_id}/decisions",
    response_model=DecisionHistoryResponse,
    summary="Read why a case was recovered, held, handed to a person or left alone",
)
async def get_decisions(
    recovery_case_id: UUID,
    session: DatabaseSessionDependency,
    settings: Annotated[Settings, Depends(get_settings)],
) -> DecisionHistoryResponse:
    try:
        history = await load_decisions(
            session,
            recovery_case_id=recovery_case_id,
            viewed_at=datetime.now(UTC),
            contact_hours=settings.contact_hours,
        )
    except DecisionCaseNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Recovery case not found") from error
    shown = DecisionHistoryResponse.model_validate(history)
    if await blind_messages_of_case(session, recovery_case_id):
        for decision in shown.decisions:
            decision.ai_advice = advice_without_readings(decision.ai_advice)
    return shown


@router.get(
    "/decision-report",
    response_model=DecisionReportResponse,
    summary="Count what holds recovery, for how long, and why people are asked",
)
async def get_decision_report(
    session: DatabaseSessionDependency,
    days: Annotated[int, Query(ge=1, le=90)] = 7,
    currency: Annotated[str, Query(pattern="^[A-Z]{3}$")] = "INR",
) -> DecisionReportResponse:
    until = datetime.now(UTC)
    report = await load_decision_report(
        session, since=until - timedelta(days=days), until=until, currency=currency
    )
    return DecisionReportResponse.model_validate(report)
