"""The sentence on the pay page for the failure that is the newest now (contracts, section 36).

An address keeps the hint it was made with. When the customer fails again, that hint is about the
wrong failure. With its own switch the page then shows the sentence of the newest one, or none.

It runs after the answer "open" is stored, in transactions of its own. So an error costs the
sentence and never the opening, and a slow database at most two seconds. It asks no model and not
Razorpay. Which sentence fits is still decided in one place, ``hint_now``. A stored sentence was
chosen for the page; that the customer saw it is not known.
"""

import asyncio
import logging
from datetime import datetime
from typing import Final
from uuid import UUID

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.original_order import ResumeSession, ResumeSessionHint
from app.db.models.recovery import RecoveryAuditActor
from app.domain.recovery.original_order import AddressState
from app.domain.strategy.options import Hint
from app.services.payment_intelligence import ChangedMeanwhileError, diagnose_and_store
from app.services.recovery_audit_store import (
    RecoveryAuditAppendRequest,
    append_recovery_audit_event,
)
from app.services.recovery_hints import hint_now

LOGGER = logging.getLogger("reclaimrail.page-sentences")
GIVEN_EVENT: Final = "action.pay_address.sentence_given"
# A customer waits for the page. After this it comes without a sentence.
SECONDS_FOR_A_SENTENCE: Final = 2.0


async def sentence_now(
    sessions: async_sessionmaker[AsyncSession], address_id: UUID, *, now: datetime
) -> Hint:
    """Only for an address that was just answered with "open"."""
    try:
        async with asyncio.timeout(SECONDS_FOR_A_SENTENCE):
            await _diagnose(sessions, address_id, now=now)
            async with sessions.begin() as session:
                return await _give(session, address_id, now=now)
    except Exception as error:  # noqa: BLE001 - a sentence is never worth an opening
        # Without its text, which may hold values of the purchase.
        LOGGER.warning("No sentence for a page: %s", type(error).__name__)
        return Hint.NONE


async def _diagnose(
    sessions: async_sessionmaker[AsyncSession], address_id: UUID, *, now: datetime
) -> None:
    """The worker looks once a minute, and a customer is faster. By the written rules only."""
    try:
        async with sessions.begin() as session:
            # All facts from the same moment, as the worker does it.
            await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            address = await session.get_one(ResumeSession, address_id)
            await diagnose_and_store(
                session, purchase_id=address.purchase_id, as_of=now, reader_for=None
            )
    except ChangedMeanwhileError:
        # The worker was faster. Its row is as good as ours.
        return


async def _give(session: AsyncSession, address_id: UUID, *, now: datetime) -> Hint:
    # Here and not above: that file needs this one.
    from app.services.original_order_address import lock_address, reason_to_close

    # The same locks in the same order as everybody who changes an address.
    found = await lock_address(session, address_id, now=now)
    if found is None:
        return Hint.NONE
    address = found.address
    if (
        address.state != AddressState.OPENED.value
        or now >= address.expires_at
        # A payment, a stop, a dispute or a new order since the opening. Closing is not our job.
        or await reason_to_close(session, found) is not None
    ):
        return Hint.NONE
    said = await hint_now(session, purchase_id=address.purchase_id, as_of=now, enabled=True)
    if said is None or not said.about_the_last_failure:
        return Hint.NONE
    added = await session.scalar(
        insert(ResumeSessionHint)
        .values(
            resume_session_id=address.id,
            diagnosis_id=said.diagnosis_id,
            hint=said.hint.value,
            given_at=now,
        )
        .on_conflict_do_nothing(constraint="uq_resume_session_hints_diagnosis")
        .returning(ResumeSessionHint.id)
    )
    if added is not None:
        await append_recovery_audit_event(
            session,
            recovery_case_id=address.recovery_case_id,
            request=RecoveryAuditAppendRequest(
                event_type=GIVEN_EVENT,
                actor_type=RecoveryAuditActor.SYSTEM,
                recovery_action_id=address.recovery_action_id,
                event_data={
                    "resume_session_id": str(address.id),
                    "hint": said.hint.value,
                    "diagnosis_id": str(said.diagnosis_id),
                },
                occurred_at=now,
            ),
        )
    return said.hint
