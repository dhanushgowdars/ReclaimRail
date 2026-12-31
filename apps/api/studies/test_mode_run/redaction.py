"""Turns an event or an answer of Razorpay into a redacted copy. No network, no file.

**A redacted copy is not the signed original.** Its bytes are different, so no signature fits it
any more. Whether the original was genuine is checked before, over the exact bytes, and stands
beside the copy as a statement of this tool (`capture.py`).

Only fields on the lists below are copied. Of every other field the copy says that it was there and
not what it held. Names of Razorpay's objects keep their kind and their last six characters, so
that two copies can still be compared.
"""

import re
from collections.abc import Callable, Mapping
from typing import Any, Final

_KINDS: Final = "pay|order|plink|rfnd|inv|acc|cust|token|disp"
_ID: Final = re.compile(rf"\b((?:{_KINDS})_)([A-Za-z0-9]{{8,40}})\b")
_WORD: Final = re.compile(r"[A-Za-z0-9_.:-]{1,80}")
_UUID: Final = re.compile(r"[0-9a-f]{8}(-?[0-9a-f]{4}){3}-?[0-9a-f]{12}", re.IGNORECASE)
_OUR_REFERENCE: Final = re.compile(r"rr_[0-9a-f]{32}")
_SHOP_NUMBER: Final = re.compile(r"A-\d{1,9}")
_CHANNELS: Final = re.compile(r"(sms|email)(,(sms|email))*")
# Our own text on a link, and the short forms Razorpay may put in its place.
_DESCRIPTION: Final = re.compile(
    rf"ReclaimRail recovery for payment pay_[A-Za-z0-9]{{8,40}}|#?(?:{_KINDS})_[A-Za-z0-9]{{8,40}}"
)
# How a payment names the link it was made on: "#" and the number of the link without "plink_"
# (from Razorpay's documentation, not seen yet). Capital and small letters must both be there, so no
# phone number and no word in one kind of letters fits.
_LINK_NUMBER: Final = re.compile(r"#(?=[^a-z]*[a-z])(?=[^A-Z]*[A-Z])([A-Za-z0-9]{14})")
REMOVED: Final = "[there, not copied]"
# Gives the full name of an object its label, for example L1.
Labels = Callable[[str], str | None]

NUMBERS: Final = {
    *("amount", "amount_due", "amount_paid", "amount_refunded", "amount_captured", "base_amount"),
    *("attempts", "created_at", "updated_at", "expire_by", "expired_at", "cancelled_at"),
    *("paid_at", "captured_at"),
}
FLAGS: Final = {"captured", "late_authorized", "accept_partial", "reminder_enable"}
IDS: Final = {"id", "order_id", "payment_id", "invoice_id", "plink_id", "payment_link_id"}
# Short fixed words of Razorpay. A sentence never fits, so nothing that a person wrote gets in.
WORDS: Final = {
    *("entity", "status", "currency", "method", "refund_status", "speed_requested"),
    *("error_code", "error_source", "error_step", "error_reason", "speed_processed"),
}
NOTES: Final = {
    "purchase_id": _SHOP_NUMBER,
    "recovery_action_id": _UUID,
    "recovery_case_id": _UUID,
    "recovery_contact": _CHANNELS,
    "reclaimrail_run_id": _UUID,
}
OBJECTS: Final = ("payment", "order", "refund", "payment_link", "invoice")


def short(name: str) -> str:
    """The kind and the last six characters."""
    return _ID.sub(lambda found: f"{found[1]}***{found[2][-6:]}", name)


def _notes(notes: Any) -> Any:
    """Which of our own notes are there. An empty list is what Razorpay sends without notes."""
    if not notes:
        return []
    if not isinstance(notes, Mapping):
        return REMOVED
    kept: dict[str, Any] = {
        name: notes[name]
        if isinstance(notes[name], str) and form.fullmatch(notes[name])
        else REMOVED
        for name, form in NOTES.items()
        if name in notes
    }
    if others := len(notes) - len(kept):
        # Not their names: a shop can write anything there.
        kept["other notes, not copied"] = others
    return kept


def _one(name: str, item: Any) -> Any:
    if item is None or item == "":
        return item
    if name == "notes":
        return _notes(item)
    if name in NUMBERS and isinstance(item, int):
        return item
    if name in FLAGS and isinstance(item, bool):
        return item
    if isinstance(item, str):
        if name in IDS and _ID.fullmatch(item):
            return short(item)
        if name in WORDS and _WORD.fullmatch(item) and not re.search(r"\d{4}", item):
            return item
        if name == "reference_id" and _OUR_REFERENCE.fullmatch(item):
            return item
        if name == "description" and _DESCRIPTION.fullmatch(item):
            return short(item)
    return REMOVED


def _link_of(raw: Mapping[str, Any], labels: Labels | None) -> str | None:
    """The label of the link that a payment names in its description, and no character of the text.
    So a text that only looks like such a number does not get into the copy either."""
    text = raw.get("description")
    found = _LINK_NUMBER.fullmatch(text) if isinstance(text, str) else None
    if labels is None or found is None or not str(raw.get("id", "")).startswith("pay_"):
        return None
    label = labels(f"plink_{found[1]}")
    return label and f"#{label}"


def entity(raw: Any, labels: Labels | None = None) -> Any:
    """One object of Razorpay. Fields that are not known here are named together at the end."""
    if not isinstance(raw, Mapping):
        return None if raw is None else REMOVED
    known = NUMBERS | FLAGS | IDS | WORDS | {"notes", "reference_id", "description"}
    kept = {name: _one(name, raw[name]) for name in sorted(known & set(raw))}
    if link := _link_of(raw, labels):
        kept["description"] = link
    if "payments" in raw:
        payments = raw["payments"]
        listed = payments if isinstance(payments, list) else [payments] if payments else []
        kept["payments"] = [entity(each) for each in listed] if listed else payments and REMOVED
    others = [
        name
        for name in raw
        if name not in known and name != "payments" and raw[name] not in (None, "", [], {})
    ]
    kept["other fields, not copied"] = sorted(
        name for name in others if re.fullmatch(r"[a-z_]{1,40}", str(name))
    )
    return kept


def event(raw: Mapping[str, Any], labels: Labels | None = None) -> dict[str, Any]:
    """The redacted copy of one event."""
    payload = raw.get("payload")
    payload = payload if isinstance(payload, Mapping) else {}
    return {
        "event": _one("status", raw.get("event")),
        "created_at": _one("created_at", raw.get("created_at")),
        "payload": {
            name: entity(payload[name].get("entity"), labels)
            for name in OBJECTS
            if isinstance(payload.get(name), Mapping)
        },
    }


def answer(raw: Any, labels: Labels | None = None) -> Any:
    """The redacted copy of one answer of the API: one object, or a list of them."""
    if isinstance(raw, Mapping) and isinstance(raw.get("items"), list):
        return {"items": [entity(each, labels) for each in raw["items"]]}
    return entity(raw, labels)
