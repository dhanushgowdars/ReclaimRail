"""Ends a case without leaving a payment link behind that Razorpay would still take money on.

A closed case is looked at by nobody. So a case with a link stays open, marked for the service
that cancels the link first and closes the case afterwards (``recovery_compensation_service``).
"""

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Final

from sqlalchemy import ColumnElement, and_, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.db.models.recovery import (
    RecoveryAction,
    RecoveryActionStatus,
    RecoveryAuditActor,
    RecoveryCase,
)
from app.domain.recovery import RecoveryActionType, RecoveryCaseStatus
from app.services.purchase_service import (
    AFTER_DEADLINE_REASON,
    NO_DEADLINE_REASON,
    TERMINAL_CASE_STATUS_VALUES,
)
from app.services.recovery_audit_store import (
    RecoveryAuditAppendRequest,
    append_recovery_audit_event,
)
from app.services.recovery_limits import dispute_is_reported

# The shop ended the purchase or changed its amount, so our link may not take the money.
ENDED_BY_SHOP_REASON: Final = "purchase_ended_by_shop"
AMOUNT_CHANGED_REASON: Final = "purchase_amount_changed_by_shop"
SAID_BY_THE_SHOP: Final = frozenset({ENDED_BY_SHOP_REASON, AMOUNT_CHANGED_REASON})
# Our own rules ended the recovery while its link was open.
RECOVERY_STOPPED_REASON: Final = "recovery_stopped"
DEADLINE_EVENT: Final = "action.payment_link.deadline_not_kept"
# How long after each empty search for a link whose answer was lost the next one follows.
LINK_SEARCH_DELAYS: Final = (timedelta(seconds=30), timedelta(minutes=2), timedelta(minutes=10))
# The beginning of ``last_error`` of a step that needed a person and had none.
RETURNED_FOR_APPROVAL: Final = "returned_for_approval"
# The same of a step whose approval did not hold any more.
APPROVAL_INVALIDATED: Final = "approval_invalidated"
_OPEN_REQUEST: Final = frozenset(
    {
        RecoveryActionStatus.EXECUTING.value,
        RecoveryActionStatus.NEEDS_CHECK.value,
        RecoveryActionStatus.FAILED.value,
    }
)
_LONG_AGO: Final = datetime.min.replace(tzinfo=UTC)


def may_have_unrecorded_link(action: RecoveryAction) -> bool:
    """A link request was sent, but no provider link ID was stored for it.

    An answer that was lost stays lost when the action is cancelled or refused later. The
    searches are the lasting record of it: a request that Razorpay refused is never searched.
    """
    return (
        action.action_type == RecoveryActionType.CREATE_PAYMENT_LINK.value
        and action.provider_action_id is None
        and action.execution_attempt_count > 0
        and (
            action.status in _OPEN_REQUEST
            # Not stored yet, so nothing was searched.
            or (action.provider_lookup_count or 0) > 0
        )
    )


def action_of_unrecorded_link(actions: Iterable[RecoveryAction]) -> RecoveryAction | None:
    """The action to search by. One reference makes one link, so an action that took over the
    reference of an earlier one speaks for both, and a link that it found settles both."""
    actions = tuple(actions)
    recorded = {
        action.link_reference_action_id or action.id
        for action in actions
        if action.provider_action_id is not None
    }
    return max(
        (
            action
            for action in actions
            if may_have_unrecorded_link(action)
            and (action.link_reference_action_id or action.id) not in recorded
        ),
        # The newest request, and one that is still running before one that was given up.
        key=lambda action: (action.status in _OPEN_REQUEST, action.started_at or _LONG_AGO),
        default=None,
    )


def lost_link_is_searched() -> ColumnElement[bool]:
    """The case of the query around it asked for a link, nobody knows whether it exists, and the
    first searches are not over. Later ones take up to a day: a payment does not wait for them.

    A step that went back for an approval, or lost it, was searched for before, and a person saw no
    link. If another way to pay took the money since, it is looked for once more."""
    later = aliased(RecoveryAction)
    return exists().where(
        RecoveryAction.recovery_case_id == RecoveryCase.id,
        RecoveryAction.action_type == RecoveryActionType.CREATE_PAYMENT_LINK.value,
        RecoveryAction.provider_action_id.is_(None),
        RecoveryAction.execution_attempt_count > 0,
        or_(
            and_(
                RecoveryAction.status.in_(
                    (RecoveryActionStatus.EXECUTING.value, RecoveryActionStatus.NEEDS_CHECK.value)
                ),
                RecoveryAction.provider_lookup_count < len(LINK_SEARCH_DELAYS),
            ),
            and_(
                RecoveryAction.status == RecoveryActionStatus.CANCELLED.value,
                RecoveryAction.provider_lookup_count > 0,
                or_(
                    RecoveryAction.last_error.startswith(RETURNED_FOR_APPROVAL),
                    RecoveryAction.last_error.startswith(APPROVAL_INVALIDATED),
                ),
                # Set as soon as the search for a withdrawal took it over.
                RecoveryAction.unconfirmed_since.is_(None),
                # The next link of the case took over the reference and speaks for both.
                ~exists().where(
                    later.recovery_case_id == RecoveryAction.recovery_case_id,
                    later.action_type == RecoveryActionType.CREATE_PAYMENT_LINK.value,
                    later.link_reference_action_id
                    == func.coalesce(RecoveryAction.link_reference_action_id, RecoveryAction.id),
                    later.created_at > RecoveryAction.created_at,
                ),
            ),
        ),
    )


def link_may_exist(recovery_case: RecoveryCase, actions: Iterable[RecoveryAction]) -> bool:
    return (
        recovery_case.active_payment_link_id is not None
        or action_of_unrecorded_link(actions) is not None
    )


async def withdraw_link_past_deadline(
    session: AsyncSession,
    recovery_case: RecoveryCase,
    action: RecoveryAction,
    *,
    provider_says: datetime | None,
    must_end_by: datetime | None,
    at: datetime,
) -> bool:
    """Take back a link that Razorpay would keep open for longer than we allowed.

    Until Razorpay confirms the end, the case stays open with its reason, nobody is written to and
    no other way to pay is made. The caller holds the case and has seen that the link is payable.
    """
    if (
        recovery_case.link_withdrawal_reason is not None
        or recovery_case.status in TERMINAL_CASE_STATUS_VALUES
        or recovery_case.active_payment_link_id != action.provider_action_id
    ):
        return False
    kept = provider_says is not None and must_end_by is not None and provider_says <= must_end_by
    recovery_case.link_withdrawal_reason = AFTER_DEADLINE_REASON if kept else NO_DEADLINE_REASON
    # A dispute stays with its person. It does not end with the link.
    with_a_person = (
        recovery_case.status == RecoveryCaseStatus.ESCALATED.value
        and await dispute_is_reported(session, recovery_case.purchase_id)
    )
    if not with_a_person:
        recovery_case.status = RecoveryCaseStatus.WAITING.value
    recovery_case.next_action_at = None
    recovery_case.version += 1
    await append_recovery_audit_event(
        session,
        recovery_case_id=recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type=DEADLINE_EVENT,
            actor_type=RecoveryAuditActor.POLICY,
            recovery_action_id=action.id,
            agent_run_id=action.agent_run_id,
            event_data={
                "reason": recovery_case.link_withdrawal_reason,
                "payment_link_id": action.provider_action_id,
                "must_end_by": must_end_by.isoformat() if must_end_by is not None else None,
                "razorpay_says": provider_says.isoformat() if provider_says is not None else None,
                "next_step": "cancel_the_link_at_razorpay",
                "with_a_person": with_a_person,
            },
            occurred_at=at,
        ),
    )
    return True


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
