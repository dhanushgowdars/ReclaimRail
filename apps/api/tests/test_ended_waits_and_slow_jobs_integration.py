"""A person who ends a wait while the plan is made, and what the slow jobs did (T-110, T-111)."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest

from app.services import recovery_agent_service
from app.services.promise_runtime import look_after_promises, look_at_the_case_now
from app.services.recovery_agent_service import execute_recovery_agent
from app.services.recovery_plan_service import plan_and_persist_recovery_case
from tests.test_collect_guard_integration import ready
from tests.test_order_registration_integration import orders
from tests.test_purchase_recovery_integration import at, shop
from tests.test_shop_runtime_integration import Runtime, promises, runtime, say_now

__all__ = ["orders", "runtime", "shop"]


async def one_named_day(runtime: Runtime) -> tuple[UUID, datetime]:
    case_id = await ready(runtime.shop)
    await say_now(runtime.shop, "I will pay tomorrow")
    now = datetime.now(UTC)
    await look_after_promises(runtime.shop.sessions, settings=runtime.settings, clock=lambda: now)
    return case_id, now


async def refuse(runtime: Runtime) -> None:
    (promise,) = await promises(runtime.shop)
    answer = await runtime.act(
        f"/recovery/promises/{promise.promise_id}/decision",
        account_id=runtime.shop.account_id,
        expected_version=promise.version,
        day=None,
        operator_id="asha",
    )
    assert answer.json()["state"] == "refused", answer.text


async def plan(runtime: Runtime, case_id: UUID, now: datetime) -> str:
    done = await execute_recovery_agent(
        runtime.shop.sessions,
        recovery_case_id=case_id,
        available_channels=(),
        alternate_payment_methods=(),
        planned_at=now,
        provider=None,
    )
    return done.persisted_plan.plan.decision.value


@pytest.mark.asyncio
@pytest.mark.parametrize("ended", [True, False])
async def test_a_wait_that_a_person_ends_while_the_plan_is_made_does_not_go_on(
    runtime: Runtime, monkeypatch: pytest.MonkeyPatch, ended: bool
) -> None:
    case_id, now = await one_named_day(runtime)
    real = recovery_agent_service.plan_with_gemini_fallback

    async def slow(*said: Any, **more: Any) -> Any:
        made = await real(*said, **more)
        if ended:
            await refuse(runtime)
        return made

    monkeypatch.setattr(recovery_agent_service, "plan_with_gemini_fallback", slow)
    assert await plan(runtime, case_id, now) == "wait"
    looks = (await runtime.shop.case(case_id)).next_action_at
    assert looks == (now if ended else now + timedelta(hours=1))
    if ended:
        # One more plan, from the facts of now. It does not wait for the day, and does not repeat.
        monkeypatch.undo()
        later = datetime.now(UTC)
        await plan(runtime, case_id, later)
        assert (await runtime.shop.case(case_id)).next_action_at != later or (
            await runtime.shop.case(case_id)
        ).status == "ready"


@pytest.mark.asyncio
async def test_the_look_waits_for_a_plan_that_is_being_stored(runtime: Runtime) -> None:
    case_id, now = await one_named_day(runtime)
    purchase_id = (await runtime.shop.case(case_id)).purchase_id
    assert purchase_id is not None
    async with runtime.shop.sessions.begin() as session:
        await plan_and_persist_recovery_case(
            session,
            recovery_case_id=case_id,
            available_channels=(),
            alternate_payment_methods=(),
            planned_at=now,
        )
        await session.flush()
        # The person answers before this plan is stored, and nobody else can see it yet.
        look = asyncio.create_task(
            look_at_the_case_now(runtime.shop.sessions, purchase_id=purchase_id, now=now)
        )
        await asyncio.sleep(0.5)
        assert not look.done()
    await look
    assert (await runtime.shop.case(case_id)).next_action_at == now


@pytest.mark.asyncio
async def test_what_the_slow_jobs_did_stays_until_they_run_again(
    runtime: Runtime, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_: Any, **__: Any) -> None:
        raise RuntimeError("customer 9999 is broken")

    jobs = runtime.jobs(lambda: at(3))
    jobs.slow_pause = 60
    with monkeypatch.context() as patched:
        patched.setattr("app.services.shop_side_jobs.look_for_abandoned_checkouts", broken)
        first = await jobs.run()
    second = await jobs.run()
    for counts in (first, second):
        assert counts["abandoned_failed"] == 1 and "exception_steps" in counts
    jobs.slow_pause, jobs._slow_due_at = 0, 0.0
    healed = await jobs.run()
    assert "abandoned_failed" not in healed and "abandoned_noticed" in healed
