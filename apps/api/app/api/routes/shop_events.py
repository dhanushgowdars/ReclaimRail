"""What a person sees of endings, late payments, left checkouts and waiting steps.

Everything here is read only except closing a late payment, and that only records what was done.
"""

from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.reviewer_access import require_reviewer_access
from app.api.routes.customer_messages import DatabaseSessionDependency
from app.api.routes.recovery_approvals import (
    OperatorTokenHeader,
    SettingsDependency,
    require_operator_access,
)
from app.domain.exceptions.rules import ShadowAnswer, ShadowCounts, count
from app.services.approval_notice_store import StoredShadowAnswers
from app.services.exception_queue_service import ShadowAnswersInMemory, look_at_waiting_steps
from app.services.purchase_report_store import (
    LatePaymentConflictError,
    close_late_payment,
    list_abandoned,
    list_late_payments,
)

router = APIRouter(prefix="/recovery", tags=["recovery-operator"])
Limit = Annotated[int, Query(ge=1, le=200)]


class _View(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class WaitingStepResponse(BaseModel):
    action_id: UUID
    approval_id: UUID | None
    person_decides: bool
    agreement: str
    today_reasons: tuple[str, ...]
    exception_reasons: tuple[str, ...]
    amount_minor: int
    currency: str
    asked_at: datetime | None
    expires_at: datetime | None


class CountsResponse(BaseModel):
    steps: int
    asked_today: int
    would_be_asked: int
    agreement: dict[str, int]
    reasons: dict[str, int]


class ExceptionQueueResponse(BaseModel):
    # False: nothing is stored for the comparison. What waits now is shown either way.
    comparison_enabled: bool
    # The rule that decides who is asked. The exceptions are a second opinion without any effect.
    deciding_rule: str = "today_reasons"
    waiting: list[WaitingStepResponse]
    now: CountsResponse
    # There are more steps than were looked at, so the numbers are not the whole truth.
    incomplete: bool
    stored_since: datetime
    stored: CountsResponse


def _step(answer: ShadowAnswer) -> WaitingStepResponse:
    return WaitingStepResponse(
        action_id=answer.action_id,
        approval_id=answer.approval_id,
        person_decides=answer.person_decides,
        agreement=answer.agreement.value,
        today_reasons=answer.today_reasons,
        exception_reasons=tuple(item.value for item in answer.shadow_reasons),
        amount_minor=answer.amount_minor,
        currency=answer.currency,
        asked_at=answer.asked_at,
        expires_at=answer.expires_at,
    )


def _counts(counts: ShadowCounts) -> CountsResponse:
    return CountsResponse(
        steps=counts.steps,
        asked_today=counts.asked_today,
        would_be_asked=counts.would_be_asked,
        agreement={key.value: number for key, number in counts.agreement.items()},
        reasons={key.value: number for key, number in counts.reasons.items()},
    )


@router.get(
    "/exceptions",
    response_model=ExceptionQueueResponse,
    summary="Waiting steps, exceptions first, beside the answer of the rule that decides",
    dependencies=[Depends(require_reviewer_access)],
)
async def get_exceptions(
    session: DatabaseSessionDependency,
    settings: SettingsDependency,
    days: Annotated[int, Query(ge=1, le=31)] = 7,
) -> ExceptionQueueResponse:
    now = datetime.now(UTC)
    queue = await look_at_waiting_steps(
        session,
        # Looking at the page stores nothing.
        store=ShadowAnswersInMemory(),
        now=now,
        limit_minor=settings.recovery_approval_threshold_minor,
    )
    since = now - timedelta(days=days)
    stored = await StoredShadowAnswers(session).between(since, now)
    return ExceptionQueueResponse(
        comparison_enabled=settings.exception_shadow_enabled,
        waiting=[_step(item) for item in queue.answers],
        now=_counts(queue.counts),
        incomplete=queue.incomplete,
        stored_since=since,
        stored=_counts(count(stored)),
    )


class LatePaymentResponse(_View):
    id: UUID
    account_id: str
    purchase_number: str
    payment_id: str
    payment_state: str
    amount_minor: int
    refunded_minor: int
    currency: str
    reason: str
    noticed_at: datetime
    resolved_at: datetime | None
    resolved_by: str | None
    resolution: str | None


class LatePaymentListResponse(BaseModel):
    late_payments: list[LatePaymentResponse]


@router.get(
    "/late-payments",
    response_model=LatePaymentListResponse,
    summary="Money that arrived for a purchase the shop had ended, the oldest first",
    dependencies=[Depends(require_reviewer_access)],
)
async def get_late_payments(
    session: DatabaseSessionDependency, open_only: bool = True, limit: Limit = 50
) -> LatePaymentListResponse:
    found = await list_late_payments(session, open_only=open_only, limit=limit)
    return LatePaymentListResponse(
        late_payments=[LatePaymentResponse.model_validate(item) for item in found]
    )


class CloseLatePaymentRequest(BaseModel):
    operator_id: str = Field(min_length=1, max_length=128)
    resolution: str = Field(min_length=3, max_length=1000)


@router.post(
    "/late-payments/{late_payment_id}/close",
    response_model=LatePaymentResponse,
    summary="Record what a person did about the money. ReclaimRail itself refunds nothing",
)
async def close_one_late_payment(
    late_payment_id: UUID,
    request: CloseLatePaymentRequest,
    session: DatabaseSessionDependency,
    settings: SettingsDependency,
    access_token: OperatorTokenHeader = None,
) -> LatePaymentResponse:
    require_operator_access(settings, access_token)
    try:
        async with session.begin():
            closed = await close_late_payment(
                session,
                late_payment_id,
                operator_id=request.operator_id,
                resolution=request.resolution,
                now=datetime.now(UTC),
            )
            return LatePaymentResponse.model_validate(closed)
    except LookupError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Late payment not found") from error
    except LatePaymentConflictError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    except ValueError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error


class AbandonedCheckoutResponse(BaseModel):
    account_id: str
    purchase_number: str
    order_id: str
    amount_minor: int
    currency: str
    order_registered_at: datetime
    waited_minutes: int
    noticed_at: datetime
    later: str | None
    later_at: datetime | None


class AbandonedListResponse(BaseModel):
    enabled: bool
    # Nobody is written to. Whether that is ever allowed is a decision of the owner.
    contact: str = "none"
    checkouts: list[AbandonedCheckoutResponse]


@router.get(
    "/abandoned-checkouts",
    response_model=AbandonedListResponse,
    summary="Checkouts that were left before the first try to pay, the newest first",
    dependencies=[Depends(require_reviewer_access)],
)
async def get_abandoned_checkouts(
    session: DatabaseSessionDependency,
    settings: SettingsDependency,
    days: Annotated[int, Query(ge=1, le=90)] = 7,
    limit: Limit = 50,
) -> AbandonedListResponse:
    found = await list_abandoned(
        session, noticed_since=datetime.now(UTC) - timedelta(days=days), limit=limit
    )
    return AbandonedListResponse(
        enabled=settings.abandoned_checkout_enabled,
        checkouts=[
            AbandonedCheckoutResponse(
                account_id=item.account_id,
                purchase_number=item.purchase_number,
                order_id=item.order_id,
                amount_minor=item.amount_minor,
                currency=item.currency,
                order_registered_at=item.order_registered_at,
                waited_minutes=round(item.waited.total_seconds() / 60),
                noticed_at=item.noticed_at,
                later=item.later.value if item.later is not None else None,
                later_at=item.later_at,
            )
            for item in found
        ],
    )
