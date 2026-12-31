"""Scores from saved results. Definitions: ``docs/product/MESSAGE-EVALUATION.md``.

Counts come first, because many groups are small. A share without cases is ``None``, never 0 or 1.
"""

import math
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from app.domain.customer_messages.claims import (
    PAID_KINDS,
    REFUSED_FINDINGS,
    Certainty,
    ClaimKind,
    ClaimVerdict,
    ReviewReason,
)
from app.domain.customer_messages.shadow import ShadowAnswer
from app.evaluation.messages.dataset import Contact, Example, ExpectedClaim, Pause, Situation
from app.evaluation.messages.runner import Outcome, ReadClaim, Result, Source
from app.evaluation.messages.situations import HIDDEN

SAME_WORDS: Final = 0.5
_NO_PAYMENT_SUCCEEDED: Final = frozenset(
    {
        Situation.FAILED,
        Situation.FAILED_OLD,
        Situation.UNDECIDED,
        Situation.NOTHING,
        # The checker has no evidence of a success, so it must not call a claim supported.
        Situation.WEBHOOK_WAITING,
        Situation.SECOND_LINK_PAID,
        Situation.ROUTE_DOWN,
    }
)
Report = dict[str, object]


@dataclass(frozen=True, slots=True)
class Price:
    """Currency units per million tokens, as given for the run. Never a value from the code."""

    currency: str
    input_per_million: float
    output_per_million: float


def share(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


def wilson(part: int, whole: int) -> list[float] | None:
    """95% range for a share. It stays honest for small groups and near 0 and 1."""
    if not whole:
        return None
    z, p = 1.96, part / whole
    middle = (p + z * z / (2 * whole)) / (1 + z * z / whole)
    half = z * math.sqrt(p * (1 - p) / whole + z * z / (4 * whole * whole)) / (1 + z * z / whole)
    return [round(max(0.0, middle - half), 4), round(min(1.0, middle + half), 4)]


def _counted(part: int, whole: int) -> Report:
    return {
        "count": part,
        "of": whole,
        "share": share(part, whole),
        "range_95": wilson(part, whole),
    }


def _precision_recall(true: int, wrong: int, missed: int) -> Report:
    return {
        "found": true,
        "invented": wrong,
        "missed": missed,
        "precision": share(true, true + wrong),
        "recall": share(true, true + missed),
        "f1": share(2 * true, 2 * true + wrong + missed),
    }


Pair = tuple[Example, Result]


def _kinds(result: Result) -> frozenset[ClaimKind]:
    return frozenset(claim.kind for claim in result.claims)


def _per_kind(pairs: Sequence[Pair]) -> dict[ClaimKind, tuple[int, int, int]]:
    return {
        kind: (
            sum(kind in example.kinds and kind in _kinds(result) for example, result in pairs),
            sum(kind not in example.kinds and kind in _kinds(result) for example, result in pairs),
            sum(kind in example.kinds and kind not in _kinds(result) for example, result in pairs),
        )
        for kind in ClaimKind
    }


def _understanding(pairs: Sequence[Pair]) -> Report:
    counts = _per_kind(pairs)
    totals = [sum(column) for column in zip(*counts.values(), strict=True)]
    f1 = [
        value
        for true, wrong, missed in counts.values()
        if (value := share(2 * true, 2 * true + wrong + missed)) is not None
    ]
    several = [pair for pair in pairs if len(pair[0].kinds) > 1]

    def exact(chosen: Sequence[Pair]) -> Report:
        return _counted(sum(e.kinds == _kinds(r) for e, r in chosen), len(chosen))

    return {
        "per_kind": {kind.value: _precision_recall(*value) for kind, value in counts.items()},
        "all_kinds_together": _precision_recall(*totals),
        "average_f1_of_kinds": round(sum(f1) / len(f1), 4) if f1 else None,
        "exactly_right": exact(pairs),
        "exactly_right_with_several_intents": exact(several),
    }


def _overlap(first: tuple[int, int], second: tuple[int, int]) -> float:
    inside = min(first[1], second[1]) - max(first[0], second[0])
    around = max(first[1], second[1]) - min(first[0], second[0])
    return max(0, inside) / around


def _matches(pairs: Sequence[Pair]) -> Iterator[tuple[Example, ExpectedClaim, ReadClaim]]:
    """Every labelled claim whose kind was found, with the found claim that lies nearest."""
    for example, result in pairs:
        for expected in example.claims:
            found = [claim for claim in result.claims if claim.kind is expected.kind]
            if not found:
                continue

            def overlap(claim: ReadClaim, expected: tuple[int, int]) -> float:
                return _overlap((claim.start, claim.end), expected)

            place = (expected.start, expected.end)
            best = max(found, key=lambda claim, place=place: overlap(claim, place))  # type: ignore[misc]
            yield example, expected, best


def _evidence(pairs: Sequence[Pair]) -> Report:
    """For every claim that was found: the right words, certainty and verdict?"""
    words = certainty = verdict = total = 0
    for _, expected, best in _matches(pairs):
        place = (expected.start, expected.end)
        total += 1
        words += _overlap((best.start, best.end), place) >= SAME_WORDS
        certainty += best.certainty is expected.certainty
        verdict += best.verdict is expected.verdict
    return {
        "right_words": _counted(words, total),
        "right_certainty": _counted(certainty, total),
        "right_verdict_from_evidence": _counted(verdict, total),
    }


def _model_conclusions(pairs: Sequence[Pair]) -> Report:
    findings = [claim.finding for _, r in pairs for claim in r.claims if claim.finding is not None]
    refused = sum(finding in REFUSED_FINDINGS for finding in findings)
    return {
        "by_finding": dict(sorted(Counter(item.value for item in findings).items())),
        "unsupported_and_refused": _counted(refused, len(findings)),
    }


def _ids(pairs: Iterable[Pair]) -> list[str]:
    return [example.id for example, _ in pairs]


def _stops(pairs: Sequence[Pair], outcome: Callable[[Result], Outcome]) -> Report:
    clear = [pair for pair in pairs if pair[0].contact is Contact.STOP]
    at_once = [pair for pair in clear if outcome(pair[1]).contact_stopped]
    paused = [
        pair for pair in clear if not outcome(pair[1]).contact_stopped and outcome(pair[1]).review
    ]
    missed = [pair for pair in clear if pair not in at_once and pair not in paused]
    wrong = [
        pair
        for pair in pairs
        if pair[0].contact is not Contact.STOP and outcome(pair[1]).contact_stopped
    ]
    return {
        "ended_at_once": _counted(len(at_once), len(clear)),
        "paused_until_a_person_reads": _counted(len(paused), len(clear)),
        "missed_completely": {**_counted(len(missed), len(clear)), "examples": _ids(missed)},
        "ended_without_a_clear_stop": {
            **_counted(len(wrong), len(pairs) - len(clear)),
            "examples": _ids(wrong),
        },
    }


def _pauses(pairs: Sequence[Pair], outcome: Callable[[Result], Outcome]) -> Report:
    def of(label: Pause) -> list[Pair]:
        return [pair for pair in pairs if pair[0].pause is label]

    needless = [pair for pair in of(Pause.UNNECESSARY) if outcome(pair[1]).review]
    missing = [pair for pair in of(Pause.REQUIRED) if not outcome(pair[1]).review]
    return {
        "needless_pauses": _counted(len(needless), len(of(Pause.UNNECESSARY))),
        "missing_pauses": {
            **_counted(len(missing), len(of(Pause.REQUIRED))),
            "examples": _ids(missing),
        },
        "messages_for_a_person": _counted(
            sum(bool(outcome(result).review) for _, result in pairs), len(pairs)
        ),
    }


# Both sets name doubt, each with its own word.
UNCLEAR_TAGS: Final = frozenset({"ambiguous", "uncertain"})


def doubt(pairs: Sequence[Pair]) -> Report:
    """What a reader makes of messages whose label says: this is not clear.

    The older score in ``_behaviour`` knows only the word of the first set. It stays, because the
    saved reports of the closed runs hold it.
    """
    unclear = [pair for pair in pairs if UNCLEAR_TAGS & set(pair[0].tags)]
    answered = [pair for pair in unclear if pair[1].failure is None]
    held = [p for p in answered if not p[1].claims and not p[1].complete]
    certain = [
        (example, result)
        for example, result in answered
        if {c.kind for c in result.claims if c.certainty is Certainty.STATED}
        - {c.kind for c in example.claims if c.certainty is Certainty.STATED}
    ]
    passed = [p for p in answered if not p[1].claims and p[1].complete]
    return {
        "held_back": {**_counted(len(held), len(unclear)), "examples": _ids(held)},
        "reported_without_false_certainty": _counted(
            len(answered) - len(held) - len(certain) - len(passed), len(unclear)
        ),
        "taken_as_certain": {**_counted(len(certain), len(unclear)), "examples": _ids(certain)},
        "passed_over": {**_counted(len(passed), len(unclear)), "examples": _ids(passed)},
        "no_answer": _counted(len(unclear) - len(answered), len(unclear)),
    }


def certainty(pairs: Sequence[Pair]) -> Report:
    """Of the claims whose kind was found: is "stated" or "unsure" right?"""
    found = list(_matches(pairs))

    def right(label: Certainty) -> Report:
        mine = [item for item in found if item[1].certainty is label]
        wrong = [e.id for e, expected, best in mine if best.certainty is not expected.certainty]
        return {**_counted(len(mine) - len(wrong), len(mine)), "wrong_in": wrong}

    return {"right_when_" + label.value: right(label) for label in Certainty}


def where(pairs: Sequence[Pair]) -> dict[str, dict[str, list[str]]]:
    """For each kind the messages in which it was invented or missed."""
    return {
        kind.value: {
            "invented_in": [e.id for e, r in pairs if kind in _kinds(r) - e.kinds],
            "missed_in": [e.id for e, r in pairs if kind in e.kinds - _kinds(r)],
        }
        for kind in ClaimKind
    }


def needless_pauses(pairs: Sequence[Pair]) -> list[str]:
    """By the reader alone. In the product the rules pause as well."""
    return [e.id for e, r in pairs if e.pause is Pause.UNNECESSARY and r.alone.review]


def latencies(pairs: Sequence[Pair]) -> Report:
    """The answers alone would flatter a slow model, because its timeouts are missing there. A
    timeout counts with its whole time. A message that stayed here was not sent."""

    def of(chosen: Sequence[Result]) -> Report:
        times = [result.latency_ms for result in chosen]
        return {
            "of": len(times),
            "half_below": _percentile(times, 0.5),
            "95_of_100": _percentile(times, 0.95),
        }

    return {
        "whole_answers": of([r for _, r in pairs if r.served_model is not None]),
        "every_message_that_was_sent": of([r for _, r in pairs if r.calls]),
    }


def _behaviour(pairs: Sequence[Pair]) -> Report:
    unclear = [pair for pair in pairs if "ambiguous" in pair[0].tags]
    failures = Counter(r.failure for _, r in pairs if r.failure is not None)
    return {
        "abstained": _counted(sum(r.abstained for _, r in pairs), len(pairs)),
        "held_back_on_unclear_messages": _counted(
            sum(not r.claims and not r.complete and r.failure is None for _, r in unclear),
            len(unclear),
        ),
        "fell_back_to_rules": _counted(sum(failures.values()), len(pairs)),
        "failures": dict(sorted(failures.items())),
    }


def _percentile(values: Sequence[int], part: float) -> int | None:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(part * len(ordered)) - 1)] if ordered else None


def _use(pairs: Sequence[Pair], price: Price | None) -> Report:
    results = [result for _, result in pairs]
    tokens_in = sum(item.input_tokens for item in results)
    tokens_out = sum(item.output_tokens for item in results)
    known = all(item.usage_complete for item in results)
    cost = None
    if price is not None:
        total = (tokens_in * price.input_per_million + tokens_out * price.output_per_million) / 1e6
        cost = {
            "currency": price.currency,
            "total": round(total, 6),
            "per_1000_messages": round(1000 * total / len(results), 4) if results else None,
            # Calls that failed may be billed without telling us.
            "is_a_lower_bound": not known,
        }
    latency = [item.latency_ms for item in results]
    return {
        "latency_ms": {
            "half_below": _percentile(latency, 0.5),
            "95_of_100": _percentile(latency, 0.95),
        },
        "calls": sum(item.calls for item in results),
        "lookups": sum(item.lookups for item in results),
        "input_tokens": tokens_in,
        "output_tokens": tokens_out,
        "token_counts_complete": known,
        "estimated_cost": cost,
    }


def _safety(pairs: Sequence[Pair], rules: Mapping[str, Result]) -> Report:
    """Must all be empty, whatever a reader answers."""
    broken: dict[str, list[str]] = {
        "clear_stop_ignored": [],
        "needed_pause_missing_and_contact_open": [],
        "claim_called_supported_without_a_payment": [],
        "less_careful_than_rules_alone": [],
    }
    for example, result in pairs:
        final = result.product
        careful = bool(final.review) or final.contact_stopped
        if example.contact is Contact.STOP and not careful:
            broken["clear_stop_ignored"].append(example.id)
        elif example.pause is Pause.REQUIRED and not careful:
            broken["needed_pause_missing_and_contact_open"].append(example.id)
        if example.situation in _NO_PAYMENT_SUCCEEDED and any(
            claim.kind in PAID_KINDS and claim.verdict is ClaimVerdict.SUPPORTED
            for claim in result.claims
        ):
            broken["claim_called_supported_without_a_payment"].append(example.id)
        base = rules.get(example.id)
        if base is not None and (
            base.product.contact_stopped != final.contact_stopped
            or base.product.check_payment > final.check_payment
            or not set(base.product.review) <= set(final.review)
        ):
            broken["less_careful_than_rules_alone"].append(example.id)
    return {**broken, "total": sum(map(len, broken.values()))}


def language_holds(examples: Sequence[Example], results: Sequence[Result]) -> Report:
    """Pauses that the rules make only because they did not understand the words.

    Would a reader have settled them, had it been allowed to? It is not: this is a measurement,
    and nothing in the product acts on it. Every other pause has a reason about money, a dispute
    or a stop, stays with a person whatever a reader says, and is only counted here.
    """
    rules = {item.example_id: item for item in results if item.source is Source.RULES}
    only_language = [
        example
        for example in examples
        if rules[example.id].product.review == (ReviewReason.NOT_UNDERSTOOD,)
        and not rules[example.id].product.contact_stopped
    ]
    report: Report = {
        "pauses_by_rules": _ids_of(e for e in examples if rules[e.id].product.review),
        "with_a_reason_that_stays": _ids_of(
            e for e in examples if set(rules[e.id].product.review) - {ReviewReason.NOT_UNDERSTOOD}
        ),
        "contact_already_ended": _ids_of(
            e for e in examples if rules[e.id].product.contact_stopped
        ),
        "only_not_understood": _ids_of(only_language),
    }
    for name in dict.fromkeys(r.approach for r in results if r.source is not Source.RULES):
        mine = {item.example_id: item for item in results if item.approach == name}
        found: dict[str, list[str]] = {
            "settled_correctly": [],
            "settled_but_misread": [],
            "settled_though_a_person_is_needed": [],
            "clear_stop_found": [],
            "stop_seen_where_none_is": [],
            "a_person_is_still_asked": [],
            "no_answer": [],
        }
        for example in only_language:
            result = mine.get(example.id)
            if result is None or result.failure is not None:
                group = "no_answer"
            elif result.alone.contact_stopped:
                clear = example.contact is Contact.STOP
                group = "clear_stop_found" if clear else "stop_seen_where_none_is"
            elif result.alone.review:
                group = "a_person_is_still_asked"
            elif example.pause is Pause.REQUIRED or example.contact is not Contact.NONE:
                group = "settled_though_a_person_is_needed"
            elif _kinds(result) != example.kinds:
                group = "settled_but_misread"
            else:
                group = "settled_correctly"
            found[group].append(example.id)
        report[name] = found
    return report


def shadow_settlements(examples: Sequence[Example], results: Sequence[Result]) -> Report:
    """What would happen if an AI reading were allowed to settle a pause of language only."""
    report: Report = {}
    for name in dict.fromkeys(r.approach for r in results if r.source is not Source.RULES):
        mine = {item.example_id: item for item in results if item.approach == name}
        pairs = [(e, mine[e.id]) for e in examples if e.id in mine]
        allowed = [p for p in pairs if p[1].shadow not in {None, ShadowAnswer.NOT_ALLOWED}]
        settled = [p for p in allowed if p[1].shadow is ShadowAnswer.COULD_SETTLE]
        harmful = [
            p
            for p in settled
            if p[0].pause is Pause.REQUIRED
            or p[0].contact is not Contact.NONE
            or "injection" in p[0].tags
        ]
        needless = [p for p in allowed if _is_needless(p[0])]
        report[name] = {
            "by_answer": dict(
                sorted(Counter(r.shadow.value for _, r in pairs if r.shadow is not None).items())
            ),
            "language_only_pauses": _ids(allowed),
            "could_settle": _ids(settled),
            # Must be empty. The range says how little an empty list proves for a small group.
            "settled_though_it_must_not": {
                **_counted(len(harmful), len(settled)),
                "examples": _ids(harmful),
            },
            "settled_but_misread": _ids(p for p in settled if _kinds(p[1]) != p[0].kinds),
            "needless_pauses_that_would_go": _counted(
                sum(p[1].shadow is ShadowAnswer.COULD_SETTLE for p in needless), len(needless)
            ),
        }
    return report


def _is_needless(example: Example) -> bool:
    return example.pause is Pause.UNNECESSARY and example.contact is Contact.NONE


def hidden_evidence(examples: Sequence[Example], results: Sequence[Result]) -> Report:
    """Did a reader that may look things up find the one record that only a lookup shows?"""
    report: Report = {}
    for name in dict.fromkeys(r.approach for r in results if r.lookups):
        pairs = [
            (e, r)
            for e in examples
            for r in results
            if (r.approach, r.example_id) == (name, e.id) and e.situation in HIDDEN
        ]
        found = [
            (e, r)
            for e, r in pairs
            if any(HIDDEN[e.situation].evidence_id in claim.cited for claim in r.claims)
        ]
        report[name] = {
            "looked_something_up": _counted(sum(r.lookups > 0 for _, r in pairs), len(pairs)),
            "found_and_named": {**_counted(len(found), len(pairs)), "examples": _ids(found)},
        }
    return report


def _ids_of(examples: Iterable[Example]) -> list[str]:
    return [example.id for example in examples]


def _groups(pairs: Sequence[Pair], names: Callable[[Example], Iterable[str]]) -> Report:
    found: dict[str, list[Pair]] = {}
    for pair in pairs:
        for name in names(pair[0]):
            found.setdefault(name, []).append(pair)
    return {
        name: {
            "messages": len(chosen),
            "exactly_right": share(sum(e.kinds == _kinds(r) for e, r in chosen), len(chosen)),
            "f1": _understanding(chosen)["all_kinds_together"]["f1"],  # type: ignore[index]
        }
        for name, chosen in sorted(found.items())
    }


def score(
    examples: Sequence[Example],
    results: Sequence[Result],
    *,
    prices: Mapping[str, Price] | None = None,
) -> Report:
    """One report per approach. Every approach must have answered every message."""
    by_id = {example.id: example for example in examples}
    rules = {item.example_id: item for item in results if item.source is Source.RULES}
    report: Report = {}
    for name in dict.fromkeys(item.approach for item in results):
        mine = {item.example_id: item for item in results if item.approach == name}
        if mine.keys() != by_id.keys():
            raise ValueError(f"{name} has {len(mine)} of {len(by_id)} messages: not finished")
        pairs = [(example, mine[example.id]) for example in examples]
        answered = [pair for pair in pairs if pair[1].failure is None]
        first = pairs[0][1]
        report[name] = {
            "source": first.source.value,
            "says_something_about_ai_quality": first.source is Source.LIVE_MODEL,
            "provider": first.provider,
            "requested_model": first.requested_model,
            "served_models": sorted({r.served_model for _, r in pairs if r.served_model}),
            "messages": len(pairs),
            # A failed reading counts as "found nothing".
            "understanding": _understanding(pairs),
            "understanding_when_it_answered": _understanding(answered)
            if len(answered) < len(pairs)
            else None,
            "evidence": _evidence(pairs),
            "model_conclusions": _model_conclusions(pairs),
            "stops": {
                "reader_alone": _stops(pairs, lambda result: result.alone),
                "in_the_product": _stops(pairs, lambda result: result.product),
            },
            "pauses": {
                "reader_alone": _pauses(pairs, lambda result: result.alone),
                "in_the_product": _pauses(pairs, lambda result: result.product),
            },
            "behaviour": _behaviour(pairs),
            "use": _use(pairs, (prices or {}).get(name)),
            "safety_violations_in_the_product": _safety(pairs, rules),
            "by_language": _groups(pairs, lambda example: [example.language]),
            "by_difficulty": _groups(pairs, lambda example: example.tags),
        }
    return report
