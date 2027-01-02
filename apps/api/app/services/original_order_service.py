"""Letting a customer finish a purchase on the order the shop already made (contracts, 36).

Which order may be used, and making one address for it. Nothing here asks Razorpay: that happens
at every opening of the address. Making an address stores the action, the address and the message
to the shop together, so a crash leaves all of them or none.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.db.models.order_registration import OrderRegistration, OrderRegistrationStatus
from app.db.models.original_order import MerchantDelivery, ResumeSession
from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import Purchase, PurchaseStatus
from app.db.models.recovery import (
    RecoveryAction,
    RecoveryActionStatus,
    RecoveryApprovalStatus,
    RecoveryAuditActor,
    RecoveryCase,
)
from app.domain.recovery import ContactHoursPolicy, RecoveryActionType, RecoveryCaseStatus
from app.domain.recovery.original_order import address_token, address_token_hash
from app.domain.recovery.shop_messages import PurchaseResult, RecoveryIntent, stored_message
from app.services.order_registration_facts import load_registered_orders
from app.services.recovery_action_executor import (
    RecoveryActionExecutionDisposition,
    RecoveryActionExecutionResult,
    RecoveryActionNotDueError,
    RecoveryActionNotExecutableError,
    RecoveryActionNotFoundError,
    recheck_locked_action,
)
from app.services.recovery_approval_service import (
    DEFAULT_APPROVAL_THRESHOLD_MINOR,
    RecoveryApprovalInvalidation,
    cancel_rest_of_plan,
    invalidate_recovery_approval,
    lock_action_approval,
)
from app.services.recovery_audit_store import (
    RecoveryAuditAppendRequest,
    append_recovery_audit_event,
)
from app.services.recovery_hints import hint_now

SessionFactory = async_sessionmaker[AsyncSession]


def _minutes(values: Sequence[int]) -> tuple[timedelta, ...]:
    return tuple(timedelta(minutes=value) for value in values)


@dataclass(frozen=True, slots=True)
class OriginalOrderLimits:
    """Start values for Test Mode, not measured (DEC-218). They come from the settings."""

    # One address may make us ask Razorpay this often, and not faster than this.
    reads_per_address: int = 30
    read_pause: timedelta = timedelta(seconds=3)
    # A payment that was reported or authorised, and that Razorpay does not confirm for this
    # long, goes to a person.
    confirmation_wait: timedelta = timedelta(minutes=60)
    # The pause after each try without a confirmation of the shop. After the last one a person
    # takes over. The message about an address has no use after its end, so it repeats sooner.
    intent_pauses: tuple[timedelta, ...] = _minutes((1, 3, 5, 10, 15))
    result_pauses: tuple[timedelta, ...] = _minutes((1, 5, 15, 60, 240, 720))


def original_order_limits(settings: Settings) -> OriginalOrderLimits:
    """Also while the switch is off: addresses from before are still looked after."""
    return OriginalOrderLimits(
        reads_per_address=settings.original_order_reads_per_address,
        read_pause=timedelta(seconds=settings.original_order_read_pause_seconds),
        confirmation_wait=timedelta(minutes=settings.original_order_confirmation_wait_minutes),
        intent_pauses=_minutes(settings.original_order_intent_pauses_minutes),
        result_pauses=_minutes(settings.original_order_result_pauses_minutes),
    )


@dataclass(frozen=True, slots=True)
class OriginalOrderRules:
    """The one shop that may use it, from settings that were checked at the start."""

    account_id: str
    shop_name: str
    shop_url: str
    page_url: str
    lifetime: timedelta
    # False: where the original order cannot be used, a person takes over instead of a link.
    link_fallback: bool
    address_key: str = field(repr=False)
    shop_secret: str = field(repr=False)
    limits: OriginalOrderLimits = OriginalOrderLimits()
    # With less time left nobody is written to about an address (DEC-279).
    minimum_left: timedelta = timedelta(minutes=15)
    # Whether our page may add one fixed sentence that fits a known cause.
    hints: bool = False
    # Whether that sentence follows the newest failure instead of the one the address was made for.
    newest_hint: bool = False

    def pay_url(self, session_id: UUID) -> str:
        return f"{self.page_url.rstrip('/')}/r/{address_token(self.address_key, session_id)}"

    def link_allowed_for(self, account_id: str | None) -> bool:
        return self.link_fallback or account_id != self.account_id


def original_order_rules(settings: Settings) -> OriginalOrderRules | None:
    """None while the switch is off. ``Settings`` refuses to start with a missing part."""
    if not settings.original_order_recovery_enabled:
        return None
    account, key = settings.original_order_shop_account_id, settings.original_order_address_key
    if (
        account is None
        or key is None
        or settings.original_order_shop_name is None
        or settings.original_order_shop_url is None
        or settings.original_order_page_url is None
    ):
        raise ValueError("Recovery on the original order is not fully configured")
    return OriginalOrderRules(
        account_id=account,
        shop_name=settings.original_order_shop_name,
        shop_url=settings.original_order_shop_url,
        page_url=settings.original_order_page_url,
        lifetime=timedelta(minutes=settings.original_order_address_minutes),
        link_fallback=settings.original_order_link_fallback_enabled,
        address_key=key.get_secret_value(),
        shop_secret=settings.merchant_message_keys[account].get_secret_value(),
        limits=original_order_limits(settings),
        minimum_left=timedelta(minutes=settings.original_order_minimum_minutes_left),
        hints=settings.original_order_hints_enabled,
        newest_hint=settings.original_order_newest_hint_enabled,
    )


async def _payable_order(
    session: AsyncSession,
    *,
    recovery_case: RecoveryCase,
    attempt: PaymentAttempt,
    purchase: Purchase | None,
    rules: OriginalOrderRules | None,
) -> OrderRegistration | None:
    if (
        rules is None
        or purchase is None
        or attempt.account_id != rules.account_id
        or attempt.provider_order_id is None
        or purchase.status != PurchaseStatus.UNPAID.value
        or purchase.joined_into_id is not None
        or recovery_case.active_payment_link_id is not None
    ):
        return None
    reported = await load_registered_orders(session, purchase_id=purchase.id)
    if attempt.provider_order_id not in {order.provider_order_id for order in reported}:
        # Only the shop can say that an order is its own.
        return None
    # The shop gave its customer this one last. An older one must not be paid beside it.
    newest = await session.get_one(OrderRegistration, reported[-1].registration_id)
    if (
        newest.status != OrderRegistrationStatus.VERIFIED.value
        or newest.payments_checked_at is None
        or reported[-1].open
        or newest.account_id != rules.account_id
        or newest.amount_minor != recovery_case.amount_minor
        or newest.currency != recovery_case.currency
    ):
        return None
    return newest


async def payable_original_order(
    session: AsyncSession,
    *,
    recovery_case: RecoveryCase,
    attempt: PaymentAttempt,
    purchase: Purchase | None,
    rules: OriginalOrderRules | None,
) -> str | None:
    """The order an address may be made for, or None. It says nothing about Razorpay's answer."""
    order = await _payable_order(
        session, recovery_case=recovery_case, attempt=attempt, purchase=purchase, rules=rules
    )
    return order.provider_order_id if order is not None else None


async def next_message_number(session: AsyncSession, purchase_id: UUID) -> int:
    """The caller holds the purchase, so no other worker takes the same number."""
    last = await session.scalar(
        select(func.max(MerchantDelivery.sequence)).where(
            MerchantDelivery.purchase_id == purchase_id
        )
    )
    return (last or 0) + 1


def waiting_message(
    message: RecoveryIntent | PurchaseResult,
    *,
    key: str,
    account_id: str,
    purchase_id: UUID,
    resume_session_id: UUID | None,
) -> MerchantDelivery:
    content, sha256 = stored_message(message)
    return MerchantDelivery(
        id=message.event_id,
        idempotency_key=key,
        kind=message.type,
        account_id=account_id,
        purchase_id=purchase_id,
        resume_session_id=resume_session_id,
        sequence=message.sequence,
        message=content,
        body_sha256=sha256,
        created_at=message.created_at,
        next_attempt_at=message.created_at,
    )


async def discover_due_original_order_actions(
    session: AsyncSession, *, reference_time: datetime, batch_size: int
) -> Sequence[UUID]:
    rows = await session.scalars(
        select(RecoveryAction.id)
        .where(
            RecoveryAction.action_type == RecoveryActionType.RESUME_ORIGINAL_ORDER.value,
            or_(
                RecoveryAction.status == RecoveryActionStatus.ALLOWED.value,
                and_(
                    RecoveryAction.status == RecoveryActionStatus.SCHEDULED.value,
                    RecoveryAction.execute_after <= reference_time,
                ),
            ),
        )
        .order_by(RecoveryAction.created_at, RecoveryAction.id)
        .limit(batch_size)
    )
    return rows.all()


async def make_pay_address(
    session: AsyncSession,
    *,
    action_id: UUID,
    rules: OriginalOrderRules | None,
    made_at: datetime,
    maximum_attempts: int,
    contact_hours: ContactHoursPolicy | None,
    approval_threshold_minor: int = DEFAULT_APPROVAL_THRESHOLD_MINOR,
) -> RecoveryActionExecutionResult:
    """Check everything again and store the address with its message. One transaction."""
    approval = await lock_action_approval(session, action_id=action_id)
    action = await session.get(RecoveryAction, action_id, with_for_update=True)
    if action is None:
        raise RecoveryActionNotFoundError(f"Recovery action {action_id} does not exist")
    if action.action_type != RecoveryActionType.RESUME_ORIGINAL_ORDER.value:
        raise RecoveryActionNotExecutableError(f"Recovery action {action_id} has another kind")
    if action.status == RecoveryActionStatus.SUCCEEDED.value:
        return RecoveryActionExecutionResult(
            action_id=action.id,
            recovery_case_id=action.recovery_case_id,
            disposition=RecoveryActionExecutionDisposition.ALREADY_SUCCEEDED,
        )
    if action.status not in {
        RecoveryActionStatus.ALLOWED.value,
        RecoveryActionStatus.SCHEDULED.value,
    }:
        raise RecoveryActionNotExecutableError(
            f"Recovery action {action_id} cannot execute from {action.status}"
        )
    if action.execute_after is not None and action.execute_after > made_at:
        raise RecoveryActionNotDueError(f"Recovery action {action_id} is not due")

    lifetime = rules.lifetime if rules is not None else timedelta(0)
    locked = await recheck_locked_action(
        session,
        approval=approval,
        action=action,
        executed_at=made_at,
        maximum_attempts=maximum_attempts,
        approval_threshold_minor=approval_threshold_minor,
        window_check={
            "code": "pay_address_expiry_window",
            "label": "End of the address",
            "actual_value": f"{int(lifetime.total_seconds() // 60)} minutes",
            "rule": "An address on the original order is usable for the configured time only",
            "result": "passed",
        },
    )
    if isinstance(locked, RecoveryActionExecutionResult):
        return locked
    recovery_case, attempt, purchase = (
        locked.recovery_case,
        locked.payment_attempt,
        locked.purchase,
    )

    order = await _payable_order(
        session, recovery_case=recovery_case, attempt=attempt, purchase=purchase, rules=rules
    )
    if order is None or rules is None:
        # Planned a moment ago, no longer possible. The next plan takes what fits now.
        change: dict[str, object] = {"fact": "original_order", "before": "payable", "after": None}
        if approval is not None and approval.status == RecoveryApprovalStatus.APPROVED.value:
            await invalidate_recovery_approval(
                session,
                approval=approval,
                action=action,
                recovery_case=recovery_case,
                reason=RecoveryApprovalInvalidation.FACTS_CHANGED,
                changes=[change],
                invalidated_at=made_at,
            )
        else:
            action.status = RecoveryActionStatus.CANCELLED.value
            action.completed_at = made_at
            action.last_error = "original_order_not_payable"
            recovery_case.status = RecoveryCaseStatus.WAITING.value
            recovery_case.next_action_at = made_at
            recovery_case.version += 1
            await cancel_rest_of_plan(
                session, action=action, recovery_case=recovery_case, at=made_at
            )
        return RecoveryActionExecutionResult(
            action_id=action.id,
            recovery_case_id=recovery_case.id,
            disposition=RecoveryActionExecutionDisposition.POSTPONED,
        )

    # The shop writes to its customer as soon as it gets the message, so it goes out in the day.
    hours = contact_hours.of(rules.account_id) if contact_hours is not None else None
    if hours is not None and not hours.is_open(made_at):
        action.status = RecoveryActionStatus.SCHEDULED.value
        action.execute_after = hours.next_open(made_at)
        recovery_case.next_action_at = action.execute_after
        return RecoveryActionExecutionResult(
            action_id=action.id,
            recovery_case_id=recovery_case.id,
            disposition=RecoveryActionExecutionDisposition.POSTPONED,
        )

    said = await hint_now(session, purchase_id=purchase.id, as_of=made_at, enabled=rules.hints)
    session_id = uuid4()
    address = ResumeSession(
        id=session_id,
        token_sha256=address_token_hash(address_token(rules.address_key, session_id)),
        purchase_id=purchase.id,
        recovery_case_id=recovery_case.id,
        recovery_action_id=action.id,
        provider=order.provider,
        account_id=rules.account_id,
        provider_order_id=order.provider_order_id,
        amount_minor=order.amount_minor,
        currency=order.currency,
        created_at=made_at,
        expires_at=made_at + rules.lifetime,
        hint=said.hint.value if said is not None else None,
        hint_diagnosis_id=said.diagnosis_id if said is not None else None,
    )
    session.add(address)
    await session.flush()
    intent = RecoveryIntent(
        event_id=uuid4(),
        sequence=await next_message_number(session, purchase.id),
        created_at=made_at,
        purchase_number=order.merchant_reference,
        order_id=order.provider_order_id,
        amount_minor=order.amount_minor,
        currency=order.currency,
        pay_url=rules.pay_url(session_id),
        pay_until=address.expires_at,
    )
    session.add(
        waiting_message(
            intent,
            key=f"intent:{session_id}",
            account_id=rules.account_id,
            purchase_id=purchase.id,
            resume_session_id=session_id,
        )
    )
    action.status = RecoveryActionStatus.SUCCEEDED.value
    action.execution_attempt_count += 1
    action.started_at = made_at
    action.completed_at = made_at
    action.last_error = None
    recovery_case.recovery_attempt_count += 1
    # Nothing is due until the address is paid or over. Its end gives the case its next step.
    recovery_case.status = RecoveryCaseStatus.WAITING.value
    recovery_case.next_action_at = None
    recovery_case.version += 1
    await append_recovery_audit_event(
        session,
        recovery_case_id=recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type="action.pay_address.made",
            actor_type=RecoveryAuditActor.WORKER,
            recovery_action_id=action.id,
            agent_run_id=action.agent_run_id,
            # Never the address itself: whoever has it can open it.
            event_data={
                "resume_session_id": str(session_id),
                "provider_order_id": order.provider_order_id,
                "amount_minor": order.amount_minor,
                "currency": order.currency,
                "expires_at": address.expires_at.isoformat(),
                **(
                    {"hint": said.hint.value, "diagnosis_id": str(said.diagnosis_id)}
                    if said is not None
                    else {}
                ),
                **locked.person,
            },
            occurred_at=made_at,
        ),
    )
    return RecoveryActionExecutionResult(
        action_id=action.id,
        recovery_case_id=recovery_case.id,
        disposition=RecoveryActionExecutionDisposition.SUCCEEDED,
    )
