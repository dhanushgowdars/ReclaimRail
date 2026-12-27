"""What session A's places call for diagnosis and downtimes (contracts, section 37).

The work is imported at the first call, because it reads through modules that import the places.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession


async def diagnose_after_failed_payment(
    session: AsyncSession, attempt_id: UUID, happened_at: datetime
) -> None:
    from app.services.payment_intelligence import diagnose_attempt_of, utc_now

    # A job can run much later. Its answer says what is known now, not what was known then.
    await diagnose_attempt_of(session, attempt_id, as_of=max(happened_at, utc_now()))


async def store_downtime_event(
    session: AsyncSession, event_id: UUID, happened_at: datetime
) -> None:
    from app.services.payment_intelligence import store_event

    await store_event(session, event_id, handled_at=happened_at)
