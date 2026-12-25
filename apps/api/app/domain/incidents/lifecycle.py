"""How long an outage counts, when it is over, and in which steps recovery starts again.

The detector looks at time windows that have ended, so its newest evidence is always a little
old. An outage therefore counts for a short time after its last bad window. Silence is not
recovery: only good windows with enough payments show that the rail works again.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final

# The window after the last bad one has to end and to be read. One missed window is allowed.
WINDOWS_AN_OUTAGE_COUNTS: Final = 2
# One good window can be luck. Recovery starts again after two in a row. A provisional default
# (DEC-152): nobody has measured it with real traffic.
GOOD_WINDOWS_TO_RESUME: Final = 2
# The evidence is too old to count, but the end is not on record yet, so nobody knows whose turn
# it is. Recovery waits this much longer. After that a stopped detector holds nobody back.
UNRECORDED_END_WAIT: Final = timedelta(minutes=15)


class IncidentEnd(StrEnum):
    RECOVERED = "recovered_in_good_windows"
    # Nobody showed that the rail recovered. There is only no evidence of an outage any more.
    EVIDENCE_TOO_OLD = "evidence_too_old"
    DRILL_OVER = "drill_over"


class EvidenceKind(StrEnum):
    """Where an outage comes from. A drill must never look like a fact about Razorpay."""

    # Payments that Razorpay reported to us, in Test Mode or live.
    PROVIDER_EVENTS = "provider_events"
    # Payments made up by our own tests. They only ever concern made-up purchases.
    SIMULATED_EVENTS = "simulated_events"
    # Somebody pressed a button to practise.
    DRILL = "drill"
    # The record does not say. It is treated with care and never shown as provider evidence.
    UNVERIFIED = "unverified"


EVIDENCE_LABELS: Final = {
    EvidenceKind.PROVIDER_EVENTS: "Measured from payments that Razorpay reported",
    EvidenceKind.SIMULATED_EVENTS: "SIMULATED: measured from made-up payments",
    EvidenceKind.DRILL: "DRILL: started by a person, not provider evidence",
    EvidenceKind.UNVERIFIED: "Source not recorded, not provider evidence",
}


class IncidentEventKind(StrEnum):
    OPENED = "opened"
    SEEN_AGAIN = "seen_again"
    # A window that ended before the newest one we know. It changes nothing about today.
    OLDER_WINDOW = "older_window"
    GOOD_WINDOW = "good_window"
    UNCLEAR_WINDOW = "unclear_window"
    ENDED = "ended"
    RESUMPTION_PLANNED = "resumption_planned"
    JOINED_RESUMPTION = "joined_resumption"


class RecoveryEffect(StrEnum):
    PAUSES = "pauses_recovery"
    KEEPS_PAUSING = "keeps_pausing_recovery"
    RESUMES_IN_STEPS = "resumes_recovery_in_steps"
    # Too small to pause anything, or nothing was waiting.
    CONTINUES = "recovery_continues"


def counts_until(
    *, window_start: datetime, window_end: datetime, detected_at: datetime
) -> datetime:
    """A drill or a notice names its own end, which lies after the moment it was recorded."""
    if window_end > detected_at:
        return window_end
    return window_end + WINDOWS_AN_OUTAGE_COUNTS * (window_end - window_start)


@dataclass(frozen=True, slots=True)
class LifecyclePolicy:
    """Starting values, not measured ones. Settings can change them within safe limits."""

    good_windows_to_resume: int = GOOD_WINDOWS_TO_RESUME
    # The first step is small: it shows whether payments work before more customers are asked.
    first_step: int = 5
    largest_step: int = 100
    # Longer than one window and one pass, so that a new bad window is seen before the next step.
    step_every: timedelta = timedelta(minutes=10)

    def __post_init__(self) -> None:
        if self.good_windows_to_resume < 2:
            raise ValueError("One good window can be luck")
        if not 1 <= self.first_step <= self.largest_step:
            raise ValueError("The first step must hold a case and not be the largest")
        if self.step_every <= timedelta(0):
            raise ValueError("Steps need time between them")

    def size_of(self, step: int) -> int:
        size = self.first_step
        for _ in range(step):
            if size >= self.largest_step:
                break
            size *= 2
        return min(size, self.largest_step)

    def step_of(self, position: int) -> int:
        """Which step the case at this place in the queue belongs to. Both count from 0."""
        step, last = 0, self.first_step
        while position >= last:
            step += 1
            last += self.size_of(step)
        return step

    def release_at(self, ended_at: datetime, step: int) -> datetime:
        return ended_at + step * self.step_every


DEFAULT_LIFECYCLE_POLICY: Final = LifecyclePolicy()
