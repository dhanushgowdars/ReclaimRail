from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.reviewer_access import require_reviewer_access
from app.core.database import get_database_session
from app.services.investigation_record_service import (
    InvestigationCaseNotFoundError,
    load_investigations,
)

DatabaseSessionDependency = Annotated[AsyncSession, Depends(get_database_session)]

router = APIRouter(
    prefix="/recovery/dashboard",
    tags=["recovery-investigations"],
    dependencies=[Depends(require_reviewer_access)],
)


class ResponseModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class InvestigationResponse(ResponseModel):
    id: UUID
    purchase_id: UUID | None
    status: str
    terminal_reason: str | None
    # Written by code from checked parts.
    result_summary: str | None
    result_evidence_ids: list[str]
    result_digest: str | None
    # The model's own words. Not checked as a whole.
    model_summary: str | None
    answer_problems: list[str]
    case_version: int
    truth_version: int
    evidence_version: str
    evidence_cutoff_at: datetime
    purchase_overview: dict[str, object]
    offered_tools: list[str]
    policy_decision: dict[str, object]
    provider: str | None
    model_name: str | None
    model_version: str | None
    prompt_version: str
    tool_registry_version: str
    shadow_mode: bool
    tool_call_count: int = Field(ge=0)
    max_tool_calls: int
    input_token_count: int = Field(ge=0)
    output_token_count: int = Field(ge=0)
    max_total_tokens: int
    started_at: datetime
    completed_at: datetime | None


class LookupResponse(ResponseModel):
    sequence_number: int
    tool_name: str
    arguments: dict[str, object]
    outcome: str
    evidence_ids: list[str]
    output_payload: dict[str, object]
    error_code: str | None
    started_at: datetime
    completed_at: datetime


class ModelCallResponse(ResponseModel):
    sequence_number: int
    provider: str
    requested_model: str
    returned_model: str | None
    model_version: str | None
    status: str
    failure_kind: str | None
    input_token_count: int
    output_token_count: int
    latency_ms: int
    started_at: datetime


class GapResponse(ResponseModel):
    gap_key: str
    kind: str
    subject: str
    must_be_said: bool
    wanted_evidence_ids: list[str]
    status: str


class FindingResponse(ResponseModel):
    kind: str
    says: str
    subject: str | None
    other_subject: str | None
    amount_minor: int | None
    currency: str | None
    evidence_ids: list[str]
    accepted: bool
    refusals: list[str]


class AdviceResponse(ResponseModel):
    step: str
    accepted: bool
    reasons: list[str]
    evidence_ids: list[str]
    recovery_action: str | None
    model_reason: str | None
    not_chosen: list[dict[str, str]]


class InvestigationRecordResponse(ResponseModel):
    session: InvestigationResponse
    lookups: list[LookupResponse]
    model_calls: list[ModelCallResponse]
    gaps: list[GapResponse]
    findings: list[FindingResponse]
    rules_advice: list[AdviceResponse]
    model_advice: list[AdviceResponse]


@router.get(
    "/cases/{recovery_case_id}/investigations",
    response_model=list[InvestigationRecordResponse],
    summary="Read every investigation of a case with its checked and refused parts",
)
async def get_investigations(
    recovery_case_id: UUID, session: DatabaseSessionDependency
) -> list[InvestigationRecordResponse]:
    try:
        records = await load_investigations(session, recovery_case_id=recovery_case_id)
    except InvestigationCaseNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Recovery case not found") from error
    return [InvestigationRecordResponse.model_validate(record) for record in records]
