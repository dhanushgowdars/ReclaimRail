"""What a shop has reported about the orders of one purchase. Read only, one place.

Planning, approval, execution, the fresh check and the case page all read it here. A report
can only add caution: while it is open, or just after the customer started a new order, nobody
is asked to pay. It is never read as a payment.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final
from uuid import UUID

from sqlalchemy import ColumnElement, String, and_, cast, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, aliased

from app.core.config import get_settings
from app.db.models.order_registration import OrderRegistration, OrderRegistrationStatus
from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import Purchase, PurchaseReferenceType
from app.domain.payments.check_schedule import SHORTEST_CHECK_GAP

# A person closed the question of an order that Razorpay never settled.
CHECKS_ENDED: Final = "checks_ended"


@dataclass(frozen=True, slots=True)
class RegisteredOrder:
    """One order a shop reported for a purchase."""

    registration_id: UUID
    provider_order_id: str
    status: str
    # Nobody may be asked to pay while this is true.
    open: bool
    # A person has to decide something.
    needs_person: bool
    review_reason: str | None
    check_problem: str | None
    registered_at: datetime
    verified_at: datetime | None
    payments_checked_at: datetime | None
    next_check_at: datetime | None
    # We know at least one payment try on this order.
    payment_known: bool
    # How long a customer with a new order is left alone. Configurable, and not yet measured.
    hold: timedelta

    @property
    def new_order_until(self) -> datetime | None:
        if self.status != OrderRegistrationStatus.VERIFIED.value or self.payment_known:
            return None
        return self.registered_at + self.hold


def registration_needs_person(registration: OrderRegistration) -> bool:
    return registration.review_reason is not None and registration.reviewed_at is None


def registration_is_open(registration: OrderRegistration) -> bool:
    if (
        registration_needs_person(registration)
        or registration.status == OrderRegistrationStatus.PENDING.value
    ):
        return True
    return (
        registration.status == OrderRegistrationStatus.VERIFIED.value
        and registration.payments_checked_at is None
        # Reaching this line with that reason means that a person closed the question.
        and registration.review_reason != CHECKS_ENDED
    )


def belongs_to_purchase(purchase_id: UUID | InstrumentedAttribute[UUID]) -> ColumnElement[bool]:
    """The report names this purchase or one of its orders. Only the shop's own report counts."""
    row, root = aliased(Purchase), aliased(Purchase)
    of_another_shop = (
        select(root.id)
        .where(
            root.id == purchase_id,
            root.account_id.is_not(None),
            root.account_id != OrderRegistration.account_id,
        )
        .correlate_except(root)
        .exists()
    )
    number = func.substr(row.provider_reference, func.strpos(row.provider_reference, ":") + 1)
    # The query around it may stand two levels deep, and SQLAlchemy looks only one level up.
    named = select(row.id).where(
        or_(row.id == purchase_id, row.joined_into_id == purchase_id),
        row.provider == OrderRegistration.provider,
        # A row without a known account matches nobody, so another shop cannot pause it.
        row.account_id == OrderRegistration.account_id,
        or_(
            row.id == OrderRegistration.purchase_id,
            and_(
                row.reference_type == PurchaseReferenceType.ORDER.value,
                row.provider_reference == OrderRegistration.provider_order_id,
            ),
            and_(
                row.reference_type == PurchaseReferenceType.MERCHANT.value,
                or_(
                    number == OrderRegistration.merchant_reference,
                    # Reported once for this purchase and once for another one.
                    and_(
                        OrderRegistration.review_reason.is_not(None),
                        OrderRegistration.reviewed_at.is_(None),
                        OrderRegistration.other_claims.contains(
                            func.jsonb_build_array(
                                func.jsonb_build_object(
                                    "merchant_reference",
                                    cast(number, String),
                                ),
                            ),
                        ),
                    ),
                ),
            ),
        ),
    )
    return and_(named.correlate_except(row).exists(), ~of_another_shop)


def _payment_known() -> ColumnElement[bool]:
    return exists().where(
        PaymentAttempt.provider == OrderRegistration.provider,
        PaymentAttempt.provider_order_id == OrderRegistration.provider_order_id,
    )


async def load_registered_orders(
    session: AsyncSession, *, purchase_id: UUID
) -> tuple[RegisteredOrder, ...]:
    """Every report about this purchase that still means something, oldest first.

    A refused report that a person has closed is history and is left out.
    """
    hold = timedelta(minutes=get_settings().new_order_hold_minutes)
    rows = await session.execute(
        select(OrderRegistration, _payment_known().label("payment_known"))
        .where(
            belongs_to_purchase(purchase_id),
            or_(
                OrderRegistration.status != OrderRegistrationStatus.REFUSED.value,
                OrderRegistration.reviewed_at.is_(None),
            ),
        )
        .order_by(OrderRegistration.registered_at, OrderRegistration.provider_order_id),
    )
    return tuple(
        RegisteredOrder(
            registration_id=item.id,
            provider_order_id=item.provider_order_id,
            status=item.status,
            open=registration_is_open(item),
            needs_person=registration_needs_person(item),
            review_reason=item.review_reason if registration_needs_person(item) else None,
            check_problem=item.check_problem,
            registered_at=item.registered_at,
            verified_at=item.verified_at,
            payments_checked_at=item.payments_checked_at,
            next_check_at=item.next_check_at,
            payment_known=payment_known,
            hold=hold,
        )
        for item, payment_known in rows.tuples()
    )


async def check_registered_orders_soon(
    session: AsyncSession, *, purchase_id: UUID, now: datetime
) -> None:
    """Bring the next question about the reported orders forward, never closer than the
    normal gap and never while Razorpay keeps failing.

    The caller holds the purchase. A report that is being checked right now is left alone.
    """
    due = await session.scalars(
        select(OrderRegistration.id)
        .where(
            belongs_to_purchase(purchase_id),
            OrderRegistration.next_check_at > now,
            OrderRegistration.consecutive_failures == 0,
            OrderRegistration.claim_token.is_(None),
        )
        .with_for_update(skip_locked=True),
    )
    ids = tuple(due)
    if ids:
        await session.execute(
            update(OrderRegistration)
            .where(OrderRegistration.id.in_(ids))
            .values(
                next_check_at=func.least(
                    OrderRegistration.next_check_at,
                    func.greatest(
                        now,
                        func.coalesce(
                            OrderRegistration.last_checked_at + SHORTEST_CHECK_GAP,
                            now,
                        ),
                    ),
                ),
            )
            .execution_options(synchronize_session=False),
        )
