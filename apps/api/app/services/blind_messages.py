"""Messages about which a person was asked and has not decided yet (P4).

What a model without an effect read in them is shown only afterwards. Otherwise the person's
answer would be no independent measure. What a model in "assist" added is not hidden: it has an
effect, and a person must see why contact waits.
"""

from collections.abc import Collection, Mapping
from typing import Final
from uuid import UUID

from sqlalchemy import ColumnElement, and_, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.db.models.customer_message import CustomerMessage, CustomerMessageReading
from app.db.models.message_shadow import MessageDecision, MessageReviewRequest
from app.db.models.purchase import Purchase
from app.db.models.recovery import RecoveryCase
from app.db.models.recovery_receipt import RecoveryReceipt
from app.domain.customer_messages.baseline import RuleReader
from app.domain.customer_messages.explanation import SHOWN_AFTERWARDS

# Instead of the reason why a named day waits for a person. Readings can be that reason.
HIDDEN_REASON: Final = "shown_after_the_decision"
# Left out of the history of a case meanwhile.
COMPARED_EVENT: Final = "customer.message.ai_compared"


def undecided() -> ColumnElement[bool]:
    """For a query about ``CustomerMessage``."""
    # Names of their own, so that it also fits into a query that reads these tables itself.
    asked, decided = aliased(MessageReviewRequest), aliased(MessageDecision)
    return and_(
        exists().where(asked.message_id == CustomerMessage.id),
        ~exists().where(decided.message_id == CustomerMessage.id),
    )


def read_with_an_effect() -> ColumnElement[bool]:
    """A try without an answer read nothing, and must not open what another model read."""
    reading = aliased(CustomerMessageReading)
    return exists().where(
        reading.message_id == CustomerMessage.id,
        reading.reader != RuleReader.name,
        reading.shadow.is_(False),
        reading.outcome != "failed",
    )


def blind() -> ColumnElement[bool]:
    """Undecided, and no model's reading has an effect that a person must be able to see."""
    return and_(undecided(), ~read_with_an_effect())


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


def waits_for_a_decision() -> ColumnElement[bool]:
    """For a query about ``RecoveryReceipt``.

    A receipt is never changed, not even for showing it, so it waits as a whole. It does so for
    every open question that came before it, whether or not a model read the message: otherwise the
    refusal itself, or one more version, would tell that.
    """
    message, own, case = aliased(Purchase), aliased(Purchase), aliased(RecoveryCase)
    named = func.coalesce(
        RecoveryReceipt.purchase_id,
        select(case.purchase_id)
        .where(case.id == RecoveryReceipt.recovery_case_id)
        .correlate(RecoveryReceipt)
        .scalar_subquery(),
    )
    return exists(
        select(CustomerMessage.id)
        .join(message, message.id == CustomerMessage.purchase_id)
        .join(
            own,
            func.coalesce(own.joined_into_id, own.id)
            == func.coalesce(message.joined_into_id, message.id),
        )
        .where(own.id == named, CustomerMessage.received_at <= RecoveryReceipt.issued_at, blind())
        .correlate(RecoveryReceipt)
    )


async def receipt_waits(session: AsyncSession, receipt_id: UUID) -> bool:
    return bool(
        await session.scalar(
            select(RecoveryReceipt.id).where(
                RecoveryReceipt.id == receipt_id, waits_for_a_decision()
            )
        )
    )


async def cases_with_blind_messages(
    session: AsyncSession, case_ids: Collection[UUID]
) -> frozenset[UUID]:
    message, own = aliased(Purchase), aliased(Purchase)
    return frozenset(
        await session.scalars(
            select(RecoveryCase.id)
            .join(own, own.id == RecoveryCase.purchase_id)
            .join(
                message,
                func.coalesce(message.joined_into_id, message.id)
                == func.coalesce(own.joined_into_id, own.id),
            )
            .join(CustomerMessage, CustomerMessage.purchase_id == message.id)
            .where(RecoveryCase.id.in_(case_ids), blind())
            .distinct()
        )
    )
