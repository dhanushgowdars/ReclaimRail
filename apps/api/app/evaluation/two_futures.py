"""One invented purchase, two futures: with ReclaimRail and with another approach. Read only.

This reads one finished file. ``studies.two_futures.build`` made it from saved simulation runs, and
a test builds it again and compares. The product never touches the simulation itself. No scenario
was picked: all purchases of the runs are in the file, with the counts of better, worse and equal
ones, and those where ReclaimRail loses are as easy to find.
"""

import gzip
import hashlib
import json
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Any, Final

LABEL: Final = "SIMULATION"
CONTRACT: Final = "two-futures-v1"
OURS: Final = "reclaimrail"
SAVED: Final = Path(__file__).with_name("two_futures.json.gz")
# Of the content. Another file is not served.
SAVED_SHA256: Final = "cbf0a721583f4abe44dd24a9f5c00c38bab25d61c8ccf06d1151c194b88158b8"


class Rival(StrEnum):
    SIMPLE_RULES = "simple_rules"
    BASIC_AGENT = "basic_agent"
    DO_NOTHING = "do_nothing"


class Result(StrEnum):
    """ReclaimRail's money minus the other approach's, for one purchase."""

    BETTER = "better"
    WORSE = "worse"
    EQUAL = "equal"


class Order(StrEnum):
    # As the purchases were drawn. Nothing is moved to the front.
    AS_DRAWN = "as_drawn"
    WORST_FIRST = "worst_first"
    BEST_FIRST = "best_first"


NOT_CLAIMED: Final = (
    "These purchases, customers and banks are invented. No side of a scenario happened.",
    "It is not Razorpay Test Mode evidence, not a measurement of a shop and not income.",
    "Late payments, patience and answers of customers are assumptions. Other assumptions give "
    "other results.",
    "The runs were saved before contact hours, registered orders, connected evidence and the "
    "slower retry after 'too many requests'. Today's product was not played again.",
    "They are known development purchases. The protected benchmark has not been run.",
    "The logs hold no stored decision records. Decisions are derived from the known rule of each "
    "approach and from what it did, and each one says which.",
)


class TwoFuturesError(RuntimeError):
    """The saved comparison is missing or changed. Nothing is served from it."""


class UnknownScenarioError(LookupError):
    pass


def content_digest(content: object) -> str:
    text = json.dumps(content, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


@lru_cache(maxsize=1)
def load_comparison() -> dict[str, Any]:
    """Read once per process: the file belongs to the release and does not change meanwhile."""
    try:
        content = json.loads(gzip.decompress(SAVED.read_bytes()))
    except (OSError, EOFError, ValueError) as error:
        raise TwoFuturesError("The saved comparison cannot be read") from error
    if content_digest(content) != SAVED_SHA256:
        raise TwoFuturesError("The saved comparison was changed")
    return {
        "overview": content["overview"],
        "purchases": {item["scenario_id"]: item for item in content["purchases"]},
    }


def _labelled(**content: object) -> dict[str, object]:
    return {
        "label": LABEL,
        "contract": CONTRACT,
        "not_claimed": list(NOT_CLAIMED),
        **content,
    }


def _summary(purchase: dict[str, Any], rival: Rival) -> dict[str, Any]:
    against = purchase["against"][rival.value]
    return {name: value for name, value in against.items() if name != "difference"}


def _counts(rival: Rival) -> object:
    return next(
        item["scenarios"]
        for item in load_comparison()["overview"]["comparisons"]
        if item["against"] == rival.value
    )


def overview() -> dict[str, object]:
    """All purchases together, against every other approach."""
    return _labelled(**load_comparison()["overview"], saved_sha256=SAVED_SHA256)


def list_scenarios(
    rival: Rival,
    *,
    result: Result | None = None,
    unclear_failure: bool | None = None,
    waited_without_need: bool | None = None,
    order: Order = Order.AS_DRAWN,
    offset: int = 0,
    limit: int = 50,
) -> dict[str, object]:
    """Scenarios of one comparison. The counts are always those of the whole comparison."""
    found = [
        item
        for purchase in load_comparison()["purchases"].values()
        if (item := _summary(purchase, rival))
        and result in {None, item["result"]}
        and unclear_failure in {None, item["failure_is_unclear"]}
        and waited_without_need in {None, item["reclaimrail_waited_without_need"]}
    ]
    if order is not Order.AS_DRAWN:
        sign = 1 if order is Order.WORST_FIRST else -1
        found.sort(key=lambda item: sign * int(item["difference_minor"]))
    return _labelled(
        against=rival,
        all_scenarios=_counts(rival),
        matching=len(found),
        scenarios=found[offset : offset + limit],
    )


def scenario(key: str, rival: Rival) -> dict[str, object]:
    """Both futures of one purchase, side by side."""
    purchase = load_comparison()["purchases"].get(key)
    if purchase is None:
        raise UnknownScenarioError(key)
    return _labelled(
        **purchase["against"][rival.value],
        circumstances=purchase["circumstances"],
        known_only_to_the_simulation=purchase["known_only_to_the_simulation"],
        futures=[purchase["futures"][OURS], purchase["futures"][rival.value]],
        assumptions="the same for both sides, listed in the overview",
        sources=load_comparison()["overview"]["sources"],
    )
