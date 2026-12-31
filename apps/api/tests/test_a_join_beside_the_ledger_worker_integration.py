"""Two orders are joined in the same moment in which the ledger worker takes a refund out (T-177).

Both need the action and the case of the recovery. When they took them in a different order,
PostgreSQL ended one of them. Here the real services meet between the two locks, each of them
first once. Real PostgreSQL, invented payments, no call to Razorpay.
"""

import asyncio
import re
from collections.abc import AsyncIterator, Awaitable
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import func, inspect, select, text, update
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.db.models.original_order import RecoveryCredit
from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import Purchase
from app.db.models.recovery import RecoveryAction, RecoveryCase
from app.db.models.recovery_outcome import RecoveryOutcome, RecoveryOutcomeObservation
from app.services.purchase_service import settle_purchase_join
from app.services.recovery_audit_store import verify_persisted_recovery_audit_chain
from app.services.recovery_outcome_batch import settle_recovery_refunds
from tests.test_original_order_recovery_integration import failed_payment_of
from tests.test_purchase_recovery_integration import AMOUNT, Shop, at, shop
from tests.test_refund_finality_integration import link_order, paid_twice
from tests.test_safe_core_integration import events_of, ledger, shop_number

__all__ = ["shop"]
pytestmark = pytest.mark.asyncio
RETURNED = 100_000
LOCKS_ACTION_OR_CASE = re.compile(r"FROM recovery_(actions|cases)\b.*\bFOR (NO KEY )?UPDATE", re.S)


@dataclass
class Meeting:
    """The session that holds its first lock on an action or a case, and waits to go on."""

    at: re.Pattern[str] = LOCKS_ACTION_OR_CASE
    holds: asyncio.Event = field(default_factory=asyncio.Event)
    go_on: asyncio.Event = field(default_factory=asyncio.Event)
    # The connection of that session.
    pid: int = 0


class StopsAtItsFirstLock(AsyncSession):
    async def execute(self, statement: Any, *args: Any, **kwargs: Any) -> Any:
        result = await super().execute(statement, *args, **kwargs)
        await self._stop_after(statement)
        return result

    async def scalar(self, statement: Any, *args: Any, **kwargs: Any) -> Any:
        result = await super().scalar(statement, *args, **kwargs)
        await self._stop_after(statement)
        return result

    async def _stop_after(self, statement: Any) -> None:
        meeting: Meeting = self.info["meeting"]
        sql = str(statement.compile(dialect=postgresql.dialect()))
        if not meeting.holds.is_set() and meeting.at.search(sql):
            meeting.pid = (await super().execute(select(func.pg_backend_pid()))).scalar_one()
            meeting.holds.set()
            await meeting.go_on.wait()


@pytest_asyncio.fixture
async def stopping() -> AsyncIterator[tuple[Meeting, async_sessionmaker[AsyncSession]]]:
    url = get_settings().database_url
    assert url is not None
    engine, meeting = create_async_engine(url.get_secret_value()), Meeting()
    yield (
        meeting,
        async_sessionmaker(
            engine, class_=StopsAtItsFirstLock, expire_on_commit=False, info={"meeting": meeting}
        ),
    )
    await engine.dispose()


async def until_blocked_by(
    shop: Shop, pid: int, other: asyncio.Future[Any], *, or_done: bool = False
) -> None:
    """Return once PostgreSQL says that somebody waits for a lock of this connection.

    ``or_done``: also when the other one ended meanwhile, because it does not wait.
    """
    async with asyncio.timeout(20), shop.sessions() as session:
        while not await session.scalar(
            text("SELECT count(*) FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid))"),
            {"pid": pid},
        ):
            if or_done and other.done():
                return
            assert not other.done(), "both have to meet, or this test shows nothing"
            await session.rollback()
            await asyncio.sleep(0.01)


async def join(sessions: async_sessionmaker[AsyncSession], order_id: UUID) -> object:
    async with sessions.begin() as session:
        return await settle_purchase_join(session, purchase_id=order_id, settled_at=at(41))


async def take_refunds(sessions: async_sessionmaker[AsyncSession], minute: float = 42) -> int:
    return await settle_recovery_refunds(sessions, reference_time=at(minute), batch_size=100)


async def recovered_through(route: str, shop: Shop) -> UUID:
    """A recovery that is in the ledger. Then part of its money goes back, and we learn that its
    order belongs to a purchase of the shop. Neither the ledger nor the join has run yet."""
    if route == "link":
        case_id, paid, order_id = await paid_twice(shop, second=False), "link", link_order(shop)
    else:
        world = await failed_payment_of(shop)
        await world.intake(2)
        await world.execute(3)
        await world.deliver(4)
        await world.open(5)
        await world.report("b", 6)
        await shop.webhook("b", "captured", 6)
        await world.settle(7)
        case_id, paid, order_id = await world.case_id(), "b", shop.order_id
    assert await ledger(shop) == {"recovered": AMOUNT}
    await shop.webhook(paid, "captured", 30, order_id=order_id, extra={"amount_refunded": RETURNED})
    await shop.webhook("a", "failed", 40, extra=shop_number(shop))
    return case_id


async def nothing_is_left_open(shop: Shop) -> None:
    async with shop.sessions() as session:
        assert not await session.scalar(
            text(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()"
                " AND backend_type = 'client backend' AND pid <> pg_backend_pid()"
                " AND xact_start IS NOT NULL"
            )
        )


@pytest.mark.parametrize("route", ["link", "original order"])
@pytest.mark.parametrize("first", ["the join", "the ledger worker"])
async def test_a_join_and_the_ledger_worker_never_end_each_other(
    shop: Shop,
    stopping: tuple[Meeting, async_sessionmaker[AsyncSession]],
    route: str,
    first: str,
) -> None:
    case_id = await recovered_through(route, shop)
    order, history = await shop.purchase(), await events_of(shop, case_id)
    assert (order.joined_into_id is not None, order.joined_at) == (True, None)
    meeting, sessions = stopping

    async def both(
        holder: Awaitable[Any], waiter: Awaitable[Any]
    ) -> tuple[object | BaseException, object | BaseException]:
        """The first one holds a lock, the second one waits for it, and then both go on."""
        one = asyncio.ensure_future(holder)
        await asyncio.wait_for(meeting.holds.wait(), 20)
        two = asyncio.ensure_future(waiter)
        try:
            await until_blocked_by(shop, meeting.pid, two)
        finally:
            meeting.go_on.set()
            done = await asyncio.wait_for(asyncio.gather(one, two, return_exceptions=True), 30)
        return done[0], done[1]

    if first == "the join":
        joined, settled = await both(join(sessions, order.id), take_refunds(shop.sessions))
    else:
        settled, joined = await both(take_refunds(sessions), join(shop.sessions, order.id))
    for ended in (joined, settled):
        if isinstance(ended, BaseException):
            raise ended

    # Nobody was withdrawn, one row was written, and there is nothing to do again.
    assert (joined, settled) == ((), 1)
    await nothing_is_left_open(shop)
    assert await take_refunds(shop.sessions, 43) == 0
    async with shop.sessions() as session:
        order = await session.get_one(Purchase, order.id)
        case = await session.get_one(RecoveryCase, case_id)
        assert (order.joined_at, case.purchase_id) == (at(41), order.joined_into_id)
        left = select(func.count()).where(PaymentAttempt.purchase_id == order.id)
        assert await session.scalar(left) == 0
        (outcome,) = await session.scalars(
            select(RecoveryOutcome).where(RecoveryOutcome.recovery_case_id == case_id)
        )
        assert (outcome.status, outcome.gross_recovered_minor, outcome.reversed_minor) == (
            "reversed",
            AMOUNT,
            RETURNED,
        )
        looks = select(RecoveryOutcomeObservation.reversed_minor).where(
            RecoveryOutcomeObservation.recovery_outcome_id == outcome.id
        )
        assert sorted(await session.scalars(looks)) == [0, RETURNED]
        credits = await session.scalars(
            select(RecoveryCredit).where(RecoveryCredit.recovery_case_id == case_id)
        )
        # A link is credited by its row in the ledger alone.
        assert [(item.purchase_id, item.amount_minor) for item in credits] == (
            [] if route == "link" else [(order.joined_into_id, AMOUNT)]
        )
        assert (
            await verify_persisted_recovery_audit_chain(session, recovery_case_id=case_id)
        ).valid
    assert await events_of(shop, case_id) == [*history, "outcome.recovery_refunded"]
    assert await ledger(shop) == {"recovered": AMOUNT - RETURNED}


async def test_an_action_that_changed_meanwhile_is_left_to_the_next_round(shop: Shop) -> None:
    """The worker has to know which action to lock before it holds anything."""
    case_id = await recovered_through("link", shop)
    async with shop.sessions.begin() as session:
        action = await session.scalar(
            select(RecoveryAction).where(RecoveryAction.recovery_case_id == case_id)
        )
        assert action is not None
        names = [item.key for item in inspect(RecoveryAction).column_attrs]
        columns = {name: getattr(action, name) for name in names}
        later = RecoveryAction(
            **columns | {"id": uuid4(), "sequence_number": 9, "idempotency_key": uuid4().hex}
        )
        session.add(later)

    async with shop.sessions() as holder:
        await holder.get_one(RecoveryAction, action.id, with_for_update=True)
        pid = await holder.scalar(select(func.pg_backend_pid()))
        assert pid is not None
        worker = asyncio.ensure_future(take_refunds(shop.sessions))
        await until_blocked_by(shop, pid, worker)
        async with shop.sessions.begin() as session:
            await session.execute(
                update(RecoveryOutcome)
                .where(RecoveryOutcome.recovery_case_id == case_id)
                .values(recovery_action_id=later.id)
            )
        await holder.rollback()
        assert await asyncio.wait_for(worker, 20) == 0
    assert await ledger(shop) == {"recovered": AMOUNT}

    assert await take_refunds(shop.sessions, 43) == 1
    assert await ledger(shop) == {"recovered": AMOUNT - RETURNED}
