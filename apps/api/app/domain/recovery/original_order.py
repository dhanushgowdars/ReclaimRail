"""The contract for finishing a purchase on its original order (docs/contracts.md, section 36).

It says which states an address of ours has, how the address is made, and what the customer reads.
Nothing here decides, reads Razorpay or stores anything.
"""

import base64
import hashlib
import hmac
import re
from enum import StrEnum
from typing import Any, Literal, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from app.domain.recovery.hints import SENTENCES
from app.domain.strategy.options import Hint

_ADDRESS_PURPOSE = b"reclaimrail.pay-address.v1."
# IDs of Razorpay. A customer cannot use them, so they are never shown as "your order".
_RAZORPAY_ID = re.compile(r"(?:^|[^A-Za-z0-9])(?:order|pay|plink|rfnd|acc|cust)_[A-Za-z0-9]{6,}")


class AddressState(StrEnum):
    READY = "ready"
    OPENED = "opened"  # Checkout was offered at least once.
    PAYMENT_REPORTED = "payment_reported"  # By the browser. A hint, never a payment.
    PAID = "paid"  # Razorpay confirmed a captured payment on the original order.
    CLOSED = "closed"
    EXPIRED = "expired"


class CloseReason(StrEnum):
    PURCHASE_PAID = "purchase_paid"  # On another order, or without this address.
    CUSTOMER_STOPPED = "customer_stopped"
    DISPUTE = "dispute"
    NEWER_ORDER = "newer_order"
    PURCHASE_JOINED = "purchase_joined"
    NEEDS_PERSON = "needs_person"
    RECOVERY_ENDED = "recovery_ended"
    # The shop said so in a signed report.
    PURCHASE_ENDED = "purchase_ended"
    AMOUNT_CHANGED = "amount_changed"
    # Too little time was left to write to the customer, so nobody was written to.
    TOO_LITTLE_TIME = "too_little_time"
    # The shop said for certain that its letter was never written.
    NOT_WRITTEN = "not_written"


_NEXT: dict[AddressState, frozenset[AddressState]] = {
    AddressState.READY: frozenset({AddressState.OPENED, AddressState.CLOSED, AddressState.EXPIRED}),
    AddressState.OPENED: frozenset(
        {
            AddressState.PAYMENT_REPORTED,
            AddressState.PAID,
            AddressState.CLOSED,
            AddressState.EXPIRED,
        }
    ),
    # It does not expire: a payment may be on its way.
    AddressState.PAYMENT_REPORTED: frozenset({AddressState.PAID, AddressState.CLOSED}),
    # A customer who was already in Checkout can still pay after the end.
    AddressState.CLOSED: frozenset({AddressState.PAID}),
    AddressState.EXPIRED: frozenset({AddressState.PAID}),
    AddressState.PAID: frozenset(),
}


def may_change(old: AddressState, new: AddressState, *, was_opened: bool) -> bool:
    """Whether an address may go from one state to another. "Paid" needs an earlier opening."""
    return new in _NEXT[old] and (new is not AddressState.PAID or was_opened)


def may_offer_checkout(state: AddressState) -> bool:
    """Only the first condition. The time, a fresh read of Razorpay and every stop come on top."""
    return state in {AddressState.READY, AddressState.OPENED}


def address_token(key: str, session_id: UUID) -> str:
    """The secret part of an address. The same session always gives the same one."""
    digest = hmac.new(key.encode(), _ADDRESS_PURPOSE + session_id.bytes, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def address_token_hash(token: str) -> str:
    """What the database keeps instead of the token."""
    return hashlib.sha256(token.encode()).hexdigest()


class PageAnswer(StrEnum):
    OPEN = "open"
    ALREADY_PAID = "already_paid"
    BEING_CONFIRMED = "being_confirmed"
    WAIT = "wait"
    CANNOT_CHECK = "cannot_check"
    CLOSED = "closed"
    EXPIRED = "expired"
    NOT_FOUND = "not_found"


# "We know of no confirmed payment" is all we can say. Never "you have not paid" (rules 30 and 31).
PAGE_WORDS: dict[PageAnswer, tuple[str, str]] = {
    PageAnswer.OPEN: (
        "Complete your payment",
        "We know of no confirmed payment for this order. You can pay here. If money has already "
        "left your account, please ask the shop before you pay again.",
    ),
    PageAnswer.ALREADY_PAID: ("This order is paid", "There is nothing more to pay."),
    PageAnswer.BEING_CONFIRMED: (
        "Your payment is being confirmed",
        "A payment for this order is still being confirmed. Please do not pay again.",
    ),
    PageAnswer.WAIT: (
        "Please wait before you pay again",
        "We are still checking an earlier payment attempt for this order. Please do not pay "
        "again yet.",
    ),
    PageAnswer.CANNOT_CHECK: (
        "We cannot check this order right now",
        "To be safe, no payment is possible at the moment. Please try again in a few minutes.",
    ),
    PageAnswer.CLOSED: (
        "This page is closed",
        "You can no longer pay here. Please contact the shop if you have a question.",
    ),
    PageAnswer.EXPIRED: (
        "This page has expired",
        "You can no longer pay here. Please contact the shop if you still want to pay.",
    ),
    PageAnswer.NOT_FOUND: ("Page not found", "Please check the address."),
}


def answer_when_closed(reason: CloseReason) -> PageAnswer:
    """The customer learns that it is paid, and otherwise only that the page is closed."""
    if reason is CloseReason.PURCHASE_PAID:
        return PageAnswer.ALREADY_PAID
    return PageAnswer.CLOSED


class _Contract(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)


class OrderFacts(_Contract):
    """What a customer may see about the order. No contact data and no internal ID."""

    shop_name: str = Field(min_length=1, max_length=80)
    order_reference: str | None = Field(default=None, max_length=256)
    amount_minor: int = Field(gt=0)
    currency: str = Field(pattern=r"^[A-Z]{3}$")

    @model_validator(mode="after")
    def show_no_internal_id(self) -> Self:
        if any(_RAZORPAY_ID.search(text) for text in (self.shop_name, self.order_reference or "")):
            raise ValueError("An internal ID is no name for a customer")
        return self


class CheckoutStart(_Contract):
    """What Razorpay Checkout needs in the browser. It is never shown as text."""

    key_id: str = Field(pattern=r"^rzp_test_[A-Za-z0-9]+$")
    order_id: str = Field(pattern=r"^order_[A-Za-z0-9_]{1,100}$")


class AddressPage(_Contract):
    answer: PageAnswer
    title: str
    text: str
    test_mode: Literal[True] = True
    order: OrderFacts | None = None
    checkout: CheckoutStart | None = None
    # One more fixed sentence on an open page. Without one the field is left out of the answer.
    hint: str | None = None

    @model_serializer(mode="wrap")
    def _without_an_empty_hint(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        written: dict[str, Any] = handler(self)
        if self.hint is None:
            written.pop("hint", None)
        return written

    @model_validator(mode="after")
    def keep_the_promise_of_the_answer(self) -> Self:
        if (self.title, self.text) != PAGE_WORDS[self.answer]:
            raise ValueError("The page uses only the agreed words")
        if (self.checkout is not None) != (self.answer is PageAnswer.OPEN):
            raise ValueError("Checkout belongs to an open page and to no other")
        if self.hint is not None and (
            self.answer is not PageAnswer.OPEN or self.hint not in SENTENCES.values()
        ):
            raise ValueError("A hint is one of the agreed sentences, on an open page only")
        if (self.order is None) != (self.answer is PageAnswer.NOT_FOUND):
            raise ValueError("Every known address names its order, an unknown one names nothing")
        return self


def address_page(
    answer: PageAnswer,
    *,
    order: OrderFacts | None = None,
    checkout: CheckoutStart | None = None,
    hint: Hint = Hint.NONE,
) -> AddressPage:
    title, text = PAGE_WORDS[answer]
    return AddressPage(
        answer=answer,
        title=title,
        text=text,
        order=order,
        checkout=checkout,
        hint=SENTENCES.get(hint),
    )


def shown_reference(purchase_number: str) -> str | None:
    """The shop's own number, unless the shop used an ID of Razorpay as its number."""
    return None if _RAZORPAY_ID.search(purchase_number) else purchase_number
