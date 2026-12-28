"""When does a customer's "I will pay on the 1st" hold contact back, and for how long?

- A person confirms every day. Only in live mode could three agreeing answers of one reader do it
  alone, and live needs the evaluation on independent messages that AR-14 asks for.
- Outside live, readings have no effect on contact. What the written rules see waits for a person,
  and contact waits with it. What only a reading sees is a proposal and holds nothing back.
- A stop, a dispute or "I have already paid" always comes first. Then there is no promise.
- The hold ends only after Razorpay's answer from the day itself. No answer is no "not paid".
- A promise can only hold contact back. It never allows contact, and its end never ends the pause
  that something else made: whoever asks here still has to ask every other rule.
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from enum import StrEnum
from typing import Final
from uuid import UUID
from zoneinfo import ZoneInfo

from app.domain.customer_messages.claims import (
    PAID_KINDS,
    Certainty,
    ClaimKind,
    MessageReading,
    ReadingOutcome,
)
from app.domain.promises.dates import DatedText, DateProblem, local_day
from app.domain.recovery.contact_hours import ContactHours

ANSWERS_NEEDED: Final = 3
RULES_VERSION: Final = "promise-rules-v1"
# After each look without an answer. Then a person takes over.
LOOK_AGAIN_AFTER: Final = tuple(timedelta(minutes=minutes) for minutes in (5, 10, 20, 40, 60, 120))


@dataclass(frozen=True, slots=True)
class PromiseLimits:
    """Start values, not measured."""

    # A later day is no plan for this purchase any more. A person decides.
    furthest_day: timedelta = timedelta(days=30)
    # So often a promise may hold one purchase back without a person.
    promises_per_purchase: int = 2


class PromiseState(StrEnum):
    # Contact waits, and a person says which day it is, if any.
    NEEDS_PERSON = "needs_person"
    # Contact waits until the day.
    WAITING = "waiting"
    # The day has come. Contact still waits, for an answer about the payment from this day.
    LOOKING = "looking"
    # --- Below, the promise holds nothing back. ---
    # Only readings without effect saw it. A person may confirm or refuse it.
    PROPOSED = "proposed"
    PAID = "paid"
    # The day came and every known payment had failed. The other rules decide what follows.
    NOT_PAID = "not_paid"
    # The customer said stop. That is final and holds contact back itself.
    OVERRULED = "overruled"
    REPLACED = "replaced"
    # A person read it: no day to wait for.
    REFUSED = "refused"


HOLDING: Final = frozenset({PromiseState.NEEDS_PERSON, PromiseState.WAITING, PromiseState.LOOKING})


class PromiseReason(StrEnum):
    READINGS_AGREE = "three_readings_agree"
    PERSON_CONFIRMED = "a_person_confirmed_the_day"
    PERSON_REFUSED = "a_person_saw_no_promise"
    # Why a person is needed.
    TOO_FEW_READINGS = "fewer_than_three_readings"
    READING_FAILED = "a_reading_failed"
    READINGS_DIFFER = "the_readings_differ"
    UNSURE = "the_promise_is_not_certain"
    NOT_ALL_UNDERSTOOD = "not_everything_was_understood"
    NO_CERTAIN_DAY = "no_certain_day"
    SEVERAL_DAYS = "several_days_named"
    IMPOSSIBLE_DAY = "no_such_day"
    DAY_IS_OVER = "the_day_is_over"
    TOO_FAR = "the_day_is_too_far_away"
    TOO_MANY = "too_many_promises_for_this_purchase"
    # The AI part is off or only being measured, so its answers have no effect.
    AI_HAS_NO_EFFECT = "readings_have_no_effect_in_this_mode"
    NO_ANSWER_ON_THE_DAY = "no_answer_about_the_payment_on_the_day"
    # What came first.
    STOP_FIRST = "customer_asked_to_stop"
    DISPUTE_FIRST = "customer_disputes"
    SAYS_PAID_FIRST = "customer_says_paid"
    PURCHASE_PAID = "purchase_is_paid"
    PURCHASE_ENDED = "the_shop_ended_the_purchase"
    NEWER_MESSAGE = "a_newer_promise_counts"
    DAY_CAME_UNPAID = "every_known_payment_failed_on_the_day"


@dataclass(frozen=True, slots=True)
class ReadingAnswer:
    """One answer of one call. The same stored answer, played three times, is one answer."""

    # Of the call itself: the provider's request or the line of the recording. Never made up here.
    call_id: str
    reader: str
    version: str
    reading: MessageReading | None

    def __post_init__(self) -> None:
        if not self.call_id.strip():
            raise ValueError("An answer names the call it came from")


@dataclass(frozen=True, slots=True)
class Agreement:
    """What the answers say together."""

    # False: nobody sees a promise with a day. Nothing follows from that.
    promised: bool
    day: date | None = None
    reason: PromiseReason | None = None
    # The written rules see it without any reading.
    by_rules: bool = False


_BLOCKING: Final = (
    ({ClaimKind.STOP_CONTACT}, PromiseReason.STOP_FIRST),
    ({ClaimKind.DISPUTE}, PromiseReason.DISPUTE_FIRST),
    (PAID_KINDS, PromiseReason.SAYS_PAID_FIRST),
)


def comes_first(kinds: Collection[ClaimKind]) -> PromiseReason | None:
    """What a promise in the same message has to give way to. An unsure "stop" counts as well."""
    return next((reason for blocking, reason in _BLOCKING if blocking & set(kinds)), None)


# A person has to look at these, whatever the customer promises beside them or later.
FIRST_REASONS: Final = frozenset(reason for _, reason in _BLOCKING)

_DATE_REASONS: Final = {
    DateProblem.NOT_CERTAIN: PromiseReason.NO_CERTAIN_DAY,
    DateProblem.SEVERAL_DAYS: PromiseReason.SEVERAL_DAYS,
    DateProblem.IMPOSSIBLE: PromiseReason.IMPOSSIBLE_DAY,
}


def _of_one(reading: MessageReading, dated: DatedText) -> Agreement:
    """What one reading says. The day comes from its copied words, never from a model."""
    promises = [item for item in reading.claims if item.kind is ClaimKind.PROMISE_TO_PAY]
    if not promises:
        return Agreement(False)
    named = [dated.day(item.start, item.end) for item in promises]
    if all(item.problem is DateProblem.NO_DAY for item in named):
        return Agreement(False)
    if any(item.certainty is not Certainty.STATED for item in promises):
        return Agreement(True, reason=PromiseReason.UNSURE)
    for item in named:
        if item.problem in _DATE_REASONS:
            return Agreement(True, reason=_DATE_REASONS[item.problem])
    days = {item.day for item in named if item.day is not None}
    if len(days) != 1:
        return Agreement(True, reason=PromiseReason.SEVERAL_DAYS)
    if not reading.complete or reading.outcome is not ReadingOutcome.READ:
        return Agreement(True, days.pop(), PromiseReason.NOT_ALL_UNDERSTOOD)
    return Agreement(True, days.pop())


def agreement(
    answers: Sequence[ReadingAnswer],
    *,
    by_rules: MessageReading,
    text: str,
    sent_at: datetime,
    timezone: str,
) -> Agreement:
    """Do three different answers of one reader name the same promise and the same day?

    With fewer answers, or none, the written rules still see most promises, and a person decides.
    ``day`` can be set beside a reason: it is what a person is shown as a suggestion.
    """

    def of(reading: MessageReading) -> Agreement:
        return _of_one(reading, dated)

    dated = DatedText(text, sent_at=sent_at, timezone=timezone)
    different = {item.call_id: item for item in answers}
    readings = [item.reading for item in different.values()]
    found = [of(reading) for reading in readings if reading is not None]
    rules = of(by_rules)
    if not rules.promised and not any(item.promised for item in found):
        return Agreement(False)
    days = {item.day for item in (*found, rules) if item.day is not None}
    suggested = next(iter(days)) if len(days) == 1 else None

    def person(reason: PromiseReason) -> Agreement:
        return Agreement(True, suggested, reason, rules.promised)

    if len(different) < ANSWERS_NEEDED:
        return person(PromiseReason.TOO_FEW_READINGS)
    if any(reading is None for reading in readings):
        return person(PromiseReason.READING_FAILED)
    if len({(item.reader, item.version) for item in different.values()}) != 1:
        # Answers of different readers are not three tries of one.
        return person(PromiseReason.READINGS_DIFFER)
    if len(set(found)) != 1:
        return person(PromiseReason.READINGS_DIFFER)
    (said,) = set(found)
    if said.reason is not None:
        return person(said.reason)
    if not said.promised or (rules.promised and rules.day not in {None, said.day}):
        # The rules see a promise that the reader left out, or another day. More care, never less.
        return person(PromiseReason.READINGS_DIFFER)
    return replace(said, by_rules=rules.promised)


@dataclass(frozen=True, slots=True)
class PurchaseSignals:
    """What is known about the purchase now, from the records that other rules act on."""

    paid: bool = False
    asked_to_stop: bool = False
    disputed: bool = False
    # An open message says that the money was paid.
    says_paid: bool = False
    # The shop cancelled it, or it expired. There is nothing left to pay on any day.
    ended_by_shop: bool = False

    @property
    def ends_a_promise(self) -> PromiseReason | None:
        """What is final. A dispute and "I have paid" are not: they hold contact back themselves,
        and when a person settles them, the day the customer named still counts."""
        if self.paid:
            return PromiseReason.PURCHASE_PAID
        if self.asked_to_stop:
            return PromiseReason.STOP_FIRST
        return PromiseReason.PURCHASE_ENDED if self.ended_by_shop else None

    @property
    def first(self) -> PromiseReason | None:
        """What a new promise has to give way to."""
        if (final := self.ends_a_promise) is not None:
            return final
        if self.disputed:
            return PromiseReason.DISPUTE_FIRST
        return PromiseReason.SAYS_PAID_FIRST if self.says_paid else None


@dataclass(frozen=True, slots=True)
class Promise:
    """One dated promise of one message. The customer's words stay with the message."""

    promise_id: UUID
    account_id: str
    purchase_id: UUID
    message_id: UUID
    state: PromiseState
    reason: PromiseReason
    sent_at: datetime
    created_at: datetime
    updated_at: datetime
    # The day in the shop's time zone. Beside "needs_person" it is a suggestion only.
    day: date | None = None
    # When Razorpay is asked, and contact can become possible at the earliest.
    due_at: datetime | None = None
    next_look_at: datetime | None = None
    looks: int = 0
    # Since when an answer counts as one from the day.
    asked_at: datetime | None = None
    decided_by: str | None = None
    # When it began to count, by three readings or by a person.
    accepted_at: datetime | None = None
    # What only readings without effect saw, such as a stop. For the person, and for nobody else.
    noticed: PromiseReason | None = None
    # The calls whose answers were looked at.
    call_ids: tuple[str, ...] = ()
    rules_version: str = RULES_VERSION
    version: int = 1

    def __post_init__(self) -> None:
        if self.state in {PromiseState.WAITING, PromiseState.LOOKING} and (
            self.day is None or self.due_at is None or self.next_look_at is None
        ):
            raise ValueError("A promise that waits has a day, an end and a next look")
        if self.state is PromiseState.LOOKING and self.asked_at is None:
            raise ValueError("A promise that is looked at says since when")

    @property
    def holds(self) -> bool:
        return self.state in HOLDING

    def moved(self, *, at: datetime, **changes: object) -> "Promise":
        return replace(self, updated_at=at, version=self.version + 1, **changes)  # type: ignore[arg-type]


def due_at(day: date, *, sent_at: datetime, hours: ContactHours) -> datetime:
    """The opening of the contact hours on the day. "Today" ends with today, so it is tomorrow's."""
    zone = ZoneInfo(hours.timezone)
    local = sent_at.astimezone(zone)
    first = day if day > local.date() else local.date() + timedelta(days=1)
    midnight = datetime(first.year, first.month, first.day, tzinfo=zone)
    return hours.next_open(midnight)


def day_problem(
    day: date, *, now: datetime, timezone: str, limits: PromiseLimits
) -> PromiseReason | None:
    today = local_day(now, timezone)
    if day < today:
        return PromiseReason.DAY_IS_OVER
    return PromiseReason.TOO_FAR if day - today > limits.furthest_day else None


@dataclass(frozen=True, slots=True)
class ContactHold:
    """Contact waits for a promise. ``until`` is no permission: from then on others decide."""

    reason: PromiseState
    # None: until a person or an answer about the payment comes.
    until: datetime | None


def hold_of(promises: Sequence[Promise]) -> ContactHold | None:
    """None says only that no promise holds contact back. It is never a permission."""
    holding = [item for item in promises if item.holds]
    if not holding:
        return None
    open_end = [item for item in holding if item.state is not PromiseState.WAITING]
    if open_end:
        return ContactHold(open_end[0].state, None)
    return ContactHold(
        PromiseState.WAITING, max(item.due_at for item in holding if item.due_at is not None)
    )


class PaymentAnswer(StrEnum):
    PAID = "paid"
    # Every known payment failed, by evidence that is newer than the question.
    NOT_PAID = "not_paid"
    # Silence, an error, an old answer or two sources that disagree.
    UNKNOWN = "unknown"


def after_look(promise: Promise, answer: PaymentAnswer, *, at: datetime) -> Promise:
    """What a look on the day leads to. Without an answer contact goes on waiting."""
    if promise.state is not PromiseState.LOOKING:
        raise ValueError("Only a promise whose day has come is looked at")
    if answer is PaymentAnswer.PAID:
        return promise.moved(
            at=at, state=PromiseState.PAID, reason=PromiseReason.PURCHASE_PAID, next_look_at=None
        )
    if answer is PaymentAnswer.NOT_PAID:
        return promise.moved(
            at=at,
            state=PromiseState.NOT_PAID,
            reason=PromiseReason.DAY_CAME_UNPAID,
            next_look_at=None,
        )
    if promise.looks >= len(LOOK_AGAIN_AFTER):
        return promise.moved(
            at=at,
            state=PromiseState.NEEDS_PERSON,
            reason=PromiseReason.NO_ANSWER_ON_THE_DAY,
            next_look_at=None,
        )
    return promise.moved(
        at=at, looks=promise.looks + 1, next_look_at=at + LOOK_AGAIN_AFTER[promise.looks]
    )
