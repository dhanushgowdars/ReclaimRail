"""The simulated Razorpay names the end of a link, as it was asked for.

It always closed its links at that end, but never said so in an answer. Since `DEC-278` the product
uses no link whose end Razorpay does not name. ``reclaimrail.py`` belongs to the locked measuring
code and stays as it is, so the missing part of the answer is added from here.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from unittest.mock import patch

from app.integrations.razorpay.payment_links import (
    RazorpayPaymentLink,
    RazorpayPaymentLinkRequest,
)
from app.simulation import reclaimrail as adapter
from app.simulation.tools import LinkView

# The original, also while it is replaced below.
_Links = adapter._Links


@dataclass(slots=True)
class LinksThatEnd(_Links):
    ends: dict[str, datetime | None] = field(default_factory=dict)

    def _view(self, link: LinkView) -> RazorpayPaymentLink:
        view = _Links._view(self, link)
        return view.model_copy(update={"provider_expires_at": self.ends.get(link.reference)})

    async def create_payment_link(self, request: RazorpayPaymentLinkRequest) -> RazorpayPaymentLink:
        # Kept before the request: the answer may be lost although the link was made.
        # Razorpay counts in whole seconds.
        end = request.expire_by
        self.ends[request.reference_id] = end and end.replace(microsecond=0)
        return await _Links.create_payment_link(self, request)


@contextmanager
def links_that_end(ends: dict[str, datetime | None] | None = None) -> Iterator[None]:
    """While this is open, every link of the player of ReclaimRail names its end."""
    kept = {} if ends is None else ends
    with patch.object(adapter, "_Links", partial(LinksThatEnd, ends=kept)):
        yield
