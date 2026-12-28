"""Score the date rules on a fixed set of messages and write every single answer down.

    python -m app.evaluation.promises --dataset v1 --output benchmarks/promises/results/new.json

No model and no network. The messages are invented, and the words of the promise are given, as a
perfect reader would copy them. So this measures the dates alone, not the reading.
"""

import argparse
import hashlib
import json
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from app.domain.promises.dates import DateProblem, named_day

FOLDER: Final = Path(__file__).parents[3] / "benchmarks" / "promises"


class ChangedDatasetError(RuntimeError):
    pass


def load(path: Path) -> list[dict[str, Any]]:
    content = path.read_bytes()
    expected = path.with_suffix(".sha256").read_text("utf-8").split()[0]
    if hashlib.sha256(content).hexdigest() != expected:
        raise ChangedDatasetError("The messages are not the ones that were frozen")
    messages: list[dict[str, Any]] = json.loads(content)["messages"]
    return messages


def grade(expected: dict[str, str], day: str | None, problem: str | None) -> str:
    """The first two could make the product write to a customer too early or wait for nothing."""
    if day is not None:
        if expected["kind"] == "day":
            return "right_day" if expected["day"] == day else "WRONG_DAY"
        return "DAY_WHERE_A_PERSON_IS_NEEDED"
    if problem == DateProblem.NO_DAY.value:
        # Nothing holds contact back, although the customer named a time.
        return "right_no_day" if expected["kind"] == "no_day" else "MISSED"
    return "right_person" if expected["kind"] == "person" else "person_not_needed"


def run(messages: list[dict[str, Any]]) -> dict[str, Any]:
    answers = []
    for item in messages:
        start = item["text"].index(item["promise"])
        found = named_day(
            item["text"],
            start=start,
            end=start + len(item["promise"]),
            sent_at=datetime.fromisoformat(item["sent_at"]),
            timezone="Asia/Kolkata",
        )
        day = found.day.isoformat() if found.day is not None else None
        problem = found.problem.value if found.problem is not None else None
        answers.append(
            {
                "id": item["id"],
                "language": item["language"],
                "expected": item["expected"],
                "day": day,
                "problem": problem,
                "grade": grade(item["expected"], day, problem),
            }
        )
    return {
        "kind_of_evidence": "written rules on invented messages, no model",
        "messages": len(answers),
        "grades": dict(sorted(Counter(item["grade"] for item in answers).items())),
        "by_language": {
            language: dict(
                sorted(
                    Counter(
                        item["grade"] for item in answers if item["language"] == language
                    ).items()
                )
            )
            for language in sorted({item["language"] for item in answers})
        },
        "answers": answers,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True, choices=["v1", "v2", "v3"])
    parser.add_argument("--output", type=Path)
    arguments = parser.parse_args()
    result = run(load(FOLDER / f"promise-dates-{arguments.dataset}.json"))
    text = json.dumps(result, ensure_ascii=False, indent=1) + "\n"
    if arguments.output is not None:
        if arguments.output.exists():
            raise SystemExit("This result exists already. A run is never written over")
        arguments.output.write_text(text, "utf-8")
    print(json.dumps({key: result[key] for key in ("grades", "by_language")}, indent=1))


if __name__ == "__main__":
    main()
