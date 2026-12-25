from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.reviewer_access import require_reviewer_access
from app.api.routes.recovery_approvals import OperatorTokenHeader, require_operator_access
from app.core.config import Settings, get_settings
from app.core.database import get_database_session, get_session_factory
from app.integrations.groq import create_groq_evidence_investigator
from app.integrations.investigator import EvidenceInvestigatorProvider
from app.services.investigation_record_service import (
    InvestigationCaseNotFoundError,
    load_investigations,
)
from app.services.recovery_investigator_service import DailyInvestigationLimitError
from app.services.requested_investigation_service import (
    InvestigatedCaseNotFoundError,
    InvestigationNotAvailableError,
    investigate_on_request,
)

DatabaseSessionDependency = Annotated[AsyncSession, Depends(get_database_session)]

router = APIRouter(
    prefix="/recovery/dashboard",
    tags=["recovery-investigations"],
    dependencies=[Depends(require_reviewer_access)],
)
request_router = APIRouter(prefix="/recovery", tags=["recovery-investigations"])
SettingsDependency = Annotated[Settings, Depends(get_settings)]


def get_investigator(settings: SettingsDependency) -> EvidenceInvestigatorProvider | None:
    return create_groq_evidence_investigator(settings)


InvestigatorDependency = Annotated[EvidenceInvestigatorProvider | None, Depends(get_investigator)]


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
    # What rules had connected before a model was asked.
    evidence_connections: list[dict[str, object]]
    started_by: str
    requested_by: str | None
    request_reason: str | None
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
    # "code" for what is read in any case, "model" for what the model asked for.
    read_by: str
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


class InvestigationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    requested_by: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=3, max_length=500)


class InvestigationStartedResponse(BaseModel):
    investigation_id: UUID
    status: str
    terminal_reason: str
    result_summary: str | None
    # Advice only. No action, approval or payment follows from it.
    shadow_mode: bool = True


@request_router.post(
    "/cases/{recovery_case_id}/investigations",
    response_model=InvestigationStartedResponse,
    summary="Ask for one investigation of a case; needs the operator and the switch",
)
async def request_investigation(
    recovery_case_id: UUID,
    request: InvestigationRequest,
    settings: SettingsDependency,
    investigator: InvestigatorDependency,
    operator_token: OperatorTokenHeader = None,
) -> InvestigationStartedResponse:
    require_operator_access(settings, operator_token)
    try:
        result = await investigate_on_request(
            get_session_factory(),
            settings=settings,
            provider=investigator,
            recovery_case_id=recovery_case_id,
            requested_by=request.requested_by,
            reason=request.reason,
            requested_at=datetime.now(UTC),
        )
    except InvestigationNotAvailableError as error:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(error)) from error
    except InvestigatedCaseNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Recovery case not found") from error
    except DailyInvestigationLimitError as error:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, str(error)) from error
    return InvestigationStartedResponse(
        investigation_id=result.session_id,
        status=result.status.value,
        terminal_reason=result.terminal_reason,
        result_summary=result.result_summary,
    )
