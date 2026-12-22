"""python -m app.simulation tune | check | assumptions

`tune` runs every candidate on the 40 build purchases, chooses the waiting times, saves
every case and writes the lock. `check` proves that nothing changed since the lock and
that the saved totals still equal the saved cases. The final purchases cannot be opened
from here yet.
"""

import argparse
import asyncio
import gzip
import json
from pathlib import Path
from typing import Any, Final

from app.core.config import get_settings
from app.simulation.assumptions import assumptions_table
from app.simulation.purchases import Split, open_split
from app.simulation.runner import RunResult, digest, run_all
from app.simulation.scoring import as_dict, compare, score_cases
from app.simulation.tuning import (
    PRODUCT_SETTINGS,
    SIMULATION_FOLDER,
    candidates,
    check_lock,
    choose_reclaimrail,
    choose_rules,
    compare_all,
    lock,
)

RESULTS: Final = SIMULATION_FOLDER / "results"
LOCK_FILE: Final = RESULTS / "locked-settings.json"
BUILD_FILE: Final = RESULTS / "build-results.json"
BUILD_LOGS: Final = RESULTS / "build-logs.json.gz"
LABEL: Final = "Simulation. Not real customers, not Razorpay data, not income."


def _write(path: Path, value: object) -> None:
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(value, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def _saved(result: RunResult, nothing: RunResult) -> dict[str, Any]:
    return {
        "label": result.setup.label,
        "approach": result.setup.approach,
        "settings": dict(result.setup.settings),
        "comparison": json.loads(json.dumps(as_dict(compare(result.cases, nothing.cases)))),
        "cases": [as_dict(case) for case in result.cases],
        "log_sha256": result.log_sha256,
        "problems": list(result.problems),
    }


async def tune(processes: int) -> None:
    database_url = get_settings().database_url
    if database_url is None:
        raise SystemExit(
            "Set RECLAIMRAIL_DATABASE_URL. Temporary databases are created next to it."
        )
    (purchases,) = open_split(Split.BUILD)
    results = await run_all(
        candidates(), purchases, database_url.get_secret_value(), processes=processes
    )
    compared = compare_all(results)
    chosen = {
        "simple_rules": dict(choose_rules(compared).setup.settings),
        "reclaimrail": dict(choose_reclaimrail(compared).setup.settings),
    }
    locked = lock(chosen)
    nothing = next(result for result in results if result.setup.approach == "do_nothing")
    _write(LOCK_FILE, locked)
    _write(
        BUILD_FILE,
        {
            "label": LABEL,
            "purchases": "build",
            "seed": purchases.seed,
            "lock_sha256": locked["lock_sha256"],
            "chosen": chosen,
            "runs": [_saved(result, nothing) for result in results],
        },
    )
    logs = {result.setup.label: list(result.log) for result in results}
    BUILD_LOGS.write_bytes(gzip.compress(json.dumps(logs, sort_keys=True).encode(), mtime=0))
    print(report())


def check() -> None:
    """Rebuild every saved number from the saved logs."""
    same_product = check_lock(json.loads(LOCK_FILE.read_text(encoding="utf-8")))
    saved = json.loads(BUILD_FILE.read_text(encoding="utf-8"))
    logs = json.loads(gzip.decompress(BUILD_LOGS.read_bytes()))
    (purchases,) = open_split(Split.BUILD)
    nothing = score_cases(purchases, logs["do_nothing"])
    for run in saved["runs"]:
        log = logs[run["label"]]
        cases = score_cases(purchases, log)
        rebuilt = json.loads(json.dumps(as_dict(compare(cases, nothing))))
        if digest(log) != run["log_sha256"] or rebuilt != run["comparison"]:
            raise SystemExit(f"Saved numbers do not match the saved log: {run['label']}")
        if [as_dict(case) for case in cases] != run["cases"]:
            raise SystemExit(f"Saved cases do not match the saved log: {run['label']}")
    print(
        f"OK: {len(saved['runs'])} runs rebuilt from their logs, lock {saved['lock_sha256'][:12]}"
    )
    if not same_product:
        print("Note: the recovery code changed since these runs. The saved numbers are older.")


def _rupees(minor: int) -> str:
    return f"{minor / 100:,.0f}"


def report() -> str:
    saved = json.loads(BUILD_FILE.read_text(encoding="utf-8"))
    chosen = {
        "do_nothing": {},
        "basic_agent": {},
        "reclaimrail (as today)": dict(PRODUCT_SETTINGS),
    } | saved["chosen"]
    rows = [
        LABEL,
        "",
        "| Setup | Paid | Better than nothing (Rs) | Same, unclear failures rare, per 100 (Rs) "
        "| Double payments, all / from recovery | Messages | Person tasks | Left while waiting "
        "| Sales won / lost against nothing |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for run in saved["runs"]:
        comparison, totals = run["comparison"], run["comparison"]["totals"]
        mark = " **chosen**" if chosen.get(run["approach"]) == run["settings"] else ""
        rows.append(
            f"| {run['label']}{mark} | {totals['paid']} of {totals['purchases']} "
            f"| {_rupees(comparison['better_than_nothing_minor'])} "
            f"| {_rupees(comparison['better_per_100_if_unclear_is_rare_minor'])} "
            f"| {totals['double_payments']} / {totals['double_payments_from_recovery']} "
            f"| {totals['messages']} | {totals['person_tasks']} | {totals['lost_while_waiting']} "
            f"| {comparison['extra_sales']} / {comparison['sales_lost_by_acting']} |"
        )
    return "\n".join(rows)


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.simulation", description=__doc__)
    parser.add_argument("command", choices=("tune", "check", "report", "assumptions"))
    parser.add_argument("--processes", type=int, default=4)
    arguments = parser.parse_args()
    if arguments.command == "tune":
        asyncio.run(tune(arguments.processes))
    elif arguments.command == "check":
        check()
    elif arguments.command == "report":
        print(report())
    else:
        print(assumptions_table())


if __name__ == "__main__":
    main()
