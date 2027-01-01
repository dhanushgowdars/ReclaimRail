"""What only an outage holds back is counted, and nothing else changes (AR-09).

The real services against PostgreSQL, with stand-ins for Razorpay and the shop. A simulation: it
proves that the counter works, and nothing about how often an outage costs a sale.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any
from uuid import uuid4

import httpx2
import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text, update

from app.core.config import get_settings
from app.db.models.incident import RevenueIncident
from app.db.models.intelligence import ProviderDowntimeRecord
from app.db.models.outage_hold import OutageHold
from app.db.models.payment import PaymentAttempt
from app.db.models.recovery import (
    RecoveryAction,
    RecoveryApproval,
    RecoveryAuditEvent,
    RecoveryCase,
)
from app.domain.recovery.contact_hours import ContactHoursPolicy
from app.domain.recovery.original_order import PageAnswer
from app.domain.recovery.outage_holds import HoldPlace, HoldRule
from app.services import outage_holds, recovery_incident_context
from app.services.outage_hold_report import OutageHoldReport, outage_hold_report
from app.services.outage_holds import HoldNote, counting_holds, store_hold
from app.services.recovery_action_batch import run_recovery_action_batch
from app.services.recovery_approval_service import (
    RecoveryApprovalDecision,
    decide_recovery_approval,
)
from tests.test_customer_message_integration import say
from tests.test_exceptions_and_endings_integration import dispute
from tests.test_newest_failure_sentence_integration import _with
from tests.test_original_order_recovery_integration import World, failed_payment_of
from tests.test_original_order_recovery_integration import world as world
from tests.test_outage_resumption_integration import Outages
from tests.test_outage_resumption_integration import rail as rail
from tests.test_purchase_investigation_integration import start_upi_outage
from tests.test_purchase_recovery_integration import Shop, at, run_intake
from tests.test_purchase_recovery_integration import shop as shop
from tests.test_recovery_reminder_integration import Razorpay, answer
from tests.test_recovery_reminder_integration import razorpay as razorpay
from tests.test_recovery_safety_endpoints_integration import REVIEWER
from tests.test_recovery_safety_endpoints_integration import client as client
from tests.test_shadow_parts_integration import downtime
from tests.test_shop_letters_integration import said as may_go

pytestmark = pytest.mark.asyncio
ALONE, PERSON, OTHER = "only_outage", "outage_and_person", "other_reason"
NOT_SURE = {"error_code": "GATEWAY_ERROR", "error_reason": "bank_not_available"}


@pytest.fixture
def switch(monkeypatch: pytest.MonkeyPatch) -> Callable[[bool], None]:
    def put(on: bool) -> None:
        settings = get_settings().model_copy(update={"outage_hold_count_enabled": on})
        monkeypatch.setattr(outage_holds, "get_settings", lambda: settings)

    return put


@pytest.fixture(autouse=True)
def on(switch: Callable[[bool], None]) -> None:
    switch(True)


@pytest_asyncio.fixture
async def outage(shop: Shop) -> AsyncIterator[Callable[..., Awaitable[Any]]]:
    """Starts a serious outage of UPI, and takes it away at the end."""
    made = []

    async def start(minute: float, **changes: Any) -> Any:
        incident_id = await start_upi_outage(shop, minute)
        made.append(incident_id)
        async with shop.sessions.begin() as session:
            await session.execute(
                update(RevenueIncident)
                .where(RevenueIncident.id == incident_id)
                .values(**{"account_id": shop.account_id} | changes)
            )
        return incident_id

    yield start
    async with shop.sessions.begin() as session:
        await session.execute(delete(RevenueIncident).where(RevenueIncident.id.in_(made)))


async def over(shop: Shop, incident_id: Any, minute: float) -> None:
    async with shop.sessions.begin() as session:
        await session.execute(
            update(RevenueIncident)
            .where(RevenueIncident.id == incident_id)
            .values(status="resolved", resolved_at=at(minute))
        )


async def failed(shop: Shop, extra: dict[str, Any], *, allowed: bool = True) -> World:
    """A failed payment with its reason, whose customer agreed to be contacted or did not."""
    if not allowed:

        async def nobody_agreed(*_: Any, **__: Any) -> None:
            return None

        shop.allow_contact = nobody_agreed  # type: ignore[method-assign]
    return await (_with(shop, extra) if extra else failed_payment_of(shop))


async def approve(world: World, minute: float) -> str:
    async with world.shop.sessions() as session:
        approval = (
            await session.scalars(
                select(RecoveryApproval)
                .join(RecoveryCase, RecoveryCase.id == RecoveryApproval.recovery_case_id)
                .where(RecoveryCase.purchase_id == (await world.shop.purchase()).id)
            )
        ).one()
    async with counting_holds(world.shop.sessions), world.shop.sessions.begin() as session:
        await decide_recovery_approval(
            session,
            approval_id=approval.id,
            decision=RecoveryApprovalDecision.APPROVE,
            reviewer_id="owner",
            reason="ok",
            expected_version=approval.version,
            decided_at=at(minute),
        )
    async with world.shop.sessions() as session:
        return (await session.get_one(RecoveryApproval, approval.id)).status


async def rows(shop: Shop, place: str | None = None) -> list[OutageHold]:
    async with shop.sessions() as session:
        found = await session.scalars(
            select(OutageHold)
            .where(OutageHold.account_id == shop.account_id)
            .order_by(OutageHold.place, OutageHold.first_at)
        )
        return [row for row in found if place in {None, row.place}]


async def report(shop: Shop, now: float = 60) -> OutageHoldReport:
    async with shop.sessions() as session:
        return await outage_hold_report(
            session, account_id=shop.account_id, since=at(-60), until=at(3000), now=at(now)
        )


async def with_address(world: World) -> World:
    await world.intake(1)
    await world.execute(2)
    assert (await world.address()).state == "ready"
    return world


# --- The page: a customer who wants to pay now. --------------------------------------------------


async def test_ten_openings_in_an_outage_are_one_row_that_only_the_outage_held(
    world: World, outage: Any
) -> None:
    await with_address(world)
    incident_id = await outage(3)
    reads = world.razorpay.reads
    for number in range(10):
        assert (await world.open(4 + number)).answer is PageAnswer.CANNOT_CHECK
    assert world.razorpay.reads - reads == 10, "the counter asks Razorpay nothing"
    (row,) = await rows(world.shop, "page")
    assert (row.outage_id, row.rule, row.refusals, row.only_outage_refusals) == (
        incident_id,
        "outage",
        10,
        10,
    )
    assert (row.first_class, row.last_class, row.other_reasons) == (ALONE, ALONE, [])
    assert (row.first_only_outage_at, row.last_only_outage_at) == (at(4), at(13))
    assert row.left_only_outage_at is None
    assert (row.method, row.severity, row.match) == ("upi", "high", "same_method")
    assert row.other_ways == dict.fromkeys(("card", "netbanking", "wallet"), "no_outage_known")


async def test_a_smaller_outage_that_pauses_nobody_leaves_no_row(world: World, outage: Any) -> None:
    await with_address(world)
    await outage(3, severity="medium")
    assert (await world.open(4)).answer is PageAnswer.OPEN
    assert await rows(world.shop) == []


async def test_an_unclear_failure_waits_at_the_page_also_without_the_outage(
    world: World, outage: Any
) -> None:
    await with_address(world)
    await world.shop.webhook("b", "failed", 3, extra=NOT_SURE)
    world.razorpay.payments["b"] = "failed"
    await outage(9)
    await world.open(10)
    (row,) = await rows(world.shop, "page")
    assert (row.last_class, row.only_outage_refusals) == (OTHER, 0)
    assert "uncertain_failure_hold" in row.other_reasons


async def test_after_24_hours_an_unclear_failure_needs_a_person_beside_the_outage(
    shop: Shop, outage: Any
) -> None:
    world, day = await failed(shop, NOT_SURE), 26 * 60
    await world.intake(1)
    await outage(day - 1)
    await world.intake(day)
    (row,) = await rows(shop, "plan")
    assert (row.last_class, row.only_outage_refusals) == (PERSON, 0)
    assert row.other_reasons == ["uncertain_failure"]


# --- Plan, link, approval, message, reminder. ----------------------------------------------------


@pytest.mark.parametrize(
    ("extra", "threshold", "expected", "reason"),
    [
        ({}, 1_000_000, ALONE, None),
        ({}, 1, PERSON, "amount_threshold"),
        (NOT_SURE, 1_000_000, OTHER, "uncertain_failure_hold"),
    ],
)
async def test_a_plan_says_what_else_would_have_held_it(
    shop: Shop, outage: Any, extra: dict[str, Any], threshold: int, expected: str, reason: str
) -> None:
    world = await failed(shop, extra)
    await outage(0)
    await world.intake(1, approval_threshold_minor=threshold)
    (row,) = await rows(shop)
    assert (row.place, row.rule, row.last_class) == ("plan", "outage", expected)
    assert row.other_reasons == ([reason] if reason else [])


async def test_a_customer_without_a_permission_is_not_held_by_the_outage_alone(
    shop: Shop, outage: Any
) -> None:
    world = await failed(shop, {}, allowed=False)
    await outage(0)
    await world.intake(1)
    (row,) = await rows(shop)
    assert (row.last_class, row.other_reasons) == (OTHER, ["contact_consent_missing"])


async def test_making_the_address_is_a_place_of_its_own(world: World, outage: Any) -> None:
    await world.intake(1)
    await outage(2)
    await world.execute(3)
    (row,) = await rows(world.shop, "offer")
    assert (row.last_class, row.refusals) == (ALONE, 1)


async def test_a_yes_during_an_outage_counts_as_outage_and_person(
    world: World, outage: Any
) -> None:
    await world.intake(1, approval_threshold_minor=1)
    await outage(2)
    assert await approve(world, 3) != "approved"
    (row,) = await rows(world.shop, "approval")
    assert (row.last_class, row.refusals) == (PERSON, 1)


async def test_a_message_and_a_reminder_in_an_outage(razorpay: Razorpay, outage: Any) -> None:
    shop = razorpay.shop
    await razorpay.link_is_ready()
    incident_id = await outage(3)
    await razorpay.messages(4)
    assert razorpay.sent == []
    (row,) = await rows(shop, "message")
    assert (row.last_class, row.refusals) == (ALONE, 1)
    async with shop.sessions.begin() as session:
        await session.execute(delete(RevenueIncident).where(RevenueIncident.id == incident_id))


async def test_a_reminder_that_was_due_is_held_by_the_outage(
    razorpay: Razorpay, outage: Any
) -> None:
    shop, case_id = razorpay.shop, await razorpay.first_message()
    case = await shop.case(case_id)
    assert case.reminder_due_at is not None
    due = (case.reminder_due_at - at(0)) / timedelta(minutes=1) + 1
    await outage(due - 1)
    await razorpay.reminders(due)
    (row,) = await rows(shop, "reminder")
    assert (row.last_class, row.other_reasons) == (ALONE, [])


# The tests begin at 20:30 in India. Nobody is written to from 21:00 on.
NIGHT: Any = ContactHoursPolicy()


async def test_at_night_the_shop_would_not_have_been_told_either(world: World, outage: Any) -> None:
    await world.intake(25)
    await world.execute(26)
    await outage(33)
    await world.deliver(35, contact_hours=NIGHT)
    (row,) = await rows(world.shop, "message")
    assert (row.last_class, row.other_reasons) == (OTHER, ["outside_contact_hours"])


@pytest.mark.parametrize("night", [True, False])
async def test_at_night_no_address_would_have_been_made(
    world: World, outage: Any, night: bool
) -> None:
    await world.intake(25)
    await outage(33)
    await run_recovery_action_batch(
        world.shop.sessions,
        provider=world.shop.links.provider,
        reference_time=at(35),
        original_order=world.rules,
        contact_hours=NIGHT if night else None,
    )
    (row,) = await rows(world.shop, "offer")
    assert row.last_class == (OTHER if night else ALONE)


async def test_at_night_our_message_would_have_waited_too(razorpay: Razorpay, outage: Any) -> None:
    shop, razorpay.hours = razorpay.shop, NIGHT
    case_id = await _link_late(razorpay)
    await outage(33)
    await razorpay.messages(35)
    (row,) = await rows(shop, "message")
    assert (row.last_class, row.other_reasons) == (OTHER, ["outside_contact_hours"])
    for hours, expected in ((NIGHT, OTHER), (None, ALONE)):
        await outage_holds.count_planning(
            shop.sessions,
            [case_id],
            at=at(36),
            approval_threshold_minor=1_000_000,
            contact_hours=hours,
        )
        (row,) = await rows(shop, "plan")
        assert row.last_class == expected


async def _link_late(razorpay: Razorpay) -> Any:
    await razorpay.shop.webhook("a", "failed", 25)
    await razorpay.shop.allow_contact()
    (case_id,) = await run_intake(razorpay.shop, 27)
    await run_recovery_action_batch(
        razorpay.shop.sessions, provider=razorpay.shop.links.provider, reference_time=at(28)
    )
    return case_id


@pytest.mark.parametrize("down", [True, False])
async def test_who_said_stop_elsewhere_is_not_held_by_the_outage_alone(
    world: World, outage: Any, down: bool
) -> None:
    await world.intake(1)
    await world.execute(2)
    account_id = world.shop.account_id
    other = Shop(
        sessions=world.shop.sessions, account_id=account_id, order_id=f"order_{uuid4().hex}"
    )
    try:
        razorpay = Razorpay(other)
        # The same person bought there too.
        razorpay.phone = (await world.razorpay.fetch_payment_customer("")).contact
        case_id = await razorpay.first_message()
        await answer(other, case_id, granted=False, minute=4)
        if not down:
            assert (await world.deliver(6)).confirmed == 0 and world.server.messages == []
            return
        await outage(5)
        await world.deliver(6)
        (row,) = await rows(world.shop, "message")
        assert (row.last_class, len(row.other_reasons)) == (OTHER, 1)
    finally:
        # Both are one shop, and the first one removes its rows at the end.
        other.account_id = f"acc_{uuid4().hex}"
        await other.cleanup()


async def test_a_letter_of_the_shop_is_a_message_that_the_outage_held(
    world: World, outage: Any
) -> None:
    await with_address(world)
    assert (await world.deliver(3)).confirmed == 1
    assert await may_go(world, 4) == ("write", None)
    await outage(5)
    assert (await may_go(world, 6))[0] != "write"
    (row,) = await rows(world.shop, "message")
    assert (row.last_class, row.refusals) == (ALONE, 1)


@pytest.mark.parametrize("yes", [True, False])
async def test_a_yes_that_was_given_asks_nobody_again(world: World, outage: Any, yes: bool) -> None:
    await world.intake(1, approval_threshold_minor=1 if yes else 1_000_000)
    if yes:
        await approve(world, 2)
    await outage(3)
    await run_recovery_action_batch(
        world.shop.sessions,
        provider=world.shop.links.provider,
        reference_time=at(4),
        original_order=world.rules,
        approval_threshold_minor=1,
    )
    (row,) = await rows(world.shop, "offer")
    assert row.last_class == (ALONE if yes else PERSON)


async def test_an_outage_that_ends_before_the_note_is_written_is_still_counted(
    world: World, outage: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    await with_address(world)
    incident_id, real = await outage(3), outage_holds._write

    async def later(sessions: Any, notes: Any) -> None:
        await over(world.shop, incident_id, 4.5)
        await real(sessions, notes)

    monkeypatch.setattr(outage_holds, "_write", later)
    await world.open(4)
    (row,) = await rows(world.shop, "page")
    assert (row.outage_id, row.last_class) == (incident_id, ALONE)


# --- The turn after an outage. -------------------------------------------------------------------


async def test_the_turn_after_an_outage_is_counted_apart_from_it(rail: Outages) -> None:
    for number in range(4):
        await rail.case(f"c{number}", number / 4)
    incident_id = await rail.end()
    last = rail.cases[-1]
    async with rail.shop.sessions.begin() as session:
        found = await session.get_one(RecoveryCase, last)
        await session.execute(
            update(RecoveryCase)
            .where(RecoveryCase.id == found.id)
            .values(customer_contact_allowed=True)
        )
    await outage_holds.count_planning(
        rail.shop.sessions, [last], at=at(17), approval_threshold_minor=1_000_000
    )
    (row,) = await rows(rail.shop)
    assert (row.rule, row.outage_id, row.place) == ("turn", incident_id, "plan")
    assert (row.last_class, row.other_reasons) == (ALONE, [])


# --- It changes nothing. -------------------------------------------------------------------------


async def everything(shop: Shop) -> list[object]:
    """Plans, steps, approvals, times and the audit trail of the product."""
    async with shop.sessions() as session:
        purchase = await shop.purchase()
        mine = select(RecoveryCase.id).where(RecoveryCase.purchase_id == purchase.id)
        case = (await session.scalars(select(RecoveryCase).where(RecoveryCase.id.in_(mine)))).one()
        steps = await session.execute(
            select(
                RecoveryAction.action_type,
                RecoveryAction.status,
                RecoveryAction.policy_guardrails,
                RecoveryAction.execute_after,
            )
            .where(RecoveryAction.recovery_case_id == case.id)
            .order_by(RecoveryAction.action_type, RecoveryAction.status, RecoveryAction.created_at)
        )
        asked = await session.scalars(
            select(RecoveryApproval.status)
            .where(RecoveryApproval.recovery_case_id == case.id)
            .order_by(RecoveryApproval.requested_at)
        )
        events = await session.execute(
            select(RecoveryAuditEvent.event_type, RecoveryAuditEvent.occurred_at)
            .where(RecoveryAuditEvent.recovery_case_id == case.id)
            .order_by(RecoveryAuditEvent.sequence_number)
        )
        return [
            (case.status, case.next_action_at, case.version, case.recovery_attempt_count),
            (case.reminder_due_at, case.customer_contact_allowed),
            [tuple(row) for row in steps],
            list(asked),
            [tuple(row) for row in events],
            purchase.status,
            shop.links.calls.copy(),
        ]


async def the_way_of_the_address(shop: Shop, outage: Any) -> list[object]:
    """Page, letter and message, a plan in the outage, and the page after it."""
    world = await with_address(await failed_payment_of(shop))
    seen: list[object] = [(await world.deliver(3)).confirmed]
    incident_id = await outage(4, account_id=shop.account_id)
    seen += [(await world.open(minute)).answer.value for minute in (5, 6)]
    seen += [await may_go(world, 7), await world.deliver(8)]
    await world.intake(9)
    await over(shop, incident_id, 10)
    seen.append((await world.open(11)).answer.value)
    return [*seen, len(world.server.messages), world.razorpay.reads]


async def the_way_of_an_approval(shop: Shop, outage: Any) -> list[object]:
    """A plan that needs a yes, the yes in the outage, and the address in the outage."""
    world = await failed_payment_of(shop)
    await world.intake(1, approval_threshold_minor=1)
    incident_id = await outage(2, account_id=shop.account_id)
    seen: list[object] = [await approve(world, 3)]
    await world.execute(4)
    await world.intake(5)
    await over(shop, incident_id, 6)
    await world.intake(7)
    return [*seen, len(world.server.messages), world.razorpay.reads]


async def the_way_of_our_messages(shop: Shop, outage: Any) -> list[object]:
    """Our message and the reminder, each in an outage."""
    razorpay = Razorpay(shop)
    case_id = await razorpay.first_message()
    due = (await shop.case(case_id)).reminder_due_at
    assert due is not None
    minute = (due - at(0)) / timedelta(minutes=1) + 1
    incident_id = await outage(minute - 1, account_id=shop.account_id)
    await razorpay.reminders(minute)
    await over(shop, incident_id, minute + 1)
    return [len(razorpay.sent)]


async def the_way_of_a_first_message(shop: Shop, outage: Any) -> list[object]:
    razorpay = Razorpay(shop)
    await razorpay.link_is_ready()
    incident_id = await outage(3, account_id=shop.account_id)
    await razorpay.messages(4)
    await over(shop, incident_id, 5)
    return [len(razorpay.sent)]


@pytest.mark.parametrize(
    ("way", "places"),
    [
        (the_way_of_the_address, {"page", "message"}),
        (the_way_of_an_approval, {"approval", "plan"}),
        (the_way_of_our_messages, {"reminder"}),
        (the_way_of_a_first_message, {"message"}),
    ],
)
async def test_everything_is_the_same_with_and_without_the_counter(
    shop: Shop,
    outage: Any,
    switch: Callable[[bool], None],
    way: Callable[..., Awaitable[list[object]]],
    places: set[str],
) -> None:
    seen = []
    for counting in (False, True):
        switch(counting)
        one = Shop(
            sessions=shop.sessions,
            account_id=f"acc_purchase_{uuid4().hex}",
            order_id=f"order_{uuid4().hex}",
        )
        try:
            seen.append([await way(one, outage), await everything(one)])
            assert {row.place for row in await rows(one)} == (places if counting else set())
        finally:
            await one.cleanup()
    assert seen[0] == seen[1]


@asynccontextmanager
async def table_is_locked(shop: Shop) -> AsyncIterator[None]:
    async with shop.sessions.begin() as session:
        await session.execute(text("LOCK TABLE outage_holds IN ACCESS EXCLUSIVE MODE"))
        yield


async def test_a_locked_table_costs_the_note_and_not_the_answer(world: World, outage: Any) -> None:
    await with_address(world)
    await outage(3)
    async with table_is_locked(world.shop):
        began = asyncio.get_running_loop().time()
        assert (await world.open(4)).answer is PageAnswer.CANNOT_CHECK
        assert asyncio.get_running_loop().time() - began < 5
        await world.intake(5)
    assert await rows(world.shop, "page") == []
    await world.open(6)
    assert len(await rows(world.shop, "page")) == 1


@pytest.mark.parametrize("broken", ["store_hold", "second_answer"])
async def test_a_counter_that_fails_costs_the_note_and_not_the_answer(
    world: World, outage: Any, monkeypatch: pytest.MonkeyPatch, broken: str
) -> None:
    def fails(*_: Any, **__: Any) -> Any:
        raise RuntimeError("broken")

    await with_address(world)
    await outage(3)
    monkeypatch.setattr(outage_holds, broken, fails)
    assert (await world.open(4)).answer is PageAnswer.CANNOT_CHECK
    await world.intake(5)
    assert [row.place for row in await rows(world.shop)] in ([], ["plan"])


@pytest.mark.parametrize("what", ["page", "plans"])
async def test_a_slow_count_gives_up_in_time(
    world: World, outage: Any, monkeypatch: pytest.MonkeyPatch, what: str
) -> None:
    async def slow(session: Any, *_: Any) -> None:
        for _number in range(20):
            await session.execute(text("SELECT pg_sleep(0.5)"))

    await with_address(world)
    await outage(3)
    monkeypatch.setattr(outage_holds, "store_hold", slow)
    began = asyncio.get_running_loop().time()
    if what == "page":
        assert (await world.open(4)).answer is PageAnswer.CANNOT_CHECK
    else:
        case_id = await world.case_id()
        await outage_holds.count_planning(
            world.shop.sessions, [case_id], at=at(4), approval_threshold_minor=1_000_000
        )
    assert asyncio.get_running_loop().time() - began < 4
    monkeypatch.undo()
    assert (await world.open(30 * 24)).answer is not None


async def test_notes_at_the_same_moment_make_one_row(world: World, outage: Any) -> None:
    await with_address(world)
    await outage(3)
    await world.open(4)
    case_id = await world.case_id()
    answer = outage_holds.SecondAnswer(HoldRule.OUTAGE, outage_holds.HoldClass.ONLY_OUTAGE)

    async def one(minute: float) -> None:
        async with world.shop.sessions.begin() as session:
            await store_hold(session, HoldNote(HoldPlace.PAGE, case_id, at(minute), answer))

    await asyncio.gather(*(one(4 + number / 10) for number in range(8)))
    (row,) = await rows(world.shop, "page")
    assert (row.refusals, row.first_at, row.last_at) == (9, at(4), at(4.7))


# --- The report. ---------------------------------------------------------------------------------


async def test_what_the_outage_held_ends_with_what_happened_first(
    world: World, outage: Any
) -> None:
    await with_address(world)
    incident_id = await outage(3)
    await world.open(4)
    (part,) = (await report(world.shop)).parts
    assert (part.held.still_held, part.held.ended) == (1, 0)
    assert part.by_class == {ALONE: 1}
    assert (part.failed_purchases, part.share_only_outage) == (1, 1.0)
    assert part.page_openings_refused == 1
    assert part.after_7_days.too_early_to_say == 1
    await over(world.shop, incident_id, 14)
    (part,) = (await report(world.shop)).parts
    assert (part.held.ended, part.held.median_seconds) == (1, 600)


@pytest.mark.parametrize("event", ["paid", "stop", "dispute", "word"])
async def test_a_payment_a_stop_or_a_dispute_ends_the_time(
    world: World, outage: Any, event: str
) -> None:
    await with_address(world)
    await outage(3)
    await world.open(4)
    if event == "paid":
        await world.shop.webhook("c", "captured", 9, extra={"method": "card"})
    elif event == "stop":
        await say(world.shop, "Please stop messaging me", 9)
    elif event == "word":
        await say(world.shop, "I want my money back", 9)
    else:
        await dispute(world.shop)
        await world.intake(9)
    (part,) = (await report(world.shop)).parts
    assert part.held.still_held == 0
    assert part.held.median_seconds == 300


@pytest.mark.parametrize("returned", [0, 100, None])
async def test_after_seven_days_the_report_knows_the_way_and_takes_refunds_off(
    world: World, outage: Any, returned: int | None
) -> None:
    await with_address(world)
    await outage(3)
    await world.open(4)
    await world.shop.webhook("c", "captured", 9, extra={"method": "card"})
    paid = (await world.shop.attempt("c")).amount_minor
    back = paid if returned is None else returned
    async with world.shop.sessions.begin() as session:
        await session.execute(
            update(PaymentAttempt)
            .where(PaymentAttempt.provider_payment_id == world.shop.payment_id("c"))
            .values(amount_refunded_minor=back)
        )
    after = (await report(world.shop, now=8 * 24 * 60)).parts[0].after_7_days
    assert (after.paid_another_way, after.paid_same_way, after.open_unpaid) == (1, 0, 0)
    assert sum(after.kept_minor.values()) == paid - back
    assert after.fully_returned == int(returned is None)


async def tries(world: World, *found: tuple[str, str, float], **extra: Any) -> None:
    """Payments that customers start without us, each on an order of its own."""
    for name, state, minute in found:
        order_id = f"order_{name}_{world.shop.order_id[-20:]}"
        await world.shop.webhook(name, state, minute, order_id=order_id, extra=extra)


async def test_the_own_tries_of_customers_stand_beside_a_time_without_an_outage(
    world: World, outage: Any
) -> None:
    """The window of this outage begins at minute 10. The first failure was before it."""
    await with_address(world)
    assert (await world.open(3)).answer is PageAnswer.OPEN
    await outage(20)
    await world.open(21)
    await tries(world, ("d", "failed", 22), ("e", "captured", 23), ("f", "captured", 5))
    # A card has nothing to do with it, and two tries on the order of our open page are ours.
    await tries(world, ("g", "captured", 6), method="card")
    await world.shop.webhook("b", "failed", 24)
    await world.shop.webhook("c", "captured", 25)
    (part,) = (await report(world.shop)).parts
    inside, outside = part.own_tries_in_the_outage, part.own_tries_without_an_outage
    assert inside is not None and outside is not None
    assert (inside.tries, inside.failed, inside.share_not_paid) == (2, 1, 0.5)
    assert (outside.tries, outside.failed, outside.share_not_paid) == (2, 1, 0.5)


async def test_a_time_with_another_known_outage_is_no_time_without_one(
    world: World, outage: Any
) -> None:
    await with_address(world)
    first = await outage(20, evidence_kind="drill")
    await world.open(21)
    await over(world.shop, first, 22)
    # It held nobody, so it has no row.
    await outage(40, evidence_kind="provider_events")
    await tries(world, ("x", "failed", 41), ("y", "failed", 42), ("z", "captured", 25))
    (part,) = (await report(world.shop)).parts
    outside = part.own_tries_without_an_outage
    assert part.source == "drill" and outside is not None
    # The first failure at minute 0, and "z".
    assert (outside.tries, outside.failed) == (2, 1)


async def test_the_share_counts_only_purchases_that_failed_in_the_period(
    world: World, outage: Any
) -> None:
    await with_address(world)
    await outage(3)
    await world.open(4)
    await tries(world, ("q", "failed", 5))
    async with world.shop.sessions() as session:
        found = await outage_hold_report(
            session, account_id=world.shop.account_id, since=at(3), until=at(60), now=at(60)
        )
    (part,) = found.parts
    assert part.by_class == {ALONE: 1}
    assert (part.failed_purchases, part.only_outage_of_failed, part.share_only_outage) == (1, 0, 0)


async def test_a_made_up_payment_in_a_real_outage_stays_made_up(world: World, outage: Any) -> None:
    await with_address(world)
    async with world.shop.sessions.begin() as session:
        await session.execute(
            text(
                "UPDATE webhook_events SET payload = jsonb_set(payload, "
                "'{reclaimrail_evidence_source}', '\"controlled_synthetic\"') WHERE account_id = :a"
            ),
            {"a": world.shop.account_id},
        )
    await outage(3, evidence_kind="provider_events")
    await world.open(4)
    (part,) = (await report(world.shop)).parts
    assert (part.source, part.failed_purchases) == ("simulated_events", 1)


async def test_sources_are_never_added_together(world: World, outage: Any) -> None:
    await with_address(world)
    first = await outage(3, evidence_kind="drill")
    await world.open(4)
    await over(world.shop, first, 5)
    await outage(6, evidence_kind="provider_events")
    await world.open(7)
    parts = (await report(world.shop)).parts
    assert [(part.source, part.purchases) for part in parts] == [
        ("drill", 1),
        ("provider_events", 1),
    ]


async def test_another_shop_sees_nothing(world: World, outage: Any) -> None:
    await with_address(world)
    await outage(3)
    await world.open(4)
    async with world.shop.sessions() as session:
        found = await outage_hold_report(
            session, account_id="acc_other", since=at(-60), until=at(60), now=at(60)
        )
    assert found.parts == () and found.counted_since is None


async def test_deleting_the_purchase_takes_its_rows_along_and_nothing_personal_is_stored(
    world: World, outage: Any
) -> None:
    await with_address(world)
    await outage(3)
    await world.open(4)
    (row,) = await rows(world.shop, "page")
    stored = " ".join(str(getattr(row, column.name)) for column in OutageHold.__table__.columns)
    assert await world.token() not in stored and world.shop.payment_id("a") not in stored
    await world.shop.cleanup()
    assert await rows(world.shop) == []


async def test_a_notice_from_razorpay_is_a_source_of_its_own(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    await with_address(world)
    settings = get_settings().model_copy(update={"provider_outage_pause_enabled": True})
    monkeypatch.setattr(recovery_incident_context, "get_settings", lambda: settings)
    notice = downtime(
        world.shop, instrument={}, begins_at=at(3), updated_at=at(3), confirmed_at=at(3)
    )
    notice.severities = [[at(3).isoformat(), "high"]]
    async with world.shop.sessions.begin() as session:
        session.add(notice)
    try:
        await world.open(4)
        (row,) = await rows(world.shop, "page")
        assert (row.outage_id, row.last_class) == (notice.id, ALONE)
        assert row.source != "provider_events"
        async with world.shop.sessions.begin() as session:
            stored = await session.get_one(ProviderDowntimeRecord, notice.id)
            stored.status, stored.ends_at = "resolved", at(14)
        (part,) = (await report(world.shop)).parts
        assert (part.source, part.held.median_seconds) == (row.source, 600)
        assert part.own_tries_in_the_outage is not None
    finally:
        async with world.shop.sessions.begin() as session:
            await session.execute(
                delete(ProviderDowntimeRecord).where(ProviderDowntimeRecord.id == notice.id)
            )


@pytest.mark.parametrize("named", [{"bank": "hdfc"}, {"psp": "google_pay"}])
async def test_a_notice_about_one_bank_counts_only_its_tries_and_an_unsure_one_holds_nobody(
    world: World, monkeypatch: pytest.MonkeyPatch, named: dict[str, str]
) -> None:
    shop, bank = world.shop, "bank" in named
    method = "netbanking" if bank else "upi"
    settings = get_settings().model_copy(update={"provider_outage_pause_enabled": True})
    monkeypatch.setattr(recovery_incident_context, "get_settings", lambda: settings)
    if bank:
        async with shop.sessions.begin() as session:
            await session.execute(
                text(
                    "UPDATE webhook_events SET payload = jsonb_set(payload, "
                    "'{payload,payment,entity}', (payload #> '{payload,payment,entity}') || "
                    '\'{"method": "netbanking", "bank": "HDFC"}\') WHERE account_id = :a'
                ),
                {"a": shop.account_id},
            )
            await session.execute(
                update(PaymentAttempt)
                .where(PaymentAttempt.account_id == shop.account_id)
                .values(method=method)
            )
    await with_address(world)
    notice = downtime(
        shop, method=method, instrument=named, begins_at=at(3), updated_at=at(3), confirmed_at=at(3)
    )
    notice.severities = [[at(3).isoformat(), "high"]]
    async with shop.sessions.begin() as session:
        session.add(notice)
    try:
        answered = (await world.open(4)).answer
        if not bank:
            # Nobody can tell whether this payment came from that app.
            assert answered is PageAnswer.OPEN and await rows(shop) == []
            return
        for number in range(5):
            await tries(
                world, (f"s{number}", "captured", 5 + number), method="netbanking", bank="SBIN"
            )
        await tries(world, ("h", "failed", 6), method="netbanking", bank="HDFC")
        (part,) = (await report(shop)).parts
        inside = part.own_tries_in_the_outage
        assert inside is not None and (inside.tries, inside.failed) == (1, 1)
    finally:
        async with shop.sessions.begin() as session:
            await session.execute(
                delete(ProviderDowntimeRecord).where(ProviderDowntimeRecord.id == notice.id)
            )


async def test_only_a_reviewer_reads_the_report_and_the_period_has_a_limit(
    world: World,
    outage: Any,
    client: httpx2.AsyncClient,  # noqa: F811
) -> None:
    await with_address(world)
    await outage(3)
    await world.open(4)
    path, asked = "/recovery/dashboard/outages/holds", {"account_id": world.shop.account_id}
    asked |= {"since": at(-60).isoformat(), "until": at(60).isoformat()}
    assert (await client.get(path, params=asked)).status_code == 401
    answer = await client.get(path, params=asked, headers=REVIEWER)
    assert answer.status_code == 200
    (part,) = answer.json()["parts"]
    assert (part["by_class"], part["by_place"]) == ({ALONE: 1}, {"page": {ALONE: 1}})
    assert "healthy" not in answer.text and world.shop.payment_id("a") not in answer.text
    for since, until in ((at(60), at(0)), (at(0), at(93 * 24 * 60))):
        bad = asked | {"since": since.isoformat(), "until": until.isoformat()}
        assert (await client.get(path, params=bad, headers=REVIEWER)).status_code == 422
