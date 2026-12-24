"""Decide whether one customer may be contacted, from the recorded yes and no answers."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from app.domain.recovery.models import RecoveryChannel

SUPPORTED_CHANNELS: Final = (RecoveryChannel.SMS, RecoveryChannel.EMAIL)


class ContactRefusal(StrEnum):
    NOT_GIVEN = "permission_missing"
    WITHDRAWN = "permission_withdrawn"
    # A "stop" exists that cannot be matched to this person, or the person is unknown.
    CANNOT_CHECK = "permission_cannot_be_checked"


@dataclass(frozen=True, slots=True)
class ContactAnswer:
    """One recorded answer. ``channel`` None means every channel."""

    granted: bool
    from_shop: bool
    channel: RecoveryChannel | None = None

    def covers(self, channel: RecoveryChannel) -> bool:
        return self.channel is None or self.channel is channel


def _latest_state(answers: Sequence[ContactAnswer], channel: RecoveryChannel) -> bool | None:
    """The answer that counts. A shop's order note never overrules an earlier no."""
    state: bool | None = None
    for answer in answers:
        if not answer.covers(channel):
            continue
        if answer.granted and answer.from_shop and state is False:
            continue
        state = answer.granted
    return state


def contact_refusal(
    channel: RecoveryChannel,
    *,
    purchase_answers: Sequence[ContactAnswer],
    person_answers: Iterable[Sequence[ContactAnswer]] = (),
) -> ContactRefusal | None:
    """None when contact is allowed. Answers are given oldest first.

    The yes must cover this purchase. A person's no covers every purchase, and it ends
    only when someone records that this person asked to be contacted again.
    """
    if any(_latest_state(answers, channel) is False for answers in person_answers):
        return ContactRefusal.WITHDRAWN
    state = _latest_state(purchase_answers, channel)
    if state is None:
        return ContactRefusal.NOT_GIVEN
    return None if state else ContactRefusal.WITHDRAWN
