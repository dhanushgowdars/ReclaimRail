"""Finds the orders a shop reported that nobody tried to pay, and keeps a list with counts.

It only reads what the checks of reported orders already know. Razorpay is not asked, no case is
opened, no permission is looked up and no message is written. The table for the list comes with the
shared schema; until then there is one in memory.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Final, Protocol

from sqlalchemy import func, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.order_registration import OrderRegistration, OrderRegistrationStatus
from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import Purchase, PurchaseStatus
from app.domain.abandoned.rules import (
    LONGEST_WAIT,
    AbandonedCheckout,
    AbandonedCounts,
    CheckoutState,
    ReportedOrder,
    ReportedPurchase,
    check_wait,
    count,
    judge,
)
from app.services.order_registration_facts import registration_is_open
from app.services.purchase_ending_service import (
    PROVIDER,
    PurchaseKey,
    PurchaseReportStore,
    load_standing,
    purchase_rows,
)

# Razorpay is asked about an order for seven days. Older ones cannot change any more.
LOOK_BACK: Final = LONGEST_WAIT + timedelta(days=1)
# What a later look can add to an entry of the list.
# It only goes up: a purchase that was tried can still be paid.
_LATER: Final = {CheckoutState.TRIED: 1, CheckoutState.ENDED: 2, CheckoutState.PAID: 3}


class AbandonedStore(Protocol):
    async def note(self, found: AbandonedCheckout) -> bool:
        """Once per ``found.key``. True: it is new."""
        ...

    async def not_paid(
        self, noticed_since: datetime, *, at_most: int
    ) -> Sequence[AbandonedCheckout]:
        """Entries noticed since then whose ``later`` is not "paid"."""
        ...

    async def note_later(self, changed: AbandonedCheckout) -> None: ...


@dataclass
class AbandonedInMemory:
    kept: dict[tuple[str, str, str], AbandonedCheckout] = field(default_factory=dict)

    async def note(self, found: AbandonedCheckout) -> bool:
        return self.kept.setdefault(found.key, found) is found

    async def not_paid(
        self, noticed_since: datetime, *, at_most: int
    ) -> Sequence[AbandonedCheckout]:
        return [
            item
            for item in self.kept.values()
            if item.later is not CheckoutState.PAID and item.noticed_at >= noticed_since
        ][:at_most]

    async def note_later(self, changed: AbandonedCheckout) -> None:
        self.kept[changed.key] = changed


def _order(row: OrderRegistration) -> ReportedOrder:
    answered = (
        row.payments_checked_at is not None
        and row.consecutive_failures == 0
        and row.check_problem is None
        # A question that is on its way has no answer yet.
        and row.claim_token is None
        # A person asked for another look, and it did not happen yet.
        and row.last_checked_at is not None
        and row.last_checked_at >= row.checking_since
    )
    return ReportedOrder(
        order_id=row.provider_order_id,
        amount_minor=row.amount_minor,
        currency=row.currency,
        registered_at=row.registered_at,
        confirmed=row.status == OrderRegistrationStatus.VERIFIED.value
        and not registration_is_open(row),
        empty_at=row.last_checked_at if answered else None,
    )


async def load_reported_purchase(
    session: AsyncSession, key: PurchaseKey, *, endings: PurchaseReportStore
) -> ReportedPurchase | None:
    rows = tuple(
        await session.scalars(
            select(OrderRegistration)
            .where(
                OrderRegistration.provider == PROVIDER,
                OrderRegistration.account_id == key.account_id,
                OrderRegistration.merchant_reference == key.purchase_number,
            )
            .order_by(OrderRegistration.registered_at, OrderRegistration.provider_order_id)
        )
    )
    # Refused and closed by a person: nobody can pay this order any more. A payment that was tried
    # on it before still counts below.
    current = [
        row
        for row in rows
        if row.status != OrderRegistrationStatus.REFUSED.value or row.reviewed_at is None
    ]
    if not current:
        return None
    purchases = purchase_rows(key)
    tried = await session.scalar(
        select(func.count())
        .select_from(PaymentAttempt)
        .where(
            PaymentAttempt.provider == PROVIDER,
            or_(
                PaymentAttempt.purchase_id.in_(purchases),
                PaymentAttempt.provider_order_id.in_([row.provider_order_id for row in rows]),
            ),
        )
    )
    paid = await session.scalar(
        select(func.count())
        .select_from(Purchase)
        .where(
            Purchase.status == PurchaseStatus.PAID.value,
            or_(
                Purchase.id.in_(purchases),
                Purchase.id.in_([row.purchase_id for row in rows if row.purchase_id is not None]),
            ),
        )
    )
    return ReportedPurchase(
        account_id=key.account_id,
        purchase_number=key.purchase_number,
        orders=tuple(_order(row) for row in current),
        tried=bool(tried),
        paid=bool(paid),
        standing=await load_standing(endings, key),
    )


@dataclass(frozen=True, slots=True)
class AbandonedLook:
    counts: AbandonedCounts
    newly_noticed: tuple[AbandonedCheckout, ...]
    # Entries of the list about which something is known now.
    changed: tuple[AbandonedCheckout, ...]
    # There are more purchases than were looked at. The counts are then not the whole truth.
    incomplete: bool


async def look_for_abandoned_checkouts(
    session: AsyncSession,
    *,
    store: AbandonedStore,
    endings: PurchaseReportStore,
    after: timedelta,
    now: datetime,
    at_most: int = 500,
) -> AbandonedLook:
    """Look at every purchase reported in the last seven days. ``after`` is the waiting time."""
    check_wait(after)
    if now.utcoffset() is None:
        raise ValueError("The time of the look needs a time zone")
    named = tuple_(OrderRegistration.account_id, OrderRegistration.merchant_reference)
    found = (
        await session.execute(
            select(OrderRegistration.account_id, OrderRegistration.merchant_reference)
            .where(OrderRegistration.provider == PROVIDER)
            .group_by(named)
            .having(func.max(OrderRegistration.registered_at) >= now - LOOK_BACK)
            .order_by(func.max(OrderRegistration.registered_at).desc(), named)
            .limit(at_most + 1)
        )
    ).tuples()
    keys = [PurchaseKey(*each) for each in found]
    purchases: dict[PurchaseKey, ReportedPurchase] = {}
    for key in keys[:at_most]:
        purchase = await load_reported_purchase(session, key, endings=endings)
        if purchase is not None:
            purchases[key] = purchase

    noticed = []
    for purchase in purchases.values():
        if judge(purchase, now=now, after=after) is not CheckoutState.ABANDONED:
            continue
        order = purchase.newest
        entry = AbandonedCheckout(
            account_id=purchase.account_id,
            purchase_number=purchase.purchase_number,
            order_id=order.order_id,
            amount_minor=order.amount_minor,
            currency=order.currency,
            order_registered_at=order.registered_at,
            waited=after,
            noticed_at=now,
        )
        if await store.note(entry):
            noticed.append(entry)

    changed = []
    for entry in await store.not_paid(now - 2 * LOOK_BACK, at_most=at_most):
        key = PurchaseKey(entry.account_id, entry.purchase_number)
        current = purchases.get(key) or await load_reported_purchase(session, key, endings=endings)
        state = judge(current, now=now, after=after) if current is not None else None
        known = _LATER[entry.later] if entry.later is not None else 0
        if state is not None and _LATER.get(state, 0) > known:
            later = replace(entry, later=state, later_at=now)
            await store.note_later(later)
            changed.append(later)
    return AbandonedLook(
        counts=count(purchases.values(), now=now, after=after),
        newly_noticed=tuple(noticed),
        changed=tuple(changed),
        incomplete=len(keys) > at_most,
    )
