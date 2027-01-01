import hashlib
import json
import logging
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from time import monotonic
from uuid import UUID, uuid4

from sqlalchemy import and_, exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.db.models.payment import PaymentAttempt
from app.db.models.payment_refund import PaymentRefundNotice
from app.db.models.payment_truth import (
    PaymentEvidenceRecord,
    PaymentTruthReconciliationState,
    PaymentTruthSnapshotRecord,
)
from app.db.models.purchase import Purchase
from app.db.models.recovery import RecoveryCase
from app.db.models.webhook import WebhookEvent, WebhookProcessingStatus
from app.domain.payments import (
    SHORTEST_CHECK_GAP,
    PaymentState,
    next_payment_check,
    next_slow_retry,
)
from app.domain.payments.refunds import SECOND_OF_AN_EVENT
from app.domain.recovery.contracts import PaymentEvidenceSource, PaymentTruthState
from app.integrations.razorpay.orders import (
    RazorpayOrder,
    RazorpayOrderPayment,
    RazorpayOrderProvider,
    RazorpayOrderProviderError,
)
from app.integrations.razorpay.references import (
    contact_permission_channels,
    merchant_reference,
    recovery_action_id,
)
from app.services.contact_permission_service import record_shop_permission
from app.services.order_registration_facts import check_registered_orders_soon
from app.services.payment_check_service import (
    QUESTION_STAYS_OPEN,
    answer_in_time,
    question_is_open,
)
from app.services.payment_locks import lock_payment_after_its_recovery
from app.services.payment_projector import PaymentMovedOnError, learn_the_shop
from app.services.payment_truth_service import (
    PaymentEvidenceWrite,
    canonical_sha256,
    record_payment_evidence,
    resolve_and_persist_payment_truth,
)
from app.services.payment_webhook_processor import (
    PaymentWebhookDisposition,
    PaymentWebhookProcessingResult,
    process_canonical_payment_webhook,
)
from app.services.purchase_service import TERMINAL_CASE_STATUS_VALUES
from app.services.shop_identity_service import account_of_our_key

LOGGER = logging.getLogger("reclaimrail.payment-truth-reconciliation")
SessionFactory = async_sessionmaker[AsyncSession]
RECONCILE_AFTER = SHORTEST_CHECK_GAP
FINISHED_REASON = "checks_complete"
UNDECIDED_REASON = "undecided_after_checks"
# Razorpay answers, but what it says does not fit what is stored. A person has to look.
NOT_STORED_REASON = "answer_not_stored"
UNDECIDED_TRUTH = frozenset(
    {
        PaymentTruthState.OUTCOME_UNKNOWN.value,
        PaymentTruthState.SOURCE_CONFLICT.value,
        PaymentTruthState.MANUAL_INVESTIGATION_REQUIRED.value,
        PaymentTruthState.PAYMENT_PENDING.value,
    },
)
CIRCUIT_FAILURE_THRESHOLD = 3
DEFAULT_RETRY_BASE_DELAY = timedelta(seconds=15)
DEFAULT_RETRY_MAXIMUM_DELAY = timedelta(minutes=5)
DEFAULT_MAX_ATTEMPTS = 5
DEFAULT_CIRCUIT_OPEN_DURATION = timedelta(minutes=5)
CONTROLLED_SYNTHETIC_EVIDENCE_SOURCES = frozenset(
    {
        "controlled_synthetic",
        "synthetic_test_fixture",
    }
)


@dataclass(frozen=True, slots=True)
class PaymentTruthReconciliationResult:
    checked: int
    projected: int
    unchanged: int
    unavailable: int
    persistence_failures: int
    circuit_opened: bool
    deferred: int = 0
    exhausted: int = 0
    synthetic_blocked: int = 0
    provider_calls: int = 0
    cooling_down_controls: int = 0
    open_circuit_controls: int = 0
    exhausted_controls: int = 0
    synthetic_blocked_controls: int = 0
    finished_controls: int = 0
    undecided_controls: int = 0
    not_stored_controls: int = 0


@dataclass(frozen=True, slots=True)
class PaymentTruthReconciliationControlCounts:
    cooling_down: int
    open_circuits: int
    exhausted: int
    synthetic_blocked: int
    finished: int = 0
    undecided: int = 0
    not_stored: int = 0


class ProviderEvidencePersistenceError(RuntimeError):
    """Razorpay answered, but the answer, or a part of it, could not be stored.

    ``projected``: another part of it was stored. ``exhausted``: the quick tries are used up.
    """

    def __init__(self, message: str, *, projected: bool = False, exhausted: bool = False) -> None:
        super().__init__(message)
        self.projected = projected
        self.exhausted = exhausted


@dataclass(frozen=True, slots=True)
class _Tries:
    """How often an answer that cannot be stored is asked for again."""

    base_delay: timedelta
    maximum_delay: timedelta
    maximum: int


@dataclass(frozen=True, slots=True)
class _Question:
    """What was known when Razorpay was asked. No lock is held until the answer is there."""

    payment_attempt_id: UUID
    provider: str
    provider_payment_id: str
    provider_order_id: str
    amount_minor: int
    currency: str
    state_version: int
    asked_at: datetime
    # When the check was due. Another value later means that somebody asked for one more check.
    due_at: datetime | None
    order_is_read: bool
    versions: Mapping[str, int]


def retry_delay(
    *,
    failure_count: int,
    base_delay: timedelta,
    maximum_delay: timedelta,
) -> timedelta:
    if failure_count < 1:
        raise ValueError("Failure count must be positive")
    if base_delay <= timedelta(0) or maximum_delay <= timedelta(0):
        raise ValueError("Reconciliation retry delays must be positive")
    if maximum_delay < base_delay:
        raise ValueError("Reconciliation retry maximum must not be lower than base")
    multiplier = 2 ** min(failure_count - 1, 30)
    candidate = base_delay * multiplier
    return maximum_delay if candidate > maximum_delay else candidate


def _failure_fingerprint(error: RazorpayOrderProviderError) -> str:
    return canonical_sha256(
        {
            "provider": "razorpay",
            "failure_kind": error.kind.value,
            "status_code": error.status_code,
            "retryable": error.retryable,
        },
    )


def _unavailable_source_reference(
    *,
    payment_attempt_id: UUID,
    payment_state_version: int,
    observation_sequence: int,
    failure_fingerprint: str,
) -> str:
    return (
        f"provider-unavailable:{payment_attempt_id}:state-v{payment_state_version}:"
        f"observation-{observation_sequence}:{failure_fingerprint[:16]}"
    )


def _reset_reconciliation_state(
    state: PaymentTruthReconciliationState,
    *,
    payment_state_version: int,
) -> None:
    state.payment_state_version = payment_state_version
    state.attempt_count = 0
    state.consecutive_failures = 0
    state.observation_sequence = 0
    state.next_retry_at = None
    state.circuit_open_until = None
    state.exhausted_at = None
    state.blocked_reason = None
    state.last_attempt_at = None
    state.last_failure_at = None
    state.last_success_at = None
    state.last_failure_fingerprint = None


async def _load_reconciliation_state(
    session: AsyncSession,
    *,
    attempt: PaymentAttempt,
) -> PaymentTruthReconciliationState:
    await session.execute(
        insert(PaymentTruthReconciliationState)
        .values(
            payment_attempt_id=attempt.id,
            payment_state_version=attempt.state_version,
        )
        .on_conflict_do_nothing(index_elements=["payment_attempt_id"]),
    )
    state = await session.scalar(
        select(PaymentTruthReconciliationState)
        .where(PaymentTruthReconciliationState.payment_attempt_id == attempt.id)
        .with_for_update(),
    )
    if state is None:
        raise RuntimeError("Payment truth reconciliation state was not persisted")
    return state


async def _is_controlled_synthetic(
    session: AsyncSession,
    *,
    attempt: PaymentAttempt,
) -> bool:
    event = await session.get(WebhookEvent, attempt.state_webhook_event_id)
    if event is None or not isinstance(event.payload, dict):
        return False
    raw_source = event.payload.get("reclaimrail_evidence_source")
    return (
        isinstance(raw_source, str)
        and raw_source.strip().casefold() in CONTROLLED_SYNTHETIC_EVIDENCE_SOURCES
    )


def _defer_reason(
    state: PaymentTruthReconciliationState,
    *,
    reference_time: datetime,
) -> str | None:
    if state.exhausted_at is not None and (
        state.next_retry_at is None or state.next_retry_at > reference_time
    ):
        if state.blocked_reason == "controlled_synthetic":
            return "synthetic_blocked"
        return "exhausted"
    if state.circuit_open_until is not None and state.circuit_open_until > reference_time:
        return "deferred"
    if state.next_retry_at is not None and state.next_retry_at > reference_time:
        return "deferred"
    return None


def _record_provider_success(
    state: PaymentTruthReconciliationState,
    *,
    observed_at: datetime,
    next_check_at: datetime | None,
) -> None:
    state.attempt_count = 0
    state.consecutive_failures = 0
    state.next_retry_at = next_check_at
    state.circuit_open_until = None
    state.exhausted_at = None
    state.blocked_reason = None
    state.last_attempt_at = observed_at
    state.last_success_at = observed_at
    state.last_failure_fingerprint = None


async def request_payment_checks(
    session: AsyncSession,
    *,
    purchase_ids: Collection[UUID],
    requested_at: datetime,
) -> int:
    """Ask Razorpay soon about the payments of a purchase, whatever contact is allowed.

    The normal gap between two checks stays, so many requests still mean one check. A payment
    that is being checked right now is left alone, and so is an open circuit.
    """
    control = PaymentTruthReconciliationState
    due = select(control).join(PaymentAttempt, PaymentAttempt.id == control.payment_attempt_id)
    count = 0
    for state in await session.scalars(
        due.where(
            PaymentAttempt.purchase_id.in_(purchase_ids),
            PaymentAttempt.provider_order_id.is_not(None),
            control.blocked_reason.is_distinct_from("controlled_synthetic"),
        ).with_for_update(of=control, skip_locked=True),
    ):
        soon = requested_at
        if state.last_attempt_at is not None:
            soon = max(soon, state.last_attempt_at + RECONCILE_AFTER)
        waiting = state.exhausted_at is not None or state.next_retry_at is not None
        if waiting and (state.next_retry_at is None or state.next_retry_at > soon):
            state.next_retry_at = soon
        count += 1
    for purchase_id in purchase_ids:
        await check_registered_orders_soon(session, purchase_id=purchase_id, now=requested_at)
    return count


async def _recovery_is_open(session: AsyncSession, attempt: PaymentAttempt) -> bool:
    return attempt.purchase_id is not None and bool(
        await session.scalar(
            select(
                exists().where(
                    RecoveryCase.purchase_id == attempt.purchase_id,
                    RecoveryCase.status.not_in(TERMINAL_CASE_STATUS_VALUES),
                ),
            ),
        ),
    )


async def _finish_checks(
    session: AsyncSession,
    *,
    attempt: PaymentAttempt,
    state: PaymentTruthReconciliationState,
    finished_at: datetime,
) -> None:
    """Stop asking about a payment. A new webhook starts the checks again."""
    decided = await session.scalar(
        select(PaymentTruthSnapshotRecord.state)
        .where(PaymentTruthSnapshotRecord.payment_attempt_id == attempt.id)
        .order_by(PaymentTruthSnapshotRecord.version.desc())
        .limit(1),
    )
    state.exhausted_at = finished_at
    state.blocked_reason = (
        UNDECIDED_REASON if decided is None or decided in UNDECIDED_TRUTH else FINISHED_REASON
    )


async def _candidate_ids(
    session: AsyncSession,
    *,
    reference_time: datetime,
    batch_size: int,
    payment_attempt_ids: Collection[UUID] | None = None,
) -> tuple[UUID, ...]:
    latest_versions = (
        select(
            PaymentTruthSnapshotRecord.payment_attempt_id.label("attempt_id"),
            func.max(PaymentTruthSnapshotRecord.version).label("version"),
        )
        .group_by(PaymentTruthSnapshotRecord.payment_attempt_id)
        .subquery()
    )
    latest = (
        select(PaymentTruthSnapshotRecord)
        .join(
            latest_versions,
            and_(
                PaymentTruthSnapshotRecord.payment_attempt_id == latest_versions.c.attempt_id,
                PaymentTruthSnapshotRecord.version == latest_versions.c.version,
            ),
        )
        .subquery()
    )
    control = PaymentTruthReconciliationState
    statement = (
        select(PaymentAttempt.id)
        .outerjoin(latest, latest.c.payment_attempt_id == PaymentAttempt.id)
        .outerjoin(control, control.payment_attempt_id == PaymentAttempt.id)
        .where(
            PaymentAttempt.provider == "razorpay",
            PaymentAttempt.provider_order_id.is_not(None),
            # The same as question_is_open, which decides under the lock.
            or_(
                control.last_attempt_at.is_(None),
                control.last_attempt_at <= reference_time - QUESTION_STAYS_OPEN,
                control.last_attempt_at
                <= func.greatest(control.last_success_at, control.last_failure_at),
            ),
            or_(
                latest.c.id.is_(None),
                latest.c.state.in_(UNDECIDED_TRUTH),
                latest.c.resolved_at <= reference_time - RECONCILE_AFTER,
                # Read a new order at once: it says which purchase it is for and whether
                # the customer may be contacted.
                exists().where(
                    Purchase.provider == PaymentAttempt.provider,
                    Purchase.provider_reference == PaymentAttempt.provider_order_id,
                    Purchase.merchant_reference_checked_at.is_(None),
                ),
            ),
            or_(
                control.payment_attempt_id.is_(None),
                control.payment_state_version != PaymentAttempt.state_version,
                and_(
                    or_(
                        and_(control.exhausted_at.is_(None), control.next_retry_at.is_(None)),
                        control.next_retry_at <= reference_time,
                    ),
                    or_(
                        control.circuit_open_until.is_(None),
                        control.circuit_open_until <= reference_time,
                    ),
                ),
            ),
        )
        .order_by(PaymentAttempt.updated_at)
        .limit(batch_size)
    )
    if payment_attempt_ids is not None:
        if not payment_attempt_ids:
            return ()
        statement = statement.where(PaymentAttempt.id.in_(payment_attempt_ids))
    result = await session.execute(statement)
    return tuple(result.scalars())


async def _control_counts(
    session: AsyncSession,
    *,
    reference_time: datetime,
) -> PaymentTruthReconciliationControlCounts:
    result = await session.execute(
        select(
            func.count().filter(
                PaymentTruthReconciliationState.exhausted_at.is_(None),
                PaymentTruthReconciliationState.next_retry_at > reference_time,
            ),
            func.count().filter(
                PaymentTruthReconciliationState.exhausted_at.is_(None),
                PaymentTruthReconciliationState.circuit_open_until > reference_time,
            ),
            func.count().filter(
                PaymentTruthReconciliationState.exhausted_at.is_not(None),
                PaymentTruthReconciliationState.blocked_reason.is_distinct_from(FINISHED_REASON),
            ),
            func.count().filter(
                PaymentTruthReconciliationState.blocked_reason == "controlled_synthetic",
            ),
            func.count().filter(
                PaymentTruthReconciliationState.blocked_reason == FINISHED_REASON,
            ),
            func.count().filter(
                PaymentTruthReconciliationState.blocked_reason == UNDECIDED_REASON,
            ),
            func.count().filter(
                PaymentTruthReconciliationState.blocked_reason == NOT_STORED_REASON,
            ),
        ),
    )
    (
        cooling_down,
        open_circuits,
        exhausted,
        synthetic_blocked,
        finished,
        undecided,
        not_stored,
    ) = result.one()
    return PaymentTruthReconciliationControlCounts(
        cooling_down=int(cooling_down or 0),
        open_circuits=int(open_circuits or 0),
        exhausted=int(exhausted or 0),
        synthetic_blocked=int(synthetic_blocked or 0),
        finished=int(finished or 0),
        undecided=int(undecided or 0),
        not_stored=int(not_stored or 0),
    )


async def _record_unavailable(
    session: AsyncSession,
    *,
    attempt: PaymentAttempt,
    state: PaymentTruthReconciliationState,
    error: RazorpayOrderProviderError,
    observed_at: datetime,
    retry_base_delay: timedelta,
    retry_maximum_delay: timedelta,
    max_attempts: int,
    circuit_failure_threshold: int,
    circuit_open_duration: timedelta,
) -> tuple[bool, bool]:
    retry_attempt = state.attempt_count + 1
    observation_sequence = state.observation_sequence + 1
    failure_fingerprint = _failure_fingerprint(error)
    pause = retry_delay(
        failure_count=retry_attempt,
        base_delay=retry_base_delay,
        maximum_delay=retry_maximum_delay,
    )
    exhausted = not error.retryable or retry_attempt >= max_attempts
    circuit_opened = state.consecutive_failures + 1 >= circuit_failure_threshold

    state.attempt_count = retry_attempt
    state.consecutive_failures += 1
    state.observation_sequence = observation_sequence
    state.last_attempt_at = observed_at
    state.last_failure_at = observed_at
    state.last_failure_fingerprint = failure_fingerprint
    state.exhausted_at = observed_at if exhausted else None
    state.blocked_reason = "retry_budget_exhausted" if exhausted else None
    # A used-up budget ends the quick retries. Slow ones go on for as long as the answer
    # can still matter, so a short Razorpay outage does not hide a late success for good.
    state.next_retry_at = (
        next_slow_retry(
            attempt.payment_created_at,
            now=observed_at,
            failures_after_budget=max(retry_attempt - max_attempts, 0),
        )
        if exhausted
        else observed_at + pause
    )
    state.circuit_open_until = (
        observed_at + circuit_open_duration if circuit_opened and not exhausted else None
    )

    freshness = max(
        RECONCILE_AFTER,
        pause,
        circuit_open_duration if circuit_opened else timedelta(0),
    )
    payload: dict[str, object] = {
        "provider": "razorpay",
        "order_id": attempt.provider_order_id,
        "failure_kind": error.kind.value,
        "status_code": error.status_code,
        "retryable": error.retryable,
        "payment_state_version": attempt.state_version,
        "retry_attempt": retry_attempt,
        "observation_sequence": observation_sequence,
        "retry_budget": max_attempts,
        "circuit_opened": circuit_opened,
        "exhausted": exhausted,
    }
    await record_payment_evidence(
        session,
        PaymentEvidenceWrite(
            payment_attempt_id=attempt.id,
            source=PaymentEvidenceSource.RECONCILIATION,
            source_reference=_unavailable_source_reference(
                payment_attempt_id=attempt.id,
                payment_state_version=attempt.state_version,
                observation_sequence=observation_sequence,
                failure_fingerprint=failure_fingerprint,
            ),
            fact_name="provider.available",
            fact_value="false",
            content_sha256=canonical_sha256(payload),
            observed_at=observed_at,
            fresh_until=observed_at + freshness,
            normalized_fields=payload,
            verified=True,
            reliability="authoritative",
            unavailable_reason=error.kind.value,
        ),
    )
    await resolve_and_persist_payment_truth(
        session,
        payment_attempt=attempt,
        resolved_at=observed_at,
    )
    return circuit_opened, exhausted


def _count_unstored_answer(
    state: PaymentTruthReconciliationState,
    *,
    attempt: PaymentAttempt,
    question: _Question,
    observed_at: datetime,
    next_check_at: datetime | None,
    tries: _Tries,
) -> bool:
    """Count an answer that could not be stored, in whole or in part. True: the tries are used up.

    Razorpay did answer. So this is no evidence about the provider and no silence, and
    ``consecutive_failures`` and the circuit end here. ``last_success_at`` stays as it was: who
    reads it wants to know since when everything that Razorpay said is stored.
    """
    count = state.attempt_count + 1
    exhausted = count >= tries.maximum
    # Somebody asked for one more check while this one was on its way.
    again_at = state.next_retry_at if state.next_retry_at != question.due_at else None
    # What was stored of this answer may have given the payment a new version. The count stays.
    state.payment_state_version = attempt.state_version
    state.attempt_count = count
    state.consecutive_failures = 0
    state.circuit_open_until = None
    state.last_attempt_at = observed_at
    state.last_failure_at = observed_at
    state.last_failure_fingerprint = canonical_sha256(
        {"provider": "razorpay", "failure_kind": NOT_STORED_REASON}
    )
    state.exhausted_at = observed_at if exhausted else None
    state.blocked_reason = NOT_STORED_REASON if exhausted else None
    if exhausted:
        # A fault of ours heals with the next slow try. After a week only an open recovery is a
        # reason to go on, with the rare checks that it has for every payment.
        state.next_retry_at = (
            next_slow_retry(
                attempt.payment_created_at,
                now=observed_at,
                failures_after_budget=count - tries.maximum,
            )
            or next_check_at
        )
    else:
        state.next_retry_at = observed_at + retry_delay(
            failure_count=count, base_delay=tries.base_delay, maximum_delay=tries.maximum_delay
        )
    if again_at is not None and (state.next_retry_at is None or again_at < state.next_retry_at):
        state.next_retry_at = again_at
    return exhausted


def _provider_event(
    payment: RazorpayOrderPayment, observed_at: datetime, account_id: str | None = None
) -> WebhookEvent:
    """``account_id``: the shop, where it is proven. Razorpay's answer itself names none."""
    payment_entity = payment.model_dump(by_alias=True)
    payment_entity["entity"] = "payment"
    payload: dict[str, object] = {
        "entity": "event",
        "event": f"payment.{payment.status.value}",
        "contains": ["payment"],
        "payload": {"payment": {"entity": payment_entity}},
        "created_at": payment.provider_created_at,
        "reclaimrail_evidence_source": "razorpay_api_verification",
    }
    if account_id is not None:
        payload["account_id"] = account_id
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return WebhookEvent(
        id=uuid4(),
        provider="razorpay",
        provider_event_id=(
            f"provider-api:{payment.payment_id}:{payment.status.value}"
            # A partial refund changes the amount but not the status.
            + (
                f":refunded-{payment.amount_refunded}"
                if payment.amount_refunded and payment.status.value != PaymentState.REFUNDED.value
                else ""
            )
        ),
        event_type=f"payment.{payment.status.value}",
        provider_created_at=datetime.fromtimestamp(payment.provider_created_at, tz=UTC),
        payload=payload,
        payload_sha256=hashlib.sha256(raw).hexdigest(),
        processing_status=WebhookProcessingStatus.RECEIVED.value,
        delivery_count=1,
        first_received_at=observed_at,
        last_received_at=observed_at,
    )


async def _stored_event(session: AsyncSession, provider_event_id: str) -> WebhookEvent | None:
    found: WebhookEvent | None = await session.scalar(
        select(WebhookEvent)
        .where(
            WebhookEvent.provider == "razorpay",
            WebhookEvent.provider_event_id == provider_event_id,
        )
        .with_for_update(),
    )
    return found


def _told_total(payment: RazorpayOrderPayment) -> int | None:
    if payment.status.value == PaymentState.REFUNDED.value:
        return payment.amount_minor
    return payment.amount_refunded


@dataclass(frozen=True, slots=True)
class _Known:
    id: UUID
    current_state: str
    # The newest total that was told, and since when. A payment from before refunds were read has
    # only the amount.
    said_minor: int
    said_at: datetime
    returned_minor: int
    refund_changed_at: datetime | None


async def _what_is_said(session: AsyncSession, payment_id: str) -> _Known | None:
    row = (
        await session.execute(
            select(
                PaymentAttempt.id,
                PaymentAttempt.current_state,
                func.coalesce(
                    PaymentAttempt.refund_said_minor, PaymentAttempt.amount_refunded_minor
                ),
                func.coalesce(PaymentAttempt.refund_said_at, PaymentAttempt.state_event_created_at),
                PaymentAttempt.amount_refunded_minor,
                PaymentAttempt.refund_changed_at,
            ).where(
                PaymentAttempt.provider == "razorpay",
                PaymentAttempt.provider_payment_id == payment_id,
            )
        )
    ).one_or_none()
    return None if row is None else _Known(*row)


def _when(observed_at: datetime, word_at: datetime) -> str:
    if observed_at >= word_at + SECOND_OF_AN_EVENT:
        return "after"
    return "within" if observed_at > word_at else "before"


async def _name_of_new_answer(
    session: AsyncSession, payment: RazorpayOrderPayment, observed_at: datetime
) -> str | None:
    """How to call an answer whose words we have heard before. None: it says nothing new.

    It is new if it names another total than the newest word, or less than what we count as
    returned. The name says what it contradicts and whether it is newer: an answer from before that
    word, or from the same second, may change nothing and must not take the name of the next one.
    """
    told = _told_total(payment)
    known = await _what_is_said(session, payment.payment_id)
    if told is None or known is None:
        return None
    if told != known.said_minor:
        when = _when(observed_at, known.said_at)
        return f"{when}-{known.said_minor}-{int(known.said_at.timestamp())}"
    if told < known.returned_minor and known.refund_changed_at is not None:
        # The total never contained the refund. Said once from before the refund, and once after.
        newest = await session.scalar(
            select(func.max(PaymentRefundNotice.happened_at)).where(
                PaymentRefundNotice.payment_attempt_id == known.id
            )
        )
        when = "after" if newest is None else _when(observed_at, newest)
        return f"{when}-refund-{int(known.refund_changed_at.timestamp())}"
    return None


async def project_provider_payment(
    session: AsyncSession,
    *,
    payment: RazorpayOrderPayment,
    observed_at: datetime,
    own_account_id: str | None = None,
    asked_at_version: int | None = None,
) -> PaymentWebhookProcessingResult | None:
    """Store and project one payment read from Razorpay's API.

    Returns None when the same evidence was already handled. Evidence that was
    rejected because an earlier version built it wrongly is rebuilt once.

    ``own_account_id`` is the account of the key that asked. Without it the answer has no shop.
    ``asked_at_version`` is the version of the payment when the question left. If the payment is
    further than the answer by now, PaymentMovedOnError is raised and the caller has to roll back.
    """
    account_id = await account_of_our_key(
        session,
        provider="razorpay",
        payment_id=payment.payment_id,
        order_id=payment.order_id,
        own_account_id=own_account_id,
    )
    event = _provider_event(payment, observed_at, account_id)
    existing = await _stored_event(session, event.provider_event_id)
    if existing is not None and existing.processing_status != WebhookProcessingStatus.FAILED.value:
        # The same words as before, but in between we were told something else, for example
        # because a refund failed. The answer is new then. Its name says what it contradicts, so
        # that asking again adds nothing.
        name = await _name_of_new_answer(session, payment, observed_at)
        if name is not None:
            event.provider_event_id += f":{name}"
            existing = await _stored_event(session, event.provider_event_id)
    if existing is None:
        session.add(event)
    elif (
        existing.processing_status == WebhookProcessingStatus.FAILED.value
        and existing.payload_sha256 != event.payload_sha256
    ):
        existing.payload = event.payload
        existing.payload_sha256 = event.payload_sha256
        existing.processing_status = WebhookProcessingStatus.RECEIVED.value
        event = existing
    else:
        await _name_known_payment(session, payment, account_id, observed_at)
        return None
    await session.flush()
    return await process_canonical_payment_webhook(
        session,
        event.id,
        processed_at=observed_at,
        asked_at_version=asked_at_version,
    )


async def _name_known_payment(
    session: AsyncSession,
    payment: RazorpayOrderPayment,
    account_id: str | None,
    observed_at: datetime,
) -> None:
    """It was stored before its shop was proven, for example before the setting was there."""
    if account_id is None:
        return
    if not await session.scalar(
        select(
            exists().where(
                PaymentAttempt.provider == "razorpay",
                PaymentAttempt.provider_payment_id == payment.payment_id,
                PaymentAttempt.account_id.is_(None),
            )
        )
    ):
        return
    attempt = await lock_payment_after_its_recovery(
        session,
        provider="razorpay",
        provider_payment_id=payment.payment_id,
        provider_order_id=payment.order_id,
    )
    if attempt is not None and attempt.account_id is None:
        await learn_the_shop(session, attempt, account_id, learned_at=observed_at)


async def payment_is_stored(session: AsyncSession, payment: RazorpayOrderPayment) -> bool:
    """Whether we already know everything that Razorpay says about this payment."""
    # What Razorpay said last counts here, not only what we made of it: a refund that is only
    # started may already be part of its total.
    known = await _what_is_said(session, payment.payment_id)
    if known is None or known.current_state != payment.status.value:
        return False
    told = _told_total(payment)
    return told is None or (told == known.said_minor and told >= known.returned_minor)


async def versions_of_order(
    session: AsyncSession, *, provider: str, provider_order_id: str
) -> dict[str, int]:
    """The version of every stored payment of an order, to be read before Razorpay is asked."""
    return {
        row.provider_payment_id: row.state_version
        for row in await session.execute(
            select(PaymentAttempt.provider_payment_id, PaymentAttempt.state_version).where(
                PaymentAttempt.provider == provider,
                PaymentAttempt.provider_order_id == provider_order_id,
            )
        )
    }


async def _commit(session: AsyncSession) -> None:
    """End this transaction. The next one reads everything anew, under its own locks."""
    await session.commit()
    session.expunge_all()


async def _undo(session: AsyncSession) -> None:
    await session.rollback()
    session.expunge_all()


async def _project_sibling_payments(
    session: AsyncSession,
    *,
    question: _Question,
    payments: Collection[RazorpayOrderPayment],
    observed_at: datetime,
    own_account_id: str | None,
) -> tuple[int, int]:
    """Store other payments on the order that no webhook has told us about.

    Without this, a retry that succeeded while its webhook was lost would leave
    the first failure looking recoverable. Each payment has a transaction of its own, and one
    that cannot be stored hides no other. Returns how many were stored and how many could not be.
    """
    projected = unstored = 0
    for payment in sorted(
        payments,
        key=lambda item: (item.provider_created_at, item.payment_id),
    ):
        if (
            payment.order_id != question.provider_order_id
            or payment.payment_id == question.provider_payment_id
            or payment.currency != question.currency
        ):
            continue
        try:
            if await payment_is_stored(session, payment):
                await _undo(session)
                continue
            result = await project_provider_payment(
                session,
                payment=payment,
                observed_at=observed_at,
                own_account_id=own_account_id,
                asked_at_version=question.versions.get(payment.payment_id, 0),
            )
            if result is not None and result.disposition is not PaymentWebhookDisposition.PROJECTED:
                raise ProviderEvidencePersistenceError(
                    "Another payment on the order could not be projected",
                )
            await _commit(session)
        except PaymentMovedOnError:
            # An event about it was stored meanwhile. Its own check asks again.
            await _undo(session)
        except Exception as error:
            await _undo(session)
            unstored += 1
            _log_unstored(question, "another payment of the order", error)
        else:
            projected += result is not None
    return projected, unstored


def _log_unstored(question: _Question, what: str, error: Exception) -> None:
    # Only the kind of the error: its text can hold what Razorpay said.
    LOGGER.warning(
        "An answer of Razorpay could not be stored: payment_attempt=%s part=%s error_type=%s",
        question.payment_attempt_id,
        what,
        type(error).__name__,
    )


async def _order_is_read(
    session: AsyncSession, *, provider: str, provider_order_id: str | None
) -> bool:
    return bool(
        await session.scalar(
            select(
                exists().where(
                    Purchase.provider == provider,
                    Purchase.provider_reference == provider_order_id,
                    Purchase.merchant_reference_checked_at.is_not(None),
                ),
            ),
        )
    )


async def _ask_about_the_order(
    provider: RazorpayOrderProvider, provider_order_id: str
) -> RazorpayOrder | None:
    try:
        order = await answer_in_time(provider.fetch_order(provider_order_id))
    except RazorpayOrderProviderError as error:
        LOGGER.warning("Could not read an order's shop reference: %s", error.kind.value)
        return None
    if order.order_id != provider_order_id:
        LOGGER.error("Razorpay answered with a different order than the one asked for")
        return None
    return order


async def _store_shop_reference(
    session: AsyncSession,
    *,
    attempt: PaymentAttempt,
    order: RazorpayOrder,
    observed_at: datetime,
    own_account_id: str | None,
) -> None:
    """Learn once per order which shop purchase it belongs to. The caller holds the payment.

    Until this has succeeded, recovery outside the Payment Lab does not start for the
    order, because another order may already be paying for the same purchase.
    """
    if attempt.provider_order_id is None or await _order_is_read(
        session, provider=attempt.provider, provider_order_id=attempt.provider_order_id
    ):
        return
    attempt.merchant_reference = attempt.merchant_reference or merchant_reference(
        order.notes,
        receipt=order.receipt,
    )
    attempt.recovery_action_id = attempt.recovery_action_id or recovery_action_id(order.notes)
    if (
        attempt.merchant_reference is None
        and order.receipt is None
        and get_settings().merchant_purchase_from_receipt
    ):
        # This setup keeps the purchase number in the receipt. Without one the number is not
        # "none" but unknown, and another order may be paying for the same purchase.
        LOGGER.warning("An order has no receipt, so its shop purchase stays unknown")
        return
    account_id = await account_of_our_key(
        session,
        provider=attempt.provider,
        payment_id=attempt.provider_payment_id,
        order_id=attempt.provider_order_id,
        own_account_id=own_account_id,
    )
    await learn_the_shop(session, attempt, account_id, learned_at=observed_at)
    order_purchase_id = await session.scalar(
        select(Purchase.id).where(
            Purchase.provider == attempt.provider,
            Purchase.provider_reference == attempt.provider_order_id,
        ),
    )
    if order_purchase_id is not None:
        await record_shop_permission(
            session,
            order_purchase_id=order_purchase_id,
            account_id=attempt.account_id,
            order_id=attempt.provider_order_id,
            channels=contact_permission_channels(order.notes),
            recorded_at=observed_at,
        )
    await session.execute(
        update(Purchase)
        .where(
            Purchase.provider == attempt.provider,
            Purchase.provider_reference == attempt.provider_order_id,
        )
        .values(merchant_reference_checked_at=observed_at),
    )


async def _note_whether_listed(
    session: AsyncSession, *, attempt: PaymentAttempt, listed: bool, observed_at: datetime
) -> None:
    """Save whether Razorpay lists this payment for its order, when that changed.

    The same answer again is not new evidence. It used to be saved at every check, and each
    time the changed evidence cancelled the recovery plan.
    """
    scan = PaymentEvidenceRecord
    earlier = list(
        await session.scalars(
            select(scan)
            .where(
                scan.payment_attempt_id == attempt.id,
                scan.fact_name == "provider.matching_payment_count",
            )
            .order_by(scan.observed_at),
        )
    )
    value = "1" if listed else "0"
    lasting = [item for item in earlier if item.fresh_until is None]
    if lasting[-1].fact_value == value if lasting else listed:
        return
    payload: dict[str, object] = {
        "order_id": attempt.provider_order_id,
        "payment_id": attempt.provider_payment_id,
        "matching_payment_count": int(value),
    }
    await record_payment_evidence(
        session,
        PaymentEvidenceWrite(
            payment_attempt_id=attempt.id,
            source=PaymentEvidenceSource.RECONCILIATION,
            source_reference=f"provider-scan:{attempt.provider_order_id}:{len(lasting) + 1}",
            fact_name="provider.matching_payment_count",
            fact_value=value,
            content_sha256=canonical_sha256(payload),
            observed_at=observed_at,
            normalized_fields=payload,
            verified=True,
            reliability="authoritative",
        ),
    )
    await resolve_and_persist_payment_truth(
        session, payment_attempt=attempt, resolved_at=observed_at
    )


async def _open_question(
    session: AsyncSession, *, attempt_id: UUID, reference_time: datetime, asked_at: datetime
) -> _Question | str:
    """Decide whether Razorpay is asked about this payment, and store that it is. Or say why not."""
    attempt = await session.scalar(
        select(PaymentAttempt).where(PaymentAttempt.id == attempt_id).with_for_update(),
    )
    if attempt is None or attempt.provider_order_id is None:
        return "unchanged"
    state = await _load_reconciliation_state(session, attempt=attempt)
    if question_is_open(state, now=asked_at):
        return "deferred"
    if state.payment_state_version != attempt.state_version:
        _reset_reconciliation_state(state, payment_state_version=attempt.state_version)
    defer_reason = _defer_reason(state, reference_time=reference_time)
    if defer_reason is not None:
        return defer_reason
    if await _is_controlled_synthetic(session, attempt=attempt):
        state.exhausted_at = reference_time
        state.blocked_reason = "controlled_synthetic"
        state.last_attempt_at = None
        await _commit(session)
        return "synthetic_blocked"
    state.last_attempt_at = asked_at
    question = _Question(
        payment_attempt_id=attempt.id,
        provider=attempt.provider,
        provider_payment_id=attempt.provider_payment_id,
        provider_order_id=attempt.provider_order_id,
        amount_minor=attempt.amount_minor,
        currency=attempt.currency,
        state_version=attempt.state_version,
        asked_at=asked_at,
        due_at=state.next_retry_at,
        order_is_read=await _order_is_read(
            session, provider=attempt.provider, provider_order_id=attempt.provider_order_id
        ),
        versions=await versions_of_order(
            session, provider=attempt.provider, provider_order_id=attempt.provider_order_id
        ),
    )
    await _commit(session)
    return question


async def _lock_payment_asked_about(session: AsyncSession, question: _Question) -> PaymentAttempt:
    attempt = await lock_payment_after_its_recovery(
        session,
        provider=question.provider,
        provider_payment_id=question.provider_payment_id,
        provider_order_id=question.provider_order_id,
    )
    if attempt is None:
        raise RuntimeError("The payment that was asked about is gone")
    return attempt


async def _is_the_newest_question(session: AsyncSession, question: _Question) -> bool:
    """False: this question took too long and was asked again.

    A new question is only stored under the lock of the payment, which the caller holds. So the
    row of the checks needs no lock here, and keeps its place as the last one.
    """
    checks = PaymentTruthReconciliationState
    asked_at = await session.scalar(
        select(checks.last_attempt_at).where(
            checks.payment_attempt_id == question.payment_attempt_id
        )
    )
    return bool(asked_at == question.asked_at)


async def _state_of_question(
    session: AsyncSession, question: _Question
) -> PaymentTruthReconciliationState | None:
    """The row of the checks, locked. None: this question took too long and was asked again."""
    state: PaymentTruthReconciliationState | None = await session.scalar(
        select(PaymentTruthReconciliationState)
        .where(PaymentTruthReconciliationState.payment_attempt_id == question.payment_attempt_id)
        .with_for_update()
    )
    return state if state is not None and state.last_attempt_at == question.asked_at else None


def _leave_to_the_next_round(state: PaymentTruthReconciliationState) -> None:
    """The payment moved on, so this answer is not used and nobody may take it for a fresh one.

    The payment has another version than this row. So its checks begin anew, as after every event.
    """
    state.last_attempt_at = None


async def _reconcile_one(
    session: AsyncSession,
    *,
    attempt_id: UUID,
    provider: RazorpayOrderProvider,
    reference_time: datetime,
    own_account_id: str | None = None,
    retry_base_delay: timedelta = DEFAULT_RETRY_BASE_DELAY,
    retry_maximum_delay: timedelta = DEFAULT_RETRY_MAXIMUM_DELAY,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    circuit_failure_threshold: int = CIRCUIT_FAILURE_THRESHOLD,
    circuit_open_duration: timedelta = DEFAULT_CIRCUIT_OPEN_DURATION,
    asked_at: datetime | None = None,
) -> str:
    """Ask Razorpay about one payment and store the answer.

    First the question is stored. Then Razorpay is asked, and no lock is held meanwhile. Then the
    answer is stored in short transactions, each with the locks in the order of the whole
    application. An answer that is behind what was stored meanwhile is not used.

    One part of the answer that cannot be stored hides no other part. It is counted as a try, and
    ProviderEvidencePersistenceError says so after everything else was stored.

    ``asked_at`` is the real time of the question, where a round before it took long.
    """
    question = await _open_question(
        session,
        attempt_id=attempt_id,
        reference_time=reference_time,
        asked_at=asked_at or reference_time,
    )
    if isinstance(question, str):
        return question
    try:
        payments = await answer_in_time(provider.fetch_order_payments(question.provider_order_id))
    except RazorpayOrderProviderError as error:
        attempt = await _lock_payment_asked_about(session, question)
        state = await _state_of_question(session, question)
        if state is None:
            return "unavailable"
        if attempt.state_version != question.state_version:
            _leave_to_the_next_round(state)
            await _commit(session)
            return "unavailable"
        circuit_opened, exhausted = await _record_unavailable(
            session,
            attempt=attempt,
            state=state,
            error=error,
            observed_at=reference_time,
            retry_base_delay=retry_base_delay,
            retry_maximum_delay=retry_maximum_delay,
            max_attempts=max_attempts,
            circuit_failure_threshold=circuit_failure_threshold,
            circuit_open_duration=circuit_open_duration,
        )
        await _commit(session)
        if exhausted:
            return "unavailable_exhausted"
        if circuit_opened:
            return "unavailable_circuit"
        return "unavailable"
    order = (
        None
        if question.order_is_read
        else await _ask_about_the_order(provider, question.provider_order_id)
    )

    unstored = 0
    if order is not None:
        try:
            await _store_shop_reference(
                session,
                attempt=await _lock_payment_asked_about(session, question),
                order=order,
                observed_at=reference_time,
                own_account_id=own_account_id,
            )
            await _commit(session)
        except Exception as error:
            # Recovery does not start for an order whose shop purchase is not known.
            await _undo(session)
            unstored += 1
            _log_unstored(question, "the order", error)
    siblings_projected, unstored_siblings = await _project_sibling_payments(
        session,
        question=question,
        payments=payments,
        observed_at=reference_time,
        own_account_id=own_account_id,
    )
    matching = tuple(
        item
        for item in payments
        if item.order_id == question.provider_order_id
        and item.amount_minor == question.amount_minor
        and item.currency == question.currency
        and item.payment_id == question.provider_payment_id
    )
    unstored += unstored_siblings
    tries = _Tries(retry_base_delay, retry_maximum_delay, max_attempts)
    try:
        projected, exhausted = await _store_own_answer(
            session,
            question=question,
            payment=max(matching, key=lambda item: item.provider_created_at) if matching else None,
            observed_at=reference_time,
            own_account_id=own_account_id,
            unstored=unstored,
            tries=tries,
        )
    except Exception as error:
        await _undo(session)
        _log_unstored(question, "the payment itself", error)
        raise ProviderEvidencePersistenceError(
            "Provider response received but payment evidence persistence failed",
            projected=bool(siblings_projected),
            exhausted=await _count_the_try(
                session, question=question, observed_at=reference_time, tries=tries
            ),
        ) from error
    if unstored:
        raise ProviderEvidencePersistenceError(
            "A part of the provider response could not be stored",
            projected=projected or bool(siblings_projected),
            exhausted=exhausted,
        )
    return "projected" if projected or siblings_projected else "unchanged"


async def _count_the_try(
    session: AsyncSession, *, question: _Question, observed_at: datetime, tries: _Tries
) -> bool:
    """Count an answer about the payment itself that could not be stored. True: no tries are left.

    If even this cannot be stored, the question stays open and is asked again after
    QUESTION_STAYS_OPEN. Without a database no question can be stored, so none is asked either.
    """
    try:
        attempt = await _lock_payment_asked_about(session, question)
        next_check_at = await _next_check(session, attempt=attempt, observed_at=observed_at)
        state = await _state_of_question(session, question)
        if state is None:
            return False
        exhausted = False
        if attempt.state_version != question.state_version:
            _leave_to_the_next_round(state)
        else:
            exhausted = _count_unstored_answer(
                state,
                attempt=attempt,
                question=question,
                observed_at=observed_at,
                next_check_at=next_check_at,
                tries=tries,
            )
        await _commit(session)
    except Exception as error:
        await _undo(session)
        _log_unstored(question, "the count of the tries", error)
        return False
    return exhausted


async def _next_check(
    session: AsyncSession, *, attempt: PaymentAttempt, observed_at: datetime
) -> datetime | None:
    return next_payment_check(
        attempt.payment_created_at,
        now=observed_at,
        recovery_active=await _recovery_is_open(session, attempt),
    )


async def _store_own_answer(
    session: AsyncSession,
    *,
    question: _Question,
    payment: RazorpayOrderPayment | None,
    observed_at: datetime,
    own_account_id: str | None,
    unstored: int,
    tries: _Tries,
) -> tuple[bool, bool]:
    """Store what Razorpay said about the payment itself, and when it is asked about next.

    The row of the checks is locked last, as in every transaction that also needs a case.
    ``unstored``: so many other parts of the same answer could not be stored. Then this try counts
    as one that failed. Returns whether something new was stored, and whether no tries are left.
    """
    projected, version = False, question.state_version
    attempt: PaymentAttempt | None = None
    if payment is not None:
        try:
            result = await project_provider_payment(
                session,
                payment=payment,
                observed_at=observed_at,
                own_account_id=own_account_id,
                asked_at_version=question.state_version,
            )
        except PaymentMovedOnError:
            await _undo(session)
        else:
            if result is not None:
                if result.disposition is not PaymentWebhookDisposition.PROJECTED:
                    raise ProviderEvidencePersistenceError(
                        "Provider response could not be projected into canonical payment evidence"
                    )
                assert result.projection is not None
                projected, version = True, result.projection.state_version
                attempt = await session.get_one(PaymentAttempt, question.payment_attempt_id)
    if attempt is None:
        attempt = await _lock_payment_asked_about(session, question)
    if not await _is_the_newest_question(session, question):
        # The newer answer says whether the payment is listed. This one counts only if it was ahead.
        await _commit(session)
        return projected, False
    if attempt.state_version != version:
        state = await _state_of_question(session, question)
        if state is not None:
            _leave_to_the_next_round(state)
        await _commit(session)
        return False, False
    await _note_whether_listed(
        session, attempt=attempt, listed=payment is not None, observed_at=observed_at
    )
    next_check_at = await _next_check(session, attempt=attempt, observed_at=observed_at)
    state = await _state_of_question(session, question)
    exhausted = False
    if state is not None and unstored:
        exhausted = _count_unstored_answer(
            state,
            attempt=attempt,
            question=question,
            observed_at=observed_at,
            next_check_at=next_check_at,
            tries=tries,
        )
    elif state is not None:
        # Somebody asked for one more check while this one was on its way.
        again_at = state.next_retry_at if state.next_retry_at != question.due_at else None
        _record_provider_success(state, observed_at=observed_at, next_check_at=next_check_at)
        if again_at is not None and (next_check_at is None or again_at < next_check_at):
            state.next_retry_at = again_at
        elif next_check_at is None:
            await _finish_checks(session, attempt=attempt, state=state, finished_at=observed_at)
    await _commit(session)
    return projected, exhausted


async def reconcile_payment_truth_batch(
    session_factory: SessionFactory,
    *,
    provider: RazorpayOrderProvider,
    reference_time: datetime,
    batch_size: int,
    retry_base_delay: timedelta = DEFAULT_RETRY_BASE_DELAY,
    retry_maximum_delay: timedelta = DEFAULT_RETRY_MAXIMUM_DELAY,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    circuit_failure_threshold: int = CIRCUIT_FAILURE_THRESHOLD,
    circuit_open_duration: timedelta = DEFAULT_CIRCUIT_OPEN_DURATION,
    payment_attempt_ids: Collection[UUID] | None = None,
    own_account_id: str | None = None,
) -> PaymentTruthReconciliationResult:
    """``own_account_id`` is the account of the key behind ``provider``. An answer about it gets
    this name where nothing stored speaks against it."""
    if reference_time.tzinfo is None or reference_time.utcoffset() is None:
        raise ValueError("Reconciliation time must be timezone-aware")
    if not 1 <= batch_size <= 100:
        raise ValueError("Reconciliation batch size must be between 1 and 100")
    if max_attempts < 1:
        raise ValueError("Reconciliation max attempts must be positive")
    if not 1 <= circuit_failure_threshold <= max_attempts:
        raise ValueError("Circuit failure threshold must fit the retry budget")
    if circuit_open_duration <= timedelta(0):
        raise ValueError("Circuit open duration must be positive")
    retry_delay(
        failure_count=1,
        base_delay=retry_base_delay,
        maximum_delay=retry_maximum_delay,
    )
    async with session_factory() as session:
        candidate_ids = await _candidate_ids(
            session,
            reference_time=reference_time,
            batch_size=batch_size,
            payment_attempt_ids=payment_attempt_ids,
        )

    projected = unchanged = unavailable = persistence_failures = consecutive_failures = 0
    deferred = exhausted = synthetic_blocked = provider_calls = checked = 0
    circuit_opened = False
    started = monotonic()
    for attempt_id in candidate_ids:
        if consecutive_failures >= circuit_failure_threshold:
            circuit_opened = True
            break
        checked += 1
        try:
            async with session_factory() as session:
                outcome = await _reconcile_one(
                    session,
                    attempt_id=attempt_id,
                    provider=provider,
                    reference_time=reference_time,
                    own_account_id=own_account_id,
                    retry_base_delay=retry_base_delay,
                    retry_maximum_delay=retry_maximum_delay,
                    max_attempts=max_attempts,
                    circuit_failure_threshold=circuit_failure_threshold,
                    circuit_open_duration=circuit_open_duration,
                    asked_at=reference_time + timedelta(seconds=monotonic() - started),
                )
        except RazorpayOrderProviderError:
            provider_calls += 1
            unavailable += 1
            consecutive_failures += 1
            continue
        except ProviderEvidencePersistenceError as error:
            provider_calls += 1
            persistence_failures += 1
            projected += error.projected
            exhausted += error.exhausted
            continue
        if outcome == "deferred":
            deferred += 1
            continue
        if outcome == "exhausted":
            exhausted += 1
            continue
        if outcome == "synthetic_blocked":
            synthetic_blocked += 1
            continue
        if outcome.startswith("unavailable"):
            provider_calls += 1
            unavailable += 1
            consecutive_failures += 1
            if outcome == "unavailable_circuit":
                circuit_opened = True
            if outcome == "unavailable_exhausted":
                circuit_opened = True
                exhausted += 1
            continue
        provider_calls += 1
        consecutive_failures = 0
        if outcome == "projected":
            projected += 1
        else:
            unchanged += 1
    async with session_factory() as session:
        control_counts = await _control_counts(session, reference_time=reference_time)
    return PaymentTruthReconciliationResult(
        checked=checked,
        projected=projected,
        unchanged=unchanged,
        unavailable=unavailable,
        persistence_failures=persistence_failures,
        circuit_opened=circuit_opened,
        deferred=deferred,
        exhausted=exhausted,
        synthetic_blocked=synthetic_blocked,
        provider_calls=provider_calls,
        cooling_down_controls=control_counts.cooling_down,
        open_circuit_controls=control_counts.open_circuits,
        exhausted_controls=control_counts.exhausted,
        synthetic_blocked_controls=control_counts.synthetic_blocked,
        finished_controls=control_counts.finished,
        undecided_controls=control_counts.undecided,
        not_stored_controls=control_counts.not_stored,
    )
