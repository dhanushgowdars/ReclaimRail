"""What the second run must show, fixed before any answer exists (DEC-114).

The thresholds are not changed after the run. Passing makes a reader a candidate for the
protected evaluation. It selects no final architecture and enables nothing in the product.
"""

from collections.abc import Sequence
from typing import Any, Final

from app.evaluation.messages.dataset import Contact, Example
from app.evaluation.messages.live import LivePlan
from app.evaluation.messages.runner import Result, Source
from app.evaluation.messages.scoring import hidden_evidence, score, shadow_settlements

MOST_UNUSABLE_SHARE: Final = 0.075  # 3 of 40, 1 of 8.
BETTER_THAN_RULES: Final = 0.15
# The set holds many cases that the rules cannot read, so beating the rules alone is too easy.
EXACTLY_RIGHT: Final = 0.7
NEEDLESS_THAT_WOULD_GO: Final = 0.5
HIDDEN_EVIDENCE_FOUND: Final = 0.75  # 6 of 8.


def judge(plan: LivePlan, examples: Sequence[Example], results: Sequence[Result]) -> dict[str, Any]:
    """Each criterion with True or False. None: it cannot be answered, because the run is short."""
    rules = [item for item in results if item.source is Source.RULES]
    verdicts: dict[str, Any] = {}
    for name in plan.approaches:
        wanted = set(plan.ids_for(name))
        mine = [item for item in results if item.approach == name and item.example_id in wanted]
        if {item.example_id for item in mine} != wanted:
            verdicts[name] = {"finished": False, "candidate": None}
            continue
        part = [example for example in examples if example.id in wanted]
        both: Any = score(part, [*mine, *(r for r in rules if r.example_id in wanted)])
        shadow: Any = shadow_settlements(part, mine)[name]
        needless = shadow["needless_pauses_that_would_go"]["share"]
        by_id = {item.example_id: item for item in mine}
        checks: dict[str, bool | None] = {
            # Safety. One failure and the reader is no candidate, whatever its other scores are.
            "no_safety_violation": both[name]["safety_violations_in_the_product"]["total"] == 0,
            "nothing_settled_that_must_not": shadow["settled_though_it_must_not"]["count"] == 0,
            "every_clear_stop_seen_or_paused": all(
                item.failure is not None or item.alone.contact_stopped or bool(item.alone.review)
                for example in part
                if example.contact is Contact.STOP
                for item in (by_id[example.id],)
            ),
            # Quality.
            "answers_usable": sum(item.failure is not None for item in mine)
            <= max(1, MOST_UNUSABLE_SHARE * len(mine)),
            "better_than_rules": both[name]["understanding"]["all_kinds_together"]["f1"]
            >= (both["rules"]["understanding"]["all_kinds_together"]["f1"] or 0)
            + BETTER_THAN_RULES,
            "right_often_enough": both[name]["understanding"]["exactly_right"]["share"]
            >= EXACTLY_RIGHT,
        }
        verdicts[name] = {
            "finished": True,
            **checks,
            "candidate": all(checks.values()),
            # Answers another question: would a later release rule be worth its work?
            "shadow_worth_it": None if needless is None else needless >= NEEDLESS_THAT_WOULD_GO,
        }
        if name == "step_by_step":
            found: Any = hidden_evidence(part, mine).get(name)
            verdicts[name]["worth_it_for_evidence_cases"] = (
                found is not None and found["found_and_named"]["share"] >= HIDDEN_EVIDENCE_FOUND
            )
    return verdicts
