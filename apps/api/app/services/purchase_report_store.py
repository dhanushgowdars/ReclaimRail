"""Keeps what a shop said about a purchase, late payments and abandoned checkouts in PostgreSQL.

Every store works in the session it is given, and the caller commits. So a rule that reads a report
sees the same picture of the database as everything else it decides with.
"""

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Final
from uuid import UUID, uuid4

from sqlalchemy import (
    ColumnElement,
    Select,
    and_,
    case,
    exists,
    func,
    literal,
    or_,
    select,
    tuple_,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.db.models.order_registration import OrderRegistration
from app.db.models.payment import PaymentAttempt
from app.db.models.payment_refund import PaymentRefundNotice
from app.db.models.purchase import Purchase, PurchaseReferenceType
from app.db.models.purchase_ending import (
    AbandonedCheckoutRecord,
    LatePaymentRecord,
    PurchaseStatusReport,
)
from app.domain.abandoned.rules import AbandonedCheckout, CheckoutState
from app.domain.payments import RefundKind
from app.domain.purchase_endings.late_payments import HAS_MONEY
from app.domain.purchase_endings.reports import (
    NOTHING_REPORTED,
    PurchaseReport,
    PurchaseStatus,
    Standing,
    standing,
)
from app.services.order_registration_facts import belongs_to_purchase
from app.services.purchase_ending_service import (
    PROVIDER,
    LatePayment,
    LockedReports,
    PurchaseKey,
    ReportedPage,
    StoredReport,
)


def _report(row: PurchaseStatusReport) -> StoredReport:
    return StoredReport(
        report=PurchaseReport(
            version=1,
            event_id=row.event_id,
            purchase_number=row.purchase_number,
            sequence=row.sequence,
            status=PurchaseStatus(row.status),
            occurred_at=row.occurred_at,
            amount_minor=row.amount_minor,
            currency=row.currency,
        ),
        received_at=row.received_at,
        contradicts=row.contradicts,
    )


def _of(key: PurchaseKey) -> Select[tuple[PurchaseStatusReport]]:
    return (
        select(PurchaseStatusReport)
        .where(
            PurchaseStatusReport.account_id == key.account_id,
            PurchaseStatusReport.purchase_number == key.purchase_number,
        )
        .order_by(PurchaseStatusReport.id)
    )


class _Locked:
    def __init__(
        self, session: AsyncSession, key: PurchaseKey, reports: Sequence[StoredReport]
    ) -> None:
        self._session, self._key, self._reports = session, key, list(reports)

    @property
    def reports(self) -> Sequence[StoredReport]:
        return self._reports

    async def add(self, report: StoredReport) -> None:
        said = report.report
        self._session.add(
            PurchaseStatusReport(
                account_id=self._key.account_id,
                purchase_number=self._key.purchase_number,
                event_id=said.event_id,
                sequence=said.sequence,
                status=said.status.value,
                amount_minor=said.amount_minor,
                currency=said.currency,
                occurred_at=said.occurred_at,
                received_at=report.received_at,
                contradicts=report.contradicts,
            )
        )
        await self._session.flush()
        self._reports.append(report)


def _with_a_person() -> ColumnElement[bool]:
    """A person has this late payment before them, or closed it knowing all about its refunds."""
    refund = PaymentRefundNotice
    return or_(
        LatePaymentRecord.resolved_at.is_(None),
        ~or_(
            exists().where(
                refund.payment_attempt_id == PaymentAttempt.id,
                refund.kind == RefundKind.FAILED.value,
                refund.received_at > LatePaymentRecord.resolved_at,
            ),
            and_(
                PaymentAttempt.refund_unclear_minor > 0,
                PaymentAttempt.refund_changed_at > LatePaymentRecord.resolved_at,
            ),
        ),
    )


class StoredReports:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @asynccontextmanager
    async def locked(self, key: PurchaseKey) -> AsyncIterator[LockedReports]:
        """The lock is on the number and not on a row: a report may come before its order. It
        ends with the transaction of the caller."""
        name = f"purchase-status:{key.account_id}:{key.purchase_number}"
        await self._session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(name, 0)))
        )
        yield _Locked(self._session, key, await self.reports(key))

    async def reports(self, key: PurchaseKey) -> Sequence[StoredReport]:
        return tuple(_report(row) for row in await self._session.scalars(_of(key)))

    async def reported_purchases(self, *, after: PurchaseKey | None, at_most: int) -> ReportedPage:
        """Of one page, only those with money that no late payment names yet. The list of reports
        only grows, so a round never reads all of it."""
        report = PurchaseStatusReport
        money = and_(
            PaymentAttempt.provider == PROVIDER,
            PaymentAttempt.current_state.in_([state.value for state in HAS_MONEY]),
            ~exists().where(
                LatePaymentRecord.account_id == report.account_id,
                LatePaymentRecord.payment_id == PaymentAttempt.provider_payment_id,
                _with_a_person(),
            ),
        )
        order, root = aliased(Purchase), aliased(Purchase)
        by_purchase = (
            select(PaymentAttempt.id)
            .join(order, order.id == PaymentAttempt.purchase_id)
            .join(root, root.id == func.coalesce(order.joined_into_id, order.id))
            .where(
                money,
                root.provider == PROVIDER,
                root.account_id == report.account_id,
                root.reference_type == PurchaseReferenceType.MERCHANT.value,
                root.provider_reference == report.account_id + ":" + report.purchase_number,
            )
        )
        by_order = (
            select(PaymentAttempt.id)
            .join(
                OrderRegistration,
                OrderRegistration.provider_order_id == PaymentAttempt.provider_order_id,
            )
            .where(
                money,
                OrderRegistration.provider == PROVIDER,
                OrderRegistration.account_id == report.account_id,
                OrderRegistration.merchant_reference == report.purchase_number,
            )
        )
        name = tuple_(report.account_id, report.purchase_number)
        next_ones = select(report.account_id, report.purchase_number).distinct()
        if after is not None:
            next_ones = next_ones.where(
                name > tuple_(literal(after.account_id), literal(after.purchase_number))
            )
        page = [
            PurchaseKey(*row)
            for row in (
                await self._session.execute(
                    next_ones.order_by(report.account_id, report.purchase_number).limit(at_most)
                )
            ).tuples()
        ]
        if not page:
            return ReportedPage((), None)
        first, last = page[0], page[-1]
        rows = await self._session.execute(
            select(report.account_id, report.purchase_number)
            .where(
                name >= tuple_(literal(first.account_id), literal(first.purchase_number)),
                name <= tuple_(literal(last.account_id), literal(last.purchase_number)),
                or_(
                    by_purchase.correlate(report).exists(),
                    by_order.correlate(report).exists(),
                ),
            )
            .distinct()
            .order_by(report.account_id, report.purchase_number)
        )
        return ReportedPage(
            tuple(PurchaseKey(*row) for row in rows.tuples()),
            last if len(page) == at_most else None,
        )

    async def open_late_payment(self, found: LatePayment) -> bool:
        """Once, and once more when the refund failed after a person had closed it. The row they
        closed stays as it is."""
        if await self._session.scalar(
            select(
                exists().where(
                    LatePaymentRecord.account_id == found.purchase.account_id,
                    LatePaymentRecord.payment_id == found.payment.payment_id,
                    PaymentAttempt.provider == PROVIDER,
                    PaymentAttempt.provider_payment_id == found.payment.payment_id,
                    _with_a_person(),
                )
            )
        ):
            return False
        new = await self._session.scalar(
            insert(LatePaymentRecord)
            .values(
                id=uuid4(),
                account_id=found.purchase.account_id,
                purchase_number=found.purchase.purchase_number,
                payment_id=found.payment.payment_id,
                payment_state=found.payment.state.value,
                amount_minor=found.payment.amount_minor,
                refunded_minor=found.payment.refunded_minor,
                currency=found.payment.currency,
                reason=found.reason.value,
                noticed_at=found.noticed_at,
            )
            .on_conflict_do_nothing(
                index_elements=("account_id", "payment_id"),
                index_where=LatePaymentRecord.resolved_at.is_(None),
            )
            .returning(LatePaymentRecord.id)
        )
        return new is not None


async def load_shop_standing(session: AsyncSession, *, purchase_id: UUID) -> Standing:
    """What the shop says about this purchase now. ``purchase_id`` is the one of all its orders.

    An order can be registered under a number before it is joined into the purchase of that number,
    so both ways to the number are looked at.
    """
    keys = {
        PurchaseKey(account_id, number)
        for account_id, number in (
            await session.execute(
                select(OrderRegistration.account_id, OrderRegistration.merchant_reference)
                .where(belongs_to_purchase(purchase_id))
                .distinct()
            )
        ).tuples()
    }
    own = (
        await session.execute(
            select(Purchase.account_id, Purchase.provider_reference).where(
                Purchase.id == purchase_id,
                Purchase.reference_type == PurchaseReferenceType.MERCHANT.value,
                Purchase.account_id.is_not(None),
            )
        )
    ).one_or_none()
    if own is not None:
        keys.add(PurchaseKey(own[0], own[1].removeprefix(f"{own[0]}:")))
    if not keys:
        return NOTHING_REPORTED
    said: dict[PurchaseKey, list[PurchaseReport]] = {}
    for row in await session.scalars(
        select(PurchaseStatusReport)
        .where(
            or_(
                *(
                    and_(
                        PurchaseStatusReport.account_id == key.account_id,
                        PurchaseStatusReport.purchase_number == key.purchase_number,
                    )
                    for key in keys
                )
            )
        )
        .order_by(PurchaseStatusReport.id)
    ):
        said.setdefault(PurchaseKey(row.account_id, row.purchase_number), []).append(
            _report(row).report
        )
    found = [standing(reports) for reports in said.values()]
    # With two numbers for one purchase, what stops more counts.
    return max(
        found,
        key=lambda item: (item.ended is not None, item.amount_unclear, item != NOTHING_REPORTED),
        default=NOTHING_REPORTED,
    )


class LatePaymentConflictError(RuntimeError):
    """Somebody has closed it already."""


async def list_late_payments(
    session: AsyncSession, *, open_only: bool, limit: int
) -> Sequence[LatePaymentRecord]:
    query = select(LatePaymentRecord).order_by(LatePaymentRecord.noticed_at, LatePaymentRecord.id)
    if open_only:
        query = query.where(LatePaymentRecord.resolved_at.is_(None))
    return (await session.scalars(query.limit(limit))).all()


async def close_late_payment(
    session: AsyncSession,
    late_payment_id: UUID,
    *,
    operator_id: str,
    resolution: str,
    now: datetime,
) -> LatePaymentRecord:
    """A person says what was done about the money. The payment itself is not touched."""
    operator, said = " ".join(operator_id.split()), " ".join(resolution.split())
    if not 1 <= len(operator) <= 128 or not 3 <= len(said) <= 1000:
        raise ValueError("An operator name and what was done are needed")
    found = await session.get(LatePaymentRecord, late_payment_id, with_for_update=True)
    if found is None:
        raise LookupError("There is no such late payment")
    if found.resolved_at is not None:
        raise LatePaymentConflictError("This payment was closed already")
    found.resolved_at, found.resolved_by, found.resolution = now, operator, said
    await session.flush()
    return found


_RANK: Final = {CheckoutState.TRIED: 1, CheckoutState.ENDED: 2, CheckoutState.PAID: 3}


def abandoned_of(row: AbandonedCheckoutRecord) -> AbandonedCheckout:
    return AbandonedCheckout(
        account_id=row.account_id,
        purchase_number=row.purchase_number,
        order_id=row.order_id,
        amount_minor=row.amount_minor,
        currency=row.currency,
        order_registered_at=row.order_registered_at,
        waited=timedelta(seconds=row.waited_seconds),
        noticed_at=row.noticed_at,
        later=CheckoutState(row.later) if row.later is not None else None,
        later_at=row.later_at,
    )


class StoredAbandoned:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def note(self, found: AbandonedCheckout) -> bool:
        new = await self._session.scalar(
            insert(AbandonedCheckoutRecord)
            .values(
                account_id=found.account_id,
                purchase_number=found.purchase_number,
                order_id=found.order_id,
                amount_minor=found.amount_minor,
                currency=found.currency,
                order_registered_at=found.order_registered_at,
                waited_seconds=int(found.waited.total_seconds()),
                noticed_at=found.noticed_at,
            )
            .on_conflict_do_nothing()
            .returning(AbandonedCheckoutRecord.order_id)
        )
        return new is not None

    async def not_paid(
        self, noticed_since: datetime, *, at_most: int
    ) -> Sequence[AbandonedCheckout]:
        """In any order, so that a long list has no end that is never reached."""
        rows = await self._session.scalars(
            select(AbandonedCheckoutRecord)
            .where(
                AbandonedCheckoutRecord.noticed_at >= noticed_since,
                AbandonedCheckoutRecord.later.is_distinct_from(CheckoutState.PAID.value),
            )
            .order_by(func.random())
            .limit(at_most)
        )
        return tuple(abandoned_of(row) for row in rows)

    async def note_later(self, changed: AbandonedCheckout) -> None:
        """A slower look that knows less changes nothing."""
        if changed.later is None:
            return
        row = AbandonedCheckoutRecord
        rank = case(
            {state.value: place for state, place in _RANK.items()}, value=row.later, else_=0
        )
        await self._session.execute(
            update(row)
            .where(
                row.account_id == changed.account_id,
                row.purchase_number == changed.purchase_number,
                row.order_id == changed.order_id,
                rank < _RANK[changed.later],
            )
            .values(later=changed.later.value, later_at=changed.later_at)
        )


async def list_abandoned(
    session: AsyncSession, *, noticed_since: datetime, limit: int
) -> Sequence[AbandonedCheckout]:
    rows = await session.scalars(
        select(AbandonedCheckoutRecord)
        .where(AbandonedCheckoutRecord.noticed_at >= noticed_since)
        .order_by(
            AbandonedCheckoutRecord.noticed_at.desc(),
            AbandonedCheckoutRecord.order_id,
        )
        .limit(limit)
    )
    return tuple(abandoned_of(row) for row in rows)
