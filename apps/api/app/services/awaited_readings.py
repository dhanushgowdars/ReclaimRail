"""A message that a model still reads holds contact, where that model may add care (T-175).

Only in "assist". The rules understood the message, and a model may find a stop in it. Until it has
answered we write to this customer about nothing. The queue of the model is the only record, so
nothing has to be released: the hold ends in the same transaction in which the answer is stored, or
the message is given to a person because no usable answer came. A person who switches the mode off
ends the hold, and the rules apply alone. Other customers never wait: the table of the modes is read
only if a job of this customer is open, so recovery without AI does not depend on it.
"""

import logging
from collections.abc import Collection
from typing import Final
from uuid import UUID

from sqlalchemy import ColumnElement, false, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.customer_message import CustomerMessage, CustomerMessageAIJob
from app.db.models.payment_promise import AIPartModeRecord
from app.db.models.purchase import Purchase
from app.domain.customer_messages.ai_modes import AIMode, AIPart
from app.services.contact_permission_service import written_by_one_of
from app.services.payment_promise_store import without_long_waits

LOGGER: Final = logging.getLogger("reclaimrail.customer-messages")


async def _is_awaited(session: AsyncSession, which: ColumnElement[bool]) -> bool:
    """Whether a model may still add care to one of these messages. In doubt: yes."""
    waiting = (
        await session.execute(
            select(CustomerMessage.account_id, CustomerMessageAIJob.created_at)
            .join(CustomerMessageAIJob, CustomerMessageAIJob.message_id == CustomerMessage.id)
            .where(
                CustomerMessageAIJob.state.in_(("queued", "running")),
                # A person who read the message was faster.
                CustomerMessage.resolved_at.is_(None),
                which,
            )
        )
    ).all()
    if not waiting:
        return False
    try:
        async with without_long_waits(session):
            modes = {
                row.account_id: row
                for row in await session.scalars(
                    select(AIPartModeRecord).where(
                        AIPartModeRecord.account_id.in_({account_id for account_id, _ in waiting}),
                        AIPartModeRecord.part == AIPart.MESSAGE_READER.value,
                    )
                )
            }
    except SQLAlchemyError as error:
        LOGGER.error("Whether contact waits cannot be read: %s", type(error).__name__)
        return True
    return any(
        (mode := modes.get(account_id)) is not None
        and (
            mode.mode == AIMode.ASSIST.value
            # Sent back by itself because of bad answers. What came before that still waits.
            or (mode.open_notice is not None and created_at <= mode.changed_at)
        )
        for account_id, created_at in waiting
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
