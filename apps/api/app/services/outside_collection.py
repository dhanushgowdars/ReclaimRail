"""What our own steps have to know about collecting by other agents of the shop.

The guard tells an agent "allow" for two minutes and never learns whether it acted. So an allow
counts as if it did: as a running step until its end, as a message to the customer, and after a
charge until Razorpay has answered once more.
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.guard_query import GuardQuery
from app.db.models.payment import PaymentAttempt
from app.db.models.payment_truth import PaymentTruthReconciliationState
from app.db.models.purchase import Purchase
from app.domain.guard.verdict import VALID_FOR, IntendedAction, Verdict

# The guard counts its own allows itself. For its question they are left out here, or each allow
# would be counted twice.
ASKED_BY_THE_GUARD = "asked_by_the_guard"


@dataclass(frozen=True, slots=True)
class OutsideCollection:
    # Another agent may be acting until then.
    until: datetime | None = None
    # It may have charged, and Razorpay was not asked since.
    charge_not_checked: bool = False
    messages: int = 0
    last_message_at: datetime | None = None


NOBODY_ELSE = OutsideCollection()


async def lock_against_other_agents(session: AsyncSession, purchase_id: UUID) -> None:
    """From here to the commit no other agent gets an "allow" for this purchase, and none that was
    given stays unseen. Take it after the lock of the purchase."""
    name = f"collect-guard:{purchase_id}"
    await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(name, 0))))


async def load_outside_collection(session: AsyncSession, purchase_id: UUID) -> OutsideCollection:
    if session.info.get(ASKED_BY_THE_GUARD):
        return NOBODY_ELSE
    ids = select(Purchase.id).where(
        or_(Purchase.id == purchase_id, Purchase.joined_into_id == purchase_id)
    )
    charged = GuardQuery.intended_action == IntendedAction.CHARGE.value
    last, last_charge, last_message, messages = (
        await session.execute(
            select(
                func.max(GuardQuery.answered_at),
                func.max(GuardQuery.answered_at).filter(charged),
                func.max(GuardQuery.answered_at).filter(~charged),
                func.count().filter(~charged),
            ).where(GuardQuery.purchase_id.in_(ids), GuardQuery.verdict == Verdict.ALLOW.value)
        )
    ).one()
    if last is None:
        return NOBODY_ELSE
    not_checked = False
    if last_charge is not None:
        control = PaymentTruthReconciliationState
        answers = await session.scalars(
            select(control.last_success_at)
            .select_from(PaymentAttempt)
            .outerjoin(control, control.payment_attempt_id == PaymentAttempt.id)
            .where(PaymentAttempt.purchase_id.in_(ids))
        )
        not_checked = any(at is None or at < last_charge + VALID_FOR for at in answers)
    return OutsideCollection(
        until=last + VALID_FOR,
        charge_not_checked=not_checked,
        messages=int(messages),
        last_message_at=last_message,
    )
