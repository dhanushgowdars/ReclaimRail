"""Read the few notes ReclaimRail uses. Every other note may hold customer details."""

from collections.abc import Mapping
from uuid import UUID

from app.core.config import get_settings

RECOVERY_ACTION_NOTE_KEY = "recovery_action_id"
MAXIMUM_REFERENCE_LENGTH = 128


def _reference(value: object) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    text = " ".join(str(value).split())
    return text if 0 < len(text) <= MAXIMUM_REFERENCE_LENGTH else None


def keep_reference_notes(notes: object) -> dict[str, str]:
    """Drop every note except the shop's purchase number and our own marker.

    Razorpay sends an empty list when there are no notes.
    """
    if not isinstance(notes, Mapping):
        return {}
    kept: dict[str, str] = {}
    for key in (get_settings().merchant_purchase_note_key, RECOVERY_ACTION_NOTE_KEY):
        reference = _reference(notes.get(key))
        if reference is not None:
            kept[key] = reference
    return kept


def merchant_reference(notes: Mapping[str, str], *, receipt: str | None = None) -> str | None:
    settings = get_settings()
    reference = _reference(notes.get(settings.merchant_purchase_note_key))
    if reference is None and settings.merchant_purchase_from_receipt:
        reference = _reference(receipt)
    return reference


def recovery_action_id(notes: Mapping[str, str]) -> UUID | None:
    try:
        return UUID(notes[RECOVERY_ACTION_NOTE_KEY])
    except (KeyError, ValueError):
        return None
