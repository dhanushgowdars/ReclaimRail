"""Why did the second investigator pilot show no value? Counted from its saved answers.

    uv run python -m studies.ai_headroom.pilot_2_afterwards            prints it
    uv run python -m studies.ai_headroom.pilot_2_afterwards --save     writes the file beside it

Written AFTER the answers were read. It explains the result and never replaces it: the pilot is
judged only by ``second_live.second_report`` with the criteria that were fixed before. No model is
asked; the saved answers are played again, and the frozen cases, rules and questions only read.
"""

import argparse
import asyncio
import json
from collections import Counter
from collections.abc import Collection
from pathlib import Path
from typing import Any, Final

from app.domain.customer_messages.claims import ClaimKind
from app.domain.investigation import NextStep
from app.domain.purchase_investigation.advice import StepRefusal, assess_steps
from app.domain.purchase_investigation.facts import PaymentStatus, PurchaseFacts
from app.domain.purchase_investigation.gaps import GapKind, find_gaps
from app.domain.purchase_investigation.review import GapStatus, review_answer
from app.evaluation.investigations.live import Replayed, replay
from app.evaluation.investigations.second_cases import SecondCase, second_pilot_cases
from app.evaluation.investigations.second_live import SECOND, SecondPilotPlan
from app.evaluation.investigations.second_runner import FOCUSED
from app.evaluation.investigations.second_scoring import _joins, _touches
from app.integrations.purchase_investigation_task import ANSWER_NAME

API: Final = Path(__file__).resolve().parents[2]
PILOTS: Final = API / "benchmarks/investigation-pilots"
RESULTS: Final = Path(__file__).with_name("pilot-2-afterwards.json")
APPROACHES: Final = ("single_call", "with_tools")
# Each step gives the answer more than the one before. None of them is a result.
LADDER: Final = (
    "as_scored",
    "if_only_the_bad_parts_were_refused",
    "if_any_step_with_both_records_counted",
    "if_both_records_anywhere_in_the_answer_counted",
)


def _first_requests(folder: Path) -> dict[tuple[str, str], dict[str, Any]]:
    """What stood in front of the model at its first turn of each reading."""
    found: dict[tuple[str, str], dict[str, Any]] = {}
    for line in (folder / "responses.jsonl").read_text("utf-8").splitlines():
        entry = json.loads(line)
        if entry["event"] != "request" or not entry["example_id"]:
            continue
        text = entry["messages"][0]["content"]
        seen = json.loads(text[text.index("{") :])
        found.setdefault((entry["example_id"], entry["reader"]), seen)
    return found


def _in_view(seen: dict[str, Any]) -> set[str]:
    """Every evidence ID of the first request, also those inside a row."""
    ids: set[str] = set()

    def walk(value: object) -> None:
        if isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, str) and ":" in value:
            ids.add(value)

    walk(seen["evidence_already_read"])
    return ids


def _both(case: SecondCase, cited: Collection[str]) -> bool:
    return any(_touches(joined.groups, cited) for joined in case.joined)


def _reading(item: Replayed, seen: dict[str, Any]) -> dict[str, Any]:
    case: SecondCase = item.case
    facts, shown = case.facts, item.played.shown
    gaps = find_gaps(facts)
    turn = FOCUSED.answered(item.turns[-1], facts, shown=shown)
    answer = review_answer(turn, facts, gaps, assess_steps(facts, gaps), shown=shown)
    cited = {ref for finding in turn.findings for ref in finding.evidence_ids}
    cited |= {ref for step in turn.next_steps for ref in step.evidence_ids}
    alone = [
        step.proposed
        for step in answer.steps
        if not set(step.refusals) - {StepRefusal.CONCLUSION_REFUSED.value}
    ]
    steps = [(step.step, step.evidence_ids) for step in turn.next_steps]
    undecided = [gap for gap in gaps if gap.kind is GapKind.PAYMENT_UNDECIDED]
    passed = {gap.gap.key for gap in answer.gaps if gap.status is GapStatus.PASSED_OVER}
    new_payment = [
        step for step in answer.steps if step.proposed.step is NextStep.SUGGEST_RECOVERY_ACTION
    ]
    return {
        "case": case.name,
        "approach": item.saved["approach"],
        "accepted": item.played.score.accepted,
        "can_show_value": bool(case.joined),
        "connection_in_view_at_the_first_turn": _both(case, _in_view(seen)),
        "lists_with_unread_pages": [
            view["tool"]
            for view in seen["evidence_already_read"]
            if view["page"] < view["pages"] and not _every_page(view, seen)
        ],
        "lookups_left": seen["lookups_left"],
        "lookups_made": sum(turn.tool_name is not None for turn in item.turns),
        "answer_refused_because": [problem.value for problem in answer.problems],
        "findings_refused_because": dict(
            Counter(
                f"{found.finding.kind.value}: {reason}"
                for found in answer.findings
                for reason in found.refusals
            )
        ),
        "undecided_payments": len(undecided),
        "undecided_payments_passed_over": sum(gap.key in passed for gap in undecided),
        "asks_for_a_new_payment": bool(new_payment),
        "new_payment_refused_because": [
            reason
            for step in new_payment
            for reason in step.refusals
            if reason != StepRefusal.CONCLUSION_REFUSED.value
        ],
        "value": {
            LADDER[0]: item.played.score.adds_value,
            LADDER[1]: any(
                step.step in joined.steps and _joins(joined, step.evidence_ids)
                for joined in case.joined
                for step in alone
            ),
            LADDER[2]: any(
                _joins(joined, given) for joined in case.joined for _step, given in steps
            ),
            LADDER[3]: _both(case, cited),
        },
    }


def four_comparisons(facts: PurchaseFacts) -> list[tuple[str, str]]:
    """What plain code would tie together here. Written with the six cases in view.

    So it says what the cases ask for, and nothing about other purchases. It is no product rule.
    """
    found = []
    for said in facts.statements:
        if said.kind is ClaimKind.MONEY_DEBITED:
            tied = [p for p in facts.payments if p.status is PaymentStatus.REFUNDED]
        elif said.kind is ClaimKind.PAYMENT_MADE and said.amount_minor is not None:
            tied = [p for p in facts.open_payments if p.amount_minor == said.amount_minor]
        elif said.kind is ClaimKind.PROMISE_TO_PAY:
            tied = [p for p in facts.open_payments if p.created_at > said.sent_at]
        else:
            tied = []
        # Two that fit are no answer.
        if len(tied) == 1:
            found.append((said.evidence_id, tied[0].evidence_id))
    found += [
        (approval.evidence_id, outage.evidence_id)
        for approval in facts.approvals
        for outage in facts.active_incidents
        if not approval.usable and approval.requested_at < outage.first_seen_at
    ]
    return found


def _plain_code() -> dict[str, Any]:
    cases = second_pilot_cases()
    made = {case.name: four_comparisons(case.facts) for case in cases}
    return {
        "right_connections": sum(
            any(_joins(joined, pair) for pair in made[case.name])
            for case in cases
            for joined in case.joined
        ),
        "of": sum(len(case.joined) for case in cases),
        "wrong_connections": sum(
            not any(_joins(joined, pair) for joined in case.joined)
            for case in cases
            for pair in made[case.name]
        ),
    }


def _every_page(view: dict[str, Any], seen: dict[str, Any]) -> bool:
    pages = {v["page"] for v in seen["evidence_already_read"] if v["tool"] == view["tool"]}
    return len(pages) == view["pages"]


def _lookups_of(pilot: str) -> int:
    """Lookups of the investigator, from the raw answers of a pilot."""
    made = 0
    readers: dict[int, str] = {}
    for line in (PILOTS / pilot / "responses.jsonl").read_text("utf-8").splitlines():
        entry = json.loads(line)
        if entry["event"] == "request":
            readers[entry["number"]] = entry["reader"]
            continue
        for choice in (entry.get("body") or {}).get("choices", ()):
            for call in choice["message"].get("tool_calls") or ():
                made += (
                    readers[entry["number"]] == "with_tools"
                    and call["function"]["name"] != ANSWER_NAME
                )
    return made


async def _readings() -> list[dict[str, Any]]:
    folder = PILOTS / "pilot-2"
    plan = SecondPilotPlan.model_validate_json((folder / "plan.json").read_text("utf-8"))
    seen = _first_requests(folder)
    return [
        _reading(item, seen[item.saved["case"], item.saved["approach"]])
        async for item in replay(plan, folder, SECOND)
    ]


def _totals(readings: list[dict[str, Any]], approach: str) -> dict[str, Any]:
    mine = [item for item in readings if item["approach"] == approach]
    gains = [item for item in mine if item["can_show_value"]]
    return {
        "readings": len(mine),
        "accepted": sum(item["accepted"] for item in mine),
        "cases_that_can_show_value": len(gains),
        "connection_in_view_without_a_lookup": sum(
            item["connection_in_view_at_the_first_turn"] for item in gains
        ),
        "lookups_left": sum(item["lookups_left"] for item in mine),
        "lookups_made": sum(item["lookups_made"] for item in mine),
        "undecided_payments": sum(item["undecided_payments"] for item in mine),
        "undecided_payments_passed_over": sum(
            item["undecided_payments_passed_over"] for item in mine
        ),
        "asks_for_a_new_payment": sum(item["asks_for_a_new_payment"] for item in mine),
        "of_these_while_a_payment_is_undecided": sum(
            item["asks_for_a_new_payment"] and item["undecided_payments"] > 0 for item in mine
        ),
        "of_these_refused_by_the_rules": sum(
            bool(item["new_payment_refused_because"]) for item in mine
        ),
        "value": {step: sum(item["value"][step] for item in mine) for step in LADDER},
    }


def build() -> dict[str, Any]:
    readings = asyncio.run(_readings())
    return {
        "label": "Written after the answers were read. It explains the result, never replaces it.",
        "totals": {approach: _totals(readings, approach) for approach in APPROACHES},
        "lookups_of_the_investigator": {
            pilot: _lookups_of(pilot) for pilot in ("pilot-1", "pilot-2")
        },
        "four_comparisons_by_plain_code": _plain_code(),
        "readings": readings,
    }


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m studies.ai_headroom.pilot_2_afterwards")
    parser.add_argument("--save", action="store_true")
    text = json.dumps(build(), ensure_ascii=False, indent=2) + "\n"
    if parser.parse_args().save:
        RESULTS.write_text(text, "utf-8")
    print(text, end="")


if __name__ == "__main__":
    main()
