"""From a reading to one payment and one step, the same for rules, a model and people.

For comparing readers: the reading experiment, the stored links and the report of the shadow. It
commands nothing. What is paused, sent or asked is decided elsewhere, as before.
"""

import hashlib
from collections.abc import Collection, Sequence
from enum import StrEnum
from typing import Final
from uuid import UUID

from app.domain.customer_messages.claims import PAID_KINDS, Caution, ClaimKind
from app.domain.purchase_investigation.claim_links import Fits, Money, PaymentLink, money_of
from app.domain.purchase_investigation.facts import PaymentStatus, PurchaseFacts

SAMPLE_RULE: Final = "one-in-ten-v1"


class Step(StrEnum):
    STOP = "stop"
    PERSON = "person"
    WAIT = "wait"
    NOTHING = "nothing"
    GO_ON = "go_on"


def in_sample(message_id: UUID) -> bool:
    """Is a person asked about this message although nobody marked it? The ID decides, so nobody
    picks the easy ones, and everybody who asks again gets the same answer."""
    return int.from_bytes(hashlib.sha256(message_id.bytes).digest()[:8]) % 10 == 0


def asks_for_a_person(links: Sequence[PaymentLink]) -> bool:
    """The only step that a link may add. It never takes one away.

    "My money is gone" about a payment that was sent back, or about one of two that were kept,
    counts as confirmed, and nobody looks (REFUND-LABEL.md).
    """
    for link in links:
        if link.said.kind not in PAID_KINDS:
            continue
        money = [money_of(payment) for payment in link.payments]
        if link.fits is Fits.ONE and money[0] in {Money.RETURNED, Money.PARTLY_RETURNED}:
            return True
        if link.fits is Fits.SEVERAL and any(
            item in {Money.KEPT, Money.RETURNED, Money.PARTLY_RETURNED} for item in money
        ):
            return True
    return False


def step_without_links(
    facts: PurchaseFacts, kinds: Collection[ClaimKind], caution: Caution
) -> Step:
    """A stop, a person, a promise, then what the payments say."""
    if caution.stop_contact:
        return Step.STOP
    if caution.review:
        return Step.PERSON
    # A purchase that was paid once never goes back to unpaid (``purchase_service``).
    if any(
        item.status in {PaymentStatus.CAPTURED, PaymentStatus.REFUNDED} for item in facts.payments
    ):
        return Step.NOTHING
    return Step.WAIT if ClaimKind.PROMISE_TO_PAY in kinds or facts.open_payments else Step.GO_ON


def one_payment(links: Sequence[PaymentLink]) -> str | None:
    """Two claims about two payments name no single one."""
    found = {link.payment.payment_id for link in links if link.payment is not None}
    return found.pop() if len(found) == 1 else None


def step_of(
    facts: PurchaseFacts,
    kinds: Collection[ClaimKind],
    caution: Caution,
    links: Sequence[PaymentLink],
) -> Step:
    step = step_without_links(facts, kinds, caution)
    return Step.PERSON if step is not Step.STOP and asks_for_a_person(links) else step
