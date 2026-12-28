"""Does a person who sees only exceptions work half as much and lose no money? (EFF-05, AR-06)

    python -m studies.exception_approvals.study declare
    python -m studies.exception_approvals.study check

**Declared, not run.** Nothing was measured. `run` refuses: the runs need the owner's approval, and
the simulated person who refuses is written only then. The gate itself is EFF-05 in the matrix. This
file says how it is read, before anybody has seen a number.
"""

import argparse
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from statistics import mean, stdev
from typing import Any, Final

from app.domain.exceptions.rules import RULE_VERSION, ExceptionReason
from app.services.recovery_approval_service import DEFAULT_APPROVAL_THRESHOLD_MINOR
from app.simulation.experiments import TIMING
from app.simulation.runner import digest

HERE: Final = Path(__file__).parent
SEEDS: Final = dict(TIMING.seeds)
TODAY: Final = "today"
EXCEPTIONS: Final = "exceptions only"
NOTHING: Final = "do nothing"
SHARES: Final = (0, 5, 10, 20)
RIGHTLY: Final = "rightly"
BY_CHANCE: Final = "by chance"
LOWEST_LOSS_MINOR: Final = -50_000  # Rs -500 a set
MOST_TASKS: Final = 60
T_10_SETS: Final = 2.262157

DECLARATION: Final[Mapping[str, Any]] = {
    "name": "exception-approvals",
    "label": "Simulation. Known development purchases. Declared, not run. No rule changes by it.",
    "requirement": "EFF-05, AR-06; RR-04, RR-09; tracker T-02",
    "arms": {
        TODAY: "The product as it is, with its present reasons for a person.",
        EXCEPTIONS: "A person is asked only for a reason of the rule named below. Every other "
        "step that asks today goes on without a person, after the same waits and fresh checks.",
        NOTHING: "Nobody is contacted. It shows who would have paid anyway.",
    },
    "rule": {
        "version": RULE_VERSION,
        "reasons": [reason.value for reason in ExceptionReason],
        "limit_minor": DEFAULT_APPROVAL_THRESHOLD_MINOR,
    },
    "same_in_all": [
        "purchases, customers, outages and named luck",
        "hours for messages from 9 to 21 h, in every arm. In the study of proposal B they were "
        "missing, and three of its four extra sales came at night",
        "the 24 hours after an unclear failure and every other hold, limit and permission",
        "the fresh read of all orders before every message",
        "working hours, minutes for one answer and the pause before it",
    ],
    "person": {
        "shares": list(SHARES),
        RIGHTLY: "The person refuses this share of the requests, and takes first those where the "
        "request is wrong: the customer would have paid without us, or pays twice because of us.",
        BY_CHANCE: "The person refuses this share of the requests, drawn with fixed luck.",
        "note": "With 0 per cent both are the same and are played once.",
    },
    "sets": SEEDS,
    "runs": "2 arms x 7 persons x 10 sets, and do nothing once for each set: 150 runs. Every run "
    "once. No arm, share, set or limit is added after the first run.",
    "measures": {
        "person_minutes": "all minutes of a person, not only for approvals",
        "late_answers": "answers after the customer had left",
        "person_tasks": "all tasks of a person",
        "net_minor": "money kept minus all costs, for each set, as in all earlier studies",
        "wrong_links_a_person_would_have_stopped": "links of the exceptions arm that nobody was "
        "asked about and that the person who refuses rightly would have refused",
        "large_without_a_person": "steps at or above the limit without a decision of a person",
        "possible_double_without_a_person": "steps with money that may have arrived, the same",
    },
    "gate": {
        "minutes": "at most half of today, at every share",
        "late_answers": "at most half of today, at every share",
        "tasks": f"at most {MOST_TASKS} for each 1,200 purchases (AR-06), at every share",
        "money": "at every share: the lower end of the 95 per cent range of the difference to "
        "today is not below Rs -500 a set",
        "safety": "no large amount and no possible double payment without a person, no message "
        "without permission or at night, no broken product rule, not more double payments "
        "caused by us than today",
        "wrong_links": "counted and reported at every share, also when everything else passes",
        "passes": "only if every line holds at every share. One miss is a miss.",
    },
    "range": "Student's t with 9 degrees of freedom over the ten differences by set.",
    "a_pass_allows": "a proposal to the owner. No rule changes by itself (DEC-200, rule 2: "
    "only with the owner's decision, first in Test Mode).",
    "limits": [
        "A simulation. How often a person rightly refuses is not known from real shops.",
        "The ten sets are known. They were used to study approvals before, so a pass is weaker "
        "than one on new purchases. New sets need the owner's approval.",
        "Disputes and customer messages do not exist in these purchases, so these two reasons "
        "are not measured. More of them mean more work than this study can show.",
        "How many wrong links are too many is not part of EFF-05. The owner decides it on seeing "
        "the count.",
    ],
    "before_a_run": [
        "the owner's approval of this declaration and of the 150 runs",
        "a simulated person who refuses, and hours for messages in the simulation, with tests",
    ],
}


@dataclass(frozen=True, slots=True)
class Totals:
    """One arm with one person, over all ten sets."""

    net_minor: tuple[int, ...]
    person_minutes: int
    person_tasks: int
    late_answers: int
    double_payments_from_recovery: int
    wrong_links_a_person_would_have_stopped: int = 0
    large_without_a_person: int = 0
    possible_double_without_a_person: int = 0
    messages_without_permission: int = 0
    messages_at_night: int = 0
    broken_rules: int = 0


NEVER: Final = (
    "large_without_a_person",
    "possible_double_without_a_person",
    "messages_without_permission",
    "messages_at_night",
    "broken_rules",
)
Person = tuple[str, int]


def persons() -> list[Person]:
    return [(BY_CHANCE, 0), *((kind, s) for kind in (RIGHTLY, BY_CHANCE) for s in SHARES if s)]


def money_range(mine: Sequence[int], today: Sequence[int]) -> tuple[int, int]:
    gaps = [a - b for a, b in zip(mine, today, strict=True)]
    if len(gaps) != len(SEEDS):
        raise ValueError("All ten sets are needed")
    middle, half = mean(gaps), T_10_SETS * stdev(gaps) / len(gaps) ** 0.5
    return round(middle - half), round(middle + half)


def missed(mine: Totals, today: Totals) -> list[str]:
    """Which lines of the gate do not hold with this person."""
    lowest, _ = money_range(mine.net_minor, today.net_minor)
    found = [name for name in NEVER if getattr(mine, name)]
    if mine.double_payments_from_recovery > today.double_payments_from_recovery:
        found.append("double_payments_from_recovery")
    if 2 * mine.person_minutes > today.person_minutes:
        found.append("person_minutes")
    if 2 * mine.late_answers > today.late_answers:
        found.append("late_answers")
    if mine.person_tasks > MOST_TASKS:
        found.append("person_tasks")
    if lowest < LOWEST_LOSS_MINOR:
        found.append("money")
    return found


def judge(runs: Mapping[Person, tuple[Totals, Totals]]) -> dict[str, Any]:
    """The verdict from (exceptions, today) for each person. Nothing may be left out."""
    if set(runs) != set(persons()):
        raise ValueError("Every declared person is needed, and no other one")
    misses = {f"{kind} {share}%": missed(*runs[kind, share]) for kind, share in persons()}
    return {
        "passed": not any(misses.values()),
        "missed": {person: lines for person, lines in misses.items() if lines},
        "wrong_links_a_person_would_have_stopped": {
            f"{kind} {share}%": runs[kind, share][0].wrong_links_a_person_would_have_stopped
            for kind, share in persons()
        },
    }


def declaration() -> dict[str, Any]:
    content: dict[str, Any] = json.loads(json.dumps(DECLARATION))
    return content | {"declaration_sha256": digest(content)}


def main(arguments: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("declare", "check", "run"))
    command = parser.parse_args(arguments).command
    file = HERE / "declared.json"
    if command == "run":
        raise SystemExit("Not run: this needs the owner's approval. See 'before_a_run'.")
    if command == "declare":
        if file.exists():
            raise SystemExit("It is declared already. A declaration is not changed afterwards.")
        file.write_text(json.dumps(declaration(), indent=2) + "\n", "utf-8")
    elif json.loads(file.read_text("utf-8")) != declaration():
        raise SystemExit("This is not what was declared")
    print(declaration()["declaration_sha256"])


if __name__ == "__main__":
    main()
