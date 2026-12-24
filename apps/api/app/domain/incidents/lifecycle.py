"""How long an outage counts, and when it is over.

The detector looks at time windows that have ended, so its newest evidence is always a little
old. An outage therefore counts for a short time after its last bad window. Silence is not
recovery: only good windows with enough payments show that the rail works again.
"""

from datetime import datetime
from enum import StrEnum
from typing import Final

# The window after the last bad one has to end and to be read. One missed window is allowed.
WINDOWS_AN_OUTAGE_COUNTS: Final = 2
# One good window can be luck. Recovery starts again after two in a row.
GOOD_WINDOWS_TO_RESUME: Final = 2


class IncidentEnd(StrEnum):
    RECOVERED = "recovered_in_good_windows"
    # Nobody showed that the rail recovered. There is only no evidence of an outage any more.
    EVIDENCE_TOO_OLD = "evidence_too_old"


def counts_until(
    *, window_start: datetime, window_end: datetime, detected_at: datetime
) -> datetime:
    """A drill or a notice names its own end, which lies after the moment it was recorded."""
    if window_end > detected_at:
        return window_end
    return window_end + WINDOWS_AN_OUTAGE_COUNTS * (window_end - window_start)
