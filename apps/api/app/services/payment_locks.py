"""One order of locks for news about a payment (T-180).

New evidence of a payment ends the plan of its recovery. So its approvals, actions and case are
locked before the payment, in the order of the whole application: approval, action, case, payment,
purchase. A join, a plan and the making of a link take the same rows in the same order, and then
one of them waits for the other instead of both waiting for each other.
"""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Final
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.original_order import ResumeSession
from app.db.models.payment import PaymentAttempt
from app.db.models.recovery import (
    RecoveryAction,
    RecoveryApproval,
    RecoveryApprovalStatus,
    RecoveryCase,
)

# A payment has one case at most, so a second try is rare and a third one rarer still.
TRIES: Final = 3
OPEN_APPROVALS: Final = (
    RecoveryApprovalStatus.PENDING.value,
    RecoveryApprovalStatus.APPROVED.value,
)


@dataclass(frozen=True, slots=True)
class _Recovery:
    approvals: Sequence[UUID] = ()
    actions: Sequence[UUID] = ()
    cases: Sequence[UUID] = ()

    def covers(self, other: "_Recovery") -> bool:
        return (
            set(other.approvals) <= set(self.approvals)
            and set(other.actions) <= set(self.actions)
            and set(other.cases) <= set(self.cases)
        )


async def _recovery_of(
    session: AsyncSession, *, provider: str, provider_payment_id: str, provider_order_id: str | None
) -> _Recovery:
    """The case of this payment, and each case with an address on its order.

    A payment on such an order writes a credit, which points at the case of the address.
    """
    of_payment = select(PaymentAttempt.id).where(
        PaymentAttempt.provider == provider,
        PaymentAttempt.provider_payment_id == provider_payment_id,
    )
    with_address = select(ResumeSession.recovery_case_id).where(
        ResumeSession.provider == provider,
        ResumeSession.provider_order_id == provider_order_id,
    )
    cases = (
        await session.scalars(
            select(RecoveryCase.id).where(
                or_(
                    RecoveryCase.payment_attempt_id.in_(of_payment),
                    RecoveryCase.id.in_(with_address),
                )
            )
        )
    ).all()
    if not cases:
        return _Recovery()
    approvals = await session.scalars(
        select(RecoveryApproval.id).where(
            RecoveryApproval.recovery_case_id.in_(cases),
            RecoveryApproval.status.in_(OPEN_APPROVALS),
        )
    )
    actions = await session.scalars(
        select(RecoveryAction.id).where(RecoveryAction.recovery_case_id.in_(cases))
    )
    return _Recovery(approvals.all(), actions.all(), cases)


async def _lock(session: AsyncSession, recovery: _Recovery) -> None:
    if not recovery.cases:
        return
    await session.execute(
        select(RecoveryApproval.id)
        .where(RecoveryApproval.id.in_(recovery.approvals))
        .order_by(RecoveryApproval.id)
        .with_for_update()
    )
    await session.execute(
        select(RecoveryAction.id)
        .where(RecoveryAction.id.in_(recovery.actions))
        .order_by(RecoveryAction.id)
        .with_for_update(key_share=True)
    )
    await session.execute(
        select(RecoveryCase.id)
        .where(RecoveryCase.id.in_(recovery.cases))
        .order_by(RecoveryCase.id)
        .with_for_update()
    )


async def lock_payment_after_its_recovery(
    session: AsyncSession,
    *,
    provider: str,
    provider_payment_id: str,
    provider_order_id: str | None,
    lock_payment: Callable[[], Awaitable[PaymentAttempt]] | None = None,
) -> PaymentAttempt | None:
    """Lock the recovery of this payment and then the payment. None: it is not stored.

    ``lock_payment`` replaces the plain lock of the payment, for example to store it first. A case
    or an action may appear while we wait. Then all locks are given back and taken again, with it.
    Under the lock of the payment and of the case no more can appear.
    """

    async def plain() -> PaymentAttempt | None:
        attempt: PaymentAttempt | None = await session.scalar(
            select(PaymentAttempt)
            .where(
                PaymentAttempt.provider == provider,
                PaymentAttempt.provider_payment_id == provider_payment_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return attempt

    async def look() -> _Recovery:
        return await _recovery_of(
            session,
            provider=provider,
            provider_payment_id=provider_payment_id,
            provider_order_id=provider_order_id,
        )

    wanted = await look()
    for last in (*[False] * (TRIES - 1), True):
        turn = await session.begin_nested()
        await _lock(session, wanted)
        attempt = await (lock_payment or plain)()
        there = await look()
        if last or wanted.covers(there):
            await turn.commit()
            return attempt
        await turn.rollback()
        wanted = there
    raise AssertionError("The last turn always returns")
