"""Takes the shop's signed report that a purchase was cancelled, expired or changed its amount.

The entry checks the signature first, exactly as for orders and customer messages
(``signed_shop_body``; docs/contracts.md, section 28). What arrives here is therefore the shop's own
word about its own purchase. It can only stop something. It opens nothing, pays nothing back, and
says nothing about a payment.

Until the shared schema has a table, the reports are kept in memory, and no real step reads them.
"""

import asyncio
import logging
from collections import defaultdict
from collections.abc import AsyncIterator, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Final, Protocol
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import Select, String, cast, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.order_registration import OrderRegistration
from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import Purchase, PurchaseReferenceType
from app.domain.payments import PaymentState
from app.domain.purchase_endings.late_payments import (
    HAS_MONEY,
    LatePaymentReason,
    PaymentSeen,
    why_a_person_looks,
)
from app.domain.purchase_endings.reports import (
    ENDS,
    MOST_REPORTS,
    Heard,
    PurchaseReport,
    Standing,
    hear,
    standing,
)
from app.services.purchase_service import merchant_purchase_reference

PROVIDER: Final = "razorpay"

LOGGER = logging.getLogger("reclaimrail.purchase-endings")


@dataclass(frozen=True, slots=True)
class StoredReport:
    report: PurchaseReport
    received_at: datetime
    # It used an event or a number a second time for something else.
    contradicts: bool = False


@dataclass(frozen=True, slots=True)
class PurchaseKey:
    account_id: str
    purchase_number: str


@dataclass(frozen=True, slots=True)
class LatePayment:
    """A person has to look at this payment. It stays open until they say what was done."""

    purchase: PurchaseKey
    payment: PaymentSeen
    reason: LatePaymentReason
    noticed_at: datetime


class LockedReports(Protocol):
    """The reports about one purchase while nobody else can add one."""

    @property
    def reports(self) -> Sequence[StoredReport]: ...

    async def add(self, report: StoredReport) -> None: ...


@dataclass(frozen=True, slots=True)
class ReportedPage:
    # Those with nothing left to find may be left out.
    with_money: tuple[PurchaseKey, ...]
    # None: this was the last page.
    go_on_after: PurchaseKey | None


class PurchaseReportStore(Protocol):
    def locked(self, key: PurchaseKey) -> AbstractAsyncContextManager[LockedReports]:
        """Works also for a purchase we do not know yet: a report may arrive before its order."""
        ...

    async def reports(self, key: PurchaseKey) -> Sequence[StoredReport]: ...

    async def reported_purchases(self, *, after: PurchaseKey | None, at_most: int) -> ReportedPage:
        """The next page in a fixed order. It reads no more than ``at_most`` purchases."""
        ...

    async def open_late_payment(self, found: LatePayment) -> bool:
        """Once for each payment of a shop, and again when its refund failed after a person had
        closed it. True: it is new."""
        ...


@dataclass
class _Reports:
    reports: list[StoredReport]

    async def add(self, report: StoredReport) -> None:
        self.reports.append(report)


@dataclass
class PurchaseReportsInMemory:
    kept: dict[PurchaseKey, list[StoredReport]] = field(default_factory=lambda: defaultdict(list))
    late: dict[tuple[str, str], LatePayment] = field(default_factory=dict)
    locks: dict[PurchaseKey, asyncio.Lock] = field(default_factory=dict)

    @asynccontextmanager
    async def locked(self, key: PurchaseKey) -> AsyncIterator[LockedReports]:
        async with self.locks.setdefault(key, asyncio.Lock()):
            yield _Reports(self.kept[key])

    async def reports(self, key: PurchaseKey) -> Sequence[StoredReport]:
        return tuple(self.kept.get(key, ()))

    async def reported_purchases(self, *, after: PurchaseKey | None, at_most: int) -> ReportedPage:
        def place(key: PurchaseKey) -> tuple[str, str]:
            return key.account_id, key.purchase_number

        found = sorted((key for key, reports in self.kept.items() if reports), key=place)
        page = [key for key in found if after is None or place(key) > place(after)][:at_most]
        return ReportedPage(tuple(page), page[-1] if len(page) == at_most else None)

    async def open_late_payment(self, found: LatePayment) -> bool:
        key = (found.purchase.account_id, found.payment.payment_id)
        return self.late.setdefault(key, found) is found


class ReportDisposition(StrEnum):
    ACCEPTED = "accepted"
    ALREADY_KNOWN = "already_known"
    # It contradicts an earlier report. It is kept, and the careful reading of both counts.
    CONFLICT = "conflict"
    # Too many amounts for one purchase. Not kept: the purchase is stopped already.
    TOO_MANY = "too_many"


# What the entry answers. The shop repeats a report until it reads one of the first three.
HTTP_STATUS: Final = {
    ReportDisposition.ACCEPTED: 202,
    ReportDisposition.ALREADY_KNOWN: 200,
    ReportDisposition.CONFLICT: 409,
    ReportDisposition.TOO_MANY: 429,
}


@dataclass(frozen=True, slots=True)
class ReportReceipt:
    disposition: ReportDisposition
    # What all reports about the purchase say now, this one included.
    standing: Standing

    @property
    def confirms(self) -> bool:
        return self.disposition is not ReportDisposition.TOO_MANY


class NotAReportError(ValueError):
    """The signed body is no report. The text names fields and never repeats a value."""


def read_report(body: bytes) -> PurchaseReport:
    try:
        return PurchaseReport.model_validate_json(body)
    except ValidationError as error:
        # An unknown field is not named: a shop could have put a value of a customer there.
        named = {str(item["loc"][0]) if item["loc"] else "body" for item in error.errors()}
        fields = sorted(
            name if name in {*PurchaseReport.model_fields, "body"} else "an unknown field"
            for name in named
        )
        raise NotAReportError(f"Not a valid report: {', '.join(fields)}"[:300]) from None


async def take_report(
    store: PurchaseReportStore, *, account_id: str, report: PurchaseReport, received_at: datetime
) -> ReportReceipt:
    """Keep what the shop says. ``account_id`` is the shop that signed, never a field of the body.

    The caller commits also after a conflict: the contradiction itself must stay on record.
    """
    if received_at.utcoffset() is None:
        raise ValueError("The time of the report needs a time zone")
    async with store.locked(PurchaseKey(account_id, report.purchase_number)) as held:
        known = [item.report for item in held.reports]
        heard = hear(known, report)
        before = standing(known)
        if heard is Heard.ALREADY_KNOWN:
            return ReportReceipt(ReportDisposition.ALREADY_KNOWN, before)
        if len(known) >= MOST_REPORTS and (before.ended or report.status not in ENDS):
            # An end is always taken, however many amounts came before it.
            return ReportReceipt(ReportDisposition.TOO_MANY, before)
        await held.add(StoredReport(report, received_at, contradicts=heard is Heard.CONTRADICTS))
        return ReportReceipt(
            ReportDisposition.CONFLICT
            if heard is Heard.CONTRADICTS
            else ReportDisposition.ACCEPTED,
            standing([*known, report]),
        )


async def load_standing(store: PurchaseReportStore, key: PurchaseKey) -> Standing:
    return standing([item.report for item in await store.reports(key)])


# --- Payments that arrive all the same. ---------------------------------------------------------


def purchase_rows(key: PurchaseKey) -> Select[tuple[UUID]]:
    """The purchase with this number of the shop, and every order that was joined into it."""
    root = select(Purchase.id).where(
        Purchase.provider == PROVIDER,
        Purchase.account_id == key.account_id,
        Purchase.reference_type == PurchaseReferenceType.MERCHANT.value,
        Purchase.provider_reference
        == merchant_purchase_reference(key.account_id, key.purchase_number),
    )
    return select(Purchase.id).where(
        or_(Purchase.id.in_(root), Purchase.joined_into_id.in_(root)),
    )


async def purchase_is_known(session: AsyncSession, key: PurchaseKey) -> bool:
    """For the answer to the shop: a wrong number would otherwise stop nothing in silence."""
    return bool(
        await session.scalar(
            select(
                or_(
                    exists(purchase_rows(key)),
                    exists().where(
                        OrderRegistration.account_id == key.account_id,
                        OrderRegistration.merchant_reference == key.purchase_number,
                    ),
                )
            )
        )
    )


async def load_payments(session: AsyncSession, key: PurchaseKey) -> tuple[PaymentSeen, ...]:
    """Every payment with money in it, also on an order that was not joined yet or was refused."""
    orders = select(cast(OrderRegistration.provider_order_id, String)).where(
        OrderRegistration.provider == PROVIDER,
        OrderRegistration.account_id == key.account_id,
        OrderRegistration.merchant_reference == key.purchase_number,
    )
    rows = await session.scalars(
        select(PaymentAttempt)
        .where(
            PaymentAttempt.provider == PROVIDER,
            PaymentAttempt.current_state.in_([state.value for state in HAS_MONEY]),
            or_(
                PaymentAttempt.purchase_id.in_(purchase_rows(key)),
                (PaymentAttempt.provider_order_id.in_(orders))
                & (PaymentAttempt.account_id == key.account_id),
            ),
        )
        .order_by(PaymentAttempt.payment_created_at, PaymentAttempt.provider_payment_id)
    )
    return tuple(
        PaymentSeen(
            payment_id=item.provider_payment_id,
            state=PaymentState(item.current_state),
            amount_minor=item.amount_minor,
            refunded_minor=item.amount_refunded_minor,
            currency=item.currency,
        )
        for item in rows
    )


@dataclass(frozen=True, slots=True)
class LatePaymentLook:
    purchases: int
    newly_open: tuple[LatePayment, ...]
    # Where the next look goes on. None: this one reached the end.
    go_on_after: PurchaseKey | None = None
    failed: int = 0


async def look_for_late_payments(
    session: AsyncSession,
    *,
    store: PurchaseReportStore,
    now: datetime,
    after: PurchaseKey | None = None,
    at_most: int = 500,
) -> LatePaymentLook:
    """Send every payment of an ended purchase to a person, once. The payment itself is only read.

    It is run again and again, so it does not matter whether the payment or the report came first.
    One look has an end, so that many reports never keep the next payment from being found.
    """
    page = await store.reported_purchases(after=after, at_most=at_most)
    opened: list[LatePayment] = []
    failed = 0
    for key in page.with_money:
        try:
            # Of its own, so that one bad purchase never keeps the ones behind it from a person.
            async with session.begin_nested():
                opened += await _late_payments_of(session, store, key, now=now)
        except Exception as error:
            failed += 1
            LOGGER.error("The payments of one purchase cannot be read: %s", type(error).__name__)
    return LatePaymentLook(
        purchases=len(page.with_money),
        newly_open=tuple(opened),
        go_on_after=page.go_on_after,
        failed=failed,
    )


async def _late_payments_of(
    session: AsyncSession, store: PurchaseReportStore, key: PurchaseKey, *, now: datetime
) -> list[LatePayment]:
    opened = []
    found = await load_standing(store, key)
    for payment in await load_payments(session, key):
        reason = why_a_person_looks(payment, found)
        if reason is None:
            continue
        late = LatePayment(key, payment, reason, now)
        if await store.open_late_payment(late):
            opened.append(late)
    return opened
