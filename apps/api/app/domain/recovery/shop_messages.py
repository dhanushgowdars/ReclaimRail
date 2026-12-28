"""The two signed messages from ReclaimRail to a shop (docs/contracts.md, section 36).

Only their form, signature and confirmation. Nothing here sends anything.
"""

import hashlib
import hmac
import json
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

# A shop signs "account.time.body". Ours start with this word and hold the event, so neither side's
# message can be sent back to it as the other's.
_FROM_US = "reclaimrail-to-shop.v1"

ACCOUNT_HEADER = "X-ReclaimRail-Account"
EVENT_HEADER = "X-ReclaimRail-Event"
TIMESTAMP_HEADER = "X-ReclaimRail-Timestamp"
SIGNATURE_HEADER = "X-ReclaimRail-Signature"


class Result(StrEnum):
    RECOVERED = "recovered"
    STOPPED = "stopped"
    NEEDS_ATTENTION = "needs_attention"


class Credit(StrEnum):
    """Why a payment counts. The second is never "recovered through ReclaimRail" (DEC-203)."""

    REPORTED_BY_ADDRESS = "reported_by_address"
    PAID_WHILE_ADDRESS_OPEN = "paid_while_address_open"
    PAID_ON_LINK = "paid_on_link"


class Reason(StrEnum):
    PAID_WITHOUT_US = "paid_without_us"
    CUSTOMER_STOPPED = "customer_stopped"
    NO_CONFIRMED_PAYMENT = "no_confirmed_payment"
    ENDED_BY_PERSON = "ended_by_person"
    # The shop itself said so. With "needs attention": and money came all the same.
    PURCHASE_ENDED = "purchase_ended"
    AMOUNT_CHANGED = "amount_changed"
    POSSIBLE_DOUBLE_PAYMENT = "possible_double_payment"
    PAYMENT_RETURNED = "payment_returned"
    CONFLICTING_EVIDENCE = "conflicting_evidence"
    DISPUTE = "dispute"
    OTHER = "other"


_REASONS = {
    Result.RECOVERED: frozenset[Reason | None]({None}),
    Result.STOPPED: frozenset[Reason | None](
        {
            Reason.PAID_WITHOUT_US,
            Reason.CUSTOMER_STOPPED,
            Reason.NO_CONFIRMED_PAYMENT,
            Reason.ENDED_BY_PERSON,
            Reason.PURCHASE_ENDED,
        }
    ),
    Result.NEEDS_ATTENTION: frozenset[Reason | None](
        {
            Reason.POSSIBLE_DOUBLE_PAYMENT,
            Reason.PAYMENT_RETURNED,
            Reason.CONFLICTING_EVIDENCE,
            Reason.DISPUTE,
            Reason.PURCHASE_ENDED,
            Reason.AMOUNT_CHANGED,
            Reason.OTHER,
        }
    ),
}


class ShopMessage(BaseModel):
    """What both messages say. There is no field for a name, phone number or e-mail address."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    version: Literal[1] = 1
    test_mode: Literal[True] = True
    event_id: UUID
    # Grows with each message about one purchase, so the shop can leave out an older one.
    sequence: int = Field(ge=1)
    created_at: AwareDatetime
    purchase_number: str = Field(min_length=1, max_length=256)
    order_id: str = Field(pattern=r"^order_[A-Za-z0-9_]{1,100}$")
    amount_minor: int = Field(gt=0)
    currency: str = Field(pattern=r"^[A-Z]{3}$")


class RecoveryIntent(ShopMessage):
    type: Literal["recovery.intent"] = "recovery.intent"
    # Whoever has the address can open it, so it stays out of logs.
    pay_url: str = Field(pattern=r"^https?://[^\s?#]+/r/[A-Za-z0-9_-]{43}$", repr=False)
    pay_until: AwareDatetime

    @model_validator(mode="after")
    def end_after_the_start(self) -> Self:
        if self.pay_until <= self.created_at:
            raise ValueError("The address must be usable for some time")
        return self


class PurchaseResult(ShopMessage):
    type: Literal["purchase.result"] = "purchase.result"
    result: Result
    credit: Credit | None = None
    reason: Reason | None = None
    payment_id: str | None = Field(default=None, pattern=r"^pay_[A-Za-z0-9_]{1,100}$")
    receipt_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def say_one_thing(self) -> Self:
        recovered = self.result is Result.RECOVERED
        if (self.payment_id is not None) != recovered or (self.credit is not None) != recovered:
            raise ValueError(
                "A payment and a credit belong to a recovered purchase, and only there"
            )
        if self.reason not in _REASONS[self.result]:
            raise ValueError("The reason does not fit the result")
        return self


def message_body(message: RecoveryIntent | PurchaseResult) -> bytes:
    """The exact bytes that are signed and sent. Every repeat uses the same ones."""
    return _bytes(message.model_dump(mode="json"))


def _bytes(content: dict[str, Any]) -> bytes:
    return json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def stored_message(message: RecoveryIntent | PurchaseResult) -> tuple[dict[str, Any], str]:
    """What the database keeps: no secret address, but the hash of the bytes that held it."""
    content = message.model_dump(mode="json")
    content.pop("pay_url", None)
    return content, hashlib.sha256(message_body(message)).hexdigest()


def body_again(content: dict[str, Any], sha256: str, *, pay_url: str | None = None) -> bytes:
    """The same bytes as the first time. Refuses if the address or anything else has changed."""
    body = _bytes(content if pay_url is None else content | {"pay_url": pay_url})
    if hashlib.sha256(body).hexdigest() != sha256:
        raise ValueError("The message is not the one that was stored")
    return body


def shop_message_signature(
    secret: str, *, account_id: str, event_id: UUID, timestamp: str, body: bytes
) -> str:
    """HMAC-SHA256 over direction, account, event, time and the exact body."""
    signed = f"{_FROM_US}.{account_id}.{event_id}.{timestamp}.".encode() + body
    return hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()


def delivery_headers(
    secret: str, *, account_id: str, event_id: UUID, sent_at: datetime, body: bytes
) -> dict[str, str]:
    """For one try. A repeat has a new time and signature, but the same event and body."""
    if sent_at.tzinfo is None:
        raise ValueError("The time of sending needs a time zone")
    timestamp = str(int(sent_at.timestamp()))
    return {
        "Content-Type": "application/json",
        ACCOUNT_HEADER: account_id,
        EVENT_HEADER: str(event_id),
        TIMESTAMP_HEADER: timestamp,
        SIGNATURE_HEADER: shop_message_signature(
            secret, account_id=account_id, event_id=event_id, timestamp=timestamp, body=body
        ),
    }


def is_confirmed(status_code: int, body: bytes, *, event_id: UUID) -> bool:
    """Only status 200 with our event ID counts. A page that answers 200 to everything does not."""
    if status_code != 200:
        return False
    try:
        answer = json.loads(body)
    except (ValueError, RecursionError):
        return False
    return isinstance(answer, dict) and answer.get("event_id") == str(event_id)
