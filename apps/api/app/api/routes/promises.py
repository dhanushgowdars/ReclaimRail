"""Promised days, stops that only a reading noticed, and the mode of each part of the AI.

A person decides here. What an AI read is shown and has no effect of its own.
"""

from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import case, or_, select

from app.api.reviewer_access import require_reviewer_access
from app.api.routes.approval_notices import SessionFactoryDependency
from app.api.routes.customer_messages import DatabaseSessionDependency
from app.api.routes.recovery_approvals import (
    OperatorTokenHeader,
    SettingsDependency,
    require_operator_access,
)
from app.core.config import Settings
from app.db.models.customer_message import CustomerMessage
from app.db.models.payment_promise import AIPartModeRecord, PaymentPromiseRecord
from app.domain.customer_messages.ai_modes import AIMode, AIPart, PartMode, missing_gates
from app.domain.promises.promise import Promise, PromiseState
from app.evaluation.missed_stops.__main__ import saved_results
from app.evaluation.missed_stops.product import count_in_product
from app.services.ai_part_runtime import ceiling_of, has_use_of, installed_reader
from app.services.blind_messages import HIDDEN_REASON, blind, is_blind
from app.services.customer_message_ai_modes import (
    AIModes,
    ModeConflictError,
    ModeRefusedError,
    no_gate_has_passed,
)
from app.services.noticed_stop_service import (
    NoticedStopConflictError,
    list_noticed_stops,
    review_noticed_stop,
)
from app.services.payment_promise_service import PromiseConflictError, UnknownPromiseError
from app.services.payment_promise_store import StoredModes, promise_of
from app.services.promise_runtime import look_at_the_case_now, promises_of

router = APIRouter(prefix="/recovery", tags=["promises"])
Limit = Annotated[int, Query(ge=1, le=100)]
_FOR_A_PERSON = (PromiseState.NEEDS_PERSON.value, PromiseState.PROPOSED.value)


class PromiseResponse(BaseModel):
    promise_id: UUID
    account_id: str
    purchase_id: UUID
    message_id: UUID
    state: str
    reason: str
    # Beside "needs_person" and "proposed" only a suggestion.
    day: date | None
    due_at: datetime | None
    # True: contact about this purchase waits for it now.
    holds_contact: bool
    # What only a reading without effect saw, such as a stop. Look at the message first.
    noticed: str | None
    text: str | None
    sent_at: datetime
    created_at: datetime
    decided_by: str | None
    version: int


class PromiseListResponse(BaseModel):
    enabled: bool
    promises: list[PromiseResponse]


def _promise(promise: Promise, text: str | None, *, blind: bool) -> PromiseResponse:
    # Readings can be why it waits, and the day can be theirs.
    hidden = blind and promise.state is PromiseState.NEEDS_PERSON
    return PromiseResponse(
        promise_id=promise.promise_id,
        account_id=promise.account_id,
        purchase_id=promise.purchase_id,
        message_id=promise.message_id,
        state=promise.state.value,
        reason=HIDDEN_REASON if hidden else promise.reason.value,
        day=None if hidden else promise.day,
        due_at=None if hidden else promise.due_at,
        holds_contact=promise.holds,
        # Shown after a person has decided about the message.
        noticed=promise.noticed.value if promise.noticed is not None and not blind else None,
        text=text,
        sent_at=promise.sent_at,
        created_at=promise.created_at,
        decided_by=promise.decided_by,
        version=promise.version,
    )


@router.get(
    "/promises",
    response_model=PromiseListResponse,
    summary="Days that customers named for paying, by default those that wait for a person",
    dependencies=[Depends(require_reviewer_access)],
)
async def get_promises(
    session: DatabaseSessionDependency,
    settings: SettingsDependency,
    open_only: bool = True,
    limit: Limit = 50,
) -> PromiseListResponse:
    hidden = blind()
    query = (
        select(PaymentPromiseRecord, CustomerMessage.text, CustomerMessage.text_expires_at, hidden)
        .join(CustomerMessage, CustomerMessage.id == PaymentPromiseRecord.message_id)
        # Only a model read this day, so the day itself would tell.
        .where(or_(~hidden, PaymentPromiseRecord.state != PromiseState.PROPOSED.value))
        .order_by(
            # A noticed stop, dispute or payment first: it is what must not wait.
            case((PaymentPromiseRecord.noticed.is_not(None) & ~hidden, 0), else_=1),
            PaymentPromiseRecord.created_at,
            PaymentPromiseRecord.promise_id,
        )
        .limit(limit)
    )
    if open_only:
        query = query.where(PaymentPromiseRecord.state.in_(_FOR_A_PERSON))
    now = datetime.now(UTC)
    return PromiseListResponse(
        enabled=settings.payment_promises_enabled,
        promises=[
            _promise(promise_of(row), text if until > now else None, blind=is_hidden)
            for row, text, until, is_hidden in (await session.execute(query)).tuples()
        ],
    )


class PromiseDecisionRequest(BaseModel):
    account_id: str = Field(min_length=1, max_length=128)
    expected_version: int = Field(ge=1)
    # The day until which contact waits. None: the person sees no promise.
    day: date | None
    operator_id: str = Field(min_length=1, max_length=128)


@router.post(
    "/promises/{promise_id}/decision",
    response_model=PromiseResponse,
    summary="Confirm a day, set another one, or say that there is no promise",
)
async def decide_promise(
    promise_id: UUID,
    request: PromiseDecisionRequest,
    settings: SettingsDependency,
    sessions: SessionFactoryDependency,
    access_token: OperatorTokenHeader = None,
) -> PromiseResponse:
    require_operator_access(settings, access_token)
    try:
        promise = await promises_of(sessions, settings).decide(
            promise_id,
            account_id=request.account_id,
            expected_version=request.expected_version,
            day=request.day,
            operator_id=request.operator_id,
            now=datetime.now(UTC),
        )
    except UnknownPromiseError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error
    except PromiseConflictError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    except ValueError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error
    if not promise.holds:
        await look_at_the_case_now(sessions, purchase_id=promise.purchase_id, now=datetime.now(UTC))
    async with sessions() as session:
        is_hidden = await is_blind(session, promise.message_id)
    return _promise(promise, None, blind=is_hidden)


# --- Stops that only a reading noticed. ---------------------------------------------------------


class StopReviewResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    decision: Literal["stop", "no_stop"]
    reviewed_by: str
    note: str
    reviewed_at: datetime


class NoticedStopResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    message_id: UUID
    account_id: str
    purchase_id: UUID
    channel: str
    text: str | None
    sent_at: datetime
    received_at: datetime
    seen_by: tuple[str, ...]
    review: StopReviewResponse | None


class NoticedStopListResponse(BaseModel):
    # Contact goes on until a person says "stop": a reading alone changes nothing.
    effect_before_review: str = "none"
    noticed_stops: list[NoticedStopResponse]


@router.get(
    "/noticed-stops",
    response_model=NoticedStopListResponse,
    summary="Messages in which only an AI reading saw a stop, the oldest first",
    dependencies=[Depends(require_reviewer_access)],
)
async def get_noticed_stops(
    session: DatabaseSessionDependency, open_only: bool = True, limit: Limit = 50
) -> NoticedStopListResponse:
    found = await list_noticed_stops(
        session, open_only=open_only, now=datetime.now(UTC), limit=limit
    )
    return NoticedStopListResponse(
        noticed_stops=[NoticedStopResponse.model_validate(item) for item in found]
    )


class StopReviewRequest(BaseModel):
    decision: Literal["stop", "no_stop"]
    operator_id: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=3, max_length=1000)


@router.post(
    "/noticed-stops/{message_id}/review",
    response_model=StopReviewResponse,
    summary="Say whether the customer asked for silence. 'Stop' takes effect at once",
)
async def review_stop(
    message_id: UUID,
    request: StopReviewRequest,
    session: DatabaseSessionDependency,
    settings: SettingsDependency,
    access_token: OperatorTokenHeader = None,
) -> StopReviewResponse:
    require_operator_access(settings, access_token)
    try:
        async with session.begin():
            review = await review_noticed_stop(
                session,
                message_id=message_id,
                decision=request.decision,
                operator_id=request.operator_id,
                note=request.reason,
                now=datetime.now(UTC),
            )
            return StopReviewResponse.model_validate(review)
    except LookupError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Customer message not found") from error
    except NoticedStopConflictError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    except ValueError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error


class MissedStopsResponse(BaseModel):
    """How many customers asked for silence and were not heard. The page for it is Stage 4."""

    account_id: str
    # "measured" needs enough messages that people outside the project wrote and labelled.
    status: Literal["not_enough_yet", "measured"]
    # From our records of this shop: at least so many, never the true share.
    in_this_shop: dict[str, Any]
    # Each saved run by its file name, about invented messages. Never edited, never added together.
    saved_results: dict[str, Any]


@router.get(
    "/missed-stops",
    response_model=MissedStopsResponse,
    summary="Stops that the rules missed: what this shop's records show, and every saved result",
    dependencies=[Depends(require_reviewer_access)],
)
async def get_missed_stops(
    session: DatabaseSessionDependency,
    settings: SettingsDependency,
    account_id: Annotated[str, Query(min_length=1, max_length=64)],
    days: Annotated[int, Query(ge=1, le=92)] = 30,
) -> MissedStopsResponse:
    if account_id not in settings.merchant_message_keys:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "There is no such shop")
    until = datetime.now(UTC)
    saved = saved_results()
    # Only a run on messages of other people has "stops" and can be enough.
    enough = any(item.get("stops", {}).get("status") == "measured" for item in saved.values())
    return MissedStopsResponse(
        account_id=account_id,
        status="measured" if enough else "not_enough_yet",
        in_this_shop=await count_in_product(
            session, account_id=account_id, since=until - timedelta(days=days), until=until
        ),
        saved_results=saved,
    )


# --- Modes. -------------------------------------------------------------------------------------


class ModeResponse(BaseModel):
    account_id: str
    part: AIPart
    # What a person chose, and what holds now under the settings, gates and open notices.
    chosen: AIMode
    in_force: AIMode
    ceiling: AIMode
    reader_version: str | None
    # What has to pass before this part may have an effect.
    missing_for_live: tuple[str, ...]
    open_notice: str | None
    changed_at: datetime | None
    changed_by: str | None
    reason: str
    version: int


class ModeListResponse(BaseModel):
    modes: list[ModeResponse]


async def _mode(modes: AIModes, stored: PartMode, settings: Settings) -> ModeResponse:
    reader = installed_reader(stored.part, settings)
    in_force = AIMode.OFF
    if reader is not None and stored.part is AIPart.MESSAGE_READER:
        in_force = await modes.of_the_message_reader(stored.account_id, reader_version=reader)
    elif reader is not None:
        held = await modes.current(stored.account_id, stored.part, reader_version=reader)
        in_force = held.mode if has_use_of(stored.part, held.mode, settings) else AIMode.OFF
    return ModeResponse(
        account_id=stored.account_id,
        part=stored.part,
        chosen=stored.mode,
        in_force=in_force,
        ceiling=ceiling_of(stored.part, settings),
        reader_version=reader,
        missing_for_live=tuple(
            gate.value
            for gate in missing_gates(
                AIMode.LIVE,
                part=stored.part,
                reader_version=reader or "",
                passed=no_gate_has_passed(stored.part),
            )
        ),
        open_notice=stored.open_notice,
        changed_at=stored.changed_at,
        changed_by=stored.changed_by,
        reason=stored.reason,
        version=stored.version,
    )


@router.get(
    "/ai-modes",
    response_model=ModeListResponse,
    summary="What each part of the AI may do at each shop",
    dependencies=[Depends(require_reviewer_access)],
)
async def get_modes(
    session: DatabaseSessionDependency, settings: SettingsDependency
) -> ModeListResponse:
    chosen = await session.scalars(select(AIPartModeRecord.account_id).distinct())
    accounts = sorted({*settings.merchant_message_keys, *chosen})
    store = StoredModes(session)
    return ModeListResponse(
        modes=[
            await _mode(
                AIModes(store, ceiling=ceiling_of(part, settings)),
                await store.get(account, part) or PartMode(account, part),
                settings,
            )
            for account in accounts
            for part in AIPart
        ]
    )


class ChangeModeRequest(BaseModel):
    account_id: str = Field(min_length=1, max_length=128)
    mode: AIMode
    expected_version: int = Field(ge=0)
    operator_id: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=3, max_length=1000)


class CloseModeNoticeRequest(BaseModel):
    account_id: str = Field(min_length=1, max_length=128)
    expected_version: int = Field(ge=1)
    operator_id: str = Field(min_length=1, max_length=128)


@router.post(
    "/ai-modes/{part}",
    response_model=ModeResponse,
    summary="Change one part at one shop. A mode whose gates have not passed is refused",
)
async def change_mode(
    part: AIPart,
    request: ChangeModeRequest,
    session: DatabaseSessionDependency,
    settings: SettingsDependency,
    access_token: OperatorTokenHeader = None,
) -> ModeResponse:
    require_operator_access(settings, access_token)
    reader = installed_reader(part, settings)
    if request.mode is not AIMode.OFF and reader is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "No reader for this part is switched on here")
    if not has_use_of(part, request.mode, settings):
        raise HTTPException(status.HTTP_409_CONFLICT, "This part has no saved answers here")
    if request.account_id not in settings.merchant_message_keys:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "There is no such shop")
    try:
        async with session.begin():
            modes = AIModes(StoredModes(session), ceiling=ceiling_of(part, settings))
            changed = await modes.set_mode(
                request.account_id,
                part,
                request.mode,
                reader_version=reader or "none",
                expected_version=request.expected_version,
                by=request.operator_id,
                reason=request.reason,
                now=datetime.now(UTC),
            )
            return await _mode(modes, changed, settings)
    except (ModeConflictError, ModeRefusedError) as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    except ValueError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error


@router.post(
    "/ai-modes/{part}/close-notice",
    response_model=ModeResponse,
    summary="Record that a person looked at why a part was sent back",
)
async def close_mode_notice(
    part: AIPart,
    request: CloseModeNoticeRequest,
    session: DatabaseSessionDependency,
    settings: SettingsDependency,
    access_token: OperatorTokenHeader = None,
) -> ModeResponse:
    require_operator_access(settings, access_token)
    try:
        async with session.begin():
            modes = AIModes(StoredModes(session), ceiling=ceiling_of(part, settings))
            changed = await modes.close_notice(
                request.account_id,
                part,
                expected_version=request.expected_version,
                by=request.operator_id,
                now=datetime.now(UTC),
            )
            return await _mode(modes, changed, settings)
    except ModeConflictError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    except ValueError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error
