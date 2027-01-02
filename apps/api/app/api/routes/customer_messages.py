"""Customer messages: a signed entry for shops, and the list a person works through."""

import hashlib
import hmac
import logging
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.reviewer_access import ShopQuery, require_reviewer_access
from app.api.routes.recovery_approvals import OperatorTokenHeader, require_operator_access
from app.core.config import Settings, get_settings
from app.core.database import get_database_session, get_session_factory
from app.domain.customer_messages.ai_modes import AIMode, ReaderOutcome
from app.domain.customer_messages.claims import ClaimKind
from app.domain.purchase_investigation.message_step import Step
from app.services.customer_message_limits import limits_from
from app.services.customer_message_service import (
    AskedMessages,
    IncomingCustomerMessage,
    MessageConflictError,
    MessageFinding,
    MessageLimitError,
    MessageOrder,
    UnknownPurchaseError,
    count_customer_messages,
    ingest_customer_message,
    list_customer_messages,
    resolve_customer_message,
)
from app.services.message_decision_service import (
    DecisionOrderError,
    PaymentAnswer,
    PersonsAnswer,
    decide,
    list_undecided,
    open_message,
)
from app.services.promise_runtime import consider_message

LOGGER = logging.getLogger("reclaimrail.customer-messages")
DatabaseSessionDependency = Annotated[AsyncSession, Depends(get_database_session)]
SettingsDependency = Annotated[Settings, Depends(get_settings)]

MAXIMUM_BODY_BYTES = 32_768
# How old a signed request may be. A request sent again within it is recognised by its ID.
SIGNATURE_LIFETIME = timedelta(minutes=5)
MAXIMUM_OFFSET = 10_000

merchant_router = APIRouter(prefix="/merchant", tags=["customer-messages"])
operator_router = APIRouter(prefix="/recovery/customer-messages", tags=["customer-messages"])


def message_signature(secret: str, *, account_id: str, timestamp: str, body: bytes) -> str:
    """HMAC-SHA256 over the account, the time and the exact body."""
    return hmac.new(
        secret.encode(), f"{account_id}.{timestamp}.".encode() + body, hashlib.sha256
    ).hexdigest()


async def signed_shop_body(
    request: Request,
    settings: SettingsDependency,
    account_id: Annotated[str, Header(alias="X-ReclaimRail-Account", max_length=128)] = "",
    timestamp: Annotated[str, Header(alias="X-ReclaimRail-Timestamp", max_length=20)] = "",
    signature: Annotated[str, Header(alias="X-ReclaimRail-Signature", max_length=128)] = "",
) -> tuple[str, bytes]:
    """The shop that signed this request, and its body. Every refusal looks the same."""
    if not settings.merchant_message_keys:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Signed requests from shops are not configured",
        )
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAXIMUM_BODY_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail="The request is too large"
            )
    key = settings.merchant_message_keys.get(account_id)
    expected = message_signature(
        key.get_secret_value() if key is not None else "unknown account",
        account_id=account_id,
        timestamp=timestamp,
        body=bytes(body),
    )
    # The comparison always runs, so an unknown account cannot be told from a wrong signature.
    genuine = hmac.compare_digest(expected.encode(), signature.encode()) and key is not None
    recent = (
        timestamp.isascii()
        and timestamp.isdigit()
        and abs(datetime.now(UTC).timestamp() - int(timestamp))
        <= SIGNATURE_LIFETIME.total_seconds()
    )
    if not (genuine and recent):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="The request is not signed correctly"
        )
    return account_id, bytes(body)


class CustomerMessageReceipt(BaseModel):
    status: Literal["accepted", "duplicate"]
    message_id: UUID
    contact_stopped: bool
    waits_for_person: bool


@merchant_router.post(
    "/customer-messages",
    response_model=CustomerMessageReceipt,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Hand over what a customer wrote to the shop about one purchase",
)
async def receive_customer_message(
    signed: Annotated[tuple[str, bytes], Depends(signed_shop_body)],
    response: Response,
    session: DatabaseSessionDependency,
    settings: SettingsDependency,
    sessions: Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)],
) -> CustomerMessageReceipt:
    account_id, body = signed
    try:
        message = IncomingCustomerMessage.model_validate_json(body)
    except ValidationError as error:
        # Pydantic repeats the input in its errors. Only the field names are given back.
        fields = sorted({".".join(map(str, item["loc"])) or "body" for item in error.errors()})
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Not a valid message: {', '.join(fields)}"[:300],
        ) from None
    try:
        async with session.begin():
            result = await ingest_customer_message(
                session,
                account_id=account_id,
                message=message,
                received_at=datetime.now(UTC),
                retention=timedelta(days=settings.customer_message_retention_days),
                limits=limits_from(settings),
                pause_limit=timedelta(hours=settings.customer_message_pause_hours),
                compare_with_ai=(
                    timedelta(minutes=settings.customer_message_ai_give_up_minutes)
                    if settings.customer_message_ai_mode != "off"
                    else None
                ),
                model_may_add_care=AIMode(settings.customer_message_ai_mode).adds_care,
            )
    except UnknownPurchaseError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Purchase not found. Nothing was stored; send the message again later",
        ) from error
    except MessageLimitError as error:
        wait = max(1, round((error.again_at - datetime.now(UTC)).total_seconds()))
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many messages today. Nothing was stored; this purchase is paused already",
            headers={"Retry-After": str(wait)},
        ) from error
    except MessageConflictError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)
        ) from error
    if result.duplicate:
        response.status_code = status.HTTP_200_OK
    elif settings.payment_promises_enabled:
        try:
            await consider_message(
                sessions, settings=settings, message_id=result.message_id, now=datetime.now(UTC)
            )
        except Exception as error:
            # The message is stored and the rules have acted. The worker looks at the day later.
            LOGGER.error("A named day was not looked at: %s", type(error).__name__)
    return CustomerMessageReceipt(
        status="duplicate" if result.duplicate else "accepted",
        message_id=result.message_id,
        contact_stopped=result.contact_stopped,
        waits_for_person=bool(result.review_reasons),
    )


class _View(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class ClaimResponse(_View):
    kind: str
    certainty: str
    quote: str | None
    amount_minor: int | None
    payment_reference: str | None
    verdict: str
    reason: str
    evidence_ids: list[str]


class ReadingSourceResponse(_View):
    kind: str
    label: str
    detail: str
    provider: str | None
    model: str | None


class ReadingResponse(_View):
    """What one reader saw: the rules, or an AI. With ``shadow`` its reading has no effect."""

    source: ReadingSourceResponse
    reader: str
    outcome: str
    reason: str | None
    understood: bool
    languages: list[str]
    # The quoted words stand in the stored text. The verdict is ours, from stored evidence.
    claims: list[ClaimResponse]
    shadow: bool
    refused_conclusions: int
    read_at: datetime


class AIComparisonResponse(_View):
    """What the AI said beside the rules. ``changed`` in the receipt names the care it added."""

    state: str
    reason: str | None
    attempts: int
    receipt: dict[str, object] | None


class OpenDecisionResponse(_View):
    question: Literal["read_the_message", "is_it_a_stop", "which_day"]
    because: list[str]


class DetectedResponse(_View):
    seen_by: Literal["rules", "model", "both"]
    says: str
    words: str | None
    clear: bool
    # Only our records confirm a claim about money. A model never does.
    confirmed: bool
    our_records: str
    evidence_ids: list[str]


class ExplanationResponse(_View):
    """The message in plain words for a person. Fixed sentences, chosen by code."""

    detected: list[DetectedResponse]
    uncertain: list[str]
    done: list[str]
    why_a_person: list[str]
    next_step: str
    ai: str
    # May be shown where the customer wrote. Nobody sends it.
    acknowledgement: str


class CustomerMessageResponse(_View):
    message_id: UUID
    account_id: str
    purchase_id: UUID
    recovery_case_id: UUID | None
    channel: str
    text: str | None
    removed_details: dict[str, int]
    text_deleted_after: datetime
    sent_at: datetime
    received_at: datetime
    languages: list[str]
    understood: bool
    claims: list[ClaimResponse]
    readings: list[ReadingResponse]
    contact_stopped: bool
    payment_check_requested: bool
    review_reasons: list[str]
    pause_kind: str | None
    pause_state: str
    pause_due_at: datetime | None
    pause_escalated_at: datetime | None
    ai_review_reasons: list[str]
    ai_comparison: AIComparisonResponse | None
    # Null: hidden until a person has decided about the message.
    ai_outcome: ReaderOutcome | None
    shown_after_the_decision: str | None
    needs_person: bool
    person_decides: list[OpenDecisionResponse]
    # As far as this message goes. Every other rule about contact still counts.
    contact: Literal["ended", "waits", "goes_on"]
    explanation: ExplanationResponse
    resolved_at: datetime | None
    resolved_by: str | None
    resolution: str | None


class CustomerMessageListResponse(BaseModel):
    messages: list[CustomerMessageResponse]
    # All messages that fit the question, on every page together.
    total_count: int = Field(ge=0)
    limit: int = Field(ge=1, le=100)
    offset: int = Field(ge=0, le=MAXIMUM_OFFSET)


@operator_router.get(
    "",
    response_model=CustomerMessageListResponse,
    summary="List customer messages, by default those waiting for a person, or show one",
    dependencies=[Depends(require_reviewer_access)],
)
async def get_customer_messages(
    session: DatabaseSessionDependency,
    open_only: bool = True,
    escalated_only: bool = False,
    recovery_case_id: UUID | None = None,
    message_id: UUID | None = None,
    account_id: ShopQuery = None,
    order: MessageOrder = MessageOrder.URGENT_FIRST,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=MAXIMUM_OFFSET)] = 0,
) -> CustomerMessageListResponse:
    viewed_at = datetime.now(UTC)
    asked = AskedMessages(
        open_only=open_only,
        escalated_only=escalated_only,
        recovery_case_id=recovery_case_id,
        message_id=message_id,
        account_id=account_id,
    )
    return CustomerMessageListResponse(
        messages=[
            CustomerMessageResponse.model_validate(view)
            for view in await list_customer_messages(
                session, viewed_at=viewed_at, order=order, limit=limit, offset=offset, **asked
            )
        ],
        total_count=await count_customer_messages(session, viewed_at=viewed_at, **asked),
        limit=limit,
        offset=offset,
    )


class ResolveCustomerMessageRequest(BaseModel):
    operator_id: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=3, max_length=1000)
    # Only for a message that may be a stop. Without it the message counts as read, not as harmless.
    finding: MessageFinding | None = None


@operator_router.post(
    "/{message_id}/resolve",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Record that a person has read a message, or found it harmless. A stop stays in force",
)
async def resolve_message(
    message_id: UUID,
    request: ResolveCustomerMessageRequest,
    session: DatabaseSessionDependency,
    settings: SettingsDependency,
    access_token: OperatorTokenHeader = None,
) -> None:
    require_operator_access(settings, access_token)
    try:
        async with session.begin():
            await resolve_customer_message(
                session,
                message_id=message_id,
                operator_id=request.operator_id,
                reason=request.reason,
                resolved_at=datetime.now(UTC),
                finding=request.finding,
            )
    except LookupError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Customer message not found"
        ) from error
    except MessageConflictError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)
        ) from error


# --- A person decides before they see what a model read. -----------------------------------------


class PaymentChoiceResponse(_View):
    payment_id: str
    truth: str | None
    amount_minor: int


class MessageDecisionResponse(_View):
    number: int
    meant: list[ClaimKind]
    payment_answer: PaymentAnswer
    payment_id: str | None
    step: Step
    saw_the_model_first: bool
    decided_by: str
    decided_at: datetime


class OpenedMessageResponse(_View):
    message: CustomerMessageResponse
    opened_at: datetime
    opened_by: str
    payments: list[PaymentChoiceResponse]
    decisions: list[MessageDecisionResponse]


class UndecidedListResponse(BaseModel):
    """Being asked about holds nothing back. A reading alone changes nothing either."""

    asks_people: bool
    # A possible stop comes first so that a person looks soon. Only their answer is a stop.
    effect_of_the_order: Literal["none"] = "none"
    messages: list[CustomerMessageResponse]
    total_count: int = Field(ge=0)
    limit: int = Field(ge=1, le=100)
    offset: int = Field(ge=0, le=MAXIMUM_OFFSET)


class OpenMessageRequest(BaseModel):
    operator_id: str = Field(min_length=1, max_length=128)


class DecideMessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operator_id: str = Field(min_length=1, max_length=128)
    # Empty: none of these meanings.
    meant: list[ClaimKind] = Field(max_length=len(ClaimKind))
    payment_answer: PaymentAnswer
    payment_id: str | None = Field(default=None, min_length=1, max_length=64)
    step: Step


@operator_router.get(
    "/undecided",
    response_model=UndecidedListResponse,
    summary="Messages a person was asked about and has not decided. Listing is not opening",
    dependencies=[Depends(require_reviewer_access)],
)
async def get_undecided_messages(
    session: DatabaseSessionDependency,
    settings: SettingsDependency,
    account_id: ShopQuery = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=MAXIMUM_OFFSET)] = 0,
) -> UndecidedListResponse:
    views, total = await list_undecided(
        session, account_id=account_id, viewed_at=datetime.now(UTC), limit=limit, offset=offset
    )
    return UndecidedListResponse(
        asks_people=settings.customer_message_decisions_enabled,
        messages=[CustomerMessageResponse.model_validate(view) for view in views],
        total_count=total,
        limit=limit,
        offset=offset,
    )


@operator_router.post(
    "/{message_id}/open",
    response_model=OpenedMessageResponse,
    summary="Open a message to decide about it. The first opening counts",
)
async def open_for_decision(
    message_id: UUID,
    request: OpenMessageRequest,
    session: DatabaseSessionDependency,
    settings: SettingsDependency,
    access_token: OperatorTokenHeader = None,
) -> OpenedMessageResponse:
    require_operator_access(settings, access_token)
    try:
        async with session.begin():
            opened = await open_message(
                session,
                message_id=message_id,
                operator_id=request.operator_id,
                now=datetime.now(UTC),
            )
            return OpenedMessageResponse.model_validate(opened)
    except LookupError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Customer message not found") from error
    except DecisionOrderError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    except ValueError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error


@operator_router.post(
    "/{message_id}/decision",
    response_model=MessageDecisionResponse,
    summary="Say what the customer means. Only 'stop' has an effect, and it takes effect at once",
)
async def decide_about_message(
    message_id: UUID,
    request: DecideMessageRequest,
    session: DatabaseSessionDependency,
    settings: SettingsDependency,
    access_token: OperatorTokenHeader = None,
) -> MessageDecisionResponse:
    require_operator_access(settings, access_token)
    try:
        answer = PersonsAnswer(
            meant=tuple(request.meant),
            payment_answer=request.payment_answer,
            payment_id=request.payment_id,
            step=request.step,
        )
        async with session.begin():
            decision = await decide(
                session,
                message_id=message_id,
                answer=answer,
                operator_id=request.operator_id,
                now=datetime.now(UTC),
            )
            return MessageDecisionResponse.model_validate(decision)
    except LookupError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Customer message not found") from error
    except DecisionOrderError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    except ValueError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error
