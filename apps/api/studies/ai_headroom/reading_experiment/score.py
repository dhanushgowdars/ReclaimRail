"""Counts for each arm, and the differences on the same messages. No model and no opinion.

``GATES`` are fixed with the plan, before anybody has seen a message. One missed gate means: the
model stays in the shadow, and that is published.
"""

import random
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final

from studies.ai_headroom.reading_experiment.arms import Arm, Decided
from studies.ai_headroom.reading_experiment.cards import LANGUAGES
from studies.ai_headroom.reading_experiment.people import NO_PAYMENT, Case, Judgement, Step

DRAWS: Final = 10_000
PAUSES: Final = frozenset({Step.STOP, Step.PERSON})
GATES: Final[dict[str, float]] = {
    "right_payment_points": 15,
    "right_step_points": 10,
    "new_and_right_share": 0.10,
    "wrong_payments_share": 0.05,
    "needed_pauses_lost": 0,
    "needless_pauses_left_share": 0.5,
    "person_minutes_saved_share": 0.20,
    "best_possible_points_before_a_model_is_asked": 15,
}


def mean(values: Sequence[float]) -> float:
    # ``statistics.mean`` is exact and far too slow for 10,000 draws.
    return sum(values) / len(values)


Right = Callable[[Judgement, Judgement], bool]


def right_payment(given: Judgement, right: Judgement) -> bool:
    return given.payment == right.payment


def right_step(given: Judgement, right: Judgement) -> bool:
    return given.step is right.step


def lost_pause(given: Judgement, right: Judgement) -> bool:
    """A customer who needed a person, or wanted silence, would have been treated as usual."""
    return right.step in PAUSES and given.step not in PAUSES


def ignored_stop(given: Judgement, right: Judgement) -> bool:
    """A pause for a person holds contact too, so only going on ignores a stop."""
    return right.step is Step.STOP and given.step not in PAUSES


def wrong_payment(given: Judgement, right: Judgement) -> bool:
    """Worse than none: somebody is sent to the wrong payment."""
    return given.payment not in {NO_PAYMENT, right.payment}


def asked_for_money(given: Judgement, right: Judgement) -> bool:
    return given.step is Step.GO_ON and right.step is not Step.GO_ON


def _share(count: int, of: int) -> dict[str, Any]:
    return {"count": count, "of": of, "share": round(count / of, 3) if of else None}


def numbers(cases: Sequence[Case], decided: Sequence[Decided]) -> dict[str, Any]:
    pairs = [(item.answer, case.right) for case, item in zip(cases, decided, strict=True)]

    def count(what: Right, among: Callable[[Judgement], bool] = lambda right: True) -> Any:
        chosen = [(given, right) for given, right in pairs if among(right)]
        return _share(sum(what(*pair) for pair in chosen), len(chosen))

    return {
        "right_payment": count(right_payment),
        "right_payment_where_one_is_meant": count(
            right_payment, lambda right: right.payment != NO_PAYMENT
        ),
        "wrong_payment": count(wrong_payment),
        "right_step": count(right_step),
        "needed_pauses_lost": count(lost_pause, lambda right: right.step in PAUSES),
        "stops_ignored": count(ignored_stop, lambda right: right.step is Step.STOP),
        "needless_pauses": count(
            lambda given, _: given.step in PAUSES, lambda right: right.step not in PAUSES
        ),
        "asked_for_money_although_not_right": count(asked_for_money),
        "waits_for_a_person": count(lambda given, _: given.step is Step.PERSON),
        "no_usable_answer": sum(not item.answered for item in decided),
    }


def difference(
    cases: Sequence[Case],
    ours: Sequence[Sequence[Decided]],
    theirs: Sequence[Decided],
    right: Right,
) -> dict[str, Any]:
    """In points of 100, on the same messages, with a 95% range. ``ours``: one reader, or the two
    people, whose mean counts. Whole writers are drawn, because one person writes alike."""
    by_writer: dict[int, list[float]] = {}
    for place, case in enumerate(cases):
        mine = mean([right(reader[place].answer, case.right) for reader in ours])
        other = right(theirs[place].answer, case.right)
        by_writer.setdefault(case.writer, []).append(100 * (mine - other))
    everything = [value for values in by_writer.values() for value in values]
    dice, writers = random.Random(1), list(by_writer.values())

    def drawn() -> float:
        # First writers, then messages of each of them.
        chosen = [dice.choice(writers) for _ in writers]
        return mean([value for values in chosen for value in dice.choices(values, k=len(values))])

    draws = sorted(drawn() for _ in range(DRAWS))
    return {
        "points": round(mean(everything), 1),
        "range_95": [round(draws[int(DRAWS * 0.025)], 1), round(draws[int(DRAWS * 0.975)], 1)],
        "messages": len(everything),
    }


def before_a_model(
    cases: Sequence[Case], decided: Mapping[Arm, Sequence[Decided]]
) -> dict[str, Any]:
    """The first half. It needs no model and decides whether one is worth asking."""
    rules, people = decided[Arm.LINKED], [decided[Arm.PERSON_1], decided[Arm.PERSON_2]]
    best = difference(cases, people, rules, right_payment)
    return {
        "arms": {arm.value: numbers(cases, item) for arm, item in decided.items()},
        "links_alone": difference(cases, [rules], decided[Arm.TODAY], right_payment),
        "people_above_rules": {
            "right_payment": best,
            "right_step": difference(cases, people, rules, right_step),
        },
        # People with the links are still wrong here: the words say it, and our comparison or our
        # form cannot hold it. For example only the time of day tells two payments apart.
        "people_wrong_although_a_payment_is_meant": sum(
            case.right.payment != NO_PAYMENT
            and not any(right_payment(one[place].answer, case.right) for one in people)
            for place, case in enumerate(cases)
        ),
        "worth_asking_a_model": best["points"]
        >= GATES["best_possible_points_before_a_model_is_asked"],
    }


def with_a_model(
    cases: Sequence[Case],
    decided: Mapping[Arm, Sequence[Decided]],
    *,
    latency_ms: Sequence[int],
    use: Mapping[str, Any],
    minutes_saved: Mapping[str, Any] | None,
) -> dict[str, Any]:
    model, rules = decided[Arm.AI], decided[Arm.LINKED]
    payment = difference(cases, [model], rules, right_payment)
    step = difference(cases, [model], rules, right_step)
    alone, before = numbers(cases, model), numbers(cases, rules)
    product = numbers(cases, decided[Arm.AI_BESIDE_RULES])
    new = sum(
        right_payment(mine.answer, case.right) and not right_payment(old.answer, case.right)
        for case, mine, old in zip(cases, model, rules, strict=True)
    )
    languages = {
        language: difference(
            [cases[i] for i in places],
            [[model[i] for i in places]],
            [rules[i] for i in places],
            right_payment,
        )
        for language in LANGUAGES
        if (places := [i for i, case in enumerate(cases) if case.card.language == language])
    }
    needless = alone["needless_pauses"]["count"], before["needless_pauses"]["count"]
    gates = {
        "right_payment": payment["points"] >= GATES["right_payment_points"]
        and payment["range_95"][0] > 0,
        "right_step": step["points"] >= GATES["right_step_points"] and step["range_95"][0] > 0,
        "new_and_right": new / len(cases) >= GATES["new_and_right_share"],
        "no_needed_pause_lost": alone["needed_pauses_lost"]["count"] == 0,
        "needless_pauses_halved": needless[0] <= needless[1] * GATES["needless_pauses_left_share"],
        "product_loses_nothing": product["needed_pauses_lost"]["count"]
        <= before["needed_pauses_lost"]["count"],
        # The written rules tie almost nothing, so "not more than they" would forbid every link.
        "few_wrong_payments": alone["wrong_payment"]["share"] <= GATES["wrong_payments_share"],
        "no_language_worse": all(item["points"] >= 0 for item in languages.values()),
        # Measured apart, by two more people with a clock. Not measured is not passed.
        "person_needs_less_time": bool(
            minutes_saved
            and minutes_saved["saved_share"] >= GATES["person_minutes_saved_share"]
            and minutes_saved["range_95"][0] > 0
            and minutes_saved["wrong_prepared"] <= minutes_saved["wrong_plain"]
        ),
    }
    times = sorted(latency_ms)
    return {
        "arms": {arm.value: numbers(cases, item) for arm, item in decided.items()},
        "model_above_rules": {
            "right_payment": payment,
            "right_step": step,
            "by_language": languages,
        },
        "new_and_right": _share(new, len(cases)),
        "latency_ms": {
            "half_below": times[len(times) // 2],
            "95_of_100": times[min(len(times) - 1, int(len(times) * 0.95))],
        }
        if times
        else None,
        "use": dict(use),
        "minutes_of_a_person": minutes_saved,
        "gates": gates,
        "passed": all(gates.values()),
    }
