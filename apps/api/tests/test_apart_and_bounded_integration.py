"""What two independent reviews of A4 found: shops and agents that reach further than they may, and
jobs that would hold up others. PostgreSQL and the product's own code; everything is made up."""

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import httpx2
import pytest
import pytest_asyncio
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.api.routes.customer_messages import message_signature
from app.db.models.approval_notice import ApprovalNoticeRecord
from app.db.models.guard_query import GuardQuery
from app.db.models.purchase_ending import LatePaymentRecord
from app.db.models.recovery import RecoveryAction
from app.domain.customer_messages.ai_modes import AIPart
from app.domain.guard.verdict import GuardReason, IntendedAction, Verdict
from app.services import shop_side_jobs
from app.services.collect_guard_service import (
    CollectGuard,
    FactsSource,
    PurchaseName,
    Question,
)
from app.services.guard_runtime import GuardBusyError, GuardDoor, GuardRuntime, guard_door
from app.services.purchase_ending_effects import _reported_cases, withdraw_reported_recoveries
from app.services.purchase_ending_service import (
    PurchaseKey,
    look_for_late_payments,
)
from app.services.purchase_report_store import StoredReports, load_shop_standing
from tests.test_collect_guard_integration import ready
from tests.test_exceptions_and_endings_integration import told_body
from tests.test_order_registration_integration import Orders, number, orders, register
from tests.test_purchase_recovery_integration import AMOUNT, Shop, at, shop
from tests.test_safe_core_integration import approval_of, waiting_for_approval
from tests.test_shop_runtime_integration import (
    AGENT_SECRET,
    NOTICE_KEY,
    OTHER,
    SECRET,
    Runtime,
    agents,
    asks,
    question,
    rpc,
    runtime,
)

__all__ = ["orders", "runtime", "shop"]
GUARD = "/guard/v1/collect-check"


@pytest_asyncio.fixture
async def theirs(shop: Shop) -> AsyncIterator[Shop]:
    """Another shop in the same database. It leaves nothing behind either."""
    other = Shop(sessions=shop.sessions, account_id=OTHER, order_id=f"order_b{uuid4().hex}")
    yield other
    await other.cleanup()


async def of_other(runtime: Runtime, path: str, body: bytes) -> httpx2.Response:
    return await runtime.signed(path, body, secret="o" * 40, account=OTHER)


# --- One shop never reaches another. -------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_note_with_the_id_of_another_shops_step_joins_and_ends_nothing(
    runtime: Runtime,
    theirs: Shop,
) -> None:
    """A payment of shop B names a step of shop A in its notes. Then B cancels its own number."""
    shop = runtime.shop
    case_id, action_id = await shop.case_with_link()
    notes = {"notes": {"recovery_action_id": str(action_id)}}
    await theirs.webhook("evil", "failed", 3, extra=notes)
    ours, foreign = await shop.purchase(), await theirs.purchase()
    assert foreign.joined_into_id is None
    assert (await theirs.attempt("evil")).purchase_id == foreign.id

    order = {
        "order_id": theirs.order_id,
        "purchase_number": "B-1",
        "amount_minor": AMOUNT,
        "currency": "INR",
    }
    registered = await of_other(runtime, "/merchant/orders", json.dumps(order).encode())
    assert registered.status_code in {200, 202}, registered.text
    cancelled = json.loads(told_body(theirs, 1, "cancelled")) | {"purchase_number": "B-1"}
    told = await of_other(runtime, "/merchant/purchase-status", json.dumps(cancelled).encode())
    assert told.status_code == 202, told.text
    await withdraw_reported_recoveries(shop.sessions, now=at(5))
    case = await shop.case(case_id)
    assert (case.link_withdrawal_reason, case.close_reason) == (None, None)
    async with shop.sessions() as session:
        assert (await load_shop_standing(session, purchase_id=ours.id)).ended is None


@pytest.mark.asyncio
async def test_a_row_that_was_joined_across_shops_before_still_reports_nothing(
    runtime: Runtime,
    theirs: Shop,
) -> None:
    """The second lock: also with such a join in the records, B's report is not about A."""
    shop = runtime.shop
    await shop.case_with_link()
    await theirs.webhook("b", "failed", 3)
    ours = await shop.purchase()
    async with shop.sessions.begin() as session:
        await session.execute(
            text("UPDATE purchases SET joined_into_id = :root, joined_at = :now WHERE id = :id"),
            {"root": ours.id, "now": at(3), "id": (await theirs.purchase()).id},
        )
    order = {
        "order_id": theirs.order_id,
        "purchase_number": "B-2",
        "amount_minor": AMOUNT,
        "currency": "INR",
    }
    await of_other(runtime, "/merchant/orders", json.dumps(order).encode())
    cancelled = json.loads(told_body(theirs, 1, "cancelled")) | {"purchase_number": "B-2"}
    await of_other(runtime, "/merchant/purchase-status", json.dumps(cancelled).encode())
    async with shop.sessions() as session:
        standing = await load_shop_standing(session, purchase_id=ours.id)
    async with shop.sessions.begin() as session:  # The fixture deletes the rows one by one.
        await session.execute(
            text("UPDATE purchases SET joined_into_id = NULL, joined_at = NULL WHERE id = :id"),
            {"id": (await theirs.purchase()).id},
        )
    assert standing.ended is None


@pytest.mark.asyncio
async def test_a_payment_through_our_own_link_still_joins(runtime: Runtime) -> None:
    shop = runtime.shop
    _, action_id = await shop.case_with_link()
    link_order = f"order_link{uuid4().hex[:20]}"
    await shop.webhook(
        "paid",
        "captured",
        4,
        order_id=link_order,
        extra={"notes": {"recovery_action_id": str(action_id)}},
    )
    root = await shop.purchase()
    assert (await shop.attempt("paid")).purchase_id == root.id and root.status == "paid"


@pytest.mark.asyncio
async def test_a_report_selects_the_case_of_its_own_purchase_only(
    runtime: Runtime, theirs: Shop, orders: Orders
) -> None:
    shop = runtime.shop
    await register(shop, orders.create(shop.order_id), 0)
    await orders.check(0.5)
    own = await shop.failed_case()
    foreign = await theirs.failed_case()
    assert (await runtime.told(1, "cancelled")).status_code == 202
    async with shop.sessions() as session:
        selected = await _reported_cases(session, at_most=100_000)
    assert own in selected and foreign not in selected


# --- Questions of agents. ------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_question_sent_again_by_somebody_else_is_no_new_question(
    runtime: Runtime,
) -> None:
    shop = runtime.shop
    await ready(shop)
    runtime.settings.collect_guard_daily_questions_per_shop = 1
    body, stamp = asks(shop), str(int(datetime.now(UTC).timestamp()))
    headers = {
        "X-ReclaimRail-Account": shop.account_id,
        "X-ReclaimRail-Timestamp": stamp,
        "X-ReclaimRail-Signature": message_signature(
            SECRET, account_id=shop.account_id, timestamp=stamp, body=body
        ),
    }
    answers = [await runtime.web.post(GUARD, content=body, headers=headers) for _ in range(4)]
    assert {answer.status_code for answer in answers} == {200}
    async with shop.sessions() as session:
        stored = select(func.count()).where(GuardQuery.account_id == shop.account_id)
        assert await session.scalar(stored) == 1
    # Only one was counted, so the next real one is the first too many.
    assert (await runtime.signed(GUARD, asks(shop, question_id="new"))).status_code == 429


@pytest.mark.asyncio
async def test_two_workers_of_one_agent_in_the_same_second_get_one_allow(runtime: Runtime) -> None:
    """Without an ID both send the same bytes, so both have the same signature (T-104)."""
    shop = runtime.shop
    await ready(shop)
    asked = replace(question(shop), question_id="signed:" + "0" * 64)

    def guard(minutes: float) -> CollectGuard:
        return GuardRuntime.of(
            runtime.settings, session_factory=shop.sessions, clock=lambda: at(minutes)
        ).guard

    answers = [*await asyncio.gather(*(guard(3).ask(asked) for _ in range(3)))]
    answers.append(await guard(3).ask(asked))
    assert [answer.verdict for answer in answers].count(Verdict.ALLOW) == 1, answers
    # After its two minutes the allow is over, and the old request brings no new one.
    assert (await guard(6).ask(asked)).verdict is not Verdict.ALLOW


@pytest.mark.asyncio
async def test_the_same_second_brings_no_old_answer_about_something_that_changed(
    runtime: Runtime, orders: Orders
) -> None:
    """First nobody knew the purchase. A moment later it is there, and the shop has ended it."""
    shop = runtime.shop
    asked = replace(question(shop), question_id="signed:" + "1" * 64)
    guard = GuardRuntime.of(
        runtime.settings, session_factory=shop.sessions, clock=lambda: at(3)
    ).guard
    assert (await guard.ask(asked)).reason is GuardReason.NOT_KNOWN
    assert (await guard.ask(asked)).reason is GuardReason.NOT_KNOWN
    await register(shop, orders.create(shop.order_id), 0)
    await orders.check(0.5)
    await ready(shop)
    assert (await guard.ask(asked)).verdict is Verdict.WAIT, "an old question brings no allow"
    assert (await runtime.told(1, "cancelled")).status_code == 202
    assert (await guard.ask(asked)).reason is GuardReason.PURCHASE_ENDED


@pytest.mark.asyncio
async def test_a_busy_guard_refuses_at_once_and_other_shops_are_answered(
    runtime: Runtime,
) -> None:
    shop, door = runtime.shop, GuardDoor(at_once=2, of_one_shop=2)
    await ready(shop)
    transport = runtime.web._transport
    assert isinstance(transport, httpx2.ASGITransport)
    transport.app.dependency_overrides[guard_door] = lambda: door  # type: ignore[attr-defined]
    async with door.enter(shop.account_id):
        assert (await runtime.signed(GUARD, asks(shop, question_id="one"))).status_code == 200
        async with door.enter(shop.account_id):
            full = await runtime.signed(GUARD, asks(shop, question_id="two"))
            assert (full.status_code, full.headers["Retry-After"]) == (503, "1")
    async with door.enter(shop.account_id):
        assert (await of_other(runtime, GUARD, asks(shop))).status_code == 200
    assert (await runtime.signed(GUARD, asks(shop, question_id="two"))).status_code == 200


@pytest.mark.asyncio
async def test_mcp_stands_at_the_same_door(runtime: Runtime) -> None:
    shop = runtime.shop
    await ready(shop)
    arguments = {"order_id": shop.order_id, "intended_action": "charge", "agent": "voice"}
    async with agents(runtime) as web:
        inside = [guard_door().enter(shop.account_id) for _ in range(4)]
        for place in inside:
            await place.__aenter__()
        waiting = [
            asyncio.create_task(rpc(web, "tools/call", name="may_i_collect", arguments=arguments))
            for _ in range(6)
        ]
        await asyncio.sleep(0.5)
        for place in inside:
            await place.__aexit__(None, None, None)
        said = [
            (await task).json()["result"]["structuredContent"].get("reason") for task in waiting
        ]
    assert said.count("too_many_at_once") == 2


@pytest.mark.asyncio
async def test_a_shop_has_at_most_its_places_and_leaves_them_after_an_error() -> None:
    door = GuardDoor(at_once=1, of_one_shop=1)
    with pytest.raises(ZeroDivisionError):
        async with door.enter("a"):
            _ = 1 / 0
    async with door.enter("a"):
        with pytest.raises(GuardBusyError):
            async with door.enter("a"):
                pass
    async with door.enter("a"):
        pass


@pytest.mark.asyncio
async def test_each_unknown_purchase_has_its_own_record(runtime: Runtime) -> None:
    shop = runtime.shop
    guard = GuardRuntime.of(
        runtime.settings, session_factory=shop.sessions, clock=lambda: at(3)
    ).guard
    names = [
        PurchaseName(purchase_number="A-1"),
        PurchaseName(purchase_number="B-2"),
        PurchaseName(order_id="order_unknown1"),
        PurchaseName(purchase_number="A-1"),
    ]
    for name in names:
        asked = Question(shop.account_id, "agent", name, IntendedAction.CHARGE, None)
        assert (await guard.ask(asked)).verdict is Verdict.WAIT
    async with shop.sessions() as session:
        rows = await session.execute(
            select(GuardQuery.asked_purchase_number, GuardQuery.asked_order_id).where(
                GuardQuery.account_id == shop.account_id
            )
        )
        stored = {row[0] or row[1] for row in rows}
        assert await session.scalar(
            select(func.count()).where(GuardQuery.account_id == shop.account_id)
        ) == len(stored)
    assert stored == {"A-1", "B-2", "order_unknown1"}


@pytest.mark.asyncio
async def test_no_allow_when_our_own_step_was_finished_while_the_guard_was_reading(
    runtime: Runtime,
) -> None:
    shop = runtime.shop
    action_id = await shop.plan(await ready(shop))

    async def put(status: str) -> str:
        async with shop.sessions.begin() as session:
            step = await session.get_one(RecoveryAction, action_id)
            before, step.status = step.status, status
        return before

    planned = await put("cancelled")
    parts = GuardRuntime.of(runtime.settings, session_factory=shop.sessions, clock=lambda: at(3))
    real: FactsSource = parts.facts
    ran: list[bool] = []

    class MeanwhileOurs:
        async def load(self, *args: Any, **kwargs: Any) -> Any:
            facts = await real.load(*args, **kwargs)
            if not ran:
                ran.append(True)
                await put(planned)
                await shop.send_link(action_id, 3)
            return facts

    parts.guard._facts = MeanwhileOurs()
    answer = await parts.guard.ask(question(shop))
    assert (await shop.action(action_id)).status == "succeeded" and shop.links.calls
    assert answer.verdict is not Verdict.ALLOW, answer


# --- Jobs that end. ------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_look_for_late_payments_goes_on_where_it_stopped_and_skips_what_is_known(
    runtime: Runtime, orders: Orders
) -> None:
    shop = runtime.shop
    await register(shop, orders.create(shop.order_id), 0)
    await shop.webhook("a", "captured", 1)
    assert (await runtime.told(1, "cancelled")).status_code == 202
    key = PurchaseKey(shop.account_id, number(shop))
    before = PurchaseKey(shop.account_id, "")
    async with shop.sessions.begin() as session:
        reports = StoredReports(session)
        page = await reports.reported_purchases(after=before, at_most=1)
        assert (page.with_money, page.go_on_after) == ((key,), key)
        beyond = await reports.reported_purchases(after=key, at_most=1000)
        assert key not in beyond.with_money and beyond.go_on_after is None
        look = await look_for_late_payments(
            session, store=reports, now=at(2), after=before, at_most=1
        )
        assert [item.purchase for item in look.newly_open] == [key]
        assert look.go_on_after == key
        # It has its record now, so no later look reads it again.
        again = await reports.reported_purchases(after=before, at_most=1000)
        assert key not in again.with_money


@pytest.mark.asyncio
async def test_all_rounds_together_find_every_late_payment(
    runtime: Runtime, orders: Orders, monkeypatch: pytest.MonkeyPatch
) -> None:
    shop, real = runtime.shop, look_for_late_payments
    await register(shop, orders.create(shop.order_id), 0)
    await shop.webhook("a", "captured", 1)
    assert (await runtime.told(1, "cancelled")).status_code == 202
    looks: list[PurchaseKey | None] = []

    async def one_at_a_time(*args: Any, **kwargs: Any) -> Any:
        looks.append(kwargs["after"])
        return await real(*args, **kwargs, at_most=1)

    monkeypatch.setattr("app.services.shop_side_jobs.look_for_late_payments", one_at_a_time)
    jobs = runtime.jobs(lambda: at(3))
    for _ in range(500):
        await jobs.run()
        async with shop.sessions() as session:
            if await session.scalar(
                select(LatePaymentRecord.id).where(LatePaymentRecord.account_id == shop.account_id)
            ):
                break
    else:
        pytest.fail(f"Never found after {len(looks)} rounds")


@pytest.mark.asyncio
async def test_the_shadow_look_holds_no_lock_on_a_step(runtime: Runtime) -> None:
    shop = runtime.shop
    _, action_id = await waiting_for_approval(shop)
    free: list[bool] = []
    jobs = runtime.jobs(lambda: at(3))

    async def is_free() -> bool:
        try:
            async with shop.sessions.begin() as session:
                await session.execute(
                    select(RecoveryAction.id)
                    .where(RecoveryAction.id == action_id)
                    .with_for_update(nowait=True)
                )
            return True
        except DBAPIError:
            return False

    alone = shop_side_jobs._EachAnswerAlone.save

    async def then_look(self: Any, answer: Any) -> bool:
        kept = await alone(self, answer)
        free.append(await is_free())
        return kept

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(shop_side_jobs._EachAnswerAlone, "save", then_look)
        counts = await jobs.run()
    assert "exceptions_failed" not in counts
    assert free and all(free)


@pytest.mark.asyncio
async def test_a_notice_ends_when_its_approval_was_decided_in_the_list(runtime: Runtime) -> None:
    shop = runtime.shop
    _, action_id = await waiting_for_approval(shop)
    approval = await approval_of(shop, action_id)
    jobs = runtime.jobs(lambda: at(5))

    async def state() -> str:
        async with shop.sessions() as session:
            found = await session.scalar(
                select(ApprovalNoticeRecord.state).where(
                    ApprovalNoticeRecord.approval_id == approval.id
                )
            )
            return str(found)

    for _ in range(20):
        await jobs.run()
        if await state() == "sent":
            break
    decided = await runtime.act(
        f"/recovery/approvals/{approval.id}/decision",
        decision="reject",
        reviewer_id="asha",
        reason="Not this one",
        expected_version=approval.version,
    )
    # The entry uses the real time, for which this approval ran out long ago. Decided is decided.
    assert decided.json()["disposition"] in {"decided", "expired"}
    for _ in range(20):
        await jobs.run()
        if await state() == "ended":
            break
    assert await state() == "ended"


@pytest.mark.asyncio
async def test_a_setting_that_notices_refuse_stops_only_the_notices(runtime: Runtime) -> None:
    runtime.settings.approval_notice_page_url = "http://[::1:3000/"
    counts = await runtime.jobs(lambda: at(3)).run()
    assert counts["notices_failed"] == 1
    assert "endings_withdrawn" in counts and "late_payments_opened" in counts


@pytest.mark.asyncio
async def test_the_jobs_beside_go_on_after_a_round_that_broke(
    runtime: Runtime, monkeypatch: pytest.MonkeyPatch
) -> None:
    jobs, rounds = runtime.jobs(lambda: at(3)), []

    async def run() -> dict[str, int]:
        rounds.append(1)
        if len(rounds) == 1:
            raise RuntimeError("customer 9999 is broken")
        return {"done": len(rounds)}

    monkeypatch.setattr(jobs, "run", run)
    task = asyncio.create_task(jobs.run_beside(pause=0.01))
    await asyncio.sleep(0.2)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert len(rounds) > 2 and jobs.last == {"done": len(rounds)}


# --- Settings and logins. ------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_page_of_the_modes_shows_what_really_runs(runtime: Runtime) -> None:
    shop = runtime.shop

    async def in_force() -> dict[str, str]:
        modes = (await runtime.look("/recovery/ai-modes"))["modes"]
        return {
            item["part"]: item["in_force"]
            for item in modes
            if item["account_id"] == shop.account_id
        }

    assert set((await in_force()).values()) == {"off"}
    runtime.settings.customer_message_ai_mode = "recorded"
    # Nobody chose a mode: the comparison beside the rules runs, everything else is off.
    shown = await in_force()
    assert shown.pop(AIPart.MESSAGE_READER.value) == "recorded"
    assert set(shown.values()) == {"off"}
    off = await runtime.act(
        f"/recovery/ai-modes/{AIPart.MESSAGE_READER.value}",
        account_id=shop.account_id,
        mode="off",
        expected_version=0,
        operator_id="asha",
        reason="Not for this shop",
    )
    assert off.status_code == 200, off.text
    assert (await in_force())[AIPart.MESSAGE_READER.value] == "off"


@pytest.mark.asyncio
async def test_a_login_with_other_letters_is_wrong_and_no_error(runtime: Runtime) -> None:
    for path, header in (
        ("/recovery/ai-modes", "X-ReclaimRail-Reviewer-Token"),
        ("/recovery/late-payments", "X-ReclaimRail-Reviewer-Token"),
    ):
        answer = await runtime.web.get(path, headers={header: "pässwort".encode("latin-1")})
        assert answer.status_code == 401
    refused = await runtime.web.post(
        f"/recovery/late-payments/{uuid4()}/close",
        json={"operator_id": "asha", "resolution": "Refunded"},
        headers={"X-ReclaimRail-Operator-Token": "ß".encode("latin-1")},
    )
    assert refused.status_code == 401


def test_a_secret_has_one_purpose_and_a_page_is_judged_once(runtime: Runtime) -> None:
    settings = runtime.settings
    assert settings.approval_notice_problems() == []
    settings.collect_guard_mcp_tokens = {OTHER: SecretStr(NOTICE_KEY)}
    assert settings.approval_notice_problems()
    settings.collect_guard_mcp_tokens = {OTHER: SecretStr(AGENT_SECRET)}
    settings.approval_notice_page_url = "http://[::1]:3000/approvals"
    assert settings.approval_notice_problems() == []
    settings.approval_notice_page_url = "https://ops.example\\@evil.example"
    assert settings.approval_notice_problems()
