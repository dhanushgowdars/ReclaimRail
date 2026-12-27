"""When a customer may be written to. One gate for every strategy that is compared here.

A strategy chooses only what this gate allows. The gate decides about waiting, permission, hours,
the number of messages and a person's approval. It never looks at the value of a purchase to the
shop, and no strategy can change it.

`TODAY` copies the rules of the product. `PROPOSED` is the hypothetical rule of section 11 of the
independent review: nobody approved it, and the product does not use it. `BASIC` is a careful shop
with a timer.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from app.core.config import Settings
from app.domain.payments.failures import (
    DEFAULT_FAILURE_POLICY,
    UNCERTAIN_FAILURE_HOLD,
    FailureClass,
)
from app.domain.recovery.contact_hours import ContactHours
from app.simulation.commercial.tools import AttemptSeen, PurchaseSeen, Route
from app.simulation.world import SIMULATION_START, moment

HOURS: Final = ContactHours()
MAX_MESSAGES: Final = 2
REMINDER_AFTER: Final = 1200.0
# A reminder about a checkout that nobody tried to pay. The same for every strategy.
WAIT_AFTER_LEAVING: Final = 1440.0
_HOLD: Final = UNCERTAIN_FAILURE_HOLD.total_seconds() / 60
_THRESHOLD: Final[int] = Settings.model_fields["recovery_approval_threshold_minor"].default


def next_open(minute: float) -> float:
    opens = HOURS.next_open(moment(minute))
    return max(minute, (opens - SIMULATION_START).total_seconds() / 60)


def is_unclear(attempt: AttemptSeen) -> bool:
    """The product's own rule. The diagnosis of a cause has no influence on it."""
    return (
        DEFAULT_FAILURE_POLICY.classify(
            error_code=attempt.error_code,
            error_reason=attempt.error_reason,
            error_source=attempt.error_source,
            method=attempt.method,
        )
        is not FailureClass.DEFINITE
    )


@dataclass(frozen=True, slots=True)
class Guard:
    name: str
    status: str
    wait_after_clear: float
    wait_after_unclear: Mapping[Route, float]
    person_if_unclear: bool
    person_from_minor: int | None

    def stop_reason(self, purchase: PurchaseSeen, now: float) -> str | None:
        if purchase.paid:
            return "paid"
        if purchase.ended(now):
            return "purchase_over"
        return None if purchase.contact_allowed else "no_permission"

    def ready_at(self, purchase: PurchaseSeen, route: Route) -> float | None:
        """The first moment for this way. None while a payment is still in progress."""
        if any(item.status == "authorized" for item in purchase.attempts):
            return None
        waits = [
            item.changed_at
            + (self.wait_after_unclear[route] if is_unclear(item) else self.wait_after_clear)
            for item in purchase.attempts
            if item.status == "failed"
        ]
        # A later attempt never shortens an earlier wait.
        return max(waits, default=purchase.opened_at + WAIT_AFTER_LEAVING)

    def needs_person(self, purchase: PurchaseSeen) -> bool:
        large = self.person_from_minor is not None
        large = large and purchase.amount_minor >= (self.person_from_minor or 0)
        unclear = any(item.status == "failed" and is_unclear(item) for item in purchase.attempts)
        return large or (self.person_if_unclear and unclear)

    def describe(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status,
            "wait_after_clear": self.wait_after_clear,
            "wait_after_unclear": {str(k): v for k, v in self.wait_after_unclear.items()},
            "wait_after_leaving": WAIT_AFTER_LEAVING,
            "person_if_unclear": self.person_if_unclear,
            "person_from_minor": self.person_from_minor,
            "hours": [HOURS.earliest_hour, HOURS.latest_hour],
            "max_messages": MAX_MESSAGES,
            "reminder_after": REMINDER_AFTER,
        }


BASIC: Final = Guard(
    "basic",
    "a shop without ReclaimRail",
    180,
    {Route.ORIGINAL_ORDER: 180, Route.PAYMENT_LINK: 180},
    False,
    None,
)
TODAY: Final = Guard(
    "today",
    "the rules of the product",
    1,
    {Route.ORIGINAL_ORDER: _HOLD, Route.PAYMENT_LINK: _HOLD},
    True,
    _THRESHOLD,
)
PROPOSED: Final = Guard(
    "proposed",
    "hypothetical: not approved, not in the product",
    15,
    {Route.ORIGINAL_ORDER: 15, Route.PAYMENT_LINK: _HOLD},
    False,
    _THRESHOLD,
)
GUARDS: Final = {guard.name: guard for guard in (BASIC, TODAY, PROPOSED)}
