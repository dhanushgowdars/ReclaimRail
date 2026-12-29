"""Up to four payments for one purchase, on one or two orders, with refunds that work or fail.

The story decides how many payments are still with the shop. Ledger, history and second calculation
must say the same, in whatever order the events arrive and whenever the orders are joined. Invented
stories against PostgreSQL with a simulated Razorpay: nothing here is evidence about Razorpay.
"""

import random
from dataclasses import dataclass, field

import pytest

from tests.money_check import no_difference
from tests.test_purchase_recovery_integration import AMOUNT, Shop, shop
from tests.test_refund_finality_integration import link_order, one_round, paid_twice, refund
from tests.test_safe_core_integration import (
    events_of,
    learn_shop_number,
    ledger,
    root_of,
    second_order,
    settle,
)

__all__ = ["shop"]
STORIES = 12


@dataclass
class Story:
    # Payment, what happened, when, and for a refund its number and when it was made.
    events: list[tuple[str, str, float, int, float]] = field(default_factory=list)
    on_second_order: set[str] = field(default_factory=set)
    # Still with the shop when everything was told.
    kept: set[str] = field(default_factory=set)


def invent(draw: random.Random) -> Story:
    story = Story()
    two_orders = draw.random() < 0.5
    for name in ("link", "b", "c", "d")[: draw.randint(2, 4)]:
        minute = 5 + draw.uniform(0, 20)
        if name != "link":
            story.events.append((name, "captured", minute, 0, 0))
        if two_orders and name in "cd" and draw.random() < 0.7:
            story.on_second_order.add(name)
        story.kept.add(name)
        for number in range(draw.choice([0, 0, 1, 1, 2])):
            made = minute = minute + draw.uniform(1, 20)
            for kind in draw.choice(
                [("created",), ("processed",), ("created", "failed"), ("processed", "failed")]
            ):
                story.events.append((name, kind, minute, number, made))
                minute += 1
            if kind == "processed":
                story.kept.remove(name)
            if kind != "failed":
                break
    if draw.random() < 0.6:
        story.events.sort(key=lambda event: event[2])
    else:
        draw.shuffle(story.events)
    return story


@pytest.mark.asyncio
@pytest.mark.parametrize("seed", range(STORIES))
async def test_the_warning_stands_exactly_while_two_payments_are_kept(
    shop: Shop, seed: int
) -> None:
    draw = random.Random(seed)  # noqa: S311 - only invented stories
    story = invent(draw)
    case_id = await paid_twice(shop, second=False)
    orders = {"link": link_order(shop)} | dict.fromkeys(story.on_second_order, second_order(shop))
    joined_at = draw.randint(0, len(story.events)) if story.on_second_order else None
    if joined_at is not None:
        await shop.webhook("x", "failed", 4.6, order_id=second_order(shop))
    minute = 200.0
    for place in range(len(story.events) + 1):
        minute += 1
        if place == joined_at:
            for name in ("a", "x"):
                await learn_shop_number(shop, name, minute)
            await settle(shop, minute + 0.1)
            await settle(shop, minute + 0.2)
        if place == len(story.events):
            break
        name, kind, at_minute, number, made = story.events[place]
        if kind == "captured":
            await shop.webhook(name, kind, at_minute, order_id=orders.get(name))
        else:
            await refund(
                shop,
                name,
                kind,
                at_minute,
                refund_id=f"{name}{number}",
                made=made,
                told=AMOUNT if kind == "processed" else 0,
                order_id=orders.get(name),
            )
        if draw.random() < 0.5:
            await one_round(shop, minute + 0.5)
    await one_round(shop, minute + 5)
    assert await one_round(shop, minute + 6) == 0, "a repeated round adds nothing"

    amounts, twice = await ledger(shop), len(story.kept) > 1
    assert ("possible_double_payment" in amounts) is twice, story
    assert ("recovered" in amounts) is (not twice and "link" in story.kept), story
    root = await root_of(shop, "b")
    checks = await no_difference(shop, minute + 60)
    (check,) = [item for item in checks if item.purchase_id == root.id]
    assert check.kept_payments == len(story.kept), story
    if twice:
        assert root.possible_double_payment_id in {shop.payment_id(name) for name in story.kept}
    history = [name for name in await events_of(shop, case_id) if "double_payment" in name]
    if history:
        assert (history[-1] != "purchase.double_payment_returned") is twice, (history, story)
