from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Final
from uuid import UUID

from sqlalchemy import (
    ColumnElement,
    Select,
    Subquery,
    Uuid,
    and_,
    cast,
    exists,
    func,
    null,
    or_,
    select,
    text,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.incident import RevenueIncident
from app.db.models.original_order import RecoveryCredit
from app.db.models.purchase import Purchase, PurchasePaidSource, PurchaseStatus
from app.db.models.recovery import RecoveryCase
from app.db.models.recovery_outcome import (
    RecoveryOutcome,
    RecoveryOutcomeObservation,
    RecoveryOutcomeStatus,
)
from app.domain.recovery import RecoveryCaseStatus
from app.domain.recovery.shop_messages import Credit
from app.services.evidence_origin import (
    EvidenceOrigin,
    count_origins,
    load_origins,
)
from app.services.outage_review_service import money_at_risk_once
from app.services.purchase_service import (
    double_payment_is_open,
    load_kept_payments,
    two_payments_to_show,
)
from app.services.recovery_incident_context import incident_counts_at

ACTIVE_CASE_STATUSES: Final = (
    RecoveryCaseStatus.OPEN.value,
    RecoveryCaseStatus.PLANNING.value,
    RecoveryCaseStatus.AWAITING_APPROVAL.value,
    RecoveryCaseStatus.READY.value,
    RecoveryCaseStatus.EXECUTING.value,
    RecoveryCaseStatus.WAITING.value,
    RecoveryCaseStatus.ESCALATED.value,
)
PENDING_OUTCOME_STATUSES: Final = (
    RecoveryOutcomeStatus.PAYMENT_LINK_PENDING.value,
    RecoveryOutcomeStatus.UNRESOLVED.value,
)


class LedgerEntryType(StrEnum):
    AT_RISK = "at_risk"
    RECOVERED = "recovered"
    # Paid on the original order while our address was open, but not reported by it. It is shown
    # beside "recovered" and never inside it (DEC-203).
    PAID_WHILE_ADDRESS_OPEN = "paid_while_address_open"
    LINK_WITHDRAWN = "link_withdrawn"
    POSSIBLE_DOUBLE_PAYMENT = "possible_double_payment"


# What the ledger only knows for this moment. A case that was at risk last month and is paid by now
# is in none of them, so they have no answer about a past period.
ONLY_KNOWN_FOR_NOW: Final = frozenset(
    {LedgerEntryType.AT_RISK, LedgerEntryType.POSSIBLE_DOUBLE_PAYMENT}
)


@dataclass(frozen=True, slots=True)
class Period:
    """From ``since`` on and before ``until``. One of them may be open.

    A purchase belongs to the period in which the ledger first recorded its result. Its present
    time in the ledger does not say that: every refund moves it.
    """

    since: datetime | None = None
    until: datetime | None = None

    def __post_init__(self) -> None:
        if self.since is None and self.until is None:
            raise ValueError("A period needs a beginning or an end")
        for name in ("since", "until"):
            moment = getattr(self, name)
            if moment is None:
                continue
            if moment.tzinfo is None or moment.utcoffset() is None:
                raise ValueError("A period needs times with a time zone")
            try:
                object.__setattr__(self, name, moment.astimezone(UTC))
            except OverflowError:
                raise ValueError("The period is out of range") from None
        if self.since is not None and self.until is not None and self.since >= self.until:
            raise ValueError("A period must begin before it ends")


@dataclass(frozen=True, slots=True)
class LedgerPurchase:
    purchase_id: UUID
    purchase_reference: str | None
    recovery_case_id: UUID | None
    amount_minor: int
    occurred_at: datetime
    paid_payment_id: str | None
    extra_payment_id: str | None
    # Decides the period. None for what is only known for now.
    first_recorded_at: datetime | None = None
    evidence_kind: EvidenceOrigin = EvidenceOrigin.UNKNOWN


@dataclass(frozen=True, slots=True)
class RecoveryDashboardSummary:
    """What is only known for now is None when the question was about a period."""

    currency: str
    revenue_at_risk_minor: int | None
    verified_recovered_minor: int
    # Amount of recovery links withdrawn because the customer had already paid.
    duplicate_collection_prevented_minor: int
    link_withdrawn_count: int
    possible_double_payment_minor: int | None
    possible_double_payment_count: int | None
    active_incident_revenue_at_risk_minor: int | None
    active_case_count: int | None
    recovered_case_count: int
    pending_outcome_count: int | None
    paid_while_address_open_minor: int
    paid_while_address_open_count: int
    open_incident_count: int | None


def normalize_dashboard_currency(currency: str) -> str:
    normalized_currency = currency.strip().upper()

    if len(normalized_currency) != 3 or not normalized_currency.isalpha():
        raise ValueError(
            "Dashboard currency must be a three-letter alphabetic code",
        )

    return normalized_currency


def _purchase_key() -> ColumnElement[UUID]:
    """Cases from before purchases were recorded count as one purchase each."""
    return func.coalesce(RecoveryCase.purchase_id, RecoveryCase.id)


def _ledger(currency: str, entry: LedgerEntryType) -> Subquery:
    """One row per purchase for one total. A purchase is never counted twice."""
    if entry is LedgerEntryType.POSSIBLE_DOUBLE_PAYMENT:
        first_case = (
            select(RecoveryCase.id)
            .where(RecoveryCase.purchase_id == Purchase.id)
            .order_by(RecoveryCase.opened_at, RecoveryCase.id)
            .limit(1)
            .scalar_subquery()
        )
        return (
            select(
                Purchase.id.label("purchase_id"),
                Purchase.amount_minor.label("amount_minor"),
                first_case.label("recovery_case_id"),
                Purchase.possible_double_payment_at.label("occurred_at"),
            )
            .where(Purchase.currency == currency, double_payment_is_open())
            .subquery()
        )

    key = _purchase_key()
    if entry is LedgerEntryType.AT_RISK:
        return (
            select(
                key.label("purchase_id"),
                RecoveryCase.amount_minor.label("amount_minor"),
                RecoveryCase.id.label("recovery_case_id"),
                RecoveryCase.opened_at.label("occurred_at"),
            )
            .distinct(key)
            .outerjoin(Purchase, Purchase.id == RecoveryCase.purchase_id)
            .where(
                RecoveryCase.currency == currency,
                RecoveryCase.status.in_(ACTIVE_CASE_STATUSES),
                RecoveryCase.link_withdrawal_reason.is_(None),
                or_(Purchase.id.is_(None), Purchase.status == PurchaseStatus.UNPAID.value),
            )
            .order_by(key, RecoveryCase.opened_at, RecoveryCase.id)
            .subquery()
        )

    amount: ColumnElement[int]
    if entry in (LedgerEntryType.RECOVERED, LedgerEntryType.PAID_WHILE_ADDRESS_OPEN):
        amount = RecoveryOutcome.gross_recovered_minor - RecoveryOutcome.reversed_minor
        only_while_open = exists().where(
            RecoveryCredit.recovery_case_id == RecoveryCase.id,
            RecoveryCredit.basis == Credit.PAID_WHILE_ADDRESS_OPEN.value,
        )
        belongs = and_(
            or_(
                Purchase.id.is_(None),
                Purchase.paid_recovery_case_id.is_(None),
                Purchase.paid_recovery_case_id == RecoveryCase.id,
            ),
            ~only_while_open if entry is LedgerEntryType.RECOVERED else only_while_open,
        )
    else:
        amount = RecoveryOutcome.duplicate_collection_prevented_minor.expression
        # A purchase recovered through one link is not also a withdrawn link.
        belongs = or_(
            Purchase.id.is_(None),
            Purchase.paid_source.is_(None),
            Purchase.paid_source == PurchasePaidSource.CUSTOMER_PAYMENT.value,
        )
    return (
        select(
            key.label("purchase_id"),
            amount.label("amount_minor"),
            RecoveryCase.id.label("recovery_case_id"),
            RecoveryOutcome.occurred_at.label("occurred_at"),
        )
        .distinct(key)
        .select_from(RecoveryOutcome)
        .join(RecoveryCase, RecoveryCase.id == RecoveryOutcome.recovery_case_id)
        .outerjoin(Purchase, Purchase.id == RecoveryCase.purchase_id)
        .where(
            RecoveryOutcome.currency == currency,
            amount > 0,
            belongs,
            # Nothing is claimed while two payments for one purchase are unresolved.
            or_(Purchase.id.is_(None), ~double_payment_is_open()),
        )
        .order_by(key, amount.desc(), RecoveryCase.id)
        .subquery()
    )


def _first_recorded_at(ledger: Subquery, entry: LedgerEntryType) -> ColumnElement[datetime]:
    """When the ledger first showed this result. Its history is only added to, never changed."""
    seen = RecoveryOutcomeObservation
    amount = (
        seen.duplicate_collection_prevented_minor
        if entry is LedgerEntryType.LINK_WITHDRAWN
        else seen.gross_recovered_minor
    )
    first = (
        select(func.min(seen.occurred_at))
        .join(RecoveryOutcome, RecoveryOutcome.id == seen.recovery_outcome_id)
        .where(RecoveryOutcome.recovery_case_id == ledger.c.recovery_case_id, amount > 0)
        .correlate(ledger)
        .scalar_subquery()
    )
    return func.coalesce(first, ledger.c.occurred_at)


def _within(
    ledger: Subquery, entry: LedgerEntryType, period: Period | None
) -> tuple[ColumnElement[bool], ...]:
    """The conditions of a period. They count after a purchase has its one row, so the periods of
    a year add up to the year."""
    if period is None:
        return ()
    if entry in ONLY_KNOWN_FOR_NOW:
        raise ValueError(f"{entry.value} is only known for now and not for a period")
    moment = _first_recorded_at(ledger, entry)
    conditions = []
    if period.since is not None:
        conditions.append(moment >= period.since)
    if period.until is not None:
        conditions.append(moment < period.until)
    return tuple(conditions)


def _subjects(
    ledger: Subquery, entry: LedgerEntryType, *conditions: ColumnElement[bool]
) -> Select[Any]:
    """The rows as ``evidence_origin`` asks for them. A purchase without a case has no payment
    of its case, and a case without a purchase has only that one."""
    if entry is LedgerEntryType.POSSIBLE_DOUBLE_PAYMENT:
        # Always a purchase with its payments. To look for its first case would take long.
        purchase_id = ledger.c.purchase_id
        return select(
            purchase_id.label("key"),
            purchase_id.label("purchase_id"),
            cast(null(), Uuid).label("payment_id"),
        ).where(*conditions)
    return (
        select(
            ledger.c.purchase_id.label("key"),
            ledger.c.purchase_id.label("purchase_id"),
            RecoveryCase.payment_attempt_id.label("payment_id"),
        )
        .select_from(ledger)
        .outerjoin(RecoveryCase, RecoveryCase.id == ledger.c.recovery_case_id)
        .where(*conditions)
    )


async def load_ledger_evidence(
    session: AsyncSession, *, currency: str, period: Period | None = None
) -> dict[LedgerEntryType, Counter[EvidenceOrigin]]:
    """Where the payments behind each total come from: how many purchases of each origin."""
    normalized_currency = normalize_dashboard_currency(currency)
    counted = {}
    for entry in LedgerEntryType:
        if period is not None and entry in ONLY_KNOWN_FOR_NOW:
            continue
        ledger = _ledger(normalized_currency, entry)
        counted[entry] = await count_origins(
            session, _subjects(ledger, entry, *_within(ledger, entry, period))
        )
    return counted


async def list_ledger_purchases(
    session: AsyncSession,
    *,
    currency: str,
    entry: LedgerEntryType,
    limit: int = 50,
    offset: int = 0,
    period: Period | None = None,
) -> tuple[LedgerPurchase, ...]:
    """The purchases behind one dashboard total, built from the same rows."""
    ledger = _ledger(normalize_dashboard_currency(currency), entry)
    first_recorded: ColumnElement[Any] = (
        null() if entry in ONLY_KNOWN_FOR_NOW else _first_recorded_at(ledger, entry)
    )
    rows = await session.execute(
        select(ledger, Purchase, first_recorded.label("first_recorded_at"))
        .outerjoin(Purchase, Purchase.id == ledger.c.purchase_id)
        .where(*_within(ledger, entry, period))
        .order_by(ledger.c.occurred_at.desc(), ledger.c.purchase_id)
        .limit(limit)
        .offset(offset),
    )
    found = rows.all()
    kept = (
        await load_kept_payments(session, [row.purchase_id for row in found])
        if entry is LedgerEntryType.POSSIBLE_DOUBLE_PAYMENT
        else {}
    )

    origins = await load_origins(
        session,
        _subjects(ledger, entry, ledger.c.purchase_id.in_([row.purchase_id for row in found])),
    )

    def payments_of(purchase: Purchase | None) -> tuple[str | None, str | None]:
        if purchase is None:
            return None, None
        if purchase.id in kept:
            return two_payments_to_show(purchase, kept[purchase.id])
        return purchase.paid_provider_payment_id, purchase.possible_double_payment_id

    listed = []
    for row in found:
        paid_id, extra_id = payments_of(row.Purchase)
        listed.append(
            LedgerPurchase(
                purchase_id=row.purchase_id,
                purchase_reference=row.Purchase.provider_reference if row.Purchase else None,
                recovery_case_id=row.recovery_case_id,
                amount_minor=int(row.amount_minor),
                occurred_at=row.occurred_at,
                paid_payment_id=paid_id,
                extra_payment_id=extra_id,
                first_recorded_at=row.first_recorded_at,
                evidence_kind=origins.get(row.purchase_id, EvidenceOrigin.UNKNOWN),
            )
        )
    return tuple(listed)


async def _total(
    session: AsyncSession, currency: str, entry: LedgerEntryType, period: Period | None = None
) -> tuple[int, int]:
    ledger = _ledger(currency, entry)
    amount, count = (
        await session.execute(
            select(func.coalesce(func.sum(ledger.c.amount_minor), 0), func.count())
            .select_from(ledger)
            .where(*_within(ledger, entry, period)),
        )
    ).one()
    return int(amount), int(count)


async def load_recovery_dashboard_summary(
    session: AsyncSession,
    *,
    currency: str,
    period: Period | None = None,
) -> RecoveryDashboardSummary:
    normalized_currency = normalize_dashboard_currency(currency)
    # PostgreSQL would compile these queries anew each time, which takes longer than running them.
    await session.execute(text("SET LOCAL jit = off"))
    revenue_at_risk_minor: int | None = None
    active_case_count: int | None = None
    if period is None:
        revenue_at_risk_minor, active_case_count = await _total(
            session,
            normalized_currency,
            LedgerEntryType.AT_RISK,
        )
    verified_recovered_minor, recovered_case_count = await _total(
        session,
        normalized_currency,
        LedgerEntryType.RECOVERED,
        period,
    )
    while_open_minor, while_open_count = await _total(
        session,
        normalized_currency,
        LedgerEntryType.PAID_WHILE_ADDRESS_OPEN,
        period,
    )
    link_withdrawn_minor, link_withdrawn_count = await _total(
        session,
        normalized_currency,
        LedgerEntryType.LINK_WITHDRAWN,
        period,
    )
    possible_double_payment_minor: int | None = None
    possible_double_payment_count: int | None = None
    pending_outcome_count: int | None = None
    incident_minor: int | None = None
    open_incident_count: int | None = None
    if period is None:
        possible_double_payment_minor, possible_double_payment_count = await _total(
            session,
            normalized_currency,
            LedgerEntryType.POSSIBLE_DOUBLE_PAYMENT,
        )
        pending_outcome_count = int(
            await session.scalar(
                select(func.count(RecoveryOutcome.id)).where(
                    RecoveryOutcome.currency == normalized_currency,
                    RecoveryOutcome.status.in_(PENDING_OUTCOME_STATUSES),
                ),
            )
            or 0
        )
        incidents = (
            await session.scalars(
                select(RevenueIncident).where(
                    RevenueIncident.currency == normalized_currency,
                    incident_counts_at(datetime.now(UTC)),
                ),
            )
        ).all()
        incident_minor, open_incident_count = money_at_risk_once(incidents), len(incidents)

    return RecoveryDashboardSummary(
        currency=normalized_currency,
        revenue_at_risk_minor=revenue_at_risk_minor,
        verified_recovered_minor=verified_recovered_minor,
        duplicate_collection_prevented_minor=link_withdrawn_minor,
        link_withdrawn_count=link_withdrawn_count,
        possible_double_payment_minor=possible_double_payment_minor,
        possible_double_payment_count=possible_double_payment_count,
        active_incident_revenue_at_risk_minor=incident_minor,
        active_case_count=active_case_count,
        recovered_case_count=recovered_case_count,
        pending_outcome_count=pending_outcome_count,
        paid_while_address_open_minor=while_open_minor,
        paid_while_address_open_count=while_open_count,
        open_incident_count=open_incident_count,
    )
