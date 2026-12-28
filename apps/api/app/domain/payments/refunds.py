"""How much of a payment was really returned. The rules stand in docs/contracts.md, section 45.

A refund counts only when Razorpay processed it, and it can still fail afterwards. Everything that
was ever said about a payment goes in, and the time of the event decides, never the order of
arrival. So the answer is always the same, however often and in whatever order events come.
"""

from collections import defaultdict
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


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


class UnclearReason(StrEnum):
    """Why nobody can say what was returned. A person looks."""

    PROCESSED_AND_FAILED = "processed_and_failed"
    REFUND_DOES_NOT_FIT = "refund_does_not_fit"
    MORE_THAN_PAID = "more_than_paid"
    TOTAL_LOWERED = "total_lowered"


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
    return _Refund(largest, kind, None, since)


def read_refunds(
    *,
    amount_minor: int,
    currency: str,
    totals: Iterable[ToldTotal],
    notices: Iterable[RefundNotice],
) -> RefundPicture:
    """What was returned, what is only started, and what cannot be said."""
    # In one second the larger total counts: Razorpay's times are whole seconds.
    told = sorted(totals, key=lambda item: (item.at, item.total_minor))
    by_refund: dict[str, list[RefundNotice]] = defaultdict(list)
    for notice in notices:
        by_refund[notice.refund_id].append(notice)
    refunds = [
        _refund(items, amount_minor=amount_minor, currency=currency)
        for _, items in sorted(by_refund.items())
    ]

    def together(kind: RefundKind) -> int:
        return sum(item.amount_minor for item in refunds if item.kind is kind)

    said = min(told[-1].total_minor, amount_minor) if told else 0
    processed, started = together(RefundKind.PROCESSED), together(RefundKind.CREATED)
    unclear = sum(item.amount_minor for item in refunds if item.unclear is not None)
    reason = next((item.unclear for item in refunds if item.unclear is not None), None)

    # What was returned before the first refund that we know. Never so much that this refund
    # would not fit any more: then the total was already told with it.
    earlier = 0
    if refunds:
        first = min(item.known_since for item in refunds)
        before = [item.total_minor for item in told if item.at < first]
        room = amount_minor - max(item.amount_minor for item in refunds)
        earlier = min(before[-1], room) if before else 0
    # The rest of the total belongs to refunds that nobody told us about. A refund that we know
    # explains its part, also when it is only started or failed: when Razorpay raises and lowers
    # the total is not documented.
    unexplained = max(0, said - earlier - sum(item.amount_minor for item in refunds))
    returned = earlier + processed + unexplained

    if processed > amount_minor:
        # Which of them is wrong is not known.
        unclear, reason = amount_minor, UnclearReason.MORE_THAN_PAID
    highest = max((min(item.total_minor, amount_minor) for item in told), default=0)
    lowered = highest - said - together(RefundKind.FAILED)
    if lowered > 0:
        # No refund that we know explains why the total went down.
        returned = min(returned, said)
        if lowered > unclear:
            unclear, reason = lowered, reason or UnclearReason.TOTAL_LOWERED

    # Doubt wins over "returned", and both over "started": no amount is named twice.
    unclear = min(unclear, amount_minor)
    returned = min(returned, amount_minor - unclear)
    started = min(started, amount_minor - unclear - returned)
    return RefundPicture(
        returned_minor=returned,
        started_minor=started,
        unclear_minor=unclear,
        unclear_reason=reason,
        said_minor=said if told else None,
        said_at=told[-1].at if told else None,
        is_refunded=returned == amount_minor > 0 and any(item.called_refunded for item in told),
    )
