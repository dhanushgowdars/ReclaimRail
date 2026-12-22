"""Purchase-wide payment facts shared by every recovery decision.

A customer may try to pay for one order several times. Each try is its own
Razorpay payment, so no single payment can answer "is this order paid?". The
purchase row answers it, and it is the lock that keeps recovery to one case.

Lock order across the application is action, case, payment attempt, purchase.
"""

from collections.abc import Collection
from datetime import datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import (
    Purchase,
    PurchasePaidSource,
    PurchaseReferenceType,
    PurchaseStatus,
)
from app.db.models.recovery import RecoveryCase
from app.domain.payments import STOP_RECOVERY_STATES, PaymentState

SUCCESSFUL_PAYMENT_STATE_VALUES = frozenset(state.value for state in STOP_RECOVERY_STATES)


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
        purchase.version += 1
        return True

    if purchase.paid_provider_payment_id in payment_ids:
        # The same payment, reported again or by a second source. Knowing that it
        # came through the recovery link is the more specific fact.
        if (
            source is PurchasePaidSource.RECOVERY_LINK
            and purchase.paid_source != PurchasePaidSource.RECOVERY_LINK.value
        ):
            purchase.paid_source = PurchasePaidSource.RECOVERY_LINK.value
            purchase.version += 1
            return True
        return False

    if (
        source is PurchasePaidSource.RECOVERY_LINK
        and purchase.paid_source == PurchasePaidSource.RECOVERY_LINK.value
        and (purchase.paid_provider_payment_id is None or not payment_ids)
    ):
        # The one recovery link is reported again, with or without payment IDs.
        if purchase.paid_provider_payment_id is None and payment_ids:
            purchase.paid_provider_payment_id = payment_ids[0]
            purchase.version += 1
            return True
        return False

    if refunded or purchase.possible_double_payment_at is not None:
        return False

    purchase.possible_double_payment_at = paid_at
    purchase.possible_double_payment_id = payment_ids[0] if payment_ids else None
    purchase.version += 1
    return True


async def lock_purchase_for_attempt(
    session: AsyncSession,
    payment_attempt: PaymentAttempt,
    *,
    observed_at: datetime,
) -> Purchase:
    """Create or lock the attempt's purchase and fold in the attempt's result.

    The caller must already hold the payment-attempt lock.
    """
    _require_timezone_aware(observed_at)
    reference_type, reference = purchase_reference(payment_attempt)

    await session.execute(
        insert(Purchase)
        .values(
            id=uuid4(),
            provider=payment_attempt.provider,
            reference_type=reference_type.value,
            provider_reference=reference,
            account_id=payment_attempt.account_id,
            amount_minor=payment_attempt.amount_minor,
            currency=payment_attempt.currency,
            status=PurchaseStatus.UNPAID.value,
            version=0,
            created_at=observed_at,
            updated_at=observed_at,
        )
        .on_conflict_do_nothing(constraint="uq_purchases_provider_reference"),
    )
    purchase = (
        await session.execute(
            select(Purchase)
            .where(
                Purchase.provider == payment_attempt.provider,
                Purchase.provider_reference == reference,
            )
            .with_for_update()
            .execution_options(populate_existing=True),
        )
    ).scalar_one()

    if (
        purchase.account_id is not None
        and payment_attempt.account_id is not None
        and purchase.account_id != payment_attempt.account_id
    ):
        raise PurchaseConflictError("Payment account does not match its purchase")
    if purchase.currency != payment_attempt.currency:
        raise PurchaseConflictError("Payment currency does not match its purchase")
    if purchase.account_id is None and payment_attempt.account_id is not None:
        purchase.account_id = payment_attempt.account_id

    if payment_attempt.purchase_id != purchase.id:
        previous_purchase_id = payment_attempt.purchase_id
        payment_attempt.purchase_id = purchase.id
        if previous_purchase_id is not None:
            # An event named the order after the payment was first stored.
            cases = await session.execute(
                select(RecoveryCase).where(
                    RecoveryCase.payment_attempt_id == payment_attempt.id,
                ),
            )
            for recovery_case in cases.scalars():
                recovery_case.purchase_id = purchase.id

    if payment_attempt_succeeded(payment_attempt):
        record_purchase_success(
            purchase,
            source=PurchasePaidSource.CUSTOMER_PAYMENT,
            provider_payment_ids=(payment_attempt.provider_payment_id,),
            paid_at=(
                payment_attempt.late_authorization_detected_at
                or payment_attempt.state_event_created_at
            ),
            refunded=payment_attempt.current_state == PaymentState.REFUNDED.value,
        )

    await session.flush()
    return purchase


def purchase_paid_by_other_payment(
    purchase: Purchase,
    *,
    recovery_payment_ids: Collection[str],
) -> bool:
    """Whether a payment other than the recovery link's own has succeeded."""
    if purchase.status != PurchaseStatus.PAID.value:
        return False
    if purchase.possible_double_payment_at is not None:
        return True
    if purchase.paid_source == PurchasePaidSource.RECOVERY_LINK.value:
        return False
    return purchase.paid_provider_payment_id not in recovery_payment_ids


def purchase_blocks_recovery(purchase: Purchase) -> bool:
    """Whether the late-success guard must act on the purchase.

    A purchase paid only through its own recovery link is a recovery, not a late
    success, so it is left to outcome reconciliation.
    """
    return purchase.status == PurchaseStatus.PAID.value and (
        purchase.paid_source != PurchasePaidSource.RECOVERY_LINK.value
        or purchase.possible_double_payment_at is not None
    )
