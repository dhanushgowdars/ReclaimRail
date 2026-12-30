"""No approach and no waiting-time policy can see what will happen to a customer.

Three independent checks: the code never names a hidden fact, a run through a wall that
offers only the shop's own tools gives the same result, and a different future changes
nothing that is done before that future begins.
"""

import ast
import asyncio
import os
from collections.abc import Callable, Iterator
from dataclasses import fields, replace
from pathlib import Path
from typing import Any, cast

import pytest

from app.simulation import world
from app.simulation.approaches import BasicAgent, SimpleRules
from app.simulation.commercial.link_ends import links_that_end
from app.simulation.database import SimulationDatabases
from app.simulation.experiments import TIMING, play
from app.simulation.purchases import Checkout, HiddenFacts, PurchaseSet, build_purchases
from app.simulation.reclaimrail import ReclaimRail
from app.simulation.tools import Approach, ShopTools
from app.simulation.world import World

APP = Path(world.__file__).parents[1]
DECIDING = (
    APP / "simulation" / "approaches.py",
    APP / "simulation" / "reclaimrail.py",
    *sorted((APP / "domain").rglob("*.py")),
    *sorted((APP / "services").rglob("*.py")),
)
HIDDEN_NAMES = {item.name for item in fields(HiddenFacts)} - {"kind"} | {
    "hidden",
    "HiddenFacts",
    "SimulatedPurchase",
    "PurchaseSet",
    "build_purchases",
    "open_split",
    "gives_up_at",
    "_customers",
    "_set",
    "_owner",
}
TOOLS = tuple(name for name in vars(ShopTools) if not name.startswith("_"))


@pytest.fixture(autouse=True)
def simulated_links_name_their_end() -> Iterator[None]:
    with links_that_end():
        yield


def _names(tree: ast.AST) -> set[str]:
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            found.add(node.attr)
        elif isinstance(node, ast.Name):
            found.add(node.id)
        elif isinstance(node, ast.ImportFrom):
            found |= {item.name for item in node.names}
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            found.add(node.value)
    return found


def test_deciding_code_never_names_a_hidden_fact() -> None:
    assert len(DECIDING) > 50
    for path in DECIDING:
        used = _names(ast.parse(path.read_text(encoding="utf-8"))) & HIDDEN_NAMES
        assert not used, f"{path.relative_to(APP)} uses {sorted(used)}"


def test_what_a_shop_sees_holds_no_hidden_fact() -> None:
    visible = {item.name for item in fields(Checkout)}
    assert not visible & {item.name for item in fields(HiddenFacts)}
    # A policy is made of fixed waiting times and never of one customer.
    for candidate in TIMING.candidates:
        assert set(candidate.settings) <= {
            "wait_minutes",
            "hold_hours",
            "settle_minutes",
            "reminder",
        }
        assert set(candidate.hold_by_reason) <= {"bank_not_available"}


class Wall:
    """Only what a real shop can do. Anything else fails loudly."""

    def __init__(self, tools: ShopTools) -> None:
        calls: dict[str, Any] = {name: getattr(tools, name) for name in TOOLS}
        object.__setattr__(self, "_calls", calls)

    def __getattribute__(self, name: str) -> Any:
        if name not in TOOLS:
            raise AssertionError(f"An approach asked for '{name}'")
        return object.__getattribute__(self, "_calls")[name]


def _behind_wall(approach: Approach) -> Approach:
    start = approach.start

    class Walled:
        name = approach.name
        webhook = staticmethod(approach.webhook)
        tick = staticmethod(approach.tick)
        finish = staticmethod(approach.finish)

        async def start(self, tools: ShopTools) -> None:
            await start(cast(ShopTools, Wall(tools)))

    return cast(Approach, Walled())


@pytest.mark.parametrize("make", [SimpleRules, BasicAgent])
def test_rivals_do_the_same_behind_the_wall(make: Callable[[], Approach]) -> None:
    purchases = build_purchases("scratch-wall", 60)
    free = asyncio.run(World(purchases).run(make()))
    walled = asyncio.run(World(purchases).run(_behind_wall(make())))
    assert walled == free
    assert any(entry["what"] == "message_sent" for entry in free)
    with pytest.raises(AssertionError, match="_customers"):
        _ = cast(Any, Wall(World(purchases)))._customers


# --- A different future changes nothing before it begins. ----------------------------------

FUTURE = 1500.0
ACTIONS = {"link_created", "message_sent", "link_cancelled", "person_worked", "message_refused"}


def _with_future(purchases: PurchaseSet, bright: bool) -> PurchaseSet:
    """Bright: everyone stays and no payment succeeds late. Dark: all leave and all succeed."""

    def change(hidden: HiddenFacts, failed_at: float) -> HiddenFacts:
        begins = FUTURE + 1 - failed_at
        return replace(
            hidden,
            gives_up_after=9000.0 if bright else begins,
            late_success_after=None if bright else begins,
        )

    return replace(
        purchases,
        purchases=tuple(
            replace(item, hidden=change(item.hidden, item.checkout.failed_at))
            for item in purchases.purchases
        ),
    )


def _done_before(log: Any) -> list[tuple[Any, ...]]:
    return sorted(
        (entry["at"], entry["purchase"], entry["what"])
        for entry in log
        if entry["what"] in ACTIONS and entry["at"] <= FUTURE
    )


@pytest.mark.skipif(
    "RECLAIMRAIL_DATABASE_URL" not in os.environ, reason="PostgreSQL integration URL is absent"
)
@pytest.mark.parametrize(
    "name",
    ["Shorter for all: 6 h", "By reason: bank not available 10 h, others 24 h"],
)
def test_no_timing_policy_can_see_the_future_or_past_the_wall(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(world, "END_MINUTES", FUTURE + 60)
    purchases = build_purchases("scratch-future", 12)
    start = ReclaimRail.start

    async def walled_start(self: ReclaimRail, tools: ShopTools) -> None:
        await start(self, cast(ShopTools, Wall(tools)))

    monkeypatch.setattr(ReclaimRail, "start", walled_start)

    async def both() -> list[Any]:
        logs = []
        async with SimulationDatabases(os.environ["RECLAIMRAIL_DATABASE_URL"]).ready() as databases:
            for bright in (True, False):
                monkeypatch.setattr(
                    "app.simulation.experiments.build_purchases",
                    lambda *_, value=bright: _with_future(purchases, value),
                )
                result = await play(TIMING.candidate(name), "scratch-future", 12, databases)
                assert result.problems == ()
                logs.append(result.log)
        return logs

    bright, dark = asyncio.run(both())
    assert _done_before(bright) == _done_before(dark) != []
    uncertain = {
        item.checkout.number
        for item in purchases.purchases
        if item.checkout.error_reason in {"payment_timed_out", "bank_not_available", "server_error"}
        and item.checkout.contact_allowed
    }
    assert uncertain, "the hold must be part of what is compared"
