"""The larger commercial comparison. Approved for one run and played once, on 1 January 2027.

    python -m studies.commercial_effect.study plan       is plan.json still this plan?
    python -m studies.commercial_effect.study size       what it could find, from the smoke run
    python -m studies.commercial_effect.study run        refused: it has its result
    python -m studies.commercial_effect.study collect    the answers, once every run is saved
    python -m studies.commercial_effect.study check      works the answers out again

SIMULATION. No network, no AI, no Razorpay. `run` can be stopped and started again: every finished
run is a file of its own. It needs RECLAIMRAIL_DATABASE_URL and uses throwaway databases beside it.
"""

import argparse
import asyncio
import json
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from app.core.config import get_settings
from app.simulation.commercial.assumptions import DEFAULTS, changed
from app.simulation.commercial.purchases import build_commercial
from app.simulation.commercial.runner import HERE as COMMERCIAL
from app.simulation.commercial.runner import HISTORICAL, NOTHING, code, play, play_historical
from app.simulation.commercial.scoring import as_dicts, score_cases, total
from app.simulation.database import SimulationDatabases
from app.simulation.fingerprints import fingerprint
from app.simulation.resumable import only_one, pack, unpack, write_whole
from app.simulation.runner import digest
from studies.commercial_effect import design
from studies.commercial_effect.design import ARMS, CHECKOUTS, EVERY_ARM, NEW_RULES

HERE: Final = Path(__file__).parent
PLAN: Final = HERE / "plan.json"
# Ignored by Git until the run is complete.
RUNS: Final = HERE.parents[1] / ".simulation-runs/commercial-effect"
RESULTS: Final = HERE / "results.json"
LOGS: Final = HERE / "logs.json.gz"
SMOKE: Final = COMMERCIAL / "results/results.json"
DEFAULT_WORLD: Final = "default"

# The owner's approval: the hash of the plan, in a commit of its own. On 1 January 2027:
# "I approve one execution of the larger simulated commercial comparison exactly as frozen".
APPROVED_PLAN: Final[str | None] = (
    "acaedd9b864ea9376cbe7e3633fec4f4dfc431b193f9b69902d9ac84eb090d01"
)


class ClosedError(SystemExit):
    """The run is not open. Nothing was played."""


@dataclass(frozen=True, slots=True)
class Task:
    world: str
    arm: str
    seed: str
    checkouts: int = CHECKOUTS

    @property
    def file(self) -> str:
        name = digest([self.world, self.arm, self.seed, self.checkouts])[:12]
        return f"{self.seed}-{self.arm}-{name}.json.gz"


def tasks() -> tuple[Task, ...]:
    """Slow ones first, so that the end does not wait for one of them."""
    first = [Task(DEFAULT_WORLD, arm, seed) for arm in reversed(EVERY_ARM) for seed in design.SETS]
    others = [
        Task(world, arm, seed)
        for world in design.worlds()
        for arm in ARMS
        for seed in design.WORLD_SETS
    ]
    return (*first, *others)


def version() -> dict[str, Any]:
    return {"simulator": code(), **fingerprint()}


def open_for(approved: str | None) -> dict[str, Any]:
    """The plan, if it is exactly the approved one."""
    wanted = design.plan()
    if json.loads(PLAN.read_text("utf-8")) != json.loads(json.dumps(wanted)):
        raise ClosedError("plan.json is not the plan of this code")
    if approved is None:
        raise ClosedError("Not run: this needs the owner's approval of the plan and its size.")
    if approved != wanted["plan_sha256"]:
        raise ClosedError("Not run: another plan was approved.")
    return wanted


async def _play(task: Task, databases: SimulationDatabases | None) -> list[Any]:
    changes = {} if task.world == DEFAULT_WORLD else design.worlds()[task.world]
    a = changed(changes)
    purchases = build_commercial(task.seed, task.checkouts, a)
    problems: list[str] = []
    if task.arm == HISTORICAL:
        if databases is None:
            raise RuntimeError("The real services need a database")
        log, problems = await play_historical(purchases, a, databases)
    else:
        log = await play(ARMS[task.arm].approach({}), purchases, a)
    problems += [entry["error"] for entry in log if entry["what"] == "approach_error"]
    if problems:
        raise RuntimeError(f"{task.arm} on {task.seed} ({task.world}): {problems[0]}")
    return [dict(entry) for entry in log]


def play_one(task: Task, folder: Path, databases: SimulationDatabases | None, made: str) -> None:
    """One run, one file. In the worlds only the sums are kept: their logs would fill the disk."""
    log = json.loads(json.dumps(asyncio.run(_play(task, databases))))
    saved: dict[str, Any] = {"made_by": made, "log_sha256": digest(log)}
    if task.world == DEFAULT_WORLD:
        saved["log"] = log
    else:
        a = changed(design.worlds()[task.world])
        cases = score_cases(build_commercial(task.seed, task.checkouts, a), log, a)
        saved["totals"] = total(cases)
    write_whole(folder / task.file, pack(saved))


def _same_version(folder: Path) -> str:
    now, file = json.loads(json.dumps(version())), folder / "version.json"
    if not file.exists():
        write_whole(file, json.dumps(now, indent=1).encode())
    elif json.loads(file.read_text("utf-8")) != now:
        raise ClosedError("The code has changed since the first run. Nothing more is played.")
    return digest(now)


async def fill(
    wanted: Sequence[Task], folder: Path, server_url: str | None, processes: int = 4
) -> int:
    """Play what is missing. Says how many runs are there, never what came out."""
    with only_one(folder):
        made = _same_version(folder)
        missing = [task for task in wanted if not (folder / task.file).exists()]
        if any(task.arm == HISTORICAL for task in missing):
            if server_url is None:
                raise ClosedError("Set RECLAIMRAIL_DATABASE_URL")
            async with SimulationDatabases(server_url).ready() as databases:
                await asyncio.to_thread(_pool, missing, folder, databases, made, processes)
        else:
            await asyncio.to_thread(_pool, missing, folder, None, made, processes)
    return len(missing)


def _pool(
    missing: Sequence[Task],
    folder: Path,
    databases: SimulationDatabases | None,
    made: str,
    processes: int,
) -> None:
    with ProcessPoolExecutor(max_workers=processes) as pool:
        waiting = [pool.submit(play_one, task, folder, databases, made) for task in missing]
        for number, one in enumerate(as_completed(waiting), start=1):
            try:
                one.result()
            except BaseException:
                pool.shutdown(cancel_futures=True)
                raise
            if number % 50 == 0 or number == len(missing):
                print(f"{number} of {len(missing)} saved", flush=True)


def results_of(
    logs: Mapping[str, Sequence[Any]], worlds: Mapping[str, Mapping[str, Sequence[Any]]]
) -> dict[str, Any]:
    cases = {
        arm: [
            as_dicts(score_cases(build_commercial(seed, CHECKOUTS), log, DEFAULTS))
            for seed, log in zip(design.SETS, logs[arm], strict=True)
        ]
        for arm in EVERY_ARM
    }
    return {
        "label": "SIMULATION. Invented customers. It promises no income.",
        "answers": design.judge(cases),
        "totals": {
            arm: {
                name: round(sum(case[name] for one in found for case in one), 2)
                for name in found[0][0]
                if name not in {"purchase", "outcome", "group"}
            }
            for arm, found in cases.items()
        },
        "other_worlds_average_money_of_the_new_rules_minus": {
            world: {
                arm: round(
                    sum(
                        ours["net_minor"] - theirs["net_minor"]
                        for ours, theirs in zip(found[NEW_RULES], found[arm], strict=True)
                    )
                    / len(design.WORLD_SETS)
                )
                for arm in (NOTHING, *design.LINK_RIVALS, design.FAST_ORDER, design.TODAYS_RULES)
            }
            for world, found in worlds.items()
        },
    }


def collect(folder: Path = RUNS) -> dict[str, Any]:
    wanted = tasks()
    if missing := sum(not (folder / task.file).exists() for task in wanted):
        raise ClosedError(f"{missing} of {len(wanted)} runs are missing. No result is shown.")
    made = digest(json.loads((folder / "version.json").read_text("utf-8")))
    logs: dict[str, list[Any]] = {}
    worlds: dict[str, dict[str, list[Any]]] = {}
    for task in wanted:
        saved = unpack(folder / task.file)
        if saved["made_by"] != made:
            raise ClosedError(f"Another version played {task.file}")
        if task.world == DEFAULT_WORLD:
            logs.setdefault(task.arm, []).append(saved["log"])
        else:
            worlds.setdefault(task.world, {}).setdefault(task.arm, []).append(saved["totals"])
    return {
        "logs": logs,
        "worlds": worlds,
        "version": json.loads((folder / "version.json").read_text("utf-8")),
    }


def main(arguments: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("plan", "save-plan", "size", "run", "collect", "check"))
    command = parser.parse_args(arguments).command
    if command == "size":
        print(json.dumps(design.size(json.loads(SMOKE.read_text("utf-8"))["cases"]), indent=1))
    elif command == "save-plan":
        if APPROVED_PLAN is not None:
            raise ClosedError("The plan is approved. It is not changed afterwards.")
        PLAN.write_text(json.dumps(design.plan(), indent=1) + "\n", "utf-8")
    elif command == "plan":
        wanted = design.plan()
        if json.loads(PLAN.read_text("utf-8")) != json.loads(json.dumps(wanted)):
            raise ClosedError("plan.json is not the plan of this code")
        print(f"{wanted['plan_sha256']}\n{wanted['label']}")
    elif command == "run":
        open_for(APPROVED_PLAN)
        if RESULTS.exists():
            raise ClosedError("It has its result. It is not repeated until it looks good.")
        url = get_settings().database_url
        asyncio.run(fill(tasks(), RUNS, url.get_secret_value() if url else None))
    else:
        open_for(APPROVED_PLAN)
        saved = collect() if command == "collect" else unpack(LOGS)
        found = json.loads(json.dumps(results_of(saved["logs"], saved["worlds"])))
        if command == "collect":
            if RESULTS.exists():
                raise ClosedError("The result is saved already")
            write_whole(LOGS, pack(saved))
            write_whole(RESULTS, (json.dumps(found, indent=1) + "\n").encode())
        elif found != json.loads(RESULTS.read_text("utf-8")):
            raise ClosedError("The saved answers do not follow from the saved logs")
        print(json.dumps(found["answers"], indent=1))


if __name__ == "__main__":
    main()
