"""Reads what became of every assigned purchase, after the same waiting time for all (DEC-202).

The source is what Razorpay's stored evidence says was paid and returned, on every order we know.
A recovery credit is never asked: a customer who paid without us has none (DEC-203). What is not
certain is stored as unknown, never as unpaid. Only orders we know can be seen.

A later refund or a late report makes a new version. Nothing is asked of Razorpay here, and no
payment is changed.
"""

import logging
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final
from uuid import UUID, uuid4

from sqlalchemy import Select, exists, func, or_, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.db.models.intelligence import ExperimentAssignment, PurchaseOutcome, ShadowJob
from app.db.models.payment import PaymentAttempt, PaymentStateTransition
from app.db.models.payment_truth import PaymentTruthSnapshotRecord
from app.db.models.purchase import Purchase, PurchaseStatus
from app.db.models.webhook import WebhookEvent
from app.domain.experiments.assignment import Assignment
from app.domain.experiments.outcomes import (
    DEFAULT_RULE,
    AssignedPurchase,
    Capture,
    OutcomeRule,
    PurchaseMoney,
    Result,
    Return,
    finish,
)
from app.domain.payments import PaymentState
from app.services.assigned_purchases import (
    PurchaseGroup,
    assigned_purchase,
    newest_outcomes,
    purchase_groups,
)
from app.services.order_registration_facts import load_registered_orders
from app.services.payment_truth_reconciliation import UNDECIDED_TRUTH

LOGGER = logging.getLogger("reclaimrail.learning")
# First readings, and second looks, in one hour. A part in the shadow has five seconds.
AT_ONCE: Final = 100
HOUR: Final = timedelta(hours=1)
LOOK_BACK: Final = timedelta(days=7)
# A change has the time at which its transaction or batch began, and is seen when that ends. A
# batch of checks at Razorpay can take minutes. Looking twice stores nothing twice.
IN_FLIGHT: Final = timedelta(hours=2)
_SETTLED: Final = frozenset({PaymentState.CAPTURED, PaymentState.REFUNDED})


@dataclass(frozen=True, slots=True)
class SeenEvent:
    """One stored word about a payment that brought money."""

    at: datetime
    # A signed event has the time of what happened. An answer of the API has the time at which
    # the payment began, so only our own clock says by when it was so.
    signed: bool
    seen_at: datetime
    # The total given back so far.
    refunded_minor: int
    # A word about a refund. Its time is the time of the refund, not of the payment.
    about_a_refund: bool = False

    @property
    def by(self) -> datetime:
        """It was so at this time at the latest."""
        return self.at if self.signed else self.seen_at


@dataclass(frozen=True, slots=True)
class SeenPayment:
    payment_id: str
    amount_minor: int
    currency: str
    state: PaymentState
    began_at: datetime
    refunded_minor: int = 0
    # Nobody can say whether a refund of it was returned.
    refund_unclear: bool = False
    # Failed, but the newest payment truth does not say that this is certain.
    undecided: bool = False
    events: tuple[SeenEvent, ...] = ()


def _captured_at(payment: SeenPayment, until: datetime) -> datetime | None:
    """None: money came, but not known whether before or after the end of the window."""
    exact = [
        event.at
        for event in payment.events
        if event.signed and not event.refunded_minor and not event.about_a_refund
    ]
    if exact:
        return min(exact)
    latest = min((event.by for event in payment.events), default=None)
    if latest is None or payment.began_at <= until < latest:
        return None
    return latest


def _returns(payment: SeenPayment, captured_at: datetime, read_at: datetime) -> list[Return]:
    """Each growth of the total that was given back is one return.

    Never more than what counts as returned now: a refund that was told can still fail.
    """
    seen, found = 0, []
    totals = [(event.by, event.refunded_minor) for event in payment.events]
    # What the payment says and no event explains. Its time is not known, only that it is so now.
    for at, total in [*sorted(totals), (read_at, payment.refunded_minor)]:
        total = min(total, payment.amount_minor, payment.refunded_minor)
        if total > seen:
            found.append(
                Return(
                    f"{payment.payment_id}:{total}",
                    payment.payment_id,
                    total - seen,
                    max(at, captured_at),
                )
            )
            seen = total
    return found


def money_of(
    assignment: Assignment,
    *,
    price_minor: int,
    currency: str,
    payments: Iterable[SeenPayment],
    read_at: datetime,
    payment_missing: bool = False,
    orders_open: bool = False,
    rule: OutcomeRule = DEFAULT_RULE,
) -> PurchaseMoney:
    """All confirmed money of one purchase, and whether anything about it is still open."""
    until = assignment.assigned_at + rule.window
    # Paid according to the purchase, by a payment that is not among our records.
    known = not (orders_open or payment_missing)
    captures: list[Capture] = []
    returns: list[Return] = []
    for payment in payments:
        if payment.began_at > until:
            # Whatever becomes of it, it came too late to belong here.
            continue
        if payment.state is PaymentState.FAILED:
            known = known and not payment.undecided
            continue
        if payment.state not in _SETTLED or payment.currency != currency or payment.refund_unclear:
            # In progress, only authorised, or money that cannot be compared with the price, or
            # that may have been returned.
            known = False
            continue
        captured_at = _captured_at(payment, until)
        if captured_at is None:
            known = False
            continue
        captures.append(Capture(payment.payment_id, payment.amount_minor, captured_at))
        returns += _returns(payment, captured_at, read_at)
    return PurchaseMoney(
        assignment.purchase_id,
        price_minor,
        currency,
        tuple(captures),
        tuple(returns),
        state_known=known,
    )


def _refunded(entity: Mapping[str, Any]) -> int:
    given_back = entity.get("amount" if entity.get("status") == "refunded" else "amount_refunded")
    return given_back if type(given_back) is int and given_back > 0 else 0


def _entity(payload: object) -> Mapping[str, Any]:
    for name in ("payload", "payment", "entity"):
        payload = payload.get(name) if isinstance(payload, dict) else None
    return payload if isinstance(payload, dict) else {}


async def load_payments(
    session: AsyncSession, purchase_ids: Collection[UUID]
) -> dict[UUID, list[SeenPayment]]:
    """By the purchase row at which each payment stands."""
    attempts = (
        await session.scalars(
            select(PaymentAttempt).where(PaymentAttempt.purchase_id.in_(purchase_ids))
        )
    ).all()
    events: dict[UUID, list[SeenEvent]] = defaultdict(list)
    for attempt_id, event_type, at, seen_at, payload in (
        await session.execute(
            select(
                PaymentStateTransition.payment_attempt_id,
                PaymentStateTransition.event_type,
                PaymentStateTransition.event_created_at,
                PaymentStateTransition.processed_at,
                WebhookEvent.payload,
            )
            .join(WebhookEvent, WebhookEvent.id == PaymentStateTransition.webhook_event_id)
            .where(
                PaymentStateTransition.payment_attempt_id.in_([item.id for item in attempts]),
                PaymentStateTransition.incoming_state.in_([state.value for state in _SETTLED]),
            )
        )
    ).tuples():
        signed = "reclaimrail_evidence_source" not in payload
        events[attempt_id].append(
            SeenEvent(
                at,
                signed,
                seen_at,
                _refunded(_entity(payload)),
                about_a_refund=event_type.startswith("refund."),
            )
        )
    truths = {
        attempt_id: state
        for attempt_id, state in (
            await session.execute(
                select(
                    PaymentTruthSnapshotRecord.payment_attempt_id, PaymentTruthSnapshotRecord.state
                )
                .where(
                    PaymentTruthSnapshotRecord.payment_attempt_id.in_(
                        [
                            item.id
                            for item in attempts
                            if item.current_state == PaymentState.FAILED.value
                        ]
                    )
                )
                .order_by(
                    PaymentTruthSnapshotRecord.payment_attempt_id,
                    PaymentTruthSnapshotRecord.version.desc(),
                )
                .distinct(PaymentTruthSnapshotRecord.payment_attempt_id)
            )
        ).tuples()
    }
    found: dict[UUID, list[SeenPayment]] = defaultdict(list)
    for attempt in attempts:
        truth = truths.get(attempt.id)
        assert attempt.purchase_id is not None
        found[attempt.purchase_id].append(
            SeenPayment(
                payment_id=attempt.provider_payment_id,
                amount_minor=attempt.amount_minor,
                currency=attempt.currency,
                state=PaymentState(attempt.current_state),
                began_at=attempt.payment_created_at,
                refunded_minor=attempt.amount_refunded_minor,
                refund_unclear=attempt.refund_unclear_minor > 0,
                undecided=truth is None or truth in UNDECIDED_TRUTH,
                events=tuple(events[attempt.id]),
            )
        )
    return found


async def _read_one(
    session: AsyncSession,
    item: AssignedPurchase,
    group: PurchaseGroup,
    payments: Sequence[SeenPayment],
    read_at: datetime,
) -> AssignedPurchase:
    here = {payment.payment_id for payment in payments}
    missing = any(
        row.paid_provider_payment_id not in here
        or (
            row.possible_double_payment_at is not None
            and row.possible_double_payment_id not in here
        )
        for row in group.members
        if row.status == PurchaseStatus.PAID.value
    )

    def read(orders_open: bool) -> AssignedPurchase:
        money = money_of(
            item.assignment,
            price_minor=item.price_minor,
            currency=item.currency,
            payments=payments,
            read_at=read_at,
            payment_missing=missing,
            orders_open=orders_open,
        )
        return finish([item], {money.purchase_id: money}, read_at=read_at)[0]

    done = read(orders_open=False)
    if done.outcome is None or done.outcome.result in {Result.PAID, Result.UNKNOWN}:
        return done
    # Only for "not paid" it matters whether an order that the shop reported was never read.
    reported = await load_registered_orders(session, purchase_id=group.root.id)
    return read(orders_open=True) if any(order.open for order in reported) else done


def _changed(since: datetime) -> Select[tuple[UUID]]:
    """Assigned purchases with a change after their last reading: a payment of any of their
    orders, or the list of these orders. A join changes the row of the order, not its payments.

    It starts from what changed, because what was read grows for ever and what changes does not.
    """
    changes = union_all(
        select(PaymentAttempt.purchase_id.label("id"), PaymentAttempt.updated_at.label("at"))
        # Named states, so that the index on state and time is used.
        .where(
            PaymentAttempt.current_state.in_([state.value for state in PaymentState]),
            PaymentAttempt.updated_at > since,
            PaymentAttempt.purchase_id.is_not(None),
        ),
        select(Purchase.id, Purchase.updated_at).where(
            Purchase.status.in_([status.value for status in PurchaseStatus]),
            Purchase.updated_at > since,
        ),
    ).subquery()
    group = (
        select(changes.c.id, func.max(changes.c.at).label("at"))
        .group_by(changes.c.id)
        .cte("group_of_change", recursive=True)
    )
    here, near = aliased(Purchase), aliased(Purchase)
    # From order to order along the joins, in both directions, however long the chain is.
    group = group.union(
        select(near.id, group.c.at)
        .select_from(group)
        .join(here, here.id == group.c.id)
        .join(near, or_(near.id == here.joined_into_id, near.joined_into_id == here.id))
    )
    later = aliased(PurchaseOutcome)
    return (
        select(PurchaseOutcome.purchase_id)
        .join(group, group.c.id == PurchaseOutcome.purchase_id)
        .where(
            PurchaseOutcome.read_at - IN_FLIGHT < group.c.at,
            ~exists().where(
                later.purchase_id == PurchaseOutcome.purchase_id,
                later.version > PurchaseOutcome.version,
            ),
        )
        .distinct()
    )


def _unknown() -> Select[tuple[UUID]]:
    later = aliased(PurchaseOutcome)
    return select(PurchaseOutcome.purchase_id).where(
        PurchaseOutcome.result == Result.UNKNOWN.value,
        ~exists().where(
            later.purchase_id == PurchaseOutcome.purchase_id,
            later.version > PurchaseOutcome.version,
        ),
    )


async def _look_back(session: AsyncSession, now: datetime) -> datetime:
    """At least a week, and further when no hour was finished for longer than that."""
    finished = await session.scalar(
        select(func.max(ShadowJob.happened_at)).where(
            ShadowJob.part == "learning_every_hour",
            ShadowJob.done_at.is_not(None),
            # The job of this hour is marked as done before its part runs.
            ShadowJob.happened_at < now,
        )
    )
    return min(finished or now, now) - LOOK_BACK


async def _take(session: AsyncSession, now: datetime) -> list[ExperimentAssignment]:
    """Purchases to read now, held until the end of this transaction. Another worker skips them."""
    due = (
        select(ExperimentAssignment)
        .where(
            ExperimentAssignment.assigned_at <= now - DEFAULT_RULE.window - DEFAULT_RULE.reports_in,
            ~exists().where(PurchaseOutcome.purchase_id == ExperimentAssignment.purchase_id),
        )
        .order_by(ExperimentAssignment.assigned_at, ExperimentAssignment.id)
    )
    taken = list(
        await session.scalars(
            due.limit(AT_ONCE).with_for_update(of=ExperimentAssignment, skip_locked=True)
        )
    )
    for wanted in (_changed(await _look_back(session, now)), _unknown()):
        ids = turn(sorted(await session.scalars(wanted)), now)
        taken += await session.scalars(
            select(ExperimentAssignment)
            .where(
                ExperimentAssignment.purchase_id.in_(ids),
                ExperimentAssignment.id.not_in([row.id for row in taken]),
            )
            .order_by(ExperimentAssignment.id)
            .with_for_update(of=ExperimentAssignment, skip_locked=True)
        )
    return taken


def turn(ids: Sequence[UUID], now: datetime, share: int = AT_ONCE) -> Sequence[UUID]:
    """The share of this hour. The next hour goes on behind it, so nobody is held back by those
    that stay as they are, and everybody has a turn while the change is still looked for."""
    if len(ids) <= share:
        return ids
    if len(ids) > share * (LOOK_BACK // HOUR):
        LOGGER.warning("%d purchases wait for another look, more than there is time for", len(ids))
    start = int(now.timestamp() // HOUR.total_seconds()) * share % len(ids)
    return [*ids, *ids][start : start + share]


async def read_outcomes(session: AsyncSession, *, now: datetime) -> int:
    """Store the outcomes that are due and new versions of those that changed.

    A purchase with several draws is read too: its rows are facts. Whether it may be used is
    decided where an estimate is made.
    """
    rows = await _take(session, now)
    if not rows:
        return 0
    ids = {row.purchase_id for row in rows}
    # After the lock: another worker may have stored one just before it.
    earlier = await newest_outcomes(session, ids)
    groups = await purchase_groups(session, ids)
    payments = await load_payments(
        session, {item for group in groups.values() for item in group.ids}
    )
    stored = 0
    for row in rows:
        before = earlier.get(row.purchase_id)
        if before is not None and before.read_at >= now:
            # This hour was late, and a later one has been here.
            continue
        group = groups.get(row.purchase_id)
        item = assigned_purchase(row, before)
        theirs = [
            payment
            for member in (group.members if group else ())
            for payment in payments.get(member.id, ())
        ]
        try:
            if group is None:
                raise ValueError("The purchase does not exist any more")
            after = (await _read_one(session, item, group, theirs, now)).outcome
        except ValueError:
            # One purchase with records that contradict themselves must not hold back the others.
            LOGGER.exception("The money of purchase %s cannot be read", row.purchase_id)
            after = before or finish([item], {}, read_at=now)[0].outcome
        if after is None or after == before:
            continue
        session.add(
            PurchaseOutcome(
                id=uuid4(),
                purchase_id=row.purchase_id,
                version=after.version,
                result=after.result.value,
                kept_minor=after.kept_minor,
                price_minor=after.price_minor,
                currency=after.currency,
                due_at=DEFAULT_RULE.ready_at(item.assignment),
                read_at=after.read_at,
            )
        )
        stored += 1
    await session.flush()
    return stored
