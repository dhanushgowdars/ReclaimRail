"""Orders that a shop reports before its customer pays, and what Razorpay says about them.

The report is a claim. It may join an order to a purchase only after Razorpay has confirmed the
order, and it never says that anything was paid: only payments read from Razorpay, stored by the
same code as every other payment, can do that. Until then the report adds caution and nothing else.

Locks are taken in this order: report, cases, purchase rows. None is held while Razorpay is asked.
"""

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Final, Self
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import and_, case, exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.order_registration import (
    OrderRegistration,
    OrderRegistrationEvent,
    OrderRegistrationStatus,
)
from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import Purchase
from app.db.models.recovery import RecoveryAuditActor, RecoveryCase
from app.db.models.webhook import WebhookEvent
from app.domain.payments.check_schedule import (
    CHECKS_END_AFTER,
    next_payment_check,
    next_slow_retry,
)
from app.domain.purchase_endings.reports import standing
from app.integrations.razorpay.orders import (
    RazorpayOrder,
    RazorpayOrderPayment,
    RazorpayOrderPaymentStatus,
    RazorpayOrderProvider,
    RazorpayOrderProviderError,
    RazorpayOrderStatus,
    RazorpayProviderFailureKind,
)
from app.integrations.razorpay.references import (
    contact_permission_channels,
    merchant_reference,
    normalize_reference,
    recovery_action_id,
)
from app.services.contact_permission_service import record_shop_permission
from app.services.order_registration_facts import (
    CHECKS_ENDED,
    registration_is_open,
    registration_needs_person,
)
from app.services.payment_projector import PaymentMovedOnError
from app.services.payment_truth_reconciliation import (
    CIRCUIT_FAILURE_THRESHOLD,
    CONTROLLED_SYNTHETIC_EVIDENCE_SOURCES,
    DEFAULT_MAX_ATTEMPTS,
    DEFAULT_RETRY_BASE_DELAY,
    DEFAULT_RETRY_MAXIMUM_DELAY,
    payment_is_stored,
    project_provider_payment,
    retry_delay,
    versions_of_order,
)
from app.services.payment_truth_service import canonical_sha256
from app.services.payment_webhook_processor import PaymentWebhookDisposition
from app.services.purchase_ending_service import PurchaseKey
from app.services.purchase_report_store import StoredReports
from app.services.purchase_service import (
    TERMINAL_CASE_STATUS_VALUES,
    RegisteredOrderProblem,
    attach_registered_order,
    merchant_purchase_reference,
)
from app.services.recovery_audit_store import (
    RecoveryAuditAppendRequest,
    append_recovery_audit_event,
)

LOGGER = logging.getLogger("reclaimrail.order-registration")
SessionFactory = async_sessionmaker[AsyncSession]

PROVIDER: Final = "razorpay"
# Longer than two provider calls with their time limits. After it another worker may take over.
CLAIM_LIFETIME: Final = timedelta(minutes=2)
# Razorpay may need a moment before a new order can be read.
NOT_FOUND_TRIES: Final = 3
ACCOUNT_RECHECK: Final = timedelta(hours=1)
RATE_LIMIT_REST: Final = timedelta(minutes=1)
# Different reports about one order are kept beside the first one, but not without end.
MAXIMUM_OTHER_CLAIMS: Final = 10


class ReviewReason(StrEnum):
    """Why a person has to look at a report."""

    ACCOUNT_NOT_PROVEN = "account_not_proven"
    REPORTED_DIFFERENTLY = "reported_differently"
    ORDER_NOT_FOUND = "order_not_found"
    ORDER_AMOUNT_DIFFERS = "order_amount_differs"
    PURCHASE_NUMBER_DIFFERS = "purchase_number_differs"
    PURCHASE_AMOUNT_DIFFERS = "purchase_amount_differs"
    PURCHASE_CURRENCY_DIFFERS = "purchase_currency_differs"
    ANOTHER_PURCHASE = "belongs_to_another_purchase"
    # Its payments are made up for a drill, so Razorpay must never be asked about it.
    MADE_UP_ORDER = "made_up_order"
    CHECKS_ENDED = CHECKS_ENDED


class CheckProblem(StrEnum):
    """Why the last question to Razorpay did not settle the report."""

    RAZORPAY_UNAVAILABLE = "razorpay_unavailable"
    ORDER_NOT_FOUND = "order_not_found"
    ANSWER_INVALID = "answer_invalid"
    PAID_WITHOUT_PAYMENT = "paid_without_payment"
    PAYMENT_NOT_STORED = "payment_not_stored"


class RegistrationDecision(StrEnum):
    CHECK_AGAIN = "check_again"
    SAME_PURCHASE = "same_purchase"
    DISMISS = "dismiss"


class RegistrationDisposition(StrEnum):
    ACCEPTED = "accepted"
    ALREADY_REGISTERED = "already_registered"
    CONFLICT = "conflict"


class RegistrationConflictError(ValueError):
    """The decision does not fit the state of the report."""


class OrderToRegister(BaseModel):
    """What a shop's server says about one Razorpay order. No customer details are accepted."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    # Razorpay's own form. The ID becomes part of an address, so nothing else is let through.
    order_id: str = Field(pattern=r"^order_[A-Za-z0-9_]{1,100}$")
    purchase_number: str = Field(min_length=1, max_length=256)
    amount_minor: int = Field(strict=True, ge=1, le=10**12)
    currency: str = Field(pattern=r"^[A-Za-z]{3}$")

    @field_validator("purchase_number")
    @classmethod
    def _same_form_as_in_a_note(cls, value: str) -> str:
        reference = normalize_reference(value)
        if reference is None or not reference.isprintable():
            raise ValueError("The purchase number must have 1 to 128 printable characters")
        return reference

    @model_validator(mode="after")
    def _upper_case_currency(self) -> Self:
        self.currency = self.currency.upper()
        return self


@dataclass(frozen=True, slots=True)
class RegistrationReceipt:
    disposition: RegistrationDisposition
    registration_id: UUID
    status: str
    needs_person: bool
    reason: str | None


@dataclass(frozen=True, slots=True)
class OrderRegistrationCheckResult:
    checked: int = 0
    provider_calls: int = 0
    verified: int = 0
    refused: int = 0
    payments_stored: int = 0
    unavailable: int = 0
    # Reports with nothing left to ask, or that a person must look at.
    waiting_for_person: int = 0
    rate_limited: bool = False


def _require_aware(value: datetime) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("The time must be timezone-aware")


# --- History ----------------------------------------------------------------------------------


def _event_hash(
    *,
    registration_id: UUID,
    sequence_number: int,
    event_type: str,
    event_data: dict[str, Any],
    occurred_at: datetime,
    previous_event_hash: str | None,
) -> str:
    return canonical_sha256(
        {
            "registration_id": str(registration_id),
            "sequence_number": sequence_number,
            "event_type": event_type,
            "event_data": event_data,
            # One spelling, whatever time zone the database session uses.
            "occurred_at": occurred_at.timestamp(),
            "previous_event_hash": previous_event_hash,
        },
    )


async def _record(
    session: AsyncSession,
    registration: OrderRegistration,
    event: str,
    *,
    at: datetime,
    actor: RecoveryAuditActor,
    data: dict[str, Any] | None = None,
    cases: Sequence[RecoveryCase] = (),
) -> None:
    """Add to the report's own history and, if there is one, to the case's audit chain.

    The caller holds the report's lock, so two writers never use the same number.
    """
    last = (
        await session.execute(
            select(OrderRegistrationEvent.sequence_number, OrderRegistrationEvent.event_hash)
            .where(OrderRegistrationEvent.registration_id == registration.id)
            .order_by(OrderRegistrationEvent.sequence_number.desc())
            .limit(1),
        )
    ).first()
    content: dict[str, Any] = {
        "order_id": registration.provider_order_id,
        "purchase_number": registration.merchant_reference,
        "status": registration.status,
        "actor": actor.value,
        **(data or {}),
    }
    number = 1 if last is None else last.sequence_number + 1
    previous = None if last is None else last.event_hash
    session.add(
        OrderRegistrationEvent(
            registration_id=registration.id,
            sequence_number=number,
            event_type=event,
            event_data=content,
            occurred_at=at,
            previous_event_hash=previous,
            event_hash=_event_hash(
                registration_id=registration.id,
                sequence_number=number,
                event_type=event,
                event_data=content,
                occurred_at=at,
                previous_event_hash=previous,
            ),
        ),
    )
    registration.updated_at = at
    await session.flush()
    if cases:
        newest = max(
            cases,
            key=lambda item: (item.status not in TERMINAL_CASE_STATUS_VALUES, item.opened_at),
        )
        await append_recovery_audit_event(
            session,
            recovery_case_id=newest.id,
            request=RecoveryAuditAppendRequest(
                event_type=f"purchase.order.{event}",
                actor_type=actor,
                event_data=content,
                occurred_at=at,
            ),
        )


async def registration_history_is_intact(session: AsyncSession, registration_id: UUID) -> bool:
    """Whether every event is still there in its order and with its first content."""
    previous: str | None = None
    number = 0
    for event in await session.scalars(
        select(OrderRegistrationEvent)
        .where(OrderRegistrationEvent.registration_id == registration_id)
        .order_by(OrderRegistrationEvent.sequence_number),
    ):
        number += 1
        if (
            event.sequence_number != number
            or event.previous_event_hash != previous
            or event.event_hash
            != _event_hash(
                registration_id=registration_id,
                sequence_number=event.sequence_number,
                event_type=event.event_type,
                event_data=event.event_data,
                occurred_at=event.occurred_at,
                previous_event_hash=event.previous_event_hash,
            )
        ):
            return False
        previous = event.event_hash
    return number > 0


async def _lock_cases(
    session: AsyncSession, registration: OrderRegistration
) -> tuple[RecoveryCase, ...]:
    """Lock the recovery cases of the purchase this report names, if we know it."""
    named = select(func.coalesce(Purchase.joined_into_id, Purchase.id)).where(
        Purchase.provider == registration.provider,
        # Another shop's purchase is never touched by this report.
        Purchase.account_id == registration.account_id,
        Purchase.provider_reference.in_(
            (
                registration.provider_order_id,
                merchant_purchase_reference(
                    registration.account_id, registration.merchant_reference
                ),
            ),
        ),
    )
    rows = select(Purchase.id).where(
        or_(Purchase.id.in_(named), Purchase.joined_into_id.in_(named)),
    )
    return tuple(
        await session.scalars(
            select(RecoveryCase)
            .where(RecoveryCase.purchase_id.in_(rows))
            .order_by(RecoveryCase.id)
            .with_for_update(),
        ),
    )


async def _lock_registration(
    session: AsyncSession, registration_id: UUID
) -> OrderRegistration | None:
    registration: OrderRegistration | None = await session.scalar(
        select(OrderRegistration)
        .where(OrderRegistration.id == registration_id)
        .with_for_update()
        .execution_options(populate_existing=True),
    )
    return registration


# --- The shop's report ------------------------------------------------------------------------


def _open_review(registration: OrderRegistration, reason: ReviewReason, *, at: datetime) -> None:
    registration.review_reason = reason.value
    registration.review_opened_at = at
    registration.reviewed_at = None
    registration.reviewed_by = None


def _close_review_without_person(registration: OrderRegistration) -> None:
    registration.review_reason = None
    registration.review_opened_at = None
    registration.reviewed_at = None
    registration.reviewed_by = None


def _receipt(
    registration: OrderRegistration, disposition: RegistrationDisposition
) -> RegistrationReceipt:
    waiting = registration_needs_person(registration)
    return RegistrationReceipt(
        disposition=disposition,
        registration_id=registration.id,
        status=registration.status,
        needs_person=waiting,
        reason=registration.review_reason if waiting else None,
    )


async def register_order(
    session: AsyncSession,
    *,
    account_id: str,
    order: OrderToRegister,
    received_at: datetime,
) -> RegistrationReceipt:
    """Store a report once. Razorpay is not asked here, and nothing is joined or paid.

    ``account_id`` is the shop that signed the request, never a field of the body. The caller
    commits also after a conflict, because the conflict itself must stay on record.
    """
    _require_aware(received_at)
    inserted = await session.scalar(
        insert(OrderRegistration)
        .values(
            id=uuid4(),
            provider=PROVIDER,
            account_id=account_id,
            provider_order_id=order.order_id,
            merchant_reference=order.purchase_number,
            amount_minor=order.amount_minor,
            currency=order.currency,
            status=OrderRegistrationStatus.PENDING.value,
            registered_at=received_at,
            checking_since=received_at,
            next_check_at=received_at,
            updated_at=received_at,
        )
        .on_conflict_do_nothing(constraint="uq_merchant_order_registrations_order")
        .returning(OrderRegistration.id),
    )
    registration = (
        await session.execute(
            select(OrderRegistration)
            .where(
                OrderRegistration.provider == PROVIDER,
                OrderRegistration.account_id == account_id,
                OrderRegistration.provider_order_id == order.order_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True),
        )
    ).scalar_one()
    if inserted is not None:
        await _record(
            session,
            registration,
            "registered",
            at=received_at,
            actor=RecoveryAuditActor.SYSTEM,
            data={"amount_minor": order.amount_minor, "currency": order.currency},
            cases=await _lock_cases(session, registration),
        )
        return _receipt(registration, RegistrationDisposition.ACCEPTED)

    claim = {
        "merchant_reference": order.purchase_number,
        "amount_minor": order.amount_minor,
        "currency": order.currency,
    }
    first = {name: getattr(registration, name) for name in claim}
    if claim == first:
        return _receipt(registration, RegistrationDisposition.ALREADY_REGISTERED)

    if claim not in registration.other_claims:
        if len(registration.other_claims) < MAXIMUM_OTHER_CLAIMS:
            registration.other_claims = [*registration.other_claims, claim]
        if not registration_needs_person(registration):
            _open_review(registration, ReviewReason.REPORTED_DIFFERENTLY, at=received_at)
            await _record(
                session,
                registration,
                "reported_differently",
                at=received_at,
                actor=RecoveryAuditActor.SYSTEM,
                data={"other_claim": claim},
                cases=await _lock_cases(session, registration),
            )
    return RegistrationReceipt(
        disposition=RegistrationDisposition.CONFLICT,
        registration_id=registration.id,
        status=registration.status,
        needs_person=registration_needs_person(registration),
        reason=ReviewReason.REPORTED_DIFFERENTLY.value,
    )


# --- Asking Razorpay --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Claim:
    registration_id: UUID
    token: UUID
    order_id: str
    # The order itself is read until its payments are known to be complete.
    read_order: bool


async def _account_is_proven(
    session: AsyncSession, registration: OrderRegistration, *, own_account_id: str | None
) -> bool:
    """Whether our key may be used to look at this order for this shop.

    Razorpay's order does not say whose it is. So either the signing shop is the account of our
    key, or a signed Razorpay event has already named this shop for this order.
    """
    if own_account_id is not None and registration.account_id == own_account_id:
        return True
    return bool(
        await session.scalar(
            select(
                exists().where(
                    PaymentAttempt.provider == registration.provider,
                    PaymentAttempt.provider_order_id == registration.provider_order_id,
                    PaymentAttempt.account_id == registration.account_id,
                ),
            ),
        ),
    )


async def _payment_is_known(session: AsyncSession, registration: OrderRegistration) -> bool:
    return bool(
        await session.scalar(
            select(
                exists().where(
                    PaymentAttempt.provider == registration.provider,
                    PaymentAttempt.provider_order_id == registration.provider_order_id,
                ),
            ),
        ),
    )


async def _claim(
    session: AsyncSession,
    registration_id: UUID,
    *,
    own_account_id: str | None,
    now: datetime,
) -> _Claim | None:
    """Take one report for a short time, or settle it without asking Razorpay."""
    registration = await session.scalar(
        select(OrderRegistration)
        .where(OrderRegistration.id == registration_id, _is_due(now))
        .with_for_update(skip_locked=True),
    )
    if registration is None:
        return None
    if await _order_is_made_up(session, registration):
        await _refuse(
            session,
            registration,
            ReviewReason.MADE_UP_ORDER,
            cases=await _lock_cases(session, registration),
            now=now,
        )
        return None
    if registration.status == OrderRegistrationStatus.PENDING.value:
        if not await _account_is_proven(session, registration, own_account_id=own_account_id):
            await _wait_for_account(session, registration, now=now)
            return None
        if registration.review_reason == ReviewReason.ACCOUNT_NOT_PROVEN.value:
            _close_review_without_person(registration)
            await _record(
                session,
                registration,
                "account_proven",
                at=now,
                actor=RecoveryAuditActor.SYSTEM,
            )
    elif registration.payments_checked_at is not None and await _payment_is_known(
        session, registration
    ):
        # From here on the ordinary payment checks look after this order.
        registration.next_check_at = None
        return None
    registration.claim_token = uuid4()
    registration.claim_expires_at = now + CLAIM_LIFETIME
    registration.attempt_count += 1
    registration.last_checked_at = now
    await session.flush()
    return _Claim(
        registration_id=registration.id,
        token=registration.claim_token,
        order_id=registration.provider_order_id,
        read_order=registration.payments_checked_at is None,
    )


async def _order_is_made_up(session: AsyncSession, registration: OrderRegistration) -> bool:
    source = func.lower(func.btrim(WebhookEvent.payload["reclaimrail_evidence_source"].astext))
    return bool(
        await session.scalar(
            select(
                exists().where(
                    PaymentAttempt.provider == registration.provider,
                    PaymentAttempt.provider_order_id == registration.provider_order_id,
                    WebhookEvent.id == PaymentAttempt.state_webhook_event_id,
                    source.in_(CONTROLLED_SYNTHETIC_EVIDENCE_SOURCES),
                )
            ),
        )
    )


def _is_due(now: datetime) -> Any:
    return and_(
        OrderRegistration.next_check_at <= now,
        or_(
            OrderRegistration.claim_expires_at.is_(None),
            OrderRegistration.claim_expires_at <= now,
        ),
    )


async def _wait_for_account(
    session: AsyncSession, registration: OrderRegistration, *, now: datetime
) -> None:
    ended = now - registration.checking_since >= CHECKS_END_AFTER
    registration.next_check_at = None if ended else now + ACCOUNT_RECHECK
    if not registration_needs_person(registration):
        _open_review(registration, ReviewReason.ACCOUNT_NOT_PROVEN, at=now)
        await _record(
            session,
            registration,
            "account_not_proven",
            at=now,
            actor=RecoveryAuditActor.SYSTEM,
            cases=await _lock_cases(session, registration),
        )


async def _locked_claim(session: AsyncSession, claim: _Claim) -> OrderRegistration | None:
    """The report, if this worker still owns it. A late answer changes nothing."""
    registration = await _lock_registration(session, claim.registration_id)
    if registration is None or registration.claim_token != claim.token:
        return None
    return registration


def _release(registration: OrderRegistration) -> None:
    registration.claim_token = None
    registration.claim_expires_at = None


async def _refuse(
    session: AsyncSession,
    registration: OrderRegistration,
    reason: ReviewReason,
    *,
    cases: Sequence[RecoveryCase],
    now: datetime,
    data: dict[str, Any] | None = None,
) -> None:
    registration.status = OrderRegistrationStatus.REFUSED.value
    registration.next_check_at = None
    _release(registration)
    _open_review(registration, reason, at=now)
    await _record(
        session,
        registration,
        "refused",
        at=now,
        actor=RecoveryAuditActor.RAZORPAY,
        data={"reason": reason.value, **(data or {})},
        cases=cases,
    )


ATTACH_REASONS: Final = {
    # The shop must not learn that the order exists for somebody else.
    RegisteredOrderProblem.ANOTHER_ACCOUNT: ReviewReason.ORDER_NOT_FOUND,
    RegisteredOrderProblem.ANOTHER_PURCHASE: ReviewReason.ANOTHER_PURCHASE,
    RegisteredOrderProblem.AMOUNT_DIFFERS: ReviewReason.PURCHASE_AMOUNT_DIFFERS,
    RegisteredOrderProblem.CURRENCY_DIFFERS: ReviewReason.PURCHASE_CURRENCY_DIFFERS,
}


async def judge_again_with_new_amount(
    session: AsyncSession, key: PurchaseKey, *, amount_minor: int, currency: str, now: datetime
) -> int:
    """The new order came before the report of its amount and was refused for it. Ask once more.

    A person who has closed the review already is not asked again. The caller commits, together
    with the report.
    """
    ids = await session.scalars(
        select(OrderRegistration.id)
        .where(
            OrderRegistration.account_id == key.account_id,
            OrderRegistration.merchant_reference == key.purchase_number,
            OrderRegistration.amount_minor == amount_minor,
            OrderRegistration.currency == currency,
        )
        .order_by(OrderRegistration.id)
    )
    # Every report first and its cases afterwards, as a running check does. The lock waits for
    # such a check, so its refusal is seen here.
    locked = [await _lock_registration(session, registration_id) for registration_id in tuple(ids)]
    refused = [
        registration
        for registration in locked
        if registration is not None
        and registration.status == OrderRegistrationStatus.REFUSED.value
        and registration.review_reason == ReviewReason.PURCHASE_AMOUNT_DIFFERS.value
        and registration.reviewed_at is None
    ]
    for registration in refused:
        _check_from_the_start(registration, now=now)
        await _record(
            session,
            registration,
            "judged_again",
            at=now,
            actor=RecoveryAuditActor.SYSTEM,
            data={"reason": "the shop reported this amount for the purchase"},
            cases=await _lock_cases(session, registration),
        )
    return len(refused)


def _check_from_the_start(registration: OrderRegistration, *, now: datetime) -> None:
    if registration.status == OrderRegistrationStatus.REFUSED.value:
        registration.status = OrderRegistrationStatus.PENDING.value
    _close_review_without_person(registration)
    registration.checking_since = now
    registration.next_check_at = now
    registration.consecutive_failures = 0
    registration.check_problem = None
    _release(registration)


async def _is_the_changed_amount(session: AsyncSession, registration: OrderRegistration) -> bool:
    """The shop said in a signed report that the purchase costs exactly this now."""
    reports = StoredReports(session)
    now = standing(
        [
            item.report
            for item in await reports.reports(
                PurchaseKey(registration.account_id, registration.merchant_reference)
            )
        ]
    )
    return (
        now.ended is None
        and not now.amount_unclear
        and (now.amount_minor, now.currency) == (registration.amount_minor, registration.currency)
    )


async def _judge_order(
    session: AsyncSession, claim: _Claim, order: RazorpayOrder, *, now: datetime
) -> OrderRegistrationStatus | None:
    """Compare Razorpay's order with the report and join it, or refuse the report."""
    registration = await _locked_claim(session, claim)
    if registration is None:
        return None
    if registration.status != OrderRegistrationStatus.PENDING.value:
        return OrderRegistrationStatus(registration.status)
    cases = await _lock_cases(session, registration)
    if (order.amount_minor, order.currency) != (registration.amount_minor, registration.currency):
        await _refuse(
            session,
            registration,
            ReviewReason.ORDER_AMOUNT_DIFFERS,
            cases=cases,
            now=now,
            data={
                "reported_amount_minor": registration.amount_minor,
                "reported_currency": registration.currency,
                "razorpay_amount_minor": order.amount_minor,
                "razorpay_currency": order.currency,
            },
        )
        return OrderRegistrationStatus.REFUSED
    if recovery_action_id(order.notes) is not None:
        await _refuse(session, registration, ReviewReason.ANOTHER_PURCHASE, cases=cases, now=now)
        return OrderRegistrationStatus.REFUSED
    noted = merchant_reference(order.notes)
    if noted is not None and noted != registration.merchant_reference:
        await _refuse(
            session,
            registration,
            ReviewReason.PURCHASE_NUMBER_DIFFERS,
            cases=cases,
            now=now,
            data={"purchase_number_in_order": noted},
        )
        return OrderRegistrationStatus.REFUSED

    row, problem = await attach_registered_order(
        session,
        provider=registration.provider,
        order_id=registration.provider_order_id,
        account_id=registration.account_id,
        merchant_reference=registration.merchant_reference,
        amount_minor=registration.amount_minor,
        currency=registration.currency,
        observed_at=now,
        other_amount_accepted=registration.other_amount_accepted
        or await _is_the_changed_amount(session, registration),
    )
    if problem is not None:
        await _refuse(session, registration, ATTACH_REASONS[problem], cases=cases, now=now)
        return OrderRegistrationStatus.REFUSED
    await record_shop_permission(
        session,
        order_purchase_id=row.id,
        account_id=registration.account_id,
        order_id=registration.provider_order_id,
        channels=contact_permission_channels(order.notes),
        recorded_at=now,
    )
    row.merchant_reference_checked_at = now
    registration.purchase_id = row.id
    registration.status = OrderRegistrationStatus.VERIFIED.value
    registration.verified_at = now
    await _record(
        session,
        registration,
        "verified",
        at=now,
        actor=RecoveryAuditActor.RAZORPAY,
        data={
            # Without the note the grouping rests on the shop's signed report alone.
            "purchase_number_in_order": noted is not None,
            "join_waits": row.joined_at is None,
        },
        cases=cases,
    )
    return OrderRegistrationStatus.VERIFIED


async def _recovery_is_open(session: AsyncSession, registration: OrderRegistration) -> bool:
    root = (
        select(func.coalesce(Purchase.joined_into_id, Purchase.id))
        .where(Purchase.id == registration.purchase_id)
        .scalar_subquery()
    )
    return bool(
        await session.scalar(
            select(
                exists().where(
                    RecoveryCase.purchase_id.in_((root, registration.purchase_id)),
                    RecoveryCase.status.not_in(TERMINAL_CASE_STATUS_VALUES),
                ),
            ),
        ),
    )


async def _end_checks(
    session: AsyncSession, registration: OrderRegistration, *, now: datetime
) -> None:
    """Nothing more is asked. A report that was never settled goes to a person."""
    registration.next_check_at = None
    if registration_is_open(registration) and not registration_needs_person(registration):
        _open_review(registration, ReviewReason.CHECKS_ENDED, at=now)
        await _record(
            session,
            registration,
            "checks_ended",
            at=now,
            actor=RecoveryAuditActor.WORKER,
            data={"problem": registration.check_problem},
            cases=await _lock_cases(session, registration),
        )


async def _finish_check(
    session: AsyncSession,
    claim: _Claim,
    *,
    order: RazorpayOrder | None,
    payments: Sequence[RazorpayOrderPayment],
    now: datetime,
) -> None:
    """Note that every payment Razorpay listed is stored, and when to look again."""
    registration = await _locked_claim(session, claim)
    if registration is None:
        return
    _release(registration)
    registration.consecutive_failures = 0
    registration.check_problem = None
    succeeded = any(item.status is not RazorpayOrderPaymentStatus.FAILED for item in payments)
    if order is not None and order.status is RazorpayOrderStatus.PAID and not succeeded:
        # Razorpay calls the order paid but shows no payment. That is neither paid nor unpaid.
        registration.check_problem = CheckProblem.PAID_WITHOUT_PAYMENT.value
    elif registration.payments_checked_at is None:
        registration.payments_checked_at = now
        await _record(
            session,
            registration,
            "payments_checked",
            at=now,
            actor=RecoveryAuditActor.RAZORPAY,
            data={"payments": len(payments), "successful_payment_found": succeeded},
            cases=await _lock_cases(session, registration),
        )
    if registration.payments_checked_at is not None and payments:
        registration.next_check_at = None
        return
    registration.next_check_at = next_payment_check(
        registration.checking_since,
        now=now,
        recovery_active=await _recovery_is_open(session, registration),
    )
    if registration.check_problem is not None and (
        now - registration.checking_since >= CHECKS_END_AFTER
    ):
        registration.next_check_at = None
    if registration.next_check_at is None:
        await _end_checks(session, registration, now=now)


async def _note_failure(
    session: AsyncSession,
    claim: _Claim,
    problem: CheckProblem,
    *,
    now: datetime,
    retry_base_delay: timedelta,
    retry_maximum_delay: timedelta,
    max_attempts: int,
) -> OrderRegistrationStatus | None:
    registration = await _locked_claim(session, claim)
    if registration is None:
        return None
    _release(registration)
    registration.consecutive_failures += 1
    failures = registration.consecutive_failures
    repeated = registration.check_problem == problem.value
    registration.check_problem = problem.value
    if (
        problem is CheckProblem.ORDER_NOT_FOUND
        and registration.status == OrderRegistrationStatus.PENDING.value
        and repeated
        and failures >= NOT_FOUND_TRIES
    ):
        await _refuse(
            session,
            registration,
            ReviewReason.ORDER_NOT_FOUND,
            cases=await _lock_cases(session, registration),
            now=now,
        )
        return OrderRegistrationStatus.REFUSED
    if failures < max_attempts:
        registration.next_check_at = now + retry_delay(
            failure_count=failures,
            base_delay=retry_base_delay,
            maximum_delay=retry_maximum_delay,
        )
        return None
    registration.next_check_at = next_slow_retry(
        registration.checking_since,
        now=now,
        failures_after_budget=failures - max_attempts,
    )
    if registration.next_check_at is None:
        await _end_checks(session, registration, now=now)
    return None


def _problem_of(error: RazorpayOrderProviderError) -> CheckProblem:
    if error.status_code in {400, 404}:
        return CheckProblem.ORDER_NOT_FOUND
    if error.kind is RazorpayProviderFailureKind.MALFORMED_RESPONSE:
        return CheckProblem.ANSWER_INVALID
    # A refused key (401, 403) says nothing about the order.
    return CheckProblem.RAZORPAY_UNAVAILABLE


async def store_order_payments(
    session_factory: SessionFactory,
    payments: Sequence[RazorpayOrderPayment],
    *,
    versions: Mapping[str, int],
    now: datetime,
    own_account_id: str | None = None,
) -> int:
    """Hand each payment to the code that stores every payment. It alone decides what is paid.

    ``versions`` is versions_of_order from before the question. An answer that is behind what was
    stored meanwhile is left out. That payment has a new version, so its own check asks again.
    A payment that cannot be stored hides no other: the first error is raised after the last one.
    """
    stored = 0
    problem: Exception | None = None
    for payment in sorted(payments, key=lambda item: (item.provider_created_at, item.payment_id)):
        try:
            async with session_factory.begin() as session:
                if await payment_is_stored(session, payment):
                    continue
                result = await project_provider_payment(
                    session,
                    payment=payment,
                    observed_at=now,
                    own_account_id=own_account_id,
                    asked_at_version=versions.get(payment.payment_id, 0),
                )
                if result is None:
                    continue
                if result.disposition is not PaymentWebhookDisposition.PROJECTED:
                    raise ValueError("The stored evidence refused this payment")
                stored += 1
        except PaymentMovedOnError:
            continue
        except Exception as error:
            problem = problem or error
    if problem is not None:
        raise problem
    return stored


async def check_registered_orders(
    session_factory: SessionFactory,
    *,
    provider: RazorpayOrderProvider,
    reference_time: datetime,
    own_account_id: str | None,
    batch_size: int = 25,
    retry_base_delay: timedelta = DEFAULT_RETRY_BASE_DELAY,
    retry_maximum_delay: timedelta = DEFAULT_RETRY_MAXIMUM_DELAY,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    failure_threshold: int = CIRCUIT_FAILURE_THRESHOLD,
    registration_ids: Sequence[UUID] | None = None,
) -> OrderRegistrationCheckResult:
    """Ask Razorpay about reported orders and store the payments it lists.

    Bounded like the payment checks: quick retries, then slow ones, and an end after a week with
    a person. A crash at any point leaves the report open, and the next run starts it again.
    """
    _require_aware(reference_time)
    if not 1 <= batch_size <= 100:
        raise ValueError("The batch size must be between 1 and 100")
    async with session_factory() as session:
        due = select(OrderRegistration.id).where(_is_due(reference_time))
        if registration_ids is not None:
            due = due.where(OrderRegistration.id.in_(registration_ids))
        ids = tuple(
            await session.scalars(
                due.order_by(
                    # First the reports that pause a recovery right now.
                    case((OrderRegistration.payments_checked_at.is_(None), 0), else_=1),
                    OrderRegistration.next_check_at,
                    OrderRegistration.id,
                ).limit(batch_size),
            ),
        )

    checked = calls = verified = refused = stored = unavailable = failures_in_a_row = 0
    rate_limited = False
    for registration_id in ids:
        if rate_limited or failures_in_a_row >= failure_threshold:
            break
        async with session_factory.begin() as session:
            claim = await _claim(
                session, registration_id, own_account_id=own_account_id, now=reference_time
            )
        if claim is None:
            continue
        checked += 1
        order: RazorpayOrder | None = None
        problem: CheckProblem
        try:
            if claim.read_order:
                calls += 1
                order = await provider.fetch_order(claim.order_id)
                if order.order_id != claim.order_id:
                    raise RazorpayOrderProviderError(
                        "Razorpay answered with another order",
                        retryable=False,
                        kind=RazorpayProviderFailureKind.MALFORMED_RESPONSE,
                    )
                async with session_factory.begin() as session:
                    outcome = await _judge_order(session, claim, order, now=reference_time)
                if outcome is not OrderRegistrationStatus.VERIFIED:
                    refused += outcome is OrderRegistrationStatus.REFUSED
                    failures_in_a_row = 0
                    continue
                verified += 1
            async with session_factory() as session:
                versions = await versions_of_order(
                    session, provider=PROVIDER, provider_order_id=claim.order_id
                )
            calls += 1
            payments = await provider.fetch_order_payments(claim.order_id)
            if any(item.order_id != claim.order_id for item in payments):
                raise RazorpayOrderProviderError(
                    "Razorpay answered with payments of another order",
                    retryable=False,
                    kind=RazorpayProviderFailureKind.MALFORMED_RESPONSE,
                )
            failures_in_a_row = 0
            stored += await store_order_payments(
                session_factory,
                payments,
                versions=versions,
                now=reference_time,
                own_account_id=own_account_id,
            )
            async with session_factory.begin() as session:
                await _finish_check(
                    session, claim, order=order, payments=payments, now=reference_time
                )
            continue
        except RazorpayOrderProviderError as error:
            unavailable += 1
            problem = _problem_of(error)
            if problem is CheckProblem.RAZORPAY_UNAVAILABLE:
                failures_in_a_row += 1
            rate_limited = error.kind is RazorpayProviderFailureKind.RATE_LIMITED
        except ValueError:
            # Razorpay answered, but the payment does not fit what is stored. Money stays unknown.
            LOGGER.exception("A payment on a reported order could not be stored")
            problem = CheckProblem.PAYMENT_NOT_STORED
        async with session_factory.begin() as session:
            outcome = await _note_failure(
                session,
                claim,
                problem,
                now=reference_time,
                retry_base_delay=retry_base_delay,
                retry_maximum_delay=retry_maximum_delay,
                max_attempts=max_attempts,
            )
            refused += outcome is OrderRegistrationStatus.REFUSED

    async with session_factory.begin() as session:
        if rate_limited:
            # "Too many requests" is about our key, so every report rests, not only this one.
            await session.execute(
                update(OrderRegistration)
                .where(OrderRegistration.next_check_at < reference_time + RATE_LIMIT_REST)
                .values(next_check_at=reference_time + RATE_LIMIT_REST)
                .execution_options(synchronize_session=False),
            )
        waiting = await session.scalar(
            select(func.count())
            .select_from(OrderRegistration)
            .where(
                OrderRegistration.review_reason.is_not(None),
                OrderRegistration.reviewed_at.is_(None),
            ),
        )
    return OrderRegistrationCheckResult(
        checked=checked,
        provider_calls=calls,
        verified=verified,
        refused=refused,
        payments_stored=stored,
        unavailable=unavailable,
        waiting_for_person=int(waiting or 0),
        rate_limited=rate_limited,
    )


# --- A person ---------------------------------------------------------------------------------


async def list_order_registrations(
    session: AsyncSession, *, needs_person_only: bool = True, limit: int = 50
) -> tuple[OrderRegistration, ...]:
    query = select(OrderRegistration)
    if needs_person_only:
        query = query.where(
            OrderRegistration.review_reason.is_not(None),
            OrderRegistration.reviewed_at.is_(None),
        ).order_by(OrderRegistration.review_opened_at, OrderRegistration.id)
    else:
        query = query.order_by(OrderRegistration.registered_at.desc(), OrderRegistration.id)
    return tuple(await session.scalars(query.limit(limit)))


async def decide_order_registration(
    session: AsyncSession,
    *,
    registration_id: UUID,
    decision: RegistrationDecision,
    operator_id: str,
    reason: str,
    decided_at: datetime,
) -> OrderRegistration:
    """Record what a person decided about a report. No decision can say that anything was paid."""
    _require_aware(decided_at)
    operator_id, reason = operator_id.strip(), reason.strip()
    if not operator_id or not reason:
        raise ValueError("A decision needs a name and a reason")
    registration = await _lock_registration(session, registration_id)
    if registration is None:
        raise LookupError("There is no such report")
    if not registration_needs_person(registration):
        raise RegistrationConflictError("This report does not wait for a person")
    was = registration.review_reason
    if decision is RegistrationDecision.SAME_PURCHASE:
        if was != ReviewReason.PURCHASE_AMOUNT_DIFFERS.value:
            raise RegistrationConflictError(
                "Only an order with another amount can be accepted as the same purchase"
            )
        registration.other_amount_accepted = True
    if decision is RegistrationDecision.DISMISS:
        registration.reviewed_at = decided_at
        registration.reviewed_by = operator_id
        if (
            was != ReviewReason.REPORTED_DIFFERENTLY.value
            and registration.status == OrderRegistrationStatus.PENDING.value
        ):
            registration.status = OrderRegistrationStatus.REFUSED.value
            registration.next_check_at = None
            _release(registration)
        elif registration_is_open(registration) and registration.next_check_at is None:
            # Something else about this order was never settled. It must not wait unseen.
            registration.next_check_at = decided_at
    else:
        _check_from_the_start(registration, now=decided_at)
    await _record(
        session,
        registration,
        "decided",
        at=decided_at,
        actor=RecoveryAuditActor.OPERATOR,
        data={
            "decision": decision.value,
            "about": was,
            "operator_id": operator_id,
            "reason": reason,
        },
        cases=await _lock_cases(session, registration),
    )
    return registration
