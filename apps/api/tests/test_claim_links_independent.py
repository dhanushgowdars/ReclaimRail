"""Which payment a customer means: tests written from the contract, without reading the module.

Every purchase is invented. No model and no provider is asked.
"""

import copy
import random
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any

import pytest

from app.domain.customer_messages.claims import ClaimKind
from app.domain.payments import PaymentState
from app.domain.payments.failures import FailureClass
from app.domain.purchase_investigation.claim_links import (
    Doubt,
    Fits,
    Money,
    OutageLink,
    PaymentLink,
    Said,
    Why,
    link_outages,
    link_payments,
    money_of,
    said_in,
)
from app.domain.purchase_investigation.facts import (
    OrderRecord,
    PaymentRecord,
    PaymentStatus,
    PurchaseFacts,
)
from app.domain.recovery.contracts import PaymentTruthState as Truth
from app.evaluation.investigations.cases import AMOUNT, NOW
from tests.connection_cases import (
    AUTHORIZED,
    CAPTURED,
    FAILED,
    approval,
    claim,
    facts,
    outage,
    payment,
    registered,
    seen,
    uncertain,
    with_order,
)

DEBITED, PAID, PROMISE = ClaimKind.MONEY_DEBITED, ClaimKind.PAYMENT_MADE, ClaimKind.PROMISE_TO_PAY


def ago(**time: float) -> datetime:
    return NOW - timedelta(**time)


def say(kind: ClaimKind = DEBITED, *, hours: float = 0.25, **more: Any) -> Said:
    return Said("message:m#1", kind, ago(hours=hours), **more)


def link(payments: Sequence[PaymentRecord], said: Said, **more: Any) -> PaymentLink:
    (found,) = link_payments(facts(50, payments, **more), [said])
    return found


def names(found: PaymentLink | OutageLink) -> set[str]:
    return {item.payment_id.removeprefix("pay_pilot_") for item in found.payments}


def is_one(found: PaymentLink, name: str) -> None:
    assert found.fits is Fits.ONE
    assert found.payment is not None
    assert found.payment.payment_id == f"pay_pilot_{name}"
    assert names(found) == {name}
    assert Doubt.OTHER_ORDERS_MAY_EXIST in found.doubts


def is_none(found: PaymentLink, *why: Why) -> None:
    assert found.fits is Fits.NONE
    assert (found.payment, found.payments, found.money) == (None, (), None)
    assert found.why in why


def is_several(found: PaymentLink, *expected: str) -> None:
    assert found.fits is Fits.SEVERAL
    assert found.payment is None
    assert names(found) == set(expected)
    assert Doubt.OTHER_ORDERS_MAY_EXIST in found.doubts


# --- Which payment: time, amount and way of paying. ----------------------------------------------


@pytest.mark.parametrize("kind", [DEBITED, PAID])
def test_the_only_payment_is_meant(kind: ClaimKind) -> None:
    """One payment went through and the customer says so without details."""
    found = link([payment("A", CAPTURED)], say(kind))
    is_one(found, "A")
    assert (found.why, found.money) == (Why.NO_OTHER_IS_POSSIBLE, Money.KEPT)


@pytest.mark.parametrize("kind", [DEBITED, PAID])
def test_a_payment_made_after_the_message_is_not_meant(kind: ClaimKind) -> None:
    """The customer wrote at ten. The only payment was made later."""
    found = link([payment("A", CAPTURED, hours=1)], say(kind, hours=5))
    is_none(found, Why.NO_PAYMENT_BEFORE_THE_MESSAGE)


def test_a_later_payment_makes_nothing_ambiguous() -> None:
    """Of two equal payments only the first existed when the customer wrote."""
    early, late = payment("A", CAPTURED, hours=6), payment("B", CAPTURED, hours=1)
    is_one(link([late, early], say(hours=4)), "A")


@pytest.mark.parametrize(("after", "fits"), [(0, Fits.ONE), (1, Fits.NONE)])
def test_the_same_moment_still_counts_as_before(after: int, fits: Fits) -> None:
    """The payment has the same time as the message, or one microsecond more."""
    made = ago(hours=2) + timedelta(microseconds=after)
    found = link([payment("A", CAPTURED, created_at=made)], say(hours=2))
    assert found.fits is fits


@pytest.mark.parametrize("off", [-1, 1, -100, 100])
def test_an_amount_that_is_off_by_a_little_does_not_fit(off: int) -> None:
    """The customer names one paisa or one rupee more or less than any payment has."""
    found = link([payment("A", CAPTURED)], say(amount_minor=AMOUNT + off))
    is_none(found, Why.DETAILS_FIT_NOTHING)


def test_the_amount_picks_one_of_two() -> None:
    """Two payments differ by one paisa and the customer names one amount."""
    found = link(
        [payment("A", CAPTURED), payment("B", CAPTURED, amount_minor=AMOUNT + 1)],
        say(amount_minor=AMOUNT + 1),
    )
    is_one(found, "B")
    assert found.why is Why.DETAILS_FIT


def test_rupees_never_fit_dollars() -> None:
    """The number is the same, but the payment was made in dollars."""
    dollars = payment("A", CAPTURED, currency="USD")
    is_none(link([dollars], say(amount_minor=AMOUNT)), Why.DETAILS_FIT_NOTHING)
    is_one(link([dollars], say()), "A")
    is_one(link([dollars, payment("B", CAPTURED)], say(amount_minor=AMOUNT)), "B")
    is_several(link([dollars, payment("B", CAPTURED)], say()), "A", "B")


def test_the_way_of_paying_excludes_others_but_not_an_unknown_one() -> None:
    """The customer says card. One payment was by UPI, one by card, one we cannot tell."""
    upi, card = payment("A", CAPTURED), payment("B", CAPTURED, method="card")
    hidden = payment("C", CAPTURED, method=None)
    is_one(link([upi, card], say(method="card")), "B")
    is_one(link([upi, hidden], say(method="card")), "C")
    is_several(link([upi, card, hidden], say(method="card")), "B", "C")
    is_none(link([upi, card], say(method="wallet")), Why.DETAILS_FIT_NOTHING)


def test_amount_and_way_must_fit_the_same_payment() -> None:
    """The amount fits one payment and the way of paying fits only the other one."""
    found = link(
        [payment("A", CAPTURED), payment("B", CAPTURED, method="card", amount_minor=5_000)],
        say(amount_minor=5_000, method="upi"),
    )
    is_none(found, Why.DETAILS_FIT_NOTHING)


def test_no_payment_at_all() -> None:
    """The customer says that money was debited, and we know no payment."""
    is_none(link([], say()), Why.NO_PAYMENT_BEFORE_THE_MESSAGE)


# --- Equal payments stay several. ----------------------------------------------------------------

MAY_HOLD_MONEY = {
    "duplicate_on_another_order": payment("B", CAPTURED, order="order_2"),
    "duplicate_long_ago": payment("B", CAPTURED, hours=300),
    "still_open": payment("B", AUTHORIZED),
    "uncertain_failure": uncertain("B"),
    "returned_in_full": payment("B", CAPTURED, refunded_minor=AMOUNT),
    "returned_by_state": replace(payment("B", CAPTURED), state=PaymentState.REFUNDED),
    "returned_one_paisa": payment("B", CAPTURED, refunded_minor=1),
    "sources_disagree": payment("B", FAILED, truth=Truth.SOURCE_CONFLICT),
    "nothing_verified": payment("B", CAPTURED, truth=None),
}


@pytest.mark.parametrize("name", MAY_HOLD_MONEY)
@pytest.mark.parametrize("amount", [None, AMOUNT])
def test_two_that_may_hold_the_money_are_several(name: str, amount: int | None) -> None:
    """One payment was captured and a second equal one may hold the money too."""
    pair = [payment("A", CAPTURED, hours=3), MAY_HOLD_MONEY[name]]
    is_several(link(pair, say(amount_minor=amount)), "A", "B")
    is_several(link(pair[::-1], say(amount_minor=amount)), "A", "B")


@pytest.mark.parametrize("name", sorted(MAY_HOLD_MONEY.keys() - {"duplicate_long_ago"}))
def test_an_older_clear_failure_steps_back(name: str) -> None:
    """The first try failed for good and the second one took or may have taken the money."""
    found = link([payment("A", FAILED, hours=3), MAY_HOLD_MONEY[name]], say())
    is_one(found, "B")
    assert Doubt.A_FAILED_PAYMENT_FITS_TOO in found.doubts


def test_a_failure_that_does_not_fit_raises_no_doubt() -> None:
    """The failed try had another amount than the customer names."""
    failed = payment("A", FAILED, amount_minor=AMOUNT - 1)
    found = link([failed, payment("B", CAPTURED)], say(amount_minor=AMOUNT))
    is_one(found, "B")
    assert Doubt.A_FAILED_PAYMENT_FITS_TOO not in found.doubts


@pytest.mark.parametrize(
    ("hours", "stays"), [(4, False), (3, False), (2, False), (1, True), (0.5, True)]
)
def test_a_failure_among_two_others(hours: float, stays: bool) -> None:
    """Two tries were captured and one failed: before the newest captured one, or not."""
    kept = [payment("B", CAPTURED, hours=1), payment("C", CAPTURED, hours=3)]
    found = link([payment("A", FAILED, hours=hours), *kept], say())
    is_several(found, *(["A", "B", "C"] if stays else ["B", "C"]))
    assert (Doubt.A_FAILED_PAYMENT_FITS_TOO in found.doubts) is not stays


@pytest.mark.parametrize("amount", [None, AMOUNT])
@pytest.mark.parametrize("returned", [AMOUNT, 0], ids=["refunded", "kept"])
def test_a_fresh_failure_after_an_old_payment(returned: int, amount: int | None) -> None:
    """Two days ago a payment worked. Now a new UPI try failed and "money was debited"."""
    old = payment("OLD", CAPTURED, hours=48, refunded_minor=returned)
    found = link([old, payment("NEW", FAILED, hours=0.3)], say(amount_minor=amount))
    is_several(found, "OLD", "NEW")
    assert Doubt.A_FAILED_PAYMENT_FITS_TOO not in found.doubts


@pytest.mark.parametrize(("later", "stays"), [(-1, False), (0, True), (1, True)])
def test_a_failure_steps_back_only_when_it_is_older(later: int, stays: bool) -> None:
    """A try failed one microsecond before, at, or after the moment of the captured one."""
    good = payment("B", CAPTURED)
    bad = payment("A", FAILED, created_at=good.created_at + timedelta(microseconds=later))
    found = link([good, bad], say())
    if stays:
        is_several(found, "A", "B")
    else:
        is_one(found, "B")
    assert (Doubt.A_FAILED_PAYMENT_FITS_TOO in found.doubts) is not stays


def test_an_older_failure_steps_back_while_a_newer_one_stays() -> None:
    """A try failed, the next worked, and one more failed."""
    made = [payment(name, FAILED, hours=hours) for name, hours in (("A", 5), ("C", 1))]
    found = link([*made, payment("B", CAPTURED, hours=3)], say())
    is_several(found, "B", "C")
    assert Doubt.A_FAILED_PAYMENT_FITS_TOO in found.doubts


# --- When only the way of paying decides. --------------------------------------------------------


@pytest.mark.parametrize("amount", [None, AMOUNT])
def test_bank_read_as_netbanking(amount: int | None) -> None:
    """ "Cut from my bank" was read as netbanking. The money went by UPI, netbanking failed."""
    bank = payment("NB", FAILED, method="netbanking", hours=5)
    found = link([bank, payment("UPI", CAPTURED)], say(method="netbanking", amount_minor=amount))
    is_several(found, "NB", "UPI")
    assert Doubt.ONLY_THE_WAY_DECIDES not in found.doubts


def test_a_rupay_card_on_upi() -> None:
    """The customer paid by UPI with a RuPay card and says "card". A card try had failed."""
    rupay, failed = payment("UPI", CAPTURED), payment("CARD", FAILED, method="card", hours=5)
    is_several(link([rupay, failed], say(method="card")), "CARD", "UPI")
    earlier = payment("OLD", CAPTURED, method="card", hours=9)
    found = link([rupay, earlier], say(method="card"))
    is_one(found, "OLD")
    assert Doubt.ONLY_THE_WAY_DECIDES in found.doubts


def test_every_failure_and_every_excluded_payment_is_named() -> None:
    """Two card tries failed. One UPI try worked, one is open, and one failed too."""
    made = [
        payment("A", FAILED, method="card", hours=7),
        payment("B", FAILED, method="card", hours=1),
        payment("C", CAPTURED, hours=4),
        payment("D", AUTHORIZED, hours=3),
        payment("E", FAILED, hours=2),
    ]
    is_several(link(made, say(method="card")), "A", "B", "C", "D")


def test_the_way_decides_between_several_too() -> None:
    """Two card payments fit, and a UPI payment would fit but for the way."""
    cards = [payment(name, CAPTURED, method="card") for name in ("A", "B")]
    found = link([*cards, payment("C", CAPTURED)], say(method="card"))
    is_several(found, "A", "B")
    assert Doubt.ONLY_THE_WAY_DECIDES in found.doubts


@pytest.mark.parametrize(
    "other",
    [
        payment("B", FAILED),
        payment("B", CAPTURED, amount_minor=AMOUNT + 1),
        payment("B", CAPTURED, currency="USD"),
        payment("B", CAPTURED, hours=0.1, created_at=NOW),
    ],
)
def test_the_way_is_not_all_that_decides(other: PaymentRecord) -> None:
    """The UPI payment failed for good, had another amount, or came after the message."""
    for state in (CAPTURED, FAILED):
        mine = payment("A", state, method="card")
        found = link([mine, other], say(method="card", amount_minor=AMOUNT))
        is_one(found, "A")
        assert Doubt.ONLY_THE_WAY_DECIDES not in found.doubts


def test_only_failures() -> None:
    """Money was debited, the customer says, but every try failed for good."""
    one = payment("A", FAILED, hours=3)
    found = link([one], say())
    is_one(found, "A")
    assert found.money is Money.DID_NOT_ARRIVE
    is_several(link([one, payment("B", FAILED)], say()), "A", "B")


def test_an_uncertain_failure_counts_as_failed_once_all_checks_ended() -> None:
    """A UPI try without a clear cause: first it may still succeed, later all checks are over."""
    captured = payment("A", CAPTURED)
    vague = uncertain("B", truth=Truth.PAYMENT_FAILED, hours=3)
    is_several(link([captured, vague], say()), "A", "B")
    over = uncertain("B", truth=Truth.PAYMENT_FAILED, hours=3, checks="finished")
    found = link([captured, over], say())
    is_one(found, "A")
    assert Doubt.A_FAILED_PAYMENT_FITS_TOO in found.doubts


# --- Where the money is. -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("made", "money"),
    [
        (payment("A", CAPTURED), Money.KEPT),
        (payment("A", CAPTURED, refunded_minor=1), Money.PARTLY_RETURNED),
        (payment("A", CAPTURED, refunded_minor=AMOUNT - 1), Money.PARTLY_RETURNED),
        (payment("A", CAPTURED, refunded_minor=AMOUNT), Money.RETURNED),
        (replace(payment("A", CAPTURED), state=PaymentState.REFUNDED), Money.RETURNED),
        (payment("A", AUTHORIZED), Money.MAY_STILL_ARRIVE),
        (uncertain("A"), Money.MAY_STILL_ARRIVE),
        (uncertain("A", truth=Truth.PAYMENT_FAILED), Money.MAY_STILL_ARRIVE),
        (payment("A", FAILED), Money.DID_NOT_ARRIVE),
        (payment("A", FAILED, truth=Truth.SOURCE_CONFLICT), Money.SOURCES_DISAGREE),
        (payment("A", CAPTURED, truth=Truth.SOURCE_CONFLICT), Money.SOURCES_DISAGREE),
        (payment("A", FAILED, truth=Truth.PAYMENT_CONFIRMED), Money.KEPT),
    ],
)
def test_where_the_money_is(made: PaymentRecord, money: Money) -> None:
    """One payment in every state. The claim is tied to it and tells the same."""
    assert money_of(made) is money
    found = link([made], say(amount_minor=AMOUNT))
    is_one(found, "A")
    assert found.money is money


@pytest.mark.parametrize("state", [CAPTURED, FAILED])
def test_unverified_evidence_proves_nothing(state: PaymentState) -> None:
    """Only the shop's own database speaks. The money is neither kept nor surely missing."""
    guess = seen("g", "merchant_database", state.value, verified=False)
    assert money_of(payment("A", state, ledger=[guess])) is Money.MAY_STILL_ARRIVE


def test_a_part_refund_leaves_the_debited_amount() -> None:
    """The customer names what was debited, not what is left after a part refund."""
    part = payment("A", CAPTURED, refunded_minor=10_000)
    is_one(link([part], say(amount_minor=AMOUNT)), "A")
    is_none(link([part], say(amount_minor=AMOUNT - 10_000)), Why.DETAILS_FIT_NOTHING)


# --- A payment ID in the message. ----------------------------------------------------------------


@pytest.mark.parametrize("kind", [DEBITED, PAID, ClaimKind.PAID_ANOTHER_WAY])
def test_the_named_payment_wins(kind: ClaimKind) -> None:
    """The customer names the failed payment although another one was captured."""
    found = link(
        [payment("A", FAILED), payment("B", CAPTURED)], say(kind, payment_id="pay_pilot_A")
    )
    is_one(found, "A")
    assert (found.why, found.money) == (Why.NAMED_BY_ID, Money.DID_NOT_ARRIVE)


@pytest.mark.parametrize("kind", [DEBITED, PAID, ClaimKind.PAID_ANOTHER_WAY])
def test_an_unknown_id_is_never_replaced(kind: ClaimKind) -> None:
    """The ID is not ours, not even nearly. The amount would fit our payment exactly."""
    said = say(kind, payment_id="pay_pilot_AA", amount_minor=AMOUNT, method="upi")
    is_none(link([payment("A", CAPTURED)], said), Why.ID_NOT_KNOWN)


@pytest.mark.parametrize(
    "wrong", [{"amount_minor": AMOUNT + 1}, {"method": "card"}, {"hours": 30}, {"currency": True}]
)
def test_details_that_contradict_the_id(wrong: dict[str, Any]) -> None:
    """The ID is ours, but amount, way, time or currency cannot be right for it."""
    more = dict(wrong)
    dollars: dict[str, Any] = {"currency": "USD"} if more.pop("currency", False) else {}
    if dollars:
        more["amount_minor"] = AMOUNT
    named = payment("A", CAPTURED, hours=5, **dollars)
    other = payment("B", CAPTURED, hours=40, method="card", amount_minor=AMOUNT + 1)
    found = link([named, other], say(payment_id="pay_pilot_A", **more))
    is_none(found, Why.DETAILS_CONTRADICT_THE_ID)


def test_an_unknown_way_does_not_contradict_the_id() -> None:
    """We do not know how the named payment was made."""
    made = payment("A", CAPTURED, method=None)
    is_one(link([made], say(payment_id="pay_pilot_A", method="card")), "A")


# --- Kinds that are about no known payment. ------------------------------------------------------


def test_paid_another_way_is_never_tied() -> None:
    """The customer paid in cash or by a transfer. A fitting payment of ours proves nothing."""
    said = say(ClaimKind.PAID_ANOTHER_WAY, amount_minor=AMOUNT, method="upi")
    is_none(link([payment("A", CAPTURED)], said), Why.WAY_NOT_VISIBLE_TO_US)


@pytest.mark.parametrize(
    "kind",
    [
        ClaimKind.STOP_CONTACT,
        ClaimKind.DISPUTE,
        ClaimKind.PAYMENT_NOT_MADE,
        ClaimKind.MONEY_NOT_DEBITED,
    ],
)
def test_other_kinds_are_about_no_payment(kind: ClaimKind) -> None:
    """The customer wants no messages, disputes or says that nothing was paid."""
    found = link([payment("A", CAPTURED)], say(kind, amount_minor=AMOUNT))
    is_none(found, Why.ABOUT_NO_PAYMENT)


# --- An order that nobody has checked. -----------------------------------------------------------


@pytest.mark.parametrize(
    ("order", "blocks"),
    [
        (registered("o9"), True),
        (registered("o9", "verified"), True),
        (registered("o9", "verified", open=False, needs_person=True), True),
        (registered("o9", "verified", open=False), False),
        (registered("o9", "refused"), False),
        (registered("o9", "refused", needs_person=True), False),
        (registered("o9", amount_minor=AMOUNT + 1), False),
        (registered("o9", amount_minor=None, currency=None), True),
        (OrderRecord("o9", ("payment_seen",), ()), False),
    ],
)
def test_an_unchecked_order_stops_the_link(order: OrderRecord, blocks: bool) -> None:
    """The shop reported one more order. The customer may mean a payment on that one."""
    purchase = with_order(facts(51, [payment("A", CAPTURED)]), order)
    (found, named) = link_payments(
        purchase, [say(amount_minor=AMOUNT), say(payment_id="pay_pilot_A")]
    )
    if blocks:
        is_none(found, Why.AN_ORDER_IS_NOT_CHECKED)
    else:
        is_one(found, "A")
    is_one(named, "A")


def test_an_unchecked_order_of_any_amount_stops_a_claim_without_one() -> None:
    """The customer names no amount, so an order with another amount can be meant too."""
    purchase = with_order(
        facts(52, [payment("A", CAPTURED)]), registered("o9", amount_minor=AMOUNT + 1)
    )
    (found,) = link_payments(purchase, [say()])
    is_none(found, Why.AN_ORDER_IS_NOT_CHECKED)


def test_a_pending_join_stops_the_link() -> None:
    """Another order was found for the purchase and is not merged in yet."""
    made = [payment("A", CAPTURED)]
    found = link(made, say(amount_minor=AMOUNT), join_pending=True)
    is_none(found, Why.AN_ORDER_IS_NOT_CHECKED)
    is_one(link(made, say(payment_id="pay_pilot_A"), join_pending=True), "A")


# --- A promise and the try after it. -------------------------------------------------------------


def test_a_promise_is_tied_to_the_try_after_it() -> None:
    """A try failed, the customer promised to pay, and then paid."""
    before, after = payment("A", FAILED, hours=6), payment("B", CAPTURED, hours=1)
    found = link([before, after], say(PROMISE, hours=4))
    is_one(found, "B")
    assert (found.why, found.money) == (Why.MADE_AFTER_THE_PROMISE, Money.KEPT)
    assert Doubt.A_FAILED_PAYMENT_FITS_TOO not in found.doubts


@pytest.mark.parametrize("shift", [timedelta(0), timedelta(hours=3), -timedelta(hours=5)])
def test_a_promise_is_not_kept_by_an_old_equal_or_future_try(shift: timedelta) -> None:
    """The only payment is from the moment of the promise, from before, or from tomorrow."""
    made = payment("A", CAPTURED, created_at=ago(hours=4) - shift)
    is_none(link([made], say(PROMISE, hours=4)), Why.NO_TRY_AFTER_THE_PROMISE)


def test_an_old_payment_named_in_a_promise_does_not_keep_it() -> None:
    """The customer names the failed try and promises to pay. That try is not the new payment."""
    found = link([payment("A", FAILED, hours=6)], say(PROMISE, payment_id="pay_pilot_A"))
    assert (found.fits, found.payments) == (Fits.NONE, ())


def test_each_promise_gets_only_its_own_try() -> None:
    """The customer promised twice. The first promise led to a failure, the second to money."""
    purchase = facts(53, [payment("A", FAILED, hours=5), payment("B", CAPTURED, hours=1)])
    for order in (1, -1):
        found = link_payments(purchase, [say(PROMISE, hours=9), say(PROMISE, hours=4)][::order])
        is_one(found[::order][0], "A")
        is_one(found[::order][1], "B")


def test_a_repeated_promise_leaves_the_first_without_a_try() -> None:
    """Both promises came before the only payment, which belongs to the later one."""
    first, second = link_payments(
        facts(54, [payment("A", CAPTURED)]), [say(PROMISE, hours=9), say(PROMISE, hours=4)]
    )
    is_none(first, Why.NO_TRY_AFTER_THE_PROMISE)
    is_one(second, "A")


def test_several_tries_after_one_promise() -> None:
    """After the promise a try failed and one worked, or two worked."""
    bad, good = payment("A", FAILED, hours=2), payment("B", CAPTURED, hours=1)
    found = link([bad, good], say(PROMISE, hours=5))
    is_one(found, "B")
    assert Doubt.A_FAILED_PAYMENT_FITS_TOO in found.doubts
    failed_later = payment("D", FAILED, hours=0.5)
    found = link([good, failed_later], say(PROMISE, hours=5))
    is_one(found, "B")
    assert Doubt.A_FAILED_PAYMENT_FITS_TOO in found.doubts
    twice = [good, payment("C", CAPTURED, hours=2)]
    is_several(link(twice, say(PROMISE, hours=5)), "B", "C")


# --- Doubts. -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("made", "said", "doubt"),
    [
        (payment("A", CAPTURED), say(unsure=True), Doubt.CUSTOMER_WAS_NOT_SURE),
        (uncertain("A", last_verified_at=ago(hours=25)), say(), Doubt.LAST_ANSWER_IS_OLD),
        (uncertain("A", last_verified_at=None), say(), Doubt.LAST_ANSWER_IS_OLD),
        (uncertain("A", checks="retrying"), say(), Doubt.PROVIDER_IS_SILENT),
        (
            uncertain(
                "A", ledger=[seen("q", "provider_payment_api", "", unavailable_reason="timeout")]
            ),
            say(),
            Doubt.PROVIDER_IS_SILENT,
        ),
    ],
)
def test_doubts_are_told(made: PaymentRecord, said: Said, doubt: Doubt) -> None:
    """The customer was unsure, the last answer is old or missing, or Razorpay is silent."""
    found = link([made], said)
    is_one(found, "A")
    assert doubt in found.doubts
    calm = link([payment("A", CAPTURED)], say())
    assert set(calm.doubts) == {Doubt.OTHER_ORDERS_MAY_EXIST}


def test_a_statement_becomes_what_was_said() -> None:
    """A stored statement keeps its ID, kind, amount, payment and time."""
    told = claim("pay_x", amount_minor=7, certainty="unsure")
    said = said_in(told)
    assert (said.evidence_id, said.kind, said.sent_at) == (told.evidence_id, PAID, told.sent_at)
    assert (said.amount_minor, said.payment_id, said.unsure) == (7, "pay_x", True)
    assert said.method is None
    assert not said_in(claim()).unsure


# --- An approval and an outage that began after it. ----------------------------------------------

OPENER = payment("A", FAILED, opened_case=True, hours=6)
DURING: dict[str, Any] = {"first_seen_at": ago(hours=2), "last_seen_at": ago(hours=1)}


def outages(made: Sequence[PaymentRecord], *found: Any, **waiting: Any) -> tuple[OutageLink, ...]:
    return link_outages(facts(55, made, approvals=(approval(**waiting),), incidents=found))


@pytest.mark.parametrize(
    "how",
    [
        {},
        {"scope": "global", "affects": "all"},
        {"first_seen_at": NOW, "last_seen_at": NOW},
        {"last_seen_at": NOW},
        {"first_seen_at": ago(hours=3) + timedelta(microseconds=1)},
    ],
)
def test_an_outage_after_the_approval_is_tied(how: dict[str, Any]) -> None:
    """A person was asked at nine. UPI or everything broke later and the answer still waits."""
    (found,) = outages([OPENER], outage(**{**DURING, **how}))
    assert names(found) == {"A"}
    assert found.incident.active
    assert found.approval.waiting


@pytest.mark.parametrize(
    "how",
    [
        {"affects": "card"},
        {"currency": "USD"},
        {"active": False, "status": "resolved"},
        {"first_seen_at": ago(hours=3)},
        {"first_seen_at": ago(hours=4)},
        {"first_seen_at": ago(hours=1), "last_seen_at": ago(hours=2)},
        {"last_seen_at": NOW + timedelta(seconds=1)},
        {"first_seen_at": NOW + timedelta(hours=1), "last_seen_at": NOW + timedelta(hours=2)},
        {"scope": "bank", "affects": "card:HDFC"},
        {"scope": "global", "affects": "all", "currency": "USD"},
    ],
)
def test_an_outage_that_does_not_matter_is_not_tied(how: dict[str, Any]) -> None:
    """Another way, another currency, over, older than the approval, or impossible times."""
    assert outages([OPENER], outage(**{**DURING, **how})) == ()


@pytest.mark.parametrize(
    "answer",
    [
        {"waiting": False},
        {"expires_at": ago(seconds=1)},
        {"expires_at": NOW},
    ],
)
def test_an_approval_that_is_over_is_not_tied(answer: dict[str, Any]) -> None:
    """The person's answer was used already or has expired."""
    assert outages([OPENER], outage(**DURING), **answer) == ()


def test_which_payments_an_outage_covers() -> None:
    """Only the payment that opened the case and open ones count, not a finished other one."""
    opener = payment("A", FAILED, opened_case=True, hours=6, method="card")
    done = payment("B", FAILED, hours=5)
    kept = payment("C", CAPTURED, hours=5)
    assert outages([opener, done, kept], outage(**DURING)) == ()
    (found,) = outages([opener, done, kept, uncertain("D", hours=5)], outage(**DURING))
    assert names(found) == {"D"}


def test_an_outage_falls_back_to_failed_payments_but_never_to_finished_money() -> None:
    """The opening payment was captured after all. Another try failed for good, or was paid."""
    opener = payment("A", CAPTURED, opened_case=True, hours=6)
    (found,) = outages([opener, payment("B", FAILED)], outage(**DURING))
    assert names(found) == {"B"}
    assert outages([opener], outage(**DURING)) == ()
    returned = payment("C", CAPTURED, refunded_minor=AMOUNT, opened_case=True)
    assert outages([returned], outage(**DURING)) == ()


@pytest.mark.parametrize(("scope", "affects"), [("bank", "upi:HDFC"), ("global", "all")])
def test_the_bank_of_a_payment_is_not_known(scope: str, affects: str) -> None:
    """UPI broke at one bank. We cannot tell whether the customer uses it."""
    (found,) = outages([OPENER], outage(affects, **DURING, scope=scope))
    assert Doubt.EXACT_ORDER_IN_TIME_NOT_STORED in found.doubts
    assert (Doubt.BANK_OF_THE_PAYMENT_NOT_KNOWN in found.doubts) is (scope == "bank")


def test_the_fallback_is_decided_before_the_coverage() -> None:
    """A card payment is open, so a UPI try that failed for good is not considered."""
    made = [uncertain("A", method="card"), payment("B", FAILED)]
    assert outages(made, outage(**DURING)) == ()
    assert len(outages(made[1:], outage(**DURING))) == 1


def test_payments_of_an_outage_are_named_in_the_same_sequence() -> None:
    """One outage covers two open payments that are stored in two sequences."""
    pair = [uncertain("A"), uncertain("B", hours=3)]
    for stored in (pair, pair[::-1]):
        (found,) = outages(stored, outage(**DURING))
        assert found.payments == (pair[1], pair[0])


def test_no_way_of_paying_is_covered_only_by_a_global_outage() -> None:
    """We do not know how the customer tried to pay."""
    opener = payment("A", FAILED, opened_case=True, method=None)
    everywhere = outage(**DURING, scope="global")
    assert outages([opener], outage(**DURING)) == ()
    assert len(outages([opener], everywhere)) == 1


def test_several_outages_are_several_links() -> None:
    """UPI broke at two banks and everywhere. Each outage is told, whoever reported it."""
    broken = [
        outage(**DURING, incident_id="one"),
        outage(**DURING, incident_id="two", scope="global"),
        outage(**DURING, incident_id="three", evidence_kind="simulated_events"),
        outage("card", **DURING),
    ]
    found = {item.incident.incident_id: item for item in outages([OPENER], *broken)}
    assert set(found) == {"one", "two", "three"}
    doubt = Doubt.OUTAGE_NOT_FROM_PROVIDER
    assert [doubt in found[name].doubts for name in ("one", "two", "three")] == [False, False, True]


# --- Promises with an ID or another promise, and what stands on SEVERAL. --------------------------


@pytest.mark.parametrize(
    ("name", "why"),
    [
        ("pay_unknown", Why.ID_NOT_KNOWN),
        ("pay_pilot_A", Why.DETAILS_CONTRADICT_THE_ID),
        ("pay_pilot_C", Why.DETAILS_CONTRADICT_THE_ID),
    ],
)
def test_an_id_in_a_promise_is_never_replaced_by_another_payment(name: str, why: Why) -> None:
    """A promise names an unknown, an older or a future payment. Another one came afterwards."""
    future = payment("C", CAPTURED, created_at=NOW + timedelta(seconds=1))
    made = [payment("A", FAILED, hours=6), payment("B", CAPTURED, hours=1), future]
    found = link(made, say(PROMISE, hours=4, payment_id=name))
    is_none(found, why)


def test_an_id_in_a_promise_names_a_later_try() -> None:
    """Two tries came after the promise and an order is unchecked. The ID settles it."""
    made = [payment("A", FAILED, hours=2), payment("B", CAPTURED, hours=1)]
    said = say(PROMISE, hours=4, payment_id="pay_pilot_A")
    found = link(made, said, join_pending=True)
    is_one(found, "A")
    assert found.why is Why.NAMED_BY_ID


@pytest.mark.parametrize(
    ("more", "unsure", "doubt"),
    [
        ({}, True, Doubt.CUSTOMER_WAS_NOT_SURE),
        ({"last_verified_at": ago(hours=25)}, False, Doubt.LAST_ANSWER_IS_OLD),
        ({"checks": "retrying"}, False, Doubt.PROVIDER_IS_SILENT),
    ],
)
def test_several_payments_keep_their_doubts(
    more: dict[str, Any], unsure: bool, doubt: Doubt
) -> None:
    """Two payments fit. The customer was unsure, or Razorpay's answer is old or missing."""
    found = link([uncertain("A", **more), uncertain("B", **more)], say(unsure=unsure))
    is_several(found, "A", "B")
    assert doubt in found.doubts


@pytest.mark.parametrize("card_state", [None, FAILED, CAPTURED])
def test_a_promise_by_card_kept_by_upi(card_state: PaymentState | None) -> None:
    """ "I will pay by card." The customer paid by UPI, maybe after or beside a card try."""
    upi = payment("B", CAPTURED, hours=1)
    cards = [payment("A", card_state, method="card", hours=2)] if card_state else []
    found = link([*cards, upi], say(PROMISE, hours=5, method="card"))
    if card_state is CAPTURED:
        is_several(found, "A", "B")
    else:
        is_one(found, "B")
    assert (Doubt.A_FAILED_PAYMENT_FITS_TOO in found.doubts) is (card_state is FAILED)
    assert Doubt.ONLY_THE_WAY_DECIDES not in found.doubts


def test_the_amount_of_a_promise_still_counts() -> None:
    """A try came after the promise, but with one paisa more than promised."""
    made = [payment("A", CAPTURED, amount_minor=AMOUNT + 1)]
    found = link(made, say(PROMISE, hours=5, amount_minor=AMOUNT, method="card"))
    is_none(found, Why.DETAILS_FIT_NOTHING)


def test_a_way_beside_an_id_in_a_promise_still_counts() -> None:
    """The ID names a UPI payment, but the customer says card."""
    said = say(PROMISE, hours=5, method="card", payment_id="pay_pilot_A")
    is_none(link([payment("A", CAPTURED)], said), Why.DETAILS_CONTRADICT_THE_ID)


def test_a_returned_payment_does_not_keep_a_promise() -> None:
    """After the promise a payment was made and returned in full. Another try may follow."""
    back = payment("R", CAPTURED, hours=3, refunded_minor=AMOUNT)
    said = say(PROMISE, hours=5)
    alone = link([back], said)
    is_one(alone, "R")
    assert alone.money is Money.RETURNED
    with_failure = link([back, payment("F", FAILED, hours=1)], said)
    is_several(with_failure, "R", "F")
    assert Doubt.A_FAILED_PAYMENT_FITS_TOO not in with_failure.doubts
    for kept in (
        payment("K", CAPTURED, hours=3.5),
        payment("K", CAPTURED, refunded_minor=AMOUNT - 1),
        uncertain("K"),
    ):
        is_one(link([back, kept], said), "K")


def test_a_try_at_the_moment_of_the_next_promise_is_not_before_it() -> None:
    """The customer promised twice and the payment has exactly the time of the second promise."""
    purchase = facts(56, [payment("A", CAPTURED, created_at=ago(hours=4))])
    for found in link_payments(purchase, [say(PROMISE, hours=9), say(PROMISE, hours=4)]):
        is_none(found, Why.NO_TRY_AFTER_THE_PROMISE)


@pytest.mark.parametrize(
    ("kind", "hours", "fits"),
    [(PROMISE, 4, Fits.NONE), (PROMISE, 9, Fits.ONE), (PROMISE, 1, Fits.ONE), (PAID, 4, Fits.ONE)],
)
def test_a_stored_promise_ends_the_time_of_an_older_one(
    kind: ClaimKind, hours: float, fits: Fits
) -> None:
    """Only the first promise is asked about. A later statement is stored with the purchase."""
    stored = (claim(kind=kind, sent_at=ago(hours=hours)),)
    made = [payment("A", CAPTURED, hours=1)]
    assert link(made, say(PROMISE, hours=9), statements=stored).fits is fits


def test_nothing_found_carries_no_doubt() -> None:
    """The customer was unsure and nothing fits."""
    assert link([], say(unsure=True)).doubts == ()
    assert link([uncertain("A", checks="retrying")], say(unsure=True, amount_minor=1)).doubts == ()


def test_several_payments_are_named_in_the_same_sequence() -> None:
    """The same two fitting payments are stored in two sequences. The answer is the same."""
    a, b, c = payment("A", CAPTURED), payment("B", CAPTURED, hours=3), payment("C", CAPTURED)
    for stored in ([a, b, c], [c, b, a], [b, c, a]):
        assert link(stored, say()).payments == (b, a, c)


# --- Random purchases against an oracle written from the contract alone. -------------------------


@dataclass(frozen=True)
class Expect:
    fits: Fits
    whys: frozenset[Why]
    names: frozenset[str] = frozenset()
    stepped_back: bool = False
    only_the_way: bool = False


def nothing(*whys: Why) -> Expect:
    return Expect(Fits.NONE, frozenset(whys))


def amount_allows(made: PaymentRecord, said: Said) -> bool:
    return said.amount_minor is None or (made.currency, made.amount_minor) == (
        "INR",
        said.amount_minor,
    )


def way_allows(made: PaymentRecord, said: Said) -> bool:
    return said.method is None or made.method is None or made.method == said.method


def finally_failed(made: PaymentRecord) -> bool:
    return made.status is PaymentStatus.FAILED and made.settled


def unchecked(purchase: PurchaseFacts, said: Said) -> bool:
    return purchase.join_pending or any(
        order.registration not in {None, "refused"}
        and (order.open or order.needs_person)
        and (
            said.amount_minor is None
            or order.amount_minor is None
            or order.amount_minor == said.amount_minor
        )
        for order in purchase.orders
    )


def expected_of_promise(
    in_time: list[PaymentRecord], fitting: list[PaymentRecord], *, unchecked: bool
) -> Expect:
    """A plan to pay in some way binds nobody, so only time and amount count."""
    none = Why.DETAILS_FIT_NOTHING if in_time else Why.NO_TRY_AFTER_THE_PROMISE
    if unchecked:
        return nothing(Why.AN_ORDER_IS_NOT_CHECKED, *(() if fitting else (none,)))
    if not fitting:
        return nothing(none)
    keeping = [
        made
        for made in fitting
        if not finally_failed(made) and made.status is not PaymentStatus.REFUNDED
    ]
    return Expect(
        Fits.ONE if len(keeping or fitting) == 1 else Fits.SEVERAL,
        frozenset({Why.MADE_AFTER_THE_PROMISE}),
        frozenset(made.payment_id for made in keeping or fitting),
        stepped_back=bool(keeping) and any(finally_failed(made) for made in fitting),
    )


def expected(purchase: PurchaseFacts, said: Said, everything: Sequence[Said]) -> Expect:
    promise = said.kind is PROMISE
    if not promise and said.kind not in {DEBITED, PAID, ClaimKind.PAID_ANOTHER_WAY}:
        return nothing(Why.ABOUT_NO_PAYMENT)
    ends = min(
        (
            other.sent_at
            for other in (*everything, *map(said_in, purchase.statements))
            if other.kind is PROMISE and other.sent_at > said.sent_at
        ),
        default=None,
    )

    def possible(made: PaymentRecord) -> bool:
        if not promise:
            return made.created_at <= said.sent_at
        return said.sent_at < made.created_at <= purchase.as_of and (
            ends is None or made.created_at < ends
        )

    if said.payment_id is not None:
        named = [made for made in purchase.payments if made.payment_id == said.payment_id]
        if not named:
            return nothing(Why.ID_NOT_KNOWN)
        if not possible(named[0]) or not (
            amount_allows(named[0], said) and way_allows(named[0], said)
        ):
            return nothing(Why.DETAILS_CONTRADICT_THE_ID)
        return Expect(Fits.ONE, frozenset({Why.NAMED_BY_ID}), frozenset({said.payment_id}))
    if said.kind is ClaimKind.PAID_ANOTHER_WAY:
        return nothing(Why.WAY_NOT_VISIBLE_TO_US)
    in_time = [made for made in purchase.payments if possible(made)]
    right_amount = [made for made in in_time if amount_allows(made, said)]
    if promise:
        return expected_of_promise(in_time, right_amount, unchecked=unchecked(purchase, said))
    fitting = [made for made in right_amount if way_allows(made, said)]
    empty = Why.NO_PAYMENT_BEFORE_THE_MESSAGE
    if unchecked(purchase, said):
        # The contract does not say which reason comes first when nothing would fit anyway.
        return nothing(
            Why.AN_ORDER_IS_NOT_CHECKED,
            *(() if in_time else (empty,)),
            *(() if fitting else (Why.DETAILS_FIT_NOTHING,)),
        )
    if not in_time:
        return nothing(empty)
    if not fitting:
        return nothing(Why.DETAILS_FIT_NOTHING)
    failed = [made for made in fitting if finally_failed(made)]
    holding = [made for made in fitting if not finally_failed(made)]
    shut_out = [
        made for made in right_amount if not way_allows(made, said) and not finally_failed(made)
    ]
    if not holding and shut_out:
        both = frozenset(made.payment_id for made in (*failed, *shut_out))
        return Expect(Fits.SEVERAL, frozenset(Why), both)
    newest = max((made.created_at for made in holding), default=None)
    back = [made for made in failed if newest is not None and made.created_at < newest]
    left = frozenset(made.payment_id for made in fitting if made not in back)
    fits = Fits.ONE if len(left) == 1 else Fits.SEVERAL
    reasons = frozenset(
        {Why.NO_OTHER_IS_POSSIBLE}
        if said.amount_minor is None and said.method is None
        else {Why.DETAILS_FIT, Why.NO_OTHER_IS_POSSIBLE}
    )
    whys = reasons if fits is Fits.ONE else frozenset(Why)
    return Expect(fits, whys, left, stepped_back=bool(back), only_the_way=bool(shut_out))


def expected_money(made: PaymentRecord) -> Money:
    if made.status is PaymentStatus.CONFLICTING:
        return Money.SOURCES_DISAGREE
    if made.status is PaymentStatus.REFUNDED:
        return Money.RETURNED
    if made.status is PaymentStatus.CAPTURED:
        return Money.PARTLY_RETURNED if made.refunded_minor else Money.KEPT
    if made.status is PaymentStatus.FAILED and made.settled:
        return Money.DID_NOT_ARRIVE
    return Money.MAY_STILL_ARRIVE


def expected_outages(purchase: PurchaseFacts) -> dict[tuple[str, str], set[str]]:
    told: dict[tuple[str, str], set[str]] = {}
    done = {PaymentStatus.CAPTURED, PaymentStatus.REFUNDED}
    unpaid = [made for made in purchase.payments if made.status not in done]
    considered = [made for made in unpaid if made.opened_case or not made.settled] or unpaid
    for wait in purchase.approvals:
        for broken in purchase.incidents:
            times = wait.requested_at < broken.first_seen_at <= broken.last_seen_at
            if not (wait.waiting and wait.expires_at > NOW and broken.active and times):
                continue
            covered = {
                made.payment_id
                for made in considered
                if made.currency == broken.currency
                and (broken.scope == "global" or broken.affects == made.method)
            }
            if broken.last_seen_at <= NOW and covered:
                told[wait.approval_id, broken.incident_id] = covered
    return told


def random_payment(rng: random.Random, index: int) -> PaymentRecord:
    state = rng.choice([FAILED, FAILED, CAPTURED, CAPTURED, AUTHORIZED, PaymentState.REFUNDED])
    base = payment(f"R{index}", CAPTURED if state is PaymentState.REFUNDED else state)
    truth = rng.choice([base.truth] * 6 + [None, Truth.SOURCE_CONFLICT, Truth.PAYMENT_PENDING])
    vague = rng.choice(list(FailureClass)) if state is FAILED else None
    amount = rng.choice([AMOUNT] * 4 + [AMOUNT + 1, 50_000])
    paid = state is CAPTURED
    return replace(
        base,
        state=state,
        truth=truth,
        failure=vague,
        amount_minor=amount,
        refunded_minor=rng.choice([0, 0, 0, 1, amount - 1, amount]) if paid else 0,
        currency=rng.choice(["INR"] * 5 + ["USD"]),
        method=rng.choice(["upi", "upi", "upi", "card", "netbanking", None]),
        created_at=ago(hours=rng.randint(-1 if rng.random() < 0.2 else 0, 8)),
        last_verified_at=rng.choice([ago(hours=1), ago(hours=30), None]),
        checks=rng.choice(["active", "retrying", "finished"]),
        opened_case=index == 0,
    )


def random_purchase(rng: random.Random) -> PurchaseFacts:
    made = [random_payment(rng, index) for index in range(rng.choice([0, 1, 2, 3, 3, 4]))]
    purchase = facts(
        60,
        made,
        join_pending=rng.random() < 0.05,
        statements=(claim(kind=PROMISE, sent_at=ago(hours=rng.randint(0, 9))),)
        if rng.random() < 0.3
        else (),
        approvals=tuple(
            approval(
                hours_ago=rng.randint(1, 6),
                approval_id=f"approval-{index}",
                waiting=rng.random() < 0.8,
                expires_at=NOW + timedelta(hours=rng.choice([-1, 0, 5, 20, 20])),
            )
            for index in range(rng.randint(0, 2))
        ),
        incidents=tuple(
            outage(
                rng.choice(["upi", "card"]),
                incident_id=f"incident-{index}",
                scope=rng.choice(["payment_method", "payment_method", "global"]),
                currency=rng.choice(["INR", "INR", "USD"]),
                active=rng.random() < 0.8,
                first_seen_at=ago(hours=rng.randint(0, 6)),
                last_seen_at=ago(hours=rng.randint(-1, 4)),
                evidence_kind=rng.choice(["provider_events", "simulated_events"]),
            )
            for index in range(rng.randint(0, 3))
        ),
    )
    if rng.random() < 0.3:
        purchase = with_order(
            purchase,
            registered(
                "order_more",
                rng.choice(["pending", "verified", "refused"]),
                open=rng.random() < 0.5,
                needs_person=rng.random() < 0.3,
                amount_minor=rng.choice([None, AMOUNT, 50_000]),
            ),
        )
    return purchase


def random_said(rng: random.Random, purchase: PurchaseFacts, index: int) -> Said:
    ids = [item.payment_id for item in purchase.payments]
    kind = rng.choice([DEBITED, PAID, PROMISE] * 4 + list(ClaimKind))
    named = rng.choice([*ids, "pay_unknown"]) if rng.random() < 0.2 else None
    return Said(
        f"message:{index}#1",
        kind,
        ago(hours=rng.randint(0, 9)),
        unsure=rng.random() < 0.2,
        amount_minor=rng.choice([None, None, None, AMOUNT, AMOUNT, AMOUNT + 1, 50_000, 77]),
        payment_id=named,
        method=rng.choice([None, None, "upi", "card"]),
    )


def check_link(purchase: PurchaseFacts, found: PaymentLink, want: Expect) -> None:
    named = {item.payment_id for item in found.payments}
    assert found.fits is want.fits
    assert found.why in want.whys
    assert named == want.names
    assert list(found.payments) == sorted(
        found.payments, key=lambda item: (item.created_at, item.payment_id)
    )
    doubts = set(found.doubts)
    if found.fits is Fits.ONE:
        assert found.payment == found.payments[0]
        assert found.money is expected_money(found.payments[0])
    else:
        assert found.payment is None
    if found.fits is Fits.NONE:
        assert found.money is None
        assert not doubts
        return
    assert Doubt.OTHER_ORDERS_MAY_EXIST in doubts
    assert (Doubt.A_FAILED_PAYMENT_FITS_TOO in doubts) is want.stepped_back
    assert (Doubt.ONLY_THE_WAY_DECIDES in doubts) is want.only_the_way
    assert (Doubt.CUSTOMER_WAS_NOT_SURE in doubts) is found.said.unsure
    old = any(item.stale_at(NOW) for item in found.payments)
    assert (Doubt.LAST_ANSWER_IS_OLD in doubts) is old
    silent = any(item.provider_silent for item in found.payments)
    assert (Doubt.PROVIDER_IS_SILENT in doubts) is silent


def test_random_purchases_agree_with_the_contract() -> None:
    """Five thousand invented purchases with up to three messages each, shuffled every time."""
    rng = random.Random(20261228)
    seen_fits = {fits: 0 for fits in Fits}
    tied_outages = 0
    for round_number in range(5_000):
        purchase = random_purchase(rng)
        told = [random_said(rng, purchase, index) for index in range(rng.randint(1, 3))]
        before = copy.deepcopy(purchase)
        found = link_payments(purchase, told)
        assert [item.said for item in found] == told
        for item in found:
            want = expected(purchase, item.said, told)
            try:
                check_link(purchase, item, want)
            except AssertionError as error:
                raise AssertionError(f"round {round_number}: {item}\nwanted {want}") from error
            seen_fits[item.fits] += 1
        broken = link_outages(purchase)
        if all(made.created_at <= NOW for made in purchase.payments):
            named = {
                (item.approval.approval_id, item.incident.incident_id): {
                    made.payment_id for made in item.payments
                }
                for item in broken
            }
            assert named == expected_outages(purchase), f"round {round_number}"
            assert len(named) == len(broken)
            assert all(Doubt.EXACT_ORDER_IN_TIME_NOT_STORED in item.doubts for item in broken)
            tied_outages += len(broken)
        mixed = list(purchase.payments)
        rng.shuffle(mixed)
        turned = replace(purchase, payments=tuple(mixed), orders=purchase.orders[::-1])
        where = f"round {round_number}"
        assert link_payments(turned, told) == found, where
        assert link_payments(purchase, told[::-1]) == found[::-1], where
        assert link_outages(turned) == broken, where
        assert purchase == before
    # The random purchases must really reach every answer.
    assert min(*seen_fits.values(), tied_outages) > 100
