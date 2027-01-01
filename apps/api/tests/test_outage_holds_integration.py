"""What only an outage holds back is counted, and nothing else changes (AR-09).

The real services against PostgreSQL, with stand-ins for Razorpay and the shop. A simulation: it
proves that the counter works, and nothing about how often an outage costs a sale.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any

import httpx2
import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text, update

from app.core.config import get_settings
from app.db.models.incident import RevenueIncident
from app.db.models.intelligence import ProviderDowntimeRecord
from app.db.models.outage_hold import OutageHold
from app.db.models.recovery import (
    RecoveryAction,
    RecoveryApproval,
    RecoveryAuditEvent,
    RecoveryCase,
)
from app.domain.recovery.original_order import PageAnswer
from app.domain.recovery.outage_holds import HoldPlace, HoldRule
from app.services import outage_holds, recovery_incident_context
from app.services.outage_hold_report import OutageHoldReport, outage_hold_report
from app.services.outage_holds import HoldNote, counting_holds, store_hold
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
from tests.test_purchase_recovery_integration import Shop, at
from tests.test_purchase_recovery_integration import shop as shop
from tests.test_recovery_reminder_integration import Razorpay
from tests.test_recovery_reminder_integration import razorpay as razorpay
from tests.test_recovery_safety_endpoints_integration import REVIEWER
from tests.test_recovery_safety_endpoints_integration import client as client
from tests.test_shadow_parts_integration import downtime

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
                .values(account_id=shop.account_id, **changes)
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


async def test_the_address_the_approval_and_the_letter_are_places_of_their_own(
    world: World, outage: Any
) -> None:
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
            decided_at=at(3),
        )
    async with world.shop.sessions() as session:
        assert (await session.get_one(RecoveryApproval, approval.id)).status != "approved"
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


# --- It changes nothing. -------------------------------------------------------------------------


async def everything(world: World) -> list[object]:
    """Plans, steps, approvals, messages, times and the audit trail of the product."""
    async with world.shop.sessions() as session:
        purchase = await world.shop.purchase()
        case = (
            await session.scalars(
                select(RecoveryCase).where(RecoveryCase.purchase_id == purchase.id)
            )
        ).one()
        steps = await session.execute(
            select(
                RecoveryAction.action_type,
                RecoveryAction.status,
                RecoveryAction.policy_guardrails,
                RecoveryAction.execute_after,
            )
            .where(RecoveryAction.recovery_case_id == case.id)
            .order_by(RecoveryAction.created_at, RecoveryAction.action_type)
        )
        events = await session.execute(
            select(RecoveryAuditEvent.event_type, RecoveryAuditEvent.occurred_at)
            .where(RecoveryAuditEvent.recovery_case_id == case.id)
            .order_by(RecoveryAuditEvent.sequence_number)
        )
    return [
        (case.status, case.next_action_at, case.version, case.recovery_attempt_count),
        [tuple(row) for row in steps],
        [tuple(row) for row in events],
        purchase.status,
        len(world.server.messages),
        world.shop.links.calls.copy(),
        world.razorpay.reads,
    ]


@pytest.mark.parametrize("counting", [False, True])
async def test_the_whole_way_is_the_same_with_and_without_the_counter(
    world: World, outage: Any, switch: Callable[[bool], None], counting: bool
) -> None:
    switch(counting)
    await with_address(world)
    incident_id = await outage(3)
    answers = [(await world.open(minute)).answer.value for minute in (4, 5)]
    await world.deliver(6)
    await world.intake(7)
    await over(world.shop, incident_id, 8)
    answers.append((await world.open(9)).answer.value)
    seen = await everything(world)
    seen.append(answers)
    assert (await rows(world.shop) != []) is counting
    first = _SEEN.setdefault("whole way", seen)
    assert first == seen


_SEEN: dict[str, list[object]] = {}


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


async def test_after_seven_days_the_report_knows_the_way_and_takes_refunds_off(
    world: World, outage: Any
) -> None:
    await with_address(world)
    await outage(3)
    await world.open(4)
    await world.shop.webhook("c", "captured", 9, extra={"method": "card"})
    (part,) = (await report(world.shop, now=8 * 24 * 60)).parts
    after = part.after_7_days
    assert (after.paid_another_way, after.paid_same_way, after.open_unpaid) == (1, 0, 0)
    assert sum(after.kept_minor.values()) == (await world.shop.attempt("c")).amount_minor


async def test_the_own_tries_of_customers_stand_beside_a_time_without_an_outage(
    world: World, outage: Any
) -> None:
    await with_address(world)
    await outage(3)
    await world.open(4)
    for name, state, minute in (("d", "failed", 5), ("e", "captured", 6), ("f", "failed", -5)):
        await world.shop.webhook(
            name, state, minute, order_id=f"order_{name}_{world.shop.order_id[-20:]}"
        )
    (part,) = (await report(world.shop)).parts
    inside, outside = part.own_tries_in_the_outage, part.own_tries_without_an_outage
    assert inside is not None and outside is not None
    assert inside.tries + outside.tries == 4
    assert inside.share_not_paid is not None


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
