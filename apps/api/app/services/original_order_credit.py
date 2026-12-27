"""Which payments came through an address of ours, and the one credit for them (contracts, 36).

It runs in the transaction that marks the purchase as paid, so there is never a sale without its
credit or a credit without its sale. A credit says how the customer paid. It does not say that
they would not have paid without us (DEC-203).
"""

from collections.abc import Collection
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.original_order import CreditRoute, RecoveryCredit, ResumeSession
from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import Purchase
from app.db.models.recovery import RecoveryAction, RecoveryCase
from app.domain.payments import PaymentState
from app.domain.recovery.original_order import AddressState
from app.domain.recovery.shop_messages import Credit

# Razorpay has taken the money. "Authorised" is a promise that can still fall away.
MONEY_TAKEN = (PaymentState.CAPTURED.value, PaymentState.REFUNDED.value)


@dataclass(frozen=True, slots=True)
class AddressPayment:
    """A payment on the original order that was started after its address was opened."""

    address: ResumeSession
    # None: it was started after the end of the address, and no browser reported it.
    basis: Credit | None


async def lock_cases_with_actions(session: AsyncSession, case_ids: Collection[UUID]) -> None:
    """Action, then case: the order in which the whole application takes its locks."""
    await session.execute(
        select(RecoveryAction.id)
        .where(RecoveryAction.recovery_case_id.in_(case_ids))
        .order_by(RecoveryAction.id)
        .with_for_update(key_share=True)
    )
    await session.execute(
        select(RecoveryCase.id)
        .where(RecoveryCase.id.in_(case_ids))
        .order_by(RecoveryCase.id)
        .with_for_update()
    )


async def lock_recovery_of_order(
    session: AsyncSession, *, provider: str, provider_order_id: str | None
) -> None:
    """Call this before a payment is locked. A payment on an order with an address writes a
    credit, which points at the case. Taking the case only then would block an opening of the
    page that holds the case and waits for the purchase."""
    if provider_order_id is None:
        return
    case_ids = (
        await session.scalars(
            select(ResumeSession.recovery_case_id)
            .where(
                ResumeSession.provider == provider,
                ResumeSession.provider_order_id == provider_order_id,
            )
            .distinct()
        )
    ).all()
    if case_ids:
        await lock_cases_with_actions(session, case_ids)


async def find_address_payment(
    session: AsyncSession, *, purchase: Purchase, attempt: PaymentAttempt
) -> AddressPayment | None:
    """The address behind a payment, locked. A payment that began before the opening has none."""
    if attempt.provider_order_id is None:
        return None
    address = await session.scalar(
        select(ResumeSession)
        .join(RecoveryCase, RecoveryCase.id == ResumeSession.recovery_case_id)
        .where(
            ResumeSession.provider == attempt.provider,
            ResumeSession.provider_order_id == attempt.provider_order_id,
            # Razorpay gives whole seconds, so a payment begun in the second of the opening may be
            # ours, and usually is: just before it Razorpay listed no payment that had not failed.
            # One begun elsewhere in that same second counts too, with the weaker basis.
            func.date_trunc("second", ResumeSession.opened_at) <= attempt.payment_created_at,
            ResumeSession.amount_minor == attempt.amount_minor,
            ResumeSession.currency == attempt.currency,
            RecoveryCase.purchase_id == purchase.id,
        )
        .order_by(
            func.coalesce(
                ResumeSession.reported_payment_id == attempt.provider_payment_id, False
            ).desc(),
            ResumeSession.opened_at.desc(),
        )
        .limit(1)
        .with_for_update(of=ResumeSession)
        .execution_options(populate_existing=True)
    )
    if address is None:
        return None
    end = min(address.expires_at, address.ended_at or address.expires_at)
    if address.reported_payment_id == attempt.provider_payment_id:
        basis: Credit | None = Credit.REPORTED_BY_ADDRESS
    elif attempt.payment_created_at <= end:
        basis = Credit.PAID_WHILE_ADDRESS_OPEN
    else:
        basis = None
    return AddressPayment(address, basis)


async def credit_address_payment(
    session: AsyncSession, *, purchase: Purchase, attempt: PaymentAttempt, found: AddressPayment
) -> None:
    """Close the address as paid and store the credit, once. The caller holds the purchase."""
    address = found.address
    if attempt.current_state not in MONEY_TAKEN:
        return
    if address.paid_at is None:
        address.state = AddressState.PAID.value
        address.paid_at = attempt.state_event_created_at
        address.paid_payment_id = attempt.provider_payment_id
    # The database checks a credit against the rows as they are stored.
    await session.flush()
    if found.basis is None or purchase.paid_provider_payment_id != attempt.provider_payment_id:
        # Not through us, or a second payment beside another one. A person looks at the second.
        return
    credit = await session.scalar(
        select(RecoveryCredit).where(RecoveryCredit.purchase_id == purchase.id)
    )
    if credit is None:
        session.add(
            RecoveryCredit(
                purchase_id=purchase.id,
                provider=attempt.provider,
                provider_payment_id=attempt.provider_payment_id,
                recovery_case_id=address.recovery_case_id,
                recovery_action_id=address.recovery_action_id,
                route=CreditRoute.ORIGINAL_ORDER.value,
                basis=found.basis.value,
                resume_session_id=address.id,
                amount_minor=attempt.amount_minor,
                currency=attempt.currency,
                credited_at=attempt.state_event_created_at,
            )
        )
    elif (
        credit.provider_payment_id == attempt.provider_payment_id
        and found.basis is Credit.REPORTED_BY_ADDRESS
        and credit.basis == Credit.PAID_WHILE_ADDRESS_OPEN.value
    ):
        credit.basis = found.basis.value
    await session.flush()


async def move_credit(session: AsyncSession, *, order: Purchase, target: Purchase) -> bool:
    """Give the credit of a joined order to its purchase. False: both have one, for a person."""
    credit = await session.scalar(
        select(RecoveryCredit).where(RecoveryCredit.purchase_id == order.id)
    )
    if credit is None:
        return True
    if await session.scalar(
        select(RecoveryCredit.id).where(RecoveryCredit.purchase_id == target.id)
    ):
        return False
    await session.flush()
    credit.purchase_id = target.id
    await session.flush()
    return True
