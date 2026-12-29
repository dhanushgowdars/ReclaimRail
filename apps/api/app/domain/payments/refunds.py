"""How much of a payment was really returned. The rules stand in docs/contracts.md, section 45.

A refund counts only when Razorpay processed it, and it can still fail afterwards. Everything that
was ever said about a payment goes in, and the time of the event decides, never the order of
arrival. So the answer is always the same, however often and in whatever order events come.
"""

from collections import defaultdict
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import IntEnum, StrEnum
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


class _Leaves(IntEnum):
    """Why a refund is not in a total that is lower than the one before, the likeliest first."""

    FAILED_NOW = 0
    # The higher total was read after its time, and already had what came later.
    NOT_THERE_YET = 1
    FAILED = 2
    FAILED_LATER = 3
    STAYS = 4


@dataclass(slots=True)
class _Walk:
    """Follows the total on the payment through time and says which refund each step belongs to.

    When Razorpay raises the total, and whether it lowers it after a failure, is not documented. So
    both are accepted: a refund that we know explains one rise and, if it failed, one drop.
    """

    refunds: list[_Refund]
    # How much of the total is each refund, and since which total.
    inside: list[int]
    came_at: dict[int, datetime] = field(default_factory=dict)
    # How much of a failed refund has left the total already. It explains one drop, not two.
    left: dict[int, int] = field(default_factory=lambda: defaultdict(int))
    # Returned by refunds that nobody told us about.
    unnamed: int = 0
    # Was in the total and left it, and no refund failed.
    lost: int = 0

    def follow(self, told: list[ToldTotal], amount_minor: int) -> None:
        now = 0
        for place, item in enumerate(told):
            total = min(item.total_minor, amount_minor)
            earlier = [each.at for each in told[:place] if each.at < item.at]
            before = earlier[-1] if earlier else None
            if total > now:
                self._rise(total - now, item, before)
            elif total < now:
                self._drop(now - total, item, before)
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
            if part:
                self.came_at[place] = item.at
            self.inside[place] += part
            step -= part
        self.unnamed += step

    def _drop(self, step: int, item: ToldTotal, before: datetime | None) -> None:
        leaves = {place: self._leaves(place, item.at, before) for place in range(len(self.refunds))}
        for place in sorted(leaves, key=lambda each: leaves[each]):
            if leaves[place] is not _Leaves.STAYS:
                part = min(step, self.inside[place])
                self.inside[place] -= part
                if leaves[place] is not _Leaves.NOT_THERE_YET:
                    self.left[place] += part
                step -= part
        for place, why in leaves.items():
            if why is _Leaves.FAILED_NOW:
                step -= self._change_places(place, step)
        self.lost += step

    def _change_places(self, failed: int, step: int) -> int:
        """What failed at this moment was in the total until now. If it was not there for us, a
        rise that we gave to another refund a moment too early was its own (T-136)."""
        refund = self.refunds[failed]
        moved = 0
        for place, came_at in self.came_at.items():
            if place != failed and self._soon_after(refund, came_at):
                room = refund.amount_minor - self.inside[failed] - self.left[failed]
                part = max(0, min(step - moved, room, self.inside[place]))
                self.inside[place] -= part
                self.left[failed] += part
                moved += part
        return moved

    @staticmethod
    def _soon_after(refund: _Refund, at: datetime) -> list[datetime]:
        """What happened to a refund so soon after this total that the total may already have it."""
        times = refund.known_since, refund.processed_at
        return [time for time in times if time and at <= time <= at + EVENT_MAY_BE_LATER]

    def _leaves(self, place: int, at: datetime, before: datetime | None) -> _Leaves:
        """Whether a lower total belongs to this refund. Like a rise, it belongs first to the
        refund of its own moment."""
        refund = self.refunds[place]
        failed = refund.settled_at if refund.kind is RefundKind.FAILED else None
        if failed is not None and failed <= at and (before is None or before <= failed):
            return _Leaves.FAILED_NOW
        came_at = self.came_at.get(place)
        if came_at is not None and any(time > at for time in self._soon_after(refund, came_at)):
            return _Leaves.NOT_THERE_YET
        if failed is not None and failed > at:
            return _Leaves.FAILED_LATER
        if failed is not None or refund.unclear is not None:
            return _Leaves.FAILED
        return _Leaves.STAYS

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
    """An answer that is lower than the total told moments before only showed what was true
    before, if the total comes back up. Several such answers may follow each other, so the first
    total that cannot be one of them decides (T-122). Until there is one, the newest counts. An
    API that was behind may be behind again, so the time starts anew when the total is back."""
    kept: list[ToldTotal] = []
    risen_at: datetime | None = None
    was_behind = False
    for place, item in enumerate(told):
        highest = kept[-1].total_minor if kept else 0
        if item.total_minor < highest and risen_at is not None:
            old_until = risen_at + ANSWER_MAY_BE_OLD
            if item.is_an_answer and item.at <= old_until:
                decides = next(
                    (
                        later
                        for later in told[place + 1 :]
                        if not later.is_an_answer
                        or later.at > old_until
                        or later.total_minor >= highest
                    ),
                    None,
                )
                if decides is not None and decides.total_minor >= highest:
                    was_behind = True
                    continue
        if item.total_minor > highest or was_behind:
            risen_at, was_behind = item.at, False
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
