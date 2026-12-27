"""Diagnosis and downtimes, joined to the product in the shadow (contracts, section 37).

``shadow_parts`` finds these functions by their names, and only while
``shadow_diagnosis_enabled`` is on. They hold no row of the product, so no payment waits for them.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.services import payment_intelligence


async def after_failed_payment(
    session: AsyncSession, attempt_id: UUID, happened_at: datetime
) -> None:
    # A job can run much later. Its answer says what is known now, not what was known then.
    now = max(happened_at, payment_intelligence.utc_now())
    await payment_intelligence.diagnose_attempt_of(session, attempt_id, as_of=now)


async def after_downtime_event(
    session: AsyncSession, event_id: UUID, happened_at: datetime
) -> None:
    await payment_intelligence.store_event(session, event_id, handled_at=happened_at)


async def diagnosis_every_hour(session: AsyncSession, hour_id: UUID, happened_at: datetime) -> None:
    """A safety net for lost notes. The frequent look is in the incident detection worker."""
    now = max(happened_at, payment_intelligence.utc_now())
    await payment_intelligence.look_from(session, hour_id, now=now)
