"""A "stop" that only a model saw, put before a person (AR-14, AR-17).

The written rules act on every clear stop at once. A saved or compared reading of a model may see
one that they miss. It ends no contact by itself: a person reads the message and decides. "Stop"
then works like every other stop. Each answer is kept, because it is the evidence for the open
question how many stops the rules miss.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal
from uuid import UUID

from sqlalchemy import exists, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.customer_message import CustomerMessage, CustomerMessageReading
from app.db.models.payment_promise import NoticedStopReview, PaymentPromiseRecord
from app.db.models.recovery import RecoveryAuditActor
from app.domain.customer_messages.baseline import RuleReader
from app.domain.customer_messages.claims import ClaimKind
from app.domain.promises.promise import PromiseReason
from app.services.blind_messages import blind, is_blind
from app.services.contact_permission_service import record_customer_stop
from app.services.customer_message_service import audit_message, lock_subject

_SEEN_BY_A_READING: Final = exists().where(
    CustomerMessageReading.message_id == CustomerMessage.id,
    CustomerMessageReading.reader != RuleReader.name,
    CustomerMessageReading.claims.contains([{"kind": ClaimKind.STOP_CONTACT.value}]),
)
_SEEN_WITH_A_PROMISE: Final = exists().where(
    PaymentPromiseRecord.message_id == CustomerMessage.id,
    PaymentPromiseRecord.noticed == PromiseReason.STOP_FIRST.value,
)
# The rules saw it, too, so contact ended without a person.
_ONLY_NOTICED: Final = (
    CustomerMessage.contact_stopped.is_(False),
    or_(_SEEN_BY_A_READING, _SEEN_WITH_A_PROMISE),
)


class NoticedStopConflictError(RuntimeError):
    """There is nothing to decide about this message, or a person has decided already."""


@dataclass(frozen=True, slots=True)
class NoticedStop:
    message_id: UUID
    account_id: str
    purchase_id: UUID
    channel: str
    # None: its time is over, and only the reading is left.
    text: str | None
    sent_at: datetime
    received_at: datetime
    seen_by: tuple[str, ...]
    review: NoticedStopReview | None


async def seen_by_a_model(session: AsyncSession, message_id: UUID) -> tuple[str, ...]:
    """Empty: no reading and no named day noticed a stop."""
    rows = await session.execute(
        select(CustomerMessageReading.reader, CustomerMessageReading.reader_version)
        .where(
            CustomerMessageReading.message_id == message_id,
            CustomerMessageReading.reader != RuleReader.name,
            CustomerMessageReading.claims.contains([{"kind": ClaimKind.STOP_CONTACT.value}]),
        )
        .order_by(CustomerMessageReading.read_at, CustomerMessageReading.id)
    )
    found = tuple(f"{reader}/{version}" for reader, version in rows.tuples())
    if found or not await session.scalar(
        select(CustomerMessage.id).where(CustomerMessage.id == message_id, _SEEN_WITH_A_PROMISE)
    ):
        return found
    return ("promise",)


async def list_noticed_stops(
    session: AsyncSession, *, open_only: bool, now: datetime, limit: int
) -> Sequence[NoticedStop]:
    """The oldest first: somebody may have asked for silence and not got it."""
    review = NoticedStopReview
    query = select(CustomerMessage, review).outerjoin(
        review, review.message_id == CustomerMessage.id
    )
    query = (
        query.where(*_ONLY_NOTICED, review.message_id.is_(None))
        if open_only
        else query.where(or_(review.message_id.is_not(None), *_ONLY_NOTICED[1:]))
    )
    # To stand here tells already that a model saw a stop. Until a person has decided, such a
    # message stands in the list of questions, among the first.
    query = query.where(~blind())
    rows = await session.execute(
        query.order_by(CustomerMessage.received_at, CustomerMessage.id).limit(limit)
    )
    return [
        NoticedStop(
            message_id=message.id,
            account_id=message.account_id,
            purchase_id=message.purchase_id,
            channel=message.channel,
            text=message.text if message.text_expires_at > now else None,
            sent_at=message.sent_at,
            received_at=message.received_at,
            seen_by=await seen_by_a_model(session, message.id),
            review=said,
        )
        for message, said in rows.tuples().all()
    ]


async def review_noticed_stop(
    session: AsyncSession,
    *,
    message_id: UUID,
    decision: Literal["stop", "no_stop"],
    operator_id: str,
    note: str,
    now: datetime,
) -> NoticedStopReview:
    operator, said = " ".join(operator_id.split()), " ".join(note.split())
    if not 1 <= len(operator) <= 128 or not 3 <= len(said) <= 1000:
        raise ValueError("An operator name and a reason are needed")
    purchase_id = await session.scalar(
        select(CustomerMessage.purchase_id).where(CustomerMessage.id == message_id)
    )
    if purchase_id is None:
        raise LookupError("There is no such customer message")
    subject = await lock_subject(session, purchase_id)
    if await is_blind(session, message_id):
        # The same for every such message, whatever a model saw.
        raise NoticedStopConflictError("Answer the question about this message first")
    message = await session.scalar(
        select(CustomerMessage)
        .where(CustomerMessage.id == message_id, *_ONLY_NOTICED)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if message is None:
        raise NoticedStopConflictError("No reading noticed a stop that still has to be decided")
    review = await session.scalar(
        insert(NoticedStopReview)
        .values(
            message_id=message.id,
            account_id=message.account_id,
            seen_by=list(await seen_by_a_model(session, message.id)),
            decision=decision,
            reviewed_by=operator,
            note=said,
            reviewed_at=now,
        )
        .on_conflict_do_nothing()
        .returning(NoticedStopReview)
    )
    if review is None:
        raise NoticedStopConflictError("A person has decided about this message already")
    if decision == "stop":
        await record_customer_stop(
            session,
            purchase_id=subject.named.id,
            account_id=message.account_id,
            cases=subject.cases,
            message_id=message.id,
            recorded_at=now,
            recorded_by=operator,
        )
        message.contact_stopped = True
    await audit_message(
        session,
        cases=subject.cases,
        event_type="customer.message.noticed_stop_reviewed",
        actor=RecoveryAuditActor.OPERATOR,
        data={
            "message_id": str(message.id),
            "decision": decision,
            "operator_id": operator,
            "reason": said,
        },
        occurred_at=now,
    )
    return review
