"""Promises, the guard, MCP and notices with every process of the product running (A4).

Everything new is switched on here. Razorpay is a stand-in on this computer, the notice goes to the
simulated transport, and no message of a customer goes to a model.
"""

import asyncio
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import httpx2
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.api.guard_mcp import MCP_PATH
from app.api.routes.customer_messages import message_signature
from app.services.approval_notice_service import NoticeRules
from tests.test_shop_acceptance_integration import ASKS, SETTINGS, World, own_database, sql
from tests.test_whole_way_integration import ACCOUNT, SHARED, wait_for, whole_product

OPERATOR = SETTINGS["RECOVERY_OPERATOR_ACCESS_TOKEN"]
AGENT_SECRET, NOTICE_KEY = "g" * 40, "n" * 40
PAGE = "https://ops.example/approvals"


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> Iterator[World]:
    with (
        own_database() as copy,
        whole_product(
            copy,
            tmp_path_factory.mktemp("runtime"),
            **SETTINGS,
            EXCEPTION_SHADOW_ENABLED="true",
            ABANDONED_CHECKOUT_ENABLED="true",
            APPROVAL_NOTICES_ENABLED="true",
            APPROVAL_NOTICE_KEY=NOTICE_KEY,
            APPROVAL_NOTICE_PAGE_URL=PAGE,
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


def test_a_notice_opens_one_question_and_its_answer_is_carried_out(world: World) -> None:
    customer = world.bought_and_failed(product="saree")
    (notice,) = wait_for(
        "the notice",
        lambda: sql(
            world.database,
            "SELECT notice_id, approval_id FROM approval_notices WHERE state = 'sent'",
        ),
    )
    token = NoticeRules(key=NOTICE_KEY, page_url=PAGE).token(UUID(str(notice["notice_id"])))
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


def test_the_workers_say_what_they_did(world: World) -> None:
    # The slow jobs have run once by now. Their numbers stay until they run again (T-111).
    text = json.dumps(world.all.ask("/health/workers"))
    assert "endings_withdrawn" in text and "exception_steps" in text
    world.all.processes.check()
