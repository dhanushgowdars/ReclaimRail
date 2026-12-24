"""Compare the approaches on the development messages.

uv run python -m app.evaluation.messages   the written rules, and stand-ins for both AIs

Real models have their own command, ``app.evaluation.messages.pilot``.
"""

import argparse
import asyncio
import json
import tempfile
from collections.abc import Sequence
from pathlib import Path

from app.evaluation.messages.dataset import load_development
from app.evaluation.messages.runner import rules_approach, run, run_fingerprint
from app.evaluation.messages.scoring import score
from app.evaluation.messages.stand_ins import stand_in_approaches


def _save(report: object, path: Path | None) -> None:
    text = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if path is None:
        print(text, end="")
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.evaluation.messages")
    parser.add_argument("--report", type=Path, help="where to save the report (default: screen)")
    chosen = parser.parse_args(arguments)
    dataset = load_development()
    approaches = (rules_approach(), *stand_in_approaches())
    with tempfile.TemporaryDirectory() as folder:
        results = asyncio.run(run(dataset, approaches, log=Path(folder) / "log.jsonl"))
    _save(
        {
            "run": run_fingerprint(dataset, approaches),
            "dataset_provenance": dataset.provenance.model_dump(mode="json"),
            "approaches": score(dataset.examples, results),
        },
        chosen.report,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
