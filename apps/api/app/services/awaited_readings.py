"""A message that a model still reads holds contact, where that model may add care (T-175).

Only in "assist". The rules understood the message, and a model may find a stop in it. Until it has
answered we write to this customer about nothing. The queue of the model is the only record, so
nothing has to be released: the hold ends in the same transaction in which the answer is stored, or
the message is given to a person because no usable answer came. A person who switches the mode off
ends the hold, and the rules apply alone. Other customers never wait.
"""

from collections.abc import Collection
from typing import Final
from uuid import UUID

from sqlalchemy import ColumnElement, and_, exists, false, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.customer_message import CustomerMessage, CustomerMessageAIJob
from app.db.models.payment_promise import AIPartModeRecord
from app.db.models.purchase import Purchase
from app.domain.customer_messages.ai_modes import AIMode, AIPart
from app.services.contact_permission_service import written_by_one_of

_MODE: Final = AIPartModeRecord
_JOB: Final = CustomerMessageAIJob


def reading_is_awaited() -> ColumnElement[bool]:
    """For a query about messages. A person who read the message was faster."""
    return and_(
        CustomerMessage.resolved_at.is_(None),
        exists().where(
            _JOB.message_id == CustomerMessage.id,
            _JOB.state.in_(("queued", "running")),
            _MODE.account_id == CustomerMessage.account_id,
            _MODE.part == AIPart.MESSAGE_READER.value,
            or_(
                _MODE.mode == AIMode.ASSIST.value,
                # Sent back by itself because of bad answers. What came before that still waits.
                and_(_MODE.open_notice.is_not(None), _JOB.created_at <= _MODE.changed_at),
            ),
        ),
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
    return bool(
        await session.scalar(
            select(
                exists().where(
                    reading_is_awaited(),
                    or_(
                        CustomerMessage.purchase_id.in_(orders),
                        theirs if theirs is not None else false(),
                    ),
                )
            )
        )
    )


async def is_held_for_its_reading(session: AsyncSession, message_id: UUID) -> bool:
    return bool(
        await session.scalar(
            select(exists().where(CustomerMessage.id == message_id, reading_is_awaited()))
        )
    )
