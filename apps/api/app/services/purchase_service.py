"""Purchase-wide payment facts shared by every recovery decision.

A customer may try to pay for one order several times. Each try is its own
Razorpay payment, so no single payment can answer "is this order paid?". The
purchase row answers it, and it is the lock that keeps recovery to one case.

A shop may also open several Razorpay orders for one purchase, and every recovery
link has an order of its own. Each order keeps its row and points at the purchase it
belongs to. Moving recovery cases between purchases needs the case locks first, so an
order that already has payments or cases is joined in two steps: the link is recorded
here, which pauses recovery, and ``settle_purchase_joins`` moves the rows.

Lock order across the application is approval, action, case, payment attempt,
purchase, and among purchases always from an order to the purchase it points at. An address
on the original order and a message to the shop come after the purchase.
"""

import logging
from collections.abc import Collection, Sequence
from datetime import datetime
from enum import StrEnum
from typing import Final
from uuid import UUID, uuid4

from sqlalchemy import Case, ColumnElement, and_, case, exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import (
    Purchase,
    PurchasePaidSource,
    PurchaseReferenceType,
    PurchaseStatus,
)
from app.db.models.recovery import (
    RecoveryAction,
    RecoveryApproval,
    RecoveryApprovalStatus,
    RecoveryCase,
)
from app.domain.payments import STOP_RECOVERY_STATES, PaymentState
from app.domain.recovery import RecoveryCaseStatus
from app.services.original_order_credit import (
    credit_address_payment,
    find_address_payment,
    move_credit,
)

LOGGER = logging.getLogger("reclaimrail.purchases")
SUCCESSFUL_PAYMENT_STATE_VALUES = frozenset(state.value for state in STOP_RECOVERY_STATES)
# Razorpay did not say that the link ends when it must, or still takes money after that moment.
NO_DEADLINE_REASON: Final = "payment_link_deadline_not_confirmed"
AFTER_DEADLINE_REASON: Final = "payment_link_open_after_deadline"
# Until Razorpay confirms the end of such a link, the purchase gets no second case beside it.
DEADLINE_REASONS: Final = frozenset({NO_DEADLINE_REASON, AFTER_DEADLINE_REASON})
TERMINAL_CASE_STATUS_VALUES = frozenset(
    {
        RecoveryCaseStatus.RECOVERED.value,
        RecoveryCaseStatus.EXHAUSTED.value,
        RecoveryCaseStatus.CANCELLED.value,
    },
)
JOINED_PURCHASE_REASON = "purchase_joined_another"


class PurchaseConflictError(ValueError):
    """Raised when payment evidence cannot belong to the purchase it names."""


def _require_timezone_aware(value: datetime) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Purchase time must be timezone-aware")


def purchase_reference(payment_attempt: PaymentAttempt) -> tuple[PurchaseReferenceType, str]:
    if payment_attempt.provider_order_id:
        return PurchaseReferenceType.ORDER, payment_attempt.provider_order_id
    return PurchaseReferenceType.PAYMENT, payment_attempt.provider_payment_id


def payment_attempt_succeeded(payment_attempt: PaymentAttempt) -> bool:
    return (
        payment_attempt.current_state in SUCCESSFUL_PAYMENT_STATE_VALUES
        or payment_attempt.late_authorization_detected_at is not None
    )


def record_purchase_success(
    purchase: Purchase,
    *,
    source: PurchasePaidSource,
    provider_payment_ids: Collection[str],
    paid_at: datetime,
    refunded: bool = False,
    recovery_case_id: UUID | None = None,
) -> bool:
    """Record one successful payment. Return whether the purchase changed.

    A purchase never goes back to unpaid. A second, different successful payment
    is flagged for a person; it is never refunded automatically.
    """
    _require_timezone_aware(paid_at)
    payment_ids = tuple(sorted(provider_payment_ids))

    if purchase.status != PurchaseStatus.PAID.value:
        purchase.status = PurchaseStatus.PAID.value
        purchase.paid_at = paid_at
        purchase.paid_source = source.value
        purchase.paid_provider_payment_id = payment_ids[0] if payment_ids else None
        purchase.paid_recovery_case_id = recovery_case_id
        purchase.version += 1
        return True

    if purchase.paid_provider_payment_id in payment_ids:
        # The same payment, reported again or by a second source. Knowing that it
        # came through our link or our address is the more specific fact.
        if (
            source is PurchasePaidSource.RECOVERY_LINK
            and purchase.paid_source != PurchasePaidSource.RECOVERY_LINK.value
        ) or (
            source is PurchasePaidSource.RESUMED_ORDER
            and purchase.paid_source == PurchasePaidSource.CUSTOMER_PAYMENT.value
        ):
            purchase.paid_source = source.value
            purchase.paid_recovery_case_id = recovery_case_id
            purchase.version += 1
            return True
        return False

    if (
        source is PurchasePaidSource.RECOVERY_LINK
        and purchase.paid_source == PurchasePaidSource.RECOVERY_LINK.value
        and purchase.paid_recovery_case_id in {None, recovery_case_id}
        and (purchase.paid_provider_payment_id is None or not payment_ids)
    ):
        # The one recovery link is reported again, with or without payment IDs.
        if purchase.paid_provider_payment_id is None and payment_ids:
            purchase.paid_provider_payment_id = payment_ids[0]
            purchase.version += 1
            return True
        return False

    if purchase.possible_double_payment_at is not None:
        if (
            source is PurchasePaidSource.RECOVERY_LINK
            and purchase.possible_double_payment_id is None
            and payment_ids
        ):
            # Only an answer about a link leaves a payment without a name. This is its name.
            purchase.possible_double_payment_id = payment_ids[0]
            purchase.version += 1
            return True
        return False
    if refunded:
        return False

    purchase.possible_double_payment_at = paid_at
    purchase.possible_double_payment_id = payment_ids[0] if payment_ids else None
    purchase.version += 1
    return True


def _succeeded_here() -> ColumnElement[bool]:
    return and_(
        PaymentAttempt.purchase_id == Purchase.id,
        PaymentAttempt.provider == Purchase.provider,
        or_(
            PaymentAttempt.current_state.in_(SUCCESSFUL_PAYMENT_STATE_VALUES),
            PaymentAttempt.late_authorization_detected_at.is_not(None),
        ),
    )


def _returned_in_full() -> ColumnElement[bool]:
    return PaymentAttempt.amount_refunded_minor >= PaymentAttempt.amount_minor


def is_kept_payment() -> ColumnElement[bool]:
    """A payment for this purchase that succeeded and was not returned in full.

    The two that the purchase names count also when their own row does not say yet that they
    succeeded, or belongs to an order that is still being joined.
    """
    return and_(
        or_(
            and_(
                PaymentAttempt.provider == Purchase.provider,
                PaymentAttempt.provider_payment_id.in_(
                    (Purchase.paid_provider_payment_id, Purchase.possible_double_payment_id),
                ),
            ),
            _succeeded_here(),
        ),
        ~_returned_in_full(),
    )


def double_payment_is_open() -> ColumnElement[bool]:
    """Two payments or more succeeded, and more than one of them is still with the shop.

    The purchase names two payments and there may be more, so its payments are counted. A named one
    that is not among them counts too, unless it was returned: it may not be stored yet, or belong
    to an order that is still being joined. An order that was joined keeps its mark, but its
    payments count for the purchase that it joined.
    """
    stored = (
        select(func.count())
        .select_from(PaymentAttempt)
        .where(_succeeded_here(), ~_returned_in_full())
        .correlate(Purchase)
        .scalar_subquery()
    )
    paid_id, double_id = Purchase.paid_provider_payment_id, Purchase.possible_double_payment_id

    def only_named(name: ColumnElement[str | None], *same: ColumnElement[bool]) -> Case[int]:
        known = exists().where(
            PaymentAttempt.provider == Purchase.provider,
            PaymentAttempt.provider_payment_id == name,
            or_(_returned_in_full(), _succeeded_here()),
        )
        return case((or_(known, *same), 0), else_=1)

    return and_(
        Purchase.possible_double_payment_at.is_not(None),
        Purchase.joined_at.is_(None),
        stored
        + only_named(paid_id.expression)
        + only_named(double_id.expression, double_id == paid_id)
        > 1,
    )


async def purchase_is_paid_twice(session: AsyncSession, purchase: Purchase) -> bool:
    if purchase.possible_double_payment_at is None:
        return False
    return bool(
        await session.scalar(select(double_payment_is_open()).where(Purchase.id == purchase.id))
    )


async def load_kept_payments(
    session: AsyncSession, purchase_ids: Collection[UUID]
) -> dict[UUID, list[PaymentAttempt]]:
    """The stored payments of each purchase that are still with the shop, the oldest first."""
    kept: dict[UUID, list[PaymentAttempt]] = {purchase_id: [] for purchase_id in purchase_ids}
    rows = await session.execute(
        select(Purchase.id, PaymentAttempt)
        .join(PaymentAttempt, is_kept_payment())
        .where(Purchase.id.in_(purchase_ids))
        .order_by(PaymentAttempt.payment_created_at, PaymentAttempt.provider_payment_id)
    )
    for purchase_id, payment in rows.tuples():
        kept[purchase_id].append(payment)
    return kept


def two_payments_to_show(
    purchase: Purchase, kept: Sequence[PaymentAttempt]
) -> tuple[str | None, str | None]:
    """Which two payments a person should compare. One that was returned is none of them, as long
    as two others are known."""
    named = purchase.paid_provider_payment_id, purchase.possible_double_payment_id
    numbers = [payment.provider_payment_id for payment in kept]
    likeliest = (
        *(name for name in named if name in numbers),
        *reversed([number for number in numbers if number not in named]),
        # The second name was given last. A payment without a row here keeps it.
        *(name for name in reversed(named) if name not in numbers),
    )
    first, second = likeliest[:2]
    return (second, first) if second == purchase.paid_provider_payment_id else (first, second)


async def name_double_payment(
    session: AsyncSession,
    purchase: Purchase,
    *,
    told_payment_ids: Collection[str | None] = (),
    told_at: datetime | None = None,
) -> bool:
    """Name the payment that the purchase has to name, beside the one that paid it first.

    A stored payment of this purchase is counted without a name. One that only an answer of
    Razorpay or a joined order names is not, so it comes first and never loses its name while it
    may be kept. Otherwise, when the two that are named are not both kept any more, the newest one
    is named, so that the purchase does not name a payment that is back with the customer. None
    is a payment on our link that Razorpay did not name. The caller holds the purchase lock.
    """
    if purchase.possible_double_payment_at is None:
        return False
    await session.flush()
    paid_id, double_id = purchase.paid_provider_payment_id, purchase.possible_double_payment_id
    returned = set(
        await session.scalars(
            select(PaymentAttempt.provider_payment_id).where(
                PaymentAttempt.provider == purchase.provider,
                PaymentAttempt.provider_payment_id.in_({double_id, *told_payment_ids} - {None}),
                _returned_in_full(),
            )
        )
    )
    kept = (await load_kept_payments(session, [purchase.id]))[purchase.id]
    counted = {item.provider_payment_id for item in kept if item.purchase_id == purchase.id}

    def needs_its_name(payment_id: str | None) -> bool:
        return payment_id != paid_id and payment_id not in returned and payment_id not in counted

    if needs_its_name(double_id):
        return False
    new = sorted(
        (item for item in told_payment_ids if needs_its_name(item)), key=lambda x: x or "~"
    )
    if new and told_at is not None:
        name, since = new[0], told_at
    else:
        if double_id != paid_id and {paid_id, double_id} <= {
            payment.provider_payment_id for payment in kept
        }:
            return False
        others = [payment for payment in kept if payment.provider_payment_id != paid_id]
        if not others:
            return False
        newest = max(others, key=lambda item: (_succeeded_at(item), item.provider_payment_id))
        name, since = newest.provider_payment_id, _succeeded_at(newest)
        if name == double_id:
            return False
    purchase.possible_double_payment_id = name
    purchase.possible_double_payment_at = since
    purchase.version += 1
    await session.flush()
    return True


def names_a_returned_payment() -> ColumnElement[bool]:
    """The warning is open, and ``name_double_payment`` has another payment to name."""
    returned = exists().where(
        PaymentAttempt.provider == Purchase.provider,
        PaymentAttempt.provider_payment_id == Purchase.possible_double_payment_id,
        _returned_in_full(),
    )
    return and_(
        double_payment_is_open(),
        or_(
            returned,
            Purchase.possible_double_payment_id == Purchase.paid_provider_payment_id,
        ),
    )


def _succeeded_at(payment_attempt: PaymentAttempt) -> datetime:
    return payment_attempt.late_authorization_detected_at or (
        # The newest event is about a refund, perhaps days later.
        payment_attempt.payment_created_at
        if payment_attempt.refund_changed_at is not None
        else payment_attempt.state_event_created_at
    )


def purchase_join_pending(purchase: Purchase) -> bool:
    """Whether this order belongs to another purchase but is not merged in yet."""
    return purchase.joined_into_id is not None and purchase.joined_at is None


def merchant_purchase_reference(account_id: str | None, merchant_reference: str) -> str:
    return f"{account_id or ''}:{merchant_reference}"


async def _lock_or_create(
    session: AsyncSession,
    *,
    provider: str,
    reference_type: PurchaseReferenceType,
    reference: str,
    account_id: str | None,
    amount_minor: int,
    currency: str,
    observed_at: datetime,
) -> Purchase:
    await session.execute(
        insert(Purchase)
        .values(
            id=uuid4(),
            provider=provider,
            reference_type=reference_type.value,
            provider_reference=reference,
            account_id=account_id,
            amount_minor=amount_minor,
            currency=currency,
            status=PurchaseStatus.UNPAID.value,
            version=0,
            created_at=observed_at,
            updated_at=observed_at,
        )
        .on_conflict_do_nothing(constraint="uq_purchases_provider_reference"),
    )
    return (
        await session.execute(
            select(Purchase)
            .where(Purchase.provider == provider, Purchase.provider_reference == reference)
            .with_for_update()
            .execution_options(populate_existing=True),
        )
    ).scalar_one()


async def _lock_purchase(session: AsyncSession, purchase_id: UUID) -> Purchase:
    return (
        await session.execute(
            select(Purchase)
            .where(Purchase.id == purchase_id)
            .with_for_update()
            .execution_options(populate_existing=True),
        )
    ).scalar_one()


async def _lock_merchant_purchase(
    session: AsyncSession,
    *,
    order: Purchase,
    merchant_reference: str,
    observed_at: datetime,
) -> Purchase:
    """The one row for a purchase number of one shop.

    Two shops may use the same number. Evidence that names no shop therefore has a row of its own.
    It never joins the row of a shop, and a shop never takes it over because of the number alone.
    Only a name for one of its orders moves it, see ``name_the_purchase`` (T-152).
    """
    await _lock_number(session, order.provider, merchant_reference)
    return await _lock_or_create(
        session,
        provider=order.provider,
        reference_type=PurchaseReferenceType.MERCHANT,
        reference=merchant_purchase_reference(order.account_id, merchant_reference),
        account_id=order.account_id,
        amount_minor=order.amount_minor,
        currency=order.currency,
        observed_at=observed_at,
    )


def _number_key(provider: str, number: str) -> ColumnElement[int]:
    return func.hashtextextended(f"{provider}:{number}", 0)


async def _lock_number(session: AsyncSession, provider: str, number: str) -> None:
    await session.execute(select(func.pg_advisory_xact_lock(_number_key(provider, number))))


async def name_the_purchase(
    session: AsyncSession, purchase: Purchase, account_id: str, *, named_at: datetime
) -> None:
    """One of its orders is known to belong to this shop, so the whole purchase does.

    Everything in a purchase without a shop came through one key, so it is of one account. If the
    shop has this number already, the two purchases become one: the join is recorded here and
    settled like the join of an order. The caller holds the lock of ``purchase``.
    """
    if (
        purchase.account_id is not None
        or purchase.joined_into_id is not None
        or purchase.reference_type != PurchaseReferenceType.MERCHANT.value
    ):
        return
    number = purchase.provider_reference.partition(":")[2]
    # The lock of everybody who looks this number up. They take it before the row, and we hold the
    # row already, so we never wait for it. ``name_known_purchases`` tries again.
    if not await session.scalar(
        select(func.pg_try_advisory_xact_lock(_number_key(purchase.provider, number)))
    ):
        return
    if await session.scalar(
        select(
            exists().where(
                Purchase.joined_into_id == purchase.id,
                Purchase.account_id.is_not(None),
                Purchase.account_id != account_id,
            )
        )
    ):
        LOGGER.error("Orders of two shops are in purchase %s. It stays without one", purchase.id)
        return
    named = merchant_purchase_reference(account_id, number)
    target_id = await session.scalar(
        select(Purchase.id).where(
            Purchase.provider == purchase.provider, Purchase.provider_reference == named
        )
    )
    purchase.account_id = account_id
    if target_id is None:
        purchase.provider_reference = named
        await session.flush()
        return
    # The number without a shop is free again for an answer that nobody can name.
    purchase.provider_reference = f":joined:{purchase.id}"
    await _join_order(
        session, order=purchase, target_id=target_id, joined_at=named_at, except_attempt_id=None
    )
    if purchase.joined_at is not None:
        await _point_orders_at(session, purchase=purchase, target_id=target_id)


async def rename_the_shop(
    session: AsyncSession, *, purchase_id: UUID, old: str, new: str, named_at: datetime
) -> None:
    """The purchase and its orders have a wrong shop. The caller knows that no event gave it."""
    orders = await session.scalars(
        select(Purchase)
        .where(Purchase.joined_into_id == purchase_id, Purchase.account_id == old)
        .order_by(Purchase.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    for order in orders:
        order.account_id = new
    provider, reference = (
        await session.execute(
            select(Purchase.provider, Purchase.provider_reference).where(Purchase.id == purchase_id)
        )
    ).one()
    await _lock_number(session, provider, reference.partition(":")[2])
    purchase = await _lock_purchase(session, purchase_id)
    if purchase.account_id != old:
        return
    if purchase.reference_type != PurchaseReferenceType.MERCHANT.value:
        purchase.account_id = new
        await session.flush()
        return
    purchase.account_id = None
    await session.flush()
    await name_the_purchase(session, purchase, new, named_at=named_at)


async def _point_orders_at(session: AsyncSession, *, purchase: Purchase, target_id: UUID) -> None:
    """Joining stays one step deep, because most readers look only one step far."""
    await session.execute(
        update(Purchase)
        .where(Purchase.joined_into_id == purchase.id)
        .values(joined_into_id=target_id)
    )


async def _lock_root(
    session: AsyncSession,
    purchase: Purchase,
    *,
    through_pending: bool,
) -> Purchase:
    while purchase.joined_into_id is not None and (
        through_pending or purchase.joined_at is not None
    ):
        purchase = await _lock_purchase(session, purchase.joined_into_id)
    return purchase


async def _join_order(
    session: AsyncSession,
    *,
    order: Purchase,
    target_id: UUID,
    joined_at: datetime,
    except_attempt_id: UUID | None,
) -> None:
    """Point an order at its purchase. The caller holds the order's lock."""
    if order.joined_into_id is not None or target_id == order.id:
        return
    in_use = await session.scalar(
        select(
            or_(
                exists().where(
                    PaymentAttempt.purchase_id == order.id,
                    PaymentAttempt.id != except_attempt_id
                    if except_attempt_id is not None
                    else PaymentAttempt.id.is_not(None),
                ),
                exists().where(RecoveryCase.purchase_id == order.id),
            ),
        ),
    )
    order.joined_into_id = target_id
    order.version += 1
    if not in_use and order.status == PurchaseStatus.UNPAID.value:
        order.joined_at = joined_at
    await session.flush()


async def _recovery_purchase_id(
    session: AsyncSession, payment_attempt: PaymentAttempt
) -> UUID | None:
    """The purchase a recovery link was made for, when this payment names the link.

    Everybody can write a note with any ID. A payment of another shop never joins the purchase.
    """
    if payment_attempt.recovery_action_id is None:
        return None
    return await session.scalar(
        select(RecoveryCase.purchase_id)
        .join(RecoveryAction, RecoveryAction.recovery_case_id == RecoveryCase.id)
        .join(Purchase, Purchase.id == RecoveryCase.purchase_id)
        .where(
            RecoveryAction.id == payment_attempt.recovery_action_id,
            # Razorpay's API does not name the account, so one side may be unknown yet.
            or_(Purchase.account_id.is_(None), Purchase.account_id == payment_attempt.account_id)
            if payment_attempt.account_id is not None
            else Purchase.id.is_not(None),
            RecoveryCase.currency == payment_attempt.currency,
            RecoveryCase.amount_minor == payment_attempt.amount_minor,
        ),
    )


async def _was_made_on_our_link(
    session: AsyncSession, purchase: Purchase, payment_attempt: PaymentAttempt
) -> bool:
    """Whether this is the payment that an answer about our link left without a name."""
    ours = [RecoveryCase.purchase_id == purchase.id]
    if purchase.paid_provider_payment_id is None:
        if purchase.paid_recovery_case_id is None:
            return False
        ours.append(RecoveryCase.id == purchase.paid_recovery_case_id)
    elif purchase.possible_double_payment_at is None or purchase.possible_double_payment_id:
        return False
    names = [RecoveryAction.id == payment_attempt.recovery_action_id]
    if payment_attempt.provider_order_id is not None:
        names.append(RecoveryAction.provider_order_id == payment_attempt.provider_order_id)
    return bool(
        await session.scalar(
            select(
                exists().where(
                    RecoveryAction.recovery_case_id == RecoveryCase.id, *ours, or_(*names)
                )
            )
        )
    )


async def lock_purchase_for_attempt(
    session: AsyncSession,
    payment_attempt: PaymentAttempt,
    *,
    observed_at: datetime,
) -> Purchase:
    """Create or lock the attempt's purchase and fold in the attempt's result.

    The caller must already hold the payment-attempt lock. The returned purchase is
    the one that owns the recovery slot, unless ``purchase_join_pending`` is true.
    """
    _require_timezone_aware(observed_at)
    reference_type, reference = purchase_reference(payment_attempt)
    order = await _lock_or_create(
        session,
        provider=payment_attempt.provider,
        reference_type=reference_type,
        reference=reference,
        account_id=payment_attempt.account_id,
        amount_minor=payment_attempt.amount_minor,
        currency=payment_attempt.currency,
        observed_at=observed_at,
    )

    if (
        order.account_id is not None
        and payment_attempt.account_id is not None
        and order.account_id != payment_attempt.account_id
    ):
        raise PurchaseConflictError("Payment account does not match its purchase")
    if order.currency != payment_attempt.currency:
        raise PurchaseConflictError("Payment currency does not match its purchase")
    if order.account_id is None and payment_attempt.account_id is not None:
        order.account_id = payment_attempt.account_id
    if payment_attempt.account_id is None:
        # Razorpay's API does not name the account. A stop for the shop must still find it.
        payment_attempt.account_id = order.account_id

    if (
        order.joined_into_id is None
        and order.reference_type != PurchaseReferenceType.MERCHANT.value
    ):
        target: Purchase | None = None
        recovery_purchase_id = await _recovery_purchase_id(session, payment_attempt)
        if recovery_purchase_id is not None and recovery_purchase_id != order.id:
            target = await _lock_root(
                session,
                await _lock_purchase(session, recovery_purchase_id),
                through_pending=True,
            )
        elif payment_attempt.merchant_reference is not None:
            target = await _lock_merchant_purchase(
                session,
                order=order,
                merchant_reference=payment_attempt.merchant_reference,
                observed_at=observed_at,
            )
        if target is not None:
            await _join_order(
                session,
                order=order,
                target_id=target.id,
                joined_at=observed_at,
                except_attempt_id=payment_attempt.id,
            )

    purchase = await _lock_root(session, order, through_pending=False)

    if payment_attempt.purchase_id != purchase.id:
        previous_purchase_id = payment_attempt.purchase_id
        payment_attempt.purchase_id = purchase.id
        if previous_purchase_id is not None:
            # An event named the order after the payment was first stored.
            cases = await session.execute(
                select(RecoveryCase)
                .where(RecoveryCase.payment_attempt_id == payment_attempt.id)
                .order_by(RecoveryCase.opened_at, RecoveryCase.id),
            )
            await _move_cases(
                session,
                cases=tuple(cases.scalars()),
                target=purchase,
                moved_at=observed_at,
            )

    if payment_attempt_succeeded(payment_attempt):
        through_us = await find_address_payment(session, purchase=purchase, attempt=payment_attempt)
        source, case_id = PurchasePaidSource.CUSTOMER_PAYMENT, None
        if through_us is not None and through_us.basis is not None:
            source = PurchasePaidSource.RESUMED_ORDER
            case_id = through_us.address.recovery_case_id
        elif await _was_made_on_our_link(session, purchase, payment_attempt):
            source, case_id = PurchasePaidSource.RECOVERY_LINK, purchase.paid_recovery_case_id
        record_purchase_success(
            purchase,
            source=source,
            recovery_case_id=case_id,
            provider_payment_ids=(payment_attempt.provider_payment_id,),
            paid_at=_succeeded_at(payment_attempt),
            refunded=payment_attempt.current_state == PaymentState.REFUNDED.value,
        )
        if through_us is not None:
            await credit_address_payment(
                session, purchase=purchase, attempt=payment_attempt, found=through_us
            )
        await name_double_payment(session, purchase)

    await session.flush()
    return purchase


def _holds_recovery_slot(recovery_case: RecoveryCase) -> bool:
    return (
        recovery_case.status not in TERMINAL_CASE_STATUS_VALUES
        and recovery_case.link_withdrawal_reason is None
    )


async def _move_cases(
    session: AsyncSession,
    *,
    cases: Collection[RecoveryCase],
    target: Purchase,
    moved_at: datetime,
) -> tuple[RecoveryCase, ...]:
    """Move cases to a purchase. Return the ones that lost the recovery slot.

    The purchase keeps the recovery it already has. The other one is withdrawn by
    the late-success guard, which cancels its link before it closes the case.
    """
    slot_taken = bool(
        await session.scalar(
            select(
                exists().where(
                    RecoveryCase.purchase_id == target.id,
                    RecoveryCase.status.not_in(TERMINAL_CASE_STATUS_VALUES),
                    or_(
                        RecoveryCase.link_withdrawal_reason.is_(None),
                        and_(
                            RecoveryCase.link_withdrawal_reason.in_(DEADLINE_REASONS),
                            RecoveryCase.active_payment_link_id.is_not(None),
                        ),
                    ),
                ),
            ),
        ),
    )
    withdrawn: list[RecoveryCase] = []
    for recovery_case in cases:
        if recovery_case.purchase_id == target.id:
            continue
        if _holds_recovery_slot(recovery_case):
            if slot_taken:
                recovery_case.link_withdrawal_reason = JOINED_PURCHASE_REASON
                recovery_case.next_action_at = moved_at
                withdrawn.append(recovery_case)
            slot_taken = True
        recovery_case.purchase_id = target.id
        recovery_case.version += 1
        await session.flush()
    return tuple(withdrawn)


async def attach_recovery_link_order(
    session: AsyncSession,
    *,
    action: RecoveryAction,
    recovery_case: RecoveryCase,
    provider: str,
    order_id: str | None,
    observed_at: datetime,
) -> None:
    """Tie the order behind a recovery link to the purchase the link was made for.

    A failed or successful payment on the link then counts for that purchase even
    when Razorpay's payment event does not name the link.
    """
    if order_id is None or recovery_case.purchase_id is None:
        return
    action.provider_order_id = order_id
    order = await _lock_or_create(
        session,
        provider=provider,
        reference_type=PurchaseReferenceType.ORDER,
        reference=order_id,
        account_id=None,
        amount_minor=recovery_case.amount_minor,
        currency=recovery_case.currency,
        observed_at=observed_at,
    )
    if order.joined_into_id is None and order.id != recovery_case.purchase_id:
        # Joins are followed to the end, so the case's purchase needs no lock here.
        await _join_order(
            session,
            order=order,
            target_id=recovery_case.purchase_id,
            joined_at=observed_at,
            except_attempt_id=None,
        )


class RegisteredOrderProblem(StrEnum):
    ANOTHER_ACCOUNT = "another_account"
    ANOTHER_PURCHASE = "belongs_to_another_purchase"
    AMOUNT_DIFFERS = "purchase_amount_differs"
    CURRENCY_DIFFERS = "purchase_currency_differs"


async def attach_registered_order(
    session: AsyncSession,
    *,
    provider: str,
    order_id: str,
    account_id: str,
    merchant_reference: str,
    amount_minor: int,
    currency: str,
    observed_at: datetime,
    other_amount_accepted: bool = False,
) -> tuple[Purchase, RegisteredOrderProblem | None]:
    """Tie an order that a shop reported, and Razorpay confirmed, to the shop's purchase.

    Nothing about payment changes here. An order that already belongs to a purchase is never
    moved to another one. The caller holds the locks of the cases, if any.
    """
    _require_timezone_aware(observed_at)
    order = await _lock_or_create(
        session,
        provider=provider,
        reference_type=PurchaseReferenceType.ORDER,
        reference=order_id,
        account_id=account_id,
        amount_minor=amount_minor,
        currency=currency,
        observed_at=observed_at,
    )
    if order.account_id not in (None, account_id):
        return order, RegisteredOrderProblem.ANOTHER_ACCOUNT
    if order.currency != currency:
        return order, RegisteredOrderProblem.CURRENCY_DIFFERS
    if await session.scalar(
        select(exists().where(RecoveryAction.provider_order_id == order_id)),
    ):
        # The order behind one of our own links.
        return order, RegisteredOrderProblem.ANOTHER_PURCHASE
    if order.joined_into_id is not None:
        root = await _lock_root(session, order, through_pending=True)
        same = root.reference_type == PurchaseReferenceType.MERCHANT.value and (
            root.provider_reference.partition(":")[2] == merchant_reference
            and root.account_id in (None, account_id)
        )
        if not same:
            return order, RegisteredOrderProblem.ANOTHER_PURCHASE
        order.account_id = account_id
        await session.flush()
        await name_the_purchase(session, root, account_id, named_at=observed_at)
        return order, None

    order.account_id = account_id
    root = await _lock_merchant_purchase(
        session,
        order=order,
        merchant_reference=merchant_reference,
        observed_at=observed_at,
    )
    if root.currency != currency:
        return order, RegisteredOrderProblem.CURRENCY_DIFFERS
    if root.amount_minor != amount_minor and not other_amount_accepted:
        return order, RegisteredOrderProblem.AMOUNT_DIFFERS
    await _join_order(
        session,
        order=order,
        target_id=root.id,
        joined_at=observed_at,
        except_attempt_id=None,
    )
    return order, None


async def discover_pending_purchase_joins(
    session: AsyncSession,
    *,
    batch_size: int = 100,
) -> tuple[UUID, ...]:
    result = await session.execute(
        select(Purchase.id)
        .where(Purchase.joined_into_id.is_not(None), Purchase.joined_at.is_(None))
        .order_by(Purchase.updated_at, Purchase.id)
        .limit(batch_size),
    )
    return tuple(result.scalars())


async def settle_purchase_join(
    session: AsyncSession,
    *,
    purchase_id: UUID,
    settled_at: datetime,
) -> tuple[UUID, ...] | None:
    """Merge one order into its purchase. Return the cases that must be withdrawn.

    None means a payment or case arrived while the locks were being taken; the
    caller tries again on its next run.
    """
    _require_timezone_aware(settled_at)
    case_ids = tuple(
        (
            await session.execute(
                select(RecoveryCase.id).where(RecoveryCase.purchase_id == purchase_id),
            )
        ).scalars(),
    )
    if case_ids:
        await session.execute(
            select(RecoveryApproval.id)
            .where(
                RecoveryApproval.recovery_case_id.in_(case_ids),
                RecoveryApproval.status.in_(
                    (RecoveryApprovalStatus.PENDING.value, RecoveryApprovalStatus.APPROVED.value),
                ),
            )
            .order_by(RecoveryApproval.id)
            .with_for_update(),
        )
        await session.execute(
            select(RecoveryAction.id)
            .where(RecoveryAction.recovery_case_id.in_(case_ids))
            .order_by(RecoveryAction.id)
            .with_for_update(),
        )
    cases = tuple(
        (
            await session.execute(
                select(RecoveryCase)
                .where(RecoveryCase.purchase_id == purchase_id)
                .order_by(RecoveryCase.opened_at, RecoveryCase.id)
                .with_for_update(),
            )
        ).scalars(),
    )
    attempts = tuple(
        (
            await session.execute(
                select(PaymentAttempt)
                .where(PaymentAttempt.purchase_id == purchase_id)
                .order_by(PaymentAttempt.id)
                .with_for_update(),
            )
        ).scalars(),
    )
    # Orders before the purchase they point at: this one may have orders of its own.
    await session.execute(
        select(Purchase.id)
        .where(Purchase.joined_into_id == purchase_id)
        .order_by(Purchase.id)
        .with_for_update(),
    )
    order = await _lock_purchase(session, purchase_id)
    if not purchase_join_pending(order):
        return ()
    attempt_count, case_count = (
        await session.execute(
            select(
                select(func.count())
                .where(PaymentAttempt.purchase_id == purchase_id)
                .scalar_subquery(),
                select(func.count())
                .where(RecoveryCase.purchase_id == purchase_id)
                .scalar_subquery(),
            ),
        )
    ).one()
    if (
        attempt_count != len(attempts)
        or case_count != len(cases)
        or {recovery_case.id for recovery_case in cases} != set(case_ids)
    ):
        return None

    target = await _lock_root(session, order, through_pending=True)
    withdrawn = await _move_cases(session, cases=cases, target=target, moved_at=settled_at)
    for attempt in attempts:
        attempt.purchase_id = target.id
    if (
        order.status == PurchaseStatus.PAID.value
        and order.paid_at is not None
        and order.paid_source is not None
    ):
        record_purchase_success(
            target,
            source=PurchasePaidSource(order.paid_source),
            provider_payment_ids=(
                (order.paid_provider_payment_id,) if order.paid_provider_payment_id else ()
            ),
            paid_at=order.paid_at,
            recovery_case_id=order.paid_recovery_case_id,
        )
        if order.possible_double_payment_at is not None:
            record_purchase_success(
                target,
                source=PurchasePaidSource.CUSTOMER_PAYMENT,
                provider_payment_ids=(
                    (order.possible_double_payment_id,) if order.possible_double_payment_id else ()
                ),
                paid_at=order.possible_double_payment_at,
            )
        # The payments of the order are counted for the purchase now. One that has no row here must
        # keep a name, or nobody would know about it any more.
        for payment_id, paid_at in (
            (order.paid_provider_payment_id, order.paid_at),
            (order.possible_double_payment_id, order.possible_double_payment_at),
        ):
            if paid_at is not None:
                await name_double_payment(
                    session, target, told_payment_ids=(payment_id,), told_at=paid_at
                )
    if not await move_credit(session, order=order, target=target):
        # Two confirmed payments for one purchase. The mark "possible double payment" above
        # already brings it to a person, who decides.
        LOGGER.warning("Purchase %s was credited twice before it was joined", target.id)
    order.joined_at = settled_at
    order.version += 1
    target.version += 1
    await session.flush()
    await _point_orders_at(session, purchase=order, target_id=target.id)
    await session.flush()
    return tuple(recovery_case.id for recovery_case in withdrawn)


def purchase_paid_by_other_payment(
    purchase: Purchase,
    *,
    recovery_payment_ids: Collection[str],
    recovery_case_id: UUID | None = None,
) -> bool:
    """Whether a payment other than this case's own recovery link has succeeded."""
    if purchase.status != PurchaseStatus.PAID.value:
        return False
    if purchase.possible_double_payment_at is not None:
        return True
    if purchase.paid_source == PurchasePaidSource.RECOVERY_LINK.value:
        return purchase_blocks_recovery(purchase, recovery_case_id=recovery_case_id)
    return purchase.paid_provider_payment_id not in recovery_payment_ids


def purchase_blocks_recovery(
    purchase: Purchase,
    *,
    recovery_case_id: UUID | None = None,
) -> bool:
    """Whether the late-success guard must act on the purchase.

    A purchase paid only through a case's own recovery link is a recovery, not a late
    success, so it is left to outcome reconciliation. The same holds for its own address on the
    original order, also when a second payment arrives later. Any other case on that purchase
    must still be stopped.
    """
    if purchase.status != PurchaseStatus.PAID.value:
        return False
    if purchase.paid_source == PurchasePaidSource.RESUMED_ORDER.value:
        return purchase.paid_recovery_case_id != recovery_case_id
    if (
        purchase.paid_source != PurchasePaidSource.RECOVERY_LINK.value
        or purchase.possible_double_payment_at is not None
    ):
        return True
    return (
        recovery_case_id is not None
        and purchase.paid_recovery_case_id is not None
        and purchase.paid_recovery_case_id != recovery_case_id
    )
