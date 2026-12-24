"""Play an experiment so that a stopped run continues where it was.

    python -m app.simulation.resumable declare timing
    python -m app.simulation.resumable run timing --folder ../../runs/timing
    python -m app.simulation.resumable status timing --folder ../../runs/timing
    python -m app.simulation.resumable collect timing --folder ../../runs/timing
    python -m app.simulation.resumable check timing

Every run is its own process and writes one file when it is complete, never half a file.
A file is used again only when its content, the code and the declaration are all exactly
the same. Files from other code are refused, not replaced. Needs RECLAIMRAIL_DATABASE_URL.
"""

import argparse
import asyncio
import fcntl
import gzip
import json
import os
import sys
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from app.core.config import get_settings
from app.simulation import final
from app.simulation.amendments import known_measuring_hashes
from app.simulation.breakdown import count_tasks, person_tasks
from app.simulation.database import SimulationDatabases
from app.simulation.experiments import (
    CLASSIFICATION,
    CONTROL,
    EXPERIMENTS,
    TIMING,
    Experiment,
    judge_classification,
    judge_timing,
    paired,
    play,
    summarize,
)
from app.simulation.fingerprints import fingerprint
from app.simulation.purchases import build_purchases
from app.simulation.runner import digest
from app.simulation.scoring import CaseScore, score_cases
from app.simulation.secondary import report
from app.simulation.tuning import MEASURING_FILES, SIMULATION_FOLDER, _hash_files, product_hash

RESULTS: Final = SIMULATION_FOLDER / "results"
HEARTBEAT_SECONDS: Final = 5.0
SILENT_SECONDS: Final = 30.0
RUN_MINUTES: Final = 30.0
ATTEMPTS: Final = 2


class SavedRunError(RuntimeError):
    """A saved run cannot be used. Nothing is overwritten."""


def code_version() -> dict[str, str]:
    return {
        "product_code_sha256": product_hash(),
        "measuring_code_sha256": _hash_files([SIMULATION_FOLDER / n for n in MEASURING_FILES]),
        **fingerprint(),
    }


def order_free(log: list[dict[str, Any]] | tuple[Mapping[str, Any], ...]) -> str:
    """The same for two runs in which the same things happened at the same minutes.

    Within one minute the product works in the order of random row numbers, so the plain
    hash of a log differs from run to run although nothing else does.
    """
    return digest(sorted(json.dumps(entry, sort_keys=True) for entry in log))


@contextmanager
def only_one(folder: Path) -> Iterator[None]:
    """Two starts may not fill one folder. The system frees the lock when a process dies."""
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".lock").open("w") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise SavedRunError(f"Another run is already filling {folder}") from error
        yield


def write_whole(path: Path, content: bytes) -> None:
    """Either the old file or the complete new one, also after a crash."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f".{path.name}.{os.getpid()}.partial")
    with partial.open("wb") as file:
        file.write(content)
        file.flush()
        os.fsync(file.fileno())
    partial.replace(path)


def pack(value: object) -> bytes:
    return gzip.compress(json.dumps(value, sort_keys=True).encode(), mtime=0)


def unpack(path: Path) -> Any:
    return json.loads(gzip.decompress(path.read_bytes()))


# ---- the declaration -------------------------------------------------------------------------


def declaration_file(experiment: Experiment) -> Path:
    return RESULTS / experiment.name / "declared.json"


def experiment_named(name: str) -> Experiment:
    """The final evaluation exists only when its lock, its random number and its start do."""
    if name == final.NAME:
        return final.evaluation(RESULTS / final.NAME)[0]
    return EXPERIMENTS[name]


def declare(experiment: Experiment) -> None:
    if experiment.name == final.NAME:
        raise SystemExit("The final evaluation is declared by its lock")
    path = declaration_file(experiment)
    if path.exists():
        raise SystemExit("This experiment is declared. A change needs a new experiment name.")
    content = experiment.declaration()
    write_whole(path, (json.dumps(content, indent=1, sort_keys=True) + "\n").encode())
    print(f"Declared: {path} {content['declaration_sha256'][:12]}")


def declared_hash(experiment: Experiment, *, to_play: bool = False) -> str:
    if experiment.name == final.NAME:
        locked, lock_sha256 = final.evaluation(RESULTS / final.NAME, to_play=to_play)
        if experiment != locked:
            raise SavedRunError("This is not the locked evaluation")
        return lock_sha256
    path = declaration_file(experiment)
    if not path.exists():
        raise SavedRunError(f"Declare '{experiment.name}' before playing it")
    saved: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    current = json.loads(json.dumps(experiment.declaration()))
    if saved != current:
        raise SavedRunError(f"'{experiment.name}' is not what was declared")
    return str(saved["declaration_sha256"])


# ---- saved runs ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Task:
    candidate: str
    seed: str
    size: int

    @property
    def file(self) -> str:
        return f"{self.seed}--{digest(self.candidate)[:10]}.json.gz"


def tasks_of(experiment: Experiment) -> tuple[Task, ...]:
    return tuple(
        Task(candidate.name, seed, size)
        for seed, size in experiment.seeds.items()
        for candidate in experiment.candidates
    )


def load_run(path: Path, task: Task, wanted: Mapping[str, str]) -> dict[str, Any] | None:
    """The saved run, or None when there is none that is whole."""
    if not path.exists():
        return None
    try:
        saved: dict[str, Any] = unpack(path)
        whole = digest(saved["log"]) == saved["log_sha256"]
        named = (saved["candidate"], saved["seed"], saved["size"])
    except (OSError, EOFError, ValueError, KeyError, TypeError):
        whole, named, saved = False, None, {}
    if not whole or named != (task.candidate, task.seed, task.size):
        # Kept for a look, and the run is played again.
        path.replace(path.with_name(f"{path.name}.damaged"))
        return None
    if other := sorted(key for key, value in wanted.items() if saved["version"].get(key) != value):
        raise SavedRunError(f"{path.name} was made with another {', '.join(other)}")
    return saved


def wanted_version(experiment: Experiment) -> dict[str, str]:
    return code_version() | {"declaration_sha256": declared_hash(experiment, to_play=True)}


async def play_one(experiment: Experiment, task: Task, folder: Path) -> None:
    database_url = get_settings().database_url
    if database_url is None:
        raise SystemExit("Set RECLAIMRAIL_DATABASE_URL")
    version, started = wanted_version(experiment), time.time()
    async with SimulationDatabases(database_url.get_secret_value()).ready() as databases:
        server = await databases.version()
        if experiment.name == final.NAME and server != final.DATABASE:
            raise SavedRunError(f"The lock names {final.DATABASE}, this is {server}")
        result = await play(experiment.candidate(task.candidate), task.seed, task.size, databases)
    if code_version() != {key: version[key] for key in code_version()}:
        raise SavedRunError("The code changed during the run")
    write_whole(
        folder / task.file,
        pack(
            {
                "candidate": task.candidate,
                "seed": task.seed,
                "size": task.size,
                "version": version,
                "database": server,
                "seconds": round(time.time() - started, 1),
                "log": list(result.log),
                "log_sha256": result.log_sha256,
                # The same for every repetition, unlike the hash of the log itself.
                "outcome_sha256": order_free(result.log),
                "problems": list(result.problems),
            }
        ),
    )


# ---- playing them all ------------------------------------------------------------------------


@dataclass(slots=True)
class Progress:
    folder: Path
    total: int
    done: int = 0
    reused: int = 0
    running: dict[str, float] = field(default_factory=dict)
    failed: list[str] = field(default_factory=list)
    finished: bool = False

    def save(self) -> None:
        content = {
            "process": os.getpid(),
            "seen_at": time.time(),
            "total": self.total,
            "done": self.done,
            "reused": self.reused,
            "running": self.running,
            "failed": self.failed,
            "finished": self.finished,
        }
        write_whole(self.folder / "progress.json", json.dumps(content, indent=1).encode())


def describe_progress(saved: Mapping[str, Any], now: float) -> str:
    text = f"{saved['done']} of {saved['total']} done ({saved['reused']} from before)"
    if saved["finished"]:
        state = "finished" if not saved["failed"] else "finished with failures"
    elif now - saved["seen_at"] > SILENT_SECONDS:
        state = f"STOPPED, last sign {round((now - saved['seen_at']) / 60, 1)} min ago"
    else:
        state = "running"
    lines = [f"{state}: {text}"]
    if state == "running":
        lines += [
            f"  {name}, for {round((now - since) / 60, 1)} min"
            for name, since in saved["running"].items()
        ]
    return "\n".join([*lines, *(f"  failed: {item}" for item in saved["failed"])])


async def run_task(experiment: Experiment, task: Task, folder: Path) -> str | None:
    """Play one run in its own process. Returns what went wrong, or None."""
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        *("-m", "app.simulation.resumable", "one", experiment.name, "--folder", str(folder)),
        *("--candidate", task.candidate, "--seed", task.seed),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, errors = await asyncio.wait_for(process.communicate(), RUN_MINUTES * 60)
    except TimeoutError:
        process.kill()
        await process.wait()
        return f"no result after {RUN_MINUTES:g} minutes"
    except asyncio.CancelledError:
        process.terminate()
        await process.wait()
        raise
    return errors.decode()[-400:].strip() or "failed" if process.returncode else None


def note_attempt(folder: Path, task: Task, what: str) -> None:
    """Every start and end is kept, so a run that was played twice can be seen."""
    line = {"at": round(time.time()), "seed": task.seed, "candidate": task.candidate, "what": what}
    with (folder / "attempts.jsonl").open("a", encoding="utf-8") as file:
        file.write(json.dumps(line) + "\n")


async def run(experiment: Experiment, folder: Path, processes: int) -> Progress:
    with only_one(folder):
        return await _run_all(experiment, folder, processes)


async def _run_all(experiment: Experiment, folder: Path, processes: int) -> Progress:
    wanted = wanted_version(experiment)
    tasks = tasks_of(experiment)
    progress = Progress(folder, len(tasks))
    waiting = [task for task in tasks if load_run(folder / task.file, task, wanted) is None]
    progress.reused = progress.done = len(tasks) - len(waiting)
    # Longest runs first keeps every process busy until the end.
    waiting.sort(key=lambda task: experiment.candidate(task.candidate).approach != "reclaimrail")
    turns = asyncio.Semaphore(processes)

    async def one(task: Task) -> None:
        async with turns:
            name = f"{task.seed}, {task.candidate}"
            progress.running[name] = time.time()
            problem: str | None = "not started"
            for _ in range(ATTEMPTS):
                note_attempt(folder, task, "started")
                problem = await run_task(experiment, task, folder)
                note_attempt(folder, task, problem or "complete")
                if problem is None:
                    break
            if problem is None and load_run(folder / task.file, task, wanted) is None:
                problem = "the saved file is not whole"
            del progress.running[name]
            if problem is None:
                progress.done += 1
            else:
                progress.failed.append(f"{name}: {problem}")
            progress.save()
            print(f"{progress.done}/{progress.total} {name}: {problem or 'ok'}", flush=True)

    async def heartbeat() -> None:
        while True:
            progress.save()
            await asyncio.sleep(HEARTBEAT_SECONDS)

    beat = asyncio.create_task(heartbeat())
    try:
        await asyncio.gather(*(one(task) for task in waiting))
        progress.finished = True
    finally:
        beat.cancel()
        progress.save()
    return progress


# ---- results ---------------------------------------------------------------------------------


BEFORE: Final = "Before Amendment 2: 24 h"
FROM_TIMING: Final = {
    "Do nothing": "Do nothing",
    "Simple rules, 180 min": "Simple rules, 180 min",
    "Basic agent": "Basic agent",
    CONTROL: BEFORE,
}


def with_timing_runs(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The declared comparison: these runs next to the saved ones they are compared with."""
    check(TIMING)
    saved = unpack(RESULTS / TIMING.name / "logs.json.gz")["runs"]
    return [
        *(
            item | {"candidate": FROM_TIMING[item["candidate"]]}
            for item in saved
            if item["candidate"] in FROM_TIMING
        ),
        *runs,
    ]


def saved_report(name: str) -> dict[str, Any]:
    """The secondary tables of a finished experiment."""
    runs = unpack(RESULTS / name / "logs.json.gz")["runs"]
    if name == CLASSIFICATION.name:
        return report(
            with_timing_runs(runs), ours=[BEFORE, *(c.name for c in CLASSIFICATION.candidates)]
        )
    return report(runs, ours=[CONTROL])


def results_of(experiment: Experiment, logs: Mapping[str, Any]) -> dict[str, Any]:
    """Every number, rebuilt from the logs alone."""
    scores: dict[tuple[str, str], tuple[CaseScore, ...]] = {}
    problems: dict[str, int] = {}
    counts: dict[str, dict[str, int]] = {}
    tasks: dict[str, list[dict[str, Any]]] = {}
    for item in logs["runs"]:
        if digest(item["log"]) != item["log_sha256"]:
            raise SavedRunError(f"The log of {item['candidate']} on {item['seed']} was changed")
        name, purchases = item["candidate"], build_purchases(item["seed"], item["size"])
        scores[name, item["seed"]] = score_cases(purchases, item["log"])
        problems[name] = problems.get(name, 0) + len(item["problems"])
        count = counts.setdefault(name, {"customers_annoyed": 0, "complaints": 0})
        count["customers_annoyed"] += sum(e["what"] == "customer_annoyed" for e in item["log"])
        count["complaints"] += sum(e["what"] == "customer_complained" for e in item["log"])
        tasks.setdefault(name, []).extend(
            person_tasks(purchases, item["log"], experiment.candidate(name).vague)
        )
    expected = {(task.candidate, task.seed) for task in tasks_of(experiment)}
    if scores.keys() != expected:
        raise SavedRunError(f"{len(expected - scores.keys())} runs are missing")
    result: dict[str, Any] = {
        "label": "Simulation on development purchases. Not the final result, not income.",
        "experiment": experiment.name,
        "version": logs["version"],
        "problems": problems,
        "customers": counts,
        "person_tasks": {name: count_tasks(items) for name, items in tasks.items()},
    }
    if experiment is TIMING:
        seeds = list(experiment.seeds)
        result["candidates"] = summarize(experiment, scores)
        result["verdicts"] = judge_timing(scores, problems)
        result["current_against"] = {
            rival: paired(scores, CONTROL, rival, seeds)
            for rival in ("Do nothing", "Simple rules, 180 min", "Basic agent")
        }
    elif experiment is CLASSIFICATION:
        names = [BEFORE, *(candidate.name for candidate in experiment.candidates)]
        result["secondary"] = report(with_timing_runs(logs["runs"]), ours=names)
        result["verdicts"] = judge_classification(result["secondary"], problems, before=BEFORE)
    elif experiment.name == final.NAME:
        result |= final.results(logs["runs"], problems)
    else:
        result["totals"] = {
            candidate.name: {
                "net_minor": sum(
                    case.net_minor
                    for seed in experiment.seeds
                    for case in scores[candidate.name, seed]
                ),
                "paid": sum(
                    case.paid for seed in experiment.seeds for case in scores[candidate.name, seed]
                ),
                "double_payments_from_recovery": sum(
                    case.double_payments_from_recovery
                    for seed in experiment.seeds
                    for case in scores[candidate.name, seed]
                ),
            }
            for candidate in experiment.candidates
        }
    rebuilt: dict[str, Any] = json.loads(json.dumps(result))
    return rebuilt


def collect(experiment: Experiment, folder: Path) -> dict[str, Any]:
    """Join the checked runs into the two files that are kept in the repository."""
    wanted, runs = wanted_version(experiment), []
    for task in tasks_of(experiment):
        saved = load_run(folder / task.file, task, wanted)
        if saved is None:
            raise SavedRunError(f"Missing: {task.seed}, {task.candidate}")
        runs.append(
            {key: value for key, value in saved.items() if key not in {"version", "seconds"}}
        )
    logs = {"version": wanted, "runs": runs}
    result = results_of(experiment, logs)
    target = RESULTS / experiment.name
    if (target / "results.json").exists():
        raise SavedRunError("Results exist. They are never overwritten.")
    if (attempts := folder / "attempts.jsonl").exists():
        write_whole(target / "attempts.jsonl", attempts.read_bytes())
    write_whole(target / "logs.json.gz", pack(logs))
    write_whole(
        target / "results.json", (json.dumps(result, indent=1, sort_keys=True) + "\n").encode()
    )
    return result


def check(experiment: Experiment) -> str:
    """The declaration still holds and every number follows from the saved logs."""
    declared = declared_hash(experiment)
    target = RESULTS / experiment.name
    logs = unpack(target / "logs.json.gz")
    if logs["version"]["declaration_sha256"] != declared:
        raise SavedRunError("These runs belong to another declaration")
    if logs["version"]["measuring_code_sha256"] not in known_measuring_hashes():
        raise SavedRunError("The measuring code changed after these runs")
    saved = json.loads((target / "results.json").read_text(encoding="utf-8"))
    if results_of(experiment, logs) != saved:
        raise SavedRunError("The saved numbers do not follow from the saved logs")
    return f"OK: {experiment.name}, {len(logs['runs'])} runs rebuilt, declaration {declared[:12]}"


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.simulation.resumable")
    parser.add_argument("command", choices=("declare", "run", "one", "status", "collect", "check"))
    parser.add_argument("experiment", choices=sorted([*EXPERIMENTS, final.NAME]))
    parser.add_argument("--folder", type=Path)
    parser.add_argument("--processes", type=int, default=4)
    parser.add_argument("--candidate")
    parser.add_argument("--seed")
    arguments = parser.parse_args()
    experiment: Experiment = experiment_named(arguments.experiment)
    if arguments.command == "declare":
        declare(experiment)
        return
    if arguments.command == "check":
        print(check(experiment))
        return
    if arguments.folder is None:
        parser.error("--folder is needed")
    folder: Path = arguments.folder
    if arguments.command == "status":
        saved = json.loads((folder / "progress.json").read_text(encoding="utf-8"))
        print(describe_progress(saved, time.time()))
    elif arguments.command == "one":
        task = next(
            item
            for item in tasks_of(experiment)
            if (item.candidate, item.seed) == (arguments.candidate, arguments.seed)
        )
        asyncio.run(play_one(experiment, task, folder))
    elif arguments.command == "run":
        progress = asyncio.run(run(experiment, folder, arguments.processes))
        print(describe_progress(json.loads((folder / "progress.json").read_text()), time.time()))
        raise SystemExit(1 if progress.failed else 0)
    else:
        collect(experiment, folder)
        print(check(experiment))


if __name__ == "__main__":
    main()
