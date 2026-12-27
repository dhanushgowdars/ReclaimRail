"""The comparison itself: same purchases in each way, honest counting, reproducible."""

from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest

from app.evaluation.guard.__main__ import run
from app.evaluation.guard.run import Way, tell
from app.evaluation.guard.world import STEPS, InventedPurchase, Place, invent

# Seed 0 is for tests. The declared run uses the seeds 1 to 10.
BASE = invent(0, 1)


def purchase(**changes: Any) -> InventedPurchase:
    """Nobody pays, stops, promises or fails, until the test says so."""
    quiet: dict[str, Any] = {
        "may_be_contacted": True,
        "pays_alone_at": None,
        "place": Place.KNOWN_ORDER,
        "notice_after": timedelta(0),
        "pending_for": timedelta(0),
        "stops_at": None,
        "disputes_at": None,
        "promise": None,
        "checks_fail": None,
        "pays_after_message": (None,) * STEPS,
        "stops_after_message": (None,) * STEPS,
        "says_paid_after": None,
        "charge_works": (True,) * STEPS,
        "acts_after": (timedelta(seconds=10),) * 200,
        "guard_is_down": (False,) * 200,
        "words_are_missed": False,
    }
    return replace(BASE, **{**quiet, **changes})


@pytest.mark.asyncio
async def test_a_payment_on_the_known_order_ends_the_guarded_work_only() -> None:
    paid = purchase(pays_alone_at=BASE.failed_at + timedelta(minutes=5))
    naive, guarded = await tell(paid, Way.NAIVE), await tell(paid, Way.GUARDED)
    assert naive.counts["messages_after_payment"] == 4
    assert naive.counts["paid_twice"] == 2
    on_order = await tell(paid, Way.NAIVE_ON_THE_ORDER)
    assert on_order.counts["charges_refused_by_the_paid_order"] == 2
    assert on_order.counts["paid_twice"] == 0
    assert (guarded.messages, guarded.charges) == (0, 0)


@pytest.mark.asyncio
async def test_a_payment_that_nobody_told_us_about_is_counted_against_the_guard() -> None:
    cash = purchase(pays_alone_at=BASE.failed_at + timedelta(minutes=5), place=Place.OUTSIDE)
    guarded = await tell(cash, Way.GUARDED)
    assert guarded.counts["messages_after_payment"] > 0
    assert guarded.counts["paid_twice"] > 0
    assert guarded.counts["messages_after_known_payment"] == 0


@pytest.mark.asyncio
async def test_a_stop_that_the_product_did_not_understand_is_counted_against_the_guard() -> None:
    stop = purchase(stops_at=BASE.failed_at + timedelta(minutes=5), charge_works=(False,) * STEPS)
    assert (await tell(stop, Way.GUARDED)).messages == 0
    missed = await tell(replace(stop, words_are_missed=True), Way.GUARDED)
    assert missed.counts["messages_after_stop_or_dispute"] > 0


@pytest.mark.asyncio
async def test_an_answer_that_ran_out_is_not_used() -> None:
    slow = purchase(acts_after=(timedelta(minutes=5), *(timedelta(seconds=10),) * 199))
    guarded = await tell(slow, Way.GUARDED)
    assert guarded.counts["allows_that_ran_out"] == 1


@pytest.mark.asyncio
async def test_a_second_run_gives_the_same_numbers() -> None:
    first = await run((0,), 40)
    assert first == await run((0,), 40)
    assert {way.value for way in Way} == set(first["total"])
