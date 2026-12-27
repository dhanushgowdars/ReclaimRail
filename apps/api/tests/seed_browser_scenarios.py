"""Fill an empty, throwaway database with made-up purchases for the browser tests.

Usage: python -m tests.seed_browser_scenarios OUTPUT.json

The payments are simulated. Nothing here talks to Razorpay. To protect real data, it runs
only on a database whose name ends in "_browser".
"""

import asyncio
import json
import os
import sys
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import httpx2
from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.db.models.investigation import RecoveryInvestigationSession
from app.db.models.payment_truth import PaymentTruthSnapshotRecord
from app.db.models.recovery import RecoveryCase
from tests import test_purchase_recovery_integration as purchases
from tests.test_order_registration_integration import Orders, first_order_registered, register
from tests.test_original_order_recovery_integration import failed_payment_of
from tests.test_purchase_recovery_integration import Shop
from tests.test_recovery_reminder_integration import Razorpay
from tests.test_safe_core_integration import (
    UNCERTAIN,
    approve,
    lose_answer,
    run_worker,
    second_order,
    shop_number,
    waiting_for_approval,
)


async def investigated(
    shop: Shop, case_id: UUID, *, provider: str, model: str | None, status: str
) -> None:
    """A stored investigation. No model was asked for it: only the label is looked at."""
    now = purchases.at(2.5)
    async with shop.sessions.begin() as session:
        case = await session.get_one(RecoveryCase, case_id)
        # The stored evidence is used as it is. New evidence would cancel an open approval.
        truth = (
            await session.scalars(
                select(PaymentTruthSnapshotRecord)
                .where(PaymentTruthSnapshotRecord.payment_attempt_id == case.payment_attempt_id)
                .order_by(PaymentTruthSnapshotRecord.version.desc())
                .limit(1)
            )
        ).one()
        session.add(
            RecoveryInvestigationSession(
                recovery_case_id=case_id,
                payment_attempt_id=case.payment_attempt_id,
                truth_snapshot_id=truth.id,
                case_version=0,
                truth_version=truth.version,
                evidence_cutoff_at=now,
                status=status,
                provider=provider,
                model_name=model,
                prompt_version="made-up",
                tool_registry_version="made-up",
                shadow_mode=True,
                max_tool_calls=2,
                max_model_retries=0,
                max_total_tokens=512,
                max_duration_ms=60_000,
                started_at=now,
                completed_at=now,
                terminal_reason="made_up_for_the_browser_test",
            )
        )


async def two_orders_and_an_uncertain_failure(shop: Shop) -> UUID:
    await shop.webhook("a", "failed", 0, extra=shop_number(shop))
    opened = await shop.open_case("a", 0.5)
    await shop.webhook("b", "failed", 1, order_id=second_order(shop), extra=shop_number(shop))
    await shop.webhook("c", "failed", 2, extra=shop_number(shop) | UNCERTAIN)
    assert opened.recovery_case is not None
    case_id = opened.recovery_case.id
    await investigated(
        shop, case_id, provider="deterministic_fallback", model=None, status="fallback"
    )
    return case_id


async def approval_waiting(shop: Shop) -> UUID:
    case_id, _ = await waiting_for_approval(shop)
    await investigated(shop, case_id, provider="groq", model="example-model", status="abstained")
    return case_id


async def approval_changed(shop: Shop) -> UUID:
    case_id, action_id = await waiting_for_approval(shop)
    await shop.webhook("b", "failed", 2.5)
    await approve(shop, action_id, 3)
    return case_id


async def unconfirmed_link(shop: Shop) -> UUID:
    case_id, _ = await lose_answer(shop, link_was_created=False)
    for minute in (4, 10, 30):
        await run_worker(shop, minute)
    return case_id


async def recovered(shop: Shop) -> UUID:
    case_id, action_id = await shop.case_with_link()
    shop.links.pay(shop.payment_id("link"))
    await shop.reconcile(case_id, action_id, 4)
    return case_id


async def link_withdrawn(shop: Shop) -> UUID:
    case_id, action_id = await shop.case_with_link()
    await shop.webhook("b", "captured", 4)
    await shop.guard(case_id, 5)
    await shop.reconcile(case_id, action_id, 6)
    return case_id


async def double_payment(shop: Shop) -> UUID:
    case_id = await recovered(shop)
    await shop.webhook("b", "captured", 5)
    return case_id


async def reminder_planned(shop: Shop) -> UUID:
    return await Razorpay(shop).first_message()


async def reminder_sent(shop: Shop) -> UUID:
    razorpay = Razorpay(shop)
    case_id = await razorpay.first_message()
    due = (await shop.case(case_id)).reminder_due_at
    assert due is not None
    result = await razorpay.reminders((due - purchases.START) / timedelta(minutes=1))
    assert result.sent == 1
    return case_id


async def no_permission(shop: Shop) -> UUID:
    await shop.webhook("a", "failed", 0)
    (case_id,) = await purchases.run_intake(shop, 2)
    return case_id


async def second_order_registered(shop: Shop) -> UUID:
    """The shop registers a second order. Its payment is found, and the link is withdrawn."""
    orders = Orders(shop)
    await first_order_registered(orders)
    case_id, action_id = await shop.case_with_link()
    second = orders.create(second_order(shop))
    orders.pay(second, "b", "captured", 6)
    await register(shop, second, 5)
    await orders.check(7)
    await shop.guard(case_id, 8)
    await shop.reconcile(case_id, action_id, 9)
    return case_id


async def registered_order_needs_person(shop: Shop) -> UUID:
    """Razorpay's order names another purchase than the shop did."""
    orders = Orders(shop)
    await first_order_registered(orders)
    case_id = await shop.failed_case()
    second = orders.create(second_order(shop), notes={"purchase_id": "another purchase"})
    await register(shop, second, 2)
    await orders.check(3)
    return case_id


async def pay_address(shop: Shop) -> UUID:
    """The shop has the address, and the stand-in for Razorpay knows the same order."""
    world = await failed_payment_of(shop)
    await world.intake(2)
    await world.execute(3)
    assert (await world.deliver(4)).confirmed == 1
    TOKENS[shop.order_id] = await world.token()
    order = {"id": shop.order_id, "amount": purchases.AMOUNT, "currency": "INR", "receipt": "r"}
    payment = {
        "order_id": shop.order_id,
        "payment_id": shop.payment_id("a"),
        "status": "failed",
        "age": 300,
    }
    async with httpx2.AsyncClient(base_url=os.environ["SIMULATED_RAZORPAY_URL"]) as razorpay:
        for path, sent in (("orders", order | {"age": 360}), ("payments", payment)):
            (await razorpay.post(f"/simulate/{path}", json=sent)).raise_for_status()
    return await world.case_id()


async def second_pay_address(shop: Shop) -> UUID:
    return await pay_address(shop)


# What the customer's page of an order needs. Everything else is found by the case.
TOKENS: dict[str, str] = {}
# The API of the browser tests allows this one shop to use its original orders.
SHOP_WITH_ADDRESSES = "acc_browser_shop"


SCENARIOS: tuple[tuple[Callable[[Shop], Awaitable[UUID]], int], ...] = (
    # Each story starts this many minutes ago, so its waiting times are still running.
    # The next three run whole workers, so they come before the other cases exist.
    (reminder_sent, 20 * 60),
    (reminder_planned, 5),
    (no_permission, 5),
    (two_orders_and_an_uncertain_failure, 3),
    (approval_waiting, 3),
    (approval_changed, 4),
    (unconfirmed_link, 45),
    (recovered, 10),
    (link_withdrawn, 10),
    (double_payment, 10),
    (second_order_registered, 15),
    (registered_order_needs_person, 5),
    (pay_address, 5),
    (second_pay_address, 5),
)


async def main(output: Path) -> None:
    configured = get_settings().database_url
    url = make_url(configured.get_secret_value()) if configured else None
    if url is None or not (url.database or "").endswith("_browser"):
        raise SystemExit('Refusing to add made-up data: the database name must end in "_browser"')

    engine = create_async_engine(url)
    cases: dict[str, dict[str, str]] = {}
    try:
        for scenario, minutes_ago in SCENARIOS:
            purchases.START = datetime.now(UTC) - timedelta(minutes=minutes_ago)
            suffix = uuid4().hex
            shop = Shop(
                sessions=async_sessionmaker(engine, expire_on_commit=False),
                account_id=(
                    SHOP_WITH_ADDRESSES
                    if scenario in (pay_address, second_pay_address)
                    else f"acc_demo_{suffix}"
                ),
                order_id=f"order_{suffix}",
            )
            cases[scenario.__name__] = {
                "case_id": str(await scenario(shop)),
                "tail": shop.order_id[-20:],
                "account_id": shop.account_id,
                "order_id": shop.order_id,
                "token": TOKENS.get(shop.order_id, ""),
            }
    finally:
        await engine.dispose()
    output.write_text(json.dumps(cases, indent=2), encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1])))
