"""Ask a person about a message, before they can see what a model read (P4). Off by default.

Every marked message is asked about, and one in ten of the others, chosen by its ID. Being asked
about holds nothing back: no pause, no deadline and no message waits for it.
"""

import logging
from datetime import datetime
from uuid import UUID

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models.message_shadow import MessageReviewRequest
from app.domain.customer_messages.claims import Caution
from app.domain.purchase_investigation.message_step import SAMPLE_RULE, in_sample

logger = logging.getLogger(__name__)


async def ask_about(
    session: AsyncSession, *, message_id: UUID, account_id: str, caution: Caution, at: datetime
) -> None:
    """In the transaction that stores the reading, so nobody sees it in between.

    ``caution`` is what this reading asks for. The first question stays; later ones add nothing.
    """
    if not get_settings().customer_message_decisions_enabled:
        return
    marked = caution.stop_contact or bool(caution.review)
    if not marked and not in_sample(message_id):
        return
    await session.flush()
    try:
        async with session.begin_nested():
            await session.execute(
                insert(MessageReviewRequest)
                .values(
                    message_id=message_id,
                    account_id=account_id,
                    because="marked" if marked else "sample",
                    sample_rule=SAMPLE_RULE,
                    asked_at=at,
                )
                .on_conflict_do_nothing(index_elements=["message_id"])
            )
    except Exception as error:
        # Only the type: an error of the database can repeat values.
        logger.warning("Nobody was asked about a message: %s", type(error).__name__)
