"""What a person says about a message, before they see what a model read in it (P4).

The answer is a measure. Only "stop" has an effect, at once, like every other stop. Nothing here
ends a pause or a stop, allows contact, or touches a payment.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal
from uuid import UUID

from sqlalchemy import and_, case, exists, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.customer_message import CustomerMessage, CustomerMessageReading
from app.db.models.message_shadow import MessageDecision, MessageReviewRequest
from app.db.models.payment_promise import NoticedStopReview
from app.db.models.recovery import RecoveryAuditActor
from app.domain.customer_messages.baseline import RuleReader
from app.domain.customer_messages.claims import ClaimKind, PaymentFact
from app.domain.purchase_investigation.message_step import Step
from app.services.blind_messages import read_with_an_effect, undecided
from app.services.contact_permission_service import MAY_BE_A_STOP, record_customer_stop
from app.services.customer_message_service import (
    CustomerMessageView,
    Subject,
    audit_message,
    load_payment_facts,
    lock_subject,
    view_customer_message,
)
from app.services.noticed_stop_service import seen_by_a_model

PaymentAnswer = Literal["one", "none", "cannot_be_told"]
DECIDED_EVENT: Final = "customer.message.decided"


class DecisionOrderError(RuntimeError):
    """The message was not opened, or there is nothing to decide about it."""


@dataclass(frozen=True, slots=True)
class OpenedMessage:
    message: CustomerMessageView
    opened_at: datetime
    opened_by: str
    # What a person can choose from. Our own records, the same for every message.
    payments: tuple[PaymentFact, ...]
    # Empty until the first decision.
    decisions: tuple[MessageDecision, ...]


@dataclass(frozen=True, slots=True)
class PersonsAnswer:
    meant: tuple[ClaimKind, ...]
    payment_answer: PaymentAnswer
    payment_id: str | None
    step: Step

    def __post_init__(self) -> None:
        if (self.payment_answer == "one") != (self.payment_id is not None):
            raise ValueError("Name a payment if and only if the customer means exactly one")
        if (ClaimKind.STOP_CONTACT in self.meant) != (self.step is Step.STOP):
            raise ValueError("A customer who asks for silence means the step stop, and only then")
        if len(set(self.meant)) != len(self.meant):
            raise ValueError("Name each meaning once")


def _clean(operator_id: str) -> str:
    operator = " ".join(operator_id.split())
    if not 1 <= len(operator) <= 128:
        raise ValueError("An operator name is needed")
    return operator


async def list_undecided(
    session: AsyncSession,
    *,
    account_id: str | None,
    viewed_at: datetime,
    limit: int,
    offset: int = 0,
) -> tuple[Sequence[CustomerMessageView], int]:
    """A possible stop first, then the longest waiting.

    So no stop waits behind other questions, also one that only a model saw. To stand first is no
    opt-out: only a person's answer, or a stop that the rules understood, ends contact. The price:
    the place can tell. A message that our rules marked for another reason and that stands at the
    top was seen as a stop by a model, so such an answer is not counted as independent (T-199,
    ``DEC-315``). The sample hides it only for messages without a mark.
    """
    of_shop = CustomerMessage.account_id == account_id if account_id is not None else None
    asked = and_(undecided(), *([of_shop] if of_shop is not None else []))
    first = and_(
        CustomerMessage.contact_stopped.is_(False),
        or_(
            MessageReviewRequest.because == "sample",
            CustomerMessage.review_reasons.overlap(list(MAY_BE_A_STOP)),
            exists().where(
                CustomerMessageReading.message_id == CustomerMessage.id,
                CustomerMessageReading.reader != RuleReader.name,
                CustomerMessageReading.claims.contains([{"kind": ClaimKind.STOP_CONTACT.value}]),
            ),
        ),
    )
    found = await session.scalars(
        select(CustomerMessage)
        .join(MessageReviewRequest, MessageReviewRequest.message_id == CustomerMessage.id)
        .where(asked)
        .order_by(case((first, 0), else_=1), CustomerMessage.received_at, CustomerMessage.id)
        .limit(limit)
        .offset(offset)
    )
    views = [
        await view_customer_message(session, stored, viewed_at=viewed_at) for stored in found.all()
    ]
    total = await session.scalar(select(func.count()).select_from(CustomerMessage).where(asked))
    return views, total or 0


async def _locked(
    session: AsyncSession, message_id: UUID
) -> tuple[Subject, CustomerMessage, MessageReviewRequest]:
    purchase_id = await session.scalar(
        select(CustomerMessage.purchase_id).where(CustomerMessage.id == message_id)
    )
    if purchase_id is None:
        raise LookupError("There is no such customer message")
    subject = await lock_subject(session, purchase_id)
    message = await session.get_one(
        CustomerMessage, message_id, with_for_update=True, populate_existing=True
    )
    request = await session.get(
        MessageReviewRequest, message_id, with_for_update=True, populate_existing=True
    )
    if request is None:
        raise DecisionOrderError("Nobody was asked about this message")
    return subject, message, request


async def open_message(
    session: AsyncSession, *, message_id: UUID, operator_id: str, now: datetime
) -> OpenedMessage:
    """The first opening counts. The server says whether a model's reading could be seen before."""
    operator = _clean(operator_id)
    subject, message, request = await _locked(session, message_id)
    if request.opened_at is None:
        request.model_was_visible = bool(
            await session.scalar(
                select(
                    exists().where(
                        CustomerMessageReading.message_id == message_id,
                        CustomerMessageReading.reader != RuleReader.name,
                        CustomerMessageReading.outcome != "failed",
                        or_(
                            # Everybody could read it until the question hid it.
                            CustomerMessageReading.read_at < request.asked_at,
                            # One with an effect is never hidden.
                            CustomerMessageReading.shadow.is_(False),
                        ),
                    )
                )
            )
        )
        request.opened_by = operator
        # The clocks of two computers can differ a little.
        request.opened_at = max(now, request.asked_at)
        await session.flush()
    assert request.opened_at is not None and request.opened_by is not None
    decisions = await session.scalars(
        select(MessageDecision)
        .where(MessageDecision.message_id == message_id)
        .order_by(MessageDecision.number)
    )
    return OpenedMessage(
        message=await view_customer_message(session, message, viewed_at=now),
        opened_at=request.opened_at,
        opened_by=request.opened_by,
        payments=tuple(await load_payment_facts(session, purchase_ids=subject.purchase_ids)),
        decisions=tuple(decisions),
    )


async def decide(
    session: AsyncSession,
    *,
    message_id: UUID,
    answer: PersonsAnswer,
    operator_id: str,
    now: datetime,
) -> MessageDecision:
    """Number 1 is measured and never changes. A correction gets the next number.

    A correction away from "stop" is written down and ends no stop: that needs a new yes of the
    customer, as always.
    """
    operator = _clean(operator_id)
    subject, message, request = await _locked(session, message_id)
    if request.opened_at is None or request.model_was_visible is None:
        raise DecisionOrderError("Open the message before you decide")
    if answer.payment_id is not None and answer.payment_id not in {
        fact.payment_id
        for fact in await load_payment_facts(session, purchase_ids=subject.purchase_ids)
    }:
        raise ValueError("This purchase has no such payment")
    before = await session.scalar(
        select(MessageDecision)
        .where(MessageDecision.message_id == message_id)
        .order_by(MessageDecision.number.desc())
        .limit(1)
    )
    if before is not None:
        seen = before.saw_the_model_first
    else:
        # A reading with an effect can come after the opening, and is shown at once.
        seen = request.model_was_visible or bool(
            await session.scalar(
                select(CustomerMessage.id).where(
                    CustomerMessage.id == message_id, read_with_an_effect()
                )
            )
        )
    decision = MessageDecision(
        message_id=message_id,
        number=before.number + 1 if before is not None else 1,
        meant=[kind.value for kind in answer.meant],
        payment_answer=answer.payment_answer,
        payment_id=answer.payment_id,
        step=answer.step.value,
        saw_the_model_first=seen,
        decided_by=operator,
        decided_at=max(now, before.decided_at if before is not None else request.opened_at),
    )
    session.add(decision)
    await session.flush()
    stops = answer.step is Step.STOP and not message.contact_stopped
    if stops:
        await _stop(session, subject=subject, message=message, operator=operator, now=now)
    await audit_message(
        session,
        cases=subject.cases,
        event_type=DECIDED_EVENT,
        actor=RecoveryAuditActor.OPERATOR,
        data={
            "message_id": str(message_id),
            "number": decision.number,
            "step": decision.step,
            "contact_ended": stops,
            "operator_id": operator,
        },
        occurred_at=now,
    )
    return decision


async def _stop(
    session: AsyncSession,
    *,
    subject: Subject,
    message: CustomerMessage,
    operator: str,
    now: datetime,
) -> None:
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
    seen_by = await seen_by_a_model(session, message.id)
    if seen_by:
        # The same answer settles the question of the other list.
        await session.execute(
            insert(NoticedStopReview)
            .values(
                message_id=message.id,
                account_id=message.account_id,
                seen_by=list(seen_by),
                decision="stop",
                reviewed_by=operator,
                note="Decided before the reading of the model was shown",
                reviewed_at=now,
            )
            .on_conflict_do_nothing()
        )
