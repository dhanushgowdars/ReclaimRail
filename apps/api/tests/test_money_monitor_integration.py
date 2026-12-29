"""A money difference is told to a person and pauses nobody. An impossible state still pauses.

Real services against PostgreSQL with a simulated Razorpay. The three stories B1 to B3 come from an
independent review: with the first form of this monitor each of them paused recovery (``DEC-257``).
"""

import inspect
import logging
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from app.db.models.recovery_stop import RecoveryStop
from app.reconciliation import PurchaseCheck, Verdict, check_page, read_only
from app.services import money_difference_monitor
from app.services.money_difference_monitor import MoneyRound, report_money_differences
from app.services.payment_truth_reconciliation import project_provider_payment
from app.services.payment_webhook_processor import PaymentWebhookDisposition
from app.services.recovery_invariant_monitor import (
    find_invariant_violations,
    monitor_recovery_invariants,
)
from app.services.recovery_stop_service import release_recovery_stop
from tests.money_check import codes, money_of
from tests.test_original_order_recovery_integration import World, world
from tests.test_purchase_recovery_integration import Shop, at, shop
from tests.test_reconciliation_integration import (
    FAULTS,
    LATER,
    LEDGER_FAULTS,
    PAYMENT,
    PURCHASE,
    beside_another_purchase,
    change,
    fingerprint,
    forget,
    on_the_link,
)
from tests.test_refund_finality_integration import (
    answer_of,
    link_order,
    one_round,
    process,
    recovered_and_told,
    store_refund,
)
from tests.test_safe_core_integration import (
    Disposition,
    approve,
    outcome_of_sending,
    second_order,
    two_separate_recoveries,
    waiting_for_approval,
)

__all__ = ["shop", "world"]


@pytest_asyncio.fixture
async def other(shop: Shop) -> AsyncIterator[Shop]:
    """A second shop in the same database."""
    suffix = uuid4().hex
    found = Shop(shop.sessions, f"acc_other_{suffix}", f"order_{suffix}")
    try:
        yield found
    finally:
        await found.cleanup()


@pytest_asyncio.fixture(autouse=True)
async def stops_before(shop: Shop) -> AsyncIterator[set[UUID]]:
    """Other tests may have left stops. What these tests add, also for every shop, goes again."""
    before = {stop.id for stop in await stops(shop)}
    yield before
    async with shop.sessions.begin() as session:
        await session.execute(delete(RecoveryStop).where(RecoveryStop.id.not_in(before)))


async def stops(shop: Shop, before: set[UUID] | None = None) -> list[RecoveryStop]:
    """The stops of every shop, and those for all shops."""
    async with shop.sessions() as session:
        found = await session.scalars(select(RecoveryStop).order_by(RecoveryStop.activated_at))
        return [stop for stop in found if stop.id not in (before or set())]


@dataclass
class Look:
    different: list[PurchaseCheck]
    metrics: dict[str, int]


async def whole_round(
    shop: Shop, minute: float = LATER, money: MoneyRound | None = None, **only: Any
) -> Look:
    """What the worker does every 30 seconds, until every purchase had its turn.

    Other tests may have left purchases in the database, so only those of this test are returned.
    """
    money, found = money or MoneyRound(), []
    mine = {shop.account_id, *only.get("also", ())}
    for _ in range(1_000):
        await monitor_recovery_invariants(shop.sessions, checked_at=at(minute))
        for check in await report_money_differences(
            shop.sessions, checked_at=at(minute), money=money
        ):
            if check.account_id in mine or check.purchase_id in only.get("ids", ()):
                found.append(check)
        if money.after is None:
            return Look(found, money.metrics())
    raise AssertionError("the round never ends")


async def release(shop: Shop, stop: RecoveryStop, when: datetime) -> None:
    async with shop.sessions.begin() as session:
        await release_recovery_stop(
            session, stop_id=stop.id, reason="Looked", released_by="person", released_at=when
        )


def told(caplog: pytest.LogCaptureFixture, purchase_id: UUID) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == "reclaimrail.money-monitor"
        and record.levelno == logging.ERROR
        and str(purchase_id) in record.getMessage()
    ]


# --- A difference is told. It pauses nobody. ----------------------------------------------------


@pytest.mark.asyncio
async def test_a_difference_is_told_and_pauses_and_corrects_nothing(
    shop: Shop,
    stops_before: set[UUID],
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await beside_another_purchase(shop)
    monkeypatch.setattr(money_difference_monitor, "PURCHASES_AT_ONCE", 1)
    before = await whole_round(shop)
    assert before.different == []

    await change(shop, *LEDGER_FAULTS[0].statements)
    stored, purchase = await fingerprint(shop), await shop.purchase()
    look = await whole_round(shop)
    assert codes(look.different) == {"credit_amount_differs"}
    assert look.metrics["money_differences"] == before.metrics["money_differences"] + 1
    (line,) = told(caplog, purchase.id)
    for word in ("credit_amount_differs", shop.account_id, "nothing was paused", "evt_"):
        assert word in line
    assert await stops(shop, stops_before) == []
    assert await fingerprint(shop) == stored, "the ledger is as wrong as before"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fault", [fault for fault in FAULTS if fault.story], ids=lambda fault: fault.name
)
async def test_no_kind_of_difference_pauses_recovery_by_itself(
    shop: Shop, stops_before: set[UUID], fault: Any
) -> None:
    await fault.story(shop)
    await change(shop, *fault.statements, new_case=str(uuid4()))
    money = MoneyRound()
    while True:
        # Only the new comparison: one of these faults is an impossible state too.
        await report_money_differences(shop.sessions, checked_at=at(LATER), money=money)
        if money.after is None:
            break
    assert money.metrics()["money_differences"] >= 1
    assert fault.code in codes(await money_of(shop, LATER))
    assert await stops(shop, stops_before) == []


@pytest.mark.asyncio
async def test_shops_with_and_without_a_difference_go_on_recovering(
    shop: Shop, other: Shop, stops_before: set[UUID]
) -> None:
    await on_the_link(shop)
    await change(shop, *LEDGER_FAULTS[0].statements)
    look = await whole_round(shop, also=[other.account_id])
    assert {check.account_id for check in look.different} == {shop.account_id}
    assert await stops(shop, stops_before) == []
    # The shop with the difference gets a link for its next purchase, and so does the other shop.
    for one, order_id in ((shop, second_order(shop)), (other, None)):
        await one.webhook("next", "failed", 20, order_id=order_id)
        opened = await one.open_case("next", 21)
        assert opened.recovery_case is not None
        action_id = await one.plan(opened.recovery_case.id)
        assert await outcome_of_sending(one, action_id, 23) is Disposition.SUCCEEDED


@pytest.mark.asyncio
async def test_a_match_and_missing_evidence_are_counted_and_pause_nobody(
    shop: Shop, other: Shop, stops_before: set[UUID], caplog: pytest.LogCaptureFixture
) -> None:
    before = (await whole_round(shop)).metrics
    await on_the_link(shop)
    await on_the_link(other)
    await forget(other, "link")
    look = await whole_round(shop, also=[other.account_id])
    assert look.different == []
    for name, more in (("matches", 1), ("differences", 0), ("cannot_be_checked", 1)):
        assert look.metrics[f"money_{name}"] == before[f"money_{name}"] + more, name
    for one in (shop, other):
        assert told(caplog, (await one.purchase()).id) == []
    assert await stops(shop, stops_before) == []


# --- The three stories of the independent review. -----------------------------------------------


@pytest.mark.asyncio
async def test_b1_a_refund_that_waited_twenty_minutes_pauses_nobody(
    shop: Shop, stops_before: set[UUID]
) -> None:
    """The event is old when it is worked on, and the ledger follows a moment later."""
    await on_the_link(shop)
    waiting = await store_refund(shop, "link", "processed", 40, made=39, order_id=link_order(shop))
    assert (await whole_round(shop, 59)).different == []
    await process(shop, waiting, 60)
    # Told as a difference, which it is at this moment. That is a known limit.
    assert codes((await whole_round(shop, 60.2)).different) == {"credit_returned_amount_differs"}
    await one_round(shop, 61)
    assert (await whole_round(shop, 62)).different == []
    assert await stops(shop, stops_before) == []


@pytest.mark.asyncio
async def test_b2_a_purchase_without_an_account_stops_no_shop(
    shop: Shop, other: Shop, stops_before: set[UUID], caplog: pytest.LogCaptureFixture
) -> None:
    """Razorpay's answer came before the first event, and the event changed no state."""
    async with shop.sessions.begin() as session:
        await project_provider_payment(session, payment=answer_of(shop, "a", 0), observed_at=at(5))
    assert await shop.webhook("a", "captured", 6) is PaymentWebhookDisposition.PROJECTED
    purchase = await shop.purchase()
    assert purchase.account_id is None
    await change(shop, PAYMENT.format("amount_minor = :less", "a"))

    look = await whole_round(shop, ids=[purchase.id])
    assert codes(look.different) == {"payment_amount_differs"}
    (line,) = told(caplog, purchase.id)
    assert "of shop unknown" in line
    assert await stops(shop, stops_before) == [], "above all no stop for every shop"
    # A known limit: the entry of a shop cannot name it. The command without a shop does.
    assert await money_of(shop, LATER) == ()
    async with read_only(shop.sessions) as connection:
        page = await check_page(connection, checked_at=at(LATER), size=10_000)
    assert purchase.id in {
        check.purchase_id for check in page.checks if check.verdict is Verdict.DIFFERENCE
    }


@pytest.mark.asyncio
async def test_b3_an_old_difference_stays_visible_and_never_brings_a_stop(
    shop: Shop, stops_before: set[UUID], caplog: pytest.LogCaptureFixture
) -> None:
    await on_the_link(shop)
    await change(shop, *LEDGER_FAULTS[0].statements)
    money = MoneyRound()
    for later in range(3):
        look = await whole_round(shop, LATER + later, money)
        assert codes(look.different) == {"credit_amount_differs"}
        assert look.metrics["money_differences"] >= 1
    assert len(told(caplog, (await shop.purchase()).id)) == 3
    assert await stops(shop, stops_before) == []


@pytest.mark.asyncio
async def test_a_difference_stays_visible_while_another_stop_is_active(
    shop: Shop, stops_before: set[UUID], caplog: pytest.LogCaptureFixture
) -> None:
    """The purchase is called unpaid: an impossible state and a difference of the money."""
    (unpaid,) = [fault for fault in FAULTS if fault.name == "the purchase is called unpaid"]
    await on_the_link(shop)
    await change(shop, *unpaid.statements)
    money = MoneyRound()
    for later in range(2):
        look = await whole_round(shop, LATER + later, money)
        assert "purchase_unpaid_with_payment" in codes(look.different)
        assert look.metrics["money_differences"] >= 1
        (stop,) = await stops(shop, stops_before)
        assert "recovered_case_on_unpaid_purchase" in stop.reason
        assert "money" not in stop.reason, "the old check paused, for its own reason only"
    lines = told(caplog, (await shop.purchase()).id)
    assert sum("purchase_unpaid_with_payment" in line for line in lines) == 2

    # The state is repaired, the ledger is not: once released, nothing brings the stop back.
    await change(
        shop,
        PURCHASE.format(
            "status = 'paid', paid_at = created_at, paid_source = 'recovery_link', "
            "paid_provider_payment_id = :link"
        ),
        *LEDGER_FAULTS[0].statements,
    )
    await release(shop, stop, at(LATER + 2))
    assert (await whole_round(shop, LATER + 3, money)).different != []
    assert [one.released_at is None for one in await stops(shop, stops_before)] == [False]


# --- The five old checks keep their stop. -------------------------------------------------------

LINKS = """UPDATE recovery_actions SET provider_action_status = 'created', created_at = :now {}
    WHERE action_type = 'create_payment_link' AND recovery_case_id IN
    (SELECT c.id FROM recovery_cases c JOIN payment_attempts p ON p.id = c.payment_attempt_id
     WHERE p.provider_payment_id IN (:a, :b))"""
IMPOSSIBLE = (
    "purchase_has_two_open_links",
    "closed_case_has_open_link",
    "purchase_recovered_twice",
    "recovered_case_on_unpaid_purchase",
    "action_ran_without_approval",
)


async def make_impossible(world: World, code: str) -> None:
    shop, now = world.shop, at(LATER)
    if code == "purchase_has_two_open_links":
        first, _ = await two_separate_recoveries(shop)
        # Both links now hang on the first recovery, beside each other.
        await change(shop, LINKS.format(", recovery_case_id = :first"), now=now, first=first)
    elif code == "closed_case_has_open_link":
        case_id, _ = await shop.case_with_link()
        await change(
            shop,
            LINKS.format(""),
            "UPDATE recovery_cases SET status = 'cancelled', closed_at = :now WHERE id = :case_id",
            now=now,
            case_id=case_id,
        )
    elif code == "action_ran_without_approval":
        case_id, action_id = await waiting_for_approval(shop)
        assert await approve(shop, action_id, 3) == "decided"
        assert await outcome_of_sending(shop, action_id, 4) is Disposition.SUCCEEDED
        await change(
            shop,
            "UPDATE recovery_approvals SET status = 'rejected' WHERE recovery_case_id = :case_id",
            case_id=case_id,
        )
    else:
        if code == "purchase_recovered_twice":
            await world.intake(2)
            await world.execute(3)
            assert (await world.deliver(4)).confirmed == 1
            await recovered_and_told(world)
            name = "one payment in the ledger twice"
        else:
            await on_the_link(shop)
            name = "the purchase is called unpaid"
        (fault,) = [fault for fault in FAULTS if fault.name == name]
        await change(shop, *fault.statements, new_case=str(uuid4()))


@pytest.mark.asyncio
@pytest.mark.parametrize("known", [True, False], ids=["its shop", "every shop"])
@pytest.mark.parametrize("code", IMPOSSIBLE)
async def test_each_impossible_state_still_pauses(
    world: World, stops_before: set[UUID], code: str, known: bool
) -> None:
    """One shop, or every shop if nobody knows whose it is. Once released, the stop comes back."""
    shop = world.shop
    await make_impossible(world, code)
    if not known:
        await change(
            shop, "UPDATE payment_attempts SET account_id = NULL WHERE account_id = :account"
        )
    account = shop.account_id if known else None
    for turn in range(2):
        found = await monitor_recovery_invariants(shop.sessions, checked_at=at(LATER + turn))
        (subject,) = {item.subject_id for item in found if item.code == code}
        assert {item.account_id for item in found if item.subject_id == subject} == {account}
        *old, stop = await stops(shop, stops_before)
        assert len(old) == turn
        assert (stop.scope, stop.account_id) == ("account" if known else "global", account)
        assert stop.activated_by == "invariant-monitor"
        assert f"{code} ({subject})" in stop.reason and "money" not in stop.reason
        # While it is active, the same state adds no second one.
        await monitor_recovery_invariants(shop.sessions, checked_at=at(LATER + turn))
        assert len(await stops(shop, stops_before)) == turn + 1
        await release(shop, stop, at(LATER + turn))


def test_these_are_all_the_impossible_states() -> None:
    """A new check must be added to the list above, and none may go."""
    source = inspect.getsource(find_invariant_violations)
    assert tuple(re.findall(r'^        "(\w+)": \($', source, re.MULTILINE)) == IMPOSSIBLE
