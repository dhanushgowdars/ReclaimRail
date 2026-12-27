"""What was known before each plan, and what the shadow can say. For people who check, read only."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.reviewer_access import require_reviewer_access
from app.core.config import Settings, get_settings
from app.core.database import get_database_session
from app.db.models.intelligence import DecisionLook
from app.db.models.recovery import RecoveryAgentRun, RecoveryCase
from app.services.commercial_measurement_service import measure_shop
from app.services.learning_activation import learning_blockers

LISTED = 50

router = APIRouter(
    prefix="/recovery/dashboard",
    tags=["recovery-intelligence"],
    dependencies=[Depends(require_reviewer_access)],
)
DatabaseSessionDependency = Annotated[AsyncSession, Depends(get_database_session)]


class LookResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    # Also the ID of the plan that followed, if one was finished.
    id: UUID
    plan_exists: bool
    decided_for: datetime
    looked_at: datetime
    diagnosis: str
    diagnosis_id: UUID | None
    cause: str
    cause_is_certain: bool
    outage: str
    outages: list[dict[str, Any]]
    outage_pauses: bool
    strategy: str
    options: list[str]
    policy_answer: str | None
    decided_by: str
    problems: list[str]
    took_ms: int


class BlockerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    code: str
    says: str
    who: str


class MeasurementResponse(BaseModel):
    measurement: dict[str, Any]
    # Why no choice of the shadow may decide yet.
    blockers: list[BlockerResponse]


@router.get(
    "/cases/{recovery_case_id}/looks",
    response_model=list[LookResponse],
    summary="Read what was known right before each plan of a case",
)
async def get_looks(
    recovery_case_id: UUID, session: DatabaseSessionDependency
) -> list[LookResponse]:
    if await session.get(RecoveryCase, recovery_case_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Recovery case not found")
    rows = await session.execute(
        select(DecisionLook, RecoveryAgentRun.id)
        .outerjoin(RecoveryAgentRun, RecoveryAgentRun.id == DecisionLook.id)
        .where(DecisionLook.recovery_case_id == recovery_case_id)
        .order_by(DecisionLook.looked_at.desc(), DecisionLook.id)
        .limit(LISTED)
    )
    return [
        LookResponse.model_validate(
            {
                name: getattr(look, name)
                for name in LookResponse.model_fields
                if name != "plan_exists"
            }
            | {"plan_exists": plan is not None}
        )
        for look, plan in rows.tuples()
    ]


@router.get(
    "/commercial-measurement",
    response_model=MeasurementResponse,
    summary="Count what the shadow drew and followed, and say what blocks it from deciding",
)
async def get_commercial_measurement(
    session: DatabaseSessionDependency, settings: Annotated[Settings, Depends(get_settings)]
) -> MeasurementResponse:
    account_id = (settings.razorpay_account_id or "").strip()
    if not account_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "No shop is set up")
    measured = await measure_shop(session, account_id, as_of=datetime.now(UTC))
    return MeasurementResponse(
        measurement=measured.as_record(),
        blockers=[
            BlockerResponse.model_validate(item)
            for item in learning_blockers(
                measured, lookup_enabled=settings.missing_payment_lookup_enabled
            )
        ],
    )
