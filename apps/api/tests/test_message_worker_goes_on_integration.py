"""One part of the message worker fails, and the others still do their work (T-133).

PostgreSQL and the real worker pass. The table of the modes is really gone, not a stand-in for it.
"""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, text

from app.db.models.customer_message import CustomerMessageUsage
from app.db.models.guard_query import GuardQuery
from app.db.models.payment_promise import PaymentPromiseRecord
from app.integrations.recorded_answers import RecordedTransport
from app.integrations.structured_output import StructuredAnswer
from app.services.customer_message_ai_service import JobResult, outside_reader, reader_from
from app.workers import customer_message_worker
from app.workers.customer_message_worker import (
    PartsFailedError,
    run_customer_message_pass,
    run_customer_message_worker,
)
from tests.test_customer_message_ai_integration import (
    DAY,
    UNCLEAR,
    clean_queue,
    clock,
    job_of,
    say,
    settings_with,
    stored,
    used,
    work,
)
from tests.test_purchase_recovery_integration import KEY, Shop, at, shop

__all__ = ["clean_queue", "shop"]
SETTINGS = settings_with(
    customer_message_ai_mode="recorded",
    payment_promises_enabled=True,
    contact_fingerprint_key=SecretStr(KEY.secret.decode()),
)


@asynccontextmanager
async def gone(shop: Shop, table: str) -> AsyncIterator[None]:
    async def rename(old: str, new: str) -> None:
        async with shop.sessions.begin() as session:
            await session.execute(text(f"ALTER TABLE {old} RENAME TO {new}"))

    await rename(table, f"{table}_away")
    try:
        yield
    finally:
        await rename(f"{table}_away", table)


@asynccontextmanager
async def locked(shop: Shop, table: str) -> AsyncIterator[None]:
    """Somebody holds the whole table, as a migration does. Nobody else can read it meanwhile."""
    async with shop.sessions() as holder:
        await holder.execute(text(f"LOCK TABLE {table} IN ACCESS EXCLUSIVE MODE"))
        try:
            yield
        finally:
            await holder.rollback()


unreadable = pytest.mark.parametrize("without", [gone, locked])
Without = Callable[[Shop, str], AbstractAsyncContextManager[None]]


async def work_for_every_part(shop: Shop) -> None:
    """A named day, an old question of an agent and an old counter, each for another part."""
    await say(shop, "I will pay tomorrow", 4)
    async with shop.sessions.begin() as session:
        session.add(
            CustomerMessageUsage(
                scope="shop",
                subject=shop.account_id,
                what="messages",
                day=(at(0) - timedelta(days=90)).date(),
                used=7,
            )
        )
        session.add(
            GuardQuery(
                record_id=uuid4(),
                account_id=shop.account_id,
                agent="voice",
                asked_order_id=shop.order_id,
                intended_action="charge",
                verdict="wait",
                reason="purchase_not_known",
                details=[],
                answered_at=at(0) - timedelta(days=800),
                valid_until=at(0) - timedelta(days=800),
                rules_version="collect-guard-v2",
                visibility="known_orders_only",
            )
        )


async def every_part_worked(shop: Shop, metrics: dict[str, Any]) -> None:
    async with shop.sessions() as session:
        for table, left in ((PaymentPromiseRecord, 1), (GuardQuery, 0)):
            found = select(func.count()).where(table.account_id == shop.account_id)
            assert await session.scalar(found) == left, table
    assert await used(shop, "shop", "messages", shop.account_id) == 2, "the old counter is gone"
    assert "guard_payment_checks" in metrics
    others = {f"{name}_round_failed" for name in ("promises", "charges", "questions", "clean_up")}
    assert not others & metrics.keys()


@pytest.mark.asyncio
@unreadable
async def test_modes_that_cannot_be_read_mean_off_and_every_later_job_runs(
    shop: Shop, without: Without
) -> None:
    await shop.failed_case()
    message_id = (await say(shop, UNCLEAR, ai=True)).message_id
    await work_for_every_part(shop)
    async with without(shop, "ai_part_modes"), asyncio.timeout(15):
        metrics = await run_customer_message_pass(
            shop.sessions, settings=SETTINGS, outside=reader_from(SETTINGS), clock=clock(5)
        )
    await every_part_worked(shop, metrics)
    job = await job_of(shop, message_id)
    assert (job.state, job.reason, job.attempt_count) == ("fell_back", "mode_cannot_be_read", 0)
    assert metrics["ai_fell_back"] == 1 and "readings_round_failed" not in metrics
    assert (await stored(shop, message_id)).review_reasons == ["not_understood"]


@pytest.mark.asyncio
async def test_an_error_while_messages_are_read_stops_no_other_part(
    shop: Shop, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    await shop.failed_case()
    message_id = (await say(shop, UNCLEAR, ai=True)).message_id
    await work_for_every_part(shop)

    async def broken(*_: Any, **__: Any) -> None:
        raise RuntimeError("Size chart bhej do")

    monkeypatch.setattr(customer_message_worker, "run_next_reading", broken)
    metrics = await run_customer_message_pass(
        shop.sessions, settings=SETTINGS, outside=reader_from(SETTINGS), clock=clock(3 + DAY)
    )
    await every_part_worked(shop, metrics)
    assert metrics["readings_round_failed"] is True
    assert "Size chart" not in caplog.text and "RuntimeError" in caplog.text
    # The pause has its own clock and does not need the reader either.
    assert (await stored(shop, message_id)).pause_state == "escalated"


@pytest.mark.asyncio
@unreadable
@pytest.mark.parametrize("table", ["ai_part_modes", "ai_part_answers"])
async def test_an_answer_is_stored_once_when_the_modes_go_while_the_reader_works(
    shop: Shop, table: str, without: Without
) -> None:
    """Else the lease ends, the message counts as lost and is asked about again."""
    asked = 0
    await shop.failed_case()
    message_id = (await say(shop, UNCLEAR, ai=True)).message_id

    class Slow(RecordedTransport):
        async def ask(self, **asks: Any) -> StructuredAnswer:
            nonlocal asked
            asked += 1
            await leaving.__aenter__()
            return await super().ask(**asks)

    leaving = without(shop, table)
    try:
        async with asyncio.timeout(15):
            results = [await work(shop, outside_reader(Slow()), minute) for minute in (5, 50)]
    finally:
        await leaving.__aexit__(None, None, None)
    assert (results, asked) == ([JobResult.COMPARED, None], 1)
    assert (await job_of(shop, message_id)).receipt is not None


# --- The health of the worker. ------------------------------------------------------------------


class Beat:
    """What the worker says about itself."""

    def __init__(self) -> None:
        self.said: list[tuple[str, dict[str, Any]]] = []

    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    async def record_success(self, metrics: dict[str, Any]) -> None:
        self.said.append(("success", metrics))

    async def record_failure(
        self, error: BaseException, metrics: dict[str, Any] | None = None
    ) -> None:
        self.said.append((type(error).__name__, metrics or {}))


@pytest.fixture
def beat(monkeypatch: pytest.MonkeyPatch) -> Beat:
    beat = Beat()
    monkeypatch.setattr(
        customer_message_worker, "create_worker_heartbeat_reporter", lambda *_, **__: beat
    )
    return beat


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("broken", "part"),
    [
        ("close_waiting_jobs", "readings"),
        ("look_after_promises", "promises"),
        ("check_payments_after_charges", "charges"),
        ("forget_old_questions", "questions"),
        ("forget_old_usage", "clean_up"),
    ],
)
async def test_a_round_with_a_failed_part_is_no_healthy_round(
    shop: Shop, beat: Beat, monkeypatch: pytest.MonkeyPatch, broken: str, part: str
) -> None:
    """Every part still runs. The health says that one failed, and a single run ends with an
    error, as it did when the first error ended everything."""

    async def fails(*_: Any, **__: Any) -> None:
        raise RuntimeError("Size chart bhej do")

    monkeypatch.setattr(customer_message_worker, broken, fails)
    with pytest.raises(PartsFailedError, match=f"^{part}$"):
        await run_customer_message_worker(run_once=True)
    ((said, metrics),) = beat.said
    assert said == "PartsFailedError"
    # What the other parts did is not lost.
    assert [name for name in metrics if name.endswith("_round_failed")] == [f"{part}_round_failed"]
    assert {"escalated_messages", "ai_mode"} <= metrics.keys()


@pytest.mark.asyncio
async def test_a_round_without_a_failed_part_is_a_success(shop: Shop, beat: Beat) -> None:
    await run_customer_message_worker(run_once=True)
    assert [said for said, _ in beat.said] == ["success"]
