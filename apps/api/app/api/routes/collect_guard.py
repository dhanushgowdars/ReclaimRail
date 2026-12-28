"""POST /guard/v1/collect-check: another agent of a shop asks before it collects (AR-13).

While ``RECLAIMRAIL_COLLECT_GUARD_ENABLED`` is off, the address answers 503. An agent that gets no
answer has no permission.
"""

import hashlib
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.routes.customer_messages import signed_shop_body
from app.core.config import Settings, get_settings
from app.core.database import get_guard_session_factory
from app.domain.guard.verdict import GuardAnswer, GuardReason, IntendedAction, Verdict
from app.domain.recovery.models import RecoveryChannel
from app.services.collect_guard_service import (
    CollectGuard,
    PurchaseName,
    Question,
    QuestionConflictError,
)
from app.services.guard_runtime import GuardBusyError, GuardDoor, GuardRuntime, guard_door

router = APIRouter(prefix="/guard/v1", tags=["collect-guard"])
AGENT_NAME = r"^[A-Za-z0-9][A-Za-z0-9 ._:-]{0,63}$"


class CollectQuestion(BaseModel):
    """There is no field for a name, a number or a text."""

    model_config = ConfigDict(extra="forbid")

    order_id: str | None = Field(default=None, pattern=r"^order_[A-Za-z0-9_]{1,120}$")
    purchase_number: str | None = Field(default=None, pattern=r"^[^\x00-\x1f]{1,200}$")
    intended_action: IntendedAction
    channel: RecoveryChannel | None = None
    agent: str = Field(pattern=AGENT_NAME)
    question_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9._:-]{1,128}$")

    @model_validator(mode="after")
    def is_one_question(self) -> "CollectQuestion":
        if (self.order_id is None) == (self.purchase_number is None):
            raise ValueError("Name the purchase by order_id or by purchase_number")
        if self.intended_action.reaches_the_customer and self.channel is None:
            raise ValueError("Name the channel of the message")
        return self

    def of(self, account_id: str) -> Question:
        return Question(
            account_id=account_id,
            agent=self.agent,
            purchase=PurchaseName(self.order_id, self.purchase_number),
            action=self.intended_action,
            channel=self.channel,
            question_id=self.question_id,
        )


class RouteResponse(BaseModel):
    kind: Literal["existing_order"]
    order_id: str
    make_no_new_order: Literal[True]


class CollectAnswer(BaseModel):
    verdict: Verdict
    reason: GuardReason
    details: list[str]
    truth_version: int | None
    evidence_digest: str | None
    answered_at: datetime
    # Nothing may be done with this answer from then on.
    valid_until: datetime
    try_again_at: datetime | None
    safe_route: RouteResponse | None
    rules_version: str
    # We see the orders we know. A payment on any other stays invisible to this answer.
    visibility: str

    @classmethod
    def of(cls, answer: GuardAnswer) -> "CollectAnswer":
        route = answer.route
        return cls(
            verdict=answer.verdict,
            reason=answer.reason,
            details=list(answer.details),
            truth_version=answer.truth_version,
            evidence_digest=answer.evidence_digest,
            answered_at=answer.answered_at,
            valid_until=answer.valid_until,
            try_again_at=answer.try_again_at,
            safe_route=(
                RouteResponse(
                    kind="existing_order", order_id=route.order_id, make_no_new_order=True
                )
                if route is not None
                else None
            ),
            rules_version=answer.rules_version,
            visibility=answer.visibility,
        )


def wrong_fields(error: ValidationError, form: type[BaseModel]) -> str:
    """Names of our own fields only. An unknown name was written by the caller, like a value."""
    found = {str(item["loc"][0]) if item["loc"] else "body" for item in error.errors()}
    known = {*form.model_fields, "body"}
    return ", ".join(sorted({name if name in known else "unknown_field" for name in found}))


Sessions = Annotated[async_sessionmaker[AsyncSession], Depends(get_guard_session_factory)]
SettingsDependency = Annotated[Settings, Depends(get_settings)]
# Counts one question. Seconds to wait when it was one too many.
CountQuestion = Callable[[str], Awaitable[int | None]]


def get_collect_guard(settings: SettingsDependency, sessions: Sessions) -> CollectGuard:
    if not settings.collect_guard_enabled:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "The question about collecting is switched off"
        )
    return GuardRuntime.of(settings, session_factory=sessions).guard


def get_question_counter(settings: SettingsDependency, sessions: Sessions) -> CountQuestion:
    return GuardRuntime.of(settings, session_factory=sessions).over_the_limit


def _id_of(asked: CollectQuestion, signature: str) -> str | None:
    """Without an ID the signature names the question.

    Whoever sends a request again that somebody else signed then gets the same answer. It is no
    new "allow", and it uses up nothing of the shop's questions for the day.
    """
    if asked.question_id is not None or not signature:
        return asked.question_id
    return f"signed:{hashlib.sha256(signature.encode()).hexdigest()}"


@router.post(
    "/collect-check",
    response_model=CollectAnswer,
    summary="May another agent collect for this purchase now? Nothing is changed by asking",
)
async def may_i_collect(
    signed: Annotated[tuple[str, bytes], Depends(signed_shop_body)],
    guard: Annotated[CollectGuard, Depends(get_collect_guard)],
    count: Annotated[CountQuestion, Depends(get_question_counter)],
    door: Annotated[GuardDoor, Depends(guard_door)],
    signature: Annotated[str, Header(alias="X-ReclaimRail-Signature", max_length=128)] = "",
) -> CollectAnswer:
    account_id, body = signed
    try:
        asked = CollectQuestion.model_validate_json(body)
    except ValidationError as error:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Not a valid question: {wrong_fields(error, CollectQuestion)}",
        ) from None
    question = replace(asked.of(account_id), question_id=_id_of(asked, signature))
    try:
        async with door.enter(account_id):
            wait = None if await guard.was_asked(question) else await count(account_id)
            if wait is None:
                return CollectAnswer.of(await guard.ask(question))
    except QuestionConflictError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    except GuardBusyError:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Too many questions at once. No answer is no permission",
            headers={"Retry-After": "1"},
        ) from None
    raise HTTPException(
        status.HTTP_429_TOO_MANY_REQUESTS,
        "Too many questions today. No answer is no permission",
        headers={"Retry-After": str(wait)},
    )
