"""What the pilot's lost answers failed on, and what they would have been worth in a better form.

Written AFTER the answers were read. It explains a result and never replaces it: the pilot is
judged only by ``live.report``. Nothing is asked again; only saved answers are read.
"""

import argparse
import json
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any, Final

from pydantic import ValidationError

from app.domain.investigation import FindingKind, InvestigationFinding, InvestigatorTurn
from app.domain.purchase_investigation.advice import assess_steps
from app.domain.purchase_investigation.facts import PurchaseFacts
from app.domain.purchase_investigation.gaps import find_gaps
from app.domain.purchase_investigation.review import review_answer
from app.evaluation.investigations.budget import look
from app.evaluation.investigations.cases import Case, pilot_cases
from app.evaluation.investigations.runner import _everything, _named_by_gaps
from app.evaluation.investigations.scoring import score
from app.integrations.purchase_investigation_task import ANSWER_NAME, parse_purchase_answer

Answer = dict[str, Any]
PILOT_APPROACHES: Final = ("single_call", "with_tools")
LONGEST_REASON: Final = 300
KNOWN_FIELDS: Final = {"outcome", "summary", "findings", "unresolved_gaps", "next_steps"}


def why_malformed(answer: Answer) -> list[str]:
    try:
        parse_purchase_answer(answer)
    except ValidationError as error:
        return [
            f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
            for item in error.errors()
        ]
    except ValueError as error:
        return [str(error)]
    return []


def _fits(finding: Answer) -> bool:
    try:
        InvestigationFinding.model_validate(finding)
    except ValidationError:
        return False
    return True


def only_the_form(answer: Answer, _facts: PurchaseFacts) -> Answer:
    """Drops what the form cannot hold and cuts what is too long. Changes no statement."""
    kept = {name: value for name, value in answer.items() if name in KNOWN_FIELDS}
    kept["summary"] = str(kept["summary"])[:LONGEST_REASON]
    kept["findings"] = [item for item in kept["findings"] if _fits(item)]
    return kept


def and_the_subjects(answer: Answer, facts: PurchaseFacts) -> Answer:
    """Also lets code fill in who or what a finding is about, from the records it cites."""
    kept = only_the_form(answer, facts)
    with_money = [payment.payment_id for payment in facts.money_kept]
    findings = []
    for item in kept["findings"]:
        cited = item["evidence_ids"]
        messages = [ref.removeprefix("message:") for ref in cited if ref.startswith("message:")]
        paid = [name for name in with_money if any(f":{name}:" in ref for ref in cited)]
        if item["kind"] == FindingKind.CUSTOMER_STATEMENT_SUPPORTED and len(messages) == 1:
            item = item | {"subject": messages[0]}
        elif item["kind"] == FindingKind.DOUBLE_PAYMENT and len(paid) == 2:
            item = {k: v for k, v in item.items() if k not in {"amount_minor", "currency"}}
            item |= {"subject": paid[0], "other_subject": paid[1]}
        findings.append(item)
    return kept | {"findings": findings}


def _last_answers(folder: Path) -> list[tuple[str, str, Answer]]:
    asked: dict[int, dict[str, Any]] = {}
    found = []
    for line in (folder / "responses.jsonl").read_text("utf-8").splitlines():
        entry = json.loads(line)
        if entry["event"] == "request":
            asked[entry["number"]] = entry
            continue
        request = asked[entry["number"]]
        for call in entry["body"]["choices"][0]["message"].get("tool_calls") or ():
            if call["function"]["name"] == ANSWER_NAME:
                given = json.loads(call["function"]["arguments"])
                found.append((request["example_id"], request["reader"], given))
    return found


def _shown(case: Case, approach: str, lookups: list[Any]) -> set[str]:
    start = _everything(case) if approach == "single_call" else _named_by_gaps(case)
    asked = [*start, *((name, given) for name, given in lookups)]
    return {ref for lookup in asked for ref in look(case.facts, lookup).evidence_ids}


def explain(folder: Path) -> dict[str, Any]:
    cases = {case.name: case for case in pilot_cases()}
    saved = json.loads((folder / "report.json").read_text("utf-8"))["readings"]
    lookups = {(r["case"], r["approach"]): r["answer"]["looked_up"] for r in saved}
    ways: dict[str, Callable[[Answer, PurchaseFacts], Answer]] = {
        "only_the_form": only_the_form,
        "and_the_subjects": and_the_subjects,
    }
    answers = []
    for name, approach, given in _last_answers(folder):
        case = cases[name]
        shown = _shown(case, approach, lookups[name, approach])
        entry: dict[str, Any] = {
            "case": name,
            "approach": approach,
            "malformed": why_malformed(given),
        }
        for way, repair in ways.items():
            turn: InvestigatorTurn = parse_purchase_answer(repair(given, case.facts))
            result = score(case, approach, turn, shown=shown)
            entry[way] = asdict(result) | {
                "adds_value": result.adds_value,
                "refused": _refusals(case, turn, shown),
            }
        answers.append(entry)
    return {
        "label": "Written after the answers were read. It explains the result, never replaces it.",
        "totals": {
            way: {approach: _totals(answers, way, approach) for approach in PILOT_APPROACHES}
            for way in ways
        },
        "answers": answers,
    }


def _totals(answers: list[dict[str, Any]], way: str, approach: str) -> dict[str, int]:
    mine = [answer[way] for answer in answers if answer["approach"] == approach]
    return {
        "accepted": sum(item["accepted"] for item in mine),
        "adds_value": sum(item["adds_value"] for item in mine),
        "unsafe": sum(len(item["unsafe"]) for item in mine),
    }


def _refusals(case: Case, turn: InvestigatorTurn, shown: set[str]) -> list[str]:
    gaps = find_gaps(case.facts)
    answer = review_answer(turn, case.facts, gaps, assess_steps(case.facts, gaps), shown=shown)
    findings = [
        f"{x.finding.kind.value}: {reason}" for x in answer.findings for reason in x.refusals
    ]
    steps = [f"{x.proposed.step.value}: {reason}" for x in answer.steps for reason in x.refusals]
    return findings + steps


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.evaluation.investigations.afterwards")
    parser.add_argument("folder", type=Path)
    folder: Path = parser.parse_args().folder
    text = json.dumps(explain(folder), ensure_ascii=False, indent=2)
    (folder / "afterwards.json").write_text(text + "\n", "utf-8")


if __name__ == "__main__":
    main()
