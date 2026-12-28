"""The six key scenarios of P23-06, replayed with the real services and a simulated Razorpay.

Development evidence for Stage 2.7. No network, no Razorpay, no AI, no measured purchase.
Each replay writes what happened to ``evidence/<name>.json``, bad endings included.
"""

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
import pytest_asyncio
from sqlalchemy import func, select

from app.db.models.recovery import RecoveryAuditEvent
from app.db.models.webhook import WebhookEvent
from app.integrations.razorpay.payment_links import (
    RazorpayPaymentLink,
    RazorpayPaymentLinkProviderError,
    RazorpayPaymentLinkRequest,
)
from app.integrations.razorpay.webhooks import RazorpayWebhookEnvelope
from app.services.payment_truth_reconciliation import _reconcile_one
from app.services.payment_webhook_processor import process_canonical_payment_webhook
from app.services.recovery_action_executor import (
    RecoveryActionNotExecutableError,
    RecoveryActionProviderFailure,
    complete_recovery_payment_link_action,
    prepare_recovery_payment_link_action,
)
from app.services.recovery_audit_store import verify_persisted_recovery_audit_chain
from app.services.recovery_case_service import RecoveryCaseCreationDisposition
from app.services.recovery_invariant_monitor import find_invariant_violations
from app.services.recovery_outcome_batch import record_double_payments
from app.services.webhook_ingestion import ingest_verified_webhook
from tests.money_check import no_difference
from tests.test_purchase_recovery_integration import AMOUNT, Shop, at, order_payments, shop
from tests.test_recovery_reminder_integration import Razorpay, razorpay
from tests.test_safe_core_integration import (
    UNCERTAIN,
    approval_of,
    approve,
    ledger,
    lose_answer,
    outcome_of_sending,
    run_worker,
    waiting_for_approval,
)

__all__ = ["razorpay", "shop"]
pytestmark = pytest.mark.asyncio
EVIDENCE = Path(__file__).parent / "evidence"


@dataclass
class Replay:
    """Notes what happened, then stores the case history next to it."""

    shop: Shop
    name: str = ""
    steps: list[str] = field(default_factory=list)
    messages: int | None = None

    def step(self, minute: float, text: str) -> None:
        self.steps.append(f"{minute:g} min: {text}")

    async def close(self, name: str, case_id: UUID | None, minute: float) -> dict[str, Any]:
        shop = self.shop
        case = None if case_id is None else await shop.case(case_id)
        async with shop.sessions() as session:
            events = (
                await session.scalars(
                    select(RecoveryAuditEvent)
                    .where(RecoveryAuditEvent.recovery_case_id == case_id)
                    .order_by(RecoveryAuditEvent.sequence_number)
                )
            ).all()
            chain = None
            if case_id is not None:
                checked = await verify_persisted_recovery_audit_chain(
                    session, recovery_case_id=case_id
                )
                chain = checked.valid
            broken = [
                item
                for item in await find_invariant_violations(session, checked_at=at(minute))
                if shop.account_id in repr(item) or (case_id and str(case_id) in repr(item))
            ]
        purchase = await shop.purchase()
        result: dict[str, Any] = {
            "label": "simulated Razorpay, real services, development only",
            "steps": self.steps,
            "end": {
                "purchase": purchase.status,
                "paid_source": purchase.paid_source,
                "possible_double_payment": purchase.possible_double_payment_at is not None,
                "case": case and case.status,
                "case_reason": case and case.close_reason,
                "links": [link["status"] for link in shop.links.links.values()],
                "razorpay_link_calls": shop.links.calls,
                "ledger": await ledger(shop),
            },
            "case_history": [[item.sequence_number, item.event_type] for item in events],
            "case_history_hashes_valid": chain,
            "last_history_hash": events[-1].event_hash if events else None,
            "rule_monitor_problems": len(broken),
            "recovery_receipt": "not implemented (F-28, Stage 4)",
        }
        if self.messages is not None:
            result["end"]["messages_sent"] = self.messages
        # Hashes contain random test IDs, so only their presence is stored.
        result["last_history_hash"] = result["last_history_hash"] is not None
        EVIDENCE.mkdir(exist_ok=True)
        (EVIDENCE / f"{name}.json").write_text(json.dumps(result, indent=1) + "\n")
        assert chain is not False
        assert broken == []
        # Said beside the evidence and not in it: the saved files stay as they are.
        await no_difference(shop, minute)
        end: dict[str, Any] = result["end"]
        return end


@pytest_asyncio.fixture
async def replay(shop: Shop) -> AsyncIterator[Replay]:  # noqa: F811
    yield Replay(shop)


@pytest.mark.parametrize("ending", ["recovered", "paid twice"])
async def test_1_failed_payment_to_confirmed_recovery(
    razorpay: Razorpay,  # noqa: F811
    ending: str,
) -> None:
    shop, replay = razorpay.shop, Replay(razorpay.shop)
    case_id = await razorpay.link_is_ready()
    replay.step(0, "payment failed for a definite reason; one case, one link")
    assert (await razorpay.messages(3)).succeeded == 1
    replay.step(3, "Razorpay asked again, then one message with the link")
    replay.messages = len(razorpay.sent)
    shop.links.pay(shop.payment_id("link"))
    link_order = f"order_link_{shop.order_id[-20:]}"
    async with shop.sessions() as session:
        link_action = await session.scalar(
            select(RecoveryAuditEvent.recovery_action_id).where(
                RecoveryAuditEvent.recovery_case_id == case_id,
                RecoveryAuditEvent.event_type == "action.payment_link.succeeded",
            )
        )
    assert link_action is not None
    replay.step(5, "customer pays the link; nothing is claimed before Razorpay confirms it")
    assert "recovered" not in await ledger(shop)
    assert await shop.reconcile(case_id, link_action, 6) == "recovered"
    await shop.webhook("link", "captured", 5, order_id=link_order)
    replay.step(6, "Razorpay's link shows the payment; the outcome is stored once")
    if ending == "recovered":
        end = await replay.close("1-recovered", case_id, 7)
        assert end["ledger"] == {"recovered": AMOUNT}
        return
    await shop.webhook("a", "captured", 300)
    replay.step(300, "the first payment succeeds after all: two payments")
    assert await record_double_payments(shop.sessions, reference_time=at(301), batch_size=100) == 1
    end = await replay.close("1-bad-ending-paid-twice", case_id, 302)
    assert end["possible_double_payment"] is True
    assert "recovered" not in end["ledger"]


@pytest.mark.parametrize("answer", ["captured", "never", "too late"])
async def test_2_timeout_at_the_customer_but_razorpay_has_the_money(
    replay: Replay, answer: str
) -> None:
    shop = replay.shop
    await shop.webhook("a", "failed", 0, extra=dict(UNCERTAIN))
    replay.step(0, "the customer saw a timeout; Razorpay reports an uncertain failure")
    case_id = (await shop.open_case("a", 1)).recovery_case
    assert case_id is not None
    plan = await shop.replan(case_id.id, 2)
    kinds = {action.action_type for action in plan.actions}
    assert "create_payment_link" not in kinds
    replay.step(2, f"plan: {', '.join(sorted(kinds))}; no second payment is asked for")
    if answer == "captured":
        attempt = await shop.attempt("a")
        async with shop.sessions() as session:
            await _reconcile_one(
                session,
                attempt_id=attempt.id,
                provider=order_payments(shop, [("a", "captured", 0)]),
                reference_time=at(10),
            )
        replay.step(10, "our own check finds the money at Razorpay, although no webhook came")
        assert await shop.guard_finds(case_id.id, 11)
        await shop.guard(case_id.id, 11)
        end = await replay.close("2-captured", case_id.id, 12)
        assert (end["purchase"], end["links"]) == ("paid", [])
        assert "recovered" not in end["ledger"]
        return
    late = await shop.replan(case_id.id, 24 * 60 + 5)
    kinds = {action.action_type for action in late.actions}
    replay.step(24 * 60 + 5, f"no answer for 24 hours: {', '.join(sorted(kinds))}")
    assert kinds == {"escalate"} or "create_payment_link" in kinds
    assert shop.links.calls == []
    if answer == "never":
        await replay.close("2-bad-ending-nobody-knows", case_id.id, 24 * 60 + 6)
        return
    await shop.webhook("a", "captured", 24 * 60 + 10)
    replay.step(24 * 60 + 10, "the money shows up after the wait; the case closes")
    assert await shop.guard_finds(case_id.id, 24 * 60 + 11)
    await shop.guard(case_id.id, 24 * 60 + 11)
    end = await replay.close("2-captured-after-the-wait", case_id.id, 24 * 60 + 12)
    assert end["links"] == []


@pytest.mark.parametrize("moment", ["before the link", "after the link", "after the link was paid"])
async def test_3_late_success_ends_an_approved_recovery(replay: Replay, moment: str) -> None:
    shop = replay.shop
    case_id, action_id = await waiting_for_approval(shop)
    await approve(shop, action_id, 3)
    replay.step(3, "a person approved the link")
    if moment != "before the link":
        await outcome_of_sending(shop, action_id, 3.5)
        replay.step(3.5, "the link exists")
    if moment == "after the link was paid":
        shop.links.pay(shop.payment_id("link"))
        replay.step(3.8, "the customer pays the link")
    await shop.webhook("a", "authorized", 4)
    replay.step(4, "the first payment is authorized late")
    if moment == "before the link":
        try:
            await outcome_of_sending(shop, action_id, 4.5)
        except RecoveryActionNotExecutableError:
            replay.step(4.5, "the worker refuses: the approval no longer fits the facts")
        assert shop.links.calls == []
    # A withdrawn case is no longer due. Both answers are looked at below.
    if await shop.guard_finds(case_id, 5):
        replay.step(5, f"guard: {(await shop.guard(case_id, 5)).value}")
    approval = await approval_of(shop, action_id)
    replay.step(5, f"approval: {approval.status}")
    end = await replay.close(f"3-{moment.replace(' ', '-')}", case_id, 6)
    if moment == "before the link":
        assert (end["links"], approval.status) == ([], "invalidated")
    elif moment == "after the link":
        assert end["links"] == ["cancelled"]
    else:
        assert end["possible_double_payment"] is True
        assert "recovered" not in end["ledger"]


async def test_4_repeated_late_and_swapped_webhooks(replay: Replay) -> None:
    shop = replay.shop

    async def deliver(state: str, happened: float, event: str, arrives: float) -> tuple[bool, str]:
        entity: dict[str, object] = {
            "id": shop.payment_id("a"),
            "entity": "payment",
            "amount": AMOUNT,
            "currency": "INR",
            "status": state,
            "order_id": shop.order_id,
            "method": "upi",
            "created_at": int(at(0).timestamp()),
        }
        if state == "failed":
            entity |= {"error_code": "BAD_REQUEST_ERROR", "error_reason": "incorrect_pin"}
        envelope = RazorpayWebhookEnvelope(
            entity="event",
            account_id=shop.account_id,
            event=f"payment.{state}",
            contains=["payment"],
            payload={"payment": {"entity": entity}},
            created_at=int(at(happened).timestamp()),
        )
        async with shop.sessions.begin() as session:
            stored = await ingest_verified_webhook(
                session,
                provider_event_id=f"evt_{event}_{shop.order_id[-20:]}",
                signature="a" * 64,
                raw_body=envelope.model_dump_json().encode(),
                envelope=envelope,
            )
        async with shop.sessions.begin() as session:
            done = await process_canonical_payment_webhook(
                session, stored.canonical_event_id, processed_at=at(arrives)
            )
        return stored.duplicate, done.disposition.value

    captured = await deliver("captured", 2, "captured", 3)
    replay.step(3, f"'captured' arrives first: {captured[1]}")
    failed = await deliver("failed", 0, "failed", 5)
    replay.step(5, f"the older 'failed' arrives after it: {failed[1]}")
    again = [await deliver("captured", 2, "captured", 6 + n) for n in range(3)]
    replay.step(8, f"'captured' comes three more times: {sorted({item[1] for item in again})}")
    assert (captured[0], failed[0]) == (False, False)
    assert all(item == (True, "duplicate") for item in again)
    assert (await shop.attempt("a")).current_state == "captured"
    result = await shop.open_case("a", 9)
    assert result.disposition is RecoveryCaseCreationDisposition.INELIGIBLE
    replay.step(9, "no recovery case is opened")
    async with shop.sessions() as session:
        events = await session.scalar(
            select(func.count())
            .select_from(WebhookEvent)
            .where(WebhookEvent.account_id == shop.account_id)
        )
    assert events == 2
    end = await replay.close("4-webhooks", None, 10)
    assert (end["purchase"], end["ledger"]) == ("paid", {})


@pytest.mark.parametrize("problem", ["429 twice", "503 without a link", "429 for a day"])
async def test_5_razorpay_is_busy_or_broken(replay: Replay, problem: str) -> None:
    shop, code = replay.shop, int(problem[:3])
    case_id = await shop.failed_case()
    action_id = await shop.plan(case_id)
    working, asked = shop.links.create_payment_link, []

    async def broken(request: RazorpayPaymentLinkRequest) -> RazorpayPaymentLink:
        asked.append(request.reference_id)
        if problem == "429 twice" and len(asked) > 2:
            return await working(request)
        raise RazorpayPaymentLinkProviderError("busy", retryable=True, status_code=code)

    shop.links.create_payment_link = broken  # type: ignore[method-assign]
    with pytest.raises(RecoveryActionProviderFailure):
        await shop.send_link(action_id)
    replay.step(3, f"Razorpay answers {code}: {(await shop.action(action_id)).status}")
    last = 26 * 60 if problem == "429 for a day" else 90
    for minute in range(4, last, 5 if last > 90 else 1):
        await run_worker(shop, minute)
    action, case = await shop.action(action_id), await shop.case(case_id)
    replay.step(last, f"{len(asked)} requests, all with one reference; action {action.status}")
    if problem == "429 for a day":
        replay.step(last, f"no more tries, case '{case.status}': a person decides")
    assert len(set(asked)) == 1
    end = await replay.close(f"5-{problem.replace(' ', '-')}", case_id, last)
    if problem == "429 twice":
        assert (len(asked), action.status, len(end["links"])) == (3, "succeeded", 1)
    elif code == 503:
        assert (len(asked), end["links"], case.status) == (1, [], "escalated")
    else:
        # Three tries and a silent end in the frozen product (branch stage2/recovery-benchmark,
        # and this file at da739bf). Since DEC-095: nine tries in six hours, then a person.
        assert (len(asked), action.status, case.status) == (9, "failed", "escalated")
        assert end["links"] == []


@pytest.mark.parametrize(
    "ending", ["answer lost", "killed before saving", "customer paid meanwhile"]
)
async def test_6_razorpay_made_the_link_and_the_program_stopped(
    replay: Replay, ending: str
) -> None:
    shop = replay.shop
    if ending == "killed before saving":
        case_id = await shop.failed_case()
        action_id = await shop.plan(case_id)
        async with shop.sessions.begin() as session:
            prepared = (
                await prepare_recovery_payment_link_action(
                    session, action_id=action_id, executed_at=at(3)
                )
            ).prepared
        assert prepared is not None
        link = await shop.links.create_payment_link(prepared.request)
        with pytest.raises(RuntimeError):
            async with shop.sessions.begin() as session:
                await complete_recovery_payment_link_action(
                    session,
                    prepared=prepared,
                    payment_link=link,
                    recovered_existing_link=False,
                    completed_at=at(3.1),
                )
                raise RuntimeError("killed")
    else:
        case_id, action_id = await lose_answer(shop, link_was_created=True)
    replay.step(3, f"Razorpay made the link; {ending}")
    if ending == "customer paid meanwhile":
        await shop.webhook("b", "captured", 3.5)
        replay.step(3.5, "the customer pays with another try")
    for minute in range(4, 40):
        await run_worker(shop, minute)
        if await shop.guard_finds(case_id, minute):
            replay.step(minute, f"guard: {(await shop.guard(case_id, minute)).value}")
    replay.step(40, f"action {(await shop.action(action_id)).status}")
    end = await replay.close(f"6-{ending.replace(' ', '-')}", case_id, 41)
    assert shop.links.calls.count("create") == 1
    assert end["links"] == ["cancelled" if ending == "customer paid meanwhile" else "created"]
