"""What every approach may see and do in the commercial simulation. The same for all.

It extends the shop tools of Stage 2, so the real ReclaimRail services can play here through
their existing adapter. Nothing answers "why did it really fail?" or "will it succeed later?".
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from app.simulation.tools import LinkView, ShopTools


class Route(StrEnum):
    # The customer opens the original order again on the shop's own page.
    ORIGINAL_ORDER = "original_order"
    # A Razorpay link with an order of its own.
    PAYMENT_LINK = "payment_link"


class Hint(StrEnum):
    NONE = "none"
    OTHER_METHOD = "other_method"


class Answer(StrEnum):
    WAITING = "waiting"
    YES = "yes"
    NO = "no"


@dataclass(frozen=True, slots=True)
class AttemptSeen:
    payment_id: str
    order_id: str
    status: str
    method: str
    created_at: float
    # When the last status was reported, for a failure the moment of the failure.
    changed_at: float
    via: str
    error_code: str | None
    error_reason: str | None
    error_source: str | None
    error_step: str | None

    @property
    def paid(self) -> bool:
        return self.status == "captured"


@dataclass(frozen=True, slots=True)
class PurchaseSeen:
    """One purchase as the shop knows it. Orders are joined by the shop's own number."""

    reference: str
    amount_minor: int
    opened_at: float
    valid_until: float
    contact_allowed: bool
    # The shop's own systems say that this purchase is over (sold out, cancelled).
    cancelled: bool
    orders: tuple[str, ...]
    attempts: tuple[AttemptSeen, ...]

    @property
    def payments_kept(self) -> tuple[AttemptSeen, ...]:
        return tuple(item for item in self.attempts if item.paid)

    @property
    def paid(self) -> bool:
        return any(item.status in {"captured", "refunded"} for item in self.attempts)

    def ended(self, now: float) -> bool:
        return self.cancelled or now >= self.valid_until


class CommercialTools(ShopTools, Protocol):
    def purchases(self) -> tuple[PurchaseSeen, ...]:
        """Purchases that are not known as finished, from the notices that arrived."""
        ...

    def read_purchase(self, reference: str) -> PurchaseSeen:
        """Ask Razorpay about every known order now. `AnswerLostError`: the state is unknown."""
        ...

    def reference_of(self, payment_id: str) -> str: ...

    def link_for(self, reference: str, *, link_reference: str, expires_at: float) -> LinkView:
        """Make a payment link for this purchase, as `create_link` does."""
        ...

    def write_to_customer(
        self, reference: str, route: Route, hint: Hint, link_id: str | None = None
    ) -> None: ...

    def ask_person(self, reference: str, task: str) -> str:
        """Give the one person on duty a task. How long it takes is the same for all."""
        ...

    def person_answer(self, ticket: str) -> Answer: ...

    def refund_second_payment(self, reference: str) -> None: ...

    def note(self, reference: str, what: str, **details: object) -> None:
        """Write a decision into the log. It changes nothing."""
        ...
