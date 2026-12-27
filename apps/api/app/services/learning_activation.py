"""What still stands between the shadow and a choice that decides (A3).

No setting and no row can switch it on: the database refuses `in_force`, and nothing carries out a
choice. This list says why, so that nobody takes the counts of the shadow for a result, and so that
whoever switches it on later knows what must be gone first. It is a list and not a gate: taking a
line out of it switches nothing on.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from app.services.commercial_measurement_service import Measurement


class WhoResolves(StrEnum):
    OWNER = "owner"
    DEVELOPMENT = "development"
    TIME = "time"


@dataclass(frozen=True, slots=True)
class Blocker:
    code: str
    says: str
    who: WhoResolves


ALWAYS: Final = (
    Blocker(
        "which_draw_counts_for_joined_purchases",
        "When orders with different draws turn out to be one purchase, nobody has decided which "
        "draw counts. Such purchases are in no estimate, and leaving them out can shift it.",
        WhoResolves.OWNER,
    ),
    Blocker(
        "strategy_gate_not_met",
        "EFF-03 and EFF-04 are not met: no other strategy has shown that it is better than the "
        "fixed rule.",
        WhoResolves.DEVELOPMENT,
    ),
    Blocker(
        "plan_ignores_the_choice",
        "The plan follows the fixed rule. Nothing carries out another choice or leaves a customer "
        "of a control group alone.",
        WhoResolves.DEVELOPMENT,
    ),
    Blocker(
        "not_allowed_by_the_owner",
        "The owner has allowed neither a control group nor exploring. The database refuses both.",
        WhoResolves.OWNER,
    ),
)


def learning_blockers(measured: Measurement, *, lookup_enabled: bool) -> tuple[Blocker, ...]:
    """The ones that always stand, and those that the records of this shop add. `lookup_enabled`:
    whether Razorpay may be asked about payments that only a link names."""
    found = list(ALWAYS)
    if missing := sum(measured.payment_missing.values()):
        found.append(
            Blocker(
                "payments_only_a_link_names",
                f"{missing} drawn purchases were paid by a payment that is not stored. Their "
                "outcomes are unknown, and only contacted customers have links."
                + ("" if lookup_enabled else " Looking them up at Razorpay is switched off."),
                WhoResolves.TIME if lookup_enabled else WhoResolves.OWNER,
            )
        )
    if measured.overdue:
        found.append(
            Blocker(
                "outcomes_overdue",
                f"{measured.overdue} drawn purchases should have an outcome by now and have none.",
                WhoResolves.DEVELOPMENT,
            )
        )
    if measured.given_up:
        found.append(
            Blocker(
                "decisions_without_a_draw",
                f"The part of learning gave up on {measured.given_up} decisions.",
                WhoResolves.DEVELOPMENT,
            )
        )
    return tuple(found)
