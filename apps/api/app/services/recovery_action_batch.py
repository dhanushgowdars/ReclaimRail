import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta
from http import HTTPStatus
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
)

from app.db.models.recovery import (
    RecoveryAction,
    RecoveryActionStatus,
    RecoveryCase,
)
from app.domain.recovery import ContactHoursPolicy, RecoveryActionType, RecoveryCaseStatus
from app.integrations.razorpay.payment_customers import (
    RazorpayPaymentCustomerProvider,
)
from app.integrations.razorpay.payment_links import (
    RazorpayPaymentLinkProvider,
)
from app.services.original_order_service import (
    OriginalOrderRules,
    discover_due_original_order_actions,
    make_pay_address,
)
from app.services.outage_holds import counts_holds
from app.services.recovery_action_executor import (
    DEFAULT_ACTION_CLAIM_TIMEOUT,
    DEFAULT_MAXIMUM_EXECUTION_ATTEMPTS,
    DEFAULT_PAYMENT_LINK_LIFETIME,
    RecoveryActionExecutionDisposition,
    RecoveryActionExecutionResult,
    RecoveryActionInProgressError,
    RecoveryActionNotDueError,
    RecoveryActionNotExecutableError,
    RecoveryActionProviderFailure,
    execute_recovery_payment_link_action,
    search_unconfirmed_payment_link,
)
from app.services.recovery_approval_service import (
    DEFAULT_APPROVAL_THRESHOLD_MINOR,
    expire_pending_recovery_approvals,
)

SessionFactory = async_sessionmaker[AsyncSession]


@dataclass(frozen=True, slots=True)
class RecoveryActionBatchFailure:
    action_id: UUID
    error_type: str
    retryable: bool


@dataclass(frozen=True, slots=True)
class RecoveryActionBatchResult:
    discovered_action_ids: tuple[UUID, ...]
    execution_results: tuple[
        RecoveryActionExecutionResult,
        ...,
    ]
    failures: tuple[
        RecoveryActionBatchFailure,
        ...,
    ]
    skipped_action_ids: tuple[UUID, ...]
    expired_approvals: int = 0

    @property
    def discovered(self) -> int:
        return len(
            self.discovered_action_ids,
        )

    @property
    def succeeded(self) -> int:
        return sum(
            result.disposition is RecoveryActionExecutionDisposition.SUCCEEDED
            for result in self.execution_results
        )

    @property
    def already_succeeded(self) -> int:
        return sum(
            result.disposition is RecoveryActionExecutionDisposition.ALREADY_SUCCEEDED
            for result in self.execution_results
        )

    @property
    def policy_denied(self) -> int:
        denied = {
            RecoveryActionExecutionDisposition.POLICY_BLOCKED,
            RecoveryActionExecutionDisposition.POLICY_ESCALATED,
            RecoveryActionExecutionDisposition.POLICY_STOPPED,
            RecoveryActionExecutionDisposition.APPROVAL_INVALIDATED,
            RecoveryActionExecutionDisposition.RETURNED_FOR_APPROVAL,
        }

        return sum(result.disposition in denied for result in self.execution_results)

    @property
    def needs_check(self) -> int:
        return sum(
            result.disposition is RecoveryActionExecutionDisposition.NEEDS_CHECK
            for result in self.execution_results
        )

    @property
    def needs_person(self) -> int:
        return sum(
            result.disposition is RecoveryActionExecutionDisposition.NEEDS_PERSON
            for result in self.execution_results
        )

    @property
    def retryable_failures(self) -> int:
        return sum(failure.retryable for failure in self.failures)

    @property
    def permanent_failures(self) -> int:
        return sum(not failure.retryable for failure in self.failures)

    @property
    def skipped(self) -> int:
        return len(
            self.skipped_action_ids,
        )


def _require_timezone_aware(
    value: datetime,
) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(
            "Recovery action batch time must be timezone-aware",
        )


async def discover_executable_recovery_action_ids(
    session: AsyncSession,
    *,
    reference_time: datetime,
    batch_size: int,
    claim_timeout: timedelta = (DEFAULT_ACTION_CLAIM_TIMEOUT),
    maximum_attempts: int = (DEFAULT_MAXIMUM_EXECUTION_ATTEMPTS),
) -> tuple[UUID, ...]:
    _require_timezone_aware(
        reference_time,
    )

    if not 1 <= batch_size <= 100:
        raise ValueError(
            "Recovery action batch size must be between 1 and 100",
        )

    if claim_timeout <= timedelta(0):
        raise ValueError(
            "Recovery action claim timeout must be positive",
        )

    if maximum_attempts < 1:
        raise ValueError(
            "Maximum execution attempts must be positive",
        )

    stale_before = reference_time - claim_timeout

    result = await session.execute(
        select(RecoveryAction.id)
        .join(RecoveryCase, RecoveryCase.id == RecoveryAction.recovery_case_id)
        .where(
            RecoveryAction.action_type == RecoveryActionType.CREATE_PAYMENT_LINK.value,
            or_(
                RecoveryAction.execution_attempt_count - RecoveryAction.rate_limit_count
                < maximum_attempts,
                # A lost last attempt still has to be looked up.
                RecoveryAction.status == RecoveryActionStatus.EXECUTING.value,
                # Without attempts left the executor hands the case to a person. Skipping it
                # here would leave it waiting unnoticed.
                RecoveryAction.status == RecoveryActionStatus.FAILED.value,
            ),
            or_(
                RecoveryAction.status == RecoveryActionStatus.ALLOWED.value,
                and_(
                    RecoveryAction.status == RecoveryActionStatus.SCHEDULED.value,
                    RecoveryAction.execute_after.is_not(None),
                    RecoveryAction.execute_after <= reference_time,
                ),
                and_(
                    RecoveryAction.status == RecoveryActionStatus.FAILED.value,
                    # A case in any other state was handed over, closed or answered.
                    RecoveryCase.status == RecoveryCaseStatus.READY.value,
                    or_(
                        RecoveryAction.execute_after.is_(None),
                        RecoveryAction.execute_after <= reference_time,
                    ),
                ),
                and_(
                    RecoveryAction.status == RecoveryActionStatus.EXECUTING.value,
                    or_(
                        RecoveryAction.started_at.is_(None),
                        RecoveryAction.started_at <= stale_before,
                    ),
                ),
            ),
        )
        .order_by(
            RecoveryAction.execute_after.asc().nulls_first(),
            RecoveryAction.created_at,
            RecoveryAction.id,
        )
        .limit(batch_size),
    )

    return tuple(
        result.scalars().all(),
    )


async def discover_due_link_search_ids(
    session: AsyncSession,
    *,
    reference_time: datetime,
    batch_size: int,
) -> tuple[UUID, ...]:
    """Unconfirmed links that are due another search.

    Links the late-success guard has taken over are searched for by the guard.
    """
    _require_timezone_aware(reference_time)
    result = await session.execute(
        select(RecoveryAction.id)
        .join(RecoveryCase, RecoveryCase.id == RecoveryAction.recovery_case_id)
        .where(
            RecoveryAction.status == RecoveryActionStatus.NEEDS_CHECK.value,
            RecoveryAction.execute_after <= reference_time,
            RecoveryCase.late_authorization_detected_at.is_(None),
            RecoveryCase.link_withdrawal_reason.is_(None),
        )
        .order_by(RecoveryAction.execute_after, RecoveryAction.id)
        .limit(batch_size),
    )
    return tuple(result.scalars())


@counts_holds
async def run_recovery_action_batch(
    session_factory: SessionFactory,
    *,
    provider: RazorpayPaymentLinkProvider,
    customer_provider: RazorpayPaymentCustomerProvider | None = None,
    reference_time: datetime,
    batch_size: int = 25,
    claim_timeout: timedelta = (DEFAULT_ACTION_CLAIM_TIMEOUT),
    maximum_attempts: int = (DEFAULT_MAXIMUM_EXECUTION_ATTEMPTS),
    payment_link_lifetime: timedelta = DEFAULT_PAYMENT_LINK_LIFETIME,
    original_order: OriginalOrderRules | None = None,
    contact_hours: ContactHoursPolicy | None = None,
    approval_threshold_minor: int = DEFAULT_APPROVAL_THRESHOLD_MINOR,
) -> RecoveryActionBatchResult:
    _require_timezone_aware(
        reference_time,
    )

    async with session_factory.begin() as expiry_session:
        expired_approvals = await expire_pending_recovery_approvals(
            expiry_session,
            reference_time=reference_time,
        )

    async with session_factory() as discovery_session:
        action_ids = await discover_executable_recovery_action_ids(
            discovery_session,
            reference_time=reference_time,
            batch_size=batch_size,
            claim_timeout=claim_timeout,
            maximum_attempts=maximum_attempts,
        )
        search_ids = await discover_due_link_search_ids(
            discovery_session,
            reference_time=reference_time,
            batch_size=batch_size,
        )
        # Also with the switch off: an action from before must not wait for ever.
        address_ids = await discover_due_original_order_actions(
            discovery_session,
            reference_time=reference_time,
            batch_size=batch_size,
        )

    execution_results: list[RecoveryActionExecutionResult] = []

    failures: list[RecoveryActionBatchFailure] = []

    skipped_action_ids: list[UUID] = []

    for action_id in (*address_ids, *search_ids, *action_ids):
        try:
            if action_id in address_ids:
                async with session_factory.begin() as session:
                    result = await make_pay_address(
                        session,
                        action_id=action_id,
                        rules=original_order,
                        made_at=reference_time,
                        maximum_attempts=maximum_attempts,
                        contact_hours=contact_hours,
                        approval_threshold_minor=approval_threshold_minor,
                    )
            elif action_id in search_ids:
                result = await search_unconfirmed_payment_link(
                    session_factory,
                    action_id=action_id,
                    provider=provider,
                    searched_at=reference_time,
                    payment_link_lifetime=payment_link_lifetime,
                )
            else:
                result = await execute_recovery_payment_link_action(
                    session_factory,
                    action_id=action_id,
                    provider=provider,
                    customer_provider=customer_provider,
                    executed_at=reference_time,
                    claim_timeout=claim_timeout,
                    maximum_attempts=maximum_attempts,
                    payment_link_lifetime=payment_link_lifetime,
                    approval_threshold_minor=approval_threshold_minor,
                )

            execution_results.append(
                result,
            )
        except asyncio.CancelledError:
            raise
        except RecoveryActionProviderFailure as error:
            failures.append(
                RecoveryActionBatchFailure(
                    action_id=action_id,
                    error_type=type(error).__name__,
                    retryable=error.retryable,
                ),
            )
            if error.status_code == HTTPStatus.TOO_MANY_REQUESTS:
                # More requests now would only be refused too. The rest stays due.
                break
        except (
            RecoveryActionInProgressError,
            RecoveryActionNotDueError,
            RecoveryActionNotExecutableError,
        ):
            skipped_action_ids.append(
                action_id,
            )
        except Exception as error:
            failures.append(
                RecoveryActionBatchFailure(
                    action_id=action_id,
                    error_type=type(error).__name__,
                    retryable=False,
                ),
            )

    return RecoveryActionBatchResult(
        discovered_action_ids=(*address_ids, *search_ids, *action_ids),
        execution_results=tuple(
            execution_results,
        ),
        failures=tuple(
            failures,
        ),
        skipped_action_ids=tuple(
            skipped_action_ids,
        ),
        expired_approvals=expired_approvals,
    )
