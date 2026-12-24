"""Read the few notes ReclaimRail uses. Every other note may hold customer details."""

from collections.abc import Mapping
from uuid import UUID

from app.core.config import get_settings
from app.domain.recovery.contact_permission import SUPPORTED_CHANNELS
from app.domain.recovery.models import RecoveryChannel

RECOVERY_ACTION_NOTE_KEY = "recovery_action_id"
MAXIMUM_REFERENCE_LENGTH = 128


def normalize_reference(value: object) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    text = " ".join(str(value).split())
    return text if 0 < len(text) <= MAXIMUM_REFERENCE_LENGTH else None


def keep_reference_notes(notes: object) -> dict[str, str]:
    """Keep the shop's purchase number, its contact permission and our own marker.

    Razorpay sends an empty list when there are no notes.
    """
    if not isinstance(notes, Mapping):
        return {}
    kept: dict[str, str] = {}
    for key in (get_settings().merchant_purchase_note_key, RECOVERY_ACTION_NOTE_KEY):
        reference = normalize_reference(notes.get(key))
        if reference is not None:
            kept[key] = reference
    channels = _channels(notes.get(get_settings().contact_permission_note_key))
    if channels:
        kept[get_settings().contact_permission_note_key] = ",".join(channels)
    return kept


def _channels(value: object) -> tuple[RecoveryChannel, ...]:
    named = {part.strip().casefold() for part in (normalize_reference(value) or "").split(",")}
    return tuple(channel for channel in SUPPORTED_CHANNELS if channel.value in named)


def contact_permission_channels(order_notes: Mapping[str, str]) -> tuple[RecoveryChannel, ...]:
    """The channels a shop says the customer agreed to.

    Only an order's notes count: the shop's server writes them. The notes of a payment
    can be written in the customer's browser.
    """
    return _channels(order_notes.get(get_settings().contact_permission_note_key))


def merchant_reference(notes: Mapping[str, str], *, receipt: str | None = None) -> str | None:
    """The shop's own purchase number, from the order's or payment's notes.

    A receipt is unique for every Razorpay order, so it never joins two orders.
    """
    settings = get_settings()
    reference = normalize_reference(notes.get(settings.merchant_purchase_note_key))
    if reference is None and settings.merchant_purchase_from_receipt:
        reference = normalize_reference(receipt)
    return reference


def recovery_action_id(notes: Mapping[str, str]) -> UUID | None:
    try:
        return UUID(notes[RECOVERY_ACTION_NOTE_KEY])
    except (KeyError, ValueError):
        return None
