"""The word about an address waits while a message may be a stop, and may go on once (T-154).

A person must say that the message is harmless. Having read it is not enough, because the shop
writes to its customer as soon as it hears of the address. That finding ends this wait and nothing
else: every other rule is asked again before the word leaves. The history of the case is the only
record of a wait and of its end, so a restart or a second worker comes to the same answer.
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Final, cast
from uuid import UUID

from sqlalchemy import ColumnElement, and_, exists, false, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.db.models.customer_message import CustomerMessage
from app.db.models.purchase import Purchase
from app.db.models.recovery import (
    RecoveryAction,
    RecoveryApproval,
    RecoveryApprovalStatus,
    RecoveryAuditActor,
    RecoveryAuditEvent,
    RecoveryCase,
)
from app.services.contact_permission_service import MAY_BE_A_STOP, known_people, written_by_one_of
from app.services.customer_message_service import MESSAGE_RESOLVED_EVENT, MessageFinding
from app.services.original_order_address import LockedAddress, snapshot_now
from app.services.recovery_approval_service import (
    APPROVAL_BOUNDARY_CHECK,
    approval_refusal,
    load_approval_facts,
)
from app.services.recovery_audit_store import (
    RecoveryAuditAppendRequest,
    append_recovery_audit_event,
)

WAITS_EVENT: Final = "action.pay_address.waits_for_message"
GOES_ON_EVENT: Final = "action.pay_address.goes_on_after_message"
GIVEN_TO_PERSON_EVENT: Final = "action.pay_address.does_not_go_on"
Person = tuple[str, Collection[str]]


class NoSecondWord(StrEnum):
    """Why a word that waited is not sent, and a person gets the case instead."""

    NOT_FOUND_HARMLESS = "message_not_found_harmless"
    WENT_ON_BEFORE = "went_on_once_before"
    APPROVAL_NOT_VALID = "approval_not_valid"


@dataclass(frozen=True, slots=True)
class StopHold:
    # Messages that hold this word and were not settled by an earlier "goes on".
    unread: frozenset[str] = frozenset()
    harmless: frozenset[str] = frozenset()
    not_harmless: frozenset[str] = frozenset()
    recorded: frozenset[str] = frozenset()
    went_on: bool = False
    went_on_here: bool = False

    @property
    def refusal(self) -> NoSecondWord | None:
        if self.went_on and (self.unread or self.harmless or self.not_harmless):
            return NoSecondWord.WENT_ON_BEFORE
        # A decision about one message does not wait for the others.
        return NoSecondWord.NOT_FOUND_HARMLESS if self.not_harmless else None


async def _history(session: AsyncSession, purchase_id: UUID) -> Sequence[RecoveryAuditEvent]:
    events = await session.scalars(
        select(RecoveryAuditEvent)
        .join(RecoveryCase, RecoveryCase.id == RecoveryAuditEvent.recovery_case_id)
        .where(
            RecoveryCase.purchase_id == purchase_id,
            RecoveryAuditEvent.event_type.in_((WAITS_EVENT, GOES_ON_EVENT)),
        )
    )
    return events.all()


def _named(events: Collection[RecoveryAuditEvent], event_type: str) -> frozenset[str]:
    return frozenset(
        str(message_id)
        for event in events
        if event.event_type == event_type
        for message_id in cast(list[str], event.event_data["message_ids"])
    )


def _about(
    purchase_id: UUID, account_id: str | None, people: Collection[Person]
) -> ColumnElement[bool]:
    """The message is about this purchase, or this customer wrote it about another one."""
    orders = select(Purchase.id).where(
        or_(Purchase.id == purchase_id, Purchase.joined_into_id == purchase_id)
    )
    theirs = written_by_one_of(account_id=account_id, people=people)
    return and_(
        CustomerMessage.review_reasons.overlap(list(MAY_BE_A_STOP)),
        or_(
            CustomerMessage.purchase_id.in_(orders),
            theirs if theirs is not None else false(),
        ),
    )


async def already_waits(session: AsyncSession, purchase_id: UUID) -> bool:
    """The wait is on record and the message still unread. So nobody needs to be asked again."""
    recorded = _named(await _history(session, purchase_id), WAITS_EVENT)
    return bool(
        recorded
        and await session.scalar(
            select(
                exists().where(
                    CustomerMessage.id.in_([UUID(item) for item in recorded]),
                    CustomerMessage.resolved_at.is_(None),
                )
            )
        )
    )


async def load_stop_hold(
    session: AsyncSession, found: LockedAddress, *, writing_to: Person | None
) -> StopHold:
    """The caller holds the locks of the address."""
    purchase, address = found.purchase, found.address
    events = await _history(session, purchase.id)
    recorded, settled = _named(events, WAITS_EVENT), _named(events, GOES_ON_EVENT)
    people = [*await known_people(session, purchase.id), *((writing_to,) if writing_to else ())]
    rows = await session.execute(
        select(CustomerMessage.id, CustomerMessage.resolved_at).where(
            or_(
                CustomerMessage.id.in_([UUID(item) for item in recorded]),
                and_(
                    _about(purchase.id, found.attempt.account_id or purchase.account_id, people),
                    # Read before the address was made: that word has never waited for it.
                    or_(
                        CustomerMessage.resolved_at.is_(None),
                        CustomerMessage.resolved_at >= address.created_at,
                    ),
                ),
            )
        )
    )
    read = {str(message_id): at is not None for message_id, at in rows.tuples()}
    ids = frozenset(read) - settled
    unread = frozenset(item for item in ids if not read[item])
    harmless = await _found_harmless(session, ids - unread)
    went_on = [event for event in events if event.event_type == GOES_ON_EVENT]
    return StopHold(
        unread=unread,
        harmless=harmless,
        not_harmless=ids - unread - harmless,
        recorded=recorded,
        went_on=bool(went_on),
        went_on_here=any(
            event.event_data["resume_session_id"] == str(address.id) for event in went_on
        ),
    )


async def _found_harmless(session: AsyncSession, message_ids: Collection[str]) -> frozenset[str]:
    """A person said so when they closed the message. Anything else is not a finding."""
    if not message_ids:
        return frozenset()
    about = aliased(Purchase)
    named = RecoveryAuditEvent.event_data["message_id"].astext
    found = await session.scalars(
        select(named)
        .join(RecoveryCase, RecoveryCase.id == RecoveryAuditEvent.recovery_case_id)
        .join(CustomerMessage, CustomerMessage.id.in_([UUID(item) for item in message_ids]))
        .join(about, about.id == CustomerMessage.purchase_id)
        .where(
            RecoveryCase.purchase_id.in_((about.id, about.joined_into_id)),
            RecoveryAuditEvent.event_type == MESSAGE_RESOLVED_EVENT,
            RecoveryAuditEvent.actor_type == RecoveryAuditActor.OPERATOR.value,
            RecoveryAuditEvent.event_data["finding"].astext == MessageFinding.HARMLESS.value,
            named.in_(list(message_ids)),
        )
    )
    return frozenset(found)


async def approval_is_gone(session: AsyncSession, found: LockedAddress, *, now: datetime) -> bool:
    """The address needed a yes, and the yes does not fit the facts of this moment any more.

    A yes that was used for an address normally counts as long as the address. A word that waited
    leaves later than the person who said yes could expect, so it is asked for again here.
    """
    action = await session.get_one(RecoveryAction, found.address.recovery_action_id)
    approval = await session.scalar(
        select(RecoveryApproval)
        .where(RecoveryApproval.recovery_action_id == action.id)
        .execution_options(populate_existing=True)
    )
    if approval is None:
        return any(
            check.get("code") == APPROVAL_BOUNDARY_CHECK and check.get("result") != "passed"
            for check in action.policy_check_results or ()
        )
    snapshot = await snapshot_now(session, found, now=now)
    facts = await load_approval_facts(
        session,
        recovery_case=found.recovery_case,
        action=action,
        purchase=found.purchase,
        snapshot=snapshot,
    )
    # Making this address was the one try that the person agreed to.
    facts["purchase.recovery_attempts"] = snapshot.recovery_attempt_count - 1
    return (
        approval.status != RecoveryApprovalStatus.APPROVED.value
        or approval_refusal(approval, current_facts=facts, evaluated_at=now) is not None
    )


async def record_hold(
    session: AsyncSession,
    found: LockedAddress,
    event_type: str,
    *,
    message_ids: Collection[str],
    at: datetime,
    reason: NoSecondWord | None = None,
) -> None:
    data: dict[str, object] = {
        "resume_session_id": str(found.address.id),
        "message_ids": sorted(message_ids),
        "expires_at": found.address.expires_at.isoformat(),
    }
    if reason is not None:
        data["reason"] = reason.value
    await append_recovery_audit_event(
        session,
        recovery_case_id=found.recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type=event_type,
            actor_type=RecoveryAuditActor.POLICY,
            recovery_action_id=found.address.recovery_action_id,
            event_data=data,
            occurred_at=at,
        ),
    )
