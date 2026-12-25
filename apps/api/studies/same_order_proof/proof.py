"""Rules, budget, masking and verdict of the same-order proof (M1). No network in this file.

Plan and result: docs/product/SAME-ORDER-PROOF.md.
"""

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

HERE: Final = Path(__file__).resolve().parent
EVIDENCE: Final = HERE / "evidence"
STATE: Final = HERE / ".local"
MAX_ORDERS: Final = 5  # Owner's limit. A payment link makes its own order and counts too.
AMOUNT_MINOR: Final = 10_000

_ID = re.compile(r"\b((?:pay|order|plink|rfnd)_)([A-Za-z0-9]{6,})\b")
_ORDER_FIELDS = (
    "id",
    "status",
    "amount",
    "amount_paid",
    "amount_due",
    "currency",
    "attempts",
    "created_at",
)
_PAYMENT_FIELDS = (
    "id",
    "order_id",
    "status",
    "captured",
    "amount",
    "currency",
    "method",
    "bank",
    "wallet",
    "created_at",
    "late_authorized",
    "amount_refunded",
    "refund_status",
    "error_code",
    "error_source",
    "error_step",
    "error_reason",
)


class ProofStop(RuntimeError):
    """The proof must not go on."""


class Answer(StrEnum):
    YES = "yes"
    NO = "no"
    NOT_OBSERVED = "not_observed"


def mask(value: str) -> str:
    """Keep the kind and the last six characters of every Razorpay ID in a text."""
    return _ID.sub(lambda found: f"{found[1]}***{found[2][-6:]}", value)


def _keep(raw: Mapping[str, Any], fields: Iterable[str]) -> dict[str, Any]:
    """Only named fields. Contact, e-mail, card, UPI address and notes never get this far."""
    kept = {name: raw[name] for name in fields if raw.get(name) is not None}
    return {name: mask(item) if isinstance(item, str) else item for name, item in kept.items()}


def masked_order(raw: Mapping[str, Any]) -> dict[str, Any]:
    return _keep(raw, _ORDER_FIELDS)


def masked_payments(raw: Mapping[str, Any]) -> list[dict[str, Any]]:
    payments = [_keep(item, _PAYMENT_FIELDS) for item in raw["items"]]
    return sorted(payments, key=lambda item: (item.get("created_at", 0), item["id"]))


class Log:
    """An append-only list of what happened. Full order IDs stay in a folder Git ignores."""

    def __init__(self, evidence: Path = EVIDENCE, state: Path = STATE) -> None:
        self._events = evidence / "events.jsonl"
        self._orders = state / "orders.json"

    def events(self) -> list[dict[str, Any]]:
        if not self._events.exists():
            return []
        return [json.loads(line) for line in self._events.read_text("utf-8").splitlines() if line]

    def add(self, kind: str, **facts: Any) -> dict[str, Any]:
        event = {"at": datetime.now(UTC).isoformat(timespec="seconds"), "kind": kind, **facts}
        self._events.parent.mkdir(parents=True, exist_ok=True)
        with self._events.open("a", encoding="utf-8", newline="\n") as file:
            file.write(mask(json.dumps(event, ensure_ascii=False, sort_keys=True)) + "\n")
        return event

    def orders(self) -> dict[str, str]:
        if not self._orders.exists():
            return {}
        return dict(json.loads(self._orders.read_text("utf-8")))

    def remember_order(self, label: str, order_id: str) -> None:
        self._orders.parent.mkdir(parents=True, exist_ok=True)
        self._orders.write_text(json.dumps({**self.orders(), label: order_id}), "utf-8")

    def refuse_when_stopped(self) -> None:
        for event in self.events():
            if event["kind"] == "stopped":
                raise ProofStop(f"The proof was stopped: {event['why']}")

    def reserve_order(self, label: str, operation: str) -> None:
        """Count a creation BEFORE it is sent, so a lost answer still uses the budget."""
        self.refuse_when_stopped()
        used = [event for event in self.events() if event["kind"] == "creation_requested"]
        if label in {event["label"] for event in used}:
            raise ProofStop(f"The label {label!r} is already used")
        if len(used) >= MAX_ORDERS:
            raise ProofStop(f"The limit of {MAX_ORDERS} Test Mode orders is reached")
        self.add("creation_requested", label=label, operation=operation, number=len(used) + 1)


def stop_reason(payments: Iterable[Mapping[str, Any]]) -> str | None:
    taken = [payment for payment in payments if payment.get("captured") is True]
    if len(taken) > 1:
        return "two captured payments on one order"
    return None


@dataclass(frozen=True)
class Verdict:
    answers: dict[str, Answer]
    result: str


def _last_reads(events: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {event["label"]: event for event in events if event["kind"] == "read"}


def judge(events: list[dict[str, Any]]) -> Verdict:
    """Say only what was seen. What nobody looked at is 'not_observed', never 'no'."""
    reads = _last_reads(events)
    resumed = other_session = other_method = Answer.NOT_OBSERVED
    single = paid_closed = held = Answer.NOT_OBSERVED

    for label, read in reads.items():
        failed = [item for item in read["payments"] if item["status"] == "failed"]
        captured = [item for item in read["payments"] if item.get("captured") is True]
        mine = [event for event in events if event.get("label") == label]
        if len(captured) > 1:
            single = Answer.NO
        elif captured and single is Answer.NOT_OBSERVED:
            single = Answer.YES
        if read["order"]["status"] == "attempted" and any(
            item["status"] == "authorized" for item in read["payments"]
        ):
            held = Answer.YES
        if read["order"]["status"] == "paid" and failed and len(captured) == 1:
            resumed = Answer.YES
            if {item.get("method") for item in failed} != {captured[0].get("method")}:
                other_method = Answer.YES
            sessions = {
                event["payment"]: event["session"]
                for event in mine
                if event["kind"] == "browser" and event.get("payment")
            }
            before = {sessions.get(item["id"]) for item in failed} - {None}
            after = sessions.get(captured[0]["id"])
            if before and after and after not in before:
                other_session = Answer.YES
        paid_at = next(
            (
                index
                for index, event in enumerate(mine)
                if event["kind"] == "read" and event["order"]["status"] == "paid"
            ),
            None,
        )
        if paid_at is not None:
            later = mine[paid_at + 1 :]
            tried = [
                index
                for index, event in enumerate(later)
                if event["kind"] == "browser" and event["event"] == "opened"
            ]
            if tried and any(event["kind"] == "read" for event in later[tried[0] :]):
                paid_closed = Answer.YES if len(captured) == 1 else Answer.NO

    links = [event for event in events if event["kind"] == "link_read"]
    own_order = Answer.NOT_OBSERVED
    if links and links[-1].get("order_id"):
        own_order = Answer.NO if links[-1]["same_as_original"] else Answer.YES

    answers = {
        "a failed order was paid later": resumed,
        "the payment came from another browser session": other_session,
        "the customer could switch the method": other_method,
        "never two captured payments on one order": single,
        "a paid order took no second payment": paid_closed,
        "an authorised payment stayed uncaptured": held,
        "a payment link has its own order": own_order,
    }
    needed = (resumed, other_session, single, paid_closed)
    if any(event["kind"] == "stopped" for event in events) or Answer.NO in needed:
        result = "stop"
    elif all(answer is Answer.YES for answer in needed):
        result = "works_in_test_mode"
    else:
        result = "incomplete"
    return Verdict(answers, result)
