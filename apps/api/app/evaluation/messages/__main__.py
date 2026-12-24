"""Compare the approaches on the development messages.

uv run python -m app.evaluation.messages                 rules, and stand-ins for both AIs
uv run python -m app.evaluation.messages --plan p.json   real models. Locked today
"""

import argparse
import asyncio
import json
import tempfile
from collections.abc import Sequence
from pathlib import Path

from app.core.config import get_settings
from app.evaluation.messages.dataset import load_development
from app.evaluation.messages.live import LiveLimits, LivePlan, live_approaches
from app.evaluation.messages.runner import (
    Approach,
    StopRunError,
    read_log,
    rules_approach,
    run,
    run_fingerprint,
)
from app.evaluation.messages.scoring import Price, score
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
    parser.add_argument("--plan", type=Path, help="an approved plan for real models")
    parser.add_argument("--report", type=Path, help="where to save the report (default: screen)")
    chosen = parser.parse_args(arguments)
    dataset = load_development()
    approaches: tuple[Approach, ...]
    prices: dict[str, Price] | None = None
    if chosen.plan is None:
        approaches = (rules_approach(), *stand_in_approaches())
        with tempfile.TemporaryDirectory() as folder:
            results = asyncio.run(run(dataset, approaches, log=Path(folder) / "log.jsonl"))
    else:
        plan = LivePlan.model_validate_json(chosen.plan.read_text(encoding="utf-8"))
        approaches = (rules_approach(), *live_approaches(plan, get_settings()))
        limits = LiveLimits(plan)
        if plan.log.exists():
            limits.resume(read_log(plan.log)[1])
        try:
            results = asyncio.run(
                run(
                    dataset,
                    approaches,
                    log=plan.log,
                    before_each=limits.before_each,
                    after_each=limits.after_each,
                )
            )
        except StopRunError as reason:
            print(f"Stopped after {limits.calls} calls: {reason}. The log can be continued.")
            return 2
        prices = {str(name): plan.price for name in plan.approaches}
    _save(
        {
            "run": run_fingerprint(dataset, approaches),
            "dataset_provenance": dataset.provenance.model_dump(mode="json"),
            "approaches": score(dataset.examples, results, prices=prices),
        },
        chosen.report,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
