"""Which hint the pay page may show for a purchase now (contracts, section 36).

One place for the list of options, for making an address and for every opening, so that all three
say the same. It reads and answers. Whatever goes wrong here means "no hint", and never costs an
address, a plan or an opening.
"""

import logging
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.recovery.hints import hint_for
from app.domain.strategy.options import Hint
from app.services.payment_intelligence import load_known_failure

LOGGER = logging.getLogger("reclaimrail.recovery-hints")


@dataclass(frozen=True, slots=True)
class FoundHint:
    hint: Hint
    # The diagnosis it rests on. With another one the sentence is not shown any more.
    diagnosis_id: UUID
    # False: another try of this purchase failed later than the one the hint is about.
    about_the_last_failure: bool


async def hint_now(
    session: AsyncSession, *, purchase_id: UUID, as_of: datetime, enabled: bool
) -> FoundHint | None:
    if not enabled:
        return None
    try:
        async with session.begin_nested():
            known = await load_known_failure(session, purchase_id=purchase_id, as_of=as_of)
    except Exception as error:  # noqa: BLE001 - a sentence is never worth an address
        LOGGER.warning("No hint could be worked out: %s", type(error).__name__)
        return None
    if known is None or (hint := hint_for(known.failure)) is Hint.NONE:
        return None
    return FoundHint(hint, known.diagnosis_id, known.failed_last)
