"""How much of a payment was really returned. The rules stand in docs/contracts.md, section 45.

A refund counts only when Razorpay processed it, and it can still fail afterwards. Everything that
was ever said about a payment goes in, and the time of the event decides, never the order of
arrival. So the answer is always the same, however often and in whatever order events come.
"""

from collections import defaultdict
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from itertools import zip_longest
from typing import Final

# A refund may be made between the start of a round of questions and the answer, and the clocks of
# two companies differ. Longer than any round. If it is too long, less counts as returned until the
# next total is told.
ANSWER_MAY_BE_LATER: Final = timedelta(hours=1)
# The other way round: our clock is ahead, or the API still shows what was true a moment ago.
ANSWER_MAY_BE_OLD: Final = timedelta(minutes=5)
# A signed event names whole seconds, and what is in it may be read a moment after its time.
EVENT_MAY_BE_LATER: Final = timedelta(seconds=10)
# "At 11:05:36" is any moment until 11:05:37. Our own looks have fractions. So only a look from at
# least one second later is certainly the later one.
SECOND_OF_AN_EVENT: Final = timedelta(seconds=1)


class RefundKind(StrEnum):
    CREATED = "created"
    PROCESSED = "processed"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class RefundNotice:
    """One word of Razorpay about one refund."""

    refund_id: str
    kind: RefundKind
    amount_minor: int
    currency: str
    refund_created_at: datetime
    happened_at: datetime
    # The event says "processed" and the refund inside it says something else.
    contradicts_itself: bool = False


@dataclass(frozen=True, slots=True)
class ToldTotal:
    """The total that a word about the payment names, with the time from which it was known."""

    at: datetime
    total_minor: int
    # The payment itself was called "refunded".
    called_refunded: bool = False
    # From Razorpay's API. We only know when the round of questions began, not when it answered.
    is_an_answer: bool = False


class UnclearReason(StrEnum):
    """Why nobody can say what was returned. A person looks."""

    PROCESSED_AND_FAILED = "processed_and_failed"
    REFUND_DOES_NOT_FIT = "refund_does_not_fit"
    MORE_THAN_PAID = "more_than_paid"
    # The total went down without a failed refund, or a processed one is not in it.
    TOTAL_TOO_LOW = "total_too_low"


@dataclass(frozen=True, slots=True)
class RefundPicture:
    returned_minor: int
    # Refunds that were made and have no end yet. The money is still with the shop.
    started_minor: int
    # Neither returned nor kept, as far as anybody can say. Never part of the two above.
    unclear_minor: int
    unclear_reason: UnclearReason | None
    # The newest total on the payment itself.
    said_minor: int | None
    said_at: datetime | None
    # All of it was returned, and Razorpay calls the payment refunded.
    is_refunded: bool


@dataclass(frozen=True, slots=True)
class _Refund:
    amount_minor: int
    kind: RefundKind | None
    unclear: UnclearReason | None
    known_since: datetime
    # When it was processed or failed.
    settled_at: datetime | None = None
    # When it was processed, also if it failed afterwards.
    processed_at: datetime | None = None


def _refund(notices: Collection[RefundNotice], *, amount_minor: int, currency: str) -> _Refund:
    since = min(min(item.refund_created_at, item.happened_at) for item in notices)
    amounts = {item.amount_minor for item in notices}
    largest = max(amounts)
    if (
        len(amounts) > 1
        or largest > amount_minor
        or any(item.currency != currency or item.contradicts_itself for item in notices)
    ):
        return _Refund(min(largest, amount_minor), None, UnclearReason.REFUND_DOES_NOT_FIT, since)
    last = {
        kind: max((item.happened_at for item in notices if item.kind is kind), default=None)
        for kind in (RefundKind.PROCESSED, RefundKind.FAILED)
    }
    processed, failed = last[RefundKind.PROCESSED], last[RefundKind.FAILED]
    if processed is not None and failed is not None and processed >= failed:
        # Only "processed, and later failed" is a story that Razorpay tells.
        return _Refund(largest, None, UnclearReason.PROCESSED_AND_FAILED, since)
    kind = (
        RefundKind.FAILED
        if failed is not None
        else RefundKind.PROCESSED
        if processed is not None
        else RefundKind.CREATED
    )
    return _Refund(largest, kind, None, since, failed or processed, processed)


@dataclass(slots=True)
class _Walk:
    """Follows the total on the payment through time and says which refund each step belongs to.

    When Razorpay raises the total, and whether it lowers it after a failure, is not documented. So
    both are accepted: a refund that we know explains one rise and, if it failed, one drop.
    """

    refunds: list[_Refund]
    inside: list[int]
    # Returned by refunds that nobody told us about.
    unnamed: int = 0
    # Was in the total and left it, and no refund failed.
    lost: int = 0

    def follow(self, told: list[ToldTotal], amount_minor: int) -> None:
        now = 0
        for place, item in enumerate(told):
            total = min(item.total_minor, amount_minor)
            before = [earlier.at for earlier in told[:place] if earlier.at < item.at]
            if total > now:
                self._rise(total - now, item, before[-1] if before else None)
            elif total < now:
                self._drop(now - total, item)
            now = total

    def _rise(self, step: int, item: ToldTotal, before: datetime | None) -> None:
        found_again = min(step, self.lost)
        self.lost -= found_again
        step -= found_again
        until = item.at + (ANSWER_MAY_BE_LATER if item.is_an_answer else EVENT_MAY_BE_LATER)
        old = ANSWER_MAY_BE_OLD if item.is_an_answer else timedelta()
        for place in sorted(
            range(len(self.refunds)), key=lambda each: self._likely(each, item.at, until)
        ):
            refund = self.refunds[place]
            if refund.known_since > until or (
                # A total from after its failure was already told. It cannot raise it any more.
                refund.kind is RefundKind.FAILED
                and before is not None
                and refund.settled_at is not None
                and refund.settled_at <= min(before, item.at - old)
            ):
                continue
            part = min(step, refund.amount_minor - self.inside[place])
            self.inside[place] += part
            step -= part
        self.unnamed += step

    def _drop(self, step: int, item: ToldTotal) -> None:
        failed = [
            place
            for place, refund in enumerate(self.refunds)
            if refund.kind is RefundKind.FAILED or refund.unclear is not None
        ]
        # First those that had failed by then.
        failed.sort(key=lambda place: (self.refunds[place].settled_at or item.at) > item.at)
        for place in failed:
            part = min(step, self.inside[place])
            self.inside[place] -= part
            step -= part
        self.lost += step

    def _likely(self, place: int, at: datetime, until: datetime) -> tuple[bool, datetime, int]:
        """Which refund raised the total: first one that was processed by then, and after those the
        one to which something happened soonest after the round began."""
        refund = self.refunds[place]
        times = (refund.known_since, refund.processed_at)
        soon = min((time for time in times if time is not None and at <= time), default=until)
        return (
            refund.processed_at is None or refund.processed_at > at,
            soon,
            _BY_KIND.index(refund.kind),
        )


_BY_KIND: Final = (RefundKind.PROCESSED, RefundKind.CREATED, RefundKind.FAILED, None)


def _without_looks_of_that_second(told: list[ToldTotal]) -> list[ToldTotal]:
    """A look of ours from the second in which a signed event names a higher total was most likely
    a moment earlier. It denies nothing. The next look tells."""
    kept: list[ToldTotal] = []
    for item in told:
        if (
            item.is_an_answer
            and kept
            and not kept[-1].is_an_answer
            and item.total_minor < kept[-1].total_minor
            and item.at < kept[-1].at + SECOND_OF_AN_EVENT
        ):
            continue
        kept.append(item)
    return kept


def _without_old_answers(told: list[ToldTotal]) -> list[ToldTotal]:
    """An answer that is lower than the total told moments before, and the next total is back up,
    only showed what was true before. As long as it is the newest one it counts."""
    kept: list[ToldTotal] = []
    risen_at: datetime | None = None
    for item, following in zip_longest(told, told[1:]):
        if (
            item.is_an_answer
            and following is not None
            and risen_at is not None
            and item.at - risen_at <= ANSWER_MAY_BE_OLD
            and item.total_minor < kept[-1].total_minor <= following.total_minor
        ):
            continue
        if item.total_minor > (kept[-1].total_minor if kept else 0):
            risen_at = item.at
        kept.append(item)
    return kept


def read_refunds(
    *,
    amount_minor: int,
    currency: str,
    totals: Iterable[ToldTotal],
    notices: Iterable[RefundNotice],
) -> RefundPicture:
    """What was returned, what is only started, and what cannot be said."""
    # Of one second only the largest total counts: Razorpay's times are whole seconds.
    totals = sorted(totals, key=lambda item: (item.at, item.total_minor))
    told = list({(item.at, item.is_an_answer): item for item in totals}.values())
    # At the very same moment the signed one first, as in the rest of its second.
    told.sort(key=lambda item: (item.at, item.is_an_answer, item.total_minor))
    told = _without_looks_of_that_second(told)
    by_refund: dict[str, list[RefundNotice]] = defaultdict(list)
    for notice in notices:
        by_refund[notice.refund_id].append(notice)
    refunds = [
        _refund(items, amount_minor=amount_minor, currency=currency)
        for _, items in sorted(by_refund.items())
    ]

    def together(kind: RefundKind) -> int:
        return sum(item.amount_minor for item in refunds if item.kind is kind)

    walk = _Walk(refunds, [0] * len(refunds))
    walk.follow(_without_old_answers(told), amount_minor)
    said = min(told[-1].total_minor, amount_minor) if told else None
    said_at = told[-1].at if told else None

    processed, started = together(RefundKind.PROCESSED), together(RefundKind.CREATED)
    unclear = sum(item.amount_minor for item in refunds if item.unclear is not None)
    reason = next((item.unclear for item in refunds if item.unclear is not None), None)
    if processed > amount_minor:
        # Which of them is wrong is not known.
        unclear, reason = amount_minor, UnclearReason.MORE_THAN_PAID

    # We know of an unnamed refund only from a total. So together they are never more than one.
    highest = max((min(item.total_minor, amount_minor) for item in told), default=0)
    unnamed = min(walk.unnamed, max(0, highest - processed))
    returned = min(processed + unnamed, amount_minor)
    # A total that is certainly from after a refund was processed has to contain it.
    must_contain = unnamed + sum(
        item.amount_minor
        for item in refunds
        if item.kind is RefundKind.PROCESSED
        and item.settled_at is not None
        and said_at is not None
        and item.settled_at + SECOND_OF_AN_EVENT <= said_at
    )
    missing = max(walk.lost, min(must_contain, amount_minor) - (said or 0) if told else 0)
    if missing > 0:
        returned = max(0, returned - missing)
        unclear, reason = unclear + missing, reason or UnclearReason.TOTAL_TOO_LOW

    # Doubt wins over "returned", and both over "started": no amount is named twice.
    unclear = min(unclear, amount_minor)
    returned = min(returned, amount_minor - unclear)
    started = min(started, amount_minor - unclear - returned)
    return RefundPicture(
        returned_minor=returned,
        started_minor=started,
        unclear_minor=unclear,
        unclear_reason=reason,
        said_minor=said,
        said_at=said_at,
        is_refunded=returned == amount_minor > 0 and any(item.called_refunded for item in totals),
    )
