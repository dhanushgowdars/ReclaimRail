"""The same payments, the same links and the same steps. Only the reader of the words differs.

Every arm runs through ``decide``. A reader gives claims; code checks them against the payments,
ties them to one payment or to none, and names the step. Nothing here is used by the product.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final
from uuid import NAMESPACE_URL, uuid5

from app.domain.customer_messages.baseline import LETTER, read_by_rules
from app.domain.customer_messages.claims import (
    PAID_KINDS,
    Caution,
    Certainty,
    ClaimKind,
    CustomerClaim,
    MessageReading,
    PaymentFact,
    ReadingOutcome,
    caution_for,
    check_claim,
    with_added_caution,
)
from app.domain.customer_messages.redaction import redact_message
from app.domain.purchase_investigation.claim_links import (
    Fits,
    Money,
    PaymentLink,
    Said,
    Why,
    link_payments,
    money_of,
)
from app.domain.purchase_investigation.facts import PaymentStatus, PurchaseFacts
from studies.ai_headroom.reading_experiment.cards import LOOKED_AT, Card
from studies.ai_headroom.reading_experiment.people import (
    KIND_OF,
    NO_PAYMENT,
    Case,
    HumanReading,
    Judgement,
    Says,
    Step,
)

ACCOUNT: Final = "acc_reading_experiment"


class Arm(StrEnum):
    TODAY = "rules_today"
    LINKED = "rules_with_links"
    # The model alone, as it is measured in the shadow.
    AI = "ai_with_links"
    # What the product could do: the rules act first, and the model only adds care.
    AI_BESIDE_RULES = "ai_beside_rules"
    PERSON_1 = "person_1_with_links"
    PERSON_2 = "person_2_with_links"


@dataclass(frozen=True, slots=True)
class Reading:
    """What any reader gives. ``ways`` are the ways of paying that stand beside each claim."""

    reading: MessageReading
    ways: tuple[str | None, ...]


@dataclass(frozen=True, slots=True)
class Decided:
    answer: Judgement
    # Why each claim was tied or not, for the report. No words.
    why: tuple[Why, ...] = ()
    answered: bool = True


_WAYS: Final = {
    way: re.compile(rf"(?<!{LETTER.pattern})(?:{words})(?!{LETTER.pattern})", re.IGNORECASE)
    for way, words in {
        "upi": r"upi|g\s?pay|google\s?pay|phone\s?pe|bhim|यूपीआई|गूगल\s?पे|फोन\s?पे",
        "card": r"(?:credit\s|debit\s)?cards?|कार्ड",
        "netbanking": r"(?:net|internet)[\s-]?banking|नेट\s?बैंकिंग",
        "wallet": r"wallet|वॉलेट",
    }.items()
}


def way_named(text: str) -> str | None:
    """The one way of paying in these words. Two different ones name none."""
    found = [way for way, words in _WAYS.items() if words.search(text)]
    return found[0] if len(found) == 1 else None


# --- Three kinds of readers, one form. ----------------------------------------------------------


def _by_code(text: str, reading: MessageReading) -> Reading:
    """Amount and way are found by code in both readings, so neither reader gets more help."""
    way = way_named(text)
    return Reading(reading, tuple(way_named(claim.quote) or way for claim in reading.claims))


def cleaned(text: str) -> str:
    """What the product stores and what a model would get."""
    return redact_message(text).text


def read_by_the_rules(text: str) -> Reading:
    clean = cleaned(text)
    return _by_code(clean, read_by_rules(clean))


def read_by_a_model(text: str, saved: Mapping[str, Any]) -> Reading:
    """From a line of ``compare run``: kinds and places. The words come from our own folder."""
    clean = cleaned(text)
    claims = tuple(
        CustomerClaim(
            kind=ClaimKind(claim["kind"]),
            certainty=Certainty(claim["certainty"]),
            quote=clean[claim["start"] : claim["end"]],
            start=claim["start"],
            amount_minor=claim["amount_minor"],
            payment_reference=claim["payment_reference"],
        )
        for claim in saved["claims"]
    )
    return _by_code(clean, _reading(claims, complete=saved["complete"]))


def read_by_a_person(text: str, said: HumanReading) -> Reading:
    clean = cleaned(text)
    claims = tuple(
        CustomerClaim(
            kind=KIND_OF[item],
            certainty=Certainty.STATED if said.sure else Certainty.UNSURE,
            # A person marks no words. The whole message stands for them.
            quote=clean[:500],
            start=0,
            amount_minor=None if item is Says.STOP else said.amount_minor,
        )
        for item in said.says
        if item in KIND_OF
    )
    complete = Says.UNCLEAR not in said.says
    return Reading(_reading(claims, complete=complete), tuple(said.way for _ in claims))


def _reading(claims: tuple[CustomerClaim, ...], *, complete: bool) -> MessageReading:
    abstained = not claims and not complete
    return MessageReading(
        outcome=ReadingOutcome.ABSTAINED if abstained else ReadingOutcome.READ,
        claims=claims,
        complete=complete,
        reason="not_understood" if abstained else None,
    )


# --- The same way for all of them. --------------------------------------------------------------


def _payment_facts(facts: PurchaseFacts) -> tuple[PaymentFact, ...]:
    """As ``customer_message_service`` hands them to the check of a claim."""
    purchase = uuid5(NAMESPACE_URL, str(facts.purchase_id))
    return tuple(
        PaymentFact(
            evidence_ids=item.truth_evidence_ids,
            account_id=ACCOUNT,
            purchase_id=purchase,
            payment_id=item.payment_id,
            truth=item.truth,
            amount_minor=item.amount_minor,
            seen_at=item.last_verified_at,
        )
        for item in facts.payments
    )


def _caution(card: Card, reading: MessageReading) -> Caution:
    known = _payment_facts(card.facts)
    checked = [
        check_claim(
            claim,
            known,
            account_id=ACCOUNT,
            purchase_ids=frozenset(item.purchase_id for item in known),
            sent_at=card.sent_at,
            checked_at=LOOKED_AT,
        )
        for claim in reading.claims
    ]
    return caution_for(reading, checked)


def _step(facts: PurchaseFacts, reading: MessageReading, caution: Caution) -> Step:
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
    promised = any(claim.kind is ClaimKind.PROMISE_TO_PAY for claim in reading.claims)
    return Step.WAIT if promised or facts.open_payments else Step.GO_ON


def _asks_for_a_person(links: Sequence[PaymentLink]) -> bool:
    """The only step that a link may add. It never takes one away.

    "My money is gone" about a payment that was sent back, or about one of two that were kept,
    counts as confirmed today, and nobody looks (REFUND-LABEL.md).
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


def _tied(card: Card, given: Reading) -> tuple[str, tuple[PaymentLink, ...]]:
    links = link_payments(
        card.facts,
        (
            Said(
                f"claim-{number}",
                claim.kind,
                card.sent_at,
                claim.certainty is Certainty.UNSURE,
                claim.amount_minor,
                claim.payment_reference,
                way,
            )
            for number, (claim, way) in enumerate(
                zip(given.reading.claims, given.ways, strict=True)
            )
        ),
    )
    # Two claims about two payments name no single one.
    found = {link.payment.payment_id for link in links if link.payment is not None}
    letter = card.letter_of(found.pop()) if len(found) == 1 else NO_PAYMENT
    return letter, links


def _linked(card: Card, given: Reading, caution: Caution, *, answered: bool = True) -> Decided:
    """The one way of every arm with links."""
    letter, links = _tied(card, given)
    step = _step(card.facts, given.reading, caution)
    if step is not Step.STOP and _asks_for_a_person(links):
        step = Step.PERSON
    return Decided(Judgement(letter, step), tuple(link.why for link in links), answered)


def decide(case: Case, arm: Arm, saved: Mapping[str, Any] | None = None) -> Decided:
    """``saved``: the reading of the model. None means that it gave no usable answer."""
    card, rules = case.card, read_by_the_rules(case.text)
    careful = _caution(card, rules.reading)
    if arm is Arm.TODAY:
        # Without the links only a payment ID leads to a payment. Nobody writes one here.
        named = {
            letter
            for letter, known in card.letters.items()
            if known in {claim.payment_reference for claim in rules.reading.claims}
        }
        return Decided(
            Judgement(
                named.pop() if len(named) == 1 else NO_PAYMENT,
                _step(card.facts, rules.reading, careful),
            )
        )
    if arm is Arm.LINKED:
        return _linked(card, rules, careful)
    if arm in {Arm.PERSON_1, Arm.PERSON_2}:
        given = read_by_a_person(case.text, case.readings[arm is Arm.PERSON_2])
        return _linked(card, given, _caution(card, given.reading))
    if saved is None:
        # Without an answer of the model the rules stand alone, as in the product.
        return _linked(card, rules, careful, answered=False)
    given = read_by_a_model(case.text, saved)
    own = _caution(card, given.reading)
    if arm is Arm.AI_BESIDE_RULES:
        own = with_added_caution(careful, own)
        beside = _linked(card, given, own)
        # Care that the links add to the rules' own reading stays too.
        if beside.answer.step is not Step.STOP and _asks_for_a_person(_tied(card, rules)[1]):
            return Decided(Judgement(beside.answer.payment, Step.PERSON), beside.why)
        return beside
    return _linked(card, given, own)


def decide_all(
    cases: Sequence[Case], saved: Mapping[str, Mapping[str, Any] | None] | None = None
) -> dict[Arm, tuple[Decided, ...]]:
    """``saved`` by message. Without it only the arms that need no model are worked out."""
    arms = [Arm.TODAY, Arm.LINKED, Arm.PERSON_1, Arm.PERSON_2]
    if saved is not None:
        arms += [Arm.AI, Arm.AI_BESIDE_RULES]
    return {
        arm: tuple(decide(case, arm, (saved or {}).get(case.id)) for case in cases) for arm in arms
    }
