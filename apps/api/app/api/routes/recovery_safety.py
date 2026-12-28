"""Emergency stops, the per-purchase safety view, and links nobody could confirm."""

from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.reviewer_access import require_reviewer_access
from app.api.routes.recovery_approvals import OperatorTokenHeader, require_operator_access
from app.core.config import Settings, get_settings
from app.core.database import get_database_session
from app.domain.recovery import RecoveryChannel
from app.services.contact_permission_service import (
    ContactAnswerError,
    contact_key,
    record_operator_answer,
)
from app.services.recovery_action_executor import (
    RecoveryActionNotExecutableError,
    RecoveryActionNotFoundError,
    UnconfirmedLinkDecision,
    decide_unconfirmed_payment_link,
)
from app.services.recovery_purchase_view import (
    RecoveryPurchaseNotFoundError,
    load_recovery_purchase_view,
)
from app.services.recovery_stop_service import (
    RecoveryStopConflictError,
    RecoveryStopNotFoundError,
    activate_recovery_stop,
    list_recovery_stops,
    release_recovery_stop,
)

DatabaseSessionDependency = Annotated[AsyncSession, Depends(get_database_session)]
SettingsDependency = Annotated[Settings, Depends(get_settings)]

router = APIRouter(prefix="/recovery", tags=["recovery-safety"])


class _View(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class RecoveryStopResponse(_View):
    stop_id: UUID = Field(validation_alias="id")
    scope: str
    account_id: str | None
    reason: str
    activated_by: str
    activated_at: datetime
    release_reason: str | None
    released_by: str | None
    released_at: datetime | None


class RecoveryStopListResponse(BaseModel):
    stops: list[RecoveryStopResponse]


class ActivateRecoveryStopRequest(BaseModel):
    account_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        description="One Razorpay account, or leave out to stop recovery everywhere",
    )
    operator_id: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=3, max_length=1000)


class ReleaseRecoveryStopRequest(BaseModel):
    operator_id: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=3, max_length=1000)


class UnconfirmedLinkDecisionRequest(BaseModel):
    decision: UnconfirmedLinkDecision
    operator_id: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=3, max_length=1000)


class UnconfirmedLinkDecisionResponse(BaseModel):
    recovery_action_id: UUID
    status: str


class PurchaseAttemptResponse(_View):
    provider_payment_id: str
    provider_order_id: str | None
    state: str
    amount_minor: int
    refunded_minor: int
    refund_started_minor: int
    refund_unclear_minor: int
    payment_method: str | None
    created_at: datetime
    failure_reason: str | None
    failure_kind: str | None
    started_recovery: bool
    made_on_recovery_link: bool
    checks: str | None
    last_checked_at: datetime | None
    next_check_at: datetime | None


class PurchaseApprovalResponse(_View):
    approval_id: UUID
    recovery_action_id: UUID
    status: str
    usable: bool
    not_usable_reason: str | None
    changes: list[dict[str, object]]
    valid_until: datetime
    decided_by: str | None
    decided_at: datetime | None
    decision_reason: str | None


class UnconfirmedLinkResponse(_View):
    recovery_action_id: UUID
    unconfirmed_since: datetime | None
    empty_searches: int
    next_search_at: datetime | None
    needs_person: bool


class LinkRetryResponse(_View):
    recovery_action_id: UUID
    refusals: int
    since: datetime
    next_try_at: datetime | None
    needs_person: bool


class ReminderResponse(_View):
    status: str
    due_at: datetime | None
    reason: str | None
    sent_at: datetime | None


class ContactAnswerResponse(_View):
    decision: str
    channel: str | None
    source: str
    evidence: str
    recorded_by: str
    recorded_at: datetime


class ContactResponse(_View):
    allowed: bool
    payment_lab: bool
    waiting_for_permission_until: datetime | None
    messages_sent: int
    messages_allowed: int
    answers: list[ContactAnswerResponse]
    reminder: ReminderResponse | None


class ContactAnswerRequest(BaseModel):
    decision: Literal["granted", "withdrawn"]
    channel: Literal["sms", "email"] | None = Field(
        default=None,
        description="Needed for a yes. A stop always covers every channel.",
    )
    operator_id: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=3, max_length=1000)


class ContactAnswerRecorded(BaseModel):
    recovery_case_id: UUID
    decision: str


class RegisteredOrderResponse(_View):
    registration_id: UUID
    provider_order_id: str
    status: str
    open: bool
    needs_person: bool
    review_reason: str | None
    check_problem: str | None
    registered_at: datetime
    verified_at: datetime | None
    payments_checked_at: datetime | None
    next_check_at: datetime | None
    payment_known: bool


class RecoveryPurchaseResponse(_View):
    purchase_id: UUID
    purchase_reference: str
    reference_type: str
    status: str
    amount_minor: int
    currency: str
    order_count: int
    unregistered_order_count: int
    order_visibility: str
    registered_orders: list[RegisteredOrderResponse]
    new_order_until: datetime | None
    join_pending: bool
    paid_payment_id: str | None
    paid_source: str | None
    extra_payment_id: str | None
    possible_double_payment: bool
    recovery_attempts_used: int
    recovery_attempts_allowed: int
    stop_reasons: list[str]
    uncertain_failure_until: datetime | None
    link_withdrawal_reason: str | None
    attempts: list[PurchaseAttemptResponse]
    approvals: list[PurchaseApprovalResponse]
    unconfirmed_link: UnconfirmedLinkResponse | None
    link_retry: LinkRetryResponse | None
    contact: ContactResponse


@router.get(
    "/dashboard/cases/{recovery_case_id}/purchase",
    response_model=RecoveryPurchaseResponse,
    summary="Show every payment, stop reason and approval for a case's purchase",
    dependencies=[Depends(require_reviewer_access)],
)
async def get_recovery_purchase(
    recovery_case_id: UUID,
    session: DatabaseSessionDependency,
) -> RecoveryPurchaseResponse:
    try:
        view = await load_recovery_purchase_view(
            session,
            recovery_case_id=recovery_case_id,
            viewed_at=datetime.now(UTC),
        )
    except RecoveryPurchaseNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Recovery purchase not found",
        ) from error
    return RecoveryPurchaseResponse.model_validate(view)


@router.get(
    "/stops",
    response_model=RecoveryStopListResponse,
    summary="List emergency stops, active ones first",
    dependencies=[Depends(require_reviewer_access)],
)
async def get_recovery_stops(session: DatabaseSessionDependency) -> RecoveryStopListResponse:
    return RecoveryStopListResponse(
        stops=[
            RecoveryStopResponse.model_validate(stop) for stop in await list_recovery_stops(session)
        ],
    )


@router.post(
    "/stops",
    response_model=RecoveryStopResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Pause new links and messages everywhere or for one account",
)
async def activate_stop(
    request: ActivateRecoveryStopRequest,
    session: DatabaseSessionDependency,
    settings: SettingsDependency,
    access_token: OperatorTokenHeader = None,
) -> RecoveryStopResponse:
    require_operator_access(settings, access_token)
    try:
        async with session.begin():
            stop = await activate_recovery_stop(
                session,
                account_id=request.account_id,
                reason=request.reason,
                activated_by=request.operator_id,
                activated_at=datetime.now(UTC),
            )
            return RecoveryStopResponse.model_validate(stop)
    except RecoveryStopConflictError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(error),
        ) from error


@router.post(
    "/stops/{stop_id}/release",
    response_model=RecoveryStopResponse,
    summary="Release an emergency stop",
)
async def release_stop(
    stop_id: UUID,
    request: ReleaseRecoveryStopRequest,
    session: DatabaseSessionDependency,
    settings: SettingsDependency,
    access_token: OperatorTokenHeader = None,
) -> RecoveryStopResponse:
    require_operator_access(settings, access_token)
    try:
        async with session.begin():
            stop = await release_recovery_stop(
                session,
                stop_id=stop_id,
                reason=request.reason,
                released_by=request.operator_id,
                released_at=datetime.now(UTC),
            )
            return RecoveryStopResponse.model_validate(stop)
    except RecoveryStopNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Recovery stop not found",
        ) from error
    except RecoveryStopConflictError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(error),
        ) from error


@router.post(
    "/actions/{recovery_action_id}/unconfirmed-link",
    response_model=UnconfirmedLinkDecisionResponse,
    summary="Record what a person found about a link Razorpay never confirmed",
)
async def decide_unconfirmed_link(
    recovery_action_id: UUID,
    request: UnconfirmedLinkDecisionRequest,
    session: DatabaseSessionDependency,
    settings: SettingsDependency,
    access_token: OperatorTokenHeader = None,
) -> UnconfirmedLinkDecisionResponse:
    require_operator_access(settings, access_token)
    try:
        async with session.begin():
            action = await decide_unconfirmed_payment_link(
                session,
                action_id=recovery_action_id,
                decision=request.decision,
                operator_id=request.operator_id,
                reason=request.reason,
                decided_at=datetime.now(UTC),
                maximum_attempts=settings.recovery_action_max_attempts,
            )
            return UnconfirmedLinkDecisionResponse(
                recovery_action_id=action.id,
                status=action.status,
            )
    except RecoveryActionNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Recovery action not found",
        ) from error
    except RecoveryActionNotExecutableError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(error),
        ) from error


@router.post(
    "/cases/{recovery_case_id}/contact-permission",
    response_model=ContactAnswerRecorded,
    status_code=status.HTTP_201_CREATED,
    summary="Record that a customer said stop, or agreed to be contacted",
)
async def record_contact_answer(
    recovery_case_id: UUID,
    request: ContactAnswerRequest,
    session: DatabaseSessionDependency,
    settings: SettingsDependency,
    access_token: OperatorTokenHeader = None,
) -> ContactAnswerRecorded:
    require_operator_access(settings, access_token)
    try:
        async with session.begin():
            await record_operator_answer(
                session,
                recovery_case_id=recovery_case_id,
                granted=request.decision == "granted",
                channel=RecoveryChannel(request.channel) if request.channel else None,
                operator_id=request.operator_id,
                reason=request.reason,
                recorded_at=datetime.now(UTC),
                key=contact_key(settings),
            )
    except LookupError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Recovery case not found",
        ) from error
    except ContactAnswerError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    return ContactAnswerRecorded(recovery_case_id=recovery_case_id, decision=request.decision)
