"""Compares the money of the raw events with what is stored about one purchase.

Three answers: the money matches, there is a difference, or it cannot be checked. What cannot be
checked is never called right, and a difference is never corrected here.
"""

import hashlib
import json
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from operator import itemgetter
from typing import Any, Final
from uuid import UUID

from app.reconciliation.events import LinkWord, PaymentWord, Unreadable, Word
from app.reconciliation.money import Doubt, Returned, returned_money
from app.reconciliation.records import Facts, Row

# The workers bring one result after the other. Before this time has passed, a difference may only
# be work that is not done yet.
TIME_TO_SETTLE: Final = timedelta(minutes=15)
MONEY_CAME: Final = ("captured", "refunded")
CASE_IS_OVER: Final = ("recovered", "exhausted", "cancelled")
LINK_IS_OVER: Final = ("cancelled", "expired")


class Verdict(StrEnum):
    MATCHES = "matches"
    DIFFERENCE = "difference"
    CANNOT_BE_CHECKED = "cannot_be_checked"


class Difference(StrEnum):
    """What is wrong. The raw events and the stored result cannot both be true."""

    PAYMENT_NOT_COUNTED = "payment_not_counted"
    PAYMENT_WITHOUT_SUCCESS = "payment_without_success"
    PAYMENT_AMOUNT = "payment_amount_differs"
    PAYMENT_IN_ANOTHER_PURCHASE = "payment_in_another_purchase"
    RETURNED_AMOUNT = "returned_amount_differs"
    STARTED_AMOUNT = "started_refund_amount_differs"
    UNCLEAR_AMOUNT = "unclear_refund_amount_differs"
    PURCHASE_NOT_PAID = "purchase_paid_without_payment"
    PURCHASE_IS_PAID = "purchase_unpaid_with_payment"
    DOUBLE_PAYMENT_NOT_MARKED = "double_payment_not_marked"
    NO_DOUBLE_PAYMENT = "double_payment_marked_without_second_payment"
    CREDIT_WITHOUT_PAYMENT = "credit_without_payment"
    CREDIT_NOT_THROUGH_US = "credit_for_payment_not_through_us"
    CREDIT_AMOUNT = "credit_amount_differs"
    CREDIT_REVERSED = "credit_returned_amount_differs"
    CREDITED_TWICE = "payment_credited_twice"
    CREDIT_MISSING = "credit_missing"
    CREDIT_BASIS = "credit_basis_differs"
    PREVENTED_WITHOUT_PAYMENT = "prevented_without_other_payment"
    PREVENTED_AMOUNT = "prevented_amount_differs"
    RESULT_TO_SHOP = "result_to_shop_differs"


class Unknown(StrEnum):
    """Why the raw events are not enough. Beside these the doubts about refunds are used."""

    NO_EVENTS = "no_events_of_this_purchase"
    PAYMENT_NOT_IN_EVENTS = "payment_not_in_events"
    LINK_PAYMENT_NOT_IN_EVENTS = "link_payment_not_in_events"
    ROUTE_NOT_IN_EVENTS = "way_of_payment_not_in_events"
    EVENTS_DISAGREE = "events_disagree_about_the_payment"
    EVENT_UNREADABLE = "event_unreadable"
    EVENT_REJECTED = "event_was_rejected"
    STILL_WORKING = "work_not_finished"
    JOIN_PENDING = "orders_are_being_joined"
    CHECK_FAILED = "check_failed"
    RESULT_IS_OLDER = "newer_events_than_the_result_to_the_shop"


Code = Difference | Unknown | Doubt


@dataclass(frozen=True, slots=True)
class Finding:
    verdict: Verdict
    code: Code
    # What it is about: "payment pay_1", "credit <id>".
    about: str
    calculated: str
    stored: str
    # The names of the raw events that show it.
    events: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PaymentMoney:
    """What the raw events say about one payment."""

    payment_id: str
    order_id: str | None
    amount_minor: int
    paid: bool
    returned_minor: int
    returned_at_most_minor: int
    through_us: bool
    events: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PurchaseCheck:
    purchase_id: UUID
    reference: str
    account_id: str | None
    currency: str
    verdict: Verdict
    findings: tuple[Finding, ...]
    # Calculated from the raw events alone, in the smallest unit of the currency.
    paid_minor: int
    returned_minor: int
    credited_minor: int
    # Payments that succeeded and are not back with the customer. Two are a possible double payment.
    kept_payments: int
    payments: tuple[PaymentMoney, ...]
    # The hash of the raw events that were read. The same events always give the same one.
    evidence_sha256: str

    @property
    def differences(self) -> tuple[Finding, ...]:
        return tuple(item for item in self.findings if item.verdict is Verdict.DIFFERENCE)


@dataclass(frozen=True, slots=True)
class _Route:
    """How a payment came through us."""

    action_id: UUID
    # As the shop is told: "paid_on_link", "reported_by_address" or "paid_while_address_open".
    basis: str


@dataclass(slots=True)
class _Payment:
    id: str
    words: list[PaymentWord]
    order_id: str | None
    amount: int
    currency: str
    returned: Returned
    problems: set[Unknown] = field(default_factory=set)
    routes: list[_Route] = field(default_factory=list)
    # It was perhaps made on a link of ours whose order nobody told us.
    maybe_link: bool = False
    # Then its order stands as a purchase of its own.
    is_elsewhere: bool = False

    @property
    def came(self) -> bool:
        return any(word.money_came for word in self.words)

    @property
    def succeeded(self) -> bool:
        """The product also counts a payment that is only authorised as a success."""
        return self.came or any(word.status == "authorized" for word in self.words)

    @property
    def is_back(self) -> bool:
        return self.returned.low >= self.amount

    @property
    def events(self) -> tuple[str, ...]:
        return tuple(word.event.name for word in self.words)


def _is_through(address: Row, payment: _Payment) -> str | None:
    """Whether a payment on the original order belongs to an address of ours, and why."""
    opened = address["opened_at"]
    started = min(word.started_at for word in payment.words)
    if (
        address["provider_order_id"] != payment.order_id
        or opened is None
        or started < opened.replace(microsecond=0)
        or (address["amount_minor"], address["currency"]) != (payment.amount, payment.currency)
    ):
        return None
    if address["reported_payment_id"] == payment.id:
        return "reported_by_address"
    end = min(address["expires_at"], address["ended_at"] or address["expires_at"])
    return "paid_while_address_open" if started <= end else None


class _Comparison:
    def __init__(self, facts: Facts, *, checked_at: datetime, time_to_settle: timedelta) -> None:
        self.stored, self.root_of = facts.stored, facts.root_of
        self.root, self.without_case = facts.stored.root, facts.without_case
        self.words = facts.words
        self.settled_before = checked_at - time_to_settle
        self.findings: list[Finding] = []
        # Payments of another purchase that are counted here. That is said once.
        self.of_others: set[str] = set()
        self.links: dict[str, list[LinkWord]] = defaultdict(list)
        self.payments = self._read_payments()
        self.find_routes()

    # --- What the raw events say. -----------------------------------------------------------

    def _read_payments(self) -> dict[str, _Payment]:
        by_number: dict[str, list[PaymentWord]] = defaultdict(list)
        unreadable: set[str] = set()
        for word in self.words:
            if isinstance(word, Unreadable):
                self.unknown(
                    Unknown.EVENT_UNREADABLE,
                    f"event {word.event.name}",
                    "it contradicts itself or lacks an amount, a number or a time",
                    events=(word.event.name,),
                )
                unreadable |= {word.payment_id} if word.payment_id else set()
            elif word.account_id not in (None, self.root["account_id"]) and (
                self.root["account_id"] is not None
            ):
                # An event of another shop says nothing about this purchase.
                continue
            elif isinstance(word, LinkWord):
                self.links[word.link_id].append(word)
            else:
                by_number[word.payment_id].append(word)
        found = {}
        for number, words in sorted(by_number.items()):
            words.sort(key=lambda word: (word.at, word.event.id))
            amounts = {(word.amount, word.currency) for word in words}
            orders = {word.order_id for word in words if word.order_id is not None}
            accounts = {word.account_id for word in words if word.account_id is not None}
            amount, currency = words[0].amount, words[0].currency
            payment = _Payment(
                id=number,
                words=words,
                order_id=next(iter(sorted(orders)), None),
                amount=amount,
                currency=currency,
                returned=returned_money(words, paid=amount, currency=currency),
            )
            if len(amounts) > 1 or len(orders) > 1 or len(accounts) > 1:
                payment.problems.add(Unknown.EVENTS_DISAGREE)
            if number in unreadable:
                payment.problems.add(Unknown.EVENT_UNREADABLE)
            home = self._home_of(payment)
            if home in (None, self.root["id"]):
                found[number] = payment
            elif (
                number in self._claimed()
                and home in self.without_case
                and self._may_be_on_link(payment)
            ):
                # Its order is a stranger, and we have a link whose order nobody told us. Perhaps it
                # is that one. Its amount and its refunds can be checked all the same.
                payment.maybe_link = payment.is_elsewhere = True
                found[number] = payment
            elif number in self._claimed():
                self.of_others.add(number)
                self.difference(
                    Difference.PAYMENT_IN_ANOTHER_PURCHASE,
                    f"payment {number}",
                    f"it belongs to purchase {home}",
                    "it is counted for this purchase",
                    payment.events,
                )
        return found

    def _claimed(self) -> set[str]:
        """Every payment that something stored about this purchase speaks of as its own."""
        mine = self.stored.purchase_ids
        named = [row for row in self.stored.attempts.values() if row["purchase_id"] in mine]
        claimed = {row["provider_payment_id"] for row in named} | {
            number
            for row in self.stored.purchases
            for number in (row["paid_provider_payment_id"], row["possible_double_payment_id"])
            if number is not None
        }
        claimed |= {row["provider_payment_id"] for row in self.stored.credits}
        if self.stored.result is not None and self.stored.result["message"].get("payment_id"):
            claimed.add(str(self.stored.result["message"]["payment_id"]))
        return claimed

    def _home_of(self, payment: _Payment) -> UUID | None:
        """The purchase to which its order belongs. Without an order the payment is its own."""
        if payment.order_id is not None and payment.order_id in self.root_of:
            return self.root_of[payment.order_id]
        return self.root_of.get(payment.id)

    def _may_be_on_link(self, payment: _Payment) -> bool:
        """Whether a link of ours has an unknown order and this is no order of the shop's own."""
        first_tries = {row["payment_attempt_id"] for row in self.stored.cases.values()}
        original = {
            row["provider_order_id"]
            for row in self.stored.attempts.values()
            if row["id"] in first_tries
        } | {row["provider_order_id"] for row in self.stored.addresses}
        return payment.order_id not in original and any(
            action["provider_action_id"] is not None and action["provider_order_id"] is None
            for action in self.stored.actions.values()
        )

    def find_routes(self) -> None:
        cases, actions = self.stored.cases, self.stored.actions
        for payment in self.payments.values():
            for action in actions.values():
                link_id = action["provider_action_id"]
                by_order = payment.order_id is not None and (
                    action["provider_order_id"] == payment.order_id
                )
                by_link = link_id is not None and any(
                    word.status == "paid" and payment.id in word.payment_ids
                    for word in self.links.get(link_id, ())
                )
                case = cases[action["recovery_case_id"]]
                by_note = any(word.action_id == action["id"] for word in payment.words) and (
                    (case["amount_minor"], case["currency"]) == (payment.amount, payment.currency)
                )
                if by_order or by_link or by_note:
                    payment.routes.append(_Route(action["id"], "paid_on_link"))
            if not payment.routes:
                payment.maybe_link = self._may_be_on_link(payment)
            for address in self.stored.addresses:
                basis = _is_through(address, payment)
                if basis is not None:
                    payment.routes.append(_Route(address["recovery_action_id"], basis))

    @property
    def successes(self) -> list[_Payment]:
        return [payment for payment in self.payments.values() if payment.succeeded]

    @property
    def kept(self) -> list[_Payment]:
        """What the events cannot decide about a refund is not back."""
        return [payment for payment in self.successes if not payment.is_back]

    # --- What is found. ---------------------------------------------------------------------

    def difference(
        self,
        code: Difference,
        about: str,
        calculated: str,
        stored: str,
        events: Iterable[str] = (),
    ) -> None:
        self.findings.append(
            Finding(Verdict.DIFFERENCE, code, about, calculated, stored, tuple(events))
        )

    def unknown(
        self,
        code: Unknown | Doubt,
        about: str,
        calculated: str,
        stored: str = "",
        events: Iterable[str] = (),
    ) -> None:
        self.findings.append(
            Finding(Verdict.CANNOT_BE_CHECKED, code, about, calculated, stored, tuple(events))
        )

    def _no_event(self, payment_id: str, stored: str) -> None:
        self.unknown(
            Unknown.PAYMENT_NOT_IN_EVENTS,
            f"payment {payment_id}",
            "no stored event of this shop names it",
            stored,
        )

    # --- Payments. --------------------------------------------------------------------------

    def check_payments(self) -> None:
        for payment in self.payments.values():
            self._check_payment(payment)
        mine = self.stored.purchase_ids
        for number, row in sorted(self.stored.attempts.items()):
            if (
                number not in self.payments
                and row["purchase_id"] in mine
                and not self._found(number)
            ):
                self._no_event(number, f"it is stored as {row['current_state']}")

    def _found(self, number: str) -> bool:
        """It has events, but they belong to another purchase. That is said already."""
        return number in self.of_others

    def check_claims(self) -> None:
        """The last guard: no payment that is claimed may stay without an event or a word here."""
        for number in sorted(self._claimed() - self.payments.keys() - self.of_others):
            if not any(number in item.about for item in self.findings):
                self._no_event(number, "something stored speaks of it")

    def _check_payment(self, payment: _Payment) -> None:
        about, row = f"payment {payment.id}", self.stored.attempts.get(payment.id)
        for problem in sorted(payment.problems):
            self.unknown(
                problem, about, "its events do not agree with each other", "", payment.events
            )
        if payment.problems:
            return
        if row is None or (payment.came and row["current_state"] not in MONEY_CAME):
            said = "nothing" if row is None else f"it is stored as {row['current_state']}"
            # A failed payment that is not stored changes no money.
            telling = [word for word in payment.words if word.money_came] or payment.words
            if all(word.event.status == "failed" for word in telling):
                self.unknown(
                    Unknown.EVENT_REJECTED,
                    about,
                    "its events could not be taken over when they came",
                    said,
                    payment.events,
                )
            elif payment.came:
                self.difference(
                    Difference.PAYMENT_NOT_COUNTED,
                    about,
                    f"{payment.amount} were paid",
                    said,
                    payment.events,
                )
            return
        if (row["amount_minor"], row["currency"]) != (payment.amount, payment.currency):
            self.difference(
                Difference.PAYMENT_AMOUNT,
                about,
                f"{payment.amount} {payment.currency}",
                f"{row['amount_minor']} {row['currency']}",
                payment.events,
            )
            return
        if not payment.came and row["current_state"] in MONEY_CAME:
            self.difference(
                Difference.PAYMENT_WITHOUT_SUCCESS,
                about,
                "no event says that it was paid",
                f"it is stored as {row['current_state']}",
                payment.events,
            )
        if row["purchase_id"] not in self.stored.purchase_ids and not payment.is_elsewhere:
            self.difference(
                Difference.PAYMENT_IN_ANOTHER_PURCHASE,
                about,
                f"it belongs to purchase {self.root['id']}",
                f"it is counted for purchase {row['purchase_id']}",
                payment.events,
            )
        self._check_returned(payment, row)

    def _check_returned(self, payment: _Payment, row: Row) -> None:
        about, money = f"payment {payment.id}", payment.returned
        returned, started = row["amount_refunded_minor"], row["refund_started_minor"]
        unclear = row["refund_unclear_minor"]
        before = len(self.findings)
        calculated = (
            f"{money.low} were returned"
            if money.low == money.high
            else f"between {money.low} and {money.high} were returned"
        )
        if not money.low <= returned <= money.high or (
            row["current_state"] == "refunded" and money.high < payment.amount
        ):
            self.difference(
                Difference.RETURNED_AMOUNT, about, calculated, f"{returned}", payment.events
            )
        elif (money.is_contradictory and not unclear) or (not money.doubts and unclear):
            self.difference(
                Difference.UNCLEAR_AMOUNT,
                about,
                f"{calculated}, and the events are {'not ' if money.doubts else ''}clear",
                f"{unclear} are stored as unclear",
                payment.events,
            )
        elif not money.doubts and started != money.started:
            self.difference(
                Difference.STARTED_AMOUNT,
                about,
                f"{money.started} are on their way back",
                f"{started}",
                payment.events,
            )
        if len(self.findings) == before:
            for doubt in money.doubts:
                self.unknown(
                    doubt, about, calculated, f"{returned}, unclear {unclear}", payment.events
                )

    # --- The purchase. ----------------------------------------------------------------------

    def check_purchase(self) -> None:
        root, about = self.root, f"purchase {self.root['provider_reference']}"
        paid_id, second_id = root["paid_provider_payment_id"], root["possible_double_payment_id"]
        clear = [payment for payment in self.successes if not payment.problems]
        if root["status"] == "paid":
            self._check_claim(paid_id, Difference.PURCHASE_NOT_PAID, f"{about} is paid")
        elif any(payment.came for payment in clear):
            self._purchase_is_paid(about, [payment for payment in clear if payment.came])
        kept = [payment for payment in clear if payment.returned.high < payment.amount]
        events = [name for payment in kept for name in payment.events]
        if root["possible_double_payment_at"] is not None:
            self._check_claim(
                second_id, Difference.NO_DOUBLE_PAYMENT, f"{about} was possibly paid twice"
            )
            if second_id is not None and second_id == paid_id:
                self.difference(
                    Difference.NO_DOUBLE_PAYMENT,
                    about,
                    "one payment",
                    "it is marked as two",
                    events,
                )
            named = self.payments.get(str(second_id))
            if len(kept) > 1 and named is not None and named.is_back:
                # That double payment is over. The mark says nothing about the one that is open.
                self.difference(
                    Difference.DOUBLE_PAYMENT_NOT_MARKED,
                    about,
                    f"{len(kept)} payments succeeded and were not returned",
                    f"the mark names payment {second_id}, which was returned",
                    events,
                )
        elif root["status"] == "paid" and len(kept) > 1:
            self.difference(
                Difference.DOUBLE_PAYMENT_NOT_MARKED,
                about,
                f"{len(kept)} payments succeeded and were not returned",
                "it is not marked as possibly paid twice",
                events,
            )

    def _purchase_is_paid(self, about: str, paid: Sequence[_Payment]) -> None:
        if all(word.event.status == "failed" for payment in paid for word in payment.words):
            return  # Rejected events. The payment itself says so already.
        self.difference(
            Difference.PURCHASE_IS_PAID,
            about,
            f"{len(paid)} payments succeeded",
            "unpaid",
            [name for payment in paid for name in payment.events],
        )

    def _check_claim(self, payment_id: str | None, code: Difference, claim: str) -> None:
        """A stored success needs an event that says so."""
        if payment_id is None:
            if not any(word.status == "paid" for words in self.links.values() for word in words):
                self.unknown(
                    Unknown.LINK_PAYMENT_NOT_IN_EVENTS, claim, "no event names the payment", claim
                )
            return
        payment = self.payments.get(payment_id)
        if payment is None:
            if payment_id not in self.stored.attempts and not self._found(payment_id):
                self._no_event(payment_id, claim)
        elif not payment.succeeded and not payment.problems:
            self.difference(
                code,
                f"payment {payment_id}",
                "no event says that it succeeded",
                claim,
                payment.events,
            )

    # --- Credits and the ledger. ------------------------------------------------------------

    def check_credits(self) -> None:
        credited: dict[str, list[Row]] = defaultdict(list)
        claims = [row for row in self.stored.outcomes if row["gross_recovered_minor"] > 0]
        for row in claims:
            payment_id = self._check_outcome(row)
            if payment_id is not None:
                credited[payment_id].append(row)
        for payment_id, rows in credited.items():
            if len(rows) > 1:
                self.difference(
                    Difference.CREDITED_TWICE,
                    f"payment {payment_id}",
                    "one payment gives one credit",
                    f"{len(rows)} entries in the ledger count it",
                )
        for row in self.stored.credits:
            self._check_credit(row)
        for row in self.stored.outcomes:
            if row["duplicate_collection_prevented_minor"] > 0:
                self._check_prevented(row)
        self._look_for_missing_credit({row["recovery_case_id"] for row in claims})

    def _payment_of(self, row: Row) -> str | None:
        """Which payment an entry of the ledger counts, as far as the entry or the purchase says."""
        if row["attribution"] == "original_order":
            number: str | None = row["provider_outcome_id"]
            return number
        for purchase in self.stored.purchases:
            if (
                purchase["paid_recovery_case_id"] == row["recovery_case_id"]
                and purchase["paid_provider_payment_id"] is not None
            ):
                return str(purchase["paid_provider_payment_id"])
        mine = [
            payment.id
            for payment in self.successes
            if any(route.action_id == row["recovery_action_id"] for route in payment.routes)
        ]
        return mine[0] if len(mine) == 1 else None

    def _check_outcome(self, row: Row) -> str | None:
        about, gross = f"ledger entry {row['id']}", row["gross_recovered_minor"]
        payment_id = self._payment_of(row)
        payment = self.payments.get(payment_id or "")
        if payment is None:
            self._check_link_without_payment(row, payment_id)
            return payment_id
        if row["attribution"] == "original_order" and not any(
            credit["recovery_action_id"] == row["recovery_action_id"]
            for credit in self.stored.credits
        ):
            self.difference(
                Difference.CREDIT_MISSING,
                about,
                "money on the original order is counted only with a credit",
                f"{gross} are counted as recovered, and there is no credit",
                payment.events,
            )
        if payment.problems:
            return payment_id
        if not payment.came:
            self.difference(
                Difference.CREDIT_WITHOUT_PAYMENT,
                about,
                f"no event says that payment {payment.id} was paid",
                f"{gross} are counted as recovered",
                payment.events,
            )
            return payment_id
        if not any(route.action_id == row["recovery_action_id"] for route in payment.routes):
            if payment.maybe_link:
                self.unknown(
                    Unknown.ROUTE_NOT_IN_EVENTS,
                    about,
                    f"no event says how payment {payment.id} was made",
                    "it is counted as made on our link",
                    payment.events,
                )
            else:
                self.difference(
                    Difference.CREDIT_NOT_THROUGH_US,
                    about,
                    f"payment {payment.id} was not made on our link or address",
                    f"{gross} are counted as recovered",
                    payment.events,
                )
        if (gross, row["currency"]) != (payment.amount, payment.currency):
            self.difference(
                Difference.CREDIT_AMOUNT,
                about,
                f"{payment.amount} {payment.currency} were paid",
                f"{gross} {row['currency']} are counted as recovered",
                payment.events,
            )
            return payment_id
        money, reversed_minor = payment.returned, row["reversed_minor"]
        too_little = money.is_contradictory and reversed_minor == money.low < money.high
        if not money.low <= reversed_minor <= money.high or too_little:
            self.difference(
                Difference.CREDIT_REVERSED,
                about,
                f"{money.low} were returned" + (", and more is unclear" if too_little else ""),
                f"{reversed_minor} are taken back from the recovered amount",
                payment.events,
            )
        return payment_id

    def _check_link_without_payment(self, row: Row, payment_id: str | None) -> None:
        """The product may know from a question to Razorpay that a link was paid. That answer is
        not stored as a raw event."""
        about, gross = f"ledger entry {row['id']}", row["gross_recovered_minor"]
        words = self.links.get(row["payment_link_id"] or "", [])
        names = [word.event.name for word in words]
        paid = [word for word in words if word.status == "paid"]
        if paid and {(word.amount_paid, word.currency) for word in paid} != {
            (gross, row["currency"])
        }:
            self.difference(
                Difference.CREDIT_AMOUNT,
                about,
                f"{paid[-1].amount_paid} {paid[-1].currency} were paid on the link",
                f"{gross} {row['currency']} are counted as recovered",
                names,
            )
        elif not paid and any(word.status in LINK_IS_OVER for word in words):
            self.difference(
                Difference.CREDIT_WITHOUT_PAYMENT,
                about,
                "the link ended without a payment",
                f"{gross} are counted as recovered",
                names,
            )
        elif payment_id is None or not self._found(payment_id):
            self.unknown(
                Unknown.LINK_PAYMENT_NOT_IN_EVENTS,
                about,
                "no stored event names the payment behind this credit",
                f"{gross} are counted as recovered",
                names,
            )

    def _check_credit(self, row: Row) -> None:
        about, number = f"credit {row['id']}", row["provider_payment_id"]
        payment = self.payments.get(number)
        stored = f"{row['amount_minor']} {row['currency']} as {row['basis']}"
        if payment is None:
            if not self._found(number):
                self._no_event(number, f"credit {row['id']}: {stored}")
            return
        if payment.problems:
            return
        if not payment.came:
            self.difference(
                Difference.CREDIT_WITHOUT_PAYMENT,
                about,
                f"no event says that payment {number} was paid",
                stored,
                payment.events,
            )
            return
        mine = [route for route in payment.routes if route.action_id == row["recovery_action_id"]]
        if not mine:
            self.difference(
                Difference.CREDIT_NOT_THROUGH_US,
                about,
                f"payment {number} was not made on the address of this credit",
                stored,
                payment.events,
            )
        elif row["basis"] not in {route.basis for route in mine}:
            self.difference(
                Difference.CREDIT_BASIS, about, mine[0].basis, row["basis"], payment.events
            )
        if (row["amount_minor"], row["currency"]) != (payment.amount, payment.currency):
            self.difference(
                Difference.CREDIT_AMOUNT,
                about,
                f"{payment.amount} {payment.currency} were paid",
                stored,
                payment.events,
            )

    def _check_prevented(self, row: Row) -> None:
        about, amount = f"ledger entry {row['id']}", row["duplicate_collection_prevented_minor"]
        others = [
            payment
            for payment in self.successes
            if not any(route.action_id == row["recovery_action_id"] for route in payment.routes)
        ]
        case = self.stored.cases[row["recovery_case_id"]]
        if not others:
            paid_id = self.root["paid_provider_payment_id"]
            if paid_id is not None and paid_id not in self.payments:
                return  # That payment has no event, and the purchase says so already.
            self.difference(
                Difference.PREVENTED_WITHOUT_PAYMENT,
                about,
                "no other payment succeeded",
                f"a second payment of {amount} was prevented",
            )
        elif amount != case["amount_minor"]:
            self.difference(
                Difference.PREVENTED_AMOUNT, about, f"{case['amount_minor']}", f"{amount}"
            )

    def _look_for_missing_credit(self, in_ledger: set[UUID]) -> None:
        for case in self.stored.cases.values():
            if case["status"] == "recovered" and case["id"] not in in_ledger:
                self.difference(
                    Difference.CREDIT_MISSING,
                    f"case {case['id']}",
                    "a recovered case has an entry in the ledger",
                    "it has none",
                )
        ours = [payment for payment in self.successes if payment.came and payment.routes]
        # With two payments nobody claims a recovery before a person has looked.
        if len(self.successes) != 1 or not ours or in_ledger or ours[0].problems:
            return
        payment = ours[0]
        action = self.stored.actions[payment.routes[0].action_id]
        case = self.stored.cases[action["recovery_case_id"]]
        about = f"payment {payment.id}"
        if payment.routes[0].basis != "paid_on_link" and not self.stored.credits:
            self.difference(
                Difference.CREDIT_MISSING,
                about,
                f"it was made on our address ({payment.routes[0].basis})",
                "it has no credit",
                payment.events,
            )
        elif case["status"] in CASE_IS_OVER and case["status"] != "recovered":
            self.difference(
                Difference.CREDIT_MISSING,
                about,
                "it was made on our link or address",
                f"the case ended as {case['status']} and the ledger does not count it",
                payment.events,
            )
        elif case["status"] != "recovered":
            self.unknown(
                Unknown.STILL_WORKING,
                about,
                "it was made on our link or address",
                f"the case is {case['status']} and not in the ledger yet",
                payment.events,
            )

    # --- What the shop was told. ------------------------------------------------------------

    def check_result(self) -> None:
        row = self.stored.result
        if row is None:
            return
        said: dict[str, Any] = row["message"]
        about = f"result {row['id']}"
        claim = " ".join(
            str(said[name]) for name in ("result", "reason", "credit") if said.get(name)
        )
        if said["result"] == "recovered":
            self._check_told_recovery(about, said, claim)
            return
        clear = [payment for payment in self.successes if not payment.problems]
        if len(clear) != len(self.successes):
            return
        came = [payment for payment in clear if payment.came]
        reason = said.get("reason")
        wrong: str | None = None
        unseen = [number for number in self._claimed() if number not in self.payments]
        without_events = bool(unseen)
        if reason == "possible_double_payment":
            if len(clear) < 2 and not without_events:
                wrong = f"{len(clear)} payments succeeded"
            elif len(self.kept) + len(unseen) < 2:
                wrong = f"{len(clear) - len(self.kept)} of {len(clear)} payments were returned"
        elif len(self.kept) > 1:
            wrong = f"{len(self.kept)} payments succeeded and were not returned"
        elif reason == "payment_returned":
            if came and not any(p.returned.high >= p.amount for p in came):
                wrong = "no payment was returned in full"
            elif not came and not without_events:
                wrong = "nothing was paid"
        elif reason == "paid_without_us":
            if not clear and not without_events:
                wrong = "no payment succeeded"
            elif len(clear) == 1 and clear[0].came and clear[0].routes:
                wrong = f"payment {clear[0].id} came through us"
        elif said["result"] == "stopped" and reason != "purchase_ended" and came:
            # It says that nothing was paid. That may have been true when it was said.
            known = [
                p
                for p in came
                if any(self._heard(w) <= row["created_at"] for w in p.words if w.money_came)
            ]
            if known:
                wrong = f"payment {known[0].id} succeeded before this was said"
            else:
                self.unknown(
                    Unknown.RESULT_IS_OLDER,
                    about,
                    f"payment {came[0].id} succeeded after this was said",
                    claim,
                    came[0].events,
                )
        if wrong is not None:
            self.difference(
                Difference.RESULT_TO_SHOP,
                about,
                wrong,
                claim,
                [name for payment in clear for name in payment.events],
            )

    @staticmethod
    def _heard(word: PaymentWord) -> datetime:
        return word.event.heard_at

    def _check_told_recovery(self, about: str, said: dict[str, Any], claim: str) -> None:
        number = str(said["payment_id"])
        payment = self.payments.get(number)
        if payment is None:
            if not self._found(number) and number not in self._claimed():
                self._no_event(number, f"the shop was told: {claim}")
            return
        if payment.problems:
            return
        wrong: str | None = None
        others = [each for each in self.successes if each is not payment and not each.is_back]
        if not payment.came:
            wrong = "no event says that it was paid"
        elif payment.is_back:
            wrong = "it was returned in full"
        elif (said["amount_minor"], said["currency"]) != (payment.amount, payment.currency):
            wrong = f"{payment.amount} {payment.currency} were paid, not {said['amount_minor']}"
        elif said["credit"] not in {route.basis for route in payment.routes}:
            wrong = None if payment.maybe_link else "it did not come to us in this way"
        elif others:
            wrong = f"payment {others[0].id} succeeded too"
        if wrong is not None:
            self.difference(
                Difference.RESULT_TO_SHOP,
                about,
                f"payment {number}: {wrong}",
                claim,
                payment.events,
            )

    # --- The verdict. -----------------------------------------------------------------------

    def _why_too_early(self) -> tuple[Unknown, str, tuple[str, ...]] | None:
        if any(row["joined_into_id"] and row["joined_at"] is None for row in self.stored.purchases):
            return Unknown.JOIN_PENDING, "an order is being joined into this purchase", ()
        new = tuple(
            word.event.name
            for word in self.words
            if word.event.status in ("received", "processing")
            or word.event.heard_at > self.settled_before
        )
        if new:
            return Unknown.STILL_WORKING, "events came moments ago or wait for their turn", new
        return None

    def result(self) -> PurchaseCheck:
        self.check_payments()
        self.check_purchase()
        self.check_credits()
        self.check_result()
        self.check_claims()
        about = f"purchase {self.root['provider_reference']}"
        if not self.words:
            self.unknown(Unknown.NO_EVENTS, about, "no stored event names this purchase")
        too_early = self._why_too_early()
        findings = self.findings
        if too_early is not None and any(f.verdict is Verdict.DIFFERENCE for f in findings):
            code, why, names = too_early
            # Told as what it is so far. The next round looks again.
            findings = [
                Finding(
                    Verdict.CANNOT_BE_CHECKED, f.code, f.about, f.calculated, f.stored, f.events
                )
                for f in findings
            ]
            findings.append(Finding(Verdict.CANNOT_BE_CHECKED, code, about, why, "", names))
        verdicts = {finding.verdict for finding in findings}
        came = [payment for payment in self.payments.values() if payment.came]
        ours = [payment for payment in came if payment.routes]
        return PurchaseCheck(
            purchase_id=self.root["id"],
            reference=self.root["provider_reference"],
            account_id=self.root["account_id"],
            currency=self.root["currency"],
            verdict=(
                Verdict.DIFFERENCE
                if Verdict.DIFFERENCE in verdicts
                else Verdict.CANNOT_BE_CHECKED
                if verdicts
                else Verdict.MATCHES
            ),
            findings=tuple(findings),
            paid_minor=sum(payment.amount for payment in came),
            returned_minor=sum(payment.returned.low for payment in came),
            # A purchase gives one credit at most, however many payments came through us.
            credited_minor=ours[0].amount if ours else 0,
            kept_payments=len(self.kept),
            payments=tuple(
                PaymentMoney(
                    payment_id=payment.id,
                    order_id=payment.order_id,
                    amount_minor=payment.amount,
                    paid=payment.came,
                    returned_minor=payment.returned.low,
                    returned_at_most_minor=payment.returned.high,
                    through_us=bool(payment.routes),
                    events=payment.events,
                )
                for payment in self.payments.values()
            ),
            evidence_sha256=hash_of(self.words),
        )


def hash_of(words: Iterable[Word]) -> str:
    used = sorted(((word.event.name, word.event.payload) for word in words), key=itemgetter(0))
    return hashlib.sha256(
        json.dumps(used, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()


def check_facts(
    facts: Facts, *, checked_at: datetime, time_to_settle: timedelta = TIME_TO_SETTLE
) -> PurchaseCheck:
    """The verdict on one purchase."""
    return _Comparison(facts, checked_at=checked_at, time_to_settle=time_to_settle).result()


def could_not_check(facts: Facts, error: str) -> PurchaseCheck:
    root = facts.stored.root
    about = f"purchase {root['provider_reference']}"
    return PurchaseCheck(
        purchase_id=root["id"],
        reference=root["provider_reference"],
        account_id=root["account_id"],
        currency=root["currency"],
        verdict=Verdict.CANNOT_BE_CHECKED,
        findings=(
            Finding(Verdict.CANNOT_BE_CHECKED, Unknown.CHECK_FAILED, about, f"error {error}", ""),
        ),
        paid_minor=0,
        returned_minor=0,
        credited_minor=0,
        kept_payments=0,
        payments=(),
        evidence_sha256=hash_of(facts.words),
    )
