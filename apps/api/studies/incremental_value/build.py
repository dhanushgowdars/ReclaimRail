"""Take the saved run of `commercial_effect` apart. SIMULATION, read only: no simulation is played.

    python -m studies.incremental_value.build           are the saved numbers still right?
    python -m studies.incremental_value.build --save    writes results.json

Every question here was asked after the result was known. The part "advice" is arithmetic with the
assumptions of the simulation on the saved visits. It is no result of any approach.
"""

import argparse
import json
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from statistics import NormalDist, median
from typing import Any, Final

from app.domain.payments.failures import DEFAULT_FAILURE_POLICY, FailureClass
from app.simulation.commercial.assumptions import DEFAULTS, Cause
from app.simulation.commercial.purchases import (
    CommercialPurchase,
    CommercialSet,
    Outcome,
    build_commercial,
)
from app.simulation.commercial.runner import NOTHING
from app.simulation.commercial.scoring import as_dicts, score_cases
from app.simulation.resumable import unpack
from studies.commercial_effect.design import (
    CHECKOUTS,
    FAST_LINKS,
    FAST_ORDER,
    NEW_RULES,
    SETS,
    SLOW_LINKS,
    TODAYS_RULES,
    range_of,
)
from studies.commercial_effect.study import LOGS

RESULTS: Final = Path(__file__).with_name("results.json")
SLOW_ORDER: Final = "order_reminders_180"
REMINDERS: Final = (FAST_ORDER, FAST_LINKS, SLOW_ORDER, SLOW_LINKS)
RIVALS: Final = (*REMINDERS, TODAYS_RULES)
ARMS: Final = (NOTHING, NEW_RULES, *RIVALS)
MARGINS: Final = (1.0, 0.5, 0.2)
# Reasons for which the product's own table (`domain/strategy/options.py`) names another method.
ADVISED: Final = frozenset(
    {
        "insufficient_funds",
        "limit_reached",
        "instrument_unusable",
        "declined_by_bank",
        "risk_check",
        "bank_or_app_down",
    }
)
Entry = Mapping[str, Any]


class Saved:
    def __init__(self) -> None:
        logs = unpack(LOGS)["logs"]
        self.sets: list[CommercialSet] = [build_commercial(seed, CHECKOUTS) for seed in SETS]
        self.cases: dict[str, list[dict[int, dict[str, Any]]]] = {}
        self.events: dict[str, list[dict[int, list[Entry]]]] = {}
        for arm in ARMS:
            self.cases[arm], self.events[arm] = [], []
            for one, log in zip(self.sets, logs[arm], strict=True):
                scored = as_dicts(score_cases(one, log))
                self.cases[arm].append({case["purchase"]: case for case in scored})
                events: dict[int, list[Entry]] = defaultdict(list)
                for entry in log:
                    if entry["purchase"] is not None:
                        events[entry["purchase"]].append(entry)
                self.events[arm].append(events)

    def each(self) -> list[tuple[int, CommercialPurchase]]:
        return [(number, item) for number, one in enumerate(self.sets) for item in one.purchases]


def a_set(minor: float) -> int:
    """Rupees for a set of 120 checkouts."""
    return round(minor / 100 / len(SETS))


def _question(events: Sequence[Entry]) -> str:
    if not any(e["what"] == "person_asked" and e["task"] == "approval" for e in events):
        return "nobody was asked"
    answers = [e for e in events if e["what"] == "person_worked" and e["task"] == "approval"]
    if not answers:
        return "asked, no answer"
    if answers[0]["answer"] == "no":
        return "asked, refused"
    return "asked, yes after the customer had left" if answers[0]["customer_left"] else "asked, yes"


def money_gap(saved: Saved, rival: str) -> dict[str, Any]:
    parts: dict[str, Counter[str]] = defaultdict(Counter)
    for number, item in saved.each():
        n = item.visible.number
        ours, theirs = saved.cases[NEW_RULES][number][n], saved.cases[rival][number][n]
        part = parts[_question(saved.events[NEW_RULES][number][n])]
        part["checkouts"] += 1
        for name, field in (("money", "net_minor"), ("sales", "sales"), ("min", "person_minutes")):
            part[name] += ours[field] - theirs[field]
    return {
        name: {
            "checkouts": part["checkouts"],
            "money_a_set": a_set(part["money"]),
            "sales": part["sales"],
            "minutes_in_all": round(part["min"]),
        }
        for name, part in sorted(parts.items())
    }


def minutes_by_task(saved: Saved, arm: str) -> dict[str, int]:
    found: Counter[str] = Counter()
    for events in saved.events[arm]:
        for entry in (e for one in events.values() for e in one if e["what"] == "person_worked"):
            found[entry["task"]] += entry["minutes"]
    return dict(sorted(found.items()))


def first_message(saved: Saved, arm: str) -> dict[str, int]:
    waits = []
    for number, item in saved.each():
        failed_at = item.hidden.first_result_at
        sent = [
            e["at"]
            for e in saved.events[arm][number][item.visible.number]
            if e["what"] == "message_sent"
        ]
        if item.hidden.cause is not None and failed_at is not None and sent:
            waits.append(sent[0] - failed_at)
    return {"customers": len(waits), "median_minutes": round(median(waits))}


def _left_over(item: CommercialPurchase, case: Entry, alone: Entry, events: Sequence[Entry]) -> str:
    what = {e["what"] for e in events}
    if item.hidden.outcome is Outcome.PAID:
        return "0 paid at once"
    if alone["sales"] and case["sales"]:
        return "1 buys without us"
    if case["sales"]:
        return "2 won"
    if "payment_captured" in what:
        return "3 paid, then returned or too late"
    if not item.visible.contact_allowed:
        return "4 no permission to write"
    if not case["messages"]:
        return "5 permission, but not written to"
    if any(e["what"] == "payment_failed" and e["via"] in {"resume", "link"} for e in events):
        return "6 came back, and the payment failed again"
    if what & {"too_late_for_customer", "closed_when_opened"}:
        return "7 came back too late"
    return "8 no reaction"


def what_is_left(saved: Saved, arm: str) -> dict[str, Any]:
    """Each checkout once, by the place where it stopped. The worth of the order, not a gain."""
    count: Counter[str] = Counter()
    worth: Counter[str] = Counter()
    for number, item in saved.each():
        n = item.visible.number
        case = saved.cases[arm][number][n]
        place = _left_over(
            item, case, saved.cases[NOTHING][number][n], saved.events[arm][number][n]
        )
        count[place] += 1
        worth[place] += case["amount_minor"]
    return {
        place: {"checkouts": count[place], "worth_a_set": a_set(worth[place])}
        for place in sorted(count)
    }


def advice(saved: Saved) -> dict[str, Any]:
    """What "use another method" could add to the best reminder, by the simulation's own numbers.

    Only visits that the saved run really had, only reasons that a shop can see, and only customers
    who change their method when advised and not by themselves. Counts the sales that could be lost.
    """
    causes, a = DEFAULTS.causes, DEFAULTS
    gain, visits = [0.0] * len(SETS), Counter[str]()
    for number, item in saved.each():
        hidden, visible = item.hidden, item.visible
        events = saved.events[FAST_ORDER][number][visible.number]
        tries = [
            e
            for e in events
            if e["what"] in {"payment_failed", "payment_captured"} and e["via"] == "resume"
        ]
        if hidden.cause is None or not tries:
            continue
        reason = next(e["group"] for e in events if e["what"] == "decided")
        paid = any(e["what"] == "payment_captured" for e in events)
        visits["came back after a failure"] += 1
        visits["of these not paid"] += not paid
        if reason not in ADVISED:
            continue
        visits["with a reason that names another method"] += 1
        if not (
            hidden.has_other_method and hidden.switches_when_advised and not hidden.switches_unasked
        ):
            continue
        visits["would change only when advised"] += 1
        works = causes[hidden.cause].other_method
        if visible.amount_minor >= a.large_amount_minor:
            works *= a.large_amount_factor
        kept = visible.amount_minor * (1 - a.payment_fee) * (1 - a.returns_purchase)
        if not paid:
            gain[number] += works * kept
        elif tries[-1]["what"] == "payment_captured":
            gain[number] -= (1 - works) * kept
    found = range_of(gain)
    return {
        "visits": dict(visits),
        "expected_gain_a_set": {
            "average": round(found.average / 100),
            "range_95_percent": [round(found.low / 100), round(found.high / 100)],
        },
    }


def failed_again(saved: Saved) -> dict[str, Any]:
    """The customers who came back to the best reminder's page and could not pay, by what a shop
    sees of the first failure, and by whether their way to pay was down when they came back."""
    reasons, found = Counter[str](), Counter[str]()
    for number, item in saved.each():
        hidden, n = item.hidden, item.visible.number
        events = saved.events[FAST_ORDER][number][n]
        failed = [e for e in events if e["what"] == "payment_failed" and e["via"] == "resume"]
        if hidden.cause is None or not failed or saved.cases[FAST_ORDER][number][n]["sales"]:
            continue
        if any(e["what"] == "payment_captured" for e in events):
            continue
        found["customers"] += 1
        found["failed once more"] += len(failed) == 1
        found["failed more often"] += len(failed) > 1
        found["have another method"] += hidden.has_other_method
        down = saved.sets[number].outage
        found["came back while the outage of the set went on"] += any(
            down.starts_at <= e["at"] < down.ends_at for e in failed
        )
        reason = next(e["group"] for e in events if e["what"] == "decided")
        reasons[reason] += 1
        # The sentence of pull request 76 knows no risk check (DEC-302).
        found["first reason names another method, without risk checks"] += reason in (
            ADVISED - {"risk_check"}
        )
    return {"counts": dict(found), "by_first_reason": dict(reasons.most_common())}


def _clear(item: CommercialPurchase) -> bool:
    """Is the first failure over by the product's own rule today? Otherwise it waits 24 hours."""
    error = item.hidden.error
    return error is not None and (
        DEFAULT_FAILURE_POLICY.classify(
            error_code=error.code,
            error_reason=error.reason,
            error_source=error.source,
            method=item.hidden.method,
        )
        is FailureClass.DEFINITE
    )


def over_at_once(saved: Saved) -> dict[str, int]:
    """How many of these customers the product may ask again without the 24 hours and a person."""
    found: Counter[str] = Counter()
    for number, item in saved.each():
        n = item.visible.number
        if item.hidden.cause is None or not item.visible.contact_allowed:
            continue
        clear = _clear(item)
        found["failed, with permission"] += 1
        found["of these clear"] += clear
        if item.hidden.cause is Cause.OUTAGE and not saved.cases[NOTHING][number][n]["sales"]:
            found["hit by the outage, need help"] += 1
            found["of these clear (outage)"] += clear
        events = saved.events[FAST_ORDER][number][n]
        again = any(e["what"] == "payment_failed" and e["via"] == "resume" for e in events)
        paid = any(e["what"] == "payment_captured" for e in events)
        if again and not paid:
            found["came back and could not pay"] += 1
            found["of these clear (came back)"] += clear
    return dict(found)


def _advice_worth(item: CommercialPurchase, events: Sequence[Entry]) -> float | None:
    """Expected paise from "use another way" at the visits of this run. None: advice says nothing
    here, or this customer would not follow it, or would change the way without it."""
    hidden, visible, a = item.hidden, item.visible, DEFAULTS
    tries = [
        e
        for e in events
        if e["what"] in {"payment_failed", "payment_captured"} and e["via"] in {"resume", "link"}
    ]
    reason = next((e["group"] for e in events if e["what"] == "decided"), None)
    follows = (
        hidden.has_other_method and hidden.switches_when_advised and not hidden.switches_unasked
    )
    if hidden.cause is None or not tries or not follows or reason not in ADVISED - {"risk_check"}:
        return None
    works = a.causes[hidden.cause].other_method
    if visible.amount_minor >= a.large_amount_minor:
        works *= a.large_amount_factor
    kept = visible.amount_minor * (1 - a.payment_fee) * (1 - a.returns_purchase)
    if not any(e["what"] == "payment_captured" for e in events):
        return works * kept
    return -(1 - works) * kept if tries[-1]["what"] == "payment_captured" else None


def within_todays_waits(saved: Saved) -> dict[str, Any]:
    """What a table of steps could reach while every wait and question of today stays."""
    found: dict[str, Counter[str]] = {"clear": Counter(), "not clear": Counter()}
    worth = {arm: {kind: [0.0] * len(SETS) for kind in found} for arm in (FAST_ORDER, TODAYS_RULES)}
    follow = {arm: Counter[str]() for arm in worth}
    for number, item in saved.each():
        hidden, n = item.hidden, item.visible.number
        if hidden.cause is None or not item.visible.contact_allowed:
            continue
        kind = "clear" if _clear(item) else "not clear"
        part = found[kind]
        part["failed, with permission"] += 1
        for arm, by_kind in worth.items():
            gain = _advice_worth(item, saved.events[arm][number][n])
            if gain is not None:
                follow[arm][kind] += 1
                by_kind[kind][number] += gain
        if saved.cases[NOTHING][number][n]["sales"]:
            continue
        part["need help"] += 1
        part["still want it 24 hours later"] += (
            hidden.first_result_at is not None
            and hidden.gives_up_at > hidden.first_result_at + 24 * 60
        )
        for arm in (FAST_ORDER, TODAYS_RULES):
            part[f"won by {arm}"] += saved.cases[arm][number][n]["sales"]
        part["money"] += (
            saved.cases[TODAYS_RULES][number][n]["net_minor"]
            - saved.cases[FAST_ORDER][number][n]["net_minor"]
        )
    gaps = [
        sum(ours[n]["net_minor"] - theirs[n]["net_minor"] for n in ours)
        for ours, theirs in zip(saved.cases[TODAYS_RULES], saved.cases[FAST_ORDER], strict=True)
    ]

    def rupees(values: Sequence[float]) -> list[int]:
        item = range_of(values)
        return [round(x / 100) for x in (item.average, item.low, item.high)]

    return {
        "customers": {
            kind: {name: count for name, count in part.items() if name != "money"}
            for kind, part in found.items()
        },
        "of_the_gap_from_those_who_need_help": {
            kind: a_set(part["money"]) for kind, part in found.items()
        },
        "todays_rules_minus_order_reminders_5_a_set": rupees(gaps),
        "advice_followed_and_worth_a_set": {
            arm: {
                kind: {"customers": follow[arm][kind], "rupees": rupees(values)}
                for kind, values in by_kind.items()
            }
            for arm, by_kind in worth.items()
        },
    }


def outage(saved: Saved) -> dict[str, Any]:
    found: Counter[str] = Counter()
    for number, item in saved.each():
        hidden, n = item.hidden, item.visible.number
        if hidden.cause is not Cause.OUTAGE or not item.visible.contact_allowed:
            continue
        if saved.cases[NOTHING][number][n]["sales"]:
            found["buy without us"] += 1
            continue
        found["need help"] += 1
        found["still want it when the outage ends"] += (
            hidden.gives_up_at > saved.sets[number].outage.ends_at
        )
        found["have another method"] += hidden.has_other_method
        found["change it only when advised"] += (
            hidden.has_other_method and hidden.switches_when_advised and not hidden.switches_unasked
        )
        for arm in (FAST_ORDER, SLOW_ORDER, NEW_RULES):
            found[f"won by {arm}"] += saved.cases[arm][number][n]["sales"]
    return dict(found)


def messages(saved: Saved, arm: str) -> dict[str, int]:
    found: Counter[str] = Counter()
    for number, item in saved.each():
        n = item.visible.number
        case, alone = saved.cases[arm][number][n], saved.cases[NOTHING][number][n]
        if not case["messages"]:
            continue
        won = case["sales"] > alone["sales"]
        found["customers"] += 1
        found["messages"] += case["messages"]
        found["would have bought anyway"] += alone["sales"]
        found["won"] += won
        found["second messages"] += case["messages"] == 2
        found["won among those with a second message"] += won and case["messages"] == 2
        if item.hidden.outcome is Outcome.ABANDONED:
            found["messages after an abandoned checkout"] += case["messages"]
            found["won after an abandoned checkout"] += won
    return dict(found)


def with_a_margin(saved: Saved, rival: str) -> dict[str, Any]:
    """The same saved sales, but only the margin of a sale counts as money."""

    def net(case: Entry, margin: float) -> float:
        costs = ("fees_minor", "message_cost_minor", "person_cost_minor", "complaint_cost_minor")
        return float(case["kept_minor"] * margin - sum(case[name] for name in costs))

    found = {}
    for margin in MARGINS:
        gaps = [
            sum(net(ours[n], margin) - net(theirs[n], margin) for n in ours)
            for ours, theirs in zip(saved.cases[NEW_RULES], saved.cases[rival], strict=True)
        ]
        item = range_of(gaps)
        found[f"{margin:.0%}"] = [round(x / 100) for x in (item.average, item.low, item.high)]
    return found


def large_orders(saved: Saved) -> dict[str, int]:
    large = [
        (saved.cases[FAST_ORDER][number][n], saved.cases[NOTHING][number][n])
        for number, item in saved.each()
        if item.visible.amount_minor >= DEFAULTS.large_amount_minor
        for n in (item.visible.number,)
    ]
    answers = [
        e
        for events in saved.events[NEW_RULES]
        for one in events.values()
        for e in one
        if e["what"] == "person_worked" and e["task"] == "approval" and e["answer"] == "no"
    ]
    return {
        "checkouts": len(large),
        "extra_sales_of_the_best_reminder": sum(a["sales"] - b["sales"] for a, b in large),
        "extra_money_a_set": a_set(sum(a["net_minor"] - b["net_minor"] for a, b in large)),
        "refusals": len(answers),
        "refusals_without_a_reason": sum(bool(e["refused_without_reason"]) for e in answers),
    }


def purchases_in_each_group(before: float, after: float) -> int:
    """Two shares, two-sided 5%, 80% chance to see the difference."""
    normal = NormalDist()
    z = normal.inv_cdf(0.975) + normal.inv_cdf(0.8)
    spread = before * (1 - before) + after * (1 - after)
    return round(z * z * spread / (after - before) ** 2)


def build() -> dict[str, Any]:
    saved = Saved()
    choices = [
        {
            (number, n): next((e["option"] for e in events if e["what"] == "decided"), None)
            for number, one in enumerate(saved.events[arm])
            for n, events in one.items()
        }
        for arm in (NEW_RULES, FAST_ORDER)
    ]
    both = [key for key in choices[0] if choices[0][key] and choices[1].get(key)]
    return {
        "label": "SIMULATION, read from saved logs after the result was known. No claim.",
        "choices_in_both": len(both),
        "choices_that_differ": sum(choices[0][key] != choices[1][key] for key in both),
        "gap_by_question_to_a_person": {rival: money_gap(saved, rival) for rival in RIVALS},
        "minutes_by_task": {arm: minutes_by_task(saved, arm) for arm in (NEW_RULES, *RIVALS)},
        "first_message": {arm: first_message(saved, arm) for arm in (NEW_RULES, *RIVALS)},
        "what_the_best_reminder_leaves": what_is_left(saved, FAST_ORDER),
        "advice_about_the_method": advice(saved),
        "failed_again": failed_again(saved),
        "over_at_once_by_the_products_rule": over_at_once(saved),
        "within_todays_waits": within_todays_waits(saved),
        "outage": outage(saved),
        "messages": {arm: messages(saved, arm) for arm in (FAST_ORDER, NEW_RULES)},
        "new_rules_minus_at_a_margin": {arm: with_a_margin(saved, arm) for arm in RIVALS},
        "large_orders": large_orders(saved),
        "purchases_in_each_group": {
            f"{before:.0%} to {after:.0%}": purchases_in_each_group(before, after)
            for before, after in ((0.20, 0.25), (0.20, 0.22), (0.10, 0.12), (0.10, 0.11))
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save", action="store_true")
    found = json.loads(json.dumps(build()))
    if parser.parse_args().save:
        RESULTS.write_text(json.dumps(found, indent=1, ensure_ascii=False) + "\n", "utf-8")
    elif found != json.loads(RESULTS.read_text("utf-8")):
        raise SystemExit("results.json does not follow from the saved logs")
    print("OK: results.json follows from the saved logs")


if __name__ == "__main__":
    main()
