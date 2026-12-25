"""Expected gain of each option, learned from checkouts where chance chose the option.

Counts of groups, not a model of a person and not a probability that somebody pays. Small groups
are pulled towards the average of all groups. NOT CALIBRATED: nobody compared the numbers with
real customers. The table never sees a hidden cause or an assumption about customers.
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any, Final

from app.simulation.commercial.assumptions import DEFAULTS, CommercialAssumptions
from app.simulation.commercial.scoring import CaseScore, Log
from app.simulation.commercial.strategies import NO_CONTACT, OPTIONS, Option, Timing
from app.simulation.commercial.tools import Hint, Route

# So many observations of its own make a group count as much as the average of all groups.
# Set before the first run and never tuned.
PRIOR: Final = 30
ALL: Final = "all"
_BY_KEY: Final = {option.key: option for option in OPTIONS}
_FEATURES: Final[Mapping[str, Callable[[Option], bool]]] = {
    "link": lambda option: option.route is Route.PAYMENT_LINK,
    "hint": lambda option: option.hint is Hint.OTHER_METHOD,
    "evening": lambda option: option.timing is Timing.EVENING,
    "reminder": lambda option: option.reminder,
}


@dataclass(frozen=True, slots=True)
class Observation:
    group: str
    option: str
    sale: int
    duplicate_by_recovery: int


def observe(log: Log, cases: Sequence[CaseScore]) -> tuple[Observation, ...]:
    """One line per decision. What was chosen counts, also when it could not be carried out."""
    by_number = {case.purchase: case for case in cases}
    return tuple(
        Observation(
            entry["group"],
            entry["option"],
            by_number[entry["purchase"]].sales,
            by_number[entry["purchase"]].duplicate_captures_by_recovery,
        )
        for entry in log
        if entry["what"] == "decided"
    )


def _difference(
    yes: Sequence[Observation], no: Sequence[Observation], towards: float
) -> tuple[float, int]:
    """The difference of the two shares, pulled towards an average. Weight: the smaller side."""
    weight = min(len(yes), len(no))
    if not weight:
        return towards, 0
    raw = sum(o.sale for o in yes) / len(yes) - sum(o.sale for o in no) / len(no)
    return (weight * raw + PRIOR * towards) / (weight + PRIOR), weight


@dataclass(frozen=True, slots=True)
class ValueTable:
    # Extra share of sales, for each group: contact at all, and each feature of a contact.
    effects: Mapping[str, Mapping[str, float]]
    observations: Mapping[str, int]
    duplicates_by_link: float
    duplicates_by_order: float
    fee: float
    message_minor: float
    approval_minor: float
    duplicate_minor: float

    def value_minor(
        self, group: str, option: Option, amount_minor: int, *, needs_person: bool
    ) -> float:
        effects = self.effects.get(group, self.effects[ALL])
        # Each option has a feature or not: half of its effect up, or half of it down.
        share = effects["contact"] + sum(
            effects[name] * (0.5 if has(option) else -0.5) for name, has in _FEATURES.items()
        )
        link = option.route is Route.PAYMENT_LINK
        return (
            share * amount_minor * (1 - self.fee)
            - (self.duplicates_by_link if link else self.duplicates_by_order) * self.duplicate_minor
            - self.message_minor * (1 + option.reminder)
            - (self.approval_minor if needs_person else 0)
        )

    def as_dict(self) -> dict[str, Any]:
        return asdict(self) | {"status": "NOT_CALIBRATED", "prior": PRIOR}


def learn(observations: Iterable[Observation], a: CommercialAssumptions = DEFAULTS) -> ValueTable:
    seen = tuple(observations)
    contacted = [item for item in seen if item.option != NO_CONTACT]
    if not contacted or len(contacted) == len(seen):
        raise ValueError("Learning needs customers who were written to and customers who were not")

    def effects_of(items: Sequence[Observation], towards: Mapping[str, float]) -> dict[str, float]:
        written = [item for item in items if item.option != NO_CONTACT]
        alone = [item for item in items if item.option == NO_CONTACT]
        found = {"contact": _difference(written, alone, towards.get("contact", 0.0))[0]}
        for name, has in _FEATURES.items():
            found[name] = _difference(
                [item for item in written if has(_BY_KEY[item.option])],
                [item for item in written if not has(_BY_KEY[item.option])],
                towards.get(name, 0.0),
            )[0]
        return {name: round(value, 6) for name, value in found.items()}

    def duplicates(link: bool) -> float:
        route = Route.PAYMENT_LINK if link else Route.ORIGINAL_ORDER
        items = [item for item in contacted if _BY_KEY[item.option].route is route]
        return round(sum(i.duplicate_by_recovery for i in items) / max(len(items), 1), 6)

    average = effects_of(seen, {})
    groups = sorted({item.group for item in seen})
    minute = a.person_cost_minor_per_minute
    return ValueTable(
        effects={ALL: average}
        | {
            group: effects_of([item for item in seen if item.group == group], average)
            for group in groups
        },
        observations={ALL: len(seen)}
        | {group: sum(item.group == group for item in seen) for group in groups},
        duplicates_by_link=duplicates(True),
        duplicates_by_order=duplicates(False),
        fee=a.payment_fee,
        message_minor=a.message_cost_minor,
        approval_minor=a.approval_minutes * minute,
        duplicate_minor=a.complaint_cost_minor + a.double_payment_minutes * minute,
    )
