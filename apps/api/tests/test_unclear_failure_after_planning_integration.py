"""An unclear payment failure that comes after the plan still needs a person (invariant 30).

A step that asks for money was planned after a clear failure, so nobody was asked. Then a second
payment of the same purchase fails and nobody knows whether money moved. If the step is tried only
after the 24 hours, the wait is over, and the need for a person must not be forgotten with it.

The real planner and the real worker against PostgreSQL. Razorpay and the shop are stand-ins in
memory. What is asserted is what a customer and a person would see, not how a correction does it.
"""

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, cast
from uuid import UUID

import pytest
from sqlalchemy import select, update

from app.db.models.original_order import ResumeSession
from app.db.models.recovery import RecoveryAction, RecoveryApproval, RecoveryCase
from app.domain.recovery import MONEY_REQUEST_ACTIONS
from app.integrations.razorpay.payment_links import RazorpayPaymentLinkProviderError
from app.services.failed_payment_recovery_batch import run_failed_payment_recovery_batch
from app.services.recovery_action_batch import run_recovery_action_batch
from app.services.recovery_approval_service import (
    RecoveryApprovalDecision,
    decide_recovery_approval,
)
from app.services.recovery_compensation_service import RecoveryCompensationDisposition
from tests.test_original_order_recovery_integration import World
from tests.test_original_order_recovery_integration import world as world
from tests.test_purchase_recovery_integration import KEY, Shop, at
from tests.test_purchase_recovery_integration import shop as shop
from tests.test_safe_core_integration import UNCERTAIN, WEAK_EVIDENCE, decide

pytestmark = pytest.mark.asyncio

LINK, ORIGINAL_ORDER = "a separate link", "the original order"
UNCLEAR: dict[str, Mapping[str, object]] = {
    "timeout": UNCERTAIN,
    **cast(dict[str, Mapping[str, object]], WEAK_EVIDENCE),
}
CLEAR = {"error_code": "BAD_REQUEST_ERROR", "error_reason": "insufficient_funds"}
DAY = 24 * 60
NO_LIMIT_REACHED, EVERY_AMOUNT_IS_LARGE = 1_000_000, 1


@dataclass
class Recovery:
    """One purchase with its planner, its worker and the person."""

    world: World
    route: str

    @property
    def shop(self) -> Shop:
        return self.world.shop

    async def planner(
        self, minute: float, *, limit: int = NO_LIMIT_REACHED, window: timedelta = timedelta(days=1)
    ) -> bool:
        """One round of the real planner. True: it planned this purchase."""
        async with self.shop.sessions.begin() as session:
            # PostgreSQL stamps changes with the real clock, months after these payments. The
            # planner leaves out what was changed "just now", so it would never look here.
            await session.execute(
                update(RecoveryCase)
                .where(RecoveryCase.id.in_(await self._cases()))
                .values(updated_at=at(minute - 2))
            )
        result = await run_failed_payment_recovery_batch(
            self.shop.sessions,
            reference_time=at(minute),
            approval_threshold_minor=limit,
            approval_window=window,
            contact_key=KEY,
            original_order=self.world.rules if self.route == ORIGINAL_ORDER else None,
            only_orders_of=self.shop.account_id,
        )
        assert result.failed_ids == ()
        return bool(result.planned_case_ids)

    async def worker(self, minute: float) -> None:
        """One round of the real worker that makes links and addresses."""
        await run_recovery_action_batch(
            self.shop.sessions,
            provider=self.shop.links.provider,
            reference_time=at(minute),
            original_order=self.world.rules if self.route == ORIGINAL_ORDER else None,
        )

    async def _cases(self) -> list[UUID]:
        attempt = await self.shop.attempt("a")
        async with self.shop.sessions() as session:
            return list(
                await session.scalars(
                    select(RecoveryCase.id).where(RecoveryCase.purchase_id == attempt.purchase_id)
                )
            )

    async def case_id(self) -> UUID:
        (case_id,) = await self._cases()
        return case_id

    async def steps(self) -> list[RecoveryAction]:
        """Every step that asks for money, the oldest first."""
        async with self.shop.sessions() as session:
            return list(
                await session.scalars(
                    select(RecoveryAction)
                    .where(
                        RecoveryAction.recovery_case_id == await self.case_id(),
                        RecoveryAction.action_type.in_(
                            [item.value for item in MONEY_REQUEST_ACTIONS]
                        ),
                    )
                    .order_by(RecoveryAction.created_at, RecoveryAction.id)
                )
            )

    async def approvals(self) -> list[RecoveryApproval]:
        async with self.shop.sessions() as session:
            return list(
                await session.scalars(
                    select(RecoveryApproval)
                    .where(RecoveryApproval.recovery_case_id == await self.case_id())
                    .order_by(RecoveryApproval.requested_at)
                )
            )

    async def ways_to_pay(self) -> int:
        """Links at Razorpay and addresses on the original order. Each can take money."""
        return len(self.shop.links.links) + len(await self.world.rows(ResumeSession))

    async def question(self) -> RecoveryApproval:
        """The one question that waits for a person, and it names the unclear failure."""
        (waiting,) = [item for item in await self.approvals() if item.status == "pending"]
        reasons = waiting.request_context["reason_codes"]
        assert isinstance(reasons, list) and "uncertain_failure" in reasons
        return waiting

    async def answer(self, decision: RecoveryApprovalDecision, minute: float) -> None:
        (waiting,) = [item for item in await self.approvals() if item.status == "pending"]
        async with self.shop.sessions.begin() as session:
            await decide_recovery_approval(
                session,
                approval_id=waiting.id,
                decision=decision,
                reviewer_id="reviewer-1",
                reason="Looked at both payments",
                expected_version=waiting.version,
                decided_at=at(minute),
            )

    async def plan_without_a_person(self) -> None:
        assert await self.planner(2)
        (step,) = await self.steps()
        expected = "create_payment_link" if self.route == LINK else "resume_original_order"
        assert (step.action_type, step.status) == (expected, "allowed")
        assert await self.approvals() == []

    async def fails_again(self, name: str, minute: float, extra: Mapping[str, object]) -> None:
        await self.shop.webhook(name, "failed", minute, extra=dict(extra))
        first, second = await self.shop.attempt("a"), await self.shop.attempt(name)
        assert (second.current_state, second.purchase_id) == ("failed", first.purchase_id)

    async def only_the_planner_runs(self, *minutes: float) -> None:
        for minute in minutes:
            await self.planner(minute)

    async def nothing_may_leave_before_a_person_answers(self, minute: float) -> None:
        """The planner and the worker go on as always. A person is asked, and all wait for it."""
        await self.planner(minute)
        await self.worker(minute + 1)
        await self.question()
        assert await self.ways_to_pay() == 0


@pytest.fixture(params=[LINK, ORIGINAL_ORDER])
def recovery(world: World, request: pytest.FixtureRequest) -> Recovery:
    return Recovery(world, request.param)


@pytest.fixture
def by_link(world: World) -> Recovery:
    return Recovery(world, LINK)


# --- The first try comes after the 24 hours. -----------------------------------------------------


@pytest.mark.parametrize("extra", UNCLEAR.values(), ids=UNCLEAR)
async def test_a_first_try_after_the_wait_still_asks_a_person(
    recovery: Recovery, extra: Mapping[str, object]
) -> None:
    await recovery.plan_without_a_person()
    await recovery.fails_again("b", 2.5, extra)
    await recovery.only_the_planner_runs(10, 70, 370, DAY - 30, DAY + 5)

    await recovery.worker(DAY + 10)

    assert await recovery.ways_to_pay() == 0
    await recovery.nothing_may_leave_before_a_person_answers(DAY + 15)


@pytest.mark.parametrize("first_try", [5, DAY + 10], ids=["during the wait", "after the wait"])
@pytest.mark.parametrize("decision", [*RecoveryApprovalDecision])
async def test_only_the_answer_of_a_person_decides(
    recovery: Recovery, first_try: float, decision: RecoveryApprovalDecision
) -> None:
    await recovery.plan_without_a_person()
    await recovery.fails_again("b", 2.5, UNCERTAIN)
    await recovery.worker(first_try)
    if first_try < DAY:
        (step,) = await recovery.steps()
        assert (step.status, step.policy_guardrails) == ("blocked", ["uncertain_failure_hold"])
        await recovery.only_the_planner_runs(20, 70, 370)
        await recovery.worker(DAY - 5)
        assert await recovery.approvals() == []
    assert await recovery.ways_to_pay() == 0
    await recovery.nothing_may_leave_before_a_person_answers(DAY + 15)

    await recovery.answer(decision, DAY + 20)
    for minute in (DAY + 21, DAY + 30):
        await recovery.worker(minute)
        await recovery.planner(minute + 1)

    approved = decision is RecoveryApprovalDecision.APPROVE
    assert await recovery.ways_to_pay() == int(approved)
    assert [item.status for item in await recovery.approvals()] == [
        "approved" if approved else "rejected"
    ]


async def test_clear_failures_need_nobody_however_late_the_first_try(recovery: Recovery) -> None:
    """The correction must not ask about failures that are over."""
    await recovery.plan_without_a_person()
    await recovery.fails_again("b", 2.5, CLEAR)
    await recovery.only_the_planner_runs(10, 370, DAY + 5)

    await recovery.worker(DAY + 10)

    assert await recovery.ways_to_pay() == 1
    assert await recovery.approvals() == []
    assert [step.status for step in await recovery.steps()] == ["succeeded"]


# --- An answer given before the failure. ---------------------------------------------------------


async def test_a_yes_from_before_the_unclear_failure_is_not_used(recovery: Recovery) -> None:
    # Valid for three days, so that only the new failure can end it.
    rules: dict[str, Any] = {"limit": EVERY_AMOUNT_IS_LARGE, "window": timedelta(days=3)}
    assert await recovery.planner(2, **rules)
    await recovery.answer(RecoveryApprovalDecision.APPROVE, 3)
    await recovery.fails_again("b", 4, UNCERTAIN)

    await recovery.worker(DAY + 10)

    assert await recovery.ways_to_pay() == 0
    (old,) = await recovery.approvals()
    assert (old.status, old.invalidation_reason) == ("invalidated", "facts_changed")
    assert await recovery.planner(DAY + 15, **rules)
    await recovery.worker(DAY + 16)
    assert (await recovery.question()).id != old.id
    assert await recovery.ways_to_pay() == 0


async def test_a_yes_to_one_unclear_failure_does_not_cover_the_next(by_link: Recovery) -> None:
    await by_link.plan_without_a_person()
    await by_link.fails_again("b", 2.5, UNCERTAIN)
    await by_link.worker(5)
    assert await by_link.planner(DAY + 5, window=timedelta(days=3))
    await by_link.question()
    await by_link.answer(RecoveryApprovalDecision.APPROVE, DAY + 6)
    await by_link.fails_again("c", DAY + 7, UNCERTAIN)

    await by_link.worker(2 * DAY + 20)

    assert await by_link.ways_to_pay() == 0
    (old,) = await by_link.approvals()
    assert (old.status, old.invalidation_reason) == ("invalidated", "facts_changed")
    await by_link.nothing_may_leave_before_a_person_answers(2 * DAY + 25)


# --- Two workers at once. ------------------------------------------------------------------------


async def both_at_the_same_step(recovery: Recovery, round_: Callable[[], Awaitable[None]]) -> None:
    """Both workers have found the step before either of them may begin with it."""
    (step,) = await recovery.steps()
    async with recovery.shop.sessions.begin() as session:
        await session.get_one(RecoveryAction, step.id, with_for_update=True)
        workers = [asyncio.ensure_future(round_()) for _ in range(2)]
        await asyncio.sleep(0.5)
        assert not any(worker.done() for worker in workers)
    await asyncio.wait_for(asyncio.gather(*workers), timeout=10)


async def test_two_workers_after_the_wait_ask_one_question(recovery: Recovery) -> None:
    await recovery.plan_without_a_person()
    await recovery.fails_again("b", 2.5, UNCERTAIN)

    await both_at_the_same_step(recovery, lambda: recovery.worker(DAY + 10))

    assert await recovery.ways_to_pay() == 0
    await recovery.nothing_may_leave_before_a_person_answers(DAY + 15)


async def test_two_workers_after_clear_failures_make_one_way_to_pay(recovery: Recovery) -> None:
    await recovery.plan_without_a_person()
    await recovery.fails_again("b", 2.5, CLEAR)

    await both_at_the_same_step(recovery, lambda: recovery.worker(DAY + 10))

    assert await recovery.ways_to_pay() == 1
    assert recovery.shop.links.calls.count("create") == int(recovery.route == LINK)
    assert await recovery.approvals() == []


# --- Razorpay was asked before the unclear failure. ----------------------------------------------


async def test_a_link_behind_a_lost_answer_is_still_found_and_withdrawn(by_link: Recovery) -> None:
    """A step that may have reached Razorpay must not be ended without looking for its link."""
    shop = by_link.shop
    await by_link.plan_without_a_person()
    shop.links.lose_next_create_answer = True
    await by_link.worker(3)
    await by_link.fails_again("b", 3.5, UNCERTAIN)
    await by_link.only_the_planner_runs(10, 370, DAY + 5)

    await by_link.worker(DAY + 10)

    assert "find" in shop.links.calls
    assert shop.links.calls.count("create") == 1
    # The unclear payment arrives after all. Nobody may pay a second time.
    await shop.webhook("b", "captured", DAY + 20)
    guarded = await shop.guard(await by_link.case_id(), DAY + 21)
    assert guarded is RecoveryCompensationDisposition.CANCELLED
    assert [link["status"] for link in shop.links.links.values()] == ["cancelled"]
    assert shop.links.calls.count("create") == 1


@pytest.mark.parametrize("hidden", [False, True], ids=["no link exists", "a hidden link exists"])
async def test_no_link_found_is_no_permission_for_another_one(
    by_link: Recovery, hidden: bool
) -> None:
    """Nothing stands still here. A person only says, a day later, that they see no link."""
    shop = by_link.shop
    await by_link.plan_without_a_person()
    shop.links.lose_next_create_answer, shop.links.lose_next_create_request = hidden, not hidden
    shop.links.search_is_blind = True
    await by_link.worker(3)
    await by_link.fails_again("b", 3.5, UNCERTAIN)
    for minute in (4, 10, 30, 90):
        await by_link.worker(minute)
        await by_link.planner(minute + 1)
    (step,) = await by_link.steps()
    assert (step.status, shop.links.calls) == ("needs_check", ["create", "find", "find", "find"])
    await decide(shop, step.id, "confirm_no_link", DAY + 20)

    await by_link.worker(DAY + 21)

    assert shop.links.calls.count("create") == 1
    await by_link.planner(DAY + 25)
    await by_link.worker(DAY + 26)
    await by_link.question()
    assert shop.links.calls.count("create") == 1
    # After a yes the old reference is used again, so Razorpay itself refuses a second link.
    await by_link.answer(RecoveryApprovalDecision.APPROVE, DAY + 30)
    await by_link.worker(DAY + 31)
    assert shop.links.calls.count("create") == 2
    assert len(shop.links.links) == 1


async def test_a_second_try_after_a_busy_provider_asks_a_person_too(
    by_link: Recovery, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Razorpay refused the first request, so no link exists. The next try is a first one again."""
    shop = by_link.shop
    refused: list[object] = []

    async def busy(request: object) -> None:
        refused.append(request)
        raise RazorpayPaymentLinkProviderError("busy", retryable=True, status_code=429)

    await by_link.plan_without_a_person()
    with monkeypatch.context() as patch:
        patch.setattr(shop.links, "create_payment_link", busy)
        await by_link.worker(3)
    (step,) = await by_link.steps()
    assert (len(refused), step.status) == (1, "failed")
    await by_link.fails_again("b", 3.5, UNCERTAIN)
    await by_link.only_the_planner_runs(10, 370, DAY + 5)

    await by_link.worker(DAY + 10)

    assert await by_link.ways_to_pay() == 0
    await by_link.nothing_may_leave_before_a_person_answers(DAY + 15)
