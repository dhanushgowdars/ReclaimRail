"""Payments that paid a purchase and that we never stored.

When the event of a payment on our recovery link is lost, only the link tells of it. The purchase
is then "paid", but nobody would see a refund of that payment, and what became of the purchase
stays unknown. Only customers who got a link can be concerned, so the outcomes of the two groups
would be unlike. So the orders of the purchase are read, whoever paid them and however.

The answer goes through the code that stores every payment. That code alone decides about money.

Bounded: after a wait for the event itself there are nine questions within about four days, five
rows in a round and five orders in a question. Then the row stays, given up, with the reason. A
try is counted before Razorpay is asked, so a crash costs a try and never adds one.

Without a provider (the switch is off) nothing is asked and no try is used up. The gap is noted
all the same, so that a person sees it and nothing is lost when the switch is turned on later.

Our key opens one shop. A purchase that names another one is given up without a question.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final
from uuid import UUID

from sqlalchemy import exists, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.payment import PaymentAttempt, PaymentStateTransition
from app.db.models.payment_truth import MissingPaymentCheck
from app.db.models.purchase import Purchase, PurchaseReferenceType, PurchaseStatus
from app.db.models.webhook import WebhookEvent
from app.integrations.razorpay.orders import (
    RazorpayOrderProvider,
    RazorpayOrderProviderError,
    RazorpayProviderFailureKind,
)
from app.services.assigned_purchases import purchase_groups
from app.services.order_registration_service import store_order_payments
from app.services.payment_truth_reconciliation import (
    CONTROLLED_SYNTHETIC_EVIDENCE_SOURCES,
    versions_of_order,
)

LOGGER = logging.getLogger("reclaimrail.missing-payment")
SessionFactory = async_sessionmaker[AsyncSession]
PROVIDER: Final = "razorpay"
# Its own event usually comes first. Then Razorpay is not asked at all.
WAIT_FOR_THE_EVENT: Final = timedelta(minutes=2)
PAUSES: Final = tuple(
    timedelta(minutes=minutes) for minutes in (5, 15, 60, 180, 360, 720, 1440, 1440, 1440)
)
AT_ONCE: Final = 5
ORDERS_AT_ONCE: Final = 5
FAILURES_IN_A_ROW: Final = 3
# "Too many requests" is about our key, so every question rests, not only this one.
RATE_LIMIT_REST: Final = timedelta(minutes=1)
# What was paid longer ago was noted long ago.
LOOK_BACK: Final = timedelta(days=2)
# It is about this one order. The next order may still have the payment.
ONLY_THIS_ORDER: Final = frozenset(
    {
        RazorpayProviderFailureKind.VALIDATION_REJECTED,
        RazorpayProviderFailureKind.MALFORMED_RESPONSE,
    }
)
# These come as "validation rejected" too, but they are about our key.
KEY_REFUSED: Final = frozenset({401, 403})


@dataclass(frozen=True, slots=True)
class MissingPaymentResult:
    noted: int = 0
    asked: int = 0
    found: int = 0
    given_up: int = 0
    # Of all time, for the health of the worker.
    waiting: int = 0
    given_up_in_all: int = 0


@dataclass(frozen=True, slots=True)
class _Question:
    payment_id: str
    orders: tuple[str, ...]
    last: bool


async def _note_missing(session: AsyncSession, now: datetime) -> int:
    noted = 0
    for named in (Purchase.paid_provider_payment_id, Purchase.possible_double_payment_id):
        rows = await session.execute(
            select(Purchase.id, named)
            .where(
                Purchase.provider == PROVIDER,
                Purchase.status == PurchaseStatus.PAID.value,
                Purchase.updated_at >= now - LOOK_BACK,
                named.is_not(None),
                ~exists().where(
                    PaymentAttempt.provider == PROVIDER, PaymentAttempt.provider_payment_id == named
                ),
                ~exists().where(
                    MissingPaymentCheck.provider == PROVIDER,
                    MissingPaymentCheck.provider_payment_id == named,
                ),
            )
            .order_by(Purchase.updated_at, Purchase.id)
            .limit(100)
        )
        for purchase_id, payment_id in rows.tuples():
            added = await session.scalar(
                insert(MissingPaymentCheck)
                .values(
                    provider=PROVIDER,
                    provider_payment_id=payment_id,
                    purchase_id=purchase_id,
                    noted_at=now,
                    next_try_at=now + WAIT_FOR_THE_EVENT,
                )
                .on_conflict_do_nothing()
                .returning(MissingPaymentCheck.purchase_id)
            )
            noted += added is not None
    return noted


async def _is_stored(session: AsyncSession, payment_id: str) -> bool:
    return bool(
        await session.scalar(
            select(
                exists().where(
                    PaymentAttempt.provider == PROVIDER,
                    PaymentAttempt.provider_payment_id == payment_id,
                )
            )
        )
    )


async def _is_invented(session: AsyncSession, purchase_ids: Sequence[UUID]) -> bool:
    """The IDs of invented payments must never be sent to Razorpay."""
    source = func.lower(func.btrim(WebhookEvent.payload["reclaimrail_evidence_source"].astext))
    return bool(
        await session.scalar(
            select(
                exists().where(
                    PaymentAttempt.purchase_id.in_(purchase_ids),
                    PaymentStateTransition.payment_attempt_id == PaymentAttempt.id,
                    PaymentStateTransition.webhook_event_id == WebhookEvent.id,
                    source.in_(CONTROLLED_SYNTHETIC_EVIDENCE_SOURCES),
                )
            )
        )
    )


def _close(row: MissingPaymentCheck, now: datetime, problem: str | None = None) -> None:
    row.next_try_at = None
    if problem is None:
        row.found_at, row.last_problem = now, None
    else:
        row.given_up_at, row.last_problem = now, problem


async def _claim(
    session: AsyncSession, payment_id: str, now: datetime, own_account_id: str | None
) -> _Question | bool | None:
    """The question to ask, True if the payment is here by now, False if it was given up."""
    row = await session.scalar(
        select(MissingPaymentCheck)
        .where(
            MissingPaymentCheck.provider == PROVIDER,
            MissingPaymentCheck.provider_payment_id == payment_id,
            MissingPaymentCheck.next_try_at <= now,
        )
        .with_for_update(skip_locked=True)
    )
    if row is None:
        return None
    if await _is_stored(session, payment_id):
        _close(row, now)
        return True
    if row.tries >= len(PAUSES):
        # The last try ended with a crash.
        _close(row, now, row.last_problem or "no_answer")
        return False
    group = (await purchase_groups(session, [row.purchase_id])).get(row.purchase_id)
    if group is None or await _is_invented(session, sorted(group.ids)):
        _close(row, now, "purchase_is_gone" if group is None else "controlled_synthetic")
        return False
    shops = {item.account_id for item in group.members} - {None}
    if own_account_id is not None and shops - {own_account_id}:
        _close(row, now, "another_account")
        return False
    orders = [
        item.provider_reference
        # The order of a link is the newest one.
        for item in sorted(group.members, key=lambda item: item.created_at, reverse=True)
        if item.reference_type == PurchaseReferenceType.ORDER.value
    ]
    # With more orders than fit into one question, each try asks about the next ones.
    begin = row.tries * ORDERS_AT_ONCE % len(orders) if len(orders) > ORDERS_AT_ONCE else 0
    turn = (orders[begin:] + orders[:begin])[:ORDERS_AT_ONCE]
    row.next_try_at = now + PAUSES[row.tries]
    row.tries += 1
    return _Question(payment_id, tuple(turn), row.tries >= len(PAUSES))


async def _ask(
    session_factory: SessionFactory,
    provider: RazorpayOrderProvider,
    question: _Question,
    now: datetime,
) -> str | None:
    """None: it is stored now. Otherwise why not."""
    if not question.orders:
        return "order_not_known"
    problem = "not_on_its_orders"
    for order_id in question.orders:
        async with session_factory() as session:
            versions = await versions_of_order(
                session, provider=PROVIDER, provider_order_id=order_id
            )
        try:
            payments = await provider.fetch_order_payments(order_id)
        except RazorpayOrderProviderError as error:
            if error.kind not in ONLY_THIS_ORDER or error.status_code in KEY_REFUSED:
                raise
            problem = error.kind.value
            continue
        if any(item.order_id != order_id for item in payments):
            problem = "payments_of_another_order"
            continue
        if all(item.payment_id != question.payment_id for item in payments):
            continue
        await store_order_payments(session_factory, payments, versions=versions, now=now)
        async with session_factory() as session:
            return None if await _is_stored(session, question.payment_id) else "not_stored"
    return problem


async def _counted(session: AsyncSession) -> tuple[int, int]:
    """Still open, and given up, of all time."""
    waiting, given_up = (
        await session.execute(
            select(
                func.count().filter(MissingPaymentCheck.next_try_at.is_not(None)),
                func.count().filter(MissingPaymentCheck.given_up_at.is_not(None)),
            )
        )
    ).one()
    return waiting, given_up


async def _only_note(session_factory: SessionFactory, now: datetime) -> MissingPaymentResult:
    async with session_factory.begin() as session:
        noted = await _note_missing(session, now)
        # Its own event came after all.
        came = await session.scalars(
            update(MissingPaymentCheck)
            .where(
                MissingPaymentCheck.provider == PROVIDER,
                MissingPaymentCheck.next_try_at.is_not(None),
                exists().where(
                    PaymentAttempt.provider == MissingPaymentCheck.provider,
                    PaymentAttempt.provider_payment_id == MissingPaymentCheck.provider_payment_id,
                ),
            )
            .values(next_try_at=None, found_at=now, last_problem=None)
            .returning(MissingPaymentCheck.provider_payment_id)
            .execution_options(synchronize_session=False)
        )
        found = len(came.all())
        waiting, given_up = await _counted(session)
    return MissingPaymentResult(noted, 0, found, 0, waiting, given_up)


async def find_missing_payments(
    session_factory: SessionFactory,
    *,
    provider: RazorpayOrderProvider | None,
    own_account_id: str | None,
    now: datetime,
) -> MissingPaymentResult:
    """``own_account_id`` is the shop of our key. Without it no purchase can be told apart."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("The time must be timezone-aware")
    if provider is None:
        return await _only_note(session_factory, now)
    async with session_factory.begin() as session:
        noted = await _note_missing(session, now)
        due = (
            await session.scalars(
                select(MissingPaymentCheck.provider_payment_id)
                .where(
                    MissingPaymentCheck.provider == PROVIDER,
                    MissingPaymentCheck.next_try_at <= now,
                )
                .order_by(MissingPaymentCheck.next_try_at, MissingPaymentCheck.provider_payment_id)
                .limit(AT_ONCE)
            )
        ).all()
    asked = found = given_up = failures = 0
    for payment_id in due:
        if failures >= FAILURES_IN_A_ROW:
            break
        async with session_factory.begin() as session:
            claimed = await _claim(session, payment_id, now, own_account_id)
        if claimed is None:
            continue
        if isinstance(claimed, bool):
            found += claimed
            given_up += not claimed
            continue
        asked += 1
        rest = False
        try:
            problem = await _ask(session_factory, provider, claimed, now)
            failures = 0
        except RazorpayOrderProviderError as error:
            problem = error.kind.value
            failures += 1
            rest = error.kind is RazorpayProviderFailureKind.RATE_LIMITED
        except ValueError:
            # Razorpay answered, but this does not fit what is stored.
            LOGGER.exception("A payment that only a link named could not be stored")
            problem = "not_stored"
        except Exception as error:
            # One faulty row must not hold back the others, nor the recovery that comes after this.
            LOGGER.exception("A question about a payment that only a link named has failed")
            problem = type(error).__name__[:64]
            failures += 1
        async with session_factory.begin() as session:
            row = await session.get_one(
                MissingPaymentCheck, (PROVIDER, payment_id), with_for_update=True
            )
            if row.next_try_at is None:
                # Closed by another process while Razorpay was asked. That stands.
                pass
            elif problem is None or await _is_stored(session, payment_id):
                # Its own event may have come during the question.
                _close(row, now)
                found += 1
            elif claimed.last:
                _close(row, now, problem)
                given_up += 1
            else:
                row.last_problem = problem
        if rest:
            # The try of this row counts, so that this too comes to an end.
            async with session_factory.begin() as session:
                await session.execute(
                    update(MissingPaymentCheck)
                    .where(
                        MissingPaymentCheck.provider == PROVIDER,
                        MissingPaymentCheck.next_try_at < now + RATE_LIMIT_REST,
                    )
                    .values(next_try_at=now + RATE_LIMIT_REST)
                    .execution_options(synchronize_session=False)
                )
            break
    async with session_factory() as session:
        waiting, all_given_up = await _counted(session)
    return MissingPaymentResult(noted, asked, found, given_up, waiting, all_given_up)
