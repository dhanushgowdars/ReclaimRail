"""Keep which payment each reading of a message means (P3). Off by default.

It runs after the rules or a model have acted, so nothing here can change what they did.
"""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models.message_shadow import MessagePaymentLink
from app.db.models.recovery import RecoveryCase
from app.domain.customer_messages.claims import Caution, MessageReading
from app.domain.purchase_investigation.link_records import LinkRow
from app.services.message_payment_links import ReadMessage, tie_to_payments


async def keep_links(
    session: AsyncSession,
    *,
    message_id: UUID,
    account_id: str,
    reader: str,
    reader_version: str,
    text: str,
    sent_at: datetime,
    reading: MessageReading,
    caution: Caution,
    cases: Sequence[RecoveryCase],
    at: datetime,
) -> None:
    """``caution`` is what this reading alone asks for. The reading is stored already."""
    if not get_settings().customer_message_links_enabled:
        return

    async def save(rows: tuple[LinkRow, ...]) -> None:
        await session.execute(
            insert(MessagePaymentLink)
            .values(
                [
                    {
                        "account_id": account_id,
                        "message_id": message_id,
                        "reader": reader,
                        "reader_version": reader_version,
                        "links_version": row.links_version,
                        "claim_number": row.claim_number,
                        "claim_kind": row.claim_kind.value if row.claim_kind else None,
                        "said_way": row.said_way,
                        "fits": row.fits.value,
                        "why": row.why.value,
                        "doubts": [doubt.value for doubt in row.doubts],
                        "payment_ids": list(row.payment_ids),
                        "money": row.money.value if row.money else None,
                        "step": row.step.value,
                        "facts_as_of": row.facts_as_of,
                        "created_at": at,
                    }
                    for row in rows
                ]
            )
            .on_conflict_do_nothing(constraint="uq_message_payment_links_claim")
        )

    await tie_to_payments(
        session,
        read=ReadMessage(message_id, text, sent_at, reading, caution),
        cases=cases,
        save=save,
        at=at,
    )
