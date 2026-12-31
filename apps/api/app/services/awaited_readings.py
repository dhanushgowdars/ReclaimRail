"""A message that a model still reads holds contact, where that model may add care (T-175, T-178).

Only in "assist". The rules understood the message, and a model may find a stop in it. Until it has
answered we write to this customer about nothing. The job says so itself (``holds_contact``), so no
change of a mode, no restart and no worker that stands still ends the wait. It ends in one
transaction with the job: the answer is stored, or the message waits for a person, or a person has
read it. Other customers never wait.

A worker that is gone gives nothing back. So the worker that writes to customers looks for readings
whose time is over, too: ``hand_over_abandoned_readings``. It asks no model.
"""

import logging
from collections.abc import Collection
from datetime import datetime
from typing import Final
from uuid import UUID

from sqlalchemy import ColumnElement, and_, exists, false, or_, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.customer_message import CustomerMessage, CustomerMessageAIJob
from app.db.models.payment_promise import AIPartModeRecord
from app.db.models.purchase import Purchase
from app.domain.customer_messages.ai_modes import AIMode, AIPart
from app.services.contact_permission_service import written_by_one_of
from app.services.payment_promise_store import lock_reader_choice, without_long_waits

LOGGER: Final = logging.getLogger("reclaimrail.customer-messages")

_HOLDS: Final = and_(
    CustomerMessageAIJob.holds_contact.is_(True),
    CustomerMessageAIJob.state.in_(("queued", "running")),
)


def reading_is_abandoned(at: datetime) -> ColumnElement[bool]:
    """Contact waits for this job, its time is over, and nobody works on it any more."""
    return and_(
        _HOLDS,
        CustomerMessageAIJob.give_up_at <= at,
        or_(
            CustomerMessageAIJob.lease_expires_at.is_(None),
            CustomerMessageAIJob.lease_expires_at <= at,
        ),
    )


async def shop_lets_a_model_add_care(session: AsyncSession, account_id: str) -> bool:
    """Asked once, when the message comes in. In doubt: yes, so contact waits."""
    try:
        async with without_long_waits(session):
            await lock_reader_choice(session, account_id, to_change=False)
            mode = await session.scalar(
                select(AIPartModeRecord.mode).where(
                    AIPartModeRecord.account_id == account_id,
                    AIPartModeRecord.part == AIPart.MESSAGE_READER.value,
                )
            )
    except SQLAlchemyError as error:
        LOGGER.error("Whether contact waits cannot be read: %s", type(error).__name__)
        return True
    return mode is not None and AIMode(mode).adds_care


async def hold_what_is_still_to_be_read(session_factory: async_sessionmaker[AsyncSession]) -> int:
    """The installation lets a model add care now, and did not when these messages came in.

    Called before anything is sent, only with that setting. A job that somebody works on is left
    out: whoever claims it says the same.
    """
    unread = and_(
        CustomerMessageAIJob.holds_contact.is_(False),
        CustomerMessageAIJob.state.in_(("queued", "running")),
    )
    assisting = CustomerMessageAIJob.message_id.in_(
        select(CustomerMessage.id)
        .join(AIPartModeRecord, AIPartModeRecord.account_id == CustomerMessage.account_id)
        .where(
            AIPartModeRecord.part == AIPart.MESSAGE_READER.value,
            AIPartModeRecord.mode.in_([mode.value for mode in AIMode if mode.adds_care]),
        )
    )

    async def hold(session: AsyncSession, which: ColumnElement[bool]) -> int:
        free = (
            select(CustomerMessageAIJob.id).where(which).with_for_update(skip_locked=True)
        ).scalar_subquery()
        held = await session.scalars(
            update(CustomerMessageAIJob)
            .where(CustomerMessageAIJob.id.in_(free))
            .values(holds_contact=True)
            .returning(CustomerMessageAIJob.id)
            .execution_options(synchronize_session=False)
        )
        return len(held.all())

    async with session_factory.begin() as session:
        try:
            async with without_long_waits(session):
                return await hold(session, and_(unread, assisting))
        except SQLAlchemyError as error:
            # Nobody can say which shop chose it. In doubt contact waits.
            LOGGER.error("The shops that let a model help: %s", type(error).__name__)
            return await hold(session, unread)


async def _is_awaited(session: AsyncSession, which: ColumnElement[bool]) -> bool:
    return bool(
        await session.scalar(
            select(
                exists().where(
                    CustomerMessageAIJob.message_id == CustomerMessage.id,
                    _HOLDS,
                    # A person who read the message was faster.
                    CustomerMessage.resolved_at.is_(None),
                    which,
                )
            )
        )
    )


async def a_reading_is_awaited(
    session: AsyncSession,
    *,
    purchase_id: UUID,
    account_id: str | None,
    people: Collection[tuple[str, Collection[str]]],
) -> bool:
    """A message about this purchase, or of one of these customers about another one."""
    orders = select(Purchase.id).where(
        or_(Purchase.id == purchase_id, Purchase.joined_into_id == purchase_id)
    )
    theirs = written_by_one_of(account_id=account_id, people=people)
    return await _is_awaited(
        session,
        or_(
            CustomerMessage.purchase_id.in_(orders),
            theirs if theirs is not None else false(),
        ),
    )


async def is_held_for_its_reading(session: AsyncSession, message_id: UUID) -> bool:
    return await _is_awaited(session, CustomerMessage.id == message_id)
