"""May the shop write to its customer now, and what became of its letter (contracts, section 36).

The question is answered by the same rules that let our message leave, asked again at this moment.
It changes nothing. The report is kept once: only a letter that was certainly never written gives
the contact back. Silence, an unclear letter and two different reports count as a contact.
"""

import logging
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Final
from uuid import UUID

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.original_order import (
    LIVE_ADDRESS_STATES,
    DeliveryKind,
    DeliveryStatus,
    MerchantDelivery,
    ResumeSession,
)
from app.db.models.recovery import (
    RecoveryAction,
    RecoveryActionStatus,
    RecoveryApproval,
    RecoveryApprovalStatus,
    RecoveryAuditActor,
    RecoveryCase,
)
from app.domain.recovery import CUSTOMER_CONTACT_ACTIONS, ContactHoursPolicy, ContactRefusal
from app.domain.recovery.original_order import CloseReason, PageAnswer
from app.domain.recovery.shop_letters import (
    LetterOutcome,
    OutcomeReceipt,
    OutcomeReport,
    Permission,
    PermissionAnswer,
    PermissionQuestion,
    PermissionReason,
    permission_ends,
)
from app.services.contact_permission_service import ContactKey, purchase_channels, stop_of
from app.services.original_order_address import (
    LockedAddress,
    end_address,
    give_to_person,
    lock_address,
    reason_to_close,
    refusal_now,
    stored_answer,
)
from app.services.original_order_credit import lock_cases_with_actions
from app.services.original_order_service import OriginalOrderRules
from app.services.outage_holds import counts_holds
from app.services.possible_stop_hold import approval_is_gone, load_stop_hold
from app.services.pre_contact_check import Clock
from app.services.recovery_audit_store import (
    RecoveryAuditAppendRequest,
    append_recovery_audit_event,
)
from app.services.recovery_limits import load_purchase_recovery_limits

LOGGER = logging.getLogger("reclaimrail.shop-letters")
SessionFactory = async_sessionmaker[AsyncSession]

# What kept the shop from writing reaches us on its own way, within minutes. So the case is not
# looked at again at once. A start value that nobody has measured.
LOOK_AFTER_NOT_WRITTEN: Final = timedelta(minutes=15)

LETTER_EVENTS: Final = {
    LetterOutcome.WRITTEN: "action.pay_address.letter_written",
    LetterOutcome.NOT_WRITTEN: "action.pay_address.letter_not_written",
    LetterOutcome.UNCLEAR: "action.pay_address.letter_unclear",
}
REPORTS_DISAGREE_EVENT: Final = "action.pay_address.letter_reports_disagree"

_CLOSED_BECAUSE: Final = {
    CloseReason.PURCHASE_PAID: PermissionReason.PAID,
    CloseReason.CUSTOMER_STOPPED: PermissionReason.CUSTOMER_STOPPED,
    CloseReason.NEWER_ORDER: PermissionReason.REPLACED,
    CloseReason.PURCHASE_JOINED: PermissionReason.REPLACED,
    CloseReason.AMOUNT_CHANGED: PermissionReason.REPLACED,
    CloseReason.DISPUTE: PermissionReason.NEEDS_PERSON,
    CloseReason.NEEDS_PERSON: PermissionReason.NEEDS_PERSON,
    CloseReason.PURCHASE_ENDED: PermissionReason.RECOVERY_OVER,
    CloseReason.RECOVERY_ENDED: PermissionReason.RECOVERY_OVER,
}
_MAY_PASS: Final = frozenset({PermissionReason.MESSAGE_UNREAD, PermissionReason.ON_HOLD})


async def _told_intent(
    session: AsyncSession, event_id: UUID, *, account_id: str
) -> MerchantDelivery | None:
    """A message about an address that was sent to this shop at least once. Otherwise the shop
    cannot know the event, and it learns nothing about it."""
    delivery: MerchantDelivery | None = await session.scalar(
        select(MerchantDelivery).where(
            MerchantDelivery.id == event_id,
            MerchantDelivery.account_id == account_id,
            MerchantDelivery.kind == DeliveryKind.INTENT.value,
            MerchantDelivery.attempt_count > 0,
        )
    )
    return delivery


# --- May the shop write now? --------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LetterDesk:
    """Answers one question of the shop just before its letter leaves."""

    session_factory: SessionFactory
    rules: OriginalOrderRules
    contact_hours: ContactHoursPolicy | None
    contact_key: ContactKey | None = field(repr=False)

    @counts_holds
    async def may_write(
        self, question: PermissionQuestion, *, account_id: str, clock: Clock
    ) -> PermissionAnswer | None:
        """None: this shop was never told of such a message."""
        if account_id != self.rules.account_id:
            return None
        async with self.session_factory() as session:
            try:
                delivery = await _told_intent(session, question.event_id, account_id=account_id)
                if delivery is None or delivery.resume_session_id is None:
                    return None
                found = await lock_address(session, delivery.resume_session_id, now=clock())
                assert found is not None
                await session.refresh(delivery)
                # The locks may have taken their time. Everything below is about this moment.
                now = clock()
                ends = self._ends(found, now=now)
                why = await self._why_not(session, found, delivery, now=now, ends=ends)
            finally:
                # The locks made the facts fit together. Asking changes nothing.
                await session.rollback()
        if why is None:
            answer = Permission.WRITE
        else:
            answer = Permission.ASK_AGAIN if why in _MAY_PASS else Permission.DO_NOT_WRITE
        return PermissionAnswer(
            event_id=question.event_id,
            question_id=question.question_id,
            answer=answer,
            reason=why,
            answered_at=now,
            valid_until=ends if why is None else None,
        )

    def _ends(self, found: LockedAddress, *, now: datetime) -> datetime:
        hours = self.contact_hours.of(self.rules.account_id) if self.contact_hours else None
        return permission_ends(
            now,
            address_ends=found.address.expires_at,
            minimum_left=self.rules.minimum_left,
            hours_close=hours.closes_at(now) if hours is not None else None,
        )

    async def _why_not(
        self,
        session: AsyncSession,
        found: LockedAddress,
        delivery: MerchantDelivery,
        *,
        now: datetime,
        ends: datetime,
    ) -> PermissionReason | None:
        """The checks of ``shop_delivery_service`` once more, without a second look at Razorpay:
        the shop has just asked there itself."""
        address = found.address
        if delivery.outcome is not None:
            return PermissionReason.ALREADY_TOLD
        stored = await stored_answer(session, address, found.purchase, now=now)
        if stored is not None:
            return {
                PageAnswer.ALREADY_PAID: PermissionReason.PAID,
                PageAnswer.BEING_CONFIRMED: PermissionReason.PAYMENT_ON_ITS_WAY,
            }.get(stored, PermissionReason.ADDRESS_OVER)
        closed = await reason_to_close(session, found)
        if closed is not None:
            return _CLOSED_BECAUSE.get(closed, PermissionReason.NOT_ALLOWED)
        newer = await session.scalar(
            select(
                exists().where(
                    MerchantDelivery.purchase_id == found.purchase.id,
                    MerchantDelivery.sequence > delivery.sequence,
                )
            )
        )
        if newer:
            return PermissionReason.REPLACED
        if address.expires_at - now < self.rules.minimum_left:
            return PermissionReason.TOO_LITTLE_TIME
        hours = self.contact_hours.of(self.rules.account_id) if self.contact_hours else None
        if (hours is not None and not hours.is_open(now)) or ends < now:
            return PermissionReason.OUTSIDE_CONTACT_HOURS
        if (stop := await self._stop(session, found)) is not None:
            return stop
        hold = await load_stop_hold(session, found, writing_to=None)
        if hold.refusal is not None:
            return PermissionReason.NEEDS_PERSON
        if hold.unread:
            return PermissionReason.MESSAGE_UNREAD
        if await self._yes_is_gone(
            session, found, waited=bool(hold.harmless) or hold.went_on_here, now=now
        ):
            return PermissionReason.NEEDS_PERSON
        # The contact of this message is counted already. Numbers and pauses are not asked again.
        refused = await refusal_now(session, found, now=now, we_ask=True)
        if refused is None:
            return None
        return (
            PermissionReason.ON_HOLD
            if refused in (PageAnswer.WAIT, PageAnswer.CANNOT_CHECK)
            else PermissionReason.NOT_ALLOWED
        )

    async def _stop(self, session: AsyncSession, found: LockedAddress) -> PermissionReason | None:
        """The yes for this purchase, and no "stop" of the same person on any other one."""
        action = await session.get_one(RecoveryAction, found.address.recovery_action_id)
        key = self.contact_key
        channels = await purchase_channels(session, purchase_id=found.purchase.id, key=key)
        if key is None or not channels:
            return PermissionReason.NO_PERMISSION
        if action.recipient_key_id != key.key_id:
            # Nobody can tell whether this person asked us to stop.
            return PermissionReason.NEEDS_PERSON
        for channel in channels:
            refusal = await stop_of(
                session,
                fingerprints=action.recipient_fingerprints or (),
                account_id=self.rules.account_id,
                channel=channel,
                key=key,
            )
            if refusal is not None:
                return (
                    PermissionReason.NEEDS_PERSON
                    if refusal is ContactRefusal.CANNOT_CHECK
                    else PermissionReason.CUSTOMER_STOPPED
                )
        return None

    @staticmethod
    async def _yes_is_gone(
        session: AsyncSession, found: LockedAddress, *, waited: bool, now: datetime
    ) -> bool:
        """A yes that was used for an address counts as long as the address, unless it was taken
        back. After a wait it also has to fit the facts of this moment, as for our message."""
        if waited:
            return await approval_is_gone(session, found, now=now)
        status = await session.scalar(
            select(RecoveryApproval.status).where(
                RecoveryApproval.recovery_action_id == found.address.recovery_action_id
            )
        )
        return status is not None and status != RecoveryApprovalStatus.APPROVED.value


# --- What became of the letter? -----------------------------------------------------------------


async def take_outcome(
    session: AsyncSession, report: OutcomeReport, *, account_id: str, now: datetime
) -> OutcomeReceipt | None:
    """Keep the first word of the shop. None: this shop was never told of such a message.

    It also works with the switch off, for messages from before. The caller commits.
    """
    told = await _told_intent(session, report.event_id, account_id=account_id)
    if told is None or told.resume_session_id is None:
        return None
    # All cases of the purchase, in the order in which everybody takes them. A contradiction can
    # hand over one that was opened later.
    await lock_cases_with_actions(
        session,
        (
            await session.scalars(
                select(RecoveryCase.id).where(RecoveryCase.purchase_id == told.purchase_id)
            )
        ).all(),
    )
    found = await lock_address(session, told.resume_session_id, now=now)
    assert found is not None
    delivery = await session.get_one(
        MerchantDelivery, told.id, with_for_update=True, populate_existing=True
    )
    reason = report.reason.value if report.reason is not None else None
    if delivery.outcome is not None:
        if (delivery.outcome, delivery.outcome_reason) == (report.outcome.value, reason):
            return OutcomeReceipt(status="already_known")
        if delivery.outcome_conflict_at is None:
            await _two_words(session, found, delivery, said=report, now=now)
        return OutcomeReceipt(status="conflict")

    action = await session.get_one(RecoveryAction, found.address.recovery_action_id)
    delivery.outcome, delivery.outcome_reason, delivery.outcome_at = (
        report.outcome.value,
        reason,
        now,
    )
    if delivery.status in (
        DeliveryStatus.WAITING.value,
        DeliveryStatus.SENDING.value,
        DeliveryStatus.NEEDS_PERSON.value,
    ):
        # Whoever says what became of the letter has our message. It is not repeated any more.
        delivery.status, delivery.confirmed_at = DeliveryStatus.CONFIRMED.value, now
        delivery.problem = delivery.next_attempt_at = None
        delivery.claim_token = delivery.claim_expires_at = None
    returned = False
    if report.outcome is LetterOutcome.NOT_WRITTEN and _nobody_was_there(found.address):
        returned = await _give_contact_back(session, found, delivery, action)
    await session.flush()
    await _note(
        session,
        found,
        LETTER_EVENTS[report.outcome],
        now=now,
        reason=reason,
        counts_as_contact=not returned,
    )
    if returned and found.address.state in LIVE_ADDRESS_STATES:
        # Nothing will be written for this event any more. The rules decide anew.
        await end_address(
            session,
            found,
            reason=CloseReason.NOT_WRITTEN,
            now=now,
            not_before=now + LOOK_AFTER_NOT_WRITTEN,
        )
    return OutcomeReceipt(status="accepted")


def _nobody_was_there(address: ResumeSession) -> bool:
    """Somebody who used the address heard of it, whatever the shop says about its letter.

    Razorpay is asked only for a customer who presses the button. So a question counts too, also
    when it had no answer yet and the address never opened."""
    return (
        address.opened_at is None
        and address.payment_reported_at is None
        and address.provider_check_count == 0
    )


async def _give_contact_back(
    session: AsyncSession,
    found: LockedAddress,
    delivery: MerchantDelivery,
    action: RecoveryAction,
) -> bool:
    """Take the contact out of the numbers and pauses. Who the customer is stays, so that a stop
    still finds them."""
    recovery_case = found.recovery_case
    counted_at = action.delivery_started_at
    if counted_at is None:
        return False
    # Stored in one step with the word of the shop. The database takes it no other way.
    delivery.returned_contact_at, action.delivery_started_at = counted_at, None
    if recovery_case.last_customer_contact_at == counted_at:
        recovery_case.last_customer_contact_at = await _contact_before(
            session, recovery_case.id, without=action.id
        )
    recovery_case.version += 1
    await session.flush()
    await _read_limits_again(session, found)
    return True


async def _contact_before(
    session: AsyncSession, case_id: UUID, *, without: UUID
) -> datetime | None:
    """The latest moment at which another step of the case reached the customer or may have."""
    latest: datetime | None = await session.scalar(
        select(
            func.max(func.greatest(RecoveryAction.delivery_started_at, RecoveryAction.completed_at))
        ).where(
            RecoveryAction.recovery_case_id == case_id,
            RecoveryAction.id != without,
            or_(
                RecoveryAction.delivery_started_at.is_not(None),
                and_(
                    RecoveryAction.action_type.in_(
                        [item.value for item in CUSTOMER_CONTACT_ACTIONS]
                    ),
                    RecoveryAction.status == RecoveryActionStatus.SUCCEEDED.value,
                ),
            ),
        )
    )
    return latest


async def _read_limits_again(session: AsyncSession, found: LockedAddress) -> None:
    found.limits = await load_purchase_recovery_limits(
        session, purchase_id=found.purchase.id, account_id=found.attempt.account_id
    )


async def _two_words(
    session: AsyncSession,
    found: LockedAddress,
    delivery: MerchantDelivery,
    *,
    said: OutcomeReport,
    now: datetime,
) -> None:
    """The shop contradicts itself. So the letter may have left, and it counts from now on."""
    recovery_case = found.recovery_case
    action = await session.get_one(RecoveryAction, found.address.recovery_action_id)
    counted_at = delivery.returned_contact_at
    # One step again: with a contradiction no contact may stay given back.
    delivery.outcome_conflict_at, delivery.returned_contact_at = now, None
    if counted_at is not None:
        # A second letter may be on its way because of the first word. Nobody writes again before
        # a person has looked: an address that is still open ends with that, too.
        action.delivery_started_at = counted_at
        recovery_case.last_customer_contact_at = max(
            filter(None, (recovery_case.last_customer_contact_at, counted_at))
        )
        recovery_case.version += 1
        await session.flush()
        await _hand_open_cases_to_person(session, found)
    await _note(
        session,
        found,
        REPORTS_DISAGREE_EVENT,
        now=now,
        reason=said.reason.value if said.reason is not None else None,
        counts_as_contact=True,
        first=delivery.outcome,
        now_said=said.outcome.value,
    )


async def _hand_open_cases_to_person(session: AsyncSession, found: LockedAddress) -> None:
    give_to_person(found)
    others = await session.scalars(
        select(RecoveryCase)
        .where(
            RecoveryCase.purchase_id == found.purchase.id,
            RecoveryCase.id != found.recovery_case.id,
        )
        .execution_options(populate_existing=True)
    )
    for other in others:
        give_to_person(replace(found, recovery_case=other))


async def _note(
    session: AsyncSession,
    found: LockedAddress,
    event_type: str,
    *,
    now: datetime,
    counts_as_contact: bool,
    reason: str | None,
    **more: str | None,
) -> None:
    await append_recovery_audit_event(
        session,
        recovery_case_id=found.recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type=event_type,
            actor_type=RecoveryAuditActor.SYSTEM,
            recovery_action_id=found.address.recovery_action_id,
            event_data={
                "resume_session_id": str(found.address.id),
                "reported_by": "shop",
                "reason": reason,
                "counts_as_contact": counts_as_contact,
                **more,
            },
            occurred_at=now,
        ),
    )
