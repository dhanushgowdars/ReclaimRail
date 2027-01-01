"""Tie one stored reading of a message to payments, beside everything else (P3). Off: nobody calls.

It reads the payment facts and gives rows to ``save``. It changes no pause, permission, plan or
payment, asks no provider, and an error in it loses nothing: the message and what the rules did
with it stay. The table, the switch and the call are written by session A (``SHADOW-TABLES.md``).
"""

import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final
from uuid import UUID

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.recovery import RecoveryCase
from app.domain.customer_messages.claims import Caution, MessageReading
from app.domain.purchase_investigation.link_records import LinkRow, link_rows, said_by
from app.services.purchase_evidence import load_purchase_facts

logger = logging.getLogger(__name__)
# The message of a customer waits for this, so it is short.
LIMITS: Final = {"statement_timeout": "2000ms", "lock_timeout": "500ms"}


def _now(name: str) -> Select[tuple[str]]:
    return select(func.current_setting(name))


def _limit(name: str, value: str) -> Select[tuple[str]]:
    return select(func.set_config(name, value, True))


@dataclass(frozen=True, slots=True)
class ReadMessage:
    """``text`` is the stored text without contact details, the one that the reader saw."""

    message_id: UUID
    text: str
    sent_at: datetime
    reading: MessageReading
    caution: Caution


async def tie_to_payments(
    session: AsyncSession,
    *,
    read: ReadMessage,
    cases: Sequence[RecoveryCase],
    save: Callable[[tuple[LinkRow, ...]], Awaitable[None]],
    at: datetime,
) -> bool:
    """False: nothing was saved. Then there is no row, and the report says "not tied".

    ``cases`` are those of the whole purchase. Without one nobody recovers this purchase, and there
    is nothing to compare. ``save`` runs in the same savepoint, so there is never half a reading.
    """
    if not cases:
        return False
    # What the caller has not sent yet is not part of this. Its errors stay its own.
    await session.flush()
    newest = max(cases, key=lambda item: (item.opened_at, item.id))
    try:
        async with session.begin_nested():
            before = {name: await session.scalar(_now(name)) for name in LIMITS}
            for name, limit in LIMITS.items():
                await session.execute(_limit(name, limit))
            facts = await load_purchase_facts(session, recovery_case_id=newest.id, as_of=at)
            said = said_by(
                read.reading.claims,
                text=read.text,
                message_id=str(read.message_id),
                sent_at=read.sent_at,
            )
            await save(link_rows(facts, said, read.caution))
            # After an error the savepoint puts them back by itself.
            for name, earlier in before.items():
                await session.execute(_limit(name, str(earlier)))
    except Exception as error:
        # Only the type: an error of the database can repeat values.
        logger.warning("A message was not tied to payments: %s", type(error).__name__)
        return False
    return True
