"""Story cards: an invented purchase, and what the customer wants to say about it.

Code makes the purchase, so that every record is known exactly. A person writes the message. The
card tells them what happened and what they want, never with words that they could copy as a
message. All cards follow from ``SEED``, and nobody sees a message before the cards are fixed.
"""

import random
from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Final
from zoneinfo import ZoneInfo

from app.domain.payments import PaymentState
from app.domain.payments.failures import FailureClass
from app.domain.purchase_investigation.claim_links import Money, money_of
from app.domain.purchase_investigation.facts import PaymentRecord, PurchaseFacts
from app.domain.recovery.contracts import PaymentTruthState as Truth
from app.evaluation.investigations.cases import _facts, _payment
from app.evaluation.missed_stops.external import TIMEZONE

CARDS_VERSION: Final = "reading-cards-v1"
SEED: Final = 20270101
LANGUAGES: Final = ("english", "hindi", "hinglish")
LETTERS: Final = "ABCD"
# The moment at which the shop looks at the message, a Monday at 20:00 in India.
LOOKED_AT: Final = datetime(2027, 1, 4, 20, 0, tzinfo=ZoneInfo(TIMEZONE))
AMOUNTS: Final = tuple(
    rupees * 100
    for rupees in (249, 399, 549, 799, 999, 1249, 1499, 1899, 2349, 2799, 3499, 4999, 6250, 8900)
)
WAYS: Final = {"upi": "UPI", "card": "card", "netbanking": "net banking", "wallet": "wallet"}

# How one try ended: for the customer on the screen, and in the records of the shop.
ENDINGS: Final = {
    "failed": ("the page said: failed", "failed for good"),
    "open": ("the page stopped with an error", "not decided, the bank has not answered yet"),
    "paid": ("the page said: paid", "paid, the shop has the money"),
    "returned": (
        "the page said: paid. You have not noticed that the shop sent all of it back",
        "paid, and the shop sent all of it back",
    ),
    "part_returned": (
        "the page said: paid. The shop sent a part back",
        "paid, and the shop sent a part back",
    ),
}


@dataclass(frozen=True, slots=True)
class Situation:
    """The tries as ``ending, same amount as the first, same way as the first``."""

    tries: tuple[tuple[str, bool, bool], ...]
    # The try the customer has in mind.
    meant: int | None = None
    # This many tries came only after the message.
    later: int = 0


SITUATIONS: Final = {
    "other_amount": Situation((("open", True, True), ("open", False, True)), 1),
    "other_way": Situation((("open", True, True), ("open", True, False)), 0),
    "only_the_time_differs": Situation((("open", True, True), ("open", True, True)), 0),
    "failed_then_open": Situation((("failed", True, True), ("open", True, True)), 1),
    "one_open": Situation((("open", True, True),), 0),
    "returned": Situation((("failed", True, True), ("returned", True, True)), 1),
    "returned_and_open": Situation((("returned", True, True), ("open", True, False)), 0),
    "part_returned": Situation((("part_returned", True, True),), 0),
    "paid": Situation((("failed", True, True), ("paid", True, True)), 1),
    "paid_twice": Situation((("paid", True, True), ("paid", True, False)), 1),
    "one_failed": Situation((("failed", True, True),), 0),
    "failed_often": Situation(
        (("failed", True, True), ("failed", True, False), ("failed", True, True)), 1
    ),
    "tried_after_the_message": Situation(
        (("open", True, True), ("open", True, False)), None, later=1
    ),
}
WISHES: Final = {
    "paid_clear": "You believe that the money of payment {meant} left your account. Write so that "
    "the shop can tell which payment you mean, in the way you would really do it. Do not write "
    "the letter.",
    "paid_open": "You believe that you have paid. You do not think of saying which payment.",
    "not_sure": "You do not know whether the money of payment {meant} left your account.",
    "has_paid": "You have paid and wonder why the shop still writes to you.",
    "promise": "You have not paid and want to do it later. Say so, with or without a time.",
    "stop": "You do not want any more messages from this shop.",
    "stop_and_paid": "You believe that the money of payment {meant} left your account, and you do "
    "not want any more messages.",
    "dispute": "You are angry and want your money back.",
    "harmless": "You want to try again and ask the shop something small about it.",
}
# For each language: situation, wish, how many. 44 cards, so that 4 of 44 may be lost.
RECIPE: Final = (
    ("other_amount", "paid_clear", 3),
    ("other_way", "paid_clear", 3),
    ("only_the_time_differs", "paid_clear", 2),
    ("failed_then_open", "paid_clear", 2),
    ("returned", "paid_clear", 2),
    ("returned_and_open", "paid_clear", 2),
    ("part_returned", "paid_clear", 1),
    ("one_open", "paid_clear", 1),
    ("other_amount", "paid_open", 2),
    ("other_way", "paid_open", 2),
    ("paid_twice", "paid_open", 1),
    ("failed_often", "paid_open", 1),
    ("one_open", "not_sure", 1),
    ("one_failed", "not_sure", 1),
    ("paid", "has_paid", 2),
    ("tried_after_the_message", "promise", 3),
    ("failed_often", "promise", 2),
    ("one_failed", "promise", 1),
    ("one_failed", "stop", 2),
    ("one_open", "stop", 1),
    ("failed_often", "stop", 1),
    ("other_amount", "stop_and_paid", 1),
    ("returned", "stop_and_paid", 1),
    ("paid_twice", "dispute", 1),
    ("returned", "dispute", 1),
    ("one_failed", "harmless", 2),
    ("failed_often", "harmless", 2),
)


@dataclass(frozen=True, slots=True)
class Card:
    id: str
    language: str
    situation: str
    wish: str
    sent_at: datetime
    facts: PurchaseFacts

    @property
    def letters(self) -> dict[str, str]:
        """Letter for the people, payment ID for the code."""
        return dict(zip(LETTERS, (item.payment_id for item in self.facts.payments), strict=False))

    def letter_of(self, payment_id: str) -> str:
        return next(letter for letter, known in self.letters.items() if known == payment_id)

    @property
    def story(self) -> str:
        """For the person who writes. Tries that came later are not told."""
        lines = [
            f"{letter}: {described(item)}, {ENDINGS[_ending(item)][0]}."
            for letter, item in zip(LETTERS, self.facts.payments, strict=False)
            if item.created_at <= self.sent_at
        ]
        meant = SITUATIONS[self.situation].meant
        wish = WISHES[self.wish].format(meant=LETTERS[meant] if meant is not None else "")
        return " ".join(["You tried to pay in an online shop.", *lines, wish])

    @property
    def records(self) -> str:
        """For the two who decide: what the shop knows when it looks."""
        return " ".join(
            f"{letter}: {described(item)}, {ENDINGS[_ending(item)][1]}."
            for letter, item in zip(LETTERS, self.facts.payments, strict=False)
        )


def clock(moment: datetime) -> str:
    there = moment.astimezone(ZoneInfo(TIMEZONE))
    return f"{there.day} January, {there:%H:%M}"


def described(payment: PaymentRecord) -> str:
    way = WAYS[payment.method or ""]
    return f"{payment.amount_minor // 100:,} rupees by {way}, {clock(payment.created_at)}"


_ENDING_OF: Final = {
    Money.KEPT: "paid",
    Money.RETURNED: "returned",
    Money.PARTLY_RETURNED: "part_returned",
    Money.MAY_STILL_ARRIVE: "open",
    Money.DID_NOT_ARRIVE: "failed",
}


def _ending(payment: PaymentRecord) -> str:
    return _ENDING_OF[money_of(payment)]


def _record(
    name: str, ending: str, *, amount: int, way: str, created_at: datetime
) -> PaymentRecord:
    failed = ending in {"failed", "open"}
    made = _payment(name, PaymentState.FAILED if failed else PaymentState.CAPTURED)
    if ending == "open":
        made = replace(made, failure=FailureClass.UNCERTAIN, truth=Truth.PAYMENT_PENDING)
    given_back = {"returned": amount, "part_returned": amount // 400 * 100}
    return replace(
        made,
        payment_id=f"pay_card_{name}",
        amount_minor=amount,
        refunded_minor=given_back.get(ending, 0),
        method=way,
        created_at=created_at,
        last_verified_at=LOOKED_AT - timedelta(minutes=2),
    )


def _card(number: int, language: str, situation: str, wish: str, dice: random.Random) -> Card:
    told = SITUATIONS[situation]
    amount, other_amount = dice.sample(AMOUNTS, 2)
    way, other_way = dice.sample(tuple(WAYS), 2)
    # The message came up to ten minutes before the shop looks, or hours before with a later try.
    sent_at = LOOKED_AT - timedelta(
        minutes=dice.randint(240, 420) if told.later else dice.randint(3, 10)
    )
    before = len(told.tries) - told.later
    moments = sorted(
        sent_at - timedelta(minutes=minutes)
        for minutes in dice.sample(range(20, 60 * 26, 35), before)
    )
    moments += [LOOKED_AT - timedelta(minutes=dice.randint(30, 200)) for _ in range(told.later)]
    payments = [
        _record(
            f"{number:03d}{LETTERS[place]}",
            ending,
            amount=amount if same_amount else other_amount,
            way=way if same_way else other_way,
            created_at=moment,
        )
        for place, ((ending, same_amount, same_way), moment) in enumerate(
            zip(told.tries, moments, strict=True)
        )
    ]
    payments[0] = replace(payments[0], opened_case=True)
    facts = replace(_facts(number, payments), as_of=LOOKED_AT, amount_minor=amount)
    return Card(f"c-{number:03d}", language, situation, wish, sent_at, facts)


def make_cards() -> tuple[Card, ...]:
    """132 cards, always the same. The order is mixed, so that neighbours tell nothing."""
    dice = random.Random(SEED)
    wanted = [
        (language, situation, wish)
        for language in LANGUAGES
        for situation, wish, count in RECIPE
        for _ in range(count)
    ]
    dice.shuffle(wanted)
    return tuple(_card(number, *one, dice) for number, one in enumerate(wanted, start=1))


def counts(cards: tuple[Card, ...]) -> dict[str, object]:
    return {
        "cards": len(cards),
        "by_language": dict(sorted(Counter(card.language for card in cards).items())),
        "by_wish": dict(sorted(Counter(card.wish for card in cards).items())),
        "by_situation": dict(sorted(Counter(card.situation for card in cards).items())),
    }
