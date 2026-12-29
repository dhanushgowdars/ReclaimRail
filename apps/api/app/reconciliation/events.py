"""What the raw events say, read from their stored JSON and from nothing else."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final
from uuid import UUID

ASKED_BY_US: Final = "razorpay_api_verification"
# Our own marker in the notes of a payment on one of our links.
ACTION_NOTE: Final = "recovery_action_id"

STATUS_OF_EVENT: Final[Mapping[str, frozenset[str]]] = {
    "payment.authorized": frozenset({"authorized"}),
    "payment.captured": frozenset({"captured"}),
    "payment.failed": frozenset({"failed"}),
    "payment.refunded": frozenset({"refunded"}),
    "refund.created": frozenset({"captured", "refunded"}),
    "refund.processed": frozenset({"captured", "refunded"}),
    "refund.failed": frozenset({"captured", "refunded"}),
}
LINK_EVENTS: Final = frozenset({"created", "partially_paid", "paid", "expired", "cancelled"})
# What the refund inside an event may not say, because the event itself says the opposite.
AGAINST_THE_EVENT: Final[Mapping[str, frozenset[str]]] = {
    "created": frozenset(),
    "processed": frozenset({"pending", "failed"}),
    "failed": frozenset({"pending", "processed"}),
}


@dataclass(frozen=True, slots=True)
class RawEvent:
    """One row of ``webhook_events``."""

    id: UUID
    name: str
    kind: str
    payload: Mapping[str, Any]
    status: str
    heard_at: datetime


@dataclass(frozen=True, slots=True)
class RefundWord:
    refund_id: str
    kind: str
    amount: int
    currency: str
    made_at: datetime
    happened_at: datetime
    against_itself: bool


@dataclass(frozen=True, slots=True)
class PaymentWord:
    """One event about one payment."""

    event: RawEvent
    payment_id: str
    order_id: str | None
    account_id: str | None
    amount: int
    currency: str
    status: str
    started_at: datetime
    # When it was so. An answer to our own question names only the start of the payment.
    at: datetime
    asked: bool
    # All that was given back so far, as the payment itself says it.
    total: int | None
    refund: RefundWord | None
    action_id: UUID | None

    @property
    def money_came(self) -> bool:
        return self.status in ("captured", "refunded")


@dataclass(frozen=True, slots=True)
class LinkWord:
    """One event about one payment link."""

    event: RawEvent
    link_id: str
    account_id: str | None
    order_id: str | None
    status: str
    amount: int
    amount_paid: int
    currency: str
    payment_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Unreadable:
    """An event about money that contradicts itself or lacks what it must name."""

    event: RawEvent
    payment_id: str | None
    link_id: str | None


Word = PaymentWord | LinkWord | Unreadable


def _entity(payload: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    parts = payload.get("payload")
    part = parts.get(name) if isinstance(parts, Mapping) else None
    entity = part.get("entity") if isinstance(part, Mapping) else None
    return entity if isinstance(entity, Mapping) else {}


def _text(value: object) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def _must_text(value: object) -> str:
    text = _text(value)
    if text is None:
        raise ValueError("A text is missing")
    return text


def _minor(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("An amount is a whole number of the smallest unit")
    return value


def _moment(value: object) -> datetime:
    return datetime.fromtimestamp(_minor(value), tz=UTC)


def _action(notes: object) -> UUID | None:
    try:
        return UUID(str(notes[ACTION_NOTE]).strip()) if isinstance(notes, Mapping) else None
    except (KeyError, ValueError):
        return None


def _refund(event: RawEvent, payment_id: str, happened_at: datetime) -> RefundWord | None:
    family, _, kind = event.kind.partition(".")
    if family != "refund":
        return None
    entity = _entity(event.payload, "refund")
    if not entity and kind == "processed":
        # Then only the total on the payment tells what was given back.
        return None
    if _must_text(entity.get("payment_id")) != payment_id or not _minor(entity.get("amount")):
        raise ValueError("The refund does not belong to the payment")
    made = entity.get("created_at")
    return RefundWord(
        refund_id=_must_text(entity.get("id")),
        kind=kind,
        amount=_minor(entity.get("amount")),
        currency=_must_text(entity.get("currency")).upper(),
        made_at=happened_at if made is None else _moment(made),
        happened_at=happened_at,
        against_itself=_text(entity.get("status")) in AGAINST_THE_EVENT[kind],
    )


def _payment(event: RawEvent) -> PaymentWord:
    entity = _entity(event.payload, "payment")
    status = _must_text(entity.get("status"))
    if status not in STATUS_OF_EVENT[event.kind]:
        raise ValueError("The event and its payment do not say the same")
    amount = _minor(entity.get("amount"))
    asked = event.payload.get("reclaimrail_evidence_source") == ASKED_BY_US
    happened_at = _moment(event.payload.get("created_at"))
    started = entity.get("created_at")
    total = entity.get("amount_refunded")
    if total is not None and _minor(total) > amount:
        raise ValueError("More was given back than was paid")
    payment_id = _must_text(entity.get("id"))
    return PaymentWord(
        event=event,
        payment_id=payment_id,
        order_id=_text(entity.get("order_id")),
        account_id=_text(event.payload.get("account_id")),
        amount=amount,
        currency=_must_text(entity.get("currency")).upper(),
        status=status,
        started_at=happened_at if started is None else _moment(started),
        at=event.heard_at if asked else happened_at,
        asked=asked,
        total=(amount if status == "refunded" else None if total is None else _minor(total)),
        refund=_refund(event, payment_id, happened_at),
        action_id=_action(entity.get("notes")),
    )


def _link(event: RawEvent) -> LinkWord:
    entity = _entity(event.payload, "payment_link")
    status = _must_text(entity.get("status"))
    if status != event.kind.partition(".")[2]:
        raise ValueError("The event and its link do not say the same")
    listed = entity.get("payments")
    listed = listed if isinstance(listed, list) else []
    named = [item.get("payment_id") for item in listed if isinstance(item, Mapping)]
    named.append(_entity(event.payload, "payment").get("id"))
    return LinkWord(
        event=event,
        link_id=_must_text(entity.get("id")),
        account_id=_text(event.payload.get("account_id")),
        order_id=_text(entity.get("order_id")),
        status=status,
        amount=_minor(entity.get("amount")),
        amount_paid=_minor(entity.get("amount_paid") or 0),
        currency=_must_text(entity.get("currency")).upper(),
        payment_ids=tuple(sorted({text for item in named if (text := _text(item))})),
    )


def read_event(event: RawEvent) -> Word | None:
    """What one event says. None: it is not about a payment, a refund or a link."""
    family, _, kind = event.kind.partition(".")
    is_link = family == "payment_link" and kind in LINK_EVENTS
    if not is_link and event.kind not in STATUS_OF_EVENT:
        return None
    try:
        if event.payload.get("event") != event.kind:
            raise ValueError("The stored kind is not the one in the event")
        return _link(event) if is_link else _payment(event)
    except (ValueError, OverflowError, OSError):
        return Unreadable(
            event,
            payment_id=_text(_entity(event.payload, "payment").get("id")),
            link_id=_text(_entity(event.payload, "payment_link").get("id")),
        )
