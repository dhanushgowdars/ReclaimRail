"""Could an AI reading have settled a pause that only language caused? A measurement.

Nothing in the product calls this to end a pause, and no result of it may. It exists so that the
question can be answered with numbers before anybody decides (DEC-113).
"""

from collections.abc import Sequence
from enum import StrEnum

from app.domain.customer_messages.claims import (
    Caution,
    Certainty,
    CheckedClaim,
    MessageReading,
    PauseKind,
    caution_for,
    pause_kind,
)


class ShadowAnswer(StrEnum):
    # The pause has another reason, or contact has ended. No reading may touch it.
    NOT_ALLOWED = "not_allowed"
    NO_READING = "no_reading"
    # The AI itself asks for a person: not all understood, a claim about money, a stop, a doubt.
    STILL_NEEDS_A_PERSON = "still_needs_a_person"
    # The written rules saw a claim that the AI left out.
    RULES_SAW_MORE = "rules_saw_more"
    COULD_SETTLE = "could_settle"


def shadow_answer(
    *,
    rules: Caution,
    seen_by_rules: MessageReading,
    reading: MessageReading | None,
    checked: Sequence[CheckedClaim],
) -> ShadowAnswer | None:
    """None: the rules did not pause anything."""
    kind = pause_kind(contact_stopped=rules.stop_contact, review=rules.review)
    if kind is None:
        return None
    if kind is not PauseKind.LANGUAGE_ONLY:
        return ShadowAnswer.NOT_ALLOWED
    if reading is None:
        return ShadowAnswer.NO_READING
    caution = caution_for(reading, checked)
    if (
        caution.review
        or caution.stop_contact
        or any(claim.certainty is Certainty.UNSURE for claim in reading.claims)
    ):
        return ShadowAnswer.STILL_NEEDS_A_PERSON
    if {claim.kind for claim in seen_by_rules.claims} - {claim.kind for claim in reading.claims}:
        return ShadowAnswer.RULES_SAW_MORE
    return ShadowAnswer.COULD_SETTLE
