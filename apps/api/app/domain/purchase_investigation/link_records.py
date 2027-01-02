"""One reading of a message, tied to payments, in the form of ``message_payment_links``.

The columns stand in ``studies/ai_headroom/SHADOW-TABLES.md``. A row holds closed words, IDs and
times: no words of the customer, no name and no amount. It explains and allows nothing.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from app.domain.customer_messages.claims import (
    Caution,
    Certainty,
    ClaimKind,
    CustomerClaim,
)
from app.domain.purchase_investigation.claim_links import (
    CLAIM_LINKS_VERSION,
    Doubt,
    Fits,
    Money,
    Said,
    Why,
    link_payments,
)
from app.domain.purchase_investigation.facts import PurchaseFacts
from app.domain.purchase_investigation.message_step import Step, step_of
from app.domain.purchase_investigation.past_way import PAST_WAY_VERSION, WAYS, past_way

# Both rules decide which payment is meant, so a change of either is another version.
LINKS_VERSION: Final = f"{CLAIM_LINKS_VERSION}+{PAST_WAY_VERSION}"


@dataclass(frozen=True, slots=True)
class LinkRow:
    # From 1. 0: this reading holds no claim at all.
    claim_number: int
    claim_kind: ClaimKind | None
    said_way: str | None
    fits: Fits
    why: Why
    doubts: tuple[Doubt, ...]
    payment_ids: tuple[str, ...]
    money: Money | None
    # Where this whole reading leads, so the same in all its rows. Payments change later, so nobody
    # could work it out again when a person has decided. It is a record and no command.
    step: Step
    facts_as_of: datetime
    links_version: str = LINKS_VERSION

    def __post_init__(self) -> None:
        """The same rules as the checks of the table, so that a wrong row fails here first."""
        found = len(self.payment_ids)
        counts = {Fits.ONE: found == 1, Fits.SEVERAL: found >= 2, Fits.NONE: found == 0}
        if not counts[self.fits] or len(set(self.payment_ids)) != found:
            raise ValueError("The number of payments does not belong to this answer")
        if (self.money is not None) != (self.fits is Fits.ONE):
            raise ValueError("What happened to the money is known for exactly one payment")
        if self.claim_number < 0 or (self.claim_number == 0) != (self.claim_kind is None):
            raise ValueError("Only a reading without a claim has the number 0")
        if self.claim_kind is None and self.why is not Why.ABOUT_NO_PAYMENT:
            raise ValueError("Without a claim nothing is said about a payment")
        if self.said_way is not None and self.said_way not in WAYS:
            raise ValueError("There is no such way of paying")
        if self.facts_as_of.tzinfo is None:
            raise ValueError("The time of the facts needs a time zone")


def said_by(
    claims: Sequence[CustomerClaim], *, text: str, message_id: str, sent_at: datetime
) -> tuple[Said, ...]:
    """Code finds the way of paying for every reader, so none of them gets more help."""
    return tuple(
        Said(
            evidence_id=f"message:{message_id}#{number}",
            kind=claim.kind,
            sent_at=sent_at,
            unsure=claim.certainty is Certainty.UNSURE,
            amount_minor=claim.amount_minor,
            payment_id=claim.payment_reference,
            method=past_way(text, claim.start, claim.start + len(claim.quote)),
        )
        for number, claim in enumerate(claims, start=1)
    )


def link_rows(facts: PurchaseFacts, said: Sequence[Said], caution: Caution) -> tuple[LinkRow, ...]:
    """At least one row, so "read, and nothing to tie" is not the same as "never looked at"."""
    links = link_payments(facts, said)
    step = step_of(facts, {item.kind for item in said}, caution, links)
    if not links:
        return (
            LinkRow(
                claim_number=0,
                claim_kind=None,
                said_way=None,
                fits=Fits.NONE,
                why=Why.ABOUT_NO_PAYMENT,
                doubts=(),
                payment_ids=(),
                money=None,
                step=step,
                facts_as_of=facts.as_of,
            ),
        )
    return tuple(
        LinkRow(
            claim_number=number,
            claim_kind=link.said.kind,
            said_way=link.said.method,
            fits=link.fits,
            why=link.why,
            doubts=link.doubts,
            payment_ids=tuple(payment.payment_id for payment in link.payments),
            money=link.money,
            step=step,
            facts_as_of=facts.as_of,
        )
        for number, link in enumerate(links, start=1)
    )
