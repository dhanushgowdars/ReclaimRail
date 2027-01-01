"""From the folder of the people to the two reports. Nothing here can reach a provider.

The model is asked by ``app.evaluation.messages.compare run`` alone, with its own plan, lock and
budget. This file only reads what that run saved.
"""

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from app.evaluation.messages.compare_plan import ComparisonPlan
from app.evaluation.messages.compare_run import report_external
from app.evaluation.messages.runner import saved_lines
from app.evaluation.missed_stops.external import ExternalSetError, read_folder
from studies.ai_headroom.reading_experiment import people, workload
from studies.ai_headroom.reading_experiment.arms import Arm, decide_all
from studies.ai_headroom.reading_experiment.score import GATES, before_a_model, with_a_model

KIND: Final = "messages of other people about invented purchases. No real customer, no money"


class NotReadyError(ValueError):
    """The set is too small, or nobody may be asked yet."""


def _opened(folder: Path, sealed: Mapping[str, Any]) -> people.Collected:
    if people.seal_all(folder) != sealed:
        raise ExternalSetError("This is not the set that was sealed")
    return people.collect(folder)


def report_before(folder: Path, sealed: Mapping[str, Any]) -> dict[str, Any]:
    """Rules, rules with links, and people with links. Is there anything left for a model?"""
    collected = _opened(folder, sealed)
    problems = people.not_enough(sealed)
    found = before_a_model(collected.cases, decide_all(collected.cases))
    return {
        "kind_of_evidence": KIND,
        "gates_fixed_before": GATES,
        "not_enough_because": problems,
        "minutes_of_a_reader_for_one_message": [round(item, 2) for item in collected.minutes],
        **found,
        "a_model_may_be_proposed": not problems and found["worth_asking_a_model"],
    }


def report(
    folder: Path,
    sealed: Mapping[str, Any],
    plan: ComparisonPlan,
    answers: Path,
    *,
    timed: tuple[str, str] | None = None,
) -> dict[str, Any]:
    """Needs a finished run of exactly this plan over exactly these messages."""
    collected = _opened(folder, sealed)
    if len(plan.candidates) != 1:
        raise NotReadyError("This experiment asks one model")
    asked = report_external(plan, answers, external=folder, sealed=sealed["external"])
    if not asked["complete"]:
        raise NotReadyError("The run is not finished. Half a run is never scored")
    ids = [item.id for item in read_folder(folder).messages.messages]
    lines = {
        ids[int(line["message"][2:]) - 1]: line
        for line in map(json.loads, saved_lines(answers / "noticed.jsonl")[1:])
    }
    decided = decide_all(collected.cases, {name: line["reading"] for name, line in lines.items()})
    # The prepared case rests on the reading of the model, because that is what would be built.
    minutes = (
        workload.measure(folder, timed, collected.cases, decided[Arm.AI])
        if timed is not None
        else None
    )
    return {
        "kind_of_evidence": KIND,
        "gates_fixed_before": GATES,
        "not_enough_because": people.not_enough(sealed),
        **with_a_model(
            collected.cases,
            decided,
            latency_ms=[lines[case.id]["latency_ms"] for case in collected.cases],
            use=asked["use_of_the_whole_run"],
            minutes_saved=minutes,
        ),
        "_lines": lines,
    }
