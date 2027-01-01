"""Outages for people: what happened, why recovery waited, and which cases it concerns.

All routes only read. There is no route that approves or starts several cases together.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import AwareDatetime, BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.reviewer_access import require_reviewer_access
from app.core.config import Settings, get_settings
from app.core.database import get_database_session
from app.services.outage_hold_report import (
    OutageHoldReport,
    PeriodTooLongError,
    outage_hold_report,
)
from app.services.outage_review_service import (
    MOST_OUTAGES,
    OutageNotFoundError,
    OutageState,
    list_outages,
    load_outage_review,
)

DatabaseSessionDependency = Annotated[AsyncSession, Depends(get_database_session)]

router = APIRouter(
    prefix="/recovery/dashboard/outages",
    tags=["recovery-outages"],
    dependencies=[Depends(require_reviewer_access)],
)


class ResponseModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class OutageResponse(ResponseModel):
    id: UUID
    state: str
    pauses_recovery: bool
    evidence_kind: str
    # The words that a page has to show with it.
    label: str
    scope: str
    affects: str
    account_id: str | None
    extent: str | None
    severity: str
    currency: str
    first_detected_at: datetime
    last_bad_window_start: datetime
    last_bad_window_end: datetime
    counts_until: datetime
    ended_at: datetime | None
    ended_because: str | None
    total_attempts: int
    failed_attempts: int
    failure_rate: float
    usual_failure_rate: float
    revenue_at_risk_minor: int
    confidence: float
    reasons: list[str]


class OutageEventResponse(ResponseModel):
    sequence_number: int
    kind: str
    effect: str
    reasons: list[str]
    details: dict[str, object]
    occurred_at: datetime


class OutageWindowResponse(ResponseModel):
    window_start: datetime
    window_end: datetime
    outcome: str
    severity: str | None
    total_attempts: int
    failed_attempts: int
    failure_rate: float
    baseline_failure_rate: float | None


class ResumptionStepResponse(ResponseModel):
    step: int
    release_at: datetime
    cases: int


class OutageCaseResponse(ResponseModel):
    recovery_case_id: UUID
    purchase_id: UUID | None
    amount_minor: int
    currency: str
    status: str
    opened_at: datetime
    intervention: str | None
    hold: str | None
    holds: list[str]
    required_approval: list[str]
    reconsider_at: datetime | None
    step: int | None
    turn_at: datetime | None
    approval_id: UUID | None
    approval_expires_at: datetime | None


class OutageReviewResponse(ResponseModel):
    outage: OutageResponse
    comparison: dict[str, object] | None
    history: list[OutageEventResponse]
    windows: list[OutageWindowResponse]
    steps: list[ResumptionStepResponse]
    cases: list[OutageCaseResponse]
    case_count: int
    waiting_minor: int
    by_intervention: dict[str, int]
    by_hold: dict[str, int]
    approvals_waiting: int
    can_be_approved_together: bool


@router.get("", response_model=list[OutageResponse], summary="List outages, the newest first")
async def get_outages(
    session: DatabaseSessionDependency,
    settings: Annotated[Settings, Depends(get_settings)],
    state: OutageState = "active",
    currency: Annotated[str | None, Query(pattern=r"^[A-Za-z]{3}$")] = None,
    limit: Annotated[int, Query(ge=1, le=MOST_OUTAGES)] = 25,
) -> list[OutageResponse]:
    found = await list_outages(
        session,
        now=datetime.now(UTC),
        currency=currency or settings.incident_currency,
        state=state,
        limit=limit,
    )
    return [OutageResponse.model_validate(item) for item in found]


@router.get(
    "/holds",
    response_model=OutageHoldReport,
    summary="What the outage rule held back at one shop, from counts that change nothing",
)
async def get_outage_holds(
    session: DatabaseSessionDependency,
    account_id: Annotated[str, Query(min_length=1, max_length=128)],
    since: AwareDatetime,
    until: AwareDatetime,
) -> OutageHoldReport:
    try:
        return await outage_hold_report(
            session, account_id=account_id, since=since, until=until, now=datetime.now(UTC)
        )
    except PeriodTooLongError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error


@router.get(
    "/{incident_id}",
    response_model=OutageReviewResponse,
    summary="Read one outage, its history, its steps and every case that it concerns",
)
async def get_outage(incident_id: UUID, session: DatabaseSessionDependency) -> OutageReviewResponse:
    try:
        review = await load_outage_review(session, incident_id=incident_id, now=datetime.now(UTC))
    except OutageNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Outage not found") from error
    return OutageReviewResponse.model_validate(review)
