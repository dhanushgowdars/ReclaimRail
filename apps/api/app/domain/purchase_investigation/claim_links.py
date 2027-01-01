"""Which payment does a customer mean, and what overtook an approval? Four comparisons of fields.

1. A claimed debit belongs to a payment that took money, also when the money went back later.
2. A claimed payment belongs to the payment that its amount, its way of paying or its ID picks out.
3. A promise to pay belongs to the try that came after it.
4. An approval was asked for before an outage was first seen.

Each comparison answers with exactly one payment, several, or none, and always says why. Two that
fit are never cut down to one by a guess. The same code serves every reader of messages: written
rules, a model or a person fill in ``Said`` and nothing else.

``find_connections`` does not use this module, and neither does anything else in the product: the
frozen pilots and the stored receipts rest on the connections as they are. A link explains. It
never makes a claim true, never says that a purchase is paid or unpaid, and allows nothing.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Final

from app.domain.customer_messages.claims import PAID_KINDS, ClaimKind
from app.domain.purchase_investigation.connections import _concerns
from app.domain.purchase_investigation.facts import (
    ApprovalRecord,
    IncidentRecord,
    PaymentRecord,
    PaymentStatus,
    PurchaseFacts,
    StatementRecord,
)

CLAIM_LINKS_VERSION: Final = "claim-links-v1"
# ``amounts_in`` reads rupees only, so an amount in a message says nothing about another currency.
AMOUNTS_ARE_IN: Final = "INR"


class Fits(StrEnum):
    ONE = "one"
    SEVERAL = "several"
    NONE = "none"


class Why(StrEnum):
    # One or several.
    NAMED_BY_ID = "named_by_id"
    DETAILS_FIT = "details_fit"
    # Nothing in the words picks it out, but no other payment can have taken money.
    NO_OTHER_IS_POSSIBLE = "no_other_is_possible"
    MADE_AFTER_THE_PROMISE = "made_after_the_promise"
    # None.
    ABOUT_NO_PAYMENT = "about_no_payment"
    ID_NOT_KNOWN = "id_not_known"
    DETAILS_CONTRADICT_THE_ID = "details_contradict_the_id"
    NO_PAYMENT_BEFORE_THE_MESSAGE = "no_payment_before_the_message"
    DETAILS_FIT_NOTHING = "details_fit_nothing"
    WAY_NOT_VISIBLE_TO_US = "way_not_visible_to_us"
    AN_ORDER_IS_NOT_CHECKED = "an_order_is_not_checked"
    NO_TRY_AFTER_THE_PROMISE = "no_try_after_the_promise"


class Money(StrEnum):
    """What our records show about the money of one payment. The customer's words add nothing."""

    KEPT = "kept"
    # The customer is right that money left. It went back.
    RETURNED = "returned"
    PARTLY_RETURNED = "partly_returned"
    MAY_STILL_ARRIVE = "may_still_arrive"
    # Razorpay got nothing. A bank can still have taken money and give it back by itself.
    DID_NOT_ARRIVE = "did_not_arrive"
    SOURCES_DISAGREE = "sources_disagree"


class Doubt(StrEnum):
    # True for every link: an order that nobody reported is invisible.
    OTHER_ORDERS_MAY_EXIST = "other_orders_may_exist"
    CUSTOMER_WAS_NOT_SURE = "customer_was_not_sure"
    # These words also fit an older payment that clearly failed.
    A_FAILED_PAYMENT_FITS_TOO = "a_failed_payment_fits_too"
    # Another payment that can hold money fits too, except for the way. People mix these up: a card
    # on UPI is called "card", and every debit comes "from my bank".
    ONLY_THE_WAY_DECIDES = "only_the_way_decides"
    LAST_ANSWER_IS_OLD = "last_answer_is_old"
    PROVIDER_IS_SILENT = "provider_is_silent"
    OUTAGE_NOT_FROM_PROVIDER = "outage_not_from_provider"
    # The outage is at one bank, and nobody knows the bank of a payment.
    BANK_OF_THE_PAYMENT_NOT_KNOWN = "bank_of_the_payment_not_known"
    # Stored is when the approval was asked for, and when we first saw the outage.
    EXACT_ORDER_IN_TIME_NOT_STORED = "exact_order_in_time_not_stored"


@dataclass(frozen=True, slots=True)
class Said:
    """What one reader took from a message. ``method`` is a word of Razorpay, such as ``upi``."""

    evidence_id: str
    kind: ClaimKind
    sent_at: datetime
    unsure: bool = False
    amount_minor: int | None = None
    payment_id: str | None = None
    method: str | None = None


@dataclass(frozen=True, slots=True)
class PaymentLink:
    said: Said
    fits: Fits
    why: Why
    # Exactly one for ``ONE``, at least two for ``SEVERAL``, empty for ``NONE``.
    payments: tuple[PaymentRecord, ...] = ()
    doubts: tuple[Doubt, ...] = ()

    @property
    def payment(self) -> PaymentRecord | None:
        return self.payments[0] if self.fits is Fits.ONE else None

    @property
    def money(self) -> Money | None:
        return money_of(self.payment) if self.payment is not None else None


@dataclass(frozen=True, slots=True)
class OutageLink:
    """This approval is older than what we know about this outage."""

    approval: ApprovalRecord
    incident: IncidentRecord
    # The payments of the purchase whose way of paying the outage covers.
    payments: tuple[PaymentRecord, ...]
    doubts: tuple[Doubt, ...]


def said_in(statement: StatementRecord) -> Said:
    """The stored statement as it is. It does not hold the way of paying."""
    return Said(
        statement.evidence_id,
        statement.kind,
        statement.sent_at,
        statement.certainty != "stated",
        statement.amount_minor,
        statement.payment_id,
    )


def money_of(payment: PaymentRecord) -> Money:
    status = payment.status
    if status is PaymentStatus.REFUNDED:
        return Money.RETURNED
    if status is PaymentStatus.CAPTURED:
        return Money.PARTLY_RETURNED if payment.refunded_minor > 0 else Money.KEPT
    if status is PaymentStatus.CONFLICTING:
        return Money.SOURCES_DISAGREE
    return Money.MAY_STILL_ARRIVE if _can_hold_money(payment) else Money.DID_NOT_ARRIVE


def _can_hold_money(payment: PaymentRecord) -> bool:
    """It took money, or nobody can rule that out yet."""
    return not (payment.status is PaymentStatus.FAILED and payment.settled)


def _amount_fits(said: Said, payment: PaymentRecord) -> bool:
    return said.amount_minor is None or (payment.amount_minor, payment.currency) == (
        said.amount_minor,
        AMOUNTS_ARE_IN,
    )


def _way_fits(said: Said, payment: PaymentRecord) -> bool:
    # A payment whose way is not known cannot be ruled out, and it cannot win either.
    return (
        said.method is None
        or payment.method is None
        or payment.method.casefold() == said.method.casefold()
    )


def _details_fit(said: Said, payment: PaymentRecord) -> bool:
    """Nothing the customer said speaks against this payment."""
    return _amount_fits(said, payment) and _way_fits(said, payment)


def _in_time(payments: Iterable[PaymentRecord]) -> tuple[PaymentRecord, ...]:
    """The order of the records never changes an answer."""
    return tuple(sorted(payments, key=lambda item: (item.created_at, item.payment_id)))


def _found(
    facts: PurchaseFacts, said: Said, why: Why, payments: Iterable[PaymentRecord], *more: Doubt
) -> PaymentLink:
    """One or several, with every doubt that any of them has."""
    those = _in_time(payments)
    doubts = list(more)
    if said.unsure:
        doubts.append(Doubt.CUSTOMER_WAS_NOT_SURE)
    if any(payment.stale_at(facts.as_of) for payment in those):
        doubts.append(Doubt.LAST_ANSWER_IS_OLD)
    if any(payment.provider_silent for payment in those):
        doubts.append(Doubt.PROVIDER_IS_SILENT)
    return PaymentLink(
        said,
        Fits.ONE if len(those) == 1 else Fits.SEVERAL,
        why,
        those,
        (*doubts, Doubt.OTHER_ORDERS_MAY_EXIST),
    )


def _unchecked_order_fits(facts: PurchaseFacts, said: Said) -> bool:
    """The shop reported an order, and nobody has looked yet whether it was paid."""
    return facts.join_pending or any(
        order.registration not in {None, "refused"}
        and (order.open or order.needs_person)
        and (
            said.amount_minor is None
            or order.amount_minor is None
            or (order.amount_minor, order.currency) == (said.amount_minor, AMOUNTS_ARE_IN)
        )
        for order in facts.orders
    )


def _named(facts: PurchaseFacts, said: Said, possible: Sequence[PaymentRecord]) -> PaymentLink:
    """The customer wrote an ID. It is right or it is not; no other payment takes its place."""
    named = facts.payment(said.payment_id)
    if named is None:
        return PaymentLink(said, Fits.NONE, Why.ID_NOT_KNOWN)
    if named not in possible or not _details_fit(said, named):
        return PaymentLink(said, Fits.NONE, Why.DETAILS_CONTRADICT_THE_ID)
    return _found(facts, said, Why.NAMED_BY_ID, [named])


def _meant(facts: PurchaseFacts, said: Said) -> PaymentLink:
    """The payment behind "I paid" or "money was debited"."""
    # Nobody can report a payment that did not exist when the message was sent.
    latest = min(said.sent_at, facts.as_of)
    before = [payment for payment in facts.payments if payment.created_at <= latest]
    if said.payment_id is not None:
        return _named(facts, said, before)
    if said.kind is ClaimKind.PAID_ANOTHER_WAY:
        # Cash of the same amount would otherwise look like the payment that is still open.
        return PaymentLink(said, Fits.NONE, Why.WAY_NOT_VISIBLE_TO_US)
    if _unchecked_order_fits(facts, said):
        return PaymentLink(said, Fits.NONE, Why.AN_ORDER_IS_NOT_CHECKED)
    if not before:
        return PaymentLink(said, Fits.NONE, Why.NO_PAYMENT_BEFORE_THE_MESSAGE)
    fitting = [payment for payment in before if _details_fit(said, payment)]
    if not fitting:
        return PaymentLink(said, Fits.NONE, Why.DETAILS_FIT_NOTHING)
    details = said.amount_minor is not None or said.method is not None
    why = Why.DETAILS_FIT if details else Why.NO_OTHER_IS_POSSIBLE
    holding = [payment for payment in fitting if _can_hold_money(payment)]
    other_way = [
        payment
        for payment in before
        if _amount_fits(said, payment) and payment not in fitting and _can_hold_money(payment)
    ]
    if not holding:
        # The way of paying alone is too weak to choose a failure over a payment with money.
        return _found(facts, said, why, [*fitting, *other_way])
    # "It failed and the money is gone" is usually said about the last try. A failure steps back
    # only behind a payment that came after it.
    newest = max(payment.created_at for payment in holding)
    later_failures = [
        payment for payment in fitting if payment not in holding and payment.created_at >= newest
    ]
    doubts = [Doubt.ONLY_THE_WAY_DECIDES] if other_way else []
    if len(fitting) > len(holding) + len(later_failures):
        doubts.append(Doubt.A_FAILED_PAYMENT_FITS_TOO)
    return _found(facts, said, why, [*holding, *later_failures], *doubts)


def _kept_by(facts: PurchaseFacts, said: Said, until: datetime | None) -> PaymentLink:
    """The try that came after a promise, and before the next promise if there is one."""
    after = [
        payment
        for payment in facts.payments
        if said.sent_at < payment.created_at <= facts.as_of
        and (until is None or payment.created_at < until)
    ]
    if said.payment_id is not None:
        return _named(facts, said, after)
    if _unchecked_order_fits(facts, said):
        return PaymentLink(said, Fits.NONE, Why.AN_ORDER_IS_NOT_CHECKED)
    # How a customer plans to pay binds nobody, so the way says nothing here. An amount does.
    fitting = [payment for payment in after if _amount_fits(said, payment)]
    if not fitting:
        return PaymentLink(
            said, Fits.NONE, Why.DETAILS_FIT_NOTHING if after else Why.NO_TRY_AFTER_THE_PROMISE
        )
    # Neither a failed try nor money that went back keeps a promise.
    keeping = [
        payment
        for payment in fitting
        if _can_hold_money(payment) and payment.status is not PaymentStatus.REFUNDED
    ]
    failed_too = any(not _can_hold_money(payment) for payment in fitting)
    doubts = [Doubt.A_FAILED_PAYMENT_FITS_TOO] if keeping and failed_too else []
    return _found(facts, said, Why.MADE_AFTER_THE_PROMISE, keeping or fitting, *doubts)


def link_payments(facts: PurchaseFacts, said: Iterable[Said]) -> tuple[PaymentLink, ...]:
    """One answer for each thing that was said, in the same order."""
    all_said = tuple(said)
    # Also promises that are stored and were not handed over: a caller may ask about one message.
    promises = sorted(
        item.sent_at
        for item in (*all_said, *map(said_in, facts.statements))
        if item.kind is ClaimKind.PROMISE_TO_PAY
    )
    found = []
    for item in all_said:
        if item.kind in PAID_KINDS:
            found.append(_meant(facts, item))
        elif item.kind is ClaimKind.PROMISE_TO_PAY:
            until = next((moment for moment in promises if moment > item.sent_at), None)
            found.append(_kept_by(facts, item, until))
        else:
            found.append(PaymentLink(item, Fits.NONE, Why.ABOUT_NO_PAYMENT))
    return tuple(found)


def _overtaken_by(
    facts: PurchaseFacts, approval: ApprovalRecord, incident: IncidentRecord
) -> OutageLink | None:
    if not approval.waiting or approval.expires_at <= facts.as_of or not incident.active:
        return None
    # Times that cannot be true prove no order of events.
    if not (approval.requested_at < incident.first_seen_at <= incident.last_seen_at <= facts.as_of):
        return None
    # What the approved step is about: the payment that opened the case and whatever is open.
    unpaid = [
        item
        for item in facts.payments
        if item.status not in {PaymentStatus.CAPTURED, PaymentStatus.REFUNDED}
    ]
    about = [item for item in unpaid if item.opened_case or not item.settled]
    covered = _in_time(item for item in about or unpaid if _concerns(incident, item))
    if not covered:
        return None
    doubts = [Doubt.EXACT_ORDER_IN_TIME_NOT_STORED]
    if incident.source not in {None, "provider_events"}:
        doubts.append(Doubt.OUTAGE_NOT_FROM_PROVIDER)
    if incident.scope == "bank":
        doubts.append(Doubt.BANK_OF_THE_PAYMENT_NOT_KNOWN)
    return OutageLink(approval, incident, covered, tuple(doubts))


def link_outages(facts: PurchaseFacts) -> tuple[OutageLink, ...]:
    """Every approval with every outage that came after it. Several outages can all be true."""
    return tuple(
        link
        for approval in facts.approvals
        for incident in facts.incidents
        if (link := _overtaken_by(facts, approval, incident)) is not None
    )
