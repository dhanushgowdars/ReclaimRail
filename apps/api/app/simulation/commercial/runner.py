"""Play the same checkouts with every approach, keep the logs, and prove the result from them.

The runs here are small smoke runs. They show that the simulator and the comparison work. They
decide nothing: `MAX_CHECKOUTS` and `MAX_SETS` stop larger ones, which need the owner's approval.
"""

import asyncio
import json
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any, Final

from app.simulation.commercial.assumptions import (
    DEFAULTS,
    CommercialAssumptions,
    changed,
    ranges,
)
from app.simulation.commercial.guardrails import BASIC, GUARDS, PROPOSED, TODAY, Guard
from app.simulation.commercial.historical import HistoricalReclaimRail
from app.simulation.commercial.purchases import CommercialSet, build_commercial
from app.simulation.commercial.scoring import (
    CaseScore,
    Log,
    as_dicts,
    compare,
    score_cases,
)
from app.simulation.commercial.strategies import (
    FixedRules,
    NoOutreach,
    RandomChoice,
    ValueSelection,
)
from app.simulation.commercial.tools import Route
from app.simulation.commercial.value import ValueTable, learn, observe
from app.simulation.commercial.world import CommercialWorld
from app.simulation.database import SimulationDatabases
from app.simulation.fingerprints import fingerprint
from app.simulation.runner import digest, no_network
from app.simulation.tools import Approach

HERE: Final = Path(__file__).resolve().parent
MAX_CHECKOUTS: Final = 40
MAX_SETS: Final = 3
MAX_TRAINING: Final = 600
NOTHING: Final = "no_outreach"
HISTORICAL: Final = "historical_reclaimrail"
STRATEGIST: Final = "ai_recovery_strategist"
NOT_RUN: Final = "NOT RUN: the strategist does not exist yet. No result is shown for it."


@dataclass(frozen=True, slots=True)
class Arm:
    what: str
    guard: Guard | None = None
    route: Route = Route.ORIGINAL_ORDER
    learned: bool = False

    def approach(self, tables: Mapping[str, ValueTable]) -> Approach:
        if self.guard is None:
            return NoOutreach()
        if self.learned:
            return ValueSelection(self.guard, table=tables[self.guard.name])
        return FixedRules(self.guard, route=self.route)


ARMS: Final[Mapping[str, Arm]] = {
    NOTHING: Arm("Nobody writes"),
    "rules_links_basic": Arm("Same link message for everybody", BASIC, Route.PAYMENT_LINK),
    "rules_order_basic": Arm("Same message, original order", BASIC),
    "value_basic": Arm("Best expected gain", BASIC, learned=True),
    "rules_order_today": Arm("Same message, original order", TODAY),
    "value_today": Arm("Best expected gain", TODAY, learned=True),
    "rules_order_proposed": Arm("Same message, original order", PROPOSED),
    "value_proposed": Arm("Best expected gain", PROPOSED, learned=True),
}


@dataclass(frozen=True, slots=True)
class Plan:
    """Everything that is fixed before a run."""

    seeds: tuple[str, ...] = ("m2-smoke-1", "m2-smoke-2", "m2-smoke-3")
    checkouts: int = 40
    training_seed: str = "m2-training-1"
    training: int = 600

    def __post_init__(self) -> None:
        if (
            len(self.seeds) > MAX_SETS
            or self.checkouts > MAX_CHECKOUTS
            or self.training > MAX_TRAINING
        ):
            raise ValueError("A larger experiment needs the owner's approval")
        if len(set(self.seeds)) != len(self.seeds) or self.training_seed in self.seeds:
            raise ValueError("Learning and comparing use different checkouts")


async def play(
    approach: Approach, purchases: CommercialSet, a: CommercialAssumptions
) -> tuple[Mapping[str, Any], ...]:
    with no_network():
        return tuple(await CommercialWorld(purchases, a).run(approach))


async def train(
    plan: Plan, a: CommercialAssumptions = DEFAULTS
) -> tuple[dict[str, ValueTable], dict[str, str]]:
    """One table for each gate, from checkouts that no comparison uses."""
    purchases = build_commercial(plan.training_seed, plan.training, a)
    tables, logs = {}, {}
    for name, guard in GUARDS.items():
        log = await play(RandomChoice(guard, seed=plan.training_seed), purchases, a)
        tables[name] = learn(observe(log, score_cases(purchases, log, a)), a)
        logs[name] = digest(log)
    return tables, logs


def code() -> dict[str, str]:
    """The files of this simulator and the older ones it uses."""
    older = [
        HERE.parent / f"{name}.py"
        for name in ("assumptions", "luck", "purchases", "reclaimrail", "tools", "world")
    ]
    return {
        path.relative_to(HERE.parent).as_posix(): sha256(
            path.read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        for path in sorted([*HERE.glob("*.py"), *older])
    }


def declaration(plan: Plan, a: CommercialAssumptions = DEFAULTS) -> dict[str, Any]:
    sets = [build_commercial(seed, plan.checkouts, a) for seed in plan.seeds]
    return {
        "label": "SIMULATION, small smoke run. It decides nothing.",
        "purpose": "Show that the simulator, the comparison and the rebuild from logs work",
        "seeds": list(plan.seeds),
        "checkouts_per_set": plan.checkouts,
        "training_seed": plan.training_seed,
        "training_checkouts": plan.training,
        "checkouts_sha256": {item.seed: digest(repr(item)) for item in sets},
        "assumptions_sha256": a.sha256,
        "arms": {name: arm.what for name, arm in ARMS.items()}
        | {HISTORICAL: "The real services: links, 24 hours, approvals, AI off"},
        "guards": {name: guard.describe() for name, guard in GUARDS.items()},
        "not_run": {STRATEGIST: NOT_RUN},
        "code_sha256": code(),
        **fingerprint(),
    }


async def play_historical(
    purchases: CommercialSet, a: CommercialAssumptions, databases: SimulationDatabases
) -> tuple[Log, list[str]]:
    async with databases.engine() as engine:
        product = HistoricalReclaimRail(engine, purchases.seed, reminder=True)
        return await play(product, purchases, a), product.problems


def _historical(
    purchases: CommercialSet, a: CommercialAssumptions, databases: SimulationDatabases
) -> tuple[Log, list[str]]:
    return asyncio.run(play_historical(purchases, a, databases))


async def play_all_historical(
    runs: Sequence[tuple[CommercialSet, CommercialAssumptions]], server_url: str
) -> list[tuple[Log, list[str]]]:
    """At the same time: one process for each run, each with a database of its own."""
    loop = asyncio.get_running_loop()
    async with SimulationDatabases(server_url).ready() as databases:
        with ProcessPoolExecutor(max_workers=3) as pool:
            return await asyncio.gather(
                *(loop.run_in_executor(pool, _historical, *run, databases) for run in runs)
            )


async def smoke(
    plan: Plan, a: CommercialAssumptions = DEFAULTS, *, server_url: str | None = None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The result, and the raw logs. Without a database the historical arm is NOT RUN."""
    sets = [build_commercial(seed, plan.checkouts, a) for seed in plan.seeds]
    tables, training_logs = await train(plan, a)
    logs: dict[str, list[Log]] = {}
    problems: dict[str, list[str]] = {}
    for name, arm in ARMS.items():
        logs[name] = [await play(arm.approach(tables), item, a) for item in sets]
    not_run = {STRATEGIST: NOT_RUN}
    if server_url is None:
        not_run[HISTORICAL] = "NOT RUN: it needs a database"
    else:
        played = await play_all_historical([(item, a) for item in sets], server_url)
        logs[HISTORICAL] = [log for log, _ in played]
        problems[HISTORICAL] = [problem for _, found in played for problem in found]
    for name, runs in logs.items():
        errors = [e["error"] for log in runs for e in log if e["what"] == "approach_error"]
        problems[name] = problems.get(name, []) + errors
    result = {
        "problems": problems,
        "not_run": not_run,
        "value_tables": {name: table.as_dict() for name, table in tables.items()},
        "training_log_sha256": training_logs,
        **results_of(sets, logs, a),
    }
    return json.loads(json.dumps(result)), json.loads(json.dumps(logs))


def results_of(
    sets: Sequence[CommercialSet], logs: Mapping[str, Sequence[Log]], a: CommercialAssumptions
) -> dict[str, Any]:
    """Everything that can be computed again from the saved logs."""
    cases: dict[str, list[tuple[CaseScore, ...]]] = {
        name: [score_cases(item, log, a) for item, log in zip(sets, runs, strict=True)]
        for name, runs in logs.items()
    }
    return {
        "log_sha256": {name: [digest(log) for log in runs] for name, runs in logs.items()},
        "comparisons": {name: compare(found, cases[NOTHING], a) for name, found in cases.items()},
        "cases": {name: [as_dicts(item) for item in found] for name, found in cases.items()},
    }


def rebuild(
    declared: Mapping[str, Any],
    result: Mapping[str, Any],
    logs: Mapping[str, Sequence[Log]],
    a: CommercialAssumptions = DEFAULTS,
) -> list[str]:
    """What does not fit. An empty list means: the saved numbers follow from the saved logs."""
    if declared["assumptions_sha256"] != a.sha256:
        return ["The assumptions are not the declared ones"]
    sets = [build_commercial(seed, declared["checkouts_per_set"], a) for seed in declared["seeds"]]
    wrong = [
        f"The checkouts of {item.seed} are not the declared ones"
        for item in sets
        if digest(repr(item)) != declared["checkouts_sha256"][item.seed]
    ]
    again = json.loads(json.dumps(results_of(sets, logs, a)))
    return wrong + [
        f"'{key}' does not follow from the logs" for key in again if again[key] != result[key]
    ]


async def _one_world(
    plan: Plan, tables: Mapping[str, ValueTable], a: CommercialAssumptions
) -> dict[str, Any]:
    sets = [build_commercial(seed, plan.checkouts, a) for seed in plan.seeds]
    cases = {
        name: [score_cases(item, await play(arm.approach(tables), item, a), a) for item in sets]
        for name, arm in ARMS.items()
    }
    found = {name: compare(items, cases[NOTHING], a) for name, items in cases.items()}
    net = {name: item["extra_net_minor"] for name, item in found.items()}
    best = max(net.values())
    return {
        "leads": [name for name in net if net[name] == best],
        "extra_net_minor": net,
        "extra_sales": {name: item["extra_sales"] for name, item in found.items()},
        "duplicates_by_recovery": {
            name: item["totals"]["duplicate_captures_by_recovery"] for name, item in found.items()
        },
    }


def _world(
    plan: Plan, tables: Mapping[str, ValueTable], changes: Mapping[str, Any]
) -> dict[str, Any]:
    return asyncio.run(_one_world(plan, tables, changed(changes)))


async def sensitivity(plan: Plan, *, processes: int = 4) -> dict[str, Any]:
    """Both ends of every varied value, one after the other. Which approach leads each time?

    The tables stay as learned in the default world: a real shop does not know its world either.
    The historical arm is left out, because each of its runs needs a database.
    """
    tables, _ = await train(plan)
    changes: dict[str, dict[str, Any]] = {"default": {}} | {
        f"{name}, {end} end": {name: value}
        for name, low, high in ranges()
        for end, value in (("low", low), ("high", high))
    }
    loop = asyncio.get_running_loop()
    with ProcessPoolExecutor(max_workers=processes) as pool:
        worlds = await asyncio.gather(
            *(loop.run_in_executor(pool, _world, plan, tables, item) for item in changes.values())
        )
    return {
        "label": "SIMULATION, small. It shows which assumptions matter, not how large a gain is.",
        "seeds": list(plan.seeds),
        "checkouts_per_set": plan.checkouts,
        "changed_to": changes,
        "worlds": dict(zip(changes, worlds, strict=True)),
    }


__all__ = ["ARMS", "Plan", "declaration", "rebuild", "sensitivity", "smoke", "train"]
