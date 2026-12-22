"""Open recovery for any failed payment, not only Payment Lab ones.

Off by default. A failed payment made on one of our own recovery links must not
open a second recovery, and how Razorpay marks such payments is still to be
confirmed in Test Mode. The markers checked here are the ones we send ourselves.
"""

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import ColumnElement, and_, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from app.db.models.payment import PaymentAttempt
from app.db.models.payment_lab import PaymentLabRun
from app.db.models.purchase import Purchase, PurchaseStatus
from app.db.models.recovery import RecoveryAction, RecoveryCase
from app.db.models.webhook import WebhookEvent
from app.domain.investigation import InvestigationBudgets
from app.domain.payments import PaymentState
from app.domain.recovery import (
    DEFAULT_RECOVERY_PLANNER_POLICY,
    RecoveryCaseStatus,
    RecoveryChannel,
    RecoveryPlannerPolicy,
)
from app.integrations.gemini import EvidenceInvestigatorProvider, GeminiRecoveryPlanProvider
from app.services.payment_lab_recovery_service import reschedule_active_incident_wait
from app.services.payment_truth_reconciliation import CONTROLLED_SYNTHETIC_EVIDENCE_SOURCES
from app.services.recovery_agent_service import execute_recovery_agent
from app.services.recovery_approval_service import (
    DEFAULT_APPROVAL_THRESHOLD_MINOR,
    DEFAULT_APPROVAL_WINDOW,
)
from app.services.recovery_case_service import (
    RecoveryCaseCreationDisposition,
    create_or_get_recovery_case,
)
from app.services.recovery_incident_context import load_active_recovery_incident_context
from app.services.recovery_limits import link_needs_new_message_plan

LOGGER = logging.getLogger("reclaimrail.failed-payment-recovery")
SessionFactory = async_sessionmaker[AsyncSession]

DEFAULT_SETTLE_DELAY = timedelta(seconds=60)
DEFAULT_CLAIM_TIMEOUT = timedelta(seconds=60)
MAXIMUM_FAILURE_AGE = timedelta(days=1)
RECOVERY_LINK_DESCRIPTION_PREFIX = "ReclaimRail recovery for payment"

# The channels this customer agreed to be contacted on. Empty means no contact.
ContactPermission = Callable[[PaymentAttempt], tuple[RecoveryChannel, ...]]


def no_contact(_: PaymentAttempt) -> tuple[RecoveryChannel, ...]:
    return ()


@dataclass(frozen=True, slots=True)
class FailedPaymentRecoveryBatchResult:
    opened_case_ids: tuple[UUID, ...]
    planned_case_ids: tuple[UUID, ...]
    failed_ids: tuple[UUID, ...]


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


async def discover_unrecovered_failed_payment_ids(
    session: AsyncSession,
    *,
    reference_time: datetime,
    batch_size: int,
    settle_delay: timedelta = DEFAULT_SETTLE_DELAY,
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
            ~exists().where(RecoveryCase.purchase_id == PaymentAttempt.purchase_id),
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
) -> tuple[UUID, ...]:
    """Cases never planned after a crash, and waits that are now due."""
    result = await session.execute(
        select(RecoveryCase.id)
        .join(PaymentAttempt, PaymentAttempt.id == RecoveryCase.payment_attempt_id)
        .where(_is_plannable(reference_time, claim_timeout), ~_belongs_to_payment_lab())
        .order_by(RecoveryCase.updated_at, RecoveryCase.id)
        .limit(batch_size),
    )
    return tuple(result.scalars())


def _is_plannable(reference_time: datetime, claim_timeout: timedelta) -> ColumnElement[bool]:
    return and_(
        RecoveryCase.purchase_id.is_not(None),
        or_(
            RecoveryCase.active_payment_link_id.is_(None),
            link_needs_new_message_plan(),
        ),
        RecoveryCase.link_withdrawal_reason.is_(None),
        RecoveryCase.updated_at <= reference_time - claim_timeout,
        or_(
            RecoveryCase.status == RecoveryCaseStatus.OPEN.value,
            and_(
                RecoveryCase.status == RecoveryCaseStatus.WAITING.value,
                RecoveryCase.next_action_at <= reference_time,
            ),
        ),
    )


async def _claim_case(
    session: AsyncSession,
    *,
    recovery_case_id: UUID,
    claimed_at: datetime,
    claim_timeout: timedelta,
    incident_recheck_delay: timedelta,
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

    if recovery_case.status == RecoveryCaseStatus.WAITING.value:
        incident = await load_active_recovery_incident_context(
            session,
            source_incident_id=recovery_case.source_incident_id,
            currency=recovery_case.currency,
            payment_method=recovery_case.payment_method,
        )
        if incident is not None and await reschedule_active_incident_wait(
            session,
            recovery_case=recovery_case,
            rechecked_at=claimed_at,
            recheck_delay=incident_recheck_delay,
        ):
            return False

    recovery_case.updated_at = claimed_at
    recovery_case.version += 1
    return True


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
    contact_permission: ContactPermission = no_contact,
) -> FailedPaymentRecoveryBatchResult:
    """Open and plan recovery.

    Without recorded consent the customer is not contacted and the link is prepared for
    the operator to share. That is the default, and the worker does not change it,
    because the product does not store consent for these customers yet.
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
        )
        waiting_case_ids = await discover_plannable_case_ids(
            session,
            reference_time=reference_time,
            batch_size=batch_size,
            claim_timeout=claim_timeout,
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
                )
                creation = await create_or_get_recovery_case(
                    session,
                    payment_attempt_id=payment_attempt_id,
                    opened_at=reference_time,
                    customer_contact_allowed=bool(contact_permission(attempt)),
                    source_incident_id=incident.incident_id if incident is not None else None,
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

    claimed = list(opened)
    for recovery_case_id in waiting_case_ids:
        async with session_factory.begin() as session:
            if await _claim_case(
                session,
                recovery_case_id=recovery_case_id,
                claimed_at=reference_time,
                claim_timeout=claim_timeout,
                incident_recheck_delay=planner_policy.incident_recheck_delay,
            ):
                claimed.append(recovery_case_id)

    planned: list[UUID] = []
    for recovery_case_id in claimed:
        try:
            async with session_factory() as session:
                planned_attempt = await session.scalar(
                    select(PaymentAttempt)
                    .join(RecoveryCase, RecoveryCase.payment_attempt_id == PaymentAttempt.id)
                    .where(RecoveryCase.id == recovery_case_id),
                )
            await execute_recovery_agent(
                session_factory,
                recovery_case_id=recovery_case_id,
                available_channels=(
                    contact_permission(planned_attempt) if planned_attempt is not None else ()
                ),
                alternate_payment_methods=(),
                planned_at=reference_time,
                provider=provider,
                investigator_provider=investigator_provider,
                investigator_budgets=investigator_budgets,
                approval_threshold_minor=approval_threshold_minor,
                approval_window=approval_window,
                planner_policy=planner_policy,
            )
            planned.append(recovery_case_id)
        except asyncio.CancelledError:
            raise
        except Exception:
            # The case stays open and is picked up again when its claim expires.
            LOGGER.exception("Could not plan recovery case %s", recovery_case_id)
            failed.append(recovery_case_id)

    return FailedPaymentRecoveryBatchResult(
        opened_case_ids=tuple(opened),
        planned_case_ids=tuple(planned),
        failed_ids=tuple(failed),
    )
