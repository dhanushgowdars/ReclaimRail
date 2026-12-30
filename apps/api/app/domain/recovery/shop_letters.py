"""What a shop asks and says about the letter to its customer (docs/contracts.md, section 36).

Two signed requests of the shop, each about one ``recovery.intent``: "may I write now?" just before
the letter leaves, and "this became of it" afterwards. Only their form, times and signature.
"""

import hashlib
import hmac
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, model_validator

# Our answer starts with this word. So it is no message about an address and no request of a shop.
_ANSWER_FROM_US = "reclaimrail-letter-permission.v1"
# A permission is never good for longer (the owner's decision, DEC-280).
LONGEST_PERMISSION: Final = timedelta(seconds=60)


class Permission(StrEnum):
    WRITE = "write"
    DO_NOT_WRITE = "do_not_write"
    ASK_AGAIN = "ask_again"


class PermissionReason(StrEnum):
    """Why not, for the staff of the shop. It never repeats what a customer wrote."""

    PAID = "paid"
    PAYMENT_ON_ITS_WAY = "payment_on_its_way"
    ADDRESS_OVER = "address_over"
    TOO_LITTLE_TIME = "too_little_time"
    REPLACED = "replaced"
    ALREADY_TOLD = "already_told"  # The shop already said what became of this letter.
    CUSTOMER_STOPPED = "customer_stopped"
    NO_PERMISSION = "no_permission"
    OUTSIDE_CONTACT_HOURS = "outside_contact_hours"
    NEEDS_PERSON = "needs_person"
    RECOVERY_OVER = "recovery_over"
    NOT_ALLOWED = "not_allowed"
    # These may pass while the shop still waits.
    MESSAGE_UNREAD = "message_unread"
    ON_HOLD = "on_hold"


class LetterOutcome(StrEnum):
    # Handed over completely. It does not say that it arrived or that somebody read it.
    WRITTEN = "written"
    # Nothing left, and nothing will leave for this event.
    NOT_WRITTEN = "not_written"
    # It may have left. The shop never tries it again.
    UNCLEAR = "unclear"


class NotWrittenReason(StrEnum):
    PAID = "paid"
    ORDER_OVER = "order_over"
    PAYMENT_UNCLEAR = "payment_unclear"
    NEW_TRY = "new_try"
    CUSTOMER_STOPPED = "customer_stopped"
    CUSTOMER_WROTE = "customer_wrote"
    NO_PERMISSION = "no_permission"
    REPLACED = "replaced"
    ADDRESS_ENDED = "address_ended"
    TOO_OLD = "too_old"
    WRONG_ADDRESS = "wrong_address"
    NOT_ALLOWED = "not_allowed"  # ReclaimRail said "do not write".


class _Form(BaseModel):
    """There is no field for a name, a number, an address or a text."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    # The ``event_id`` of the message that asks the shop to write.
    event_id: UUID


class PermissionQuestion(_Form):
    # New for each question. The answer repeats it, so an old answer fits no new question.
    question_id: UUID


class PermissionAnswer(_Form):
    question_id: UUID
    answer: Permission
    reason: PermissionReason | None = None
    answered_at: AwareDatetime
    # The last moment at which the letter may leave. Only with "write".
    valid_until: AwareDatetime | None = None

    @model_validator(mode="after")
    def say_one_thing(self) -> Self:
        write = self.answer is Permission.WRITE
        if write == (self.reason is not None) or write != (self.valid_until is not None):
            raise ValueError("Only a permission has an end, and only a refusal has a reason")
        if self.valid_until is not None and not (
            timedelta(0) <= self.valid_until - self.answered_at <= LONGEST_PERMISSION
        ):
            raise ValueError("A permission ends within a minute")
        return self


class OutcomeReport(_Form):
    outcome: LetterOutcome
    reason: NotWrittenReason | None = None

    @model_validator(mode="after")
    def reason_only_when_not_written(self) -> Self:
        if (self.outcome is LetterOutcome.NOT_WRITTEN) != (self.reason is not None):
            raise ValueError("A letter that was not written has a reason, and only that one")
        return self


class OutcomeReceipt(BaseModel):
    status: Literal["accepted", "already_known", "conflict"]


def permission_ends(
    now: datetime,
    *,
    address_ends: datetime,
    minimum_left: timedelta,
    hours_close: datetime | None,
) -> datetime:
    """The last moment for the letter: a minute, but never into the last minutes of the address or
    beyond the hours in which the customer may be written to. Earlier than ``now``: not at all."""
    ends = min(now + LONGEST_PERMISSION, address_ends - minimum_left)
    # The closing moment itself is outside the hours.
    return ends if hours_close is None else min(ends, hours_close - timedelta(seconds=1))


def permission_signature(
    secret: str, *, account_id: str, question_id: UUID, timestamp: str, body: bytes
) -> str:
    """HMAC-SHA256 over direction, account, question, time and the exact body of our answer."""
    signed = f"{_ANSWER_FROM_US}.{account_id}.{question_id}.{timestamp}.".encode() + body
    return hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
