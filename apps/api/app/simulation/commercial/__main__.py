"""python -m app.simulation.commercial assumptions | declare | smoke | check | sensitivity

SIMULATION. No network, no AI, no Razorpay. `declare` writes down what will be run; `smoke` runs
exactly that once; `check` computes the saved numbers again from the saved logs. `smoke` needs
RECLAIMRAIL_DATABASE_URL for the real services and uses throwaway databases next to it.
`assumptions --file changes.json` shows the table with your own values.
"""

import argparse
import asyncio
import gzip
import json
from pathlib import Path
from typing import Any, Final

from app.core.config import get_settings
from app.simulation.commercial.assumptions import DEFAULTS, load, table
from app.simulation.commercial.runner import (
    HERE,
    Plan,
    code,
    declaration,
    rebuild,
    sensitivity,
    smoke,
)

RESULTS: Final = HERE / "results"
DECLARED: Final = RESULTS / "declared.json"
RESULT: Final = RESULTS / "results.json"
LOGS: Final = RESULTS / "logs.json.gz"
SENSITIVITY: Final = RESULTS / "sensitivity.json"


def _write(path: Path, value: object) -> None:
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(value, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _shown(result: dict[str, Any]) -> str:
    rows = [f"{'':24}{'sales':>6}{'won':>5}{'lost':>5}{'extra net Rs':>14}{'twice':>6}{'tasks':>6}"]
    for name, item in result["comparisons"].items():
        totals = item["totals"]
        rows.append(
            f"{name:24}{totals['sales']:>6}{item['sales_won']:>5}{item['sales_lost']:>5}"
            f"{item['extra_net_minor'] / 100:>14,.0f}"
            f"{totals['duplicate_captures_by_recovery']:>6}{totals['person_tasks']:>6}"
        )
    rows += [f"{name}: {why}" for name, why in result["not_run"].items()]
    rows += [
        f"{name}: {len(items)} problems" for name, items in result["problems"].items() if items
    ]
    return "\n".join(rows)


async def _smoke() -> str:
    declared = _read(DECLARED)
    if RESULT.exists():
        raise SystemExit("This smoke run has its result. It is not repeated until it looks good.")
    if json.loads(json.dumps(declaration(Plan()))) != declared:
        raise SystemExit("Code, assumptions or checkouts are not the declared ones")
    url = get_settings().database_url
    if url is None:
        raise SystemExit("Set RECLAIMRAIL_DATABASE_URL")
    result, logs = await smoke(Plan(), server_url=url.get_secret_value())
    _write(RESULT, result)
    LOGS.write_bytes(gzip.compress(json.dumps(logs, separators=(",", ":")).encode(), mtime=0))
    return _shown(result)


def _check() -> str:
    declared, result = _read(DECLARED), _read(RESULT)
    logs = json.loads(gzip.decompress(LOGS.read_bytes()))
    if wrong := rebuild(declared, result, logs):
        raise SystemExit("\n".join(wrong))
    same = "unchanged" if code() == declared["code_sha256"] else "CHANGED since the run"
    return f"{_shown(result)}\nThe saved numbers follow from the saved logs. Code: {same}."


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command", choices=("assumptions", "declare", "smoke", "check", "sensitivity")
    )
    parser.add_argument("--file", type=Path, help="JSON file with changed assumptions")
    chosen = parser.parse_args()
    if chosen.file and chosen.command != "assumptions":
        parser.error("Changed assumptions are for looking and for tests. The runs use the defaults")
    if chosen.command == "assumptions":
        print(table(load(chosen.file) if chosen.file else DEFAULTS))
    elif chosen.command == "declare":
        if DECLARED.exists():
            raise SystemExit("The smoke run is declared already")
        _write(DECLARED, declaration(Plan()))
        print(f"Declared: {DECLARED}")
    elif chosen.command == "smoke":
        print(asyncio.run(_smoke()))
    elif chosen.command == "check":
        print(_check())
    else:
        found = asyncio.run(sensitivity(Plan(seeds=("m2-smoke-1", "m2-smoke-2"))))
        _write(SENSITIVITY, found)
        print(f"Written: {SENSITIVITY}")


if __name__ == "__main__":
    main()
