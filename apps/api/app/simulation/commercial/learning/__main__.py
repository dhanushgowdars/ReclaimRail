"""python -m app.simulation.commercial.learning declare | run | check | saved

SIMULATION. No network, no AI, no Razorpay, no database. `declare` writes down what will be run
and when it counts as passed; `run` runs exactly that once; `check` works out the saved summary
again from the raw results; `saved` answers EFF-03 and EFF-04 from the saved smoke run of M2.
"""

import argparse
import gzip
import json
from pathlib import Path
from typing import Any, Final

from app.simulation.commercial.learning.saved import answer
from app.simulation.commercial.learning.study import HERE, code, declaration, run, summary
from app.simulation.runner import no_network

RESULTS: Final = HERE / "results"
DECLARED: Final = RESULTS / "declared.json"
RAW: Final = RESULTS / "raw.json.gz"
SUMMARY: Final = RESULTS / "summary.json"
SAVED: Final = RESULTS / "eff-03-04.json"


def write(path: Path, value: object) -> None:
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(value, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def raw() -> Any:
    return json.loads(gzip.decompress(RAW.read_bytes()))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("declare", "run", "check", "saved"))
    command = parser.parse_args().command
    if command == "declare":
        if DECLARED.exists():
            raise SystemExit("The study is declared already")
        write(DECLARED, declaration())
    elif command == "run":
        if RAW.exists():
            raise SystemExit("This study has its result. It is not repeated until it looks good.")
        if json.loads(json.dumps(declaration())) != read(DECLARED):
            raise SystemExit("The code or the plan is not the declared one")
        with no_network():
            found = run()
        # The raw results first: a mistake in the summary must not cost them.
        RAW.write_bytes(gzip.compress(json.dumps(found, separators=(",", ":")).encode(), mtime=0))
        write(SUMMARY, summary(found))
        print(json.dumps(read(SUMMARY), indent=1))
    elif command == "check":
        if json.loads(json.dumps(summary(raw()))) != read(SUMMARY):
            raise SystemExit("The saved summary does not follow from the raw results")
        same = "unchanged" if code() == read(DECLARED)["code_sha256"] else "CHANGED since the run"
        failed = [name for name, passed in read(SUMMARY)["checks"].items() if not passed]
        print(f"The summary follows from the raw results. Code: {same}. Missed: {failed or 'none'}")
    else:
        write(SAVED, answer())
        print(json.dumps(read(SAVED), indent=1))


if __name__ == "__main__":
    main()
