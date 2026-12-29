"""An operator who shortens the look at a waiting case gets it, also while nothing changes.

The real batches against PostgreSQL. Razorpay is a stand-in in memory.
"""

from datetime import timedelta
from uuid import UUID

import pytest
from sqlalchemy import select, update

from app.db.models.recovery import RecoveryAction, RecoveryCase
from app.db.models.recovery_decision import RecoveryDecisionRecord
from app.domain.recovery.planner import RecoveryPlannerPolicy
from app.services.failed_payment_recovery_batch import run_failed_payment_recovery_batch
from app.services.recovery_stop_service import release_recovery_stop
from tests.test_disputes_reach_a_person_integration import (
    UNSURE,
    case_id_of,
    plans_of,
    purchases_of,
    stop,
)
from tests.test_outage_resumption_integration import BAD, Outages, rail
from tests.test_payment_check_schedule_integration import Orders, check, control, listed
from tests.test_purchase_recovery_integration import KEY, Shop, at, mark_orders_checked, shop

__all__ = ["rail", "shop"]


async def round_at(shop: Shop, minute: float, every: float | None) -> None:
    """One round of the planner with this setting in minutes. None is the default."""
    await mark_orders_checked(shop)
    async with shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryCase)
            .where(RecoveryCase.purchase_id.in_(purchases_of(shop)))
            .values(updated_at=at(minute - 2))
        )
    policy = (
        {"planner_policy": RecoveryPlannerPolicy(incident_recheck_delay=timedelta(minutes=every))}
        if every is not None
        else {}
    )
    result = await run_failed_payment_recovery_batch(
        shop.sessions, reference_time=at(minute), batch_size=100, contact_key=KEY, **policy
    )
    assert result.failed_ids == ()


async def next_look(shop: Shop, case_id: UUID) -> float:
    """In minutes. The case, its wait and the explanation of the decision name the same moment."""
    case = await shop.case(case_id)
    assert case.status == "waiting" and case.next_action_at is not None
    async with shop.sessions() as session:
        wait = await session.scalar(
            select(RecoveryAction.execute_after).where(
                RecoveryAction.recovery_case_id == case_id,
                RecoveryAction.action_type == "wait",
                RecoveryAction.status == "scheduled",
            )
        )
        explained = await session.scalar(
            select(RecoveryDecisionRecord.reconsider_at).where(
                RecoveryDecisionRecord.recovery_case_id == case_id,
                RecoveryDecisionRecord.ended_at.is_(None),
            )
        )
    assert wait == explained == case.next_action_at
    return (case.next_action_at - at(0)).total_seconds() / 60


async def held_by_an_outage(rail: Outages, every: float | None) -> UUID:
    shop = rail.shop
    await shop.webhook("a", "failed", 0, extra={"method": rail.method})
    await shop.allow_contact()
    await rail.see(0, BAD)
    await round_at(shop, 7, every)
    return await case_id_of(shop)


@pytest.mark.asyncio
async def test_an_outage_that_goes_on_is_looked_at_as_often_as_the_setting_says(
    rail: Outages,
) -> None:
    case_id = await held_by_an_outage(rail, 1)
    plans = await plans_of(rail.shop, case_id)
    for minute in (8, 9, 10):
        await round_at(rail.shop, minute, 1)
        assert await next_look(rail.shop, case_id) == minute + 1
    assert await plans_of(rail.shop, case_id) == plans  # Still nothing is planned again.


@pytest.mark.asyncio
async def test_the_end_of_an_outage_is_noticed_at_the_next_look_although_the_pause_was_kept(
    rail: Outages,
) -> None:
    """It used to sleep for 15 minutes from the first look that changed nothing."""
    case_id = await held_by_an_outage(rail, 1)
    await rail.see(1, BAD)
    await round_at(rail.shop, 12, 1)
    await rail.see(2, (100, 3))
    await rail.see(3, (100, 3))
    assert not await rail.paused(case_id, 22)
    await round_at(rail.shop, 22, 1)
    assert (await rail.shop.case(case_id)).status == "ready"


@pytest.mark.asyncio
@pytest.mark.parametrize(("every", "then"), [(None, 15), (15, 15), (60, 15), (5, 5)])
async def test_a_stop_is_looked_at_never_later_than_before(
    shop: Shop, every: float | None, then: float
) -> None:
    """Without a setting it stays 15 minutes. A longer setting makes no kept hold longer."""
    await shop.webhook("a", "failed", 0)
    await shop.allow_contact()
    stop_id = await stop(shop, 1)
    await round_at(shop, 2, every)
    case_id = await case_id_of(shop)
    first = 2 + (every or 15)
    assert (await shop.case(case_id)).next_action_at == at(first)
    await round_at(shop, first, every)
    assert await next_look(shop, case_id) == first + then

    async with shop.sessions.begin() as session:
        await release_recovery_stop(
            session, stop_id=stop_id, reason="over", released_by="asha", released_at=at(first + 1)
        )
    await round_at(shop, first + then, every)
    assert (await shop.case(case_id)).status == "ready"


@pytest.mark.asyncio
@pytest.mark.parametrize("every", [None, 1])
async def test_a_hold_with_a_known_end_keeps_its_own_times(shop: Shop, every: float | None) -> None:
    """The unclear payment has its own times for a look. The setting is not about them."""
    await shop.webhook("a", "failed", 0, extra=UNSURE)
    await shop.allow_contact()
    await round_at(shop, 2, every)
    case_id = await case_id_of(shop)
    looks = []
    for _ in range(3):
        looks.append(await next_look(shop, case_id))
        await round_at(shop, looks[-1], every)
    assert looks == [10, 60, 360]


@pytest.mark.asyncio
async def test_more_looks_do_not_ask_razorpay_more_often(shop: Shop) -> None:
    """Razorpay is asked early at a look at most every 15 minutes, as before the setting counted."""
    await shop.webhook("a", "failed", 0)
    await shop.allow_contact()
    await stop(shop, 1)
    await round_at(shop, 2, 1)
    orders, late = Orders(payments=(listed(shop),)), 8 * 24 * 60
    await check(shop, orders, late)
    # The first answer is new evidence, so the case is planned again, and a plan asks once more.
    await round_at(shop, late + 1, 1)
    await check(shop, orders, late + 2)
    # After a week the next question is three hours away, so only a look can bring it forward.
    assert (await control(shop)).next_retry_at == at(late + 182)
    case_id = await case_id_of(shop)
    plans, asked = await plans_of(shop, case_id), []
    for minute in range(3, 50):
        await round_at(shop, late + minute, 1)
        assert await next_look(shop, case_id) == late + minute + 1
        before = len(orders.reads)
        await check(shop, orders, late + minute)
        asked += [minute] * (len(orders.reads) - before)
    assert asked == [17, 32, 47]
    assert await plans_of(shop, case_id) == plans
