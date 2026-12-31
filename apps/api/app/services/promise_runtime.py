"""Brings stored messages to the promises, and looks after those that wait (AR-14, AR-17).

``RECLAIMRAIL_PAYMENT_PROMISES_ENABLED`` decides only whether new messages are looked at. A promise
that a person confirmed is looked after until its end, also with the switch off.
"""

import logging
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta
from typing import Final
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.db.models.customer_message import CustomerMessage, CustomerMessageReading
from app.db.models.payment_promise import PaymentPromiseRecord
from app.db.models.purchase import Purchase
from app.db.models.recovery import RecoveryCase
from app.domain.customer_messages.ai_modes import AIMode, AIPart
from app.domain.customer_messages.baseline import RuleReader, read_by_rules
from app.domain.customer_messages.claims import CustomerClaim, MessageReading
from app.domain.promises.promise import HOLDING, ReadingAnswer
from app.domain.recovery import RecoveryCaseStatus
from app.services.ai_part_runtime import ceiling_of, installed_reader
from app.services.customer_message_ai_modes import AIModes
from app.services.payment_promise_service import (
    PaymentPromises,
    PromiseConflictError,
    PromiseMessage,
    StoredPayments,
)
from app.services.payment_promise_store import StoredModes, StoredPromises, without_long_waits
from app.services.purchase_service import TERMINAL_CASE_STATUS_VALUES

LOGGER = logging.getLogger("reclaimrail.promises")
SessionFactory = async_sessionmaker[AsyncSession]
Clock = Callable[[], datetime]
# A message that nobody could look at for so long is left to the person who reads messages.
LOOK_BACK: Final = timedelta(days=2)
MESSAGES_A_ROUND: Final = 50
PURCHASES_A_ROUND: Final = 100


def promises_of(session_factory: SessionFactory, settings: Settings) -> PaymentPromises:
    return PaymentPromises(
        StoredPromises(session_factory),
        StoredPayments(session_factory),
        hours=settings.contact_hours,
    )


def _claim(stored: Mapping[str, object], text: str) -> dict[str, object]:
    start, end = int(str(stored["start"])), int(str(stored["end"]))
    return {
        "kind": stored["kind"],
        "certainty": stored["certainty"],
        "quote": text[start:end],
        "start": start,
        "amount_minor": stored.get("amount_minor"),
        "payment_reference": stored.get("payment_reference"),
    }


def reading_of(row: CustomerMessageReading, text: str) -> MessageReading | None:
    """A stored reading with its words, while the text exists. None: that try had failed."""
    if row.outcome == "failed":
        return None
    return MessageReading.model_validate(
        {
            "outcome": row.outcome,
            "claims": [CustomerClaim.model_validate(_claim(item, text)) for item in row.claims],
            "languages": row.languages,
            "complete": row.complete,
            "reason": row.reason,
        }
    )


async def look_at_the_case_now(
    session_factory: SessionFactory, *, purchase_id: UUID, now: datetime
) -> None:
    """A person ended the wait, so the case need not sleep until its next hourly look.

    Only the time of the look changes. The plan asks every rule again, and may wait on.
    The case is locked first, whatever its state: a plan that is being stored right now may be
    about to put it to sleep. A plan that is stored later sees by itself that the wait is over.
    """
    root = (
        select(func.coalesce(Purchase.joined_into_id, Purchase.id))
        .where(Purchase.id == purchase_id)
        .scalar_subquery()
    )
    async with session_factory.begin() as session:
        for recovery_case in await session.scalars(
            select(RecoveryCase)
            .where(
                RecoveryCase.purchase_id == root,
                RecoveryCase.status.not_in(TERMINAL_CASE_STATUS_VALUES),
            )
            .order_by(RecoveryCase.id)
            .with_for_update()
        ):
            sleeps_until = recovery_case.next_action_at
            if (
                recovery_case.status == RecoveryCaseStatus.WAITING.value
                and sleeps_until is not None
                and sleeps_until > now
            ):
                recovery_case.next_action_at = now


async def consider_message(
    session_factory: SessionFactory, *, settings: Settings, message_id: UUID, now: datetime
) -> bool:
    """Put a day that this message names before a person. True: there is a promise about it."""
    async with session_factory() as session:
        found = (
            await session.execute(
                select(CustomerMessage, func.coalesce(Purchase.joined_into_id, Purchase.id))
                .join(Purchase, Purchase.id == CustomerMessage.purchase_id)
                .where(CustomerMessage.id == message_id)
            )
        ).one()
        message, root_id = found
        rows = (
            await session.scalars(
                select(CustomerMessageReading)
                .where(
                    CustomerMessageReading.message_id == message_id,
                    CustomerMessageReading.reader != RuleReader.name,
                )
                .order_by(CustomerMessageReading.read_at, CustomerMessageReading.id)
            )
        ).all()
        text = message.text if message.text_expires_at > now else None
        reader = installed_reader(AIPart.PROMISE_READER, settings)
        mode = AIMode.OFF
        if reader is not None:
            modes = AIModes(
                StoredModes(session), ceiling=ceiling_of(AIPart.PROMISE_READER, settings)
            )
            async with without_long_waits(session):
                mode = (
                    await modes.current(
                        message.account_id, AIPart.PROMISE_READER, reader_version=reader
                    )
                ).mode
    promise = None
    if text is not None:
        answers = [
            ReadingAnswer(
                call_id=f"customer-message-reading:{row.id}",
                reader=row.reader,
                version=row.reader_version,
                reading=reading_of(row, text),
            )
            for row in rows
            if mode is not AIMode.OFF and f"{row.reader}/{row.reader_version}" == reader
        ]
        promise = await promises_of(session_factory, settings).consider(
            PromiseMessage(
                message_id=message.id,
                account_id=message.account_id,
                purchase_id=root_id,
                text=text,
                sent_at=message.sent_at,
            ),
            by_rules=read_by_rules(text),
            answers=answers,
            mode=mode,
            now=now,
        )
    async with session_factory.begin() as session:
        await session.execute(
            select(CustomerMessage.id).where(CustomerMessage.id == message_id).with_for_update()
        )
        # A reading that came in the meantime has set the mark back, or will. It is looked at then.
        readings = await session.scalar(
            select(func.count()).where(
                CustomerMessageReading.message_id == message_id,
                CustomerMessageReading.reader != RuleReader.name,
            )
        )
        if readings == len(rows):
            await session.execute(
                update(CustomerMessage)
                .where(CustomerMessage.id == message_id)
                .values(promise_looked_at=now)
            )
    return promise is not None


async def _not_looked_at(session: AsyncSession, now: datetime) -> Sequence[UUID]:
    return (
        await session.scalars(
            select(CustomerMessage.id)
            .where(
                CustomerMessage.promise_looked_at.is_(None),
                CustomerMessage.text.is_not(None),
                CustomerMessage.received_at > now - LOOK_BACK,
            )
            # In any order: messages that fail again and again never keep the others waiting.
            .order_by(func.random())
            .limit(MESSAGES_A_ROUND)
        )
    ).all()


async def _that_hold(session: AsyncSession) -> Sequence[UUID]:
    """In any order, so that a long list has no end that is never reached."""
    purchases = (
        select(PaymentPromiseRecord.purchase_id)
        .where(PaymentPromiseRecord.state.in_([state.value for state in HOLDING]))
        .distinct()
        .subquery()
    )
    return (
        await session.scalars(
            select(purchases.c.purchase_id).order_by(func.random()).limit(PURCHASES_A_ROUND)
        )
    ).all()


async def look_after_promises(
    session_factory: SessionFactory, *, settings: Settings, clock: Clock
) -> dict[str, int]:
    """One round: new messages, promises that end because of something else, days that came."""
    seen: Counter[str] = Counter()
    promises = promises_of(session_factory, settings)
    async with session_factory() as session:
        waiting = (
            await _not_looked_at(session, clock()) if settings.payment_promises_enabled else ()
        )
        holding = await _that_hold(session)
    for message_id in waiting:
        try:
            await consider_message(
                session_factory, settings=settings, message_id=message_id, now=clock()
            )
            seen["considered"] += 1
        except PromiseConflictError:
            seen["changed_meanwhile"] += 1
        except Exception as error:
            seen["failed"] += 1
            LOGGER.error("Message %s was not considered: %s", message_id, type(error).__name__)
    for purchase_id in holding:
        try:
            seen["gave_way"] += await promises.give_way(purchase_id, now=clock())
        except PromiseConflictError:
            seen["changed_meanwhile"] += 1
        except Exception as error:
            seen["failed"] += 1
            LOGGER.error("Purchase %s keeps its promise: %s", purchase_id, type(error).__name__)
    seen.update(await promises.run_due(clock=clock))
    return dict(seen)
