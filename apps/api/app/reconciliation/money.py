"""How much money came with a payment and how much of it went back, from the words alone.

The meaning is the one of docs/contracts.md, section 45. The way is another one than in the product:
the product follows the total through time and gives each step to a refund. Here each total is asked
only one question: how much of it can no refund explain that was known by then?

The answer is a range. Its lower end is what the contract calls returned. Where the raw events allow
more than one answer, the range is wide or a doubt is named, and nothing is called right.
"""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final

from app.reconciliation.events import PaymentWord, RefundWord

# The uncertainty of the times in the raw events, as the contract names it. A signed event has whole
# seconds and is read a moment after its time. Of an answer to our own question we know only when
# the round of questions began, and it may show what was true minutes ago.
SIGNED_MAY_BE_LATER: Final = timedelta(seconds=10)
ANSWER_MAY_BE_LATER: Final = timedelta(hours=1)
ANSWER_MAY_BE_OLD: Final = timedelta(minutes=5)
ONE_SECOND: Final = timedelta(seconds=1)
MOST_SUMS: Final = 10_000


class Doubt(StrEnum):
    """Why the raw events alone do not settle a question about one payment."""

    # Razorpay's own words exclude each other.
    REFUND_AGAINST_ITSELF = "refund_events_contradict_each_other"
    TOTAL_WENT_DOWN = "total_went_down_without_a_failed_refund"
    MORE_THAN_PAID = "more_returned_than_paid"
    # Nothing is contradictory, but one more answer is possible.
    FAILED_STILL_IN_TOTAL = "failed_refund_may_still_be_in_the_total"
    NEWEST_ANSWER_MAY_BE_OLD = "newest_answer_may_be_old"
    MAYBE_ONE_REFUND = "two_words_may_be_about_one_refund"
    NEWEST_TOTAL_IS_LOWER = "newest_total_is_lower_than_what_was_told_before"


CONTRADICTIONS: Final = frozenset(
    {Doubt.REFUND_AGAINST_ITSELF, Doubt.TOTAL_WENT_DOWN, Doubt.MORE_THAN_PAID}
)


@dataclass(frozen=True, slots=True)
class Returned:
    low: int
    high: int
    # Refunds that were made and have no end yet. That money is still with the shop.
    started: int
    doubts: tuple[Doubt, ...] = ()

    @property
    def is_contradictory(self) -> bool:
        return not CONTRADICTIONS.isdisjoint(self.doubts)


@dataclass(frozen=True, slots=True)
class _Told:
    at: datetime
    total: int
    asked: bool

    @property
    def latest(self) -> datetime:
        return self.at + (ANSWER_MAY_BE_LATER if self.asked else SIGNED_MAY_BE_LATER)

    @property
    def earliest(self) -> datetime:
        return self.at - (ANSWER_MAY_BE_OLD if self.asked else timedelta())


@dataclass(slots=True)
class _Refund:
    amount: int
    known_since: datetime
    # "made", "processed", "failed", or "unclear" when its own words exclude each other.
    state: str
    ended_at: datetime | None = None


def _one_refund(words: Sequence[RefundWord], *, paid: int, currency: str) -> _Refund:
    amount = min(max(word.amount for word in words), paid)
    since = min(min(word.made_at, word.happened_at) for word in words)
    ends = {
        kind: max((word.happened_at for word in words if word.kind == kind), default=None)
        for kind in ("processed", "failed")
    }
    processed, failed = ends["processed"], ends["failed"]
    fits = all(
        word.amount == amount and word.currency == currency and not word.against_itself
        for word in words
    )
    # A refund can be processed and fail later. The other way round it is no story of Razorpay.
    if not fits or (processed and failed and processed >= failed):
        return _Refund(amount, since, "unclear")
    if failed:
        return _Refund(amount, since, "failed", failed)
    if processed:
        return _Refund(amount, since, "processed", processed)
    return _Refund(amount, since, "made")


def _totals(words: Iterable[PaymentWord]) -> list[_Told]:
    """The totals in the order of their time. Of one second only the highest counts."""
    highest: dict[tuple[datetime, bool], int] = {}
    for word in words:
        if word.money_came and word.total is not None:
            key = (word.at, word.asked)
            highest[key] = max(word.total, highest.get(key, 0))
    told = [_Told(at, total, asked) for (at, asked), total in highest.items()]
    told.sort(key=lambda item: (item.at, item.asked))
    # An answer from the very second of a signed event was most likely read just before it.
    signed = [item for item in told if not item.asked]
    return [
        item
        for item in told
        if not item.asked
        or not any(
            timedelta() <= item.at - other.at < ONE_SECOND and item.total < other.total
            for other in signed
        )
    ]


def _may_be_old(told: Sequence[_Told], place: int) -> bool:
    """An answer that names less than what was told moments before."""
    item = told[place]
    return item.asked and any(
        other.total > item.total and item.at - other.at <= ANSWER_MAY_BE_OLD
        for other in told[:place]
    )


def _first_of_the_doubtful(told: Sequence[_Told]) -> int:
    """Where the answers begin, at the end of the list, that may all be old."""
    first = len(told)
    while first and _may_be_old(told, first - 1):
        first -= 1
    return first


@dataclass(slots=True)
class _Reading:
    low: int
    high: int
    doubts: set[Doubt] = field(default_factory=set)


def _best_fit(total: int, amounts: Iterable[int]) -> int:
    """The largest sum of some of the amounts that is not more than the total."""
    sums = {0}
    for amount in amounts:
        sums |= {together for each in sums if (together := each + amount) <= total}
        if len(sums) > MOST_SUMS:
            # Too many small refunds to try every mix. Then all of them may explain it.
            return total
    return max(sums)


def _read(told: Sequence[_Told], refunds: Sequence[_Refund], paid: int) -> _Reading:
    def certain(item: _Told) -> int:
        """All refunds that must be in this total, because they were processed before it."""
        return sum(
            refund.amount
            for refund in refunds
            if refund.state == "processed"
            and refund.ended_at is not None
            and refund.ended_at + ONE_SECOND <= item.at
        )

    def inside(item: _Told, *states: str) -> int:
        """The most of this total that refunds of these states can explain. A refund is in it as a
        whole or not at all."""
        return _best_fit(
            item.total,
            (
                refund.amount
                for refund in refunds
                if refund.state in states
                and refund.known_since <= item.latest
                and not (
                    # A total from after its failure had no room for it. So it had left by then.
                    refund.state == "failed"
                    and refund.ended_at is not None
                    and any(
                        refund.ended_at <= other.earliest
                        and other.at < item.at
                        and other.total - certain(other) < refund.amount
                        for other in told
                    )
                )
            ),
        )

    processed = sum(refund.amount for refund in refunds if refund.state == "processed")
    if processed > paid:
        return _Reading(0, paid, {Doubt.MORE_THAN_PAID})
    everything = ("made", "processed", "failed", "unclear")
    unnamed = max((item.total - inside(item, *everything) for item in told), default=0)
    unnamed = max(unnamed, 0)
    high = min(paid, processed + unnamed)
    # Of a refund without a name only a total tells. A processed one may be that very refund.
    highest = max((item.total for item in told), default=0)
    low = min(high, max(processed, min(processed + unnamed, highest)))
    found = _Reading(low, high, {Doubt.MAYBE_ONE_REFUND} if low < high else set())
    if told:
        last = told[-1]
        missing = min(unnamed + certain(last), paid) - last.total
        if missing > 0:
            found.low = max(0, found.low - missing)
            found.doubts.add(Doubt.TOTAL_WENT_DOWN)
        elif last.total > unnamed + inside(last, "made", "processed", "unclear"):
            found.doubts.add(Doubt.FAILED_STILL_IN_TOTAL)
        lower = max(
            # An unnamed refund and the processed ones do not fit into the newest total together.
            min(unnamed, unnamed + processed - last.total),
            # It went down by more than failed refunds explain.
            *(item.total - last.total - inside(item, "failed", "unclear") for item in told),
        )
        if missing <= 0 < lower:
            found.low = max(0, found.low - lower)
            found.doubts.add(Doubt.NEWEST_TOTAL_IS_LOWER)
    return found


def returned_money(words: Sequence[PaymentWord], *, paid: int, currency: str) -> Returned:
    """What went back of one payment, from all words about it, in whatever order they came."""
    by_refund: dict[str, list[RefundWord]] = defaultdict(list)
    for word in words:
        if word.refund is not None:
            by_refund[word.refund.refund_id].append(word.refund)
    refunds = [_one_refund(found, paid=paid, currency=currency) for found in by_refund.values()]
    told = _totals(words)
    # Such an answer denies nothing once a later total is back up.
    told = [
        item
        for place, item in enumerate(told)
        if place == len(told) - 1
        or not _may_be_old(told, place)
        or told[place + 1].total <= item.total
    ]
    found = _read(told, refunds, paid)
    if told and (first := _first_of_the_doubtful(told)) < len(told):
        without = [_read(told[:place], refunds, paid) for place in range(first, len(told))]
        # Razorpay's own signed word named this very total just before, for example because a refund
        # failed. Then our answer adds nothing, and nothing depends on how old it is (T-173).
        signed = told[first - 1]
        repeats_it = not signed.asked and all(item.total == signed.total for item in told[first:])
        if not repeats_it or any(reading != found for reading in without):
            found.low = min(found.low, *(reading.low for reading in without))
            found.high = max(found.high, *(reading.high for reading in without))
            found.doubts.add(Doubt.NEWEST_ANSWER_MAY_BE_OLD)
    unclear = sum(refund.amount for refund in refunds if refund.state == "unclear")
    if unclear:
        found.doubts.add(Doubt.REFUND_AGAINST_ITSELF)
        found.low = min(found.low, max(0, paid - unclear))
        found.high = min(paid, found.high + unclear)
    started = sum(refund.amount for refund in refunds if refund.state == "made")
    return Returned(
        low=found.low,
        high=found.high,
        started=min(started, paid - found.low),
        doubts=tuple(sorted(found.doubts)),
    )
