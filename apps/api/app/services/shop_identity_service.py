"""Which shop an answer of Razorpay is about (T-152).

Razorpay's answers name no shop. They come through our own key, so they can only concern the
account of that key. ``account_of_our_key`` says when that is proven. Where it is not, the
evidence stays in a purchase without a shop. If a shop has a purchase with the same number, the
two may be one purchase or two: then both wait, a signed event of Razorpay or a confirmed report of
the shop ends the doubt, and after a day a person gets both.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final
from uuid import UUID

from sqlalchemy import ColumnElement, and_, exists, func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from app.db.models.order_registration import OrderRegistration, OrderRegistrationStatus
from app.db.models.payment import PaymentAttempt, PaymentStateTransition
from app.db.models.purchase import Purchase, PurchaseReferenceType
from app.db.models.recovery import RecoveryAuditActor, RecoveryCase
from app.db.models.webhook import WebhookEvent
from app.domain.recovery import RecoveryCaseStatus
from app.domain.recovery.contracts import PaymentEvidenceSource
from app.services.purchase_service import name_the_purchase, rename_the_shop
from app.services.recovery_audit_store import (
    RecoveryAuditAppendRequest,
    append_recovery_audit_event,
)

LOGGER = logging.getLogger("reclaimrail.shop-identity")
SessionFactory = async_sessionmaker[AsyncSession]

# Razorpay repeats an event that was not delivered for one day. After that none will come.
WAIT_FOR_A_SIGNED_EVENT: Final = timedelta(hours=24)
BATCH_SIZE: Final = 100


async def account_of_our_key(
    session: AsyncSession,
    *,
    provider: str,
    payment_id: str | None,
    order_id: str | None,
    own_account_id: str | None,
) -> str | None:
    """The shop an answer about this payment or order belongs to, or None if it is not proven.

    The setting names the account of our key. It proves nothing where something stored already
    names another shop for the same payment, order or purchase: then one of the two is wrong.
    """
    if own_account_id is None:
        return None
    names = {
        *await session.scalars(
            select(PaymentAttempt.account_id).where(
                PaymentAttempt.provider == provider,
                PaymentAttempt.provider_payment_id == payment_id,
            )
        )
    }
    # An order points at its purchase, and that one may just be joining another.
    reference: ColumnElement[bool] | None = and_(
        Purchase.provider == provider, Purchase.provider_reference == (order_id or payment_id)
    )
    while reference is not None:
        row = (
            await session.execute(
                select(Purchase.account_id, Purchase.joined_into_id).where(reference)
            )
        ).first()
        names |= {row.account_id} if row is not None else set()
        reference = (
            Purchase.id == row.joined_into_id
            if row is not None and row.joined_into_id is not None
            else None
        )
    return own_account_id if names <= {None, own_account_id} else None


def _named_by_an_event(account_id: ColumnElement[str | None] | str) -> ColumnElement[bool]:
    """A signed event of Razorpay about the payment names exactly this shop."""
    return exists().where(
        PaymentStateTransition.payment_attempt_id == PaymentAttempt.id,
        PaymentStateTransition.evidence_source == PaymentEvidenceSource.VERIFIED_WEBHOOK.value,
        WebhookEvent.id == PaymentStateTransition.webhook_event_id,
        WebhookEvent.payload["account_id"].astext == account_id,
    )


async def own_account_if_not_contradicted(
    session_factory: SessionFactory, own_account_id: str | None
) -> str | None:
    """The setting, unless it is wrong: our key answered about a payment of another shop.

    A key reads only its own account, and a signed event says whose the payment is. Then nothing
    is named after the setting, and answers have no shop, as if the setting were not there.
    """
    if own_account_id is None:
        return None
    async with session_factory() as session:
        contradicted = await session.scalar(
            select(
                exists().where(
                    PaymentAttempt.account_id != own_account_id,
                    exists().where(
                        PaymentStateTransition.payment_attempt_id == PaymentAttempt.id,
                        PaymentStateTransition.evidence_source
                        == PaymentEvidenceSource.PROVIDER_PAYMENT_API.value,
                    ),
                    _named_by_an_event(PaymentAttempt.account_id.expression),
                )
            )
        )
    if contradicted:
        LOGGER.error("The account of the Razorpay key is not the one in the settings")
        return None
    return own_account_id


async def let_the_event_name_the_shop(
    session: AsyncSession, *, provider: str, reference: str, account_id: str, named_at: datetime
) -> None:
    """A signed event names a shop. A name that only the setting gave gives way to it.

    ``reference`` is the order of the payment, or the payment itself. Nothing changes where an
    event or a confirmed report of a shop gave the old name: such an event is refused, as always.
    Call this before the payment is locked.
    """
    row = (
        await session.execute(
            select(Purchase.id, Purchase.joined_into_id).where(
                Purchase.provider == provider, Purchase.provider_reference == reference
            )
        )
    ).first()
    while row is not None and row.joined_into_id is not None:
        row = (
            await session.execute(
                select(Purchase.id, Purchase.joined_into_id).where(
                    Purchase.id == row.joined_into_id
                )
            )
        ).first()
    if row is None:
        return
    of_purchase = or_(Purchase.id == row.id, Purchase.joined_into_id == row.id)
    group = select(Purchase.id).where(of_purchase)
    wrong = {
        *await session.scalars(select(Purchase.account_id).where(of_purchase)),
        *await session.scalars(
            select(PaymentAttempt.account_id).where(PaymentAttempt.purchase_id.in_(group))
        ),
    } - {None, account_id}
    if len(wrong) != 1:
        return
    (old,) = wrong
    if await session.scalar(
        select(
            or_(
                exists().where(PaymentAttempt.purchase_id.in_(group), _named_by_an_event(old)),
                exists().where(
                    OrderRegistration.provider == provider,
                    OrderRegistration.account_id == old,
                    OrderRegistration.status == OrderRegistrationStatus.VERIFIED.value,
                    OrderRegistration.provider_order_id.in_(
                        select(Purchase.provider_reference).where(of_purchase)
                    ),
                ),
            )
        )
    ):
        return
    LOGGER.error("A signed event corrects the shop of purchase %s", row.id)
    payments = await session.scalars(
        select(PaymentAttempt)
        .where(PaymentAttempt.purchase_id.in_(group), PaymentAttempt.account_id == old)
        .order_by(PaymentAttempt.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    for payment in payments:
        payment.account_id = account_id
    await session.flush()
    await rename_the_shop(session, purchase_id=row.id, old=old, new=account_id, named_at=named_at)


def _one_number(unnamed: type[Purchase], named: type[Purchase]) -> tuple[ColumnElement[bool], ...]:
    """A purchase without a shop, and one of a shop, with the same number."""
    merchant = PurchaseReferenceType.MERCHANT.value
    return (
        unnamed.reference_type == merchant,
        unnamed.account_id.is_(None),
        unnamed.joined_into_id.is_(None),
        named.provider == unnamed.provider,
        named.reference_type == merchant,
        named.account_id.is_not(None),
        named.joined_into_id.is_(None),
        # Without a shop, the reference is a colon and the number.
        func.substr(named.provider_reference, func.strpos(named.provider_reference, ":"))
        == unnamed.provider_reference,
    )


async def shop_is_not_proven(session: AsyncSession, purchase_id: UUID) -> bool:
    """Whether another purchase with this number may be the same one, because one has no shop."""
    unnamed, named = aliased(Purchase), aliased(Purchase)
    purchase = (
        await session.execute(
            select(Purchase.provider, Purchase.account_id, Purchase.provider_reference).where(
                Purchase.id == purchase_id,
                Purchase.reference_type == PurchaseReferenceType.MERCHANT.value,
            )
        )
    ).first()
    if purchase is None:
        return False
    number = purchase.provider_reference.partition(":")[2]
    return bool(
        await session.scalar(
            select(
                exists().where(
                    unnamed.provider == purchase.provider,
                    unnamed.provider_reference == f":{number}",
                    *_one_number(unnamed, named),
                    or_(unnamed.id == purchase_id, named.id == purchase_id),
                )
            )
        )
    )


@dataclass(frozen=True, slots=True)
class UnnamedShopResult:
    # Purchases that got the name one of their orders has.
    named: int = 0
    # Recovery cases that a person has now.
    given_to_person: int = 0


async def look_after_unnamed_shops(
    session_factory: SessionFactory, *, reference_time: datetime
) -> UnnamedShopResult:
    """Finish a name that could not be given at once, and hand over what no event cleared up."""
    if reference_time.tzinfo is None or reference_time.utcoffset() is None:
        raise ValueError("The time must be timezone-aware")
    return UnnamedShopResult(
        named=await _finish_names(session_factory, reference_time),
        given_to_person=await _give_to_a_person(session_factory, reference_time),
    )


async def _finish_names(session_factory: SessionFactory, now: datetime) -> int:
    order = aliased(Purchase)
    async with session_factory() as session:
        waiting = (
            await session.execute(
                select(Purchase.id, func.min(order.account_id))
                .join(order, order.joined_into_id == Purchase.id)
                .where(
                    Purchase.reference_type == PurchaseReferenceType.MERCHANT.value,
                    Purchase.account_id.is_(None),
                    Purchase.joined_into_id.is_(None),
                    order.account_id.is_not(None),
                )
                .group_by(Purchase.id)
                # Orders of two shops in it: nobody can name it.
                .having(func.count(func.distinct(order.account_id)) == 1)
                .limit(BATCH_SIZE)
            )
        ).tuples()
        found = list(waiting)
    named = 0
    for purchase_id, account_id in found:
        if account_id is None:
            continue
        async with session_factory.begin() as session:
            purchase = await session.get_one(Purchase, purchase_id, with_for_update=True)
            await name_the_purchase(session, purchase, account_id, named_at=now)
            named += purchase.account_id is not None
    return named


async def _give_to_a_person(session_factory: SessionFactory, now: datetime) -> int:
    """Only cases that wait. A step that a person decides about is with a person already."""
    unnamed, named = aliased(Purchase), aliased(Purchase)
    held = (
        select(RecoveryCase.id, unnamed.id, named.id)
        .select_from(RecoveryCase)
        .join(unnamed, true())
        .join(named, RecoveryCase.purchase_id.in_((unnamed.id, named.id)))
        .where(
            *_one_number(unnamed, named),
            func.greatest(unnamed.created_at, named.created_at) <= now - WAIT_FOR_A_SIGNED_EVENT,
            RecoveryCase.status == RecoveryCaseStatus.WAITING.value,
            RecoveryCase.link_withdrawal_reason.is_(None),
        )
        .order_by(RecoveryCase.id)
        .limit(BATCH_SIZE)
    )
    async with session_factory() as session:
        found = list((await session.execute(held)).tuples())
    given = 0
    for case_id, unnamed_id, named_id in found:
        async with session_factory.begin() as session:
            # Under the lock: an event may have ended the doubt, or a round took the case.
            recovery_case = await session.scalar(
                select(RecoveryCase)
                .where(
                    RecoveryCase.id == case_id,
                    RecoveryCase.status == RecoveryCaseStatus.WAITING.value,
                )
                .with_for_update(skip_locked=True)
            )
            if recovery_case is None or not await shop_is_not_proven(session, unnamed_id):
                continue
            recovery_case.status = RecoveryCaseStatus.ESCALATED.value
            recovery_case.next_action_at = None
            recovery_case.version += 1
            await append_recovery_audit_event(
                session,
                recovery_case_id=case_id,
                request=RecoveryAuditAppendRequest(
                    event_type="purchase.shop_not_proven",
                    actor_type=RecoveryAuditActor.SYSTEM,
                    event_data={
                        "purchase_without_a_shop": str(unnamed_id),
                        "purchase_of_the_shop": str(named_id),
                        "reason": "same_number_and_the_shop_is_not_proven",
                    },
                    occurred_at=now,
                ),
            )
            given += 1
    return given
