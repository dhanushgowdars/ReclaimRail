"""What a report of the shop does to a recovery that is already running.

The rules refuse every new step for a purchase that was ended or costs something else now. What
is left is what already exists: a payment link that Razorpay would still take money on. This look
marks such a case, and the late-success guard then cancels the link before it closes the case, as
it does after a payment. An open address is closed by its own regular look.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final
from uuid import UUID

from sqlalchemy import ColumnElement, and_, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.order_registration import OrderRegistration, OrderRegistrationStatus
from app.db.models.original_order import LIVE_ADDRESS_STATES, ResumeSession
from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import Purchase, PurchaseReferenceType, PurchaseStatus
from app.db.models.purchase_ending import PurchaseStatusReport
from app.db.models.recovery import RecoveryAction, RecoveryAuditActor, RecoveryCase
from app.domain.purchase_endings.reports import Standing, can_change_again, why_not_to_ask
from app.domain.recovery import RecoveryCaseStatus
from app.services.link_withdrawal import (
    AMOUNT_CHANGED_REASON,
    ENDED_BY_SHOP_REASON,
    link_may_exist,
)
from app.services.order_registration_facts import belongs_to_purchase
from app.services.purchase_report_store import load_shop_standing
from app.services.purchase_service import TERMINAL_CASE_STATUS_VALUES, lock_purchase_for_attempt
from app.services.recovery_audit_store import (
    RecoveryAuditAppendRequest,
    append_recovery_audit_event,
)
from app.services.recovery_compensation_service import lock_actions_before_case

LOGGER = logging.getLogger("reclaimrail.purchase-endings")
SessionFactory = async_sessionmaker[AsyncSession]
# The shop can still report an amount that fits. After that long without one, the case is over.
AMOUNT_WAIT: Final = timedelta(days=3)


@dataclass(frozen=True, slots=True)
class WithdrawResult:
    looked_at: int = 0
    withdrawn: int = 0
    failed: int = 0


def _address_is_open(purchase_id: UUID) -> ColumnElement[bool]:
    return exists().where(
        ResumeSession.purchase_id == purchase_id,
        or_(
            ResumeSession.state.in_(LIVE_ADDRESS_STATES),
            and_(ResumeSession.payment_reported_at.is_not(None), ResumeSession.state != "paid"),
        ),
    )


def the_shop_said(*also: ColumnElement[bool]) -> ColumnElement[bool]:
    """A report about the purchase of the query around it, for which ``also`` holds as well."""
    report = PurchaseStatusReport
    by_number = exists().where(
        *also,
        Purchase.reference_type == PurchaseReferenceType.MERCHANT.value,
        report.account_id == Purchase.account_id,
        Purchase.provider_reference == report.account_id + ":" + report.purchase_number,
    )
    by_order = exists().where(
        *also,
        belongs_to_purchase(Purchase.id),
        report.account_id == OrderRegistration.account_id,
        report.purchase_number == OrderRegistration.merchant_reference,
    )
    return or_(by_number, by_order)


async def _reported_cases(session: AsyncSession, *, at_most: int) -> tuple[UUID, ...]:
    rows = await session.scalars(
        select(RecoveryCase.id)
        .join(Purchase, Purchase.id == RecoveryCase.purchase_id)
        .where(
            RecoveryCase.status.not_in(TERMINAL_CASE_STATUS_VALUES),
            RecoveryCase.link_withdrawal_reason.is_(None),
            Purchase.status != PurchaseStatus.PAID.value,
            the_shop_said(),
        )
        .order_by(func.random())
        .limit(at_most)
    )
    return tuple(rows)


async def withdraw_reported_recoveries(
    session_factory: SessionFactory, *, now: datetime, at_most: int = 200
) -> WithdrawResult:
    """One case at a time, each in its own transaction. Asking again changes nothing more."""
    async with session_factory() as session:
        case_ids = await _reported_cases(session, at_most=at_most)
    withdrawn = failed = 0
    for case_id in case_ids:
        try:
            async with session_factory.begin() as session:
                withdrawn += await _withdraw(session, case_id, now=now)
        except Exception as error:
            LOGGER.error("A reported purchase cannot be looked at: %s", type(error).__name__)
            failed += 1
    return WithdrawResult(len(case_ids), withdrawn, failed)


async def _withdraw(session: AsyncSession, case_id: UUID, *, now: datetime) -> bool:
    await lock_actions_before_case(session, case_id)
    recovery_case = await session.get_one(
        RecoveryCase, case_id, with_for_update=True, populate_existing=True
    )
    attempt = await session.get_one(
        PaymentAttempt,
        recovery_case.payment_attempt_id,
        with_for_update=True,
        populate_existing=True,
    )
    purchase = await lock_purchase_for_attempt(session, attempt, observed_at=now)
    if (
        recovery_case.status in TERMINAL_CASE_STATUS_VALUES
        or recovery_case.link_withdrawal_reason is not None
        or purchase.status == PurchaseStatus.PAID.value
        or await session.scalar(select(_address_is_open(purchase.id)))
    ):
        return False
    standing = await load_shop_standing(session, purchase_id=purchase.id)
    against = why_not_to_ask(
        standing, amount_minor=recovery_case.amount_minor, currency=recovery_case.currency
    )
    if against is None:
        return False
    actions = await session.scalars(
        select(RecoveryAction).where(RecoveryAction.recovery_case_id == case_id)
    )
    link_exists = link_may_exist(recovery_case, actions)
    if not link_exists and recovery_case.status == RecoveryCaseStatus.ESCALATED.value:
        # A person has it already, and nothing can be paid through us.
        return False
    if can_change_again(against) and not link_exists:
        latest = await session.scalar(
            select(func.max(PurchaseStatusReport.received_at)).where(
                PurchaseStatusReport.account_id == purchase.account_id,
                PurchaseStatusReport.purchase_number.in_(await _numbers(session, purchase)),
            )
        )
        waited = latest is not None and now >= latest + AMOUNT_WAIT
        if not waited and not await _new_order_is_there(session, purchase, standing):
            return False
    reason = AMOUNT_CHANGED_REASON if can_change_again(against) else ENDED_BY_SHOP_REASON
    recovery_case.link_withdrawal_reason = reason
    recovery_case.next_action_at = now
    recovery_case.version += 1
    await session.flush()
    await append_recovery_audit_event(
        session,
        recovery_case_id=case_id,
        request=RecoveryAuditAppendRequest(
            event_type="recovery.purchase_ending.reported",
            actor_type=RecoveryAuditActor.SYSTEM,
            event_data={
                "reported": against.value,
                "withdrawal_reason": reason,
                "a_link_may_be_open": link_exists,
            },
            occurred_at=now,
        ),
    )
    return True


async def _new_order_is_there(session: AsyncSession, purchase: Purchase, said: Standing) -> bool:
    """The customer has an order with the new amount. The old case only stands in the way of it."""
    return bool(
        await session.scalar(
            select(
                exists().where(
                    belongs_to_purchase(purchase.id),
                    OrderRegistration.status == OrderRegistrationStatus.VERIFIED.value,
                    OrderRegistration.amount_minor == said.amount_minor,
                    OrderRegistration.currency == said.currency,
                )
            )
        )
    )


async def _numbers(session: AsyncSession, purchase: Purchase) -> list[str]:
    registered = await session.scalars(
        select(OrderRegistration.merchant_reference).where(belongs_to_purchase(purchase.id))
    )
    return [*registered, purchase.provider_reference.removeprefix(f"{purchase.account_id}:")]
