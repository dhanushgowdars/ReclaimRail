"""Bringing the two signed messages to the shop, and writing the second one (contracts, 36).

Each try is counted before it leaves and held for a limited time. A crash therefore leads to a
repeat of the same bytes under the same event, never to a lost or a changed message. Before the
message about an address leaves, everything that could speak against it is checked again.
"""

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Final
from uuid import UUID, uuid4

from sqlalchemy import ColumnElement, and_, exists, func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from app.db.models.order_registration import OrderRegistration, OrderRegistrationStatus
from app.db.models.original_order import (
    LIVE_ADDRESS_STATES,
    DeliveryKind,
    DeliveryStatus,
    MerchantDelivery,
    RecoveryCredit,
    ResumeSession,
)
from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import Purchase, PurchasePaidSource, PurchaseStatus
from app.db.models.purchase_ending import PurchaseStatusReport
from app.db.models.recovery import RecoveryAction, RecoveryAuditActor, RecoveryCase
from app.db.models.recovery_receipt import RecoveryReceipt
from app.domain.purchase_endings.reports import Standing, can_change_again, why_not_to_ask
from app.domain.recovery import ContactHoursPolicy, ContactRefusal, RecoveryCaseStatus
from app.domain.recovery.original_order import CloseReason, PageAnswer
from app.domain.recovery.shop_messages import (
    Credit,
    PurchaseResult,
    Reason,
    Result,
    body_again,
    delivery_headers,
    is_confirmed,
)
from app.integrations.razorpay.payment_customers import (
    RazorpayPaymentCustomerProvider,
    RazorpayPaymentCustomerProviderError,
)
from app.integrations.shop_messages import ShopMessenger
from app.services.awaited_readings import a_reading_is_awaited
from app.services.contact_permission_service import (
    ContactKey,
    Recipient,
    known_people,
    person_refusal,
    purchase_channels,
)
from app.services.order_registration_facts import load_registered_orders
from app.services.original_order_address import (
    LockedAddress,
    cancel_unsent_intent,
    end_address,
    give_to_person,
    known_facts,
    lock_address,
    reason_to_close,
    refusal_now,
    stored_answer,
)
from app.services.original_order_service import (
    OriginalOrderRules,
    next_message_number,
    waiting_message,
)
from app.services.outage_holds import counts_holds
from app.services.possible_stop_hold import (
    GIVEN_TO_PERSON_EVENT,
    GOES_ON_EVENT,
    WAITS_EVENT,
    NoSecondWord,
    StopHold,
    already_waits,
    approval_is_gone,
    load_stop_hold,
    record_hold,
)
from app.services.pre_contact_check import (
    Clock,
    FreshAnswer,
    KnownFacts,
    PreContactProviders,
    ask_razorpay,
    judge_answer,
)
from app.services.purchase_ending_effects import the_shop_said
from app.services.purchase_service import TERMINAL_CASE_STATUS_VALUES, purchase_is_paid_twice
from app.services.recovery_audit_store import (
    RecoveryAuditAppendRequest,
    append_recovery_audit_event,
)
from app.services.recovery_limits import load_purchase_recovery_limits
from app.services.recovery_message_executor import (
    note_recipient,
    person_to_write_to,
    remember_person,
)

LOGGER = logging.getLogger("reclaimrail.shop-messages")
SessionFactory = async_sessionmaker[AsyncSession]


# Longer than one request may take.
HOLD: Final = timedelta(minutes=1)
# When Razorpay cannot be asked, or something is in the way for a while.
LOOK_AGAIN: Final = timedelta(minutes=2)
# How long after its last change a case can still give a result. Older ones are history.
RESULT_LOOK_BACK: Final = timedelta(days=7)
# A report may have been taken before our last word and stored after it.
REPORT_ON_ITS_WAY: Final = timedelta(minutes=5)
ENDED_BY_PERSON = frozenset(
    {"approval_expired_without_execution", "approval_rejected_without_execution"}
)


@dataclass(frozen=True, slots=True)
class ShopDeliveryTools:
    rules: OriginalOrderRules
    messenger: ShopMessenger
    providers: PreContactProviders
    customers: RazorpayPaymentCustomerProvider
    contact_key: ContactKey | None = field(repr=False)
    contact_hours: ContactHoursPolicy | None


def _pauses(tools: ShopDeliveryTools, kind: str) -> tuple[timedelta, ...]:
    limits = tools.rules.limits
    return limits.intent_pauses if kind == DeliveryKind.INTENT.value else limits.result_pauses


@dataclass(frozen=True, slots=True)
class ShopDeliveryResult:
    written: int = 0
    confirmed: int = 0
    repeated: int = 0
    held_back: int = 0
    needs_person: int = 0
    failed: int = 0


@dataclass(frozen=True, slots=True)
class _Claim:
    delivery_id: UUID
    token: UUID
    body: bytes = field(repr=False)


def _due(now: datetime) -> ColumnElement[bool]:
    return or_(
        and_(
            MerchantDelivery.status == DeliveryStatus.WAITING.value,
            MerchantDelivery.next_attempt_at <= now,
        ),
        and_(
            MerchantDelivery.status == DeliveryStatus.SENDING.value,
            MerchantDelivery.claim_expires_at <= now,
        ),
    )


@counts_holds
async def deliver_shop_messages(
    session_factory: SessionFactory, *, tools: ShopDeliveryTools, clock: Clock, batch_size: int = 25
) -> ShopDeliveryResult:
    """Write the results that are due, then try each due message once."""
    written = await write_due_results(
        session_factory, rules=tools.rules, now=clock(), batch_size=batch_size
    )
    async with session_factory() as session:
        due = (
            await session.execute(
                select(MerchantDelivery.id, MerchantDelivery.resume_session_id)
                .where(MerchantDelivery.account_id == tools.rules.account_id, _due(clock()))
                .order_by(MerchantDelivery.next_attempt_at.nulls_first(), MerchantDelivery.id)
                .limit(batch_size)
            )
        ).tuples()
        messages = tuple(due)
        intents = set(
            await session.scalars(
                select(MerchantDelivery.id).where(
                    MerchantDelivery.id.in_([delivery_id for delivery_id, _ in messages]),
                    MerchantDelivery.kind == DeliveryKind.INTENT.value,
                )
            )
        )
    counted = {"confirmed": 0, "repeated": 0, "held_back": 0, "needs_person": 0, "failed": 0}
    for delivery_id, address_id in messages:
        try:
            if delivery_id in intents and address_id is not None:
                claim = await _claim_intent(
                    session_factory, delivery_id, address_id, tools=tools, clock=clock
                )
            else:
                async with session_factory.begin() as session:
                    claim = await _claim(session, delivery_id, tools=tools, now=clock())
            result = (
                await _send(session_factory, claim, tools=tools, clock=clock)
                if isinstance(claim, _Claim)
                else claim
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            # The message keeps its place and is tried again when its time comes.
            LOGGER.exception("Could not deliver message %s", delivery_id)
            result = "failed"
        counted[result] += 1
    return ShopDeliveryResult(written=written, **counted)


async def _claim(
    session: AsyncSession, delivery_id: UUID, *, tools: ShopDeliveryTools, now: datetime
) -> _Claim | str:
    """Take the message for one counted try. The caller has checked what must be true."""
    delivery = await session.scalar(
        select(MerchantDelivery)
        .where(MerchantDelivery.id == delivery_id, _due(now))
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )
    if delivery is None:
        return "held_back"
    if delivery.attempt_count > len(_pauses(tools, delivery.kind)):
        # The last try ended with a crash, so nobody knows whether it arrived.
        _give_up(delivery, problem="no_confirmation")
        return "needs_person"
    if delivery.kind == DeliveryKind.RESULT.value:
        still_true = await _is_still_true(session, delivery)
        if still_true is None:
            delivery.status = DeliveryStatus.WAITING.value
            delivery.next_attempt_at = now + LOOK_AGAIN
            delivery.claim_token = None
            delivery.claim_expires_at = None
            return "held_back"
        if not still_true:
            # A shop may hand out goods because of an old message. The new one follows.
            delivery.status = DeliveryStatus.CANCELLED.value
            delivery.problem = "no_longer_true"
            delivery.next_attempt_at = None
            delivery.claim_token = None
            delivery.claim_expires_at = None
            return "held_back"
    pay_url = (
        tools.rules.pay_url(delivery.resume_session_id)
        if delivery.kind == DeliveryKind.INTENT.value and delivery.resume_session_id is not None
        else None
    )
    try:
        body = body_again(delivery.message, delivery.body_sha256, pay_url=pay_url)
    except ValueError:
        # Another key or page address than before. Nothing else may go out under this event.
        _give_up(delivery, problem="message_cannot_be_repeated")
        return "needs_person"
    token = uuid4()
    delivery.status = DeliveryStatus.SENDING.value
    delivery.attempt_count += 1
    delivery.last_attempt_at = now
    delivery.next_attempt_at = None
    delivery.claim_token = token
    delivery.claim_expires_at = now + HOLD
    return _Claim(delivery.id, token, body)


def _give_up(delivery: MerchantDelivery, *, problem: str) -> None:
    delivery.status = DeliveryStatus.NEEDS_PERSON.value
    delivery.problem = problem
    delivery.next_attempt_at = None
    delivery.claim_token = None
    delivery.claim_expires_at = None


async def _send(
    session_factory: SessionFactory, claim: _Claim, *, tools: ShopDeliveryTools, clock: Clock
) -> str:
    answer = await tools.messenger.send(
        headers=delivery_headers(
            tools.rules.shop_secret,
            account_id=tools.rules.account_id,
            event_id=claim.delivery_id,
            sent_at=clock(),
            body=claim.body,
        ),
        body=claim.body,
    )
    async with session_factory.begin() as session:
        delivery = await session.get_one(MerchantDelivery, claim.delivery_id, with_for_update=True)
        if delivery.claim_token != claim.token:
            # Its time ran out and another worker has it, or it is no longer true.
            return "held_back"
        now = clock()
        if answer.status_code is not None and is_confirmed(
            answer.status_code, answer.body, event_id=delivery.id
        ):
            delivery.status = DeliveryStatus.CONFIRMED.value
            delivery.confirmed_at = now
            delivery.problem = None
            delivery.claim_token = None
            delivery.claim_expires_at = None
            return "confirmed"
        problem = (
            f"answered_{answer.status_code}" if answer.status_code is not None else "no_answer"
        )
        pauses = _pauses(tools, delivery.kind)
        if delivery.attempt_count > len(pauses):
            _give_up(delivery, problem=problem)
            return "needs_person"
        delivery.status = DeliveryStatus.WAITING.value
        delivery.next_attempt_at = now + pauses[delivery.attempt_count - 1]
        delivery.problem = problem
        delivery.claim_token = None
        delivery.claim_expires_at = None
        return "repeated"


# --- The message about an address. --------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Question:
    known: KnownFacts
    payment_id: str


async def _claim_intent(
    session_factory: SessionFactory,
    delivery_id: UUID,
    address_id: UUID,
    *,
    tools: ShopDeliveryTools,
    clock: Clock,
) -> _Claim | str:
    """The shop writes to its customer when it gets this. So every rule for a message holds."""
    async with session_factory.begin() as session:
        address = await session.get_one(ResumeSession, address_id)
        recovery_case = await session.get_one(RecoveryCase, address.recovery_case_id)
        attempt = await session.get_one(PaymentAttempt, recovery_case.payment_attempt_id)
        assert recovery_case.purchase_id is not None
        if await already_waits(session, recovery_case.purchase_id) or await a_reading_is_awaited(
            session,
            purchase_id=recovery_case.purchase_id,
            account_id=tools.rules.account_id,
            people=await known_people(session, recovery_case.purchase_id),
        ):
            # Razorpay cannot end this wait. The regular look ends what is over meanwhile.
            await _put_off(session, delivery_id, again_at=clock() + LOOK_AGAIN)
            return "held_back"
        question = _Question(
            await known_facts(session, address, recovery_case.purchase_id),
            attempt.provider_payment_id,
        )
    # No lock is held while Razorpay is asked.
    recipient: Recipient | None = None
    try:
        customer = await tools.customers.fetch_payment_customer(question.payment_id)
        recipient = Recipient(phone=customer.contact, email=customer.email)
    except RazorpayPaymentCustomerProviderError:
        LOGGER.warning("Could not read the customer of message %s", delivery_id)
    answer = await ask_razorpay(tools.providers, question.known, clock=clock)

    async with session_factory.begin() as session:
        now = clock()
        found = await lock_address(session, address_id, now=now)
        assert found is not None
        way = await _in_the_way(
            session,
            found,
            delivery_id=delivery_id,
            answer=answer,
            recipient=recipient,
            tools=tools,
            clock=clock,
        )
        if isinstance(way, datetime):
            await _put_off(session, delivery_id, again_at=way)
            return "held_back"
        claim = await _claim(session, delivery_id, tools=tools, now=now)
        if isinstance(claim, _Claim) and recipient is not None:
            if way.harmless:
                # Stored with the claim: the wait ends once, whatever becomes of this try.
                await record_hold(session, found, GOES_ON_EVENT, message_ids=way.harmless, at=now)
            await _count_contact(session, found, recipient=recipient, tools=tools, now=now)
        return claim


async def _in_the_way(
    session: AsyncSession,
    found: LockedAddress,
    *,
    delivery_id: UUID,
    answer: FreshAnswer,
    recipient: Recipient | None,
    tools: ShopDeliveryTools,
    clock: Clock,
) -> datetime | StopHold:
    """When to look again. Otherwise the message may leave, and says which wait ends with it. It
    ends what is over."""
    now, address = clock(), found.address
    later = now + LOOK_AGAIN
    if await stored_answer(session, address, found.purchase, now=now) is not None:
        # Paid, reported or over. The regular look ends an address whose time is up.
        if address.state not in LIVE_ADDRESS_STATES:
            await cancel_unsent_intent(session, address, problem=f"address_{address.state}")
        return later
    reason = await reason_to_close(session, found)
    if reason is not None:
        await end_address(session, found, reason=reason, now=now)
        return later
    person = person_to_write_to(recipient, tools.contact_key)
    if await a_reading_is_awaited(
        session,
        purchase_id=found.purchase.id,
        account_id=tools.rules.account_id,
        people=(person,) if person is not None else (),
    ):
        # Soon it holds nothing, or it waits for a person like every other message.
        return later
    hold = await _held_by_a_message(session, found, recipient=recipient, tools=tools, now=now)
    if hold is None:
        return later
    if address.expires_at - now < tools.rules.minimum_left:
        await _too_late_to_write(session, found, delivery_id=delivery_id, now=now)
        return later
    if (
        judge_answer(answer, await known_facts(session, address, found.purchase.id), now=clock())
        is not None
    ):
        return later
    # The shop writes to its customer because of this message, so it is our asking.
    purchase_id = found.purchase.id

    async def refuses(later: AsyncSession) -> str | None:
        if recipient is None:
            return "recipient_not_known"
        said = await _customer_refuses(later, purchase_id, recipient=recipient, tools=tools)
        return said.value if said is not None else None

    refused = await refusal_now(session, found, now=now, we_ask=True, later=refuses)
    if refused is PageAnswer.CLOSED:
        await end_address(session, found, reason=CloseReason.NEEDS_PERSON, now=now)
        give_to_person(found)
        return later
    if refused is not None or recipient is None:
        return later
    said_no = await _customer_refuses(session, purchase_id, recipient=recipient, tools=tools)
    if said_no is ContactRefusal.CANNOT_CHECK:
        # Nobody can tell whether this person asked us to stop.
        await end_address(session, found, reason=CloseReason.NEEDS_PERSON, now=now)
        give_to_person(found)
        return later
    if said_no is not None:
        found.recovery_case.customer_contact_allowed = False
        await end_address(session, found, reason=CloseReason.CUSTOMER_STOPPED, now=now)
        return later
    if tools.contact_hours is not None:
        hours = tools.contact_hours.of(tools.rules.account_id)
        if not hours.is_open(now):
            return hours.next_open(now)
    return hold


async def _too_late_to_write(
    session: AsyncSession, found: LockedAddress, *, delivery_id: UUID, now: datetime
) -> None:
    """Too little of the address is left for a customer who has to read a letter first."""
    delivery = await session.get_one(
        MerchantDelivery, delivery_id, with_for_update=True, populate_existing=True
    )
    if delivery.attempt_count == 0:
        # The shop never heard of it. The case is judged anew, and no contact was used.
        await end_address(session, found, reason=CloseReason.TOO_LITTLE_TIME, now=now)
    elif delivery.status == DeliveryStatus.WAITING.value or (
        # A try that is still running began in time. Its own worker stores the answer.
        delivery.claim_expires_at is not None and delivery.claim_expires_at <= now
    ):
        # The customer may have the letter already. So the address stays until its own end, and as
        # long as it is open no second one is made.
        _give_up(delivery, problem="too_little_time")


async def _held_by_a_message(
    session: AsyncSession,
    found: LockedAddress,
    *,
    recipient: Recipient | None,
    tools: ShopDeliveryTools,
    now: datetime,
) -> StopHold | None:
    """None: a message that may be a stop is in the way. It waits, or a person has the case."""
    hold = await load_stop_hold(
        session, found, writing_to=person_to_write_to(recipient, tools.contact_key)
    )
    refusal = hold.refusal
    if refusal is None and hold.unread:
        if not hold.unread <= hold.recorded:
            await record_hold(session, found, WAITS_EVENT, message_ids=hold.unread, at=now)
        # The next plan of this purchase must know whom the message holds.
        action = await session.get_one(RecoveryAction, found.address.recovery_action_id)
        if action.recipient_key_id is None:
            remember_person(action, recipient=recipient, key=tools.contact_key)
        return None
    if (
        refusal is None
        and (hold.harmless or hold.went_on_here)
        and await approval_is_gone(session, found, now=now)
    ):
        refusal = NoSecondWord.APPROVAL_NOT_VALID
    if refusal is None:
        return hold
    await record_hold(
        session,
        found,
        GIVEN_TO_PERSON_EVENT,
        message_ids=hold.unread | hold.harmless | hold.not_harmless,
        at=now,
        reason=refusal,
    )
    await end_address(session, found, reason=CloseReason.NEEDS_PERSON, now=now)
    give_to_person(found)
    return None


async def _customer_refuses(
    session: AsyncSession, purchase_id: UUID, *, recipient: Recipient, tools: ShopDeliveryTools
) -> ContactRefusal | None:
    """The yes for this purchase, and no "stop" of the same person on any other one.

    The shop chooses the channel. So a "no" on one of them counts for all.
    """
    channels = await purchase_channels(session, purchase_id=purchase_id, key=tools.contact_key)
    refusal: ContactRefusal | None = ContactRefusal.NOT_GIVEN
    for channel in channels:
        refusal = await person_refusal(
            session,
            recipient=recipient,
            account_id=tools.rules.account_id,
            channel=channel,
            key=tools.contact_key,
        )
        if refusal is not None:
            return refusal
    return refusal


async def _put_off(session: AsyncSession, delivery_id: UUID, *, again_at: datetime) -> None:
    """Not a try: nothing left. A message that was taken back meanwhile stays as it is."""
    delivery = await session.get_one(
        MerchantDelivery, delivery_id, with_for_update=True, populate_existing=True
    )
    if delivery.status == DeliveryStatus.SENDING.value:
        delivery.status = DeliveryStatus.WAITING.value
        delivery.claim_token = None
        delivery.claim_expires_at = None
    if delivery.status == DeliveryStatus.WAITING.value:
        delivery.next_attempt_at = again_at


async def _count_contact(
    session: AsyncSession,
    found: LockedAddress,
    *,
    recipient: Recipient,
    tools: ShopDeliveryTools,
    now: datetime,
) -> None:
    """From this moment the customer may hear from the shop, whatever the shop answers."""
    recovery_case = found.recovery_case
    action = await session.get_one(RecoveryAction, found.address.recovery_action_id)
    if action.delivery_started_at is not None:
        return
    note_recipient(action, recipient=recipient, key=tools.contact_key, at=now)
    recovery_case.last_customer_contact_at = now
    recovery_case.version += 1
    await append_recovery_audit_event(
        session,
        recovery_case_id=recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type="action.pay_address.shop_told",
            actor_type=RecoveryAuditActor.WORKER,
            recovery_action_id=action.id,
            event_data={"resume_session_id": str(found.address.id)},
            occurred_at=now,
        ),
    )


# --- The result. --------------------------------------------------------------------------------


async def write_due_results(
    session_factory: SessionFactory, *, rules: OriginalOrderRules, now: datetime, batch_size: int
) -> int:
    """One result for each ended case of a reported order, and a new one when it changes."""
    written = 0
    after: tuple[datetime, UUID] | None = None
    # A case that has nothing new to say writes nothing, so it never uses up the batch.
    while written < batch_size:
        async with session_factory() as session:
            page = await _cases_with_news(
                session, rules=rules, now=now, after=after, page_size=batch_size
            )
        for case_id, _ in page:
            try:
                async with session_factory.begin() as session:
                    written += await _write_result(session, case_id, rules=rules, now=now)
            except asyncio.CancelledError:
                raise
            except Exception:
                LOGGER.exception("Could not write the result of case %s", case_id)
        if len(page) < batch_size:
            break
        after = (page[-1][1], page[-1][0])
    return written


async def _cases_with_news(
    session: AsyncSession,
    *,
    rules: OriginalOrderRules,
    now: datetime,
    after: tuple[datetime, UUID] | None,
    page_size: int,
) -> list[tuple[UUID, datetime]]:
    """Ended cases with a receipt that no message has named, or with a report of the shop that is
    newer than our last word. The newest first. Whether there is news is decided afterwards."""
    order = OrderRegistration
    # One that was taken back never told the shop anything.
    told = and_(
        MerchantDelivery.purchase_id == RecoveryCase.purchase_id,
        MerchantDelivery.kind == DeliveryKind.RESULT.value,
        MerchantDelivery.status != DeliveryStatus.CANCELLED.value,
    )
    # A refund can be processed or fail long after the case ended.
    refunded = aliased(PaymentAttempt)
    refund_news = RecoveryCase.purchase_id.in_(
        select(refunded.purchase_id).where(refunded.refund_changed_at >= now - RESULT_LOOK_BACK)
    )
    last_word = (
        select(func.max(MerchantDelivery.created_at))
        .where(told)
        # It stands two levels deep, where nothing ties it to the case by itself.
        .correlate(RecoveryCase)
        .scalar_subquery()
    )
    found = await session.execute(
        select(RecoveryCase.id, RecoveryCase.updated_at)
        .join(PaymentAttempt, PaymentAttempt.id == RecoveryCase.payment_attempt_id)
        .join(Purchase, Purchase.id == RecoveryCase.purchase_id)
        .join(
            RecoveryReceipt,
            and_(
                RecoveryReceipt.recovery_case_id == RecoveryCase.id,
                RecoveryReceipt.superseded_at.is_(None),
                # The receipt already says what the case says now.
                RecoveryReceipt.seen_case_version == RecoveryCase.version,
            ),
        )
        .where(
            RecoveryCase.status.in_(
                (*TERMINAL_CASE_STATUS_VALUES, RecoveryCaseStatus.ESCALATED.value)
            ),
            or_(
                RecoveryCase.updated_at >= now - RESULT_LOOK_BACK,
                refund_news,
                # So can another payment. What counts is when we learned it. Its event may be late.
                and_(
                    Purchase.possible_double_payment_at.is_not(None),
                    Purchase.updated_at >= now - RESULT_LOOK_BACK,
                ),
            ),
            PaymentAttempt.account_id == rules.account_id,
            exists().where(
                order.provider == PaymentAttempt.provider,
                order.account_id == rules.account_id,
                order.provider_order_id == PaymentAttempt.provider_order_id,
                order.status == OrderRegistrationStatus.VERIFIED.value,
            ),
            or_(
                ~exists().where(
                    told,
                    MerchantDelivery.message["receipt_sha256"].astext
                    == RecoveryReceipt.document_sha256,
                ),
                # A report changes neither the case nor its receipt.
                the_shop_said(PurchaseStatusReport.received_at > last_word - REPORT_ON_ITS_WAY),
            ),
        )
        .where(
            or_(
                RecoveryCase.updated_at < after[0],
                and_(RecoveryCase.updated_at == after[0], RecoveryCase.id > after[1]),
            )
            if after is not None
            else true()
        )
        .order_by(RecoveryCase.updated_at.desc(), RecoveryCase.id)
        .limit(page_size)
    )
    return list(found.tuples())


async def _is_still_true(session: AsyncSession, delivery: MerchantDelivery) -> bool | None:
    """Whether a result that waits still says what happened. None: too early to say."""
    case_id = await session.scalar(
        select(RecoveryReceipt.recovery_case_id).where(
            RecoveryReceipt.document_sha256 == delivery.message["receipt_sha256"]
        )
    )
    if case_id is None:
        # Receipts are kept, so this does not happen. Without its proof nothing is claimed.
        return False
    recovery_case = await session.get_one(RecoveryCase, case_id, populate_existing=True)
    purchase = await session.get_one(Purchase, recovery_case.purchase_id, populate_existing=True)
    said = await _what_happened(session, recovery_case, purchase)
    return None if said is None else said.same_as(delivery.message)


async def _write_result(
    session: AsyncSession, case_id: UUID, *, rules: OriginalOrderRules, now: datetime
) -> bool:
    recovery_case = await session.get_one(RecoveryCase, case_id, with_for_update=True)
    purchase = await session.get_one(
        Purchase, recovery_case.purchase_id, with_for_update=True, populate_existing=True
    )
    receipt_sha256 = await session.scalar(
        select(RecoveryReceipt.document_sha256).where(
            RecoveryReceipt.recovery_case_id == case_id,
            RecoveryReceipt.superseded_at.is_(None),
            RecoveryReceipt.seen_case_version == recovery_case.version,
        )
    )
    said = await _what_happened(session, recovery_case, purchase)
    order = await _order_of(session, purchase)
    if receipt_sha256 is None or said is None or order is None:
        return False
    earlier = await session.scalar(
        select(MerchantDelivery)
        .where(
            MerchantDelivery.purchase_id == purchase.id,
            MerchantDelivery.kind == DeliveryKind.RESULT.value,
            # One that was taken back never told the shop anything.
            MerchantDelivery.status != DeliveryStatus.CANCELLED.value,
        )
        .order_by(MerchantDelivery.sequence.desc())
        .limit(1)
    )
    if earlier is not None and said.same_as(earlier.message):
        return False
    number = await next_message_number(session, purchase.id)
    message = PurchaseResult(
        event_id=uuid4(),
        sequence=number,
        created_at=now,
        purchase_number=order.merchant_reference,
        order_id=order.provider_order_id,
        amount_minor=order.amount_minor,
        currency=order.currency,
        result=said.result,
        credit=said.credit,
        reason=said.reason,
        payment_id=said.payment_id,
        receipt_sha256=receipt_sha256,
    )
    session.add(
        waiting_message(
            message,
            key=f"result:{purchase.id}:{number}",
            account_id=rules.account_id,
            purchase_id=purchase.id,
            resume_session_id=None,
        )
    )
    return True


async def _order_of(session: AsyncSession, purchase: Purchase) -> OrderRegistration | None:
    """The order whose payment counts, or else the newest one that the shop reported."""
    reported = [
        item
        for item in await load_registered_orders(session, purchase_id=purchase.id)
        if item.status == OrderRegistrationStatus.VERIFIED.value
    ]
    if not reported:
        return None
    paid_on = await session.scalar(
        select(PaymentAttempt.provider_order_id).where(
            PaymentAttempt.provider == purchase.provider,
            PaymentAttempt.provider_payment_id == purchase.paid_provider_payment_id,
        )
    )
    chosen = next((item for item in reported if item.provider_order_id == paid_on), reported[-1])
    return await session.get_one(OrderRegistration, chosen.registration_id)


@dataclass(frozen=True, slots=True)
class _Said:
    result: Result
    credit: Credit | None = None
    reason: Reason | None = None
    payment_id: str | None = None

    def same_as(self, message: dict[str, object]) -> bool:
        return (self.result, self.credit, self.reason, self.payment_id) == tuple(
            message.get(name) for name in ("result", "credit", "reason", "payment_id")
        )


def _is_on_its_way_back(payment: PaymentAttempt) -> bool:
    """All of it will be back with the customer when the refunds that were made are processed."""
    return (
        payment.refund_started_minor > 0
        and payment.amount_refunded_minor + payment.refund_started_minor >= payment.amount_minor
    )


async def _paid_against_the_shop(
    session: AsyncSession, recovery_case: RecoveryCase, purchase: Purchase, standing: Standing
) -> Reason | None:
    """The shop ended the purchase or changed its amount, and money came all the same.

    It must not hand out goods because of our message. Which came first does not matter: a person
    of the shop has to look either way.
    """
    paid = (
        await session.execute(
            select(PaymentAttempt.amount_minor, PaymentAttempt.currency).where(
                PaymentAttempt.provider == purchase.provider,
                PaymentAttempt.provider_payment_id == purchase.paid_provider_payment_id,
            )
        )
    ).one_or_none()
    amount, currency = paid or (recovery_case.amount_minor, recovery_case.currency)
    against = why_not_to_ask(standing, amount_minor=amount, currency=currency)
    if against is None:
        return None
    return Reason.AMOUNT_CHANGED if can_change_again(against) else Reason.PURCHASE_ENDED


async def _what_happened(
    session: AsyncSession, recovery_case: RecoveryCase, purchase: Purchase
) -> _Said | None:
    """None: too early to say, for example because the credit is not stored yet."""
    limits = await load_purchase_recovery_limits(
        session, purchase_id=purchase.id, account_id=purchase.account_id
    )
    if await purchase_is_paid_twice(session, purchase):
        return _Said(Result.NEEDS_ATTENTION, reason=Reason.POSSIBLE_DOUBLE_PAYMENT)
    if recovery_case.status == RecoveryCaseStatus.RECOVERED.value:
        credit = await session.scalar(
            select(RecoveryCredit).where(RecoveryCredit.purchase_id == purchase.id)
        )
        counted = (
            purchase.paid_provider_payment_id if credit is None else credit.provider_payment_id
        )
        payment = await session.scalar(
            select(PaymentAttempt)
            .where(
                PaymentAttempt.provider == purchase.provider,
                PaymentAttempt.provider_payment_id == counted,
            )
            .execution_options(populate_existing=True)
        )
        if payment is not None and payment.amount_refunded_minor >= payment.amount_minor:
            # The money went back. The shop must not hand out goods for it.
            return _Said(Result.NEEDS_ATTENTION, reason=Reason.PAYMENT_RETURNED)
        if payment is not None and payment.refund_unclear_minor:
            # Razorpay contradicts itself about a refund of it. A person has to look.
            return _Said(Result.NEEDS_ATTENTION, reason=Reason.CONFLICTING_EVIDENCE)
        against = await _paid_against_the_shop(session, recovery_case, purchase, limits.standing)
        if against is not None:
            return _Said(Result.NEEDS_ATTENTION, reason=against)
        if payment is not None and _is_on_its_way_back(payment):
            return None
        if credit is None and purchase.paid_source == PurchasePaidSource.RECOVERY_LINK.value:
            # The Outcome Ledger holds the evidence of a link. It keeps no row for its credit.
            return _Said(
                Result.RECOVERED,
                credit=Credit.PAID_ON_LINK,
                payment_id=purchase.paid_provider_payment_id,
            )
        if credit is None:
            return None
        return _Said(
            Result.RECOVERED,
            credit=Credit(credit.basis),
            payment_id=credit.provider_payment_id,
        )
    if recovery_case.status == RecoveryCaseStatus.ESCALATED.value:
        reason = Reason.OTHER
        if limits.dispute_reported:
            reason = Reason.DISPUTE
        elif limits.payment_evidence_conflict:
            reason = Reason.CONFLICTING_EVIDENCE
        return _Said(Result.NEEDS_ATTENTION, reason=reason)
    if purchase.status == PurchaseStatus.PAID.value:
        if purchase.paid_source != PurchasePaidSource.CUSTOMER_PAYMENT.value:
            # Paid through us. The case is still on its way to "recovered".
            return None
        against = await _paid_against_the_shop(session, recovery_case, purchase, limits.standing)
        if against is not None:
            return _Said(Result.NEEDS_ATTENTION, reason=against)
        return _Said(Result.STOPPED, reason=Reason.PAID_WITHOUT_US)
    if limits.standing.ended is not None:
        return _Said(Result.STOPPED, reason=Reason.PURCHASE_ENDED)
    if limits.customer_asked_to_stop:
        return _Said(Result.STOPPED, reason=Reason.CUSTOMER_STOPPED)
    if recovery_case.close_reason in ENDED_BY_PERSON:
        return _Said(Result.STOPPED, reason=Reason.ENDED_BY_PERSON)
    return _Said(Result.STOPPED, reason=Reason.NO_CONFIRMED_PAYMENT)
