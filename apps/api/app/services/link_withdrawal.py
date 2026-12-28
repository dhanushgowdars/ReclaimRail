"""Ends a case without leaving a payment link behind that Razorpay would still take money on.

A closed case is looked at by nobody. So a case with a link stays open, marked for the service
that cancels the link first and closes the case afterwards (``recovery_compensation_service``).
"""

from collections.abc import Iterable
from datetime import datetime
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.recovery import RecoveryAction, RecoveryActionStatus, RecoveryCase
from app.domain.recovery import RecoveryActionType, RecoveryCaseStatus

# The shop ended the purchase or changed its amount, so our link may not take the money.
ENDED_BY_SHOP_REASON: Final = "purchase_ended_by_shop"
AMOUNT_CHANGED_REASON: Final = "purchase_amount_changed_by_shop"
SAID_BY_THE_SHOP: Final = frozenset({ENDED_BY_SHOP_REASON, AMOUNT_CHANGED_REASON})
# Our own rules ended the recovery while its link was open.
RECOVERY_STOPPED_REASON: Final = "recovery_stopped"


def may_have_unrecorded_link(action: RecoveryAction) -> bool:
    """A link request was sent, but no provider link ID was stored for it."""
    return (
        action.action_type == RecoveryActionType.CREATE_PAYMENT_LINK.value
        and action.provider_action_id is None
        and action.execution_attempt_count > 0
        and action.status
        in {
            RecoveryActionStatus.EXECUTING.value,
            RecoveryActionStatus.NEEDS_CHECK.value,
            RecoveryActionStatus.FAILED.value,
        }
    )


def link_may_exist(recovery_case: RecoveryCase, actions: Iterable[RecoveryAction]) -> bool:
    return recovery_case.active_payment_link_id is not None or any(
        may_have_unrecorded_link(action) for action in actions
    )


async def stop_case(
    session: AsyncSession,
    recovery_case: RecoveryCase,
    *,
    close_reason: str,
    purchase_paid: bool,
    purchase_ended: bool,
    at: datetime,
) -> None:
    """The caller holds the case and raises its version."""
    actions = await session.scalars(
        select(RecoveryAction).where(RecoveryAction.recovery_case_id == recovery_case.id)
    )
    recovery_case.next_action_at = None
    if not link_may_exist(recovery_case, actions):
        recovery_case.status = RecoveryCaseStatus.CANCELLED.value
        recovery_case.closed_at = at
        recovery_case.close_reason = close_reason
        return
    recovery_case.status = RecoveryCaseStatus.WAITING.value
    if not purchase_paid and recovery_case.link_withdrawal_reason is None:
        # A paid purchase is found without a mark, and its own link may be what was paid.
        recovery_case.link_withdrawal_reason = (
            ENDED_BY_SHOP_REASON if purchase_ended else RECOVERY_STOPPED_REASON
        )
