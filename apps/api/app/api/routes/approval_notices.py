"""The page behind the link of a notice: look at one approval, and decide it once (AR-06).

The link is no login. Both addresses also need the operator token, and the decision runs through
the same service, with the same locks and checks, as a decision in the list of approvals.
"""

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.routes.recovery_approvals import (
    OperatorTokenHeader,
    SettingsDependency,
    require_operator_access,
)
from app.core.config import Settings
from app.core.database import get_session_factory
from app.services.approval_notice_service import (
    LinkAnswer,
    OpenedLink,
    Question,
    load_question,
    open_link,
    take_link,
)
from app.services.approval_notice_store import StoredNotices
from app.services.outage_holds import counting_holds
from app.services.recovery_approval_service import (
    RecoveryApprovalConflictError,
    RecoveryApprovalDecision,
    RecoveryApprovalDecisionDisposition,
    RecoveryApprovalNotFoundError,
    RecoveryApprovalStateError,
    WithoutAYes,
    decide_recovery_approval,
)

router = APIRouter(prefix="/recovery/approval-notices", tags=["recovery-approvals"])
SessionFactoryDependency = Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)]


class LinkRequest(BaseModel):
    # In the body, never in the address: addresses are written to logs.
    token: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")


class LinkDecisionRequest(LinkRequest):
    decision: RecoveryApprovalDecision
    reviewer_id: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=3, max_length=1000)


class QuestionResponse(BaseModel):
    approval_id: UUID
    version: int
    amount_minor: int
    currency: str
    today_reasons: tuple[str, ...]
    exception_reasons: tuple[str, ...]
    expires_at: datetime
    # A link, an address or a message, and what a no or no answer does.
    action_type: str | None = None
    without_a_yes: WithoutAYes | None = None


class LinkResponse(BaseModel):
    answer: LinkAnswer
    question: QuestionResponse | None


def _response(opened: OpenedLink) -> LinkResponse:
    found = opened.question
    return LinkResponse(
        answer=opened.answer,
        question=QuestionResponse(
            approval_id=found.approval_id,
            version=found.version,
            amount_minor=found.amount_minor,
            currency=found.currency,
            today_reasons=found.today_reasons,
            exception_reasons=tuple(item.value for item in found.exception_reasons),
            expires_at=found.expires_at,
            action_type=found.subject.action_type,
            without_a_yes=found.subject.without_a_yes,
        )
        if found is not None
        else None,
    )


def _allowed(settings: Settings, access_token: str | None) -> None:
    require_operator_access(settings, access_token)
    if not settings.approval_notices_enabled:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Notices about approvals are switched off"
        )


class _Asks:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], settings: Settings) -> None:
        self._sessions, self._limit = sessions, settings.recovery_approval_threshold_minor

    async def __call__(self, approval_id: UUID) -> Question | None:
        async with self._sessions() as session:
            return await load_question(
                session, approval_id=approval_id, now=datetime.now(UTC), limit_minor=self._limit
            )


@router.post("/open", response_model=LinkResponse, summary="What the link asks. Uses nothing up")
async def open_notice(
    request: LinkRequest,
    settings: SettingsDependency,
    sessions: SessionFactoryDependency,
    access_token: OperatorTokenHeader = None,
) -> LinkResponse:
    _allowed(settings, access_token)
    return _response(
        await open_link(
            StoredNotices(sessions),
            request.token,
            ask=_Asks(sessions, settings),
            now=datetime.now(UTC),
        )
    )


@router.post("/decide", response_model=LinkResponse, summary="Decide once through the link")
async def decide_through_notice(
    request: LinkDecisionRequest,
    settings: SettingsDependency,
    sessions: SessionFactoryDependency,
    access_token: OperatorTokenHeader = None,
) -> LinkResponse:
    _allowed(settings, access_token)

    async def decide(question: Question) -> RecoveryApprovalDecisionDisposition:
        async with counting_holds(sessions), sessions.begin() as session:
            result = await decide_recovery_approval(
                session,
                approval_id=question.approval_id,
                decision=request.decision,
                reviewer_id=request.reviewer_id,
                reason=request.reason,
                expected_version=question.version,
                decided_at=datetime.now(UTC),
            )
            return result.disposition

    try:
        return _response(
            await take_link(
                StoredNotices(sessions),
                request.token,
                decision=request.decision,
                reviewer_id=request.reviewer_id,
                ask=_Asks(sessions, settings),
                decide=decide,
                now=datetime.now(UTC),
            )
        )
    except RecoveryApprovalNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Recovery approval not found") from error
    except RecoveryApprovalConflictError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    except (RecoveryApprovalStateError, ValueError) as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error
