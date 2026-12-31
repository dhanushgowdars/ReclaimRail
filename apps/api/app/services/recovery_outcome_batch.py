import asyncio
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final
from uuid import UUID

from sqlalchemy import Select, and_, case, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
)
from sqlalchemy.orm import aliased

from app.db.models.original_order import CreditRoute, RecoveryCredit
from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import Purchase
from app.db.models.recovery import (
    RecoveryAction,
    RecoveryActionStatus,
    RecoveryAuditActor,
    RecoveryAuditEvent,
    RecoveryCase,
)
from app.db.models.recovery_outcome import (
    RecoveryOutcome,
)
from app.db.models.recovery_outcome import (
    RecoveryOutcomeStatus as RecoveryOutcomeModelStatus,
)
from app.domain.recovery import RecoveryActionType, RecoveryCaseStatus
from app.domain.recovery.outcomes import (
    RecoveryOutcomeAttribution,
    RecoveryOutcomeProof,
    RecoveryOutcomeStatus,
)
from app.integrations.razorpay.payment_links import (
    RazorpayPaymentLinkProvider,
)
from app.services.link_withdrawal import lost_link_is_searched
from app.services.purchase_service import (
    double_payment_is_open,
    load_kept_payments,
    name_double_payment,
    names_a_returned_payment,
)
from app.services.recovery_audit_store import (
    RecoveryAuditAppendRequest,
    append_recovery_audit_event,
)
from app.services.recovery_compensation_service import (
    cancel_pending_actions,
    lock_actions_before_case,
)
from app.services.recovery_outcome_reconciler import (
    RecoveryOutcomeReconciliationActionNotFoundError,
    RecoveryOutcomeReconciliationCaseNotFoundError,
    RecoveryOutcomeReconciliationNotReadyError,
    RecoveryOutcomeReconciliationProviderFailure,
    RecoveryOutcomeReconciliationResult,
    reconcile_recovery_payment_link_outcome,
)
from app.services.recovery_outcome_service import persist_recovery_outcome_proof

SessionFactory = async_sessionmaker[AsyncSession]
LOGGER = logging.getLogger("reclaimrail.recovery-outcome")
ORIGINAL_ORDER_RECOVERED = "original_order_recovered"
RECOVERY_REFUNDED = "outcome.recovery_refunded"
RECOVERY_REFUND_FAILED = "outcome.recovery_refund_failed"
RECOVERY_REFUND_UNCLEAR = "outcome.recovery_refund_unclear"
# Settling a credit asks nobody outside, so it does not follow the small batches of links.
CREDITS_AT_ONCE: Final = 50
TOO_MANY_REQUESTS: Final = 429

RECONCILABLE_OUTCOME_STATUSES = frozenset(
    {
        RecoveryOutcomeModelStatus.PAYMENT_LINK_PENDING.value,
        RecoveryOutcomeModelStatus.UNRESOLVED.value,
    },
)


@dataclass(frozen=True, slots=True)
class RecoveryOutcomeBatchFailure:
    recovery_action_id: UUID
    error_type: str
    retryable: bool


@dataclass(frozen=True, slots=True)
class RecoveryOutcomeBatchResult:
    discovered_action_ids: tuple[UUID, ...]
    reconciliation_results: tuple[
        RecoveryOutcomeReconciliationResult,
        ...,
    ]
    failures: tuple[RecoveryOutcomeBatchFailure, ...]
    skipped_action_ids: tuple[UUID, ...]
    # Razorpay asked us to slow down. The rest of the round was left out.
    rate_limited: bool = False
    ledger_error: Exception | None = None

    @property
    def discovered(self) -> int:
        return len(self.discovered_action_ids)

    @property
    def reconciled(self) -> int:
        return sum(result.observation_created for result in self.reconciliation_results)

    @property
    def already_current(self) -> int:
        return sum(not result.observation_created for result in self.reconciliation_results)

    @property
    def recovered(self) -> int:
        return sum(
            result.outcome_status is RecoveryOutcomeStatus.RECOVERED and result.observation_created
            for result in self.reconciliation_results
        )

    @property
    def duplicate_collection_prevented(self) -> int:
        return sum(
            (result.outcome_status is RecoveryOutcomeStatus.DUPLICATE_COLLECTION_PREVENTED)
            and result.observation_created
            for result in self.reconciliation_results
        )

    @property
    def retryable_failures(self) -> int:
        return sum(failure.retryable for failure in self.failures)

    @property
    def permanent_failures(self) -> int:
        return sum(not failure.retryable for failure in self.failures)

    @property
    def skipped(self) -> int:
        return len(self.skipped_action_ids)


def _require_timezone_aware(
    value: datetime,
) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(
            "Recovery outcome batch time must be timezone-aware",
        )


async def discover_reconcilable_recovery_action_ids(
    session: AsyncSession,
    *,
    reference_time: datetime,
    batch_size: int,
) -> tuple[UUID, ...]:
    """
    Find successful Payment Link actions that have no outcome yet or whose
    current outcome is still pending/unresolved.

    Terminal outcomes are deliberately excluded so the worker does not keep
    polling paid, expired, cancelled, or duplicate-prevented links.
    """
    _require_timezone_aware(reference_time)

    if not 0 <= batch_size <= 100:
        raise ValueError(
            "Recovery outcome batch size must be between 0 and 100",
        )
    if batch_size == 0:
        return ()

    result = await session.execute(
        select(RecoveryAction.id)
        .outerjoin(
            RecoveryOutcome,
            RecoveryOutcome.recovery_action_id == RecoveryAction.id,
        )
        .where(
            RecoveryAction.action_type == RecoveryActionType.CREATE_PAYMENT_LINK.value,
            RecoveryAction.status == RecoveryActionStatus.SUCCEEDED.value,
            RecoveryAction.provider_action_id.is_not(None),
            or_(
                RecoveryOutcome.id.is_(None),
                RecoveryOutcome.status.in_(
                    RECONCILABLE_OUTCOME_STATUSES,
                ),
            ),
        )
        # The one that waited longest since its last look, or since it was made. By age alone, a
        # small round asks about the oldest open link for ever (T-54). With new links first, a busy
        # shop would never get back to the others.
        .order_by(
            func.coalesce(RecoveryAction.outcome_checked_at, RecoveryAction.completed_at)
            .asc()
            .nulls_first(),
            RecoveryAction.id,
        )
        .limit(batch_size),
    )

    return tuple(result.scalars().all())


def _refunded_recoveries() -> Select[tuple[UUID, UUID]]:
    """Recovered purchases whose payment was given back further, or whose refund failed, each with
    that payment.

    What nobody can say is not claimed as recovered either. The payment is the one that was counted,
    also when another one paid the purchase first: an order that was joined keeps the name of its
    own payment.
    """
    named = aliased(Purchase)
    paid_through_us = (
        select(named.paid_provider_payment_id)
        .where(
            or_(
                named.id == RecoveryCase.purchase_id,
                named.joined_into_id == RecoveryCase.purchase_id,
            ),
            named.paid_recovery_case_id == RecoveryCase.id,
            named.paid_provider_payment_id.is_not(None),
        )
        .order_by(named.joined_into_id.is_not(None))
        .limit(1)
        .correlate(RecoveryCase)
        .scalar_subquery()
    )
    last_turn = (
        select(RecoveryAuditEvent.event_type)
        .where(
            RecoveryAuditEvent.recovery_case_id == RecoveryCase.id,
            RecoveryAuditEvent.event_type.in_(
                (RECOVERY_REFUNDED, RECOVERY_REFUND_FAILED, RECOVERY_REFUND_UNCLEAR)
            ),
        )
        .order_by(RecoveryAuditEvent.sequence_number.desc())
        .limit(1)
        .correlate(RecoveryCase)
        .scalar_subquery()
    )
    return (
        select(RecoveryOutcome.id, PaymentAttempt.id)
        .select_from(RecoveryOutcome)
        .join(RecoveryCase, RecoveryCase.id == RecoveryOutcome.recovery_case_id)
        .join(Purchase, Purchase.id == RecoveryCase.purchase_id)
        .join(
            PaymentAttempt,
            and_(
                PaymentAttempt.provider == Purchase.provider,
                PaymentAttempt.provider_payment_id
                == case(
                    (
                        RecoveryOutcome.attribution
                        == RecoveryOutcomeAttribution.ORIGINAL_ORDER.value,
                        RecoveryOutcome.provider_outcome_id,
                    ),
                    else_=paid_through_us,
                ),
            ),
        )
        .where(
            RecoveryOutcome.status.in_(
                (
                    RecoveryOutcomeModelStatus.RECOVERED.value,
                    RecoveryOutcomeModelStatus.REVERSED.value,
                ),
            ),
            or_(
                func.least(
                    PaymentAttempt.amount_refunded_minor + PaymentAttempt.refund_unclear_minor,
                    RecoveryOutcome.gross_recovered_minor,
                )
                != RecoveryOutcome.reversed_minor,
                # The same amount, but it became unclear, or clear.
                (PaymentAttempt.refund_unclear_minor > 0)
                != (func.coalesce(last_turn, "") == RECOVERY_REFUND_UNCLEAR),
            ),
        )
    )


@contextmanager
def _alone(errors: list[Exception]) -> Iterator[None]:
    """One row that cannot be written must not hold back the rows after it."""
    try:
        yield
    except Exception as error:
        LOGGER.exception("A row of the ledger could not be written")
        errors.append(error)


def _raise_together(errors: list[Exception]) -> None:
    if errors:
        raise ExceptionGroup("Rows of the ledger could not be written", errors)


async def settle_recovery_refunds(
    session_factory: SessionFactory,
    *,
    reference_time: datetime,
    batch_size: int,
) -> int:
    """Take refunded money out of the recovered total, and put it back when the refund failed.

    Each turn is a new observation and a new entry in the history. The older ones stay.
    """
    async with session_factory() as session:
        outcome_ids = tuple(
            (await session.execute(_refunded_recoveries().limit(batch_size))).scalars(),
        )
    settled, errors = 0, list[Exception]()
    for outcome_id in outcome_ids:
        with _alone(errors):
            async with session_factory.begin() as session:
                case_id, action_id = (
                    await session.execute(
                        select(
                            RecoveryOutcome.recovery_case_id, RecoveryOutcome.recovery_action_id
                        ).where(RecoveryOutcome.id == outcome_id),
                    )
                ).one()
                # Action, then case: the order of the application. Writing the proof locks this
                # action, and a join that holds it already would wait for the case (T-177). Only
                # this one: somebody who holds the case may need another action of it.
                await session.execute(
                    select(RecoveryAction.id)
                    .where(RecoveryAction.id == action_id)
                    .with_for_update(),
                )
                await session.execute(
                    select(RecoveryCase.id).where(RecoveryCase.id == case_id).with_for_update(),
                )
                due = (
                    await session.execute(
                        _refunded_recoveries().where(RecoveryOutcome.id == outcome_id)
                    )
                ).first()
                if due is None:
                    continue
                outcome = await session.get_one(RecoveryOutcome, outcome_id)
                if outcome.recovery_action_id != action_id:
                    # It changed while we waited, and the new one is not locked. The row is still
                    # due, so the next round writes it.
                    continue
                payment = await session.get_one(PaymentAttempt, due[1])
                unclear = payment.refund_unclear_minor
                reversed_minor = min(
                    payment.amount_refunded_minor + unclear, outcome.gross_recovered_minor
                )
                if unclear:
                    event_type = RECOVERY_REFUND_UNCLEAR
                elif reversed_minor and reversed_minor >= outcome.reversed_minor:
                    event_type = RECOVERY_REFUNDED
                else:
                    event_type = RECOVERY_REFUND_FAILED
                await persist_recovery_outcome_proof(
                    session,
                    proof=RecoveryOutcomeProof(
                        recovery_case_id=outcome.recovery_case_id,
                        payment_attempt_id=outcome.payment_attempt_id,
                        provider_payment_id=outcome.provider_payment_id,
                        recovery_action_id=outcome.recovery_action_id,
                        payment_link_id=outcome.payment_link_id,
                        provider_outcome_id=outcome.provider_outcome_id,
                        status=(
                            RecoveryOutcomeStatus.REVERSED
                            if reversed_minor
                            else RecoveryOutcomeStatus.RECOVERED
                        ),
                        attribution=RecoveryOutcomeAttribution(outcome.attribution),
                        original_amount_minor=outcome.original_amount_minor,
                        currency=outcome.currency,
                        gross_recovered_minor=outcome.gross_recovered_minor,
                        reversed_minor=reversed_minor,
                        evidence_event_ids=(
                            f"razorpay:payment:{payment.provider_payment_id}:refunded:{reversed_minor}",
                        ),
                        occurred_at=max(
                            reference_time,
                            outcome.occurred_at + timedelta(microseconds=1),
                        ),
                    ),
                )
                await append_recovery_audit_event(
                    session,
                    recovery_case_id=outcome.recovery_case_id,
                    request=RecoveryAuditAppendRequest(
                        event_type=event_type,
                        actor_type=RecoveryAuditActor.RAZORPAY,
                        recovery_action_id=outcome.recovery_action_id,
                        event_data={
                            "refunded_minor": reversed_minor,
                            **({"unclear_minor": unclear} if unclear else {}),
                            "recovered_minor": outcome.gross_recovered_minor,
                            "provider_payment_id": payment.provider_payment_id,
                        },
                        occurred_at=reference_time,
                    ),
                )
                settled += 1
    _raise_together(errors)
    return settled


def _credits_without_outcome() -> Select[tuple[UUID]]:
    """Payments on the original order that the ledger does not show yet."""
    return (
        select(RecoveryCredit.id)
        .join(RecoveryCase, RecoveryCase.id == RecoveryCredit.recovery_case_id)
        .where(
            RecoveryCredit.route == CreditRoute.ORIGINAL_ORDER.value,
            # A link that is open beside it, or may be, is taken back first.
            RecoveryCase.active_payment_link_id.is_(None),
            ~lost_link_is_searched(),
            ~exists().where(
                RecoveryOutcome.recovery_case_id == RecoveryCase.id,
                RecoveryOutcome.status.in_(
                    (
                        RecoveryOutcomeModelStatus.RECOVERED.value,
                        RecoveryOutcomeModelStatus.REVERSED.value,
                    ),
                ),
            ),
        )
        .order_by(RecoveryCredit.credited_at, RecoveryCredit.id)
    )


async def settle_original_order_credits(
    session_factory: SessionFactory,
    *,
    reference_time: datetime,
    batch_size: int = CREDITS_AT_ONCE,
) -> int:
    """Close the case of each credited payment and show the payment in the ledger, once."""
    async with session_factory() as session:
        credit_ids = tuple(
            (await session.execute(_credits_without_outcome().limit(batch_size))).scalars(),
        )
    settled = 0
    for credit_id in credit_ids:
        try:
            async with session_factory.begin() as session:
                settled += await _settle_credit(session, credit_id, reference_time=reference_time)
        except Exception:
            # The next run tries again. One credit must not hold back the others or the refunds.
            LOGGER.exception("Could not settle credit %s", credit_id)
    return settled


async def _settle_credit(
    session: AsyncSession, credit_id: UUID, *, reference_time: datetime
) -> bool:
    credit = await session.get_one(RecoveryCredit, credit_id)
    await lock_actions_before_case(session, credit.recovery_case_id)
    recovery_case = await session.get_one(
        RecoveryCase, credit.recovery_case_id, with_for_update=True
    )
    if not (
        await session.execute(_credits_without_outcome().where(RecoveryCredit.id == credit_id))
    ).first():
        return False
    actions = tuple(
        await session.scalars(
            select(RecoveryAction)
            .where(RecoveryAction.recovery_case_id == recovery_case.id)
            .order_by(RecoveryAction.id)
        )
    )
    cancelled = await cancel_pending_actions(
        session,
        actions=actions,
        keep_action_id=None,
        recovery_case_id=recovery_case.id,
        cancelled_at=reference_time,
        purchase_paid=True,
    )
    attempt = await session.get_one(PaymentAttempt, recovery_case.payment_attempt_id)
    earlier = await session.scalar(
        select(RecoveryOutcome.occurred_at).where(
            RecoveryOutcome.recovery_case_id == recovery_case.id
        )
    )
    await persist_recovery_outcome_proof(
        session,
        proof=RecoveryOutcomeProof(
            recovery_case_id=recovery_case.id,
            payment_attempt_id=attempt.id,
            provider_payment_id=attempt.provider_payment_id,
            recovery_action_id=credit.recovery_action_id,
            provider_outcome_id=credit.provider_payment_id,
            status=RecoveryOutcomeStatus.RECOVERED,
            attribution=RecoveryOutcomeAttribution.ORIGINAL_ORDER,
            original_amount_minor=recovery_case.amount_minor,
            currency=credit.currency,
            gross_recovered_minor=credit.amount_minor,
            evidence_event_ids=(f"razorpay:payment:{credit.provider_payment_id}:captured",),
            # An older result, for example of a link that ran out, is replaced by this one.
            occurred_at=(
                credit.credited_at
                if earlier is None or earlier < credit.credited_at
                else max(reference_time, earlier + timedelta(microseconds=1))
            ),
        ),
    )
    recovery_case.status = RecoveryCaseStatus.RECOVERED.value
    recovery_case.recovered_at = credit.credited_at
    recovery_case.closed_at = max(credit.credited_at, recovery_case.opened_at)
    recovery_case.close_reason = ORIGINAL_ORDER_RECOVERED
    recovery_case.next_action_at = None
    recovery_case.version += 1
    await append_recovery_audit_event(
        session,
        recovery_case_id=recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type="outcome.original_order_recovered",
            actor_type=RecoveryAuditActor.RAZORPAY,
            recovery_action_id=credit.recovery_action_id,
            event_data={
                "provider_payment_id": credit.provider_payment_id,
                "basis": credit.basis,
                "recovered_minor": credit.amount_minor,
                "cancelled_action_ids": cancelled,
            },
            occurred_at=reference_time,
        ),
    )
    return True


DOUBLE_PAYMENT_FOUND = "purchase.double_payment_found"
DOUBLE_PAYMENT_RETURNED = "purchase.double_payment_returned"
# The refund failed, nobody can say any more whether it was returned, or another payment came.
DOUBLE_PAYMENT_OPEN_AGAIN = "purchase.double_payment_open_again"


def _unrecorded_double_payments(event_type: str) -> Select[tuple[UUID]]:
    """Purchases paid twice whose recovery history does not say so yet.

    A return can fail, a second one can follow, and so can another payment. So "returned" and
    "open again" take turns. The last entry decides. Counting them would go wrong for ever once an
    entry was written twice.
    """
    recovery_case = (
        select(RecoveryCase.id).where(RecoveryCase.purchase_id == Purchase.id).correlate(Purchase)
    )
    last_told = (
        select(RecoveryAuditEvent.event_type)
        .where(
            RecoveryAuditEvent.recovery_case_id.in_(recovery_case),
            RecoveryAuditEvent.event_type.in_(
                (DOUBLE_PAYMENT_FOUND, DOUBLE_PAYMENT_RETURNED, DOUBLE_PAYMENT_OPEN_AGAIN)
            ),
        )
        # By the clock of the database: the clock of a worker may be behind.
        .order_by(RecoveryAuditEvent.created_at.desc(), RecoveryAuditEvent.sequence_number.desc())
        .limit(1)
        .correlate(Purchase)
        .scalar_subquery()
    )
    still_open = double_payment_is_open()
    due = {
        DOUBLE_PAYMENT_FOUND: last_told.is_(None),
        DOUBLE_PAYMENT_RETURNED: and_(
            ~still_open, last_told.in_((DOUBLE_PAYMENT_FOUND, DOUBLE_PAYMENT_OPEN_AGAIN))
        ),
        DOUBLE_PAYMENT_OPEN_AGAIN: and_(still_open, last_told == DOUBLE_PAYMENT_RETURNED),
    }
    return select(Purchase.id).where(
        Purchase.possible_double_payment_at.is_not(None), recovery_case.exists(), due[event_type]
    )


async def _name_kept_payments(
    session_factory: SessionFactory, *, batch_size: int, errors: list[Exception]
) -> None:
    """A row stored before a third payment had its name still names one that went back.

    The history may be complete, or there may be no case. So this does not wait for an entry.
    """
    async with session_factory() as session:
        purchase_ids = tuple(
            await session.scalars(
                select(Purchase.id).where(names_a_returned_payment()).limit(batch_size)
            )
        )
    for purchase_id in purchase_ids:
        with _alone(errors):
            async with session_factory.begin() as session:
                purchase = await session.get_one(Purchase, purchase_id, with_for_update=True)
                await name_double_payment(session, purchase)


async def record_double_payments(
    session_factory: SessionFactory,
    *,
    reference_time: datetime,
    batch_size: int,
) -> int:
    """Write a second payment, its return, and a return that failed into the history of the case.

    The purchase row already warns the person on duty. This makes the case itself tell
    the whole story. It moves no money. A repeated run adds nothing.
    """
    recorded, errors = 0, list[Exception]()
    await _name_kept_payments(session_factory, batch_size=batch_size, errors=errors)
    for event_type in (
        DOUBLE_PAYMENT_FOUND,
        DOUBLE_PAYMENT_RETURNED,
        DOUBLE_PAYMENT_OPEN_AGAIN,
    ):
        async with session_factory() as session:
            purchase_ids = tuple(
                await session.scalars(_unrecorded_double_payments(event_type).limit(batch_size)),
            )
        for purchase_id in purchase_ids:
            with _alone(errors):
                async with session_factory.begin() as session:
                    # The first case is the one the dashboard shows for a double payment.
                    case_id = await session.scalar(
                        select(RecoveryCase.id)
                        .where(RecoveryCase.purchase_id == purchase_id)
                        .order_by(RecoveryCase.opened_at, RecoveryCase.id)
                        .limit(1)
                        .with_for_update(),
                    )
                    still_open = await session.scalar(
                        _unrecorded_double_payments(event_type).where(Purchase.id == purchase_id),
                    )
                    if case_id is None or still_open is None:
                        continue
                    purchase = await session.get_one(Purchase, purchase_id, with_for_update=True)
                    assert purchase.possible_double_payment_at is not None
                    kept = (await load_kept_payments(session, [purchase_id]))[purchase_id]
                    returned = await session.scalars(
                        select(PaymentAttempt.provider_payment_id)
                        .where(
                            PaymentAttempt.provider == purchase.provider,
                            or_(
                                PaymentAttempt.purchase_id == purchase_id,
                                PaymentAttempt.provider_payment_id.in_(
                                    (
                                        purchase.paid_provider_payment_id,
                                        purchase.possible_double_payment_id,
                                    )
                                ),
                            ),
                            PaymentAttempt.amount_refunded_minor >= PaymentAttempt.amount_minor,
                        )
                        .order_by(PaymentAttempt.provider_payment_id)
                    )
                    unclear = sorted(
                        item.provider_payment_id for item in kept if item.refund_unclear_minor
                    )
                    await append_recovery_audit_event(
                        session,
                        recovery_case_id=case_id,
                        request=RecoveryAuditAppendRequest(
                            event_type=event_type,
                            actor_type=RecoveryAuditActor.RAZORPAY,
                            event_data={
                                "first_payment_id": purchase.paid_provider_payment_id,
                                "first_payment_source": purchase.paid_source,
                                "second_payment_id": purchase.possible_double_payment_id,
                                "second_paid_at": purchase.possible_double_payment_at.isoformat(),
                                "kept_payment_ids": sorted(
                                    item.provider_payment_id for item in kept
                                ),
                                "returned_payment_ids": list(returned),
                                **({"unclear_payment_ids": unclear} if unclear else {}),
                            },
                            occurred_at=reference_time,
                        ),
                    )
                    recorded += 1
    _raise_together(errors)
    return recorded


async def run_recovery_outcome_batch(
    session_factory: SessionFactory,
    *,
    provider: RazorpayPaymentLinkProvider,
    reference_time: datetime,
    batch_size: int = 25,
) -> RecoveryOutcomeBatchResult:
    """
    Reconcile a small provider-evidence batch without double-counting money.

    Each individual reconciliation owns its short database transactions; no
    database lock is held while waiting for Razorpay. ``batch_size`` counts links read at
    Razorpay. With 0 nobody is asked, and only the ledger is brought up to date.
    """
    _require_timezone_aware(reference_time)

    async with session_factory() as discovery_session:
        action_ids = await discover_reconcilable_recovery_action_ids(
            discovery_session,
            reference_time=reference_time,
            batch_size=batch_size,
        )

    reconciliation_results: list[RecoveryOutcomeReconciliationResult] = []
    failures: list[RecoveryOutcomeBatchFailure] = []
    skipped_action_ids: list[UUID] = []
    rate_limited = False

    for action_id in action_ids:
        if rate_limited:
            break
        try:
            # Before the answer, so that a link that always fails cannot block the others.
            await _note_check(session_factory, action_id, checked_at=reference_time)
            result = await reconcile_recovery_payment_link_outcome(
                session_factory,
                recovery_case_id=await _load_recovery_case_id(
                    session_factory,
                    recovery_action_id=action_id,
                ),
                recovery_action_id=action_id,
                provider=provider,
                reconciled_at=reference_time,
            )
            reconciliation_results.append(result)
        except asyncio.CancelledError:
            raise
        except RecoveryOutcomeReconciliationProviderFailure as error:
            rate_limited = error.status_code == TOO_MANY_REQUESTS
            failures.append(
                RecoveryOutcomeBatchFailure(
                    recovery_action_id=action_id,
                    error_type=type(error).__name__,
                    retryable=error.retryable,
                ),
            )
        except (
            RecoveryOutcomeReconciliationActionNotFoundError,
            RecoveryOutcomeReconciliationCaseNotFoundError,
            RecoveryOutcomeReconciliationNotReadyError,
        ):
            skipped_action_ids.append(action_id)
        except Exception as error:
            failures.append(
                RecoveryOutcomeBatchFailure(
                    recovery_action_id=action_id,
                    error_type=type(error).__name__,
                    retryable=False,
                ),
            )

    # An error here must not hide what Razorpay answered above, above all "too many requests".
    ledger_error: Exception | None = None
    # Before the refunds, which take back only what was counted.
    for settle in (settle_original_order_credits, settle_recovery_refunds, record_double_payments):
        try:
            await settle(session_factory, reference_time=reference_time, batch_size=CREDITS_AT_ONCE)
        except Exception as error:
            LOGGER.exception("The ledger could not be brought up to date")
            ledger_error = ledger_error or error

    return RecoveryOutcomeBatchResult(
        discovered_action_ids=action_ids,
        reconciliation_results=tuple(reconciliation_results),
        failures=tuple(failures),
        skipped_action_ids=tuple(skipped_action_ids),
        rate_limited=rate_limited,
        ledger_error=ledger_error,
    )


async def last_link_check(session_factory: SessionFactory) -> datetime | None:
    """When Razorpay was last asked about a link. A restart must not begin the pause anew."""
    async with session_factory() as session:
        last: datetime | None = await session.scalar(
            select(func.max(RecoveryAction.outcome_checked_at))
        )
    return last


async def _note_check(
    session_factory: SessionFactory, action_id: UUID, *, checked_at: datetime
) -> None:
    async with session_factory.begin() as session:
        await session.execute(
            update(RecoveryAction)
            .where(RecoveryAction.id == action_id)
            .values(outcome_checked_at=checked_at, updated_at=RecoveryAction.updated_at)
        )


async def _load_recovery_case_id(
    session_factory: SessionFactory,
    *,
    recovery_action_id: UUID,
) -> UUID:
    async with session_factory() as session:
        result = await session.execute(
            select(RecoveryAction.recovery_case_id).where(
                RecoveryAction.id == recovery_action_id,
            ),
        )
        recovery_case_id = result.scalar_one_or_none()

    if recovery_case_id is None:
        raise RecoveryOutcomeReconciliationActionNotFoundError(
            f"Recovery action {recovery_action_id} does not exist",
        )

    return recovery_case_id
