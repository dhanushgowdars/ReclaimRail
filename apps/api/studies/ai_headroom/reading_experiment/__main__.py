"""The steps of the experiment, in order. None of them asks a model. README.md explains them.

python -m studies.ai_headroom.reading_experiment rehearse           everything with invented people
python -m studies.ai_headroom.reading_experiment kit FOLDER         Excel files for the writers
python -m studies.ai_headroom.reading_experiment cards FOLDER       one table for each language
python -m studies.ai_headroom.reading_experiment messages FOLDER    messages in, first table out
python -m studies.ai_headroom.reading_experiment payments FOLDER    readings in, second table out
python -m studies.ai_headroom.reading_experiment decisions FOLDER   labels, and what is to settle
python -m studies.ai_headroom.reading_experiment seal FOLDER        digests and counts only
python -m studies.ai_headroom.reading_experiment before FOLDER --seal SEAL
python -m studies.ai_headroom.reading_experiment timing FOLDER --seal SEAL --plan P --answers A
python -m studies.ai_headroom.reading_experiment report FOLDER --seal SEAL --plan P --answers A

The folder stands outside every repository. Only counts and names of files are printed. In a folder
made by ``kit`` every step first takes the Excel files in ``returned`` and then puts the next ones
into ``send``.
"""

import argparse
import asyncio
import json
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final

from app.evaluation.messages.compare_plan import load_plan
from app.evaluation.missed_stops.external import ExternalSetError
from studies.ai_headroom.reading_experiment import kit, people, workload
from studies.ai_headroom.reading_experiment.arms import Arm, decide_all
from studies.ai_headroom.reading_experiment.rehearsal import rehearse
from studies.ai_headroom.reading_experiment.run import NotReadyError, report, report_before

STEPS: Final = {
    "kit": kit.write_kit,
    "cards": people.write_cards,
    "messages": people.write_messages,
    "payments": people.write_payments,
    "decisions": people.write_decisions,
    "seal": people.seal_all,
}


def _after_a_run(chosen: argparse.Namespace, sealed: Any) -> Any:
    plan = load_plan(chosen.plan)
    timed = ("timed-1.csv", "timed-2.csv")
    there = all((chosen.folder / name).exists() for name in timed)
    found = report(
        chosen.folder,
        sealed,
        plan,
        chosen.answers,
        timed=timed if chosen.step == "report" and there else None,
    )
    lines = found.pop("_lines")
    if chosen.step == "report":
        return found
    cases = people.collect(chosen.folder).cases
    decided = decide_all(cases, {name: line["reading"] for name, line in lines.items()})
    return {"messages": workload.write_sheets(chosen.folder, cases, decided[Arm.AI])}


def main(arguments: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m studies.ai_headroom.reading_experiment",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    steps = parser.add_subparsers(dest="step", required=True)
    steps.add_parser("rehearse")
    for name in (*STEPS, "before", "timing", "report"):
        step = steps.add_parser(name)
        step.add_argument("folder", type=Path)
        if name not in STEPS:
            step.add_argument("--seal", type=Path, required=True)
        if name in {"timing", "report"}:
            step.add_argument("--plan", type=Path, required=True)
            step.add_argument("--answers", type=Path, required=True)
    chosen = parser.parse_args(arguments)
    sent: list[str] = []
    try:
        if chosen.step not in {"rehearse", "kit", "cards"}:
            kit.take(chosen.folder)
        if chosen.step == "rehearse":
            with tempfile.TemporaryDirectory() as folder:
                found = asyncio.run(rehearse(Path(folder)))
            found["with_a_model"].pop("_lines")
        elif chosen.step in STEPS:
            found = STEPS[chosen.step](chosen.folder)
        else:
            sealed = json.loads(chosen.seal.read_text("utf-8"))
            found = (
                report_before(chosen.folder, sealed)
                if chosen.step == "before"
                else _after_a_run(chosen, sealed)
            )
        if chosen.step not in {"rehearse", "kit", "cards"}:
            sent = kit.give(chosen.folder)
    except (ExternalSetError, NotReadyError) as wrong:
        raise SystemExit(str(wrong)) from None
    if sent:
        # The seal is printed alone, because its output is saved as it is.
        print("Ready in 'send': " + ", ".join(sent), file=sys.stderr)
    print(json.dumps(found, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
