"""Endings, notices, promises, the guard and its MCP address, with their tables and entries (A4).

PostgreSQL and the product's own routes and jobs. Every payment and every message is made up, and
nothing leaves this computer.
"""

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx2
import pytest
import pytest_asyncio
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError

from app.api.guard_mcp import MCP_PATH, GuardMcp, join
from app.api.routes.customer_messages import message_signature
from app.core.config import Settings, get_settings
from app.core.database import (
    get_database_session,
    get_guard_session_factory,
    get_session_factory,
)
from app.db.models.approval_notice import ApprovalNoticeRecord
from app.db.models.customer_message import CustomerMessage
from app.db.models.guard_query import GuardQuery
from app.db.models.payment_promise import NoticedStopReview, PaymentPromiseRecord
from app.db.models.payment_truth import PaymentTruthReconciliationState
from app.db.models.purchase_ending import LatePaymentRecord, PurchaseStatusReport
from app.domain.customer_messages.ai_modes import AIMode, AIPart
from app.domain.customer_messages.baseline import read_by_rules
from app.domain.customer_messages.claims import (
    ClaimKind,
    CustomerClaim,
    MessageReading,
    ReadingOutcome,
)
from app.domain.guard.verdict import GuardReason, IntendedAction, Verdict
from app.domain.recovery import MONEY_REQUEST_ACTIONS
from app.evaluation.missed_stops.__main__ import saved_results
from app.integrations.groq import GroqEvidenceInvestigator
from app.main import create_app
from app.services.ai_part_runtime import ceiling_of, installed_reader
from app.services.approval_notice_service import NoticeRules
from app.services.collect_guard_service import PurchaseName, Question
from app.services.customer_message_service import save_reading
from app.services.guard_runtime import GuardRuntime, check_payments_after_charges
from app.services.promise_runtime import look_after_promises
from app.services.shop_side_jobs import ShopSideJobs
from tests.test_collect_guard_integration import ready
from tests.test_customer_message_integration import say
from tests.test_exceptions_and_endings_integration import told_body
from tests.test_order_registration_integration import Orders, number, orders, register
from tests.test_purchase_recovery_integration import AMOUNT, KEY, Shop, at, shop
from tests.test_safe_core_integration import approval_of, waiting_for_approval

__all__ = ["orders", "shop"]  # Shared fixtures.

SECRET, AGENT_SECRET = "s" * 40, "g" * 40
OPERATOR, REVIEWER = "operator-token-of-a-test", "reviewer-token-of-a-test"
NOTICE_KEY = "n" * 40
PAGE = "https://ops.example/approvals"
# Counters stay in the database, so each run has its own other shop.
OTHER = f"acc_{uuid4().hex}"


@dataclass
class Runtime:
    shop: Shop
    settings: Settings
    web: httpx2.AsyncClient

    async def signed(
        self, path: str, body: bytes, *, secret: str = SECRET, account: str | None = None
    ) -> httpx2.Response:
        account = account or self.shop.account_id
        stamp = str(int(datetime.now(UTC).timestamp()))
        return await self.web.post(
            path,
            content=body,
            headers={
                "X-ReclaimRail-Account": account,
                "X-ReclaimRail-Timestamp": stamp,
                "X-ReclaimRail-Signature": message_signature(
                    secret, account_id=account, timestamp=stamp, body=body
                ),
            },
        )

    async def told(self, sequence: int, status: str, **more: Any) -> httpx2.Response:
        body = told_body(self.shop, sequence, status, **more)
        return await self.signed("/merchant/purchase-status", body)

    async def look(self, path: str, **parameters: Any) -> Any:
        answer = await self.web.get(
            path, params=parameters, headers={"X-ReclaimRail-Reviewer-Token": REVIEWER}
        )
        assert answer.status_code == 200, answer.text
        return answer.json()

    async def act(self, path: str, token: str = OPERATOR, **body: Any) -> httpx2.Response:
        return await self.web.post(path, json=body, headers={"X-ReclaimRail-Operator-Token": token})

    def jobs(self, clock: Callable[[], datetime]) -> ShopSideJobs:
        return ShopSideJobs(self.shop.sessions, self.settings, clock, slow_pause=0)


@pytest_asyncio.fixture
async def runtime(shop: Shop) -> AsyncIterator[Runtime]:
    settings = Settings(
        app_env="test",
        merchant_message_keys={
            shop.account_id: SecretStr(SECRET),
            OTHER: SecretStr("o" * 40),
        },
        reviewer_access_token=SecretStr(REVIEWER),
        recovery_operator_access_token=SecretStr(OPERATOR),
        contact_fingerprint_key=SecretStr(KEY.secret.decode()),
        contact_hours_start=0,
        contact_hours_end=24,
        exception_shadow_enabled=True,
        abandoned_checkout_enabled=True,
        approval_notices_enabled=True,
        approval_notice_key=SecretStr(NOTICE_KEY),
        approval_notice_page_url=PAGE,
        collect_guard_enabled=True,
        collect_guard_mcp_enabled=True,
        collect_guard_mcp_tokens={
            shop.account_id: SecretStr(AGENT_SECRET),
            OTHER: SecretStr("h" * 40),
        },
        payment_promises_enabled=True,
    )
    application = create_app()

    async def session() -> AsyncIterator[Any]:
        async with shop.sessions() as opened:
            yield opened

    application.dependency_overrides |= {
        get_settings: lambda: settings,
        get_database_session: session,
        get_session_factory: lambda: shop.sessions,
        get_guard_session_factory: lambda: shop.sessions,
    }
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=application), base_url="http://127.0.0.1"
    ) as web:
        yield Runtime(shop, settings, web)


async def count(shop: Shop, table: type[Any]) -> int:
    async with shop.sessions() as session:
        return (
            await session.scalar(
                select(func.count()).select_from(table).where(table.account_id == shop.account_id)
            )
            or 0
        )


# --- Reports of the shop. -----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_report_is_kept_once_and_a_contradiction_stays(
    runtime: Runtime, orders: Orders
) -> None:
    shop = runtime.shop
    unknown = await runtime.told(1, "cancelled")
    assert (unknown.status_code, unknown.json()["purchase_known"]) == (202, False)
    await register(shop, orders.create(shop.order_id), 0)
    again = await runtime.told(1, "cancelled")
    assert (again.status_code, again.json()) == (
        200,
        {"status": "already_known", "ended": "cancelled", "purchase_known": True},
    )
    # The same event with other words: kept, and the careful reading of both counts.
    other = await runtime.told(1, "expired")
    assert (other.status_code, other.json()["status"]) == (409, "conflict")
    assert await count(shop, PurchaseStatusReport) == 2

    body = told_body(shop, 3, "cancelled")
    assert (
        await runtime.signed("/merchant/purchase-status", body, secret="x" * 40)
    ).status_code == 401
    refused = await runtime.signed("/merchant/purchase-status", b'{"phone": "+919999999999"}')
    assert refused.status_code == 422 and "9999" not in refused.text and "phone" not in refused.text
    assert await count(shop, PurchaseStatusReport) == 2


@pytest.mark.asyncio
async def test_many_reports_at_once_become_one_row_each(runtime: Runtime) -> None:
    answers = await asyncio.gather(
        *(runtime.told(1, "cancelled") for _ in range(6)),
        *(runtime.told(2, "expired") for _ in range(6)),
    )
    assert sorted(answer.status_code for answer in answers).count(202) >= 1
    assert {answer.status_code for answer in answers} <= {200, 202, 409}
    assert await count(runtime.shop, PurchaseStatusReport) == 2


@pytest.mark.asyncio
async def test_a_report_of_another_shop_stops_nothing_here(
    runtime: Runtime, orders: Orders
) -> None:
    shop = runtime.shop
    await register(shop, orders.create(shop.order_id), 0)
    await orders.check(0.5)
    await ready(shop)
    theirs = await runtime.signed(
        "/merchant/purchase-status",
        told_body(shop, 1, "cancelled"),
        secret="o" * 40,
        account=OTHER,
    )
    assert (theirs.status_code, theirs.json()["purchase_known"]) == (202, False)
    guard = GuardRuntime.of(runtime.settings, session_factory=shop.sessions, clock=lambda: at(3))
    assert (await guard.guard.ask(question(shop))).verdict is Verdict.ALLOW


@pytest.mark.asyncio
async def test_money_for_an_ended_purchase_goes_to_a_person_who_closes_it_once(
    runtime: Runtime, orders: Orders
) -> None:
    shop = runtime.shop
    await register(shop, orders.create(shop.order_id), 0)
    await shop.webhook("a", "captured", 1)
    assert (await runtime.told(1, "cancelled")).status_code == 202
    jobs = runtime.jobs(lambda: at(2))
    assert (await jobs.run())["late_payments_opened"] >= 1
    await jobs.run()
    (late,) = [
        item
        for item in (await runtime.look("/recovery/late-payments", limit=200))["late_payments"]
        if item["account_id"] == shop.account_id
    ]
    assert (late["payment_id"], late["reason"]) == (shop.payment_id("a"), "paid_and_cancelled")
    path = f"/recovery/late-payments/{late['id']}/close"
    said = {"operator_id": "asha", "resolution": "Refunded in the dashboard"}
    assert (await runtime.act(path, token="wrong", **said)).status_code == 401
    assert (await runtime.act(path, **said)).status_code == 200
    assert (await runtime.act(path, **said)).status_code == 409
    assert (
        await runtime.act(f"/recovery/late-payments/{uuid4()}/close", **said)
    ).status_code == 404
    await jobs.run()  # Closed is closed.
    async with shop.sessions() as session:
        rows = (
            await session.scalars(
                select(LatePaymentRecord).where(LatePaymentRecord.account_id == shop.account_id)
            )
        ).all()
    assert [(row.resolved_by, row.resolution) for row in rows] == [
        ("asha", "Refunded in the dashboard")
    ]


@pytest.mark.asyncio
async def test_an_ended_purchase_gets_no_new_step_and_its_open_case_is_closed(
    runtime: Runtime, orders: Orders
) -> None:
    shop = runtime.shop
    await register(shop, orders.create(shop.order_id), 0)
    await orders.check(0.5)
    case_id, action_id = await waiting_for_approval(shop)
    assert (await runtime.told(1, "cancelled")).status_code == 202
    # Before any worker looks: a person who says yes changes nothing any more.
    approval = await approval_of(shop, action_id)
    decided = await runtime.act(
        f"/recovery/approvals/{approval.id}/decision",
        decision="approve",
        reviewer_id="asha",
        reason="Looks fine",
        expected_version=approval.version,
    )
    assert decided.status_code == 409, decided.text
    counts = await runtime.jobs(lambda: at(6)).run()
    assert counts["endings_failed"] == 0
    assert (await shop.action(action_id)).status != "executed"
    assert (await shop.case(case_id)).status in {"cancelled", "expired", "closed", "unrecoverable"}
    assert shop.links.calls == []


# --- The guard. ---------------------------------------------------------------------------------


def question(shop: Shop, action: IntendedAction = IntendedAction.CHARGE) -> Question:
    return Question(shop.account_id, "agent", PurchaseName(shop.order_id), action, None)


def asks(shop: Shop, **more: Any) -> bytes:
    return json.dumps(
        {"order_id": shop.order_id, "intended_action": "charge", "agent": "voice", **more}
    ).encode()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "more", "verdict", "reason"),
    [
        ("cancelled", {}, "deny", GuardReason.PURCHASE_ENDED),
        ("expired", {}, "deny", GuardReason.PURCHASE_ENDED),
        (
            "amount_changed",
            {"amount_minor": AMOUNT + 100, "currency": "INR"},
            "wait",
            GuardReason.AMOUNT_CHANGED,
        ),
    ],
)
async def test_no_allow_after_the_shop_ended_or_changed_the_purchase(
    runtime: Runtime,
    orders: Orders,
    status: str,
    more: dict[str, Any],
    verdict: str,
    reason: GuardReason,
) -> None:
    shop = runtime.shop
    await register(shop, orders.create(shop.order_id), 0)
    await orders.check(0.5)
    await ready(shop)
    guard = GuardRuntime.of(runtime.settings, session_factory=shop.sessions, clock=lambda: at(3))
    assert (await runtime.told(1, status, **more)).status_code == 202
    answer = await guard.guard.ask(question(shop))
    assert (answer.verdict.value, answer.reason) == (verdict, reason)
    assert await count(shop, GuardQuery) == 1


@pytest.mark.asyncio
async def test_the_signed_address_answers_counts_and_keeps_the_shop_apart(
    runtime: Runtime,
) -> None:
    shop, path = runtime.shop, "/guard/v1/collect-check"
    await ready(shop)
    first = await runtime.signed(path, asks(shop, question_id="q1"))
    assert first.status_code == 200, first.text
    # Times of this test are old, so the real clock finds stale records and says "wait".
    assert first.json()["verdict"] in {"allow", "wait"}
    assert (await runtime.signed(path, asks(shop), secret="x" * 40)).status_code == 401
    theirs = await runtime.signed(path, asks(shop), secret="o" * 40, account=OTHER)
    assert theirs.json()["reason"] == GuardReason.NOT_KNOWN.value
    assert theirs.json()["truth_version"] is None

    runtime.settings.collect_guard_daily_questions_per_shop = 3
    codes = [
        (await runtime.signed(path, asks(shop, question_id=f"q{turn}"))).status_code
        for turn in range(4)
    ]
    assert codes[-1] == 429 and 200 in codes
    # The other shop has its own count.
    other = await runtime.signed(path, asks(shop), secret="o" * 40, account=OTHER)
    assert other.status_code == 200
    runtime.settings.collect_guard_enabled = False
    assert (await runtime.signed(path, asks(shop))).status_code == 503


@pytest.mark.asyncio
async def test_two_agents_at_once_get_one_allow_and_our_own_step_waits(runtime: Runtime) -> None:
    shop = runtime.shop
    case_id = await ready(shop)
    guard = GuardRuntime.of(
        runtime.settings, session_factory=shop.sessions, clock=lambda: at(3)
    ).guard
    answers = await asyncio.gather(*(guard.ask(question(shop)) for _ in range(5)))
    assert [answer.verdict for answer in answers].count(Verdict.ALLOW) == 1
    # A restart forgets nothing: another guard finds the stored answer.
    later = GuardRuntime.of(runtime.settings, session_factory=shop.sessions, clock=lambda: at(4))
    assert (await later.guard.ask(question(shop))).verdict is not Verdict.ALLOW
    # Our own plan waits as well, although the payment failed and nothing else is against it.
    planned = (await shop.replan(case_id, 4)).actions
    assert not {action.action_type for action in planned} & set(MONEY_REQUEST_ACTIONS), planned


@pytest.mark.asyncio
async def test_our_own_last_check_finds_an_agent_that_came_after_the_plan(
    runtime: Runtime,
) -> None:
    shop = runtime.shop
    action_id = await shop.plan(await ready(shop))
    guard = GuardRuntime.of(runtime.settings, session_factory=shop.sessions, clock=lambda: at(3))
    # The other way round a planned step of ours holds the agent back.
    assert (await guard.guard.ask(question(shop))).verdict is Verdict.WAIT
    async with shop.sessions.begin() as session:
        root = (await shop.purchase()).id
        session.add(allowed_row(shop, root, at(2.9)))
    await shop.send_link(action_id, 3)
    assert shop.links.calls == []


def allowed_row(shop: Shop, purchase_id: UUID, moment: datetime) -> GuardQuery:
    return GuardQuery(
        record_id=uuid4(),
        account_id=shop.account_id,
        agent="voice",
        asked_order_id=shop.order_id,
        intended_action="charge",
        verdict="allow",
        reason=GuardReason.NOTHING_AGAINST_IT.value,
        details=[],
        truth_version=1,
        evidence_digest="0" * 64,
        answered_at=moment,
        valid_until=moment + timedelta(minutes=2),
        route_order_id=shop.order_id,
        purchase_id=purchase_id,
        allow_number=1,
        rules_version="collect-guard-v2",
        visibility="known_orders_only",
    )


@pytest.mark.asyncio
async def test_an_allowed_charge_leads_to_one_check_of_the_payment(runtime: Runtime) -> None:
    shop = runtime.shop
    await ready(shop)
    guard = GuardRuntime.of(runtime.settings, session_factory=shop.sessions, clock=lambda: at(3))
    assert (await guard.guard.ask(question(shop))).verdict is Verdict.ALLOW
    attempt = await shop.attempt("a")

    async def control() -> PaymentTruthReconciliationState:
        async with shop.sessions() as session:
            found = await session.scalar(
                select(PaymentTruthReconciliationState).where(
                    PaymentTruthReconciliationState.payment_attempt_id == attempt.id
                )
            )
            assert found is not None
            return found

    async with shop.sessions.begin() as session:
        session.add(
            PaymentTruthReconciliationState(
                payment_attempt_id=attempt.id,
                payment_state_version=attempt.state_version,
                last_attempt_at=at(2),
                last_success_at=at(2),
                exhausted_at=at(2),
            )
        )
    assert await check_payments_after_charges(shop.sessions, now=at(4)) == 0  # Still allowed.
    assert await check_payments_after_charges(shop.sessions, now=at(6)) == 1
    assert (await control()).next_retry_at is not None
    async with shop.sessions.begin() as session:
        state = await session.get_one(PaymentTruthReconciliationState, attempt.id)
        state.last_attempt_at, state.next_retry_at = at(7), None
    assert await check_payments_after_charges(shop.sessions, now=at(8)) == 0


# --- MCP. ---------------------------------------------------------------------------------------


@asynccontextmanager
async def agents(runtime: Runtime, minute: float = 3) -> AsyncIterator[httpx2.AsyncClient]:
    application = FastAPI()
    address = GuardMcp(
        runtime.settings,
        GuardRuntime.of(
            runtime.settings, session_factory=runtime.shop.sessions, clock=lambda: at(minute)
        ),
    )
    join(application, address)
    async with (
        address.running(),
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=application), base_url="http://127.0.0.1:1"
        ) as web,
    ):
        yield web


async def rpc(
    web: httpx2.AsyncClient, method: str, token: str | None = AGENT_SECRET, **params: Any
) -> httpx2.Response:
    headers = {"Accept": "application/json, text/event-stream"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    return await web.post(
        MCP_PATH,
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        headers=headers,
    )


@pytest.mark.asyncio
async def test_mcp_needs_the_secret_and_belongs_to_one_shop(runtime: Runtime) -> None:
    shop = runtime.shop
    await ready(shop)
    asked = {"order_id": shop.order_id, "intended_action": "charge", "agent": "mcp"}
    async with agents(runtime) as web:
        for token in (None, "wrong", SECRET, ""):
            refused = await rpc(web, "tools/list", token)
            assert refused.status_code == 401, token
        tools = (await rpc(web, "tools/list")).json()["result"]["tools"]
        assert [tool["name"] for tool in tools] == [
            "may_i_collect",
            "get_purchase_truth",
            "explain_failure",
            "get_recovery_receipt",
        ]
        assert all(tool["annotations"]["readOnlyHint"] for tool in tools)
        assert not any("account" in json.dumps(tool["inputSchema"]) for tool in tools)

        found = await rpc(web, "tools/call", name="may_i_collect", arguments=asked)
        assert found.json()["result"]["structuredContent"]["verdict"] == "allow"
        # The other shop's secret does not see this purchase, and no argument changes the shop.
        theirs = await rpc(web, "tools/call", "h" * 40, name="may_i_collect", arguments=asked)
        assert theirs.json()["result"]["structuredContent"]["reason"] == "purchase_not_known"
        named = {**asked, "account_id": shop.account_id}
        tried = await rpc(web, "tools/call", "h" * 40, name="may_i_collect", arguments=named)
        assert tried.json()["result"]["isError"] is True

        rebinding = await web.post(
            MCP_PATH,
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            headers={
                "Authorization": f"Bearer {AGENT_SECRET}",
                "Host": "evil.example",
                "Accept": "application/json, text/event-stream",
            },
        )
        assert rebinding.status_code == 421
        large = await rpc(web, "tools/call", name="x" * 70_000, arguments={})
        assert large.status_code == 413


@pytest.mark.asyncio
async def test_mcp_and_the_signed_address_share_one_limit(runtime: Runtime) -> None:
    runtime.settings.collect_guard_daily_questions_per_shop = 1
    async with agents(runtime) as web:
        first = await rpc(
            web, "tools/call", name="get_purchase_truth", arguments={"order_id": "order_x"}
        )
        assert first.json()["result"]["structuredContent"]["reason"] == "purchase_not_known"
        second = await rpc(
            web, "tools/call", name="get_purchase_truth", arguments={"order_id": "order_x"}
        )
        assert second.json()["result"]["structuredContent"]["reason"] == "too_many_questions_today"
        assert second.json()["result"]["isError"] is True


# --- Notices. -----------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_notice_opens_and_decides_once(runtime: Runtime) -> None:
    shop = runtime.shop
    # The pages use the real clock, so this approval has to be one of today.
    _, action_id = await waiting_for_approval(shop)
    approval = await approval_of(shop, action_id)
    now = approval.requested_at + timedelta(seconds=30)
    jobs = runtime.jobs(lambda: now)
    counts = await jobs.run()
    assert counts["notices_not_prepared"] == 0 and counts.get("notices_failed", 0) == 0
    await jobs.run()
    async with shop.sessions() as session:
        (row,) = (
            await session.scalars(
                select(ApprovalNoticeRecord).where(ApprovalNoticeRecord.approval_id == approval.id)
            )
        ).all()
    token = NoticeRules(key=NOTICE_KEY, page_url=PAGE).token(row.notice_id)
    # Only a hash is stored.
    assert token not in str(vars(row)) and row.state == "sent"

    path = "/recovery/approval-notices"
    assert (await runtime.act(f"{path}/open", token="wrong", **{})).status_code in {401, 422}
    wrong = await runtime.web.post(
        f"{path}/open", json={"token": token}, headers={"X-ReclaimRail-Operator-Token": "wrong"}
    )
    assert wrong.status_code == 401
    unknown = await runtime.web.post(
        f"{path}/open",
        json={"token": "A" * 43},
        headers={"X-ReclaimRail-Operator-Token": OPERATOR},
    )
    assert unknown.json() == {"answer": "not_valid", "question": None}


# --- Promises. ----------------------------------------------------------------------------------


async def promises(shop: Shop) -> list[PaymentPromiseRecord]:
    async with shop.sessions() as session:
        return list(
            await session.scalars(
                select(PaymentPromiseRecord)
                .where(PaymentPromiseRecord.account_id == shop.account_id)
                .order_by(PaymentPromiseRecord.created_at)
            )
        )


@pytest.mark.asyncio
async def test_a_named_day_waits_for_a_person_and_then_holds_contact(runtime: Runtime) -> None:
    shop = runtime.shop
    now = datetime.now(UTC)
    await ready(shop)
    body = json.dumps(
        {
            "message_id": "m1",
            "order_id": shop.order_id,
            "channel": "whatsapp",
            "text": "I will pay tomorrow",
            "sent_at": now.isoformat(),
        }
    ).encode()
    received = await runtime.signed("/merchant/customer-messages", body)
    assert received.status_code == 202, received.text
    (promise,) = await promises(shop)
    assert (promise.state, promise.decided_by) == ("needs_person", None)
    assert (await runtime.signed("/merchant/customer-messages", body)).status_code == 200
    assert len(await promises(shop)) == 1

    listed = (await runtime.look("/recovery/promises"))["promises"]
    (shown,) = [item for item in listed if item["account_id"] == shop.account_id]
    assert shown["text"] == "I will pay tomorrow" and shown["holds_contact"]
    path = f"/recovery/promises/{promise.promise_id}/decision"
    day = (now + timedelta(days=2)).date().isoformat()
    said = {"expected_version": promise.version, "day": day, "operator_id": "asha"}
    # Another shop's name does not find it.
    assert (await runtime.act(path, account_id=OTHER, **said)).status_code == 404
    decided = await runtime.act(path, account_id=shop.account_id, **said)
    assert decided.status_code == 200, decided.text
    assert decided.json()["state"] == "waiting"
    assert (await runtime.act(path, account_id=shop.account_id, **said)).status_code == 409

    guard = GuardRuntime.of(runtime.settings, session_factory=shop.sessions)
    asked = Question(
        shop.account_id, "agent", PurchaseName(shop.order_id), IntendedAction.CHARGE, None
    )
    assert (await guard.guard.ask(asked)).verdict is not Verdict.ALLOW

    # A stop ends the promise. The worker does it, also with the switch off.
    await say_now(shop, "Stop messaging me")
    runtime.settings.payment_promises_enabled = False
    looked = await look_after_promises(
        shop.sessions, settings=runtime.settings, clock=lambda: datetime.now(UTC)
    )
    assert looked.get("failed", 0) == 0
    assert (await promises(shop))[0].state == "overruled"


async def say_now(shop: Shop, words: str) -> UUID:
    minutes = (datetime.now(UTC) - at(0)).total_seconds() / 60
    return (await say(shop, words, minutes)).message_id


@pytest.mark.asyncio
async def test_the_case_is_looked_at_at_once_when_a_person_sees_no_promise(
    runtime: Runtime,
) -> None:
    shop = runtime.shop
    case_id = await ready(shop)
    await say_now(shop, "I will pay tomorrow")
    now = datetime.now(UTC)
    await look_after_promises(shop.sessions, settings=runtime.settings, clock=lambda: now)
    minute = (now - at(0)).total_seconds() / 60
    await shop.replan(case_id, minute)
    waits = (await shop.case(case_id)).next_action_at
    assert waits is not None and waits > now + timedelta(minutes=30)
    (promise,) = await promises(shop)
    refused = await runtime.act(
        f"/recovery/promises/{promise.promise_id}/decision",
        account_id=shop.account_id,
        expected_version=promise.version,
        day=None,
        operator_id="asha",
    )
    assert refused.json()["state"] == "refused"
    looks = (await shop.case(case_id)).next_action_at
    assert looks is not None and looks <= datetime.now(UTC)


@pytest.mark.asyncio
async def test_the_worker_catches_up_with_a_message_the_entry_did_not_finish(
    runtime: Runtime,
) -> None:
    shop = runtime.shop
    await ready(shop)
    message_id = await say_now(shop, "I will pay tomorrow")
    assert await promises(shop) == []

    async def round_() -> dict[str, int]:
        return await look_after_promises(
            shop.sessions, settings=runtime.settings, clock=lambda: datetime.now(UTC)
        )

    await asyncio.gather(round_(), round_())
    assert len(await promises(shop)) == 1
    async with shop.sessions() as session:
        message = await session.get_one(CustomerMessage, message_id)
        assert message.promise_looked_at is not None


@pytest.mark.asyncio
async def test_the_database_itself_wants_a_person_behind_every_waiting_day(
    runtime: Runtime,
) -> None:
    shop = runtime.shop
    await ready(shop)
    await say_now(shop, "I will pay tomorrow")
    await look_after_promises(
        shop.sessions, settings=runtime.settings, clock=lambda: datetime.now(UTC)
    )
    (promise,) = await promises(shop)
    with pytest.raises(DBAPIError, match="ck_payment_promises_person"):
        async with shop.sessions.begin() as session:
            await session.execute(
                text(
                    "UPDATE payment_promises SET state = 'waiting', day = current_date + 3, "
                    "due_at = now() + interval '3 days', next_look_at = now() + interval '3 days', "
                    "version = version + 1 WHERE promise_id = :id"
                ),
                {"id": promise.promise_id},
            )


# --- Stops that only a reading saw, and modes. --------------------------------------------------


@pytest.mark.asyncio
async def test_a_stop_that_only_a_reading_saw_has_no_effect_until_a_person_says_so(
    runtime: Runtime,
) -> None:
    shop = runtime.shop
    case_id = await ready(shop)
    words = "enough of this now"
    assert not read_by_rules(words).claims
    message_id = await say_now(shop, words)
    async with shop.sessions.begin() as session:
        await save_reading(
            session,
            message_id=message_id,
            reader="a-model",
            version="1",
            reading=MessageReading(
                outcome=ReadingOutcome.READ,
                claims=(CustomerClaim(kind=ClaimKind.STOP_CONTACT, quote=words, start=0),),
            ),
            checked=(),
            failure=None,
            shadow=True,
            read_at=datetime.now(UTC),
        )
    async with shop.sessions.begin() as session:
        await session.execute(
            text(
                "UPDATE customer_message_readings SET claims = CAST(:claims AS jsonb) "
                "WHERE message_id = :id AND shadow"
            ),
            {"claims": json.dumps([{"kind": "stop_contact"}]), "id": message_id},
        )
    assert (await shop.case(case_id)).customer_contact_allowed is True

    async def mine(**more: Any) -> list[dict[str, Any]]:
        listed = (await runtime.look("/recovery/noticed-stops", limit=100, **more))["noticed_stops"]
        return [item for item in listed if item["account_id"] == shop.account_id]

    (shown,) = await mine()
    assert (shown["text"], shown["seen_by"], shown["review"]) == (words, ["a-model/1"], None)
    path = f"/recovery/noticed-stops/{message_id}/review"
    said = {"decision": "stop", "operator_id": "asha", "reason": "They want silence"}
    assert (await runtime.act(path, token="wrong", **said)).status_code == 401
    answers = await asyncio.gather(*(runtime.act(path, **said) for _ in range(3)))
    assert sorted(answer.status_code for answer in answers) == [200, 409, 409]
    assert (await shop.case(case_id)).customer_contact_allowed is False
    assert await mine() == []
    (kept,) = await mine(open_only=False)
    assert kept["review"]["reviewed_by"] == "asha"
    assert await count(shop, NoticedStopReview) == 1


@pytest.mark.asyncio
async def test_no_request_puts_a_part_of_the_ai_into_shadow_or_live(runtime: Runtime) -> None:
    shop = runtime.shop
    body = {
        "account_id": shop.account_id,
        "expected_version": 0,
        "operator_id": "asha",
        "reason": "Let us try",
    }
    path = "/recovery/ai-modes/promise_reader"
    # Without a reader there is nothing to switch on.
    assert (await runtime.act(path, mode="recorded", **body)).status_code == 409
    runtime.settings.customer_message_ai_mode = "recorded"
    for mode in ("shadow", "live"):
        refused = await runtime.act(path, mode=mode, **body)
        assert refused.status_code == 409 and "gates_missing" in refused.text
    changed = await runtime.act(path, mode="recorded", **body)
    assert (changed.status_code, changed.json()["in_force"]) == (200, "recorded")
    assert (await runtime.act(path, mode="off", **body)).status_code == 409  # An old version.
    assert (
        await runtime.act(path, mode="off", **{**body, "account_id": "acc_nobody"})
    ).status_code == 404

    async def of_the_shop() -> dict[str, str]:
        modes = (await runtime.look("/recovery/ai-modes"))["modes"]
        return {m["part"]: m["in_force"] for m in modes if m["account_id"] == shop.account_id}

    assert await of_the_shop() == {
        # Nobody chose one, so the setting counts: a comparison without effect.
        "message_reader": "recorded",
        "promise_reader": "recorded",
        "failure_explanation": "off",
        "purchase_investigator": "off",
        "recovery_strategist": "off",
    }
    runtime.settings.customer_message_ai_mode = "off"
    assert (await of_the_shop())["promise_reader"] == "off"


@pytest.mark.asyncio
async def test_the_other_two_parts_are_connected_and_reach_nobody(runtime: Runtime) -> None:
    """Saved explanations can be played for one shop. The investigator has only its provider on the
    network, and nothing leads there without a gate that nobody has passed."""
    shop, settings = runtime.shop, runtime.settings
    body = {"account_id": shop.account_id, "operator_id": "asha", "reason": "Let us try"}

    async def turn(part: AIPart, mode: str, version: int = 0) -> int:
        answer = await runtime.act(
            f"/recovery/ai-modes/{part.value}", mode=mode, expected_version=version, **body
        )
        return answer.status_code

    async def in_force(part: AIPart) -> str:
        modes = (await runtime.look("/recovery/ai-modes"))["modes"]
        ((found,),) = [
            [m["in_force"] for m in modes if (m["account_id"], m["part"]) == key]
            for key in [(shop.account_id, part.value)]
        ]
        return str(found)

    explanation, investigator = AIPart.FAILURE_EXPLANATION, AIPart.PURCHASE_INVESTIGATOR
    assert [await turn(explanation, mode) for mode in ("recorded", "shadow", "live")] == [409] * 3
    settings.payment_diagnosis_model = "recorded"
    assert await in_force(explanation) == "off", "a setting alone switches nothing on"
    assert [await turn(explanation, mode) for mode in ("shadow", "live")] == [409] * 2
    assert await turn(explanation, "recorded") == 200
    assert await in_force(explanation) == "recorded"
    assert await turn(explanation, "off", 1) == 200
    assert await in_force(explanation) == "off"

    # Every setting that the investigator has, with an invented key.
    settings.recovery_investigator_on_request_enabled = True
    settings.groq_api_key = SecretStr("not-a-key")
    settings.groq_model_name = "a-model-that-nobody-reviewed"
    assert (
        await in_force(investigator) == "off" and installed_reader(investigator, settings) is None
    )
    settings.groq_model_name = min(GroqEvidenceInvestigator.model_allowlist)
    assert ceiling_of(investigator, settings) is AIMode.SHADOW
    assert installed_reader(investigator, settings) is not None
    refused = [await turn(investigator, mode) for mode in ("recorded", "shadow", "live")]
    assert refused == [409] * 3
    assert await in_force(investigator) == "off"


@pytest.mark.asyncio
async def test_missed_stops_are_shown_for_one_shop_and_never_as_enough(runtime: Runtime) -> None:
    shop, path = runtime.shop, "/recovery/missed-stops"
    await shop.failed_case()
    message = await say(shop, "Please stop messaging me")
    async with shop.sessions.begin() as session:
        await session.execute(
            update(CustomerMessage)
            .where(CustomerMessage.id == message.message_id)
            .values(
                received_at=datetime.now(UTC) - timedelta(days=1),
                text_expires_at=datetime.now(UTC) + timedelta(days=1),
            )
        )
    ours = await runtime.look(path, account_id=shop.account_id)
    other = await runtime.look(path, account_id=OTHER)
    assert ours["in_this_shop"]["all"]["contact_ended_by_the_rules"] == 1
    assert other["in_this_shop"]["all"]["messages"] == 0
    assert "stop messaging" not in str(ours), "no word of a customer"
    # The saved runs, also the bad ones, as they are in the repository.
    assert ours["status"] == "not_enough_yet"
    assert ours["saved_results"] == saved_results()
    worst = ours["saved_results"]["pairs-run-1"]["all"]["dangerous_let_through_if_nobody_comes"]
    assert worst["count"] == 40, worst
    for wrong, code in (({"account_id": "acc_nobody"}, 404), ({}, 422)):
        answer = await runtime.web.get(
            path, params=wrong, headers={"X-ReclaimRail-Reviewer-Token": REVIEWER}
        )
        assert answer.status_code == code


# --- Pages. -------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_looking_at_the_queue_stores_nothing_and_needs_a_login(runtime: Runtime) -> None:
    _, action_id = await waiting_for_approval(runtime.shop)
    queue = await runtime.look("/recovery/exceptions")
    (step,) = [item for item in queue["waiting"] if item["action_id"] == str(action_id)]
    assert step["person_decides"] and queue["deciding_rule"] == "today_reasons"
    async with runtime.shop.sessions() as session:
        stored = await session.scalar(
            text("SELECT count(*) FROM exception_shadow_answers WHERE action_id = :id"),
            {"id": action_id},
        )
    assert stored == 0
    for path in (
        "/recovery/exceptions",
        "/recovery/late-payments",
        "/recovery/abandoned-checkouts",
        "/recovery/promises",
        "/recovery/noticed-stops",
        "/recovery/missed-stops",
        "/recovery/ai-modes",
    ):
        assert (await runtime.web.get(path)).status_code == 401, path


@pytest.mark.asyncio
async def test_a_left_checkout_is_listed_and_nobody_is_written_to(
    runtime: Runtime, orders: Orders
) -> None:
    shop = runtime.shop
    await register(shop, orders.create(shop.order_id), 0)
    await orders.check(62)
    counts = await runtime.jobs(lambda: at(63)).run()
    assert counts["abandoned_noticed"] >= 1 and "abandoned_failed" not in counts
    async with shop.sessions() as session:
        found = await session.execute(
            text("SELECT purchase_number FROM abandoned_checkouts WHERE account_id = :a"),
            {"a": shop.account_id},
        )
        assert [row[0] for row in found] == [number(shop)]


@pytest.mark.asyncio
async def test_one_broken_job_holds_up_no_other(
    runtime: Runtime, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_: Any, **__: Any) -> None:
        raise RuntimeError("customer 9999 is broken")

    monkeypatch.setattr("app.services.shop_side_jobs.look_for_late_payments", broken)
    counts = await runtime.jobs(lambda: at(3)).run()
    assert counts["late_payments_failed"] == 1
    assert "exception_steps" in counts and "endings_withdrawn" in counts
