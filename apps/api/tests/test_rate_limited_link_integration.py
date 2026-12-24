"""Razorpay answers "too many requests" (429) when we ask for a recovery link.

Real services and PostgreSQL, a simulated Razorpay. A 429 means that nothing was made, so
another try is safe. It must end: with a link, a refusal by our rules, or a person.
"""

from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import select, update

from app.db.models.recovery import RecoveryAction, RecoveryAuditEvent
from app.integrations.razorpay.payment_links import (
    RazorpayPaymentLink,
    RazorpayPaymentLinkProviderError,
    RazorpayPaymentLinkRequest,
)
from app.services.recovery_action_batch import discover_executable_recovery_action_ids
from app.services.recovery_action_executor import RecoveryActionNotDueError
from app.services.recovery_audit_store import verify_persisted_recovery_audit_chain
from app.services.recovery_compensation_service import RecoveryCompensationDisposition
from app.services.recovery_purchase_view import load_recovery_purchase_view
from tests.test_purchase_recovery_integration import Shop, at, shop
from tests.test_safe_core_integration import (
    approval_of,
    approve,
    events_of,
    run_worker,
    stop,
    waiting_for_approval,
)

__all__ = ["shop"]  # The fixture is shared with the first purchase tests.


class Busy:
    """Razorpay's create endpoint, with the answers given in advance."""

    def __init__(self, shop: Shop, *codes: int | None, then: int | None = None) -> None:  # noqa: F811
        self.codes, self.then = list(codes), then
        self.asked: list[str] = []
        self.retry_after: timedelta | None = None
        self._create = shop.links.create_payment_link
        shop.links.create_payment_link = self.create  # type: ignore[method-assign]

    async def create(self, request: RazorpayPaymentLinkRequest) -> RazorpayPaymentLink:
        self.asked.append(request.reference_id)
        code = self.codes.pop(0) if self.codes else self.then
        if code is None:
            return await self._create(request)
        raise RazorpayPaymentLinkProviderError(
            "busy",
            retryable=code == 429 or code >= 500,
            status_code=code,
            **({"retry_after": self.retry_after} if self.retry_after else {}),
        )


async def planned(shop: Shop) -> tuple[UUID, UUID]:  # noqa: F811
    case_id = await shop.failed_case()
    return case_id, await shop.plan(case_id)


async def work(shop: Shop, start: int, end: int) -> None:  # noqa: F811
    for minute in range(start, end):
        await run_worker(shop, minute)


@pytest.mark.asyncio
async def test_a_day_of_429_ends_with_a_person_and_not_with_silence(shop: Shop) -> None:  # noqa: F811
    case_id, action_id = await planned(shop)
    opening = await events_of(shop, case_id)
    busy = Busy(shop, then=429)
    await work(shop, 3, 8 * 60)

    case, action = await shop.case(case_id), await shop.action(action_id)
    assert (case.status, case.next_action_at) == ("escalated", None)
    assert action.status == "failed"
    assert len(set(busy.asked)) == 1
    asked = len(busy.asked)
    await work(shop, 8 * 60, 9 * 60)
    assert len(busy.asked) == asked, "nothing is asked again after a person was told"
    assert await events_of(shop, case_id) == [
        *opening,
        *["action.payment_link.started", "action.payment_link.deferred"] * (asked - 1),
        *["action.payment_link.started", "action.payment_link.rate_limit_exhausted"],
    ]
    async with shop.sessions() as session:
        await verify_persisted_recovery_audit_chain(session, recovery_case_id=case_id)
        view = await load_recovery_purchase_view(session, recovery_case_id=case_id, viewed_at=at(5))
    assert view.link_retry is not None
    assert (view.link_retry.refusals, view.link_retry.next_try_at) == (asked, None)
    assert view.link_retry.needs_person


async def tries(shop: Shop, case_id: UUID) -> list[dict[str, Any]]:  # noqa: F811
    async with shop.sessions() as session:
        return [
            event.event_data
            for event in await session.scalars(
                select(RecoveryAuditEvent)
                .where(
                    RecoveryAuditEvent.recovery_case_id == case_id,
                    RecoveryAuditEvent.event_type == "action.payment_link.deferred",
                )
                .order_by(RecoveryAuditEvent.sequence_number)
            )
        ]


@pytest.mark.asyncio
async def test_the_waits_double_and_the_link_is_made_when_razorpay_answers(shop: Shop) -> None:  # noqa: F811
    case_id, action_id = await planned(shop)
    busy = Busy(shop, 429, 429, 429, 429)
    asked_at = []
    for minute in range(3, 120):
        before = len(busy.asked)
        await run_worker(shop, minute)
        if len(busy.asked) > before:
            asked_at.append(minute)
        if minute == 4:
            async with shop.sessions() as session:
                view = await load_recovery_purchase_view(
                    session, recovery_case_id=case_id, viewed_at=at(4)
                )
            assert view.link_retry is not None
            assert (view.link_retry.next_try_at, view.link_retry.needs_person) == (at(8), False)

    assert asked_at == [3, 8, 18, 38, 78]
    action = await shop.action(action_id)
    assert (action.status, action.execution_attempt_count) == ("succeeded", 5)
    assert (action.rate_limit_count, action.rate_limited_since) == (4, None)
    assert len(shop.links.links) == 1
    assert (await shop.case(case_id)).status != "escalated"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("wait", "next_try"),
    [
        (timedelta(minutes=42), 45),  # Longer than our own wait: Razorpay decides.
        (timedelta(seconds=1), 8),  # Shorter: never faster than our own wait.
        (timedelta(days=2), None),  # Too long to be useful: a person is told at once.
    ],
)
async def test_the_wait_razorpay_asks_for_is_kept(
    shop: Shop,  # noqa: F811
    wait: timedelta,
    next_try: int | None,
) -> None:
    case_id, action_id = await planned(shop)
    busy = Busy(shop, 429)
    busy.retry_after = wait
    await run_worker(shop, 3)

    action, case = await shop.action(action_id), await shop.case(case_id)
    if next_try is None:
        assert (case.status, action.execute_after) == ("escalated", None)
        return
    assert (case.status, action.execute_after) == ("ready", at(next_try))
    assert (await tries(shop, case_id))[0]["next_try_at"] == at(next_try).isoformat()
    with pytest.raises(RecoveryActionNotDueError):
        await shop.send_link(action_id, next_try - 0.5)
    await run_worker(shop, next_try - 0.5)
    assert len(busy.asked) == 1
    await run_worker(shop, next_try)
    assert (await shop.action(action_id)).status == "succeeded"


@pytest.mark.asyncio
async def test_a_busy_provider_uses_up_no_attempt_but_real_failures_still_do(shop: Shop) -> None:  # noqa: F811
    case_id, action_id = await planned(shop)
    Busy(shop, 429, 429, 429, 403)
    await work(shop, 3, 60)
    action = await shop.action(action_id)
    assert (action.execution_attempt_count, action.rate_limit_count) == (4, 3)
    # A clear refusal is not a throttle. It goes to a person and is not repeated.
    assert ((await shop.case(case_id)).status, action.status) == ("escalated", "failed")
    assert (await events_of(shop, case_id))[-1] == "action.payment_link.failed"


@pytest.mark.asyncio
async def test_a_lost_answer_after_a_429_is_looked_up_and_never_made_twice(shop: Shop) -> None:  # noqa: F811
    _, action_id = await planned(shop)
    busy = Busy(shop, 429, 503)
    await work(shop, 3, 9)
    assert (await shop.action(action_id)).status == "needs_check"
    await work(shop, 9, 60)
    # An unclear answer is searched for. It never becomes another "make a link" request.
    assert len(busy.asked) == 2


@pytest.mark.asyncio
async def test_an_old_action_without_attempts_left_reaches_a_person(shop: Shop) -> None:  # noqa: F811
    """Rows from before this change: three throttled tries, all counted as used."""
    case_id, action_id = await planned(shop)
    busy = Busy(shop, 429)
    await run_worker(shop, 3)
    async with shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryAction)
            .where(RecoveryAction.id == action_id)
            .values(execution_attempt_count=3, rate_limit_count=0, rate_limited_since=None)
        )
    await run_worker(shop, 8)
    assert len(busy.asked) == 1
    assert (await shop.case(case_id)).status == "escalated"
    assert (await events_of(shop, case_id))[-1] == "action.payment_link.attempts_exhausted"


# --- Everything is checked again before each try. -------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [429, 403])
async def test_a_payment_after_a_refusal_ends_the_tries_and_closes_the_case(
    shop: Shop,  # noqa: F811
    answer: int,
) -> None:
    case_id, action_id = await planned(shop)
    busy = Busy(shop, then=answer)
    await run_worker(shop, 3)
    await shop.webhook("second", "captured", 5)
    await work(shop, 6, 60)
    assert len(busy.asked) == 1
    disposition = RecoveryCompensationDisposition
    assert [await shop.guard(case_id, minute) for minute in (61, 62, 65)] == [
        *[disposition.DEFERRED] * 2,
        disposition.CANCELLED,
    ]
    assert (await shop.case(case_id)).status == "cancelled"
    assert (await shop.action(action_id)).status == "cancelled"
    assert (busy.asked, shop.links.links) == (busy.asked[:1], {})


@pytest.mark.asyncio
async def test_an_emergency_stop_during_the_wait_blocks_the_next_try(shop: Shop) -> None:  # noqa: F811
    _, action_id = await planned(shop)
    busy = Busy(shop, 429)
    await run_worker(shop, 3)
    await stop(shop, shop.account_id, 5)
    await work(shop, 6, 30)
    assert len(busy.asked) == 1
    assert (await shop.action(action_id)).status == "blocked"


@pytest.mark.asyncio
async def test_an_approval_must_still_match_the_facts_on_the_next_try(shop: Shop) -> None:  # noqa: F811
    case_id, action_id = await waiting_for_approval(shop)
    busy = Busy(shop, 429)
    await approve(shop, action_id, 3)
    await run_worker(shop, 4)
    await shop.webhook("second", "failed", 5)
    await shop.open_case("second", 5)
    await work(shop, 6, 30)
    assert len(busy.asked) == 1
    assert (await approval_of(shop, action_id)).status == "invalidated"
    assert shop.links.links == {}


@pytest.mark.asyncio
async def test_a_worker_that_stops_during_a_later_try_is_looked_up_first(shop: Shop) -> None:  # noqa: F811
    _, action_id = await planned(shop)
    busy = Busy(shop, 429)
    await run_worker(shop, 3)

    async def crash(request: RazorpayPaymentLinkRequest) -> RazorpayPaymentLink:
        await busy._create(request)
        raise KeyboardInterrupt

    shop.links.create_payment_link = crash  # type: ignore[method-assign]
    with pytest.raises(KeyboardInterrupt):
        await run_worker(shop, 8)
    shop.links.create_payment_link = busy.create  # type: ignore[method-assign]
    await work(shop, 9, 20)
    assert (await shop.action(action_id)).status == "succeeded"
    assert (len(shop.links.links), len(busy.asked)) == (1, 1)


@pytest.mark.asyncio
async def test_the_worker_does_not_even_pick_the_action_up_before_its_time(shop: Shop) -> None:  # noqa: F811
    _, action_id = await planned(shop)
    Busy(shop, 429)
    await run_worker(shop, 3)
    async with shop.sessions() as session:

        async def due(minute: float) -> tuple[UUID, ...]:
            return await discover_executable_recovery_action_ids(
                session,
                reference_time=at(minute),
                batch_size=100,
                claim_timeout=timedelta(minutes=2),
                maximum_attempts=3,
            )

        assert action_id not in await due(7)
        assert action_id in await due(8)
