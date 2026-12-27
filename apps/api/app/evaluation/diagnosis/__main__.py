"""Score the diagnosis on the frozen sets. No network, no database, no model.

uv run python -m app.evaluation.diagnosis --report benchmarks/diagnosis/results/<name>.json
"""

import argparse
import json
from collections.abc import Sequence
from pathlib import Path

from app.evaluation.diagnosis.dataset import (
    CASES,
    REASONS,
    digest_of,
    load_cases,
    load_reason_labels,
)
from app.evaluation.diagnosis.scoring import APPROACHES, score_cases, score_reasons
from app.integrations.razorpay.error_catalog import diagnose_attempt


def report() -> dict[str, object]:
    cases, labels = load_cases(), load_reason_labels()
    return {
        "kind": "AUTOMATED RUN on invented cases. No real payment and no model.",
        "sets": {CASES: digest_of(CASES), REASONS: digest_of(REASONS)},
        "eff_01": {
            name: score_cases(cases, approach, diagnose_attempt)
            for name, approach in APPROACHES.items()
        },
        "model": "NOT RUN. No answer of a real model exists for these cases.",
        "documented_reasons": score_reasons(labels, diagnose_attempt),
    }


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.evaluation.diagnosis")
    parser.add_argument("--report", type=Path, help="where to save the report (default: screen)")
    chosen = parser.parse_args(arguments)
    text = json.dumps(report(), ensure_ascii=False, indent=2) + "\n"
    if chosen.report is None:
        print(text, end="")
    else:
        chosen.report.parent.mkdir(parents=True, exist_ok=True)
        chosen.report.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
