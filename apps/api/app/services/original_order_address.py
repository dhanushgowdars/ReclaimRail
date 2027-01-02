"""What happens at an address on the original order: opening, answer of the browser, end.

Nothing here makes an address or a message. An opening asks Razorpay each time, compares the
answer with the stored facts under lock and runs every rule again. Whatever is unclear gives no
Checkout: silence is never "not paid" (DEC-192, contracts section 36).
"""

import hashlib
import hmac
import logging
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Final
from uuid import UUID

from sqlalchemy import ColumnElement, and_, exists, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.order_registration import OrderRegistration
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
from app.db.models.recovery import RecoveryAuditActor, RecoveryCase
from app.domain.purchase_endings.reports import can_change_again, why_not_to_ask
from app.domain.recovery import (
    DEFAULT_RECOVERY_POLICY,
    TEMPORARY_GUARDRAILS,
    RecoveryActionProposal,
    RecoveryActionType,
    RecoveryCaseSnapshot,
    RecoveryCaseStatus,
    RecoveryGuardrail,
    evaluate_recovery_proposal,
)
from app.domain.recovery.original_order import (
    AddressPage,
    AddressState,
    CheckoutStart,
    CloseReason,
    OrderFacts,
    PageAnswer,
    address_page,
    address_token_hash,
    answer_when_closed,
    may_offer_checkout,
    shown_reference,
)
from app.domain.strategy.options import Hint
from app.services.order_registration_facts import (
    check_registered_orders_soon,
    load_registered_orders,
)
from app.services.original_order_credit import MONEY_TAKEN, lock_cases_with_actions
from app.services.original_order_service import OriginalOrderLimits, OriginalOrderRules
from app.services.outage_holds import HoldPlace, LaterCheck, counts_holds, note_refusal
from app.services.page_sentences import sentence_now
from app.services.payment_locks import lock_payment_after_its_recovery
from app.services.pre_contact_check import (
    Clock,
    FreshAnswer,
    KnownFacts,
    OrderToPay,
    PreContactProblem,
    PreContactProviders,
    ask_razorpay,
    judge_answer,
    load_known_facts,
)
from app.services.purchase_service import (
    TERMINAL_CASE_STATUS_VALUES,
    lock_purchase_for_attempt,
)
from app.services.recovery_approval_service import unclear_failure_without_a_yes
from app.services.recovery_audit_store import (
    RecoveryAuditAppendRequest,
    append_recovery_audit_event,
)
from app.services.recovery_hints import hint_now
from app.services.recovery_incident_context import load_active_recovery_incident_context
from app.services.recovery_limits import (
    PurchaseRecoveryLimits,
    build_recovery_case_snapshot,
    load_purchase_recovery_limits,
)

LOGGER = logging.getLogger("reclaimrail.original-order")
SessionFactory = async_sessionmaker[AsyncSession]

NO_CONFIRMATION: Final = "payment_not_confirmed"
ADDRESS_ENDED_REASON: Final = "address_expired_without_recovery"
UNSENT = (
    DeliveryStatus.WAITING.value,
    DeliveryStatus.SENDING.value,
    DeliveryStatus.NEEDS_PERSON.value,
)


@dataclass(slots=True)
class LockedAddress:
    """The address with everything that decides about it. All rows are locked, address last."""

    address: ResumeSession
    recovery_case: RecoveryCase
    attempt: PaymentAttempt
    purchase: Purchase
    limits: PurchaseRecoveryLimits


async def lock_address(
    session: AsyncSession, address_id: UUID, *, now: datetime
) -> LockedAddress | None:
    case_id = await session.scalar(
        select(ResumeSession.recovery_case_id).where(ResumeSession.id == address_id)
    )
    if case_id is None:
        return None
    await lock_cases_with_actions(session, (case_id,))
    recovery_case = await session.get_one(
        RecoveryCase, case_id, with_for_update=True, populate_existing=True
    )
    attempt = await session.get_one(
        PaymentAttempt,
        recovery_case.payment_attempt_id,
        with_for_update=True,
        populate_existing=True,
    )
    purchase = await lock_purchase_for_attempt(session, attempt, observed_at=now)
    address = await session.get_one(
        ResumeSession, address_id, with_for_update=True, populate_existing=True
    )
    limits = await load_purchase_recovery_limits(
        session, purchase_id=purchase.id, account_id=attempt.account_id
    )
    return LockedAddress(address, recovery_case, attempt, purchase, limits)


async def reason_to_close(session: AsyncSession, found: LockedAddress) -> CloseReason | None:
    """What ends an address early. One place for the opening, the sending and the regular look."""
    address, recovery_case, purchase = found.address, found.recovery_case, found.purchase
    if purchase.status == PurchaseStatus.PAID.value:
        if (
            purchase.paid_source == PurchasePaidSource.RESUMED_ORDER.value
            and purchase.paid_recovery_case_id == recovery_case.id
        ):
            # Paid here. The address waits for Razorpay to take the money.
            return None
        return CloseReason.PURCHASE_PAID
    if purchase.id != address.purchase_id or purchase.joined_into_id is not None:
        return CloseReason.PURCHASE_JOINED
    if found.limits.customer_asked_to_stop:
        return CloseReason.CUSTOMER_STOPPED
    if found.limits.dispute_reported:
        return CloseReason.DISPUTE
    against = why_not_to_ask(
        found.limits.standing, amount_minor=address.amount_minor, currency=address.currency
    )
    if against is not None:
        # Razorpay would still take the money for this order. So the page closes.
        return (
            CloseReason.AMOUNT_CHANGED
            if can_change_again(against)
            else (CloseReason.PURCHASE_ENDED)
        )
    reported = await load_registered_orders(session, purchase_id=purchase.id)
    if not reported or reported[-1].provider_order_id != address.provider_order_id:
        # The customer started again in the shop, or the report was taken back.
        return CloseReason.NEWER_ORDER
    if recovery_case.status == RecoveryCaseStatus.ESCALATED.value:
        return CloseReason.NEEDS_PERSON
    if (
        recovery_case.status in TERMINAL_CASE_STATUS_VALUES
        or recovery_case.link_withdrawal_reason is not None
        or recovery_case.active_payment_link_id is not None
    ):
        return CloseReason.RECOVERY_ENDED
    return None


async def cancel_unsent_intent(
    session: AsyncSession, address: ResumeSession, *, problem: str
) -> None:
    """The shop must not tell its customer about an address that is over."""
    await session.execute(
        update(MerchantDelivery)
        .where(
            MerchantDelivery.resume_session_id == address.id,
            MerchantDelivery.kind == DeliveryKind.INTENT.value,
            MerchantDelivery.status.in_(UNSENT),
        )
        .values(
            status=DeliveryStatus.CANCELLED.value,
            problem=problem,
            next_attempt_at=None,
            claim_token=None,
            claim_expires_at=None,
        )
    )


def _next_step_of_case(
    found: LockedAddress, *, reason: CloseReason | None, now: datetime, not_before: datetime
) -> dict[str, object]:
    """Without a next step the case would wait for ever. The waiting times stay the policy's."""
    recovery_case, limits = found.recovery_case, found.limits
    if (
        recovery_case.status != RecoveryCaseStatus.WAITING.value
        or recovery_case.link_withdrawal_reason is not None
        or found.purchase.status == PurchaseStatus.PAID.value
        or reason in {CloseReason.NEEDS_PERSON, CloseReason.RECOVERY_ENDED}
    ):
        return {}
    if reason is CloseReason.DISPUTE:
        give_to_person(found)
        return {"case": "needs_person"}
    if found.address.payment_reported_at is not None:
        # A payment may be on its way. Nobody is asked again before that is settled.
        return {}
    # A look that every rule refuses for good would leave the case waiting without an end.
    ended: tuple[RecoveryCaseStatus, str] | None = None
    if reason in {CloseReason.CUSTOMER_STOPPED, CloseReason.PURCHASE_ENDED}:
        ended = RecoveryCaseStatus.CANCELLED, reason.value
    elif (
        limits.recovery_attempt_count >= DEFAULT_RECOVERY_POLICY.maximum_recovery_attempts
        or limits.customer_message_count >= DEFAULT_RECOVERY_POLICY.maximum_customer_messages
    ):
        ended = RecoveryCaseStatus.EXHAUSTED, ADDRESS_ENDED_REASON
    if ended is not None:
        recovery_case.status, recovery_case.close_reason = ended[0].value, ended[1]
        recovery_case.closed_at = now
        recovery_case.next_action_at = None
        recovery_case.version += 1
        return {"case": "ended", "case_close_reason": ended[1]}
    again = not_before
    if limits.last_customer_contact_at is not None:
        again = max(
            again, limits.last_customer_contact_at + DEFAULT_RECOVERY_POLICY.customer_quiet_period
        )
    recovery_case.next_action_at = again
    recovery_case.version += 1
    return {"case": "looks_again", "case_next_action_at": again.isoformat()}


async def end_address(
    session: AsyncSession,
    found: LockedAddress,
    *,
    reason: CloseReason | None,
    now: datetime,
    not_before: datetime | None = None,
) -> None:
    """Close the address, or let it expire when there is no reason. The purchase stays as it is.

    ``not_before``: the case is not looked at again earlier than this."""
    address = found.address
    address.state = (AddressState.CLOSED if reason is not None else AddressState.EXPIRED).value
    address.ended_at = now
    address.close_reason = reason.value if reason is not None else None
    await session.flush()
    await cancel_unsent_intent(
        session, address, problem=reason.value if reason is not None else "address_expired"
    )
    step = _next_step_of_case(found, reason=reason, now=now, not_before=not_before or now)
    await append_recovery_audit_event(
        session,
        recovery_case_id=found.recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type=(
                "action.pay_address.closed" if reason is not None else "action.pay_address.expired"
            ),
            actor_type=RecoveryAuditActor.POLICY,
            recovery_action_id=address.recovery_action_id,
            event_data={
                "resume_session_id": str(address.id),
                "reason": reason.value if reason is not None else None,
                "was_opened": address.opened_at is not None,
                **step,
            },
            occurred_at=now,
        ),
    )


async def _money_taken(session: AsyncSession, purchase: Purchase) -> bool:
    if purchase.paid_source == PurchasePaidSource.RECOVERY_LINK.value:
        return True
    state = await session.scalar(
        select(PaymentAttempt.current_state).where(
            PaymentAttempt.provider == purchase.provider,
            PaymentAttempt.provider_payment_id == purchase.paid_provider_payment_id,
        )
    )
    return state in MONEY_TAKEN


async def stored_answer(
    session: AsyncSession, address: ResumeSession, purchase: Purchase, *, now: datetime
) -> PageAnswer | None:
    """What is already certain without asking anybody. None: only a fresh check can tell."""
    if address.state == AddressState.PAID.value:
        return PageAnswer.ALREADY_PAID
    if purchase.status == PurchaseStatus.PAID.value:
        return (
            PageAnswer.ALREADY_PAID
            if await _money_taken(session, purchase)
            else PageAnswer.BEING_CONFIRMED
        )
    if address.payment_reported_at is not None:
        return PageAnswer.BEING_CONFIRMED
    if address.state == AddressState.CLOSED.value and address.close_reason is not None:
        return answer_when_closed(CloseReason(address.close_reason))
    if address.state == AddressState.EXPIRED.value or now >= address.expires_at:
        return PageAnswer.EXPIRED
    return None


@dataclass(frozen=True, slots=True)
class AddressDesk:
    """Answers one page of a customer. It holds the settings and asks nobody by itself."""

    session_factory: SessionFactory
    rules: OriginalOrderRules
    key_id: str
    key_secret: str = field(repr=False)

    async def _find(self, session: AsyncSession, token: str) -> ResumeSession | None:
        address: ResumeSession | None = await session.scalar(
            select(ResumeSession).where(
                ResumeSession.token_sha256 == address_token_hash(token),
                ResumeSession.account_id == self.rules.account_id,
            )
        )
        return address

    async def _facts(self, session: AsyncSession, address: ResumeSession) -> OrderFacts:
        number = await session.scalar(
            select(OrderRegistration.merchant_reference).where(
                OrderRegistration.provider == address.provider,
                OrderRegistration.account_id == address.account_id,
                OrderRegistration.provider_order_id == address.provider_order_id,
            )
        )
        return OrderFacts(
            shop_name=self.rules.shop_name,
            order_reference=shown_reference(number) if number is not None else None,
            amount_minor=address.amount_minor,
            currency=address.currency,
        )

    @counts_holds
    async def open(
        self, token: str, *, providers: PreContactProviders, clock: Clock
    ) -> AddressPage:
        """One opening, one answer. Checkout only when everything is known and nothing speaks
        against it."""
        async with self.session_factory.begin() as session:
            found = await self._find(session, token)
            if found is None:
                return address_page(PageAnswer.NOT_FOUND)
            order = await self._facts(session, found)
            asked = await self._prepare_question(session, found.id, now=clock())
        if isinstance(asked, PageAnswer):
            return address_page(asked, order=order)
        # No lock is held while Razorpay is asked.
        answer = await ask_razorpay(providers, asked, clock=clock)
        async with self.session_factory.begin() as session:
            decided = await self._decide(session, found.id, answer=answer, clock=clock)
            hint = (
                await self._hint(session, found.id, now=clock())
                if decided is PageAnswer.OPEN and not self._newest_hint
                else Hint.NONE
            )
        if decided is not PageAnswer.OPEN:
            return address_page(decided, order=order)
        if self._newest_hint:
            # The opening is stored and no lock is held. This can only cost the sentence.
            hint = await sentence_now(self.session_factory, found.id, now=clock())
        return address_page(
            decided,
            order=order,
            checkout=CheckoutStart(key_id=self.key_id, order_id=found.provider_order_id),
            hint=hint,
        )

    @property
    def _newest_hint(self) -> bool:
        return self.rules.hints and self.rules.newest_hint

    async def _hint(self, session: AsyncSession, address_id: UUID, *, now: datetime) -> Hint:
        """The hint that was stored with the address, while what it rests on is still the newest
        known. Anything new since then takes the sentence away and nothing else."""
        address = await session.get_one(ResumeSession, address_id)
        if address.hint is None:
            return Hint.NONE
        said = await hint_now(
            session, purchase_id=address.purchase_id, as_of=now, enabled=self.rules.hints
        )
        if said is None or (said.hint.value, said.diagnosis_id) != (
            address.hint,
            address.hint_diagnosis_id,
        ):
            return Hint.NONE
        return said.hint

    async def _prepare_question(
        self, session: AsyncSession, address_id: UUID, *, now: datetime
    ) -> KnownFacts | PageAnswer:
        """Count the read before it happens, so that reloading a page cannot flood Razorpay."""
        address = await session.get_one(
            ResumeSession, address_id, with_for_update=True, populate_existing=True
        )
        recovery_case = await session.get_one(RecoveryCase, address.recovery_case_id)
        purchase = await session.get_one(Purchase, recovery_case.purchase_id)
        certain = await stored_answer(session, address, purchase, now=now)
        if certain is not None:
            return certain
        limits = self.rules.limits
        if address.provider_check_count >= limits.reads_per_address or (
            address.last_provider_check_at is not None
            and now - address.last_provider_check_at < limits.read_pause
        ):
            return PageAnswer.CANNOT_CHECK
        address.provider_check_count += 1
        address.last_provider_check_at = now
        return await known_facts(session, address, purchase.id)

    async def _decide(
        self, session: AsyncSession, address_id: UUID, *, answer: FreshAnswer, clock: Clock
    ) -> PageAnswer:
        now = clock()
        found = await lock_address(session, address_id, now=now)
        if found is None:
            return PageAnswer.NOT_FOUND
        address, purchase = found.address, found.purchase
        certain = await stored_answer(session, address, purchase, now=now)
        if certain is not None:
            return certain
        if not may_offer_checkout(AddressState(address.state)):
            return PageAnswer.CANNOT_CHECK
        reason = await reason_to_close(session, found)
        if reason is not None:
            await end_address(session, found, reason=reason, now=now)
            return answer_when_closed(reason)
        wrong = judge_answer(answer, await known_facts(session, address, purchase.id), now=clock())
        if wrong is not None:
            if wrong in {
                PreContactProblem.PAYMENT_BEING_CHECKED,
                PreContactProblem.ATTEMPT_NOT_JUDGED,
            }:
                await check_registered_orders_soon(session, purchase_id=purchase.id, now=now)
            return {
                PreContactProblem.PAYMENT_BEING_CHECKED: PageAnswer.BEING_CONFIRMED,
                PreContactProblem.ATTEMPT_NOT_JUDGED: PageAnswer.WAIT,
            }.get(wrong, PageAnswer.CANNOT_CHECK)
        refused = await refusal_now(session, found, now=now)
        if refused is PageAnswer.CLOSED:
            await end_address(session, found, reason=CloseReason.NEEDS_PERSON, now=now)
            give_to_person(found)
        if refused is not None:
            return refused
        if address.opened_at is None:
            address.state = AddressState.OPENED.value
            address.opened_at = now
            await append_recovery_audit_event(
                session,
                recovery_case_id=found.recovery_case.id,
                request=RecoveryAuditAppendRequest(
                    event_type="action.pay_address.opened",
                    actor_type=RecoveryAuditActor.SYSTEM,
                    recovery_action_id=address.recovery_action_id,
                    event_data={"resume_session_id": str(address.id)},
                    occurred_at=now,
                ),
            )
        return PageAnswer.OPEN

    async def report(
        self, token: str, *, payment_id: str, signature: str, now: datetime
    ) -> AddressPage | None:
        """What the browser says after Checkout. A hint: only Razorpay's own word is a payment.

        None: the signature is not Razorpay's, or nobody opened this address. Nothing changed.
        """
        async with self.session_factory.begin() as session:
            found = await self._find(session, token)
            if found is None:
                return address_page(PageAnswer.NOT_FOUND)
            order = await self._facts(session, found)
            if found.opened_at is None or not checkout_signature_is_valid(
                self.key_secret,
                order_id=found.provider_order_id,
                payment_id=payment_id,
                signature=signature,
            ):
                return None
            answer = await self._store_report(session, found.id, payment_id=payment_id, now=now)
        return address_page(answer, order=order)

    async def _store_report(
        self, session: AsyncSession, address_id: UUID, *, payment_id: str, now: datetime
    ) -> PageAnswer:
        first = await session.get_one(ResumeSession, address_id)
        # Razorpay's event about this payment takes the same locks in the same order. So either
        # it is stored and seen here, or it comes later and sees this report.
        attempt = await lock_payment_after_its_recovery(
            session,
            provider=first.provider,
            provider_payment_id=payment_id,
            provider_order_id=first.provider_order_id,
        )
        recovery_case = await session.get_one(
            RecoveryCase, first.recovery_case_id, populate_existing=True
        )
        if attempt is not None:
            # Order first, then the purchase it was joined into.
            await lock_purchase_for_attempt(session, attempt, observed_at=now)
        purchase = await session.get_one(
            Purchase, recovery_case.purchase_id, with_for_update=True, populate_existing=True
        )
        address = await session.get_one(
            ResumeSession, address_id, with_for_update=True, populate_existing=True
        )
        if address.payment_reported_at is None:
            # A report can come after the case is over. Receipt and result then follow it.
            recovery_case.version += 1
            address.payment_reported_at = now
            address.reported_payment_id = payment_id
            if address.state == AddressState.OPENED.value:
                address.state = AddressState.PAYMENT_REPORTED.value
            await session.flush()
            if attempt is not None:
                # Razorpay's event was faster. The credit now gets its better reason.
                purchase = await lock_purchase_for_attempt(session, attempt, observed_at=now)
            await check_registered_orders_soon(session, purchase_id=purchase.id, now=now)
            await append_recovery_audit_event(
                session,
                recovery_case_id=address.recovery_case_id,
                request=RecoveryAuditAppendRequest(
                    event_type="action.pay_address.payment_reported",
                    actor_type=RecoveryAuditActor.SYSTEM,
                    recovery_action_id=address.recovery_action_id,
                    event_data={
                        "resume_session_id": str(address.id),
                        "provider_payment_id": payment_id,
                        "note": "Said by the browser. It is no payment until Razorpay confirms it",
                    },
                    occurred_at=now,
                ),
            )
        answer = await stored_answer(session, address, purchase, now=now)
        return answer if answer is not None else PageAnswer.BEING_CONFIRMED


async def known_facts(
    session: AsyncSession, address: ResumeSession, purchase_id: UUID
) -> KnownFacts:
    return await load_known_facts(
        session,
        purchase_id=purchase_id,
        recovery_case_id=address.recovery_case_id,
        to_pay=OrderToPay(address.provider_order_id, address.amount_minor, address.currency),
    )


async def snapshot_now(
    session: AsyncSession, found: LockedAddress, *, now: datetime
) -> RecoveryCaseSnapshot:
    recovery_case = found.recovery_case
    incident = await load_active_recovery_incident_context(
        session,
        source_incident_id=recovery_case.source_incident_id,
        currency=recovery_case.currency,
        payment_method=recovery_case.payment_method,
        payment_attempt_id=recovery_case.payment_attempt_id,
        as_of=now,
    )
    return build_recovery_case_snapshot(
        recovery_case,
        found.attempt,
        incident_severity=incident.severity if incident is not None else None,
        purchase_paid=found.purchase.status == PurchaseStatus.PAID.value,
        limits=found.limits,
    )


async def refusal_now(
    session: AsyncSession,
    found: LockedAddress,
    *,
    now: datetime,
    we_ask: bool = False,
    later: LaterCheck | None = None,
) -> PageAnswer | None:
    """Every rule of recovery again, at this moment. None: nothing speaks against paying.

    A day that the customer named, the asking of another agent and a message about another
    purchase that nobody has read hold back our asking (``we_ask``), and not a customer who opens
    the page by themselves. Four rules are about
    making or announcing a way to pay, and that is done: the number of tries and messages, the
    pause between messages, the open address itself, and the amount above which a person must
    have agreed before the address was made.

    ``later``: what the caller asks after this. Only the count of outages uses it.
    """
    snapshot = replace(
        await snapshot_now(session, found, now=now),
        recovery_attempt_count=0,
        customer_message_count=0,
        last_customer_contact_at=None,
        pay_address_live=found.limits.link_without_end,
    )
    if not we_ask:
        snapshot = replace(
            snapshot,
            customer_named_a_day=False,
            another_agent_until=None,
            another_agent_charge_open=False,
            customer_message_open=found.limits.own_message_open,
        )
    proposal = RecoveryActionProposal(
        action_type=RecoveryActionType.RESUME_ORIGINAL_ORDER,
        reason="The customer opened the address",
        amount_minor=found.address.amount_minor,
        currency=found.address.currency,
    )
    decision = evaluate_recovery_proposal(snapshot, proposal, evaluated_at=now)
    settled = frozenset({RecoveryGuardrail.AUTOMATIC_AMOUNT_LIMIT})
    note_refusal(
        HoldPlace.MESSAGE if we_ask else HoldPlace.PAGE,
        recovery_case_id=found.recovery_case.id,
        snapshot=snapshot,
        proposal=proposal,
        decision=decision,
        at=now,
        needs_a_yes=found.limits.uncertain_failure_until is not None,
        settled=settled,
        later=later,
    )
    against = set(decision.guardrails) - settled
    if not against:
        # The wait is over, but nobody decided about the failure. The address goes to a person.
        nobody_decided = (
            found.limits.uncertain_failure_until is not None
            and await unclear_failure_without_a_yes(
                session,
                recovery_case_id=found.recovery_case.id,
                purchase_id=found.purchase.id,
                at=now,
            )
        )
        return PageAnswer.CLOSED if nobody_decided else None
    if against & {
        RecoveryGuardrail.UNCERTAIN_FAILURE_HOLD,
        RecoveryGuardrail.PAYMENT_EVIDENCE_CONFLICT,
    }:
        return PageAnswer.WAIT
    if against <= TEMPORARY_GUARDRAILS:
        return PageAnswer.CANNOT_CHECK
    return PageAnswer.CLOSED


def give_to_person(found: LockedAddress) -> None:
    recovery_case = found.recovery_case
    if recovery_case.status in TERMINAL_CASE_STATUS_VALUES:
        return
    recovery_case.status = RecoveryCaseStatus.ESCALATED.value
    recovery_case.next_action_at = None
    recovery_case.version += 1


def checkout_signature_is_valid(
    key_secret: str, *, order_id: str, payment_id: str, signature: str
) -> bool:
    """Razorpay signs order and payment with the key secret. The order is ours, not the
    browser's, so an answer for another order never fits."""
    expected = hmac.new(
        key_secret.encode(), f"{order_id}|{payment_id}".encode(), hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected.encode(), signature.encode())


# --- The regular look. --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AddressLookResult:
    checked: int = 0
    closed: int = 0
    expired: int = 0
    given_to_person: int = 0
    failed: int = 0


def _unconfirmed(waited: datetime) -> ColumnElement[bool]:
    """Reported or authorised long ago, and still no money that Razorpay has taken."""
    return and_(
        ResumeSession.state != AddressState.PAID.value,
        RecoveryCase.status.not_in(
            (*TERMINAL_CASE_STATUS_VALUES, RecoveryCaseStatus.ESCALATED.value)
        ),
        or_(
            ResumeSession.payment_reported_at <= waited,
            and_(
                Purchase.paid_source == PurchasePaidSource.RESUMED_ORDER.value,
                Purchase.paid_recovery_case_id == RecoveryCase.id,
                Purchase.paid_at <= waited,
            ),
        ),
        ~exists().where(RecoveryCredit.purchase_id == Purchase.id),
    )


async def look_after_addresses(
    session_factory: SessionFactory,
    *,
    now: datetime,
    limits: OriginalOrderLimits,
    batch_size: int = 100,
) -> AddressLookResult:
    """Close, expire or hand over. It also runs while the switch is off, so that nothing stays
    open that was made before."""
    waited = now - limits.confirmation_wait
    async with session_factory() as session:
        ids = tuple(
            await session.scalars(
                select(ResumeSession.id)
                .join(RecoveryCase, RecoveryCase.id == ResumeSession.recovery_case_id)
                .join(Purchase, Purchase.id == RecoveryCase.purchase_id)
                .where(or_(ResumeSession.state.in_(LIVE_ADDRESS_STATES), _unconfirmed(waited)))
                .order_by(ResumeSession.expires_at, ResumeSession.id)
                .limit(batch_size)
            )
        )
    counted = {"closed": 0, "expired": 0, "given_to_person": 0, "failed": 0}
    for address_id in ids:
        try:
            async with session_factory.begin() as session:
                result = await _look_at(session, address_id, now=now, waited=waited)
        except Exception:
            # The next look tries again. One broken address must not keep the others open.
            LOGGER.exception("Could not look after address %s", address_id)
            result = "failed"
        if result is not None:
            counted[result] += 1
    return AddressLookResult(checked=len(ids), **counted)


async def _look_at(
    session: AsyncSession, address_id: UUID, *, now: datetime, waited: datetime
) -> str | None:
    found = await lock_address(session, address_id, now=now)
    if found is None:
        return None
    address, purchase, recovery_case = found.address, found.purchase, found.recovery_case
    live = address.state in LIVE_ADDRESS_STATES
    reason = await reason_to_close(session, found) if live else None
    if reason is not None:
        await end_address(session, found, reason=reason, now=now)
        return "closed"
    waiting_since = address.payment_reported_at or (
        purchase.paid_at if purchase.status == PurchaseStatus.PAID.value else None
    )
    if (
        address.state != AddressState.PAID.value
        and waiting_since is not None
        and waiting_since <= waited
        and recovery_case.status not in TERMINAL_CASE_STATUS_VALUES
        and recovery_case.status != RecoveryCaseStatus.ESCALATED.value
    ):
        if live:
            await end_address(session, found, reason=CloseReason.NEEDS_PERSON, now=now)
        give_to_person(found)
        recovery_case.close_reason = NO_CONFIRMATION
        await append_recovery_audit_event(
            session,
            recovery_case_id=recovery_case.id,
            request=RecoveryAuditAppendRequest(
                event_type="action.pay_address.payment_not_confirmed",
                actor_type=RecoveryAuditActor.POLICY,
                recovery_action_id=address.recovery_action_id,
                event_data={
                    "resume_session_id": str(address.id),
                    "provider_payment_id": (
                        address.reported_payment_id or purchase.paid_provider_payment_id
                    ),
                    "waiting_since": waiting_since.isoformat(),
                },
                occurred_at=now,
            ),
        )
        return "given_to_person"
    if (
        address.state in (AddressState.READY.value, AddressState.OPENED.value)
        and now >= address.expires_at
    ):
        await end_address(session, found, reason=None, now=now)
        return "expired"
    return None
