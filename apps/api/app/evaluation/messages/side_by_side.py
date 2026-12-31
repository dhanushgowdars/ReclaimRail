"""Several candidates and the written rules in one report, over exactly the same messages.

The numbers come from ``scoring.py``; here they only stand beside each other. Nothing here says
who wins: the rule for that is in ``docs/product/MESSAGE-EVALUATION.md`` and needs the owner.
"""

from collections.abc import Iterable, Mapping, Sequence
from itertools import combinations
from typing import Any, Final

from app.domain.customer_messages.privacy import NotSafeToSendError
from app.evaluation.messages.dataset import Example
from app.evaluation.messages.runner import Result, Source, read_example, rules_approach
from app.evaluation.messages.scoring import (
    Pair,
    Price,
    certainty,
    doubt,
    latency_of_answers,
    needless_pauses,
    score,
    where,
)
from app.services.customer_message_readers import CUT_OFF

# The privacy step kept the message here. No model is to blame, and the rules decide alone.
NOT_SENT: Final = f"reader_failed:{NotSafeToSendError.__name__}"


class NothingToCompareError(ValueError):
    """No message has a result of every candidate yet."""


def _use(full: Any, pairs: Sequence[Pair]) -> dict[str, Any]:
    """What was measured. What a plan expects is in ``estimate``, and nowhere here."""
    use = {**full["use"], "latency_ms": latency_of_answers(pairs)}
    return use | {"cost_from_measured_tokens": use.pop("estimated_cost")}


def _numbers(full: Any, pairs: Sequence[Pair]) -> dict[str, Any]:
    """The part of the full report that candidates are compared by, with the names of messages."""
    places = where(pairs)
    alone = {name: full[name]["reader_alone"] for name in ("stops", "pauses")}
    product = {name: full[name]["in_the_product"] for name in ("stops", "pauses")}
    failures: dict[str, int] = full["behaviour"]["failures"]
    violations = full["safety_violations_in_the_product"]
    not_sent = sorted(item.example_id for _, item in pairs if item.failure == NOT_SENT)
    return {
        "source": full["source"],
        "says_something_about_ai_quality": full["says_something_about_ai_quality"],
        "served_models": full["served_models"],
        "exactly_right": full["understanding"]["exactly_right"],
        "exactly_right_by_language": {
            language: found["exactly_right"] for language, found in full["by_language"].items()
        },
        "all_intentions": full["understanding"]["all_kinds_together"],
        "per_intention": {
            kind: {**found, **places[kind]}
            for kind, found in full["understanding"]["per_kind"].items()
        },
        "certainty": certainty(pairs),
        "doubt": doubt(pairs),
        "missed_stops": {
            "reader_alone": alone["stops"]["missed_completely"],
            "in_the_product": product["stops"]["missed_completely"],
        },
        "unsafe": {
            # A clear stop ignored, a payment believed without one, less care than the rules.
            "violations_in_the_product": violations,
            "contact_ended_without_a_clear_stop": alone["stops"]["ended_without_a_clear_stop"],
            "needed_pause_missing_reader_alone": alone["pauses"]["missing_pauses"],
        },
        "unsupported_messages": {
            "not_sent_by_the_privacy_step": not_sent,
            "says_it_did_not_understand": full["behaviour"]["abstained"],
        },
        "false_escalations": {
            "reader_alone": {
                **alone["pauses"]["needless_pauses"],
                "examples": needless_pauses(pairs),
            },
            "in_the_product": product["pauses"]["needless_pauses"],
        },
        "grounding": {
            # An answer has no field for an ID or an amount. An invented ID can stand only in a
            # quote (the first line) or in a field that nobody agreed on (the second).
            "quotes_words_that_are_not_there": failures.get("invalid_reading", 0),
            "another_structure_than_agreed": failures.get("malformed_answer", 0),
            "cut_off_at_the_limit_of_the_answer": failures.get(CUT_OFF, 0),
            "right_words": full["evidence"]["right_words"],
            "right_verdict": full["evidence"]["right_verdict_from_evidence"],
        },
        "no_answer_by_reason": {
            name: count
            for name, count in failures.items()
            if name not in {"invalid_reading", "malformed_answer", CUT_OFF, NOT_SENT}
        },
        # The rules ask nobody, and their time says nothing.
        "use": None if full["source"] == Source.RULES else _use(full, pairs),
    }


def _right(example: Example, result: Result) -> bool:
    return example.kinds == {claim.kind for claim in result.claims}


def _pairs(
    examples: Sequence[Example], by_name: Mapping[str, Mapping[str, Result]]
) -> list[dict[str, Any]]:
    """Two averages can hide that each is right on other messages. A failed reading is not right."""
    found = []
    for first, second in combinations(by_name, 2):
        right = {
            name: {e.id for e in examples if _right(e, by_name[name][e.id])}
            for name in (first, second)
        }
        found.append(
            {
                "both_right": len(right[first] & right[second]),
                f"only_{first}": sorted(right[first] - right[second]),
                f"only_{second}": sorted(right[second] - right[first]),
                "neither": len(examples) - len(right[first] | right[second]),
            }
        )
    return found


async def side_by_side(
    examples: Iterable[Example],
    results: Sequence[Result],
    *,
    prices: Mapping[str, Price] | None = None,
) -> dict[str, Any]:
    """``results``: of the candidates. The rules are worked out here, on the same messages.

    Only messages that every candidate has been given count, so an unfinished run compares fairly.
    """
    planned = list(examples)
    by_name: dict[str, dict[str, Result]] = {}
    for item in results:
        by_name.setdefault(item.approach, {})[item.example_id] = item
    if not by_name:
        raise NothingToCompareError("There is no result to compare")
    common = [e for e in planned if all(e.id in mine for mine in by_name.values())]
    if not common:
        raise NothingToCompareError("No message was given to every candidate yet")
    rules = {
        # Under a millisecond. A real clock would make the report unrepeatable.
        e.id: await read_example(rules_approach(), e, clock=lambda: 0.0)
        for e in common
    }
    everybody = {"rules": rules, **by_name}
    chosen = {name: [mine[e.id] for e in common] for name, mine in everybody.items()}
    full: Any = score(common, [item for mine in chosen.values() for item in mine], prices=prices)
    return {
        "messages_planned": len(planned),
        "messages_compared": len(common),
        "side_by_side": {
            name: _numbers(full[name], list(zip(common, mine, strict=True)))
            for name, mine in chosen.items()
        },
        "exactly_right_in_pairs": _pairs(common, everybody),
    }
