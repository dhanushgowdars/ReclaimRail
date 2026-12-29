import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
)

from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import Purchase, PurchasePaidSource, PurchaseStatus
from app.db.models.recovery import RecoveryCase
from app.domain.payments import STOP_RECOVERY_STATES
from app.domain.recovery import RecoveryCaseStatus
from app.integrations.razorpay.payment_links import (
    RazorpayPaymentLinkProvider,
)
from app.services.link_withdrawal import lost_link_is_searched
from app.services.purchase_service import (
    DEADLINE_REASONS,
    discover_pending_purchase_joins,
    settle_purchase_join,
)
from app.services.recovery_action_executor import DEFAULT_PAYMENT_LINK_LIFETIME
from app.services.recovery_compensation_service import (
    POSSIBLE_DOUBLE_PAYMENT_REASON,
    RecoveryCompensationCaseNotFoundError,
    RecoveryCompensationDisposition,
    RecoveryCompensationNotRequiredError,
    RecoveryCompensationProviderFailure,
    RecoveryCompensationResult,
    compensate_late_authorized_recovery,
)

LOGGER = logging.getLogger("reclaimrail.recovery-compensation")
SessionFactory = async_sessionmaker[AsyncSession]

COMPENSATABLE_CASE_STATUSES = (
    RecoveryCaseStatus.OPEN.value,
    RecoveryCaseStatus.PLANNING.value,
    RecoveryCaseStatus.AWAITING_APPROVAL.value,
    RecoveryCaseStatus.ESCALATED.value,
    RecoveryCaseStatus.READY.value,
    RecoveryCaseStatus.EXECUTING.value,
    RecoveryCaseStatus.WAITING.value,
)

STOP_RECOVERY_STATE_VALUES = tuple(state.value for state in STOP_RECOVERY_STATES)


@dataclass(frozen=True, slots=True)
class RecoveryCompensationBatchFailure:
    recovery_case_id: UUID
    error_type: str
    retryable: bool


@dataclass(frozen=True, slots=True)
class RecoveryCompensationBatchResult:
    discovered_case_ids: tuple[UUID, ...]
    compensation_results: tuple[
        RecoveryCompensationResult,
        ...,
    ]
    failures: tuple[
        RecoveryCompensationBatchFailure,
        ...,
    ]
    skipped_case_ids: tuple[UUID, ...]
    joined_purchases: int = 0

    @property
    def discovered(self) -> int:
        return len(self.discovered_case_ids)

    @property
    def cancelled(self) -> int:
        return sum(
            result.disposition is RecoveryCompensationDisposition.CANCELLED
            for result in self.compensation_results
        )

    @property
    def already_cancelled(self) -> int:
        return sum(
            result.disposition is RecoveryCompensationDisposition.ALREADY_CANCELLED
            for result in self.compensation_results
        )

    @property
    def escalated(self) -> int:
        return sum(
            result.disposition is RecoveryCompensationDisposition.ESCALATED
            for result in self.compensation_results
        )

    @property
    def deferred(self) -> int:
        return sum(
            result.disposition is RecoveryCompensationDisposition.DEFERRED
            for result in self.compensation_results
        )

    @property
    def retryable_failures(self) -> int:
        return sum(failure.retryable for failure in self.failures)

    @property
    def permanent_failures(self) -> int:
        return sum(not failure.retryable for failure in self.failures)

    @property
    def skipped(self) -> int:
        return len(self.skipped_case_ids)


def _require_timezone_aware(
    value: datetime,
) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(
            "Recovery compensation batch time must be timezone-aware",
        )


async def discover_compensatable_recovery_case_ids(
    session: AsyncSession,
    *,
    reference_time: datetime,
    batch_size: int,
) -> tuple[UUID, ...]:
    _require_timezone_aware(reference_time)

    if not 1 <= batch_size <= 100:
        raise ValueError(
            "Recovery compensation batch size must be between 1 and 100",
        )

    result = await session.execute(
        select(RecoveryCase.id)
        .join(
            PaymentAttempt,
            PaymentAttempt.id == RecoveryCase.payment_attempt_id,
        )
        .outerjoin(
            Purchase,
            Purchase.id == RecoveryCase.purchase_id,
        )
        .where(
            # A case already sent to a person for a double payment stays there.
            RecoveryCase.close_reason.is_distinct_from(POSSIBLE_DOUBLE_PAYMENT_REASON),
            RecoveryCase.status.in_(
                COMPENSATABLE_CASE_STATUSES,
            ),
            or_(
                and_(
                    Purchase.status == PurchaseStatus.PAID.value,
                    or_(
                        Purchase.paid_source == PurchasePaidSource.CUSTOMER_PAYMENT.value,
                        and_(
                            Purchase.paid_source == PurchasePaidSource.RECOVERY_LINK.value,
                            Purchase.possible_double_payment_at.is_not(None),
                        ),
                        # Paid on an address that was over, while a link was open again.
                        and_(
                            Purchase.paid_source == PurchasePaidSource.RESUMED_ORDER.value,
                            or_(
                                RecoveryCase.active_payment_link_id.is_not(None),
                                lost_link_is_searched(),
                            ),
                        ),
                        # Another case's link was paid for the same purchase.
                        Purchase.paid_recovery_case_id != RecoveryCase.id,
                    ),
                ),
                and_(
                    RecoveryCase.link_withdrawal_reason.is_not(None),
                    # Its link is over, and a person has the case for another reason.
                    or_(
                        RecoveryCase.link_withdrawal_reason.not_in(DEADLINE_REASONS),
                        RecoveryCase.status != RecoveryCaseStatus.ESCALATED.value,
                        RecoveryCase.active_payment_link_id.is_not(None),
                    ),
                ),
                # Attempts stored before purchases existed have no purchase yet.
                PaymentAttempt.current_state.in_(
                    STOP_RECOVERY_STATE_VALUES,
                ),
                PaymentAttempt.late_authorization_detected_at.is_not(None),
            ),
            or_(
                # A scheduled follow-up must not delay the first withdrawal.
                and_(
                    RecoveryCase.late_authorization_detected_at.is_(None),
                    or_(
                        RecoveryCase.link_withdrawal_reason.is_(None),
                        Purchase.status == PurchaseStatus.PAID.value,
                    ),
                ),
                RecoveryCase.next_action_at.is_(None),
                RecoveryCase.next_action_at <= reference_time,
            ),
        )
        .order_by(
            RecoveryCase.next_action_at.asc().nulls_first(),
            RecoveryCase.updated_at,
            RecoveryCase.id,
        )
        .limit(batch_size),
    )

    return tuple(
        result.scalars().all(),
    )


async def settle_purchase_joins(
    session_factory: SessionFactory,
    *,
    reference_time: datetime,
) -> int:
    """Merge orders found to belong to one shop purchase. Return how many merged."""
    _require_timezone_aware(reference_time)
    async with session_factory() as session:
        purchase_ids = await discover_pending_purchase_joins(session)
    settled = 0
    for purchase_id in purchase_ids:
        try:
            async with session_factory.begin() as session:
                settled += (
                    await settle_purchase_join(
                        session,
                        purchase_id=purchase_id,
                        settled_at=reference_time,
                    )
                    is not None
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            # Recovery stays paused for both purchases until this succeeds.
            LOGGER.exception("Could not join purchase %s", purchase_id)
    return settled


async def run_recovery_compensation_batch(
    session_factory: SessionFactory,
    *,
    provider: RazorpayPaymentLinkProvider,
    reference_time: datetime,
    batch_size: int = 25,
    payment_link_lifetime: timedelta = DEFAULT_PAYMENT_LINK_LIFETIME,
) -> RecoveryCompensationBatchResult:
    _require_timezone_aware(reference_time)
    joined_purchases = await settle_purchase_joins(
        session_factory,
        reference_time=reference_time,
    )

    async with session_factory() as discovery_session:
        case_ids = await discover_compensatable_recovery_case_ids(
            discovery_session,
            reference_time=reference_time,
            batch_size=batch_size,
        )

    compensation_results: list[RecoveryCompensationResult] = []

    failures: list[RecoveryCompensationBatchFailure] = []

    skipped_case_ids: list[UUID] = []

    for recovery_case_id in case_ids:
        try:
            result = await compensate_late_authorized_recovery(
                session_factory,
                recovery_case_id=(recovery_case_id),
                provider=provider,
                compensated_at=reference_time,
                payment_link_lifetime=payment_link_lifetime,
            )

            compensation_results.append(result)

        except asyncio.CancelledError:
            raise

        except RecoveryCompensationProviderFailure as error:
            failures.append(
                RecoveryCompensationBatchFailure(
                    recovery_case_id=(recovery_case_id),
                    error_type=type(error).__name__,
                    retryable=error.retryable,
                ),
            )

        except (
            RecoveryCompensationCaseNotFoundError,
            RecoveryCompensationNotRequiredError,
        ):
            skipped_case_ids.append(
                recovery_case_id,
            )

        except Exception as error:
            failures.append(
                RecoveryCompensationBatchFailure(
                    recovery_case_id=(recovery_case_id),
                    error_type=type(error).__name__,
                    retryable=False,
                ),
            )

    return RecoveryCompensationBatchResult(
        discovered_case_ids=case_ids,
        compensation_results=tuple(
            compensation_results,
        ),
        failures=tuple(failures),
        skipped_case_ids=tuple(
            skipped_case_ids,
        ),
        joined_purchases=joined_purchases,
    )
