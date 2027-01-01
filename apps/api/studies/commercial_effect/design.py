"""What would be compared, and what the answers would mean. Written before any number exists.

The text of the plan below stays as it was frozen, also where it says "proposal". The owner approved
one run of it on 1 January 2027, see `study.py`. All rules here live in this
simulation only. The product does not read this file, and its waits and approvals stay as they are.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from math import sqrt
from statistics import mean, stdev
from typing import Any, Final

from app.simulation.commercial.assumptions import DEFAULTS, CommercialAssumptions, ranges
from app.simulation.commercial.guardrails import BASIC, PROPOSED, TODAY, Guard
from app.simulation.commercial.purchases import build_commercial
from app.simulation.commercial.runner import HISTORICAL, NOTHING, Arm
from app.simulation.commercial.tools import Route
from app.simulation.runner import digest

SETS: Final = tuple(f"effect-{number:02d}" for number in range(1, 31))
CHECKOUTS: Final = 120
# The worlds with other assumptions use the first sets only. No claim rests on them.
WORLD_SETS: Final = SETS[:10]
T_30_SETS: Final = 2.045230

FAST: Final = replace(
    BASIC,
    name="fast",
    status="a shop without ReclaimRail that writes soon",
    wait_after_clear=5,
    wait_after_unclear={Route.ORIGINAL_ORDER: 5, Route.PAYMENT_LINK: 5},
)
RULE_1: Final = replace(
    TODAY,
    name="rule_1_only",
    status="hypothetical: the original order opens early, a person is asked as today",
    wait_after_unclear={**TODAY.wait_after_unclear, Route.ORIGINAL_ORDER: 15},
)
RULE_2: Final = replace(
    TODAY,
    name="rule_2_only",
    status="hypothetical: waits as today, a person only for large amounts",
    person_if_unclear=False,
)

NEW_RULES: Final = "new_rules"
TODAYS_RULES: Final = "todays_rules"
SLOW_LINKS: Final = "link_reminders_180"
FAST_LINKS: Final = "link_reminders_5"
FAST_ORDER: Final = "order_reminders_5"
ARMS: Final[Mapping[str, Arm]] = {
    NOTHING: Arm("Nobody writes"),
    SLOW_LINKS: Arm("Link to everybody after 180 minutes", BASIC, Route.PAYMENT_LINK),
    FAST_LINKS: Arm("Link to everybody after 5 minutes", FAST, Route.PAYMENT_LINK),
    "order_reminders_180": Arm("Original order to everybody after 180 minutes", BASIC),
    FAST_ORDER: Arm("Original order to everybody after 5 minutes", FAST),
    TODAYS_RULES: Arm("The waits and approvals of today, original order", TODAY),
    "rule_1_only": Arm("Today, but the original order opens 15 minutes after a failure", RULE_1),
    "rule_2_only": Arm("Today, but a person only from Rs 10,000", RULE_2),
    NEW_RULES: Arm("Rules 1 and 2 together, 15 minutes after every failure", PROPOSED),
}
# The real services, with links. They need a database and are played in the default world only.
EVERY_ARM: Final = (*ARMS, HISTORICAL)

MONEY: Final = "net_minor"
MINUTES: Final = "person_minutes"
LINK_RIVALS: Final = (SLOW_LINKS, FAST_LINKS)
# One count above zero, and no better result is claimed.
NEVER: Final = ("messages_without_permission", "messages_after_payment_known")

QUESTIONS: Final[Mapping[str, str]] = {
    "1": "Do the new rules earn more than nobody writing?",
    "2": "Do they need at most half of the minutes of a person that today's rules need?",
    "3": "Do they earn more than link reminders, the slow ones and also the fast ones?",
}
Cases = Mapping[str, Sequence[Sequence[Mapping[str, Any]]]]  # Approach, set, checkout.


@dataclass(frozen=True, slots=True)
class Range:
    average: float
    low: float
    high: float
    sets_above_zero: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "average_per_set": round(self.average, 2),
            "range_95_percent": [round(self.low, 2), round(self.high, 2)],
            "sets_above_zero": self.sets_above_zero,
        }


def range_of(per_set: Sequence[float]) -> Range:
    if len(per_set) != len(SETS):
        raise ValueError(f"All {len(SETS)} sets are needed, and no others")
    middle, half = mean(per_set), T_30_SETS * stdev(per_set) / sqrt(len(SETS))
    return Range(middle, middle - half, middle + half, sum(value > 0 for value in per_set))


def per_set(cases: Cases, arm: str, name: str) -> list[float]:
    return [float(sum(case[name] for case in one)) for one in cases[arm]]


def against(cases: Cases, ours: str, theirs: str, name: str = MONEY) -> Range:
    pairs = zip(per_set(cases, ours, name), per_set(cases, theirs, name), strict=True)
    return range_of([a - b for a, b in pairs])


def half_the_minutes(cases: Cases) -> Range:
    """Twice our minutes minus today's. The whole range must be at zero or below."""
    ours = per_set(cases, NEW_RULES, MINUTES)
    return range_of(
        [2 * a - b for a, b in zip(ours, per_set(cases, TODAYS_RULES, MINUTES), strict=True)]
    )


def harm(cases: Cases) -> list[str]:
    """What forbids every better result."""

    def count(arm: str, name: str) -> float:
        return sum(per_set(cases, arm, name))

    found = [name for name in NEVER if count(NEW_RULES, name)]
    twice = "duplicate_captures_by_recovery"
    if count(NEW_RULES, twice) > min(count(arm, twice) for arm in (TODAYS_RULES, SLOW_LINKS)):
        found.append(twice)
    return found


def word(found: Range) -> str:
    if found.low > 0:
        return "more simulated money"
    return "less simulated money" if found.high < 0 else "no clear difference shown"


def judge(cases: Cases) -> dict[str, Any]:
    """The three answers, in their fixed order. After the first "no" nothing more is claimed."""
    if set(cases) != set(EVERY_ARM):
        raise ValueError("Every approach of the plan is needed, and no other one")
    nothing, minutes = against(cases, NEW_RULES, NOTHING), half_the_minutes(cases)
    links = {rival: against(cases, NEW_RULES, rival) for rival in LINK_RIVALS}
    met = {
        "1": nothing.low > 0,
        "2": minutes.high <= 0,
        "3": all(found.low > 0 for found in links.values()),
    }
    stops, claimed = harm(cases), {}
    open_ = not stops
    for number, holds in met.items():
        open_ = open_ and holds
        claimed[number] = open_
    others = [arm for arm in EVERY_ARM if arm != NEW_RULES]
    return {
        "claimed": claimed,
        "met_alone": met,
        "harm_that_forbids_a_claim": stops,
        "numbers": {
            "1": nothing.as_dict(),
            "2": minutes.as_dict(),
            "3": {rival: found.as_dict() for rival, found in links.items()},
        },
        "shown_without_a_claim": {
            arm: {"words": word(found), **found.as_dict()}
            for arm in others
            for found in (against(cases, NEW_RULES, arm),)
        },
    }


def worlds() -> dict[str, dict[str, Any]]:
    """Both ends of every assumption that the simulation varies, one at a time."""
    return {
        f"{name}, {end}": {name: value}
        for name, low, high in ranges()
        for end, value in (("low", low), ("high", high))
    }


def size(smoke: Cases) -> dict[str, Any]:
    """The smallest difference that the plan would find in 8 of 10 runs, from the smoke run.

    The smoke run had 120 checkouts and differed in a few sales only, so its spread can be far too
    small. That is why the double is shown too.
    """

    def row(theirs: str) -> dict[str, Any]:
        gaps = [
            (a[MONEY] - b[MONEY]) / 100
            for ours, other in zip(smoke["rules_order_proposed"], smoke[theirs], strict=True)
            for a, b in zip(ours, other, strict=True)
        ]
        found = 2.8 * stdev(gaps) * sqrt(CHECKOUTS) / sqrt(len(SETS))
        return {
            "smoke_run_rupees_for_120_checkouts": round(mean(gaps) * CHECKOUTS),
            "found_from_rupees_a_set": round(found),
            "found_from_if_the_spread_is_double": round(2 * found),
        }

    return {"nobody writes": row("no_outreach"), "slow link reminders": row("rules_links_basic")}


def plan(a: CommercialAssumptions = DEFAULTS) -> dict[str, Any]:
    """Everything that is fixed before the run. Its hash is what the owner would approve."""
    content = {
        "name": "commercial-effect",
        "label": "SIMULATION. PROPOSAL: not approved, not run. No rule of the product changes.",
        "requirements": "EFF-03, EFF-05, EFF-08; AR-05, AR-06, AR-07; F-31, F-37; T-20",
        "sets": list(SETS),
        "checkouts_per_set": CHECKOUTS,
        "checkouts_sha256": {
            seed: digest(repr(build_commercial(seed, CHECKOUTS, a))) for seed in SETS
        },
        "assumptions_sha256": a.sha256,
        "arms": {
            name: {"what": arm.what, "route": str(arm.route), "guard": _described(arm.guard)}
            for name, arm in ARMS.items()
        }
        | {
            HISTORICAL: {
                "what": "The real services of that day: links, 24 hours, approvals, AI off"
            }
        },
        "questions": dict(QUESTIONS),
        "answers": {
            "1": "yes only if the whole 95% range of the difference in money is above zero",
            "2": "yes only if the whole 95% range of twice our minutes minus today's is not above "
            "zero. Today's means the same simulated machinery with today's waits and approvals",
            "3": "yes only if the whole range is above zero against the slow and against the fast "
            "link reminders. Both must hold, so no further correction is needed",
            "order": "1, 2, 3. After the first no, later answers are shown and not claimed",
            "range": "Student's t with 29 degrees of freedom over the 30 differences by set",
            "harm": "no claim at all with one message without permission or after a payment that "
            "was known, or with more double payments by recovery than today's rules or slow links",
            "otherwise": "no clear difference shown, or less. Published as it is",
        },
        "never_claimed": [
            "better than every simple reminder. A reminder that opens the original order early "
            "goes the same way as rule 1. The new rules differ from it by the wait and by a person "
            "for large amounts, so they can hardly earn more. It is played and shown",
            "a result of the product. The new rules are simulated rules. The real services play "
            "only as they are today",
            "anything about real shops",
        ],
        "worlds": {
            "sets": list(WORLD_SETS),
            "arms": list(ARMS),
            "changes": worlds(),
            "use": "shown: in how many worlds each answer keeps its sign on average. No claim",
        },
        "runs": {
            "default world": len(SETS) * len(EVERY_ARM),
            "other worlds": len(WORLD_SETS) * len(ARMS) * len(worlds()),
        },
        "rules_of_the_run": [
            "every run once; none is added, dropped or repeated after the first result",
            "no result is shown before all runs of the default world are saved",
            "one version of the code for all runs; a change stops the run",
            "an approach that crashes makes the run invalid and is reported",
        ],
    }
    found: dict[str, Any] = content | {"plan_sha256": digest(content)}
    return found


def _described(guard: Guard | None) -> dict[str, Any] | None:
    return guard.describe() if guard else None
