"""Facts about a whole purchase that every recovery decision must respect.

Planning, approval and execution all read them here, so a limit cannot hold in one
place and be missed in another. Callers that act on them hold the purchase lock.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import cache
from uuid import UUID

from sqlalchemy import ColumnElement, and_, exists, func, or_, select, union
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.db.models.contact_permission import ContactPermission, ContactPermissionSource
from app.db.models.customer_message import CustomerMessage
from app.db.models.original_order import (
    LIVE_ADDRESS_STATES,
    DeliveryKind,
    MerchantDelivery,
    ResumeSession,
)
from app.db.models.payment import PaymentAttempt
from app.db.models.payment_truth import PaymentTruthSnapshotRecord
from app.db.models.purchase import Purchase, PurchaseStatus
from app.db.models.recovery import RecoveryAction, RecoveryActionStatus, RecoveryCase
from app.db.models.webhook import WebhookEvent
from app.domain.incidents import IncidentSeverity
from app.domain.payments import (
    DEFAULT_FAILURE_POLICY,
    FailedPayment,
    FailurePolicy,
    PaymentState,
)
from app.domain.promises.promise import ContactHold
from app.domain.purchase_endings.reports import NOTHING_REPORTED, Standing, why_not_to_ask
from app.domain.recovery import (
    CUSTOMER_CONTACT_ACTIONS,
    DEFAULT_RECOVERY_POLICY,
    TEMPORARY_GUARDRAILS,
    RecoveryActionType,
    RecoveryCaseSnapshot,
    RecoveryCaseStatus,
    RecoveryGuardrail,
    RecoveryPolicyDecision,
)
from app.domain.recovery.contracts import PaymentTruthState
from app.services.awaited_readings import a_reading_is_awaited
from app.services.contact_permission_service import known_people, possible_stop_waits
from app.services.order_registration_facts import load_registered_orders
from app.services.outage_resumption import load_outage_resume_at
from app.services.outside_collection import (
    NOBODY_ELSE,
    OutsideCollection,
    load_outside_collection,
)
from app.services.payment_promise_store import load_promise_hold
from app.services.purchase_report_store import load_shop_standing
from app.services.purchase_service import DEADLINE_REASONS, TERMINAL_CASE_STATUS_VALUES
from app.services.recovery_stop_service import load_active_stop_scopes
from app.services.shop_identity_service import shop_is_not_proven

# A simulated run may put its own policy into the ``info`` of its own sessions. The product
# never does, so every product session uses the default.
FAILURE_POLICY_KEY = "failure_policy"
TEMPORARY_REFUSAL_RECHECK = timedelta(minutes=15)
# A day that a customer named can be days away, and a person or a payment can end it earlier.
NAMED_DAY_RECHECK = timedelta(hours=1)
# Every dispute event Razorpay documents. A closed dispute still needs a person.
DISPUTE_EVENTS = tuple(
    f"payment.dispute.{name}"
    for name in ("created", "under_review", "action_required", "won", "lost", "closed")
)


def failure_policy_of(session: AsyncSession) -> FailurePolicy:
    policy = session.info.get(FAILURE_POLICY_KEY, DEFAULT_FAILURE_POLICY)
    if not isinstance(policy, FailurePolicy):
        raise TypeError("The failure policy of a session must be a FailurePolicy")
    return policy


def link_needs_new_message_plan() -> ColumnElement[bool]:
    """A link exists, but the message that should carry it was cancelled or refused.

    New evidence cancels every waiting action. Without a new plan the customer would
    never hear about the link. An earlier contact does not count: it may have been about an
    address on the original order that is over by now.
    """
    messages = exists().where(
        RecoveryAction.recovery_case_id == RecoveryCase.id,
        RecoveryAction.action_type == RecoveryActionType.SEND_RECOVERY_MESSAGE.value,
    )
    ended = (RecoveryActionStatus.CANCELLED.value, RecoveryActionStatus.BLOCKED.value)
    return and_(
        RecoveryCase.active_payment_link_id.is_not(None),
        RecoveryCase.customer_contact_allowed.is_(True),
        messages.where(RecoveryAction.status.in_(ended)),
        ~messages.where(
            or_(
                RecoveryAction.status.not_in(ended),
                RecoveryAction.delivery_started_at.is_not(None),
            )
        ),
    )


async def plan_message_again_if_lost(
    session: AsyncSession,
    recovery_case: RecoveryCase,
    *,
    noticed_at: datetime,
) -> None:
    """Make a case whose message plan was lost due for planning. Holds the case lock."""
    await session.flush()
    if recovery_case.status == RecoveryCaseStatus.READY.value and await session.scalar(
        select(RecoveryCase.id).where(
            RecoveryCase.id == recovery_case.id, link_needs_new_message_plan()
        ),
    ):
        recovery_case.status = RecoveryCaseStatus.WAITING.value
        recovery_case.next_action_at = noticed_at


@dataclass(frozen=True, slots=True)
class PurchaseRecoveryLimits:
    recovery_attempt_count: int = 0
    last_customer_contact_at: datetime | None = None
    emergency_stops: tuple[str, ...] = ()
    uncertain_failure_until: datetime | None = None
    failure_policy: FailurePolicy = DEFAULT_FAILURE_POLICY
    join_pending: bool = False
    customer_message_count: int = 0
    dispute_reported: bool = False
    # A message waits for a person: one of this purchase, or one of the same customer about
    # another purchase at this shop that may be a stop. Or a model that may add care still reads
    # one of them.
    customer_message_open: bool = False
    # Only the first of these.
    own_message_open: bool = False
    customer_asked_to_stop: bool = False
    order_registration_open: bool = False
    new_order_until: datetime | None = None
    payment_evidence_conflict: bool = False
    outage_resume_at: datetime | None = None
    pay_address_live: bool = False
    # Another case's link has no confirmed end, and Razorpay has not confirmed that it is over.
    link_without_end: bool = False
    # What the shop reported about this purchase in signed messages.
    standing: Standing = NOTHING_REPORTED
    promise: ContactHold | None = None
    outside: OutsideCollection = NOBODY_ELSE


async def load_purchase_recovery_limits(
    session: AsyncSession,
    *,
    purchase_id: UUID | None,
    account_id: str | None,
    writing_to: tuple[str, Sequence[str]] | None = None,
) -> PurchaseRecoveryLimits:
    """``writing_to``: the key and the fingerprints of the person a message is about to leave to.
    Before the first message to a customer, nothing else says who they are."""
    stops = await load_active_stop_scopes(session, account_id=account_id)
    if purchase_id is None:
        return PurchaseRecoveryLimits(emergency_stops=stops)

    attempts, last_contact = (
        await session.execute(
            select(
                func.coalesce(func.sum(RecoveryCase.recovery_attempt_count), 0),
                func.max(RecoveryCase.last_customer_contact_at),
            ).where(RecoveryCase.purchase_id == purchase_id),
        )
    ).one()
    failures = await session.execute(
        select(
            PaymentAttempt.error_code,
            PaymentAttempt.error_reason,
            PaymentAttempt.state_event_created_at,
            PaymentAttempt.error_source,
            PaymentAttempt.method,
        ).where(
            PaymentAttempt.purchase_id == purchase_id,
            PaymentAttempt.current_state == PaymentState.FAILED.value,
        ),
    )
    join_pending = await session.scalar(
        select(
            exists().where(
                (Purchase.id == purchase_id) | (Purchase.joined_into_id == purchase_id),
                Purchase.joined_into_id.is_not(None),
                Purchase.joined_at.is_(None),
            ),
        ),
    )
    messages = await session.scalar(
        select(func.count())
        .select_from(RecoveryAction)
        .join(RecoveryCase, RecoveryCase.id == RecoveryAction.recovery_case_id)
        .where(
            RecoveryCase.purchase_id == purchase_id,
            RecoveryAction.action_type.in_([item.value for item in CUSTOMER_CONTACT_ACTIONS]),
            # A message with an unknown fate may have arrived, so it counts.
            or_(
                RecoveryAction.status == RecoveryActionStatus.SUCCEEDED.value,
                RecoveryAction.delivery_started_at.is_not(None),
            ),
        ),
    )
    # The shop writes to its customer when it gets our message about an address. From the first
    # try on it may have done so. Only its own certain "never written" takes that back.
    asked_the_shop = await session.scalar(
        select(func.count())
        .select_from(MerchantDelivery)
        .where(
            MerchantDelivery.purchase_id == purchase_id,
            MerchantDelivery.kind == DeliveryKind.INTENT.value,
            MerchantDelivery.attempt_count > 0,
            MerchantDelivery.returned_contact_at.is_(None),
        ),
    )
    policy = failure_policy_of(session)
    reported = await load_registered_orders(session, purchase_id=purchase_id)
    outside = await load_outside_collection(session, purchase_id)
    contacts = [at for at in (last_contact, outside.last_message_at) if at is not None]
    # Razorpay's answer may have left the payment without the name of its shop.
    shop_id = account_id or await session.scalar(
        select(Purchase.account_id).where(Purchase.id == purchase_id)
    )
    people = (
        *(await known_people(session, purchase_id)),
        *((writing_to,) if writing_to is not None else ()),
    )
    # Asked before what the answer leaves behind. The other way round, an answer stored between the
    # two questions would be seen by neither of them.
    awaited = await a_reading_is_awaited(
        session, purchase_id=purchase_id, account_id=shop_id, people=people
    )
    own_message = await customer_message_is_open(session, purchase_id)
    return PurchaseRecoveryLimits(
        recovery_attempt_count=int(attempts),
        last_customer_contact_at=max(contacts, default=None),
        emergency_stops=stops,
        uncertain_failure_until=policy.hold_end(
            FailedPayment(*failure) for failure in failures.tuples()
        ),
        failure_policy=policy,
        # Another order may belong to this purchase. Nobody can say yet whose it is.
        join_pending=bool(join_pending) or await shop_is_not_proven(session, purchase_id),
        customer_message_count=int(messages or 0) + int(asked_the_shop or 0) + outside.messages,
        dispute_reported=await dispute_is_reported(session, purchase_id),
        customer_message_open=awaited
        or own_message
        or await possible_stop_waits(session, account_id=shop_id, people=people),
        own_message_open=own_message,
        customer_asked_to_stop=await _customer_asked_to_stop(session, purchase_id),
        payment_evidence_conflict=await _payment_evidence_conflict(
            session, purchase_id, account_id
        ),
        outage_resume_at=await load_outage_resume_at(session, purchase_id=purchase_id),
        pay_address_live=bool(
            await session.scalar(
                select(
                    exists().where(
                        ResumeSession.purchase_id == purchase_id,
                        or_(
                            ResumeSession.state.in_(LIVE_ADDRESS_STATES),
                            # Over, but the browser reported a payment that is not settled.
                            and_(
                                ResumeSession.payment_reported_at.is_not(None),
                                ResumeSession.state != "paid",
                            ),
                        ),
                    ),
                ),
            ),
        ),
        link_without_end=bool(
            await session.scalar(
                select(
                    exists().where(
                        RecoveryCase.purchase_id == purchase_id,
                        RecoveryCase.link_withdrawal_reason.in_(DEADLINE_REASONS),
                        RecoveryCase.active_payment_link_id.is_not(None),
                        RecoveryCase.status.not_in(TERMINAL_CASE_STATUS_VALUES),
                    ),
                ),
            ),
        ),
        standing=await load_shop_standing(session, purchase_id=purchase_id),
        promise=await load_promise_hold(session, purchase_id),
        outside=outside,
        order_registration_open=any(order.open for order in reported),
        new_order_until=max(
            (order.new_order_until for order in reported if order.new_order_until is not None),
            default=None,
        ),
    )


async def _payment_evidence_conflict(
    session: AsyncSession, purchase_id: UUID, account_id: str | None
) -> bool:
    """The latest evidence about one payment contradicts itself or our record of it.

    A confirmed payment normally marks the purchase as paid, and that stops recovery first.
    Where the mark is missing, the evidence wins.
    """
    latest = (
        select(PaymentTruthSnapshotRecord.state, PaymentAttempt.account_id)
        .select_from(PaymentAttempt)
        .outerjoin(
            PaymentTruthSnapshotRecord,
            PaymentTruthSnapshotRecord.payment_attempt_id == PaymentAttempt.id,
        )
        .where(PaymentAttempt.purchase_id == purchase_id)
        .order_by(PaymentAttempt.id, PaymentTruthSnapshotRecord.version.desc())
        .distinct(PaymentAttempt.id)
    )
    unclear = {
        PaymentTruthState.SOURCE_CONFLICT.value,
        PaymentTruthState.PAYMENT_CONFIRMED.value,
    }
    return any(
        state in unclear or (account_id is not None and owner not in {None, account_id})
        for state, owner in (await session.execute(latest)).tuples()
    )


async def _customer_asked_to_stop(session: AsyncSession, purchase_id: UUID) -> bool:
    """The latest answer is a stop. A note in the shop's order never takes a stop back."""
    orders = select(Purchase.id).where(
        or_(Purchase.id == purchase_id, Purchase.joined_into_id == purchase_id),
    )
    latest = await session.scalar(
        select(ContactPermission.decision)
        .where(
            ContactPermission.purchase_id.in_(orders),
            ContactPermission.source != ContactPermissionSource.SHOP_ORDER.value,
        )
        .order_by(ContactPermission.sequence.desc())
        .limit(1),
    )
    return latest == "withdrawn"


async def customer_message_is_open(session: AsyncSession, purchase_id: UUID) -> bool:
    """A message of this purchase waits for a person, so recovery is paused."""
    orders = select(Purchase.id).where(
        or_(Purchase.id == purchase_id, Purchase.joined_into_id == purchase_id),
    )
    return bool(
        await session.scalar(
            select(
                exists().where(
                    CustomerMessage.purchase_id.in_(orders),
                    func.cardinality(CustomerMessage.review_reasons) > 0,
                    CustomerMessage.resolved_at.is_(None),
                ),
            ),
        ),
    )


async def dispute_is_reported(session: AsyncSession, purchase_id: UUID | None) -> bool:
    if purchase_id is None:
        return False
    entities = WebhookEvent.payload["payload"]
    payments = select(PaymentAttempt.provider_payment_id).where(
        PaymentAttempt.purchase_id == purchase_id,
    )
    return bool(
        await session.scalar(
            select(
                exists().where(
                    WebhookEvent.event_type.in_(DISPUTE_EVENTS),
                    or_(
                        entities["dispute"]["entity"]["payment_id"].astext.in_(payments),
                        entities["payment"]["entity"]["id"].astext.in_(payments),
                    ),
                ),
            ),
        ),
    )


@cache
def purchase_is_disputed() -> ColumnElement[bool]:
    """For a question about many cases: the disputed purchases are found once, from the events."""
    event, payment = aliased(WebhookEvent), aliased(PaymentAttempt)
    entities = event.payload["payload"]
    return RecoveryCase.purchase_id.in_(
        union(
            *(
                select(payment.purchase_id)
                .join(
                    event,
                    and_(
                        event.provider == payment.provider,
                        named.astext == payment.provider_payment_id,
                    ),
                )
                .where(event.event_type.in_(DISPUTE_EVENTS), payment.purchase_id.is_not(None))
                for named in (
                    entities["dispute"]["entity"]["payment_id"],
                    entities["payment"]["entity"]["id"],
                )
            )
        )
    )


@cache
def waits_with_a_dispute() -> ColumnElement[bool]:
    """A sleeping case that a person has to see now, whatever its next look was set to.

    Not when the purchase is paid: then no wait is left to end, and the money is settled as usual.
    """
    return and_(
        RecoveryCase.status == RecoveryCaseStatus.WAITING.value,
        RecoveryCase.link_withdrawal_reason.is_(None),
        exists().where(
            Purchase.id == RecoveryCase.purchase_id,
            Purchase.status == PurchaseStatus.UNPAID.value,
        ),
        purchase_is_disputed(),
    )


def build_recovery_case_snapshot(
    recovery_case: RecoveryCase,
    payment_attempt: PaymentAttempt,
    *,
    incident_severity: IncidentSeverity | None,
    purchase_paid: bool,
    limits: PurchaseRecoveryLimits,
) -> RecoveryCaseSnapshot:
    contacts = tuple(
        moment
        for moment in (recovery_case.last_customer_contact_at, limits.last_customer_contact_at)
        if moment is not None
    )
    ended = limits.standing.ended is not None
    promise = limits.promise
    return RecoveryCaseSnapshot(
        case_id=recovery_case.id,
        payment_attempt_id=recovery_case.payment_attempt_id,
        provider_payment_id=payment_attempt.provider_payment_id,
        payment_state=PaymentState(payment_attempt.current_state),
        amount_minor=recovery_case.amount_minor,
        currency=recovery_case.currency,
        payment_method=recovery_case.payment_method,
        status=RecoveryCaseStatus(recovery_case.status),
        recovery_attempt_count=max(
            recovery_case.recovery_attempt_count,
            limits.recovery_attempt_count,
        ),
        customer_contact_allowed=recovery_case.customer_contact_allowed,
        last_customer_contact_at=max(contacts, default=None),
        active_payment_link_id=recovery_case.active_payment_link_id,
        active_incident_severity=incident_severity,
        late_authorization_detected_at=(
            payment_attempt.late_authorization_detected_at
            or recovery_case.late_authorization_detected_at
        ),
        recovered_at=recovery_case.recovered_at,
        purchase_paid=purchase_paid,
        emergency_stops=limits.emergency_stops,
        uncertain_failure_until=limits.uncertain_failure_until,
        failure_policy=limits.failure_policy,
        purchase_join_pending=limits.join_pending,
        customer_message_count=limits.customer_message_count,
        dispute_reported=limits.dispute_reported,
        customer_message_open=limits.customer_message_open,
        customer_asked_to_stop=limits.customer_asked_to_stop,
        order_registration_open=limits.order_registration_open,
        new_order_until=limits.new_order_until,
        payment_evidence_conflict=limits.payment_evidence_conflict,
        outage_resume_at=limits.outage_resume_at,
        pay_address_live=limits.pay_address_live or limits.link_without_end,
        purchase_ended=ended,
        purchase_amount_changed=not ended
        and why_not_to_ask(
            limits.standing,
            amount_minor=recovery_case.amount_minor,
            currency=recovery_case.currency,
        )
        is not None,
        customer_named_a_day=promise is not None,
        promise_until=promise.until if promise is not None else None,
        another_agent_until=limits.outside.until,
        another_agent_charge_open=limits.outside.charge_not_checked,
        messages_by_another_agent=limits.outside.messages,
    )


def temporary_refusal_recheck_at(
    decision: RecoveryPolicyDecision,
    snapshot: RecoveryCaseSnapshot,
) -> datetime | None:
    """When to look again at a refusal that ends by itself, or None if it does not."""
    guardrails = set(decision.guardrails)
    if (
        RecoveryGuardrail.CONTACT_LIMIT_REACHED in guardrails
        and snapshot.messages_by_another_agent > 0
        and snapshot.active_payment_link_id is None
    ):
        # It does not end by itself. The next plan ends the case instead of leaving it asleep.
        return decision.evaluated_at + TEMPORARY_REFUSAL_RECHECK
    if not guardrails or not guardrails <= TEMPORARY_GUARDRAILS:
        return None
    if guardrails == {RecoveryGuardrail.OUTAGE_RESUMING}:
        # The turn is known to the minute, so nothing is gained by looking earlier or later.
        return snapshot.outage_resume_at
    moments = [decision.evaluated_at + TEMPORARY_REFUSAL_RECHECK]
    if RecoveryGuardrail.OUTAGE_RESUMING in guardrails and snapshot.outage_resume_at is not None:
        moments.append(snapshot.outage_resume_at)
    if (
        RecoveryGuardrail.UNCERTAIN_FAILURE_HOLD in guardrails
        and snapshot.uncertain_failure_until is not None
    ):
        moments.append(
            snapshot.failure_policy.next_check(
                snapshot.uncertain_failure_until,
                now=decision.evaluated_at,
            ),
        )
    if (
        RecoveryGuardrail.QUIET_PERIOD_ACTIVE in guardrails
        and snapshot.last_customer_contact_at is not None
    ):
        moments.append(
            snapshot.last_customer_contact_at + DEFAULT_RECOVERY_POLICY.customer_quiet_period,
        )
    if RecoveryGuardrail.NEW_ORDER_STARTED in guardrails and snapshot.new_order_until is not None:
        moments.append(snapshot.new_order_until)
    if (
        RecoveryGuardrail.ANOTHER_AGENT_COLLECTS in guardrails
        and snapshot.another_agent_until is not None
    ):
        moments.append(snapshot.another_agent_until)
    if RecoveryGuardrail.CUSTOMER_NAMED_A_DAY in guardrails:
        look = decision.evaluated_at + NAMED_DAY_RECHECK
        moments.append(min(look, snapshot.promise_until or look))
    return max(moments)
