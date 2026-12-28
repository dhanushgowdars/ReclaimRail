"""The guard with its real parts: our records, the stored questions and the limit of the day."""

import asyncio
import logging
from collections import Counter
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Final, Self

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from app.core.config import Settings
from app.core.database import GUARD_CONNECTIONS, get_guard_session_factory
from app.db.models.guard_query import GuardQuery
from app.db.models.payment import PaymentAttempt
from app.db.models.payment_truth import PaymentTruthReconciliationState
from app.db.models.purchase import Purchase
from app.domain.guard.verdict import IntendedAction, Verdict
from app.services.collect_guard_service import CollectGuard, FactsSource, StoredFacts
from app.services.contact_permission_service import contact_key
from app.services.customer_message_limits import Use, next_utc_day, take
from app.services.guard_query_store import StoredQuestions
from app.services.original_order_service import original_order_rules
from app.services.payment_promise_store import load_promise_hold
from app.services.payment_truth_reconciliation import request_payment_checks

LOGGER = logging.getLogger("reclaimrail.collect-guard")
Clock = Callable[[], datetime]
# After this time the usual checks of a payment are enough again.
CHARGES_OF: Final = timedelta(hours=1)


def utc_now() -> datetime:
    return datetime.now(UTC)


class GuardBusyError(RuntimeError):
    """Too many questions at once. The agent gets no answer, so it has no permission."""


class GuardDoor:
    """Only as many questions at once as the guard has connections, and a short line per shop.

    The same process takes the events of payments. They must not wait behind agents.
    """

    def __init__(self, *, at_once: int = GUARD_CONNECTIONS, of_one_shop: int = 8) -> None:
        self._places = asyncio.Semaphore(at_once)
        self._most = of_one_shop
        self._inside: Counter[str] = Counter()

    @asynccontextmanager
    async def enter(self, account_id: str) -> AsyncIterator[None]:
        if self._inside[account_id] >= self._most:
            raise GuardBusyError("Too many questions of this shop at once")
        self._inside[account_id] += 1
        try:
            async with self._places:
                yield
        finally:
            self._inside[account_id] -= 1
            if not self._inside[account_id]:
                del self._inside[account_id]


@lru_cache(maxsize=1)
def guard_door() -> GuardDoor:
    """One for the whole process: the signed address and MCP share it."""
    return GuardDoor()


@dataclass(frozen=True, slots=True)
class GuardRuntime:
    guard: CollectGuard
    facts: FactsSource
    session_factory: async_sessionmaker[AsyncSession]
    clock: Clock
    questions_a_day: int

    @classmethod
    def of(
        cls,
        settings: Settings,
        *,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        clock: Clock = utc_now,
    ) -> Self:
        sessions = session_factory or get_guard_session_factory()
        facts = StoredFacts(
            sessions,
            clock=clock,
            contact_key=contact_key(settings),
            original_order=original_order_rules(settings),
            approval_threshold_minor=settings.recovery_approval_threshold_minor,
            promise_hold=load_promise_hold,
        )
        guard = CollectGuard(
            facts, StoredQuestions(sessions), clock=clock, hours=settings.contact_hours
        )
        return cls(guard, facts, sessions, clock, settings.collect_guard_daily_questions_per_shop)

    async def over_the_limit(self, account_id: str) -> int | None:
        """Count one question of this shop. Seconds to wait when it was one too many."""
        now = self.clock()
        try:
            async with self.session_factory.begin() as session:
                over = await take(
                    session,
                    (Use("shop", account_id, "guard_questions", self.questions_a_day),),
                    at=now,
                )
        except Exception as error:
            # The guard needs the same database. Without it the answer is "wait" anyway.
            LOGGER.error("A question could not be counted: %s", type(error).__name__)
            return None
        return max(1, round((next_utc_day(now) - now).total_seconds())) if over else None


async def check_payments_after_charges(
    session_factory: async_sessionmaker[AsyncSession], *, now: datetime, at_most: int = 50
) -> int:
    """After an agent was allowed to charge, ask Razorpay once about the purchase.

    Once: as soon as a check began after the end of the "allow", the usual rules for repeating it
    count and nothing is asked for here again.
    """
    control = PaymentTruthReconciliationState
    order = aliased(Purchase)
    asked = aliased(Purchase)
    async with session_factory.begin() as session:
        purchases = (
            await session.scalars(
                select(GuardQuery.purchase_id)
                .join(asked, asked.id == GuardQuery.purchase_id)
                .join(
                    order,
                    func.coalesce(order.joined_into_id, order.id)
                    == func.coalesce(asked.joined_into_id, asked.id),
                )
                .join(PaymentAttempt, PaymentAttempt.purchase_id == order.id)
                .join(control, control.payment_attempt_id == PaymentAttempt.id)
                .where(
                    GuardQuery.verdict == Verdict.ALLOW.value,
                    GuardQuery.intended_action == IntendedAction.CHARGE.value,
                    GuardQuery.valid_until <= now,
                    GuardQuery.valid_until > now - CHARGES_OF,
                    or_(
                        control.last_attempt_at.is_(None),
                        control.last_attempt_at < GuardQuery.valid_until,
                    ),
                    # A check that is planned for now or earlier needs no second wish.
                    or_(control.next_retry_at.is_(None), control.next_retry_at > now),
                    control.blocked_reason.is_distinct_from("controlled_synthetic"),
                )
                .distinct()
                .limit(at_most)
            )
        ).all()
        for purchase_id in purchases:
            assert purchase_id is not None
            root = select(func.coalesce(Purchase.joined_into_id, Purchase.id)).where(
                Purchase.id == purchase_id
            )
            ids = await session.scalars(
                select(Purchase.id).where(
                    func.coalesce(Purchase.joined_into_id, Purchase.id) == root.scalar_subquery()
                )
            )
            await request_payment_checks(session, purchase_ids=frozenset(ids), requested_at=now)
    return len(purchases)
