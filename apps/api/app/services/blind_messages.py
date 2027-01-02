"""Messages about which a person was asked and has not decided yet (P4).

What a model without an effect read in them is shown only afterwards. Otherwise the person's
answer would be no independent measure. What a model in "assist" added is not hidden: it has an
effect, and a person must see why contact waits.
"""

from collections.abc import Collection, Mapping
from typing import Final
from uuid import UUID

from sqlalchemy import ColumnElement, and_, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.db.models.customer_message import CustomerMessage, CustomerMessageReading
from app.db.models.message_shadow import MessageDecision, MessageReviewRequest
from app.db.models.purchase import Purchase
from app.db.models.recovery import RecoveryCase
from app.domain.customer_messages.baseline import RuleReader
from app.domain.customer_messages.explanation import SHOWN_AFTERWARDS

# Instead of the reason why a named day waits for a person. Readings can be that reason.
HIDDEN_REASON: Final = "shown_after_the_decision"
# It stands in the history of a case instead of the name of the event.
HIDDEN_EVENT: Final = "customer.message.shown_after_the_decision"
COMPARED_EVENT: Final = "customer.message.ai_compared"


def undecided() -> ColumnElement[bool]:
    """For a query about ``CustomerMessage``."""
    # Names of their own, so that it also fits into a query that reads these tables itself.
    asked, decided = aliased(MessageReviewRequest), aliased(MessageDecision)
    return and_(
        exists().where(asked.message_id == CustomerMessage.id),
        ~exists().where(decided.message_id == CustomerMessage.id),
    )


def _read_by_a_model(*, with_an_effect: bool) -> ColumnElement[bool]:
    reading = aliased(CustomerMessageReading)
    return exists().where(
        reading.message_id == CustomerMessage.id,
        reading.reader != RuleReader.name,
        reading.shadow.is_(not with_an_effect),
    )


def blind() -> ColumnElement[bool]:
    """Undecided, and no model's reading has an effect that a person must be able to see."""
    return and_(undecided(), ~_read_by_a_model(with_an_effect=True))


async def is_blind(session: AsyncSession, message_id: UUID) -> bool:
    return bool(
        await session.scalar(
            select(CustomerMessage.id).where(CustomerMessage.id == message_id, blind())
        )
    )


async def blind_messages_of_case(session: AsyncSession, recovery_case_id: UUID) -> frozenset[UUID]:
    """Those of the whole purchase, also after two orders were joined."""
    root = await session.scalar(
        select(Purchase)
        .join(RecoveryCase, RecoveryCase.purchase_id == Purchase.id)
        .where(RecoveryCase.id == recovery_case_id)
    )
    if root is None:
        return frozenset()
    root_id = root.joined_into_id or root.id
    return frozenset(
        await session.scalars(
            select(CustomerMessage.id)
            .join(Purchase, Purchase.id == CustomerMessage.purchase_id)
            .where(or_(Purchase.id == root_id, Purchase.joined_into_id == root_id), blind())
        )
    )


def advice_without_readings(advice: Mapping[str, object]) -> dict[str, object]:
    """A stored decision, without what a model read in the messages of this purchase."""
    return {
        **advice,
        "record": None,
        "message_shadow": None,
        "shown_after_the_decision": SHOWN_AFTERWARDS,
    }


async def receipt_shows_too_much(session: AsyncSession, document: Mapping[str, object]) -> bool:
    """A receipt is never changed, not even for showing it. So it waits as a whole."""
    named = _messages_read_by_a_model(document)
    if not named:
        return False
    return bool(
        await session.scalar(
            select(CustomerMessage.id)
            .where(CustomerMessage.id.in_(named), blind(), _read_by_a_model(with_an_effect=False))
            .limit(1)
        )
    )


def _messages_read_by_a_model(document: Mapping[str, object]) -> Collection[UUID]:
    sections = document.get("sections")
    ai = sections.get("ai") if isinstance(sections, dict) else None
    if not isinstance(ai, dict):
        return ()
    record = ai.get("contribution_record")
    listed = [
        *(ai.get("message_readings") or ()),
        *((record.get("message_readings") or ()) if isinstance(record, dict) else ()),
    ]
    return {UUID(str(item["message_id"])) for item in listed if isinstance(item, dict)}
