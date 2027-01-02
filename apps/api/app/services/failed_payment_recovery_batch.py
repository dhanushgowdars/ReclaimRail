"""Open recovery for any failed payment, not only Payment Lab ones.

Off by default. A failed payment made on one of our own recovery links must not
open a second recovery, and how Razorpay marks such payments is still to be
confirmed in Test Mode. The markers checked here are the ones we send ourselves.

The switch for the original order opens a much smaller door: only orders that one shop itself
reported and Razorpay confirmed. An order of a link of ours is never among them (M3-14).
"""

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import cache
from uuid import UUID

from sqlalchemy import ColumnElement, and_, exists, func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from app.db.models.order_registration import OrderRegistration, OrderRegistrationStatus
from app.db.models.payment import PaymentAttempt, PaymentStateTransition
from app.db.models.payment_lab import PaymentLabRun
from app.db.models.purchase import Purchase, PurchaseStatus
from app.db.models.purchase_ending import PurchaseStatusReport
from app.db.models.recovery import (
    RecoveryAction,
    RecoveryActionStatus,
    RecoveryAuditActor,
    RecoveryCase,
)
from app.db.models.webhook import WebhookEvent
from app.domain.incidents.lifecycle import DEFAULT_LIFECYCLE_POLICY, LifecyclePolicy
from app.domain.investigation import InvestigationBudgets
from app.domain.payments import PaymentState
from app.domain.purchase_endings.reports import ENDS, MOST_REPORTS
from app.domain.purchase_endings.reports import PurchaseStatus as ShopSaid
from app.domain.recovery import (
    DEFAULT_RECOVERY_PLANNER_POLICY,
    ContactHoursPolicy,
    RecoveryActionType,
    RecoveryCaseStatus,
    RecoveryPlannerPolicy,
)
from app.integrations.gemini import EvidenceInvestigatorProvider, GeminiRecoveryPlanProvider
from app.services.assigned_purchases import purchase_groups
from app.services.contact_permission_service import (
    PERMISSION_WAIT,
    ContactKey,
    permission_was_given,
    purchase_channels,
    waits_for_permission,
)
from app.services.decision_intelligence import DecisionIntelligence
from app.services.link_withdrawal import AMOUNT_CHANGED_REASON
from app.services.original_order_service import OriginalOrderRules
from app.services.outage_holds import count_planning
from app.services.outage_resumption import join_resumption
from app.services.payment_check_service import check_purchase_payments_now
from app.services.payment_lab_recovery_service import reschedule_active_incident_wait
from app.services.payment_truth_reconciliation import CONTROLLED_SYNTHETIC_EVIDENCE_SOURCES
from app.services.purchase_ending_effects import the_shop_said
from app.services.recovery_agent_service import execute_recovery_agent
from app.services.recovery_approval_service import (
    DEFAULT_APPROVAL_THRESHOLD_MINOR,
    DEFAULT_APPROVAL_WINDOW,
)
from app.services.recovery_audit_store import (
    RecoveryAuditAppendRequest,
    append_recovery_audit_event,
)
from app.services.recovery_case_service import (
    RecoveryCaseCreationDisposition,
    create_or_get_recovery_case,
)
from app.services.recovery_decision_service import keep_unchanged_hold
from app.services.recovery_incident_context import load_active_recovery_incident_context
from app.services.recovery_limits import (
    dispute_is_reported,
    link_needs_new_message_plan,
    purchase_is_disputed,
    waits_with_a_dispute,
)

LOGGER = logging.getLogger("reclaimrail.failed-payment-recovery")
SessionFactory = async_sessionmaker[AsyncSession]

DEFAULT_SETTLE_DELAY = timedelta(seconds=60)
DEFAULT_CLAIM_TIMEOUT = timedelta(seconds=60)
MAXIMUM_FAILURE_AGE = timedelta(days=1)
RECOVERY_LINK_DESCRIPTION_PREFIX = "ReclaimRail recovery for payment"

NO_PERMISSION_REASON = "no_contact_permission"


@dataclass(frozen=True, slots=True)
class FailedPaymentRecoveryBatchResult:
    opened_case_ids: tuple[UUID, ...]
    planned_case_ids: tuple[UUID, ...]
    failed_ids: tuple[UUID, ...]
    waiting_for_permission_ids: tuple[UUID, ...] = ()
    ended_without_permission_ids: tuple[UUID, ...] = ()


def _require_timezone_aware(value: datetime) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Failed-payment recovery time must be timezone-aware")


def _belongs_to_payment_lab() -> ColumnElement[bool]:
    return exists().where(
        or_(
            PaymentLabRun.payment_attempt_id == PaymentAttempt.id,
            and_(
                PaymentLabRun.provider_order_id.is_not(None),
                PaymentLabRun.provider_order_id == PaymentAttempt.provider_order_id,
            ),
        ),
    )


def _shop_reference_known() -> ColumnElement[bool]:
    """Whether we know, or have asked Razorpay, which shop purchase the order is for."""
    order = aliased(Purchase)
    return or_(
        PaymentAttempt.merchant_reference.is_not(None),
        exists().where(
            order.provider == PaymentAttempt.provider,
            order.provider_reference == PaymentAttempt.provider_order_id,
            order.merchant_reference_checked_at.is_not(None),
        ),
    )


def _in_scope(only_orders_of: str | None) -> ColumnElement[bool]:
    """Everything, or only the orders that this one shop reported and Razorpay confirmed."""
    if only_orders_of is None:
        return true()
    return and_(
        PaymentAttempt.account_id == only_orders_of,
        exists().where(
            OrderRegistration.provider == PaymentAttempt.provider,
            OrderRegistration.account_id == only_orders_of,
            OrderRegistration.provider_order_id == PaymentAttempt.provider_order_id,
            OrderRegistration.status == OrderRegistrationStatus.VERIFIED.value,
        ),
    )


@cache
def _no_case_stands_against_it() -> ColumnElement[bool]:
    """A purchase has one case. Each new amount of the shop allows one more, never two at once.

    The older ones must have ended because of the amount, and the payment must have failed after
    the ones they are about. The amount of the newest of them again needs the word of the shop.
    Written once: putting it together takes longer than asking it, and it never changes.
    """
    earlier, about, newer = aliased(RecoveryCase), aliased(PaymentAttempt), aliased(RecoveryCase)
    stands = (
        exists()
        .where(
            earlier.purchase_id == PaymentAttempt.purchase_id,
            about.id == earlier.payment_attempt_id,
            or_(
                earlier.close_reason.is_distinct_from(AMOUNT_CHANGED_REASON),
                about.state_event_created_at >= PaymentAttempt.state_event_created_at,
            ),
        )
        .correlate(PaymentAttempt)
    )
    same_amount = (
        exists()
        .where(
            earlier.purchase_id == PaymentAttempt.purchase_id,
            earlier.amount_minor == PaymentAttempt.amount_minor,
            ~exists().where(
                newer.purchase_id == earlier.purchase_id,
                newer.opened_at > earlier.opened_at,
            ),
        )
        .correlate(PaymentAttempt)
    )
    return and_(~stands, or_(~same_amount, _the_shop_named_the_amount_again()))


def _the_shop_named_the_amount_again() -> ColumnElement[bool]:
    """After the last case was opened and before this payment failed, in its newest report.

    Read as in ``standing``: the highest number counts, two amounts with that number or too many
    reports say nothing, and an end is an end. Only reports with a checked signature are stored.
    """
    report, other = PurchaseStatusReport, aliased(PurchaseStatusReport)
    earlier = aliased(RecoveryCase)
    changes = and_(
        other.account_id == report.account_id,
        other.purchase_number == report.purchase_number,
        other.status == ShopSaid.AMOUNT_CHANGED.value,
    )
    is_newest = and_(
        report.status == ShopSaid.AMOUNT_CHANGED.value,
        ~exists().where(changes, other.sequence > report.sequence).correlate(report),
    )
    this_amount = and_(
        report.amount_minor == PaymentAttempt.amount_minor,
        report.currency == PaymentAttempt.currency,
    )
    count = select(func.count()).where(changes).correlate(report).scalar_subquery()
    return and_(
        the_shop_said(
            is_newest,
            this_amount,
            report.received_at < PaymentAttempt.state_event_created_at,
            ~exists()
            .where(
                earlier.purchase_id == PaymentAttempt.purchase_id,
                earlier.opened_at >= report.received_at,
            )
            .correlate(PaymentAttempt, report),
        ),
        ~the_shop_said(
            or_(
                report.status.in_([item.value for item in ENDS]),
                and_(is_newest, or_(~this_amount, count >= MOST_REPORTS)),
            )
        ),
    )


async def discover_unrecovered_failed_payment_ids(
    session: AsyncSession,
    *,
    reference_time: datetime,
    batch_size: int,
    settle_delay: timedelta = DEFAULT_SETTLE_DELAY,
    only_orders_of: str | None = None,
) -> tuple[UUID, ...]:
    """Failed payments that have settled and whose purchase has no case yet."""
    _require_timezone_aware(reference_time)
    entity = WebhookEvent.payload["payload"]["payment"]["entity"]
    result = await session.execute(
        select(PaymentAttempt.id)
        .join(Purchase, Purchase.id == PaymentAttempt.purchase_id)
        .join(WebhookEvent, WebhookEvent.id == PaymentAttempt.state_webhook_event_id)
        .where(
            PaymentAttempt.current_state == PaymentState.FAILED.value,
            PaymentAttempt.recovery_eligible.is_(True),
            PaymentAttempt.recovery_stopped_at.is_(None),
            PaymentAttempt.amount_minor > 0,
            PaymentAttempt.state_event_created_at <= reference_time - settle_delay,
            PaymentAttempt.state_event_created_at >= reference_time - MAXIMUM_FAILURE_AGE,
            Purchase.status == PurchaseStatus.UNPAID.value,
            _no_case_stands_against_it(),
            _in_scope(only_orders_of),
            ~_belongs_to_payment_lab(),
            func.lower(
                func.coalesce(WebhookEvent.payload["reclaimrail_evidence_source"].astext, ""),
            ).not_in(CONTROLLED_SYNTHETIC_EVIDENCE_SOURCES),
            Purchase.joined_at.is_(None),
            Purchase.joined_into_id.is_(None),
            _shop_reference_known(),
            # Four separate marks of a payment made on one of our own links.
            PaymentAttempt.recovery_action_id.is_(None),
            ~exists().where(
                RecoveryAction.provider_order_id.is_not(None),
                RecoveryAction.provider_order_id == PaymentAttempt.provider_order_id,
            ),
            entity["notes"]["recovery_action_id"].astext.is_(None),
            ~func.coalesce(entity["description"].astext, "").startswith(
                RECOVERY_LINK_DESCRIPTION_PREFIX,
            ),
        )
        .order_by(PaymentAttempt.state_event_created_at, PaymentAttempt.id)
        .limit(batch_size),
    )
    return tuple(result.scalars())


async def discover_plannable_case_ids(
    session: AsyncSession,
    *,
    reference_time: datetime,
    batch_size: int,
    claim_timeout: timedelta = DEFAULT_CLAIM_TIMEOUT,
    only_orders_of: str | None = None,
) -> tuple[UUID, ...]:
    """Cases never planned after a crash, waits that are now due, and waits with a dispute."""
    result = await session.execute(
        select(RecoveryCase.id)
        .join(PaymentAttempt, PaymentAttempt.id == RecoveryCase.payment_attempt_id)
        .where(
            _is_plannable(reference_time, claim_timeout),
            ~_belongs_to_payment_lab(),
            _in_scope(only_orders_of),
        )
        # A dispute first, so that a busy round cannot keep it from a person.
        .order_by(waits_with_a_dispute().desc(), RecoveryCase.updated_at, RecoveryCase.id)
        .limit(batch_size),
    )
    return tuple(result.scalars())


def _is_plannable(reference_time: datetime, claim_timeout: timedelta) -> ColumnElement[bool]:
    return and_(
        RecoveryCase.purchase_id.is_not(None),
        RecoveryCase.link_withdrawal_reason.is_(None),
        RecoveryCase.updated_at <= reference_time - claim_timeout,
        or_(
            # Also while a link is open. Nobody is asked again and a person gets the case, but the
            # link itself stays payable.
            waits_with_a_dispute(),
            and_(
                or_(
                    RecoveryCase.active_payment_link_id.is_(None),
                    link_needs_new_message_plan(),
                ),
                or_(
                    RecoveryCase.status == RecoveryCaseStatus.OPEN.value,
                    and_(
                        RecoveryCase.status == RecoveryCaseStatus.WAITING.value,
                        RecoveryCase.next_action_at <= reference_time,
                    ),
                    and_(waits_for_permission(), permission_was_given()),
                ),
            ),
        ),
    )


async def _wait_for_permission(
    session: AsyncSession, *, recovery_case_id: UUID, noticed_at: datetime
) -> None:
    """Do nothing for a customer nobody may contact, and say so.

    A link nobody can send would only cost a person's approval and stay open for nothing.
    """
    recovery_case = await session.scalar(
        select(RecoveryCase)
        .where(
            RecoveryCase.id == recovery_case_id,
            RecoveryCase.status.in_(
                (RecoveryCaseStatus.OPEN.value, RecoveryCaseStatus.WAITING.value),
            ),
        )
        .with_for_update(),
    )
    if recovery_case is None:
        return
    already_waiting = (
        recovery_case.status == RecoveryCaseStatus.WAITING.value
        and recovery_case.next_action_at is None
        and not recovery_case.customer_contact_allowed
    )
    recovery_case.status = RecoveryCaseStatus.WAITING.value
    recovery_case.next_action_at = None
    recovery_case.customer_contact_allowed = False
    if already_waiting:
        return
    recovery_case.version += 1
    await append_recovery_audit_event(
        session,
        recovery_case_id=recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type="case.waiting_for_permission",
            actor_type=RecoveryAuditActor.POLICY,
            event_data={"until": (recovery_case.opened_at + PERMISSION_WAIT).isoformat()},
            occurred_at=noticed_at,
        ),
    )


async def _end_without_permission(
    session_factory: SessionFactory,
    *,
    reference_time: datetime,
    batch_size: int,
    only_orders_of: str | None,
) -> tuple[UUID, ...]:
    ended = []
    async with session_factory.begin() as session:
        for recovery_case in await session.scalars(
            select(RecoveryCase)
            .join(PaymentAttempt, PaymentAttempt.id == RecoveryCase.payment_attempt_id)
            .where(
                waits_for_permission(),
                ~permission_was_given(),
                ~_belongs_to_payment_lab(),
                _in_scope(only_orders_of),
                RecoveryCase.opened_at <= reference_time - PERMISSION_WAIT,
                # The planner gives it to a person instead.
                ~waits_with_a_dispute(),
            )
            .order_by(RecoveryCase.opened_at)
            .limit(batch_size)
            .with_for_update(of=RecoveryCase, skip_locked=True),
        ):
            recovery_case.status = RecoveryCaseStatus.EXHAUSTED.value
            recovery_case.closed_at = reference_time
            recovery_case.close_reason = NO_PERMISSION_REASON
            recovery_case.version += 1
            await append_recovery_audit_event(
                session,
                recovery_case_id=recovery_case.id,
                request=RecoveryAuditAppendRequest(
                    event_type="case.ended_without_permission",
                    actor_type=RecoveryAuditActor.POLICY,
                    event_data={"close_reason": NO_PERMISSION_REASON},
                    occurred_at=reference_time,
                ),
            )
            ended.append(recovery_case.id)
    return tuple(ended)


async def _look_now_at_disputed_messages(
    session_factory: SessionFactory, *, reference_time: datetime, only_orders_of: str | None
) -> None:
    """A message or an address that waits for the morning is judged now when a dispute was stored.

    Only its time moves. The worker that would send it asks every rule first, as in the morning,
    and gives the case to a person. What is being sent right now has another status and is left
    alone, and so is a row that somebody holds.
    """
    async with session_factory.begin() as session:
        for action in await session.scalars(
            select(RecoveryAction)
            .join(RecoveryCase, RecoveryCase.id == RecoveryAction.recovery_case_id)
            .join(PaymentAttempt, PaymentAttempt.id == RecoveryCase.payment_attempt_id)
            .join(Purchase, Purchase.id == RecoveryCase.purchase_id)
            .where(
                RecoveryAction.action_type.in_(
                    (
                        RecoveryActionType.SEND_RECOVERY_MESSAGE.value,
                        RecoveryActionType.RESUME_ORIGINAL_ORDER.value,
                    )
                ),
                RecoveryAction.status == RecoveryActionStatus.SCHEDULED.value,
                RecoveryAction.execute_after > reference_time,
                RecoveryCase.status == RecoveryCaseStatus.READY.value,
                Purchase.status == PurchaseStatus.UNPAID.value,
                purchase_is_disputed(),
                _in_scope(only_orders_of),
            )
            .order_by(RecoveryAction.id)
            .with_for_update(of=RecoveryAction, skip_locked=True)
        ):
            action.execute_after = reference_time


async def _lock_waits_if_free(session: AsyncSession, recovery_case_id: UUID) -> bool:
    """Lock the waits of a case whose lock the caller holds. False: somebody holds one of them.

    The application takes an action before its case. Whoever holds the wait asks for this case
    next, so waiting for them with the case in hand would end one of the two (T-180).
    """
    waits = select(RecoveryAction.id).where(
        RecoveryAction.recovery_case_id == recovery_case_id,
        RecoveryAction.action_type == RecoveryActionType.WAIT.value,
        RecoveryAction.status == RecoveryActionStatus.SCHEDULED.value,
    )
    free = (await session.scalars(waits.with_for_update(skip_locked=True))).all()
    return len(free) == len((await session.scalars(waits)).all())


async def _claim_case(
    session: AsyncSession,
    *,
    recovery_case_id: UUID,
    claimed_at: datetime,
    claim_timeout: timedelta,
    incident_recheck_delay: timedelta,
    approval_threshold_minor: int,
    contact_hours: ContactHoursPolicy | None,
) -> bool:
    recovery_case = (
        await session.execute(
            select(RecoveryCase)
            .where(
                RecoveryCase.id == recovery_case_id,
                _is_plannable(claimed_at, claim_timeout),
            )
            .with_for_update(skip_locked=True),
        )
    ).scalar_one_or_none()
    if recovery_case is None:
        return False

    # A wait is only made longer while it is the answer. A dispute has to reach the planner.
    if recovery_case.status == RecoveryCaseStatus.WAITING.value and not await dispute_is_reported(
        session, recovery_case.purchase_id
    ):
        if not await _lock_waits_if_free(session, recovery_case.id):
            # Somebody works on this case. It stays due, so the next round takes it.
            return False
        if await keep_unchanged_hold(
            session,
            recovery_case,
            now=claimed_at,
            approval_threshold_minor=approval_threshold_minor,
            contact_hours=contact_hours,
            recheck_delay=incident_recheck_delay,
        ):
            return False
        incident = await load_active_recovery_incident_context(
            session,
            source_incident_id=recovery_case.source_incident_id,
            currency=recovery_case.currency,
            payment_method=recovery_case.payment_method,
            payment_attempt_id=recovery_case.payment_attempt_id,
            as_of=claimed_at,
        )
        # Only an outage that stops links may keep the case waiting, not every small one.
        if (
            incident is not None
            and incident.stops_recovery
            and await reschedule_active_incident_wait(
                session,
                recovery_case=recovery_case,
                rechecked_at=claimed_at,
                recheck_delay=incident_recheck_delay,
            )
        ):
            return False

    recovery_case.updated_at = claimed_at
    recovery_case.version += 1
    return True


async def _moment_to_plan(
    session: AsyncSession, *, purchase_id: UUID, round_began_at: datetime
) -> datetime:
    """Not before the newest payment fact of the purchase was stored.

    A payment can be stored while a round runs, and the round still finds it. Dated with the
    beginning of the round, its plan would know the payment but not its bank, because every
    reader leaves out what was stored after the moment it is asked about. Orders whose join is
    still on its way count too. What is stored after this question is seen by the plan itself,
    which reads the state of the purchase under its lock.
    """
    group = (await purchase_groups(session, [purchase_id])).get(purchase_id)
    newest = await session.scalar(
        select(func.max(PaymentStateTransition.processed_at))
        .join(PaymentAttempt, PaymentAttempt.id == PaymentStateTransition.payment_attempt_id)
        .where(PaymentAttempt.purchase_id.in_(group.ids if group is not None else [purchase_id]))
    )
    return max(round_began_at, newest) if newest is not None else round_began_at


async def run_failed_payment_recovery_batch(
    session_factory: SessionFactory,
    *,
    reference_time: datetime,
    provider: GeminiRecoveryPlanProvider | None = None,
    investigator_provider: EvidenceInvestigatorProvider | None = None,
    investigator_budgets: InvestigationBudgets | None = None,
    batch_size: int = 25,
    settle_delay: timedelta = DEFAULT_SETTLE_DELAY,
    claim_timeout: timedelta = DEFAULT_CLAIM_TIMEOUT,
    approval_threshold_minor: int = DEFAULT_APPROVAL_THRESHOLD_MINOR,
    approval_window: timedelta = DEFAULT_APPROVAL_WINDOW,
    planner_policy: RecoveryPlannerPolicy = DEFAULT_RECOVERY_PLANNER_POLICY,
    contact_key: ContactKey | None = None,
    lifecycle_policy: LifecyclePolicy = DEFAULT_LIFECYCLE_POLICY,
    contact_hours: ContactHoursPolicy | None = None,
    original_order: OriginalOrderRules | None = None,
    only_orders_of: str | None = None,
    intelligence: DecisionIntelligence | None = None,
) -> FailedPaymentRecoveryBatchResult:
    """Open and plan recovery, for everyone or only for the reported orders of one shop.

    Only a customer with a stored yes gets a link. For everyone else the case waits up to
    a day, in case the shop or an operator records one, and then ends. A dispute goes to a person
    either way.
    """
    _require_timezone_aware(reference_time)
    if not 1 <= batch_size <= 100:
        raise ValueError("Failed-payment recovery batch size must be between 1 and 100")

    async with session_factory() as session:
        payment_attempt_ids = await discover_unrecovered_failed_payment_ids(
            session,
            reference_time=reference_time,
            batch_size=batch_size,
            settle_delay=settle_delay,
            only_orders_of=only_orders_of,
        )
        waiting_case_ids = await discover_plannable_case_ids(
            session,
            reference_time=reference_time,
            batch_size=batch_size,
            claim_timeout=claim_timeout,
            only_orders_of=only_orders_of,
        )

    await _look_now_at_disputed_messages(
        session_factory, reference_time=reference_time, only_orders_of=only_orders_of
    )
    ended = await _end_without_permission(
        session_factory,
        reference_time=reference_time,
        batch_size=batch_size,
        only_orders_of=only_orders_of,
    )

    opened: list[UUID] = []
    failed: list[UUID] = []
    for payment_attempt_id in payment_attempt_ids:
        try:
            async with session_factory.begin() as session:
                attempt = await session.get_one(PaymentAttempt, payment_attempt_id)
                incident = await load_active_recovery_incident_context(
                    session,
                    source_incident_id=None,
                    currency=attempt.currency,
                    payment_method=attempt.method,
                    payment_attempt_id=attempt.id,
                    as_of=reference_time,
                )
                creation = await create_or_get_recovery_case(
                    session,
                    payment_attempt_id=payment_attempt_id,
                    opened_at=reference_time,
                    customer_contact_allowed=bool(
                        await purchase_channels(
                            session, purchase_id=attempt.purchase_id, key=contact_key
                        ),
                    ),
                    source_incident_id=incident.own_incident_id if incident is not None else None,
                )
                if (
                    creation.disposition is RecoveryCaseCreationDisposition.CREATED
                    and creation.recovery_case is not None
                ):
                    creation.recovery_case.updated_at = reference_time
                    opened.append(creation.recovery_case.id)
        except asyncio.CancelledError:
            raise
        except Exception:
            LOGGER.exception("Could not open recovery for payment attempt %s", payment_attempt_id)
            failed.append(payment_attempt_id)

    # Before anything is planned, so that a late case cannot jump the queue.
    await join_resumption(
        session_factory, recovery_case_ids=opened, now=reference_time, policy=lifecycle_policy
    )

    claimed = list(opened)
    for recovery_case_id in waiting_case_ids:
        async with session_factory.begin() as session:
            if await _claim_case(
                session,
                recovery_case_id=recovery_case_id,
                claimed_at=reference_time,
                claim_timeout=claim_timeout,
                incident_recheck_delay=planner_policy.incident_recheck_delay,
                approval_threshold_minor=approval_threshold_minor,
                contact_hours=contact_hours,
            ):
                claimed.append(recovery_case_id)

    planned: list[UUID] = []
    waiting_for_permission: list[UUID] = []
    for recovery_case_id in claimed:
        try:
            async with session_factory.begin() as session:
                claimed_case = await session.scalar(
                    select(RecoveryCase)
                    .where(RecoveryCase.id == recovery_case_id)
                    .with_for_update(),
                )
                channels = await purchase_channels(
                    session,
                    purchase_id=claimed_case.purchase_id if claimed_case is not None else None,
                    key=contact_key,
                )
                # Then a person gets the case. Nobody is contacted, so no permission is missing.
                disputed = claimed_case is not None and await dispute_is_reported(
                    session, claimed_case.purchase_id
                )
                if claimed_case is not None and (channels or disputed):
                    claimed_case.customer_contact_allowed = bool(channels)
                elif claimed_case is not None:
                    await _wait_for_permission(
                        session, recovery_case_id=recovery_case_id, noticed_at=reference_time
                    )
                purchase_id = claimed_case.purchase_id if claimed_case is not None else None
            if purchase_id is None or not (channels or disputed):
                waiting_for_permission.append(recovery_case_id)
                continue
            async with session_factory.begin() as session:
                await check_purchase_payments_now(
                    session, purchase_id=purchase_id, now=reference_time
                )
                planned_at = await _moment_to_plan(
                    session, purchase_id=purchase_id, round_began_at=reference_time
                )
            await execute_recovery_agent(
                session_factory,
                recovery_case_id=recovery_case_id,
                available_channels=channels,
                alternate_payment_methods=(),
                planned_at=planned_at,
                provider=provider,
                investigator_provider=investigator_provider,
                investigator_budgets=investigator_budgets,
                approval_threshold_minor=approval_threshold_minor,
                approval_window=approval_window,
                planner_policy=planner_policy,
                original_order=original_order,
                intelligence=intelligence,
            )
            planned.append(recovery_case_id)
        except asyncio.CancelledError:
            raise
        except Exception:
            # The case stays open and is picked up again when its claim expires.
            LOGGER.exception("Could not plan recovery case %s", recovery_case_id)
            failed.append(recovery_case_id)

    await count_planning(
        session_factory,
        [*opened, *waiting_case_ids],
        at=reference_time,
        approval_threshold_minor=approval_threshold_minor,
        contact_hours=contact_hours,
    )
    return FailedPaymentRecoveryBatchResult(
        opened_case_ids=tuple(opened),
        planned_case_ids=tuple(planned),
        failed_ids=tuple(failed),
        waiting_for_permission_ids=tuple(waiting_for_permission),
        ended_without_permission_ids=ended,
    )
