"""What the outage rule really held back, for one shop and one period (AR-09).

Read only. It rests on the notes of ``outage_holds.py`` and on stored payments. There is no group
of customers without the rule, so no number here is money that was lost or saved by it. Made-up
payments, drills, Test Mode and real ones each get their own part and are never added together.
"""

from collections import defaultdict
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Final
from uuid import UUID

from sqlalchemy import and_, func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.db.models.customer_message import CustomerMessage
from app.db.models.incident import RecoveryResumption, RevenueIncident
from app.db.models.intelligence import ProviderDowntimeRecord
from app.db.models.original_order import RecoveryCredit
from app.db.models.outage_hold import OutageHold
from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import Purchase
from app.db.models.recovery import RecoveryCase
from app.db.models.webhook import WebhookEvent
from app.domain.customer_messages.claims import ReviewReason
from app.domain.incidents.lifecycle import EvidenceKind
from app.domain.payments.state_machine import PaymentState
from app.domain.recovery.outage_holds import HoldClass, HoldRule
from app.services.recovery_incident_context import bank_of_event, simulated_event

LONGEST_PERIOD: Final = timedelta(days=92)
LOOK_AFTER: Final = timedelta(days=7)
MADE_UP: Final = EvidenceKind.SIMULATED_EVENTS.value
TAKEN: Final = (PaymentState.CAPTURED.value, PaymentState.REFUNDED.value)
HOW_TO_READ: Final = (
    "There is no group without the rule, so no number here is money lost or saved by it.",
    "The time held is an upper limit: its end is seen only when somebody asks again.",
    "None seen among n is not never: the true share can still be up to about 3 divided by n.",
    "no_outage_known says only that we know of none. It never means that a way to pay works.",
)


class PeriodTooLongError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class HeldTime:
    """Of purchases that only the outage held. Those still held are counted apart."""

    ended: int
    still_held: int
    median_seconds: int | None
    slowest_tenth_seconds: int | None


@dataclass(frozen=True, slots=True)
class After7Days:
    paid_same_way: int = 0
    paid_another_way: int = 0
    paid_way_not_known: int = 0
    fully_returned: int = 0
    ended_unpaid: int = 0
    open_unpaid: int = 0
    too_early_to_say: int = 0
    # Paid within the 7 days, less what went back until now. For each currency.
    kept_minor: dict[str, int] = field(default_factory=dict)
    # A refund is open or unclear, so the amount above is too high by an unknown part.
    refund_not_clear: int = 0


@dataclass(frozen=True, slots=True)
class OwnTries:
    """Payments that customers started without us, on the same way to pay."""

    tries: int
    failed: int
    not_decided: int

    @property
    def share_not_paid(self) -> float | None:
        return round((self.failed + self.not_decided) / self.tries, 4) if self.tries else None


@dataclass(frozen=True, slots=True)
class HoldPart:
    """One source and one rule. Parts are never added up."""

    source: str
    rule: str
    purchases: int
    # Each purchase once over all places: only_outage before outage_and_person before other_reason.
    by_class: dict[str, int]
    by_place: dict[str, dict[str, int]]
    match: dict[str, int]
    other_reasons: dict[str, int]
    # All purchases of the shop whose payment failed in the period. None: there was none.
    failed_purchases: int | None
    share_only_outage: float | None
    held: HeldTime
    page_openings_refused: int
    after_7_days: After7Days
    # None for the turn after an outage: nothing was wrong with the way to pay then.
    own_tries_in_the_outage: OwnTries | None
    own_tries_without_an_outage: OwnTries | None


@dataclass(frozen=True, slots=True)
class OutageHoldReport:
    account_id: str
    since: datetime
    until: datetime
    counted_since: datetime | None
    parts: tuple[HoldPart, ...]
    how_to_read: tuple[str, ...] = HOW_TO_READ


@dataclass(frozen=True, slots=True)
class _Window:
    method: str
    bank: str | None
    begins: datetime
    ends: datetime | None


_ORDER: Final = (HoldClass.ONLY_OUTAGE, HoldClass.AND_PERSON, HoldClass.OTHER_REASON)


def strongest_class(rows: Iterable[OutageHold]) -> HoldClass:
    """A purchase that only the outage held at any moment counts as that."""
    seen: set[str] = set()
    for row in rows:
        seen |= {row.first_class, row.last_class}
        if row.only_outage_refusals:
            seen.add(HoldClass.ONLY_OUTAGE.value)
    return next(item for item in _ORDER if item.value in seen)


def _counted(names: Iterable[str]) -> dict[str, int]:
    found: dict[str, int] = defaultdict(int)
    for name in names:
        found[name] += 1
    return dict(sorted(found.items()))


def held_time(spans: Sequence[tuple[datetime, datetime | None]]) -> HeldTime:
    lengths = sorted(
        max(0, round((end - start).total_seconds())) for start, end in spans if end is not None
    )
    count = len(lengths)
    return HeldTime(
        ended=count,
        still_held=len(spans) - count,
        median_seconds=(
            (lengths[(count - 1) // 2] + lengths[count // 2]) // 2 if lengths else None
        ),
        # Nine tenths were not held longer than this.
        slowest_tenth_seconds=lengths[-(-9 * count // 10) - 1] if lengths else None,
    )


async def outage_hold_report(
    session: AsyncSession, *, account_id: str, since: datetime, until: datetime, now: datetime
) -> OutageHoldReport:
    """Purchases whose first refusal lies in the period: ``since <= first_at < until``."""
    if not since < until or until - since > LONGEST_PERIOD:
        raise PeriodTooLongError("The period must be positive and at most 92 days")
    rows = (
        await session.scalars(
            select(OutageHold)
            .where(
                OutageHold.account_id == account_id,
                OutageHold.first_at >= since,
                OutageHold.first_at < until,
            )
            .order_by(OutageHold.first_at, OutageHold.id)
        )
    ).all()
    parts: dict[tuple[str, str], list[OutageHold]] = defaultdict(list)
    for row in rows:
        parts[row.source, row.rule].append(row)
    return OutageHoldReport(
        account_id=account_id,
        since=since,
        until=until,
        counted_since=await session.scalar(
            select(func.min(OutageHold.first_at)).where(OutageHold.account_id == account_id)
        ),
        parts=tuple(
            [
                await _part(
                    session, found, account_id=account_id, since=since, until=until, now=now
                )
                for _, found in sorted(parts.items())
            ]
        ),
    )


def _of_source(source: str) -> ColumnElement[bool]:
    """Made-up payments stand beside made-up outages, and all others beside all others."""
    return simulated_event() if source == MADE_UP else ~simulated_event()


async def _roots(session: AsyncSession, ids: Collection[UUID]) -> dict[UUID, Purchase]:
    """Two orders can become one purchase later. Then the one that stayed tells the result."""
    found = {
        item.id: item
        for item in await session.scalars(select(Purchase).where(Purchase.id.in_(ids)))
    }
    for first in [*found]:
        seen = {first}
        while (into := found[first].joined_into_id) is not None and into not in seen:
            seen.add(into)
            found[first] = await session.get_one(Purchase, into)
    return found


async def _part(
    session: AsyncSession,
    rows: Sequence[OutageHold],
    *,
    account_id: str,
    since: datetime,
    until: datetime,
    now: datetime,
) -> HoldPart:
    source, rule = rows[0].source, rows[0].rule
    purchases = await _roots(session, {row.purchase_id for row in rows})
    held: dict[UUID, list[OutageHold]] = defaultdict(list)
    for row in rows:
        held[purchases[row.purchase_id].id].append(row)
    places: dict[str, dict[UUID, list[OutageHold]]] = defaultdict(lambda: defaultdict(list))
    for purchase_id, found in held.items():
        for row in found:
            places[row.place][purchase_id].append(row)
    alone = {
        purchase_id: [row for row in found if row.first_only_outage_at is not None]
        for purchase_id, found in held.items()
        if any(row.first_only_outage_at is not None for row in found)
    }
    starts = {
        purchase_id: min(row.first_only_outage_at for row in found if row.first_only_outage_at)
        for purchase_id, found in alone.items()
    }
    of_purchase = {item.id: item for item in purchases.values()}
    ends = await _ends(session, alone, starts, of_purchase, now=now)
    failed = (
        await session.scalar(
            select(func.count(func.distinct(PaymentAttempt.purchase_id)))
            .join(WebhookEvent, WebhookEvent.id == PaymentAttempt.state_webhook_event_id)
            .where(
                PaymentAttempt.account_id == account_id,
                PaymentAttempt.payment_created_at >= since,
                PaymentAttempt.payment_created_at < until,
                or_(
                    PaymentAttempt.current_state == PaymentState.FAILED.value,
                    PaymentAttempt.late_authorization_detected_at.is_not(None),
                ),
                _of_source(source),
            )
        )
    ) or None
    inside = outside = None
    if rule == HoldRule.OUTAGE.value:
        windows = await _windows(session, {row.outage_id for row in rows})
        inside, outside = await _own_tries(
            session,
            windows,
            account_id=account_id,
            source=source,
            since=since,
            until=until,
            now=now,
        )
    by_class = _counted(strongest_class(found).value for found in held.values())
    only = by_class.get(HoldClass.ONLY_OUTAGE.value, 0)
    return HoldPart(
        source=source,
        rule=rule,
        purchases=len(held),
        by_class=by_class,
        by_place={
            place: _counted(strongest_class(found).value for found in of_place.values())
            for place, of_place in sorted(places.items())
        },
        match=_counted(found[0].match for found in held.values()),
        other_reasons=_counted(
            reason
            for found in held.values()
            for reason in sorted({item for row in found for item in row.other_reasons})
        ),
        failed_purchases=failed,
        share_only_outage=round(min(only / failed, 1), 4) if failed else None,
        held=held_time([(start, ends[purchase_id]) for purchase_id, start in starts.items()]),
        page_openings_refused=sum(row.only_outage_refusals for row in rows if row.place == "page"),
        after_7_days=await _after(
            session,
            {purchase_id: found[0].method for purchase_id, found in alone.items()},
            starts,
            of_purchase,
            now=now,
        ),
        own_tries_in_the_outage=inside,
        own_tries_without_an_outage=outside,
    )


async def _ends(
    session: AsyncSession,
    alone: dict[UUID, list[OutageHold]],
    starts: dict[UUID, datetime],
    purchases: dict[UUID, Purchase],
    *,
    now: datetime,
) -> dict[UUID, datetime | None]:
    """The first of: seen as free, paid, closed, a stop or dispute of the customer, outage over."""
    moments: dict[UUID, list[datetime]] = defaultdict(list)
    cases = await session.execute(
        select(RecoveryCase.purchase_id, RecoveryCase.closed_at).where(
            RecoveryCase.purchase_id.in_(alone), RecoveryCase.closed_at.is_not(None)
        )
    )
    said = await session.execute(
        select(CustomerMessage.purchase_id, CustomerMessage.received_at).where(
            CustomerMessage.purchase_id.in_(alone),
            or_(
                CustomerMessage.contact_stopped.is_(True),
                func.array_position(
                    CustomerMessage.review_reasons, ReviewReason.DISPUTE.value
                ).is_not(None),
            ),
        )
    )
    for purchase_id, moment in [*cases.tuples(), *said.tuples()]:
        if purchase_id is not None and moment is not None:
            moments[purchase_id].append(moment)
    over = await _outages_over(session, [row for found in alone.values() for row in found])
    result: dict[UUID, datetime | None] = {}
    for purchase_id, found in alone.items():
        ends = moments[purchase_id]
        paid_at = purchases[purchase_id].paid_at
        if paid_at is not None:
            ends.append(paid_at)
        # Free only when no place and no outage holds it any more.
        for group in (
            [row.left_only_outage_at for row in found],
            [over.get(row.id) for row in found],
        ):
            known = [moment for moment in group if moment is not None]
            if len(known) == len(group):
                ends.append(max(known))
        later = [moment for moment in ends if starts[purchase_id] <= moment <= now]
        result[purchase_id] = min(later, default=None)
    return result


async def _outages_over(
    session: AsyncSession, rows: Sequence[OutageHold]
) -> dict[UUID, datetime | None]:
    """When the outage, or the turn after it, was over. None: not known to be over."""
    named = {row.outage_id for row in rows}
    resolved = dict(
        (
            await session.execute(
                select(RevenueIncident.id, RevenueIncident.resolved_at).where(
                    RevenueIncident.id.in_(named)
                )
            )
        )
        .tuples()
        .all()
    )
    told = {
        record: ends if ends is not None else gone
        for record, ends, gone in (
            await session.execute(
                select(
                    ProviderDowntimeRecord.id,
                    ProviderDowntimeRecord.ends_at,
                    ProviderDowntimeRecord.gone_at,
                ).where(ProviderDowntimeRecord.id.in_(named))
            )
        ).tuples()
    }
    turns = {
        (incident_id, purchase_id): release_at
        for incident_id, purchase_id, release_at in (
            await session.execute(
                select(
                    RecoveryResumption.incident_id,
                    RecoveryCase.purchase_id,
                    func.max(RecoveryResumption.release_at),
                )
                .join(RecoveryCase, RecoveryCase.id == RecoveryResumption.recovery_case_id)
                .where(RecoveryResumption.incident_id.in_(named))
                .group_by(RecoveryResumption.incident_id, RecoveryCase.purchase_id)
            )
        ).tuples()
    }
    return {
        row.id: (
            turns.get((row.outage_id, row.purchase_id))
            if row.rule == HoldRule.TURN.value
            else resolved.get(row.outage_id) or told.get(row.outage_id)
        )
        for row in rows
    }


async def _after(
    session: AsyncSession,
    methods: dict[UUID, str | None],
    starts: dict[UUID, datetime],
    purchases: dict[UUID, Purchase],
    *,
    now: datetime,
) -> After7Days:
    counts: dict[str, int] = defaultdict(int)
    kept: dict[str, int] = defaultdict(int)
    for purchase_id, method in methods.items():
        purchase, last = purchases[purchase_id], starts[purchase_id] + LOOK_AFTER
        if now < last:
            counts["too_early_to_say"] += 1
            continue
        if purchase.paid_at is None or purchase.paid_at > last:
            closed = await session.scalar(
                select(RecoveryCase.id)
                .where(RecoveryCase.purchase_id == purchase_id, RecoveryCase.closed_at <= last)
                .limit(1)
            )
            counts["ended_unpaid" if closed is not None else "open_unpaid"] += 1
            continue
        payment = await session.scalar(
            select(PaymentAttempt).where(
                PaymentAttempt.provider == purchase.provider,
                PaymentAttempt.provider_payment_id == purchase.paid_provider_payment_id,
            )
        )
        if payment is None or payment.method is None or method is None:
            counts["paid_way_not_known"] += 1
        else:
            same = payment.method.casefold() == method.casefold()
            counts["paid_same_way" if same else "paid_another_way"] += 1
        if payment is None:
            continue
        if payment.refund_started_minor or payment.refund_unclear_minor:
            counts["refund_not_clear"] += 1
        whole = payment.current_state == PaymentState.REFUNDED.value
        left = 0 if whole else payment.amount_minor - payment.amount_refunded_minor
        counts["fully_returned"] += left <= 0
        if payment.current_state in TAKEN:
            kept[payment.currency] += max(left, 0)
    return After7Days(**counts, kept_minor=dict(sorted(kept.items())))


async def _windows(session: AsyncSession, outage_ids: Collection[UUID]) -> list[_Window]:
    found = []
    for incident in await session.scalars(
        select(RevenueIncident).where(RevenueIncident.id.in_(outage_ids))
    ):
        method, _, bank = incident.dimension_value.partition(":")
        found.append(
            _Window(
                method if incident.scope in {"payment_method", "bank"} else "",
                bank or None,
                min(incident.first_detected_at, incident.current_window_start),
                incident.resolved_at,
            )
        )
    for notice in await session.scalars(
        select(ProviderDowntimeRecord).where(ProviderDowntimeRecord.id.in_(outage_ids))
    ):
        found.append(
            _Window(
                notice.method.casefold(), None, notice.begins_at, notice.ends_at or notice.gone_at
            )
        )
    return found


async def _own_tries(
    session: AsyncSession,
    windows: Sequence[_Window],
    *,
    account_id: str,
    source: str,
    since: datetime,
    until: datetime,
    now: datetime,
) -> tuple[OwnTries | None, OwnTries | None]:
    """How the same way did during these outages, and in the rest of the period."""
    if not windows:
        return None, None
    method = func.lower(func.btrim(PaymentAttempt.method))

    def way(window: _Window) -> ColumnElement[bool]:
        return and_(
            method == window.method if window.method else true(),
            bank_of_event() == window.bank if window.bank else true(),
        )

    during = or_(
        *(
            and_(
                way(window),
                PaymentAttempt.payment_created_at >= window.begins,
                PaymentAttempt.payment_created_at < (window.ends or now),
            )
            for window in windows
        )
    )
    ours = select(RecoveryCredit.provider_payment_id).where(
        RecoveryCredit.provider == PaymentAttempt.provider,
        RecoveryCredit.provider_payment_id == PaymentAttempt.provider_payment_id,
    )

    async def tries(which: ColumnElement[bool]) -> OwnTries:
        state: Any = PaymentAttempt.current_state
        total, failed, taken = (
            await session.execute(
                select(
                    func.count(),
                    func.count().filter(state == PaymentState.FAILED.value),
                    func.count().filter(state.in_(TAKEN)),
                )
                .select_from(PaymentAttempt)
                .join(WebhookEvent, WebhookEvent.id == PaymentAttempt.state_webhook_event_id)
                .where(
                    PaymentAttempt.account_id == account_id,
                    PaymentAttempt.recovery_action_id.is_(None),
                    ~ours.exists(),
                    _of_source(source),
                    which,
                )
            )
        ).one()
        return OwnTries(total, failed, total - failed - taken)

    return await tries(during), await tries(
        and_(
            or_(*(way(window) for window in windows)),
            PaymentAttempt.payment_created_at >= since,
            PaymentAttempt.payment_created_at < until,
            # A bank that is not known makes the question unknown. Then it was not during it.
            func.coalesce(during, False).is_(False),
        )
    )
