"""The whole way again with diagnosis, outages, draw and choice switched on (A3).

All processes really run. Razorpay is a stand-in on this computer, its notices of outages are made
up, and no model is asked. The fixed rule carries out every step.
"""

import asyncio
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.simulated_razorpay import signature_of
from tests.test_migration_upgrade_integration import Copy, copy
from tests.test_whole_way_integration import (
    ACCOUNT,
    EARLIER,
    WEBHOOK_SECRET,
    Everything,
    wait_for,
    whole_product,
)

__all__ = ["copy"]

INTELLIGENT = {
    "SHADOW_DIAGNOSIS_ENABLED": "true",
    "SHADOW_LEARNING_ENABLED": "true",
    "LEARNING_DRAW_KEY": "d" * 40,
    "PROVIDER_OUTAGE_PAUSE_ENABLED": "true",
    # Only faster. The waits after a payment stay as they are.
    "RECOVERY_INCIDENT_RECHECK_DELAY_SECONDS": "45",
    "PAYMENT_LAB_RECOVERY_CLAIM_TIMEOUT_SECONDS": "10",
}
AT_HDFC = {"method": "netbanking", "bank": "HDFC"}


@pytest.fixture
def world(copy: Copy, tmp_path: Path) -> Iterator[Everything]:
    with whole_product(copy, tmp_path, **INTELLIGENT) as found:
        yield found


def rows(copy: Copy, statement: str) -> list[dict[str, Any]]:
    async def read() -> list[dict[str, Any]]:
        engine = create_async_engine(copy.url)
        try:
            async with engine.begin() as connection:
                found = await connection.execute(text(statement))
                return [dict(row) for row in found.mappings()] if found.returns_rows else []
        finally:
            await engine.dispose()

    return asyncio.run(read())


def buy(world: Everything, **paid_with: str) -> tuple[str, str, tuple[dict[str, str], bytes]]:
    """A customer buys and agrees to a message, and the payment fails for good."""
    known = set(world.razorpay.orders)
    page = world.shop.post("/orders", data={"contact": "yes"}).headers["Location"]
    (order_id,) = set(world.razorpay.orders) - known
    world.razorpay.orders[order_id]["created_at"] -= EARLIER
    failed = world.razorpay.pay(order_id, "failed", age=EARLIER, **paid_with)
    notice = world.razorpay.notice(failed, "failed", ACCOUNT, WEBHOOK_SECRET, age=EARLIER)
    return page, order_id, notice


def outage(world: Everything, status: str, begun: int) -> tuple[dict[str, str], bytes]:
    return world.razorpay.downtime_notice(status, ACCOUNT, WEBHOOK_SECRET, begun=begun)


def newest_decision(world: Everything) -> dict[str, Any] | None:
    cases = world.ask("/recovery/dashboard/cases")["items"]
    if not cases:
        return None
    case_id = cases[0]["recovery_case_id"]
    found = world.ask(f"/recovery/dashboard/cases/{case_id}/decisions")["decisions"]
    return found[0] | {"case_id": case_id} if found else None


def decided(world: Everything, intervention: str) -> dict[str, Any] | None:
    found = newest_decision(world)
    return found if found is not None and found["intervention"] == intervention else None


def test_an_outage_holds_the_step_back_and_its_end_lets_it_go(
    world: Everything, copy: Copy
) -> None:
    razorpay, begun = world.razorpay, int(time.time()) - EARLIER - 60
    # Razorpay says that the bank is down, twice, and then the customer's payment there fails.
    started = outage(world, "started", begun)
    assert {world.notify(started), world.notify(started)} <= {200, 202}
    wait_for("the stored outage", lambda: rows(copy, "SELECT id FROM provider_downtimes"))
    page, order_id, failed = buy(world, **AT_HDFC)
    assert world.notify(failed) in {200, 202}

    paused = wait_for("the pause", lambda: decided(world, "pause_recovery"))
    case_id = paused["case_id"]
    (told,) = paused["verified_facts"]["outages"]
    assert told["source"] == "provider_test_mode" and told["evidence_id"] in paused["evidence_ids"]
    (look,) = world.ask(f"/recovery/dashboard/cases/{case_id}/looks")
    assert (look["diagnosis"], look["outage_pauses"], look["strategy"]) == (
        "fresh",
        True,
        "not_eligible",
    )
    assert look["plan_exists"] and look["decided_by"] == "fixed_rule"
    assert "Complete payment" not in world.shop.get(page).text

    # The bank works again. The end arrives before a late repeat of the beginning.
    ended_at = time.monotonic()
    assert world.notify(outage(world, "resolved", begun)) in {200, 202}
    assert world.notify(started) in {200, 202}
    wait_for("another decision", lambda: decided(world, "suggest_recovery_link"))
    assert time.monotonic() - ended_at < 60, "a decision changes within 60 seconds"

    # The next look at the case plans the step of the fixed rule, and only now it is drawn.
    wait_for("the address", lambda: "Complete payment" in world.shop.get(page).text, 120)
    looks = world.ask(f"/recovery/dashboard/cases/{case_id}/looks")
    assert (looks[0]["strategy"], looks[0]["outage_pauses"]) in {
        ("drawn", False),
        ("drawn_before", False),
    }
    assert looks[0]["options"] == ["original_order/none/first_allowed", "no_contact"]
    (choice,) = rows(copy, "SELECT * FROM strategy_choices")
    (group,) = rows(copy, "SELECT * FROM experiment_assignments")
    assert (choice["in_force"], group["in_force"], group["arm"]) == (False, False, "contacted")
    assert choice["drawn"] == choice["fixed_option"] == "original_order/none/first_allowed"
    (action,) = rows(
        copy, "SELECT * FROM recovery_actions WHERE action_type = 'resume_original_order'"
    )
    assert group["assigned_at"] <= action["created_at"], "drawn before anybody was treated"

    # The customer pays on the same order. The events come twice and in the wrong order.
    token = world.shop_rows("orders")[0]["pay_url"].rsplit("/", 1)[1]
    assert world.page("open", token=token).json()["answer"] == "open"
    paid = razorpay.pay(order_id, "captured", **AT_HDFC)
    world.page(
        "report",
        token=token,
        razorpay_payment_id=paid["id"],
        razorpay_signature=signature_of(order_id, paid["id"]),
    )
    events = [
        razorpay.notice(paid, status, ACCOUNT, WEBHOOK_SECRET)
        for status in ("captured", "authorized")
    ]
    for event in [*events, failed, *events]:
        assert world.notify(event) in {200, 202}
    (delivered,) = wait_for("the delivery", lambda: world.shop_rows("fulfilments"))
    assert (delivered["because"], delivered["payment_id"]) == ("reported_by_address", paid["id"])
    amount = razorpay.orders[order_id]["amount"]
    assert wait_for("the ledger", lambda: world.amounts()["recovered"]) == [amount]
    assert len(rows(copy, "SELECT id FROM recovery_credits")) == 1
    receipts = world.ask("/recovery/dashboard/receipts", recovery_case_id=case_id)["receipts"]
    (newest,) = [item for item in receipts if item["superseded_at"] is None]

    # The shop gives the money back. The credit stays one, and the records say so.
    refund = razorpay.notice(razorpay.refund(paid["id"]), "refunded", ACCOUNT, WEBHOOK_SECRET)
    assert {world.notify(refund), world.notify(refund)} <= {200, 202}
    wait_for(
        "the refund",
        lambda: rows(
            copy,
            "SELECT id FROM payment_attempts WHERE current_state = 'refunded' "
            f"AND amount_refunded_minor = {amount}",
        ),
    )

    def after_refund() -> list[dict[str, Any]]:
        found = world.ask("/recovery/dashboard/receipts", recovery_case_id=case_id)["receipts"]
        return [
            item for item in found if item["superseded_at"] is None and item["id"] != newest["id"]
        ]

    assert wait_for("a new receipt", after_refund)
    assert len(rows(copy, "SELECT id FROM recovery_credits")) == 1
    assert world.shop_rows("fulfilments") == [delivered]

    # A second later the refund has failed. The money is with the shop again: in the ledger, on
    # the page of the case, and once.
    def everything_begun() -> dict[str, list[dict[str, Any]]]:
        return {
            table: rows(copy, f"SELECT id FROM {table} ORDER BY id")  # noqa: S608
            for table in (
                "recovery_cases",
                "recovery_actions",
                "recovery_approvals",
                "resume_sessions",
                "recovery_credits",
            )
        }

    wait_for("the money leaves the ledger", lambda: world.amounts()["recovered"] == [])
    begun = everything_begun()
    time.sleep(1.1)
    for status in ("failed", "failed", "created"):
        about = razorpay.refund_notice(
            paid["id"], status, ACCOUNT, WEBHOOK_SECRET, refund_id="rfnd_whole_way"
        )
        assert world.notify(about) in {200, 202}
    wait_for("the money is back", lambda: world.amounts()["recovered"] == [amount], 120)
    (payment,) = [
        item
        for item in world.ask(f"/recovery/dashboard/cases/{case_id}/purchase")["attempts"]
        if item["provider_payment_id"] == paid["id"]
    ]
    assert (payment["state"], payment["refunded_minor"]) == ("captured", 0)
    assert len(rows(copy, "SELECT id FROM recovery_credits")) == 1
    assert everything_begun() == begun
    assert world.shop_rows("fulfilments") == [delivered]

    # What the shadow can say: one customer is followed, and nobody was left alone.
    measured = world.ask("/recovery/dashboard/commercial-measurement")
    shadow = measured["measurement"]["shadow"]
    assert (shadow["contacted"]["waiting"], shadow["control"]["waiting"]) == (1, 0)
    assert measured["measurement"]["extra_money"] == []
    assert "which_draw_counts_for_joined_purchases" in {i["code"] for i in measured["blockers"]}
    assert rows(copy, "SELECT id FROM purchase_outcomes") == [], "its week is not over"


def test_broken_intelligence_two_workers_and_a_crash_change_nothing(
    world: Everything, copy: Copy
) -> None:
    razorpay = world.razorpay
    # Nothing of the diagnosis can be read or written any more, and a second worker runs along.
    rows(copy, "ALTER TABLE failure_diagnoses RENAME TO failure_diagnoses_gone")
    second = "app.workers.payment_lab_recovery_worker"
    world.processes.run("payment-lab-recovery-2", "-m", *world.processes.starter, second)
    page, order_id, failed = buy(world)
    other_page, other_order, other_failed = buy(world)
    for event in (failed, failed, other_failed):
        assert world.notify(event) in {200, 202}
    # One of the workers dies in the middle of its work.
    wait_for("a case", lambda: world.ask("/recovery/dashboard/cases")["items"])
    world.processes.kill("payment-lab-recovery")
    world.processes.start("payment-lab-recovery")
    for each in (page, other_page):
        wait_for("the address", lambda each=each: "Complete payment" in world.shop.get(each).text)

    looks = rows(copy, "SELECT * FROM decision_looks")
    assert looks and {look["diagnosis"] for look in looks} == {"failed"}
    assert {look["cause"] for look in looks} == {"unclear"}
    assert all("diagnosis: ProgrammingError" in look["problems"] for look in looks)
    assert len(rows(copy, "SELECT id FROM recovery_cases")) == 2
    assert len(rows(copy, "SELECT id FROM experiment_assignments")) == 2
    assert (
        len(
            rows(
                copy,
                "SELECT id FROM recovery_actions WHERE action_type = 'resume_original_order' "
                "AND status = 'succeeded'",
            )
        )
        == 2
    )

    # The first payment of the other customer succeeds after all, without our address.
    (payment,) = [item for item in razorpay.payments.values() if item["order_id"] == other_order]
    late = razorpay.pay(other_order, "captured", payment_id=payment["id"])
    assert world.notify(razorpay.notice(late, "captured", ACCOUNT, WEBHOOK_SECRET)) in {200, 202}
    wait_for(
        "the late success",
        lambda: rows(
            copy, "SELECT id FROM purchases WHERE status = 'paid' AND paid_source IS NOT NULL"
        ),
    )
    token = next(
        row["pay_url"]
        for row in world.shop_rows("orders")
        if row["razorpay_order_id"] == other_order
    ).rsplit("/", 1)[1]
    wait_for(
        "a closed address",
        lambda: world.page("open", token=token).json()["answer"] == "already_paid",
    )
    assert rows(copy, "SELECT id FROM recovery_credits") == [], "nothing came through us"
    assert world.amounts()["recovered"] == []
