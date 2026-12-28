"""Promises, the guard, MCP, notices and AI modes with every process running (A4, A5).

Everything new is switched on here. Razorpay and the e-mail server are stand-ins on this computer,
no message of a customer goes to a model, and explanations of failures are saved answers.
"""

import asyncio
import json
import re
import threading
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import httpx2
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.api.guard_mcp import MCP_PATH
from app.api.routes.customer_messages import message_signature
from tests.test_approval_notice_email import MailServer
from tests.test_shop_acceptance_integration import ASKS, SETTINGS, World, own_database, sql
from tests.test_whole_way_integration import ACCOUNT, EARLIER, SHARED, wait_for, whole_product

OPERATOR = SETTINGS["RECOVERY_OPERATOR_ACCESS_TOKEN"]
AGENT_SECRET, NOTICE_KEY = "g" * 40, "n" * 40
EMAIL_KEY = "re_" + "e" * 40
PAGE = "https://ops.example/approvals"


@pytest.fixture(scope="module")
def mail() -> Iterator[MailServer]:
    found = MailServer()
    threading.Thread(target=found.server.serve_forever, daemon=True).start()
    yield found
    found.server.shutdown()
    found.server.server_close()


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory, mail: MailServer) -> Iterator[World]:
    with (
        own_database() as copy,
        whole_product(
            copy,
            tmp_path_factory.mktemp("runtime"),
            hosts={"mail.example": mail.server.server_address[1]},
            **SETTINGS,
            EXCEPTION_SHADOW_ENABLED="true",
            ABANDONED_CHECKOUT_ENABLED="true",
            APPROVAL_NOTICES_ENABLED="true",
            APPROVAL_NOTICE_KEY=NOTICE_KEY,
            APPROVAL_NOTICE_PAGE_URL=PAGE,
            APPROVAL_NOTICE_TRANSPORT="email",
            APPROVAL_NOTICE_EMAIL_KEY=EMAIL_KEY,
            APPROVAL_NOTICE_EMAIL_SERVER="https://mail.example",
            APPROVAL_NOTICE_EMAIL_FROM="ReclaimRail <notices@shop.example>",
            APPROVAL_NOTICE_EMAIL_TO="asha@shop.example",
            PAYMENT_DIAGNOSIS_MODEL="recorded",
            COLLECT_GUARD_ENABLED="true",
            COLLECT_GUARD_MCP_ENABLED="true",
            COLLECT_GUARD_MCP_TOKENS=json.dumps({ACCOUNT: AGENT_SECRET}),
            PAYMENT_PROMISES_ENABLED="true",
            RECOVERY_APPROVAL_THRESHOLD_MINOR="1000000",
        ) as everything,
    ):
        yield World(everything, copy.url)


def signed(world: World, path: str, **said: Any) -> httpx2.Response:
    body, stamp = json.dumps(said).encode(), str(int(datetime.now(UTC).timestamp()))
    return httpx2.post(
        f"{world.all.url('webhook')}{path}",
        content=body,
        headers={
            "X-ReclaimRail-Account": ACCOUNT,
            "X-ReclaimRail-Timestamp": stamp,
            "X-ReclaimRail-Signature": message_signature(
                SHARED, account_id=ACCOUNT, timestamp=stamp, body=body
            ),
        },
        trust_env=False,
    )


def act(world: World, path: str, **said: Any) -> httpx2.Response:
    return httpx2.post(
        f"{world.all.url('api')}{path}",
        json=said,
        headers={"X-ReclaimRail-Operator-Token": OPERATOR},
        trust_env=False,
    )


def by_mcp(world: World, tool: str, secret: str = AGENT_SECRET, **said: Any) -> dict[str, Any]:
    """With the client of the package itself, as an agent does it."""

    async def run() -> dict[str, Any]:
        async with (
            httpx2.AsyncClient(
                headers={"Authorization": f"Bearer {secret}"}, trust_env=False
            ) as http,
            streamable_http_client(
                f"{world.all.url('webhook')}{MCP_PATH}", http_client=http
            ) as streams,
            ClientSession(streams[0], streams[1]) as session,
        ):
            await session.initialize()
            found = await session.call_tool(tool, said)
            assert found.structured_content is not None
            return dict(found.structured_content)

    return asyncio.run(run())


def test_an_agent_asks_both_ways_and_an_ended_purchase_is_never_allowed(world: World) -> None:
    customer = world.bought_and_failed(contact=False)
    asked = {"order_id": customer.order_id, "intended_action": "charge", "agent": "voice"}
    first = signed(world, "/guard/v1/collect-check", **asked)
    assert first.status_code == 200 and first.json()["visibility"] == "known_orders_only"
    # The payment is stored a moment after Razorpay's notice was taken.
    wait_for(
        "the truth about this purchase",
        lambda: by_mcp(world, "get_purchase_truth", order_id=customer.order_id)["available"],
    )

    assert customer.press("cancel").status_code == 303
    wait_for(
        "the report",
        lambda: sql(
            world.database,
            "SELECT 1 FROM purchase_status_reports AS r JOIN merchant_order_registrations AS o "
            "ON o.merchant_reference = r.purchase_number WHERE o.provider_order_id = :o",
            o=customer.order_id,
        ),
    )
    for answer in (
        signed(world, "/guard/v1/collect-check", **asked).json(),
        by_mcp(world, "may_i_collect", **asked),
    ):
        assert (answer["verdict"], answer["reason"]) == ("deny", "shop_ended_the_purchase")
    # A process that starts again finds everything.
    world.all.processes.kill("webhook")
    world.all.processes.start("webhook")

    def again() -> dict[str, Any] | None:
        try:
            return dict(signed(world, "/guard/v1/collect-check", **asked).json())
        except httpx2.TransportError:
            return None

    assert (wait_for("the guard again", again))["reason"] == "shop_ended_the_purchase"


def test_a_named_day_holds_the_address_until_a_person_decides(world: World) -> None:
    # A case is opened five seconds after a failure at the earliest. The message is faster.
    customer = world.bought_and_failed()
    wait_for(
        "the stored message",
        lambda: (
            signed(
                world,
                "/merchant/customer-messages",
                message_id=f"m-{customer.number}",
                order_id=customer.order_id,
                channel="sms",
                text="I will pay tomorrow",
                sent_at=datetime.now(UTC).isoformat(),
            ).status_code
            == 202
        ),
    )
    world.one_whole_round()
    assert customer.rows("addresses") == [] and ASKS not in customer.text

    (promise,) = [
        item
        for item in world.all.ask("/recovery/promises")["promises"]
        if customer.order_id in json.dumps(item) or item["text"] == "I will pay tomorrow"
    ]
    assert promise["state"] == "needs_person"
    decided = act(
        world,
        f"/recovery/promises/{promise['promise_id']}/decision",
        account_id=ACCOUNT,
        expected_version=promise["version"],
        operator_id="asha",
        day=None,
    )
    assert (decided.status_code, decided.json()["state"]) == (200, "refused"), decided.text
    wait_for("the address after the decision", lambda: ASKS in customer.text)


def test_a_notice_opens_one_question_and_its_answer_is_carried_out(
    world: World, mail: MailServer
) -> None:
    """The link comes out of the one e-mail that the worker sent to the stand-in."""
    customer = world.bought_and_failed(product="saree")
    (notice,) = wait_for(
        "the notice",
        lambda: sql(
            world.database,
            "SELECT notice_id, tries FROM approval_notices WHERE state = 'sent'",
        ),
        90,
    )
    assert notice["tries"] == 1 and len(mail.heard) == 1
    ((name, written),) = mail.sent.items()
    assert name == f"approval-notice/{notice['notice_id']}"
    assert written["to"] == ["asha@shop.example"]
    ((_, token),) = re.findall(r"(https://ops\.example/approvals)#(\S+)", written["text"])
    assert ASKS not in customer.text, "a notice approves nothing"
    path = "/recovery/approval-notices"
    opened = act(world, f"{path}/open", token=token)
    assert opened.json()["answer"] == "open", opened.text
    said = {"token": token, "decision": "approve", "reviewer_id": "asha", "reason": "Looks right"}
    taken = act(world, f"{path}/decide", **said)
    assert taken.status_code == 200, taken.text
    wait_for("the approved address", lambda: ASKS in customer.text)
    # The link is used up, whatever is asked with it.
    assert act(world, f"{path}/open", token=token).json()["answer"] == "already_used"
    refused = act(world, f"{path}/decide", **said | {"decision": "reject"})
    assert refused.status_code in {200, 409}
    assert refused.json().get("answer") != "taken"
    assert len(customer.rows("addresses")) == 1


def test_a_shop_turns_saved_explanations_on_and_off_while_running(world: World) -> None:
    """Every look of every worker asks for the mode. The rules explain in each of them."""

    def fails() -> str:
        """Twice, because one try alone is never a question for a model."""
        customer = world.buys()
        for age, reason in ((EARLIER + 300, "incorrect_otp"), (EARLIER, "authentication_failed")):
            customer.pays("failed", age=age, method="card", reason={"error_reason": reason})
        return customer.order_id

    def explained(order_id: str) -> list[dict[str, Any]]:
        """What the rules leave open, and beside it what a model said about it."""
        return sql(
            world.database,
            "SELECT d.causes, h.provider, a.mode, a.mode_version FROM failure_diagnoses d "
            "JOIN payment_attempts p ON p.purchase_id = d.purchase_id "
            "LEFT JOIN failure_hypotheses h ON h.diagnosis_id = d.id "
            "LEFT JOIN ai_part_answers a ON a.call_id LIKE '%' || h.id::text "
            "WHERE p.provider_order_id = :order_id AND jsonb_array_length(d.causes) > 1",
            order_id=order_id,
        )

    def turn(mode: str, version: int) -> None:
        answer = act(
            world,
            "/recovery/ai-modes/failure_explanation",
            account_id=ACCOUNT,
            expected_version=version,
            mode=mode,
            operator_id="asha",
            reason="A test of saved answers",
        )
        assert answer.status_code == 200, answer.text

    def by_rules_alone(order_id: str) -> None:
        wait_for("the rules", lambda: explained(order_id))
        world.one_whole_round()
        assert all(row["provider"] is None for row in explained(order_id))

    by_rules_alone(fails())
    turn("recorded", 0)
    order_id = fails()
    rows = wait_for(
        "the noted answer",
        lambda: [row for row in explained(order_id) if row["mode"] is not None],
        60,
    )
    assert {(row["provider"], row["mode"], row["mode_version"]) for row in rows} == {
        ("recorded", "recorded", 1)
    }
    turn("off", 1)
    by_rules_alone(fails())
    health = world.all.ask("/health/workers")
    (counts,) = [
        worker["metrics"]
        for worker in health["workers"]
        if "explanations_while_off" in json.dumps(worker)
    ]
    assert counts["explanations_while_off"] == 0


def test_the_workers_say_what_they_did(world: World) -> None:
    # The slow jobs have run once by now. Their numbers stay until they run again (T-111).
    text = json.dumps(world.all.ask("/health/workers"))
    assert "endings_withdrawn" in text and "exception_steps" in text
    world.all.processes.check()
