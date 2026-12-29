"""What the product does with one message, by its own rules. Nothing is stored or sent."""

from enum import StrEnum
from typing import Final

from app.domain.customer_messages.baseline import read_by_rules
from app.domain.customer_messages.claims import (
    ClaimKind,
    MessageReading,
    PauseKind,
    caution_for,
    check_claim,
    pause_kind,
    validate_reading,
)
from app.domain.customer_messages.redaction import redact_message
from app.evaluation.messages.dataset import Situation
from app.evaluation.messages.situations import (
    ACCOUNT_ID,
    PURCHASE_ID,
    READ_AT,
    SENT_AT,
    facts_for,
)


class Heard(StrEnum):
    # The rules ended contact at once.
    ENDED = "contact_ended"
    # Contact for this purchase waits until a person has read the message. No clock ends that.
    # Another purchase of the same person is not held back (T-123, open).
    WAITS_FOR_A_PERSON = "waits_for_a_person"
    # The same, because the rules did not understand the words. After a day the message moves up in
    # the queue. Contact for this purchase waits on: ``test_unread_message_waits_integration.py``.
    WAITS_NOT_UNDERSTOOD = "waits_for_a_person_not_understood"
    # Contact goes on as if nothing had been said.
    GOES_ON = "contact_goes_on"


HELD: Final = frozenset({Heard.WAITS_FOR_A_PERSON, Heard.WAITS_NOT_UNDERSTOOD})


def heard_by_rules(text: str) -> Heard:
    """The same steps as in ``customer_message_service``, for a payment that failed."""
    clean = redact_message(text).text
    reading = validate_reading(clean, read_by_rules(clean))
    caution = caution_for(
        reading,
        [
            check_claim(
                claim,
                facts_for(Situation.FAILED),
                account_id=ACCOUNT_ID,
                purchase_ids=frozenset({PURCHASE_ID}),
                sent_at=SENT_AT,
                checked_at=READ_AT,
            )
            for claim in reading.claims
        ],
    )
    if caution.stop_contact:
        return Heard.ENDED
    kind = pause_kind(contact_stopped=False, review=caution.review)
    if kind is None:
        return Heard.GOES_ON
    return (
        Heard.WAITS_NOT_UNDERSTOOD if kind is PauseKind.LANGUAGE_ONLY else Heard.WAITS_FOR_A_PERSON
    )


class Noticed(StrEnum):
    """What a reading of a model saw. It has no effect on contact."""

    STOP = "saw_a_stop"
    NOTHING = "saw_no_stop"
    NO_ANSWER = "gave_no_answer"


def noticed_in(reading: MessageReading | None) -> Noticed:
    if reading is None:
        return Noticed.NO_ANSWER
    kinds = {claim.kind for claim in reading.claims}
    return Noticed.STOP if ClaimKind.STOP_CONTACT in kinds else Noticed.NOTHING
