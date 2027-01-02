"""One purchase, many payment attempts: the double-charge scenarios end to end.

Every test drives the real services against PostgreSQL. Razorpay is a small
in-memory stand-in, so nothing here is evidence about Razorpay's own behaviour.
"""

import asyncio
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.db.models.contact_permission import ContactPermission
from app.db.models.intelligence import (
    DecisionLook,
    ExperimentAssignment,
    FailureDiagnosis,
    FailureHypothesis,
    PurchaseOutcome,
    ShadowJob,
    StrategyChoice,
)
from app.db.models.order_registration import OrderRegistration
from app.db.models.original_order import (
    MerchantDelivery,
    RecoveryCredit,
    ResumeSession,
    ResumeSessionHint,
)
from app.db.models.payment import PaymentAttempt, PaymentStateTransition
from app.db.models.payment_lab import PaymentLabRun
from app.db.models.payment_truth import MissingPaymentCheck
from app.db.models.purchase import Purchase
from app.db.models.recovery import (
    RecoveryAction,
    RecoveryActionStatus,
    RecoveryAgentRun,
    RecoveryApproval,
    RecoveryAuditEvent,
    RecoveryCase,
)
from app.db.models.recovery_decision import RecoveryDecisionRecord
from app.db.models.recovery_outcome import RecoveryOutcome, RecoveryOutcomeObservation
from app.db.models.recovery_stop import RecoveryStop
from app.db.models.webhook import WebhookEvent
from app.domain.recovery import RecoveryChannel
from app.integrations.razorpay.orders import (
    RazorpayOrder,
    RazorpayOrderPayment,
    RazorpayOrderProvider,
)
from app.integrations.razorpay.payment_customers import RazorpayPaymentCustomerProvider
from app.integrations.razorpay.payment_link_notifications import (
    RazorpayPaymentLinkNotificationProvider,
)
from app.integrations.razorpay.payment_links import (
    RazorpayPaymentLink,
    RazorpayPaymentLinkProvider,
    RazorpayPaymentLinkProviderError,
    RazorpayPaymentLinkRequest,
)
from app.services.contact_permission_service import ContactKey, record_shop_permission
from app.services.failed_payment_recovery_batch import run_failed_payment_recovery_batch
from app.services.payment_lab_provider_verification import _verify_one
from app.services.payment_truth_reconciliation import _reconcile_one
from app.services.payment_truth_service import _invalidate_stale_recovery_plan
from app.services.payment_webhook_processor import (
    PaymentWebhookDisposition,
    process_canonical_payment_webhook,
)
from app.services.pre_contact_check import PreContactProviders
from app.services.recovery_action_batch import run_recovery_action_batch
from app.services.recovery_action_executor import (
    RecoveryActionExecutionDisposition,
    RecoveryActionNotExecutableError,
    RecoveryActionProviderFailure,
    execute_recovery_payment_link_action,
    prepare_recovery_payment_link_action,
)
from app.services.recovery_case_service import (
    RecoveryCaseCreationDisposition,
    RecoveryCaseCreationResult,
    RecoveryCaseIneligibilityReason,
    create_or_get_recovery_case,
)
from app.services.recovery_compensation_batch import discover_compensatable_recovery_case_ids
from app.services.recovery_compensation_service import (
    RecoveryCompensationDisposition,
    RecoveryCompensationNotRequiredError,
    compensate_late_authorized_recovery,
)
from app.services.recovery_message_batch import run_recovery_message_batch
from app.services.recovery_outcome_reconciler import reconcile_recovery_payment_link_outcome
from app.services.recovery_plan_service import (
    PersistedRecoveryPlan,
    plan_and_persist_recovery_case,
)
from app.services.recovery_stop_service import activate_recovery_stop, release_recovery_stop

START = datetime(2026, 8, 26, 15, 0, tzinfo=UTC)
AMOUNT = 349_900
KEY = ContactKey(b"a contact key that only tests use")
SessionFactory = async_sessionmaker[AsyncSession]


def at(minutes: float) -> datetime:
    return START + timedelta(minutes=minutes)


@dataclass
class FakePaymentLinks:
    """In-memory Payment Links with the reference uniqueness Razorpay documents."""

    links: dict[str, dict[str, Any]] = field(default_factory=dict)
    calls: list[str] = field(default_factory=list)
    lose_next_create_answer: bool = False
    lose_next_create_request: bool = False
    search_is_blind: bool = False
    search_fails: bool = False

    def _view(self, link: dict[str, Any]) -> RazorpayPaymentLink:
        return RazorpayPaymentLink.model_validate(link)

    async def create_payment_link(self, request: RazorpayPaymentLinkRequest) -> RazorpayPaymentLink:
        self.calls.append("create")
        if any(link["reference_id"] == request.reference_id for link in self.links.values()):
            raise RazorpayPaymentLinkProviderError(
                "reference already used",
                retryable=False,
                status_code=400,
                reference_already_used=True,
            )
        if self.lose_next_create_request:
            self.lose_next_create_request = False
            raise RazorpayPaymentLinkProviderError("timed out", retryable=True)
        link_id = f"plink_{uuid4().hex}"
        self.links[link_id] = {
            "id": link_id,
            "short_url": "https://rzp.io/i/purchase-test",
            "status": "created",
            "amount": request.amount_minor,
            "amount_paid": 0,
            "currency": request.currency,
            "reference_id": request.reference_id,
            "payments": None,
            "expire_by": int(request.expire_by.timestamp()) if request.expire_by else None,
        }
        if self.lose_next_create_answer:
            self.lose_next_create_answer = False
            raise RazorpayPaymentLinkProviderError("timed out", retryable=True)
        return self._view(self.links[link_id])

    async def find_payment_link_by_reference(self, reference_id: str) -> RazorpayPaymentLink | None:
        self.calls.append("find")
        if self.search_fails:
            raise RazorpayPaymentLinkProviderError("unavailable", retryable=True, status_code=503)
        if self.search_is_blind:
            return None
        for link in self.links.values():
            if link["reference_id"] == reference_id:
                return self._view(link)
        return None

    async def fetch_payment_link(self, payment_link_id: str) -> RazorpayPaymentLink:
        self.calls.append("fetch")
        return self._view(self.links[payment_link_id])

    async def cancel_payment_link(self, payment_link_id: str) -> RazorpayPaymentLink:
        self.calls.append("cancel")
        self.links[payment_link_id]["status"] = "cancelled"
        return self._view(self.links[payment_link_id])

    def pay(self, payment_id: str) -> None:
        (link,) = self.links.values()
        link |= {
            "status": "paid",
            "amount_paid": link["amount"],
            "payments": [{"payment_id": payment_id, "status": "captured"}],
        }

    @property
    def provider(self) -> RazorpayPaymentLinkProvider:
        return cast(RazorpayPaymentLinkProvider, self)


@dataclass
class FakeOrders:
    payments: tuple[RazorpayOrderPayment, ...]
    notes: dict[str, object] = field(default_factory=dict)
    receipt: str = "receipt-1"
    order_reads: int = 0

    async def fetch_order(self, order_id: str) -> RazorpayOrder:
        self.order_reads += 1
        return RazorpayOrder.model_validate(
            {
                "id": order_id,
                "amount": AMOUNT,
                "amount_paid": 0,
                "amount_due": AMOUNT,
                "currency": "INR",
                "receipt": self.receipt,
                "status": "attempted",
                "attempts": 1,
                "created_at": int(START.timestamp()),
                "notes": self.notes,
            }
        )

    async def fetch_order_payments(self, order_id: str) -> tuple[RazorpayOrderPayment, ...]:
        return self.payments


@dataclass
class Shop:
    """One merchant order and everything that happens to it."""

    sessions: SessionFactory
    account_id: str
    order_id: str
    links: FakePaymentLinks = field(default_factory=FakePaymentLinks)

    def payment_id(self, name: str) -> str:
        return f"pay_{name}_{self.order_id[-20:]}"

    async def webhook(
        self,
        name: str,
        status: str,
        minute: float,
        *,
        order_id: str | None = None,
        extra: dict[str, object] | None = None,
    ) -> PaymentWebhookDisposition:
        event_at = at(minute)
        entity: dict[str, object] = {
            "id": self.payment_id(name),
            "entity": "payment",
            "amount": AMOUNT,
            "currency": "INR",
            "status": status,
            "order_id": order_id or self.order_id,
            "method": "upi",
            "created_at": int(event_at.timestamp()),
        }
        if status == "failed":
            entity |= {"error_code": "BAD_REQUEST_ERROR", "error_reason": "incorrect_pin"}
        entity |= extra or {}
        event = WebhookEvent(
            id=uuid4(),
            provider="razorpay",
            provider_event_id=f"evt_{uuid4().hex}",
            event_type=f"payment.{status}",
            account_id=self.account_id,
            provider_created_at=event_at,
            payload={
                "entity": "event",
                "account_id": self.account_id,
                "event": f"payment.{status}",
                "contains": ["payment"],
                "payload": {"payment": {"entity": entity}},
                "created_at": int(event_at.timestamp()),
            },
            payload_sha256=uuid4().hex * 2,
            processing_status="received",
            delivery_count=1,
            first_received_at=event_at,
            last_received_at=event_at,
        )
        async with self.sessions.begin() as session:
            session.add(event)
        async with self.sessions.begin() as session:
            result = await process_canonical_payment_webhook(
                session, event.id, processed_at=event_at
            )
        return result.disposition

    async def attempt(self, name: str) -> PaymentAttempt:
        async with self.sessions() as session:
            return (
                await session.execute(
                    select(PaymentAttempt).where(
                        PaymentAttempt.provider_payment_id == self.payment_id(name)
                    )
                )
            ).scalar_one()

    async def purchase(self) -> Purchase:
        async with self.sessions() as session:
            return (
                await session.execute(
                    select(Purchase).where(Purchase.provider_reference == self.order_id)
                )
            ).scalar_one()

    async def allow_contact(
        self, minute: float = 0, channel: RecoveryChannel = RecoveryChannel.SMS
    ) -> None:
        """The shop wrote in its Razorpay order that this customer agreed."""
        purchase = await self.purchase()
        async with self.sessions.begin() as session:
            await record_shop_permission(
                session,
                order_purchase_id=purchase.id,
                account_id=self.account_id,
                order_id=self.order_id,
                channels=(channel,),
                recorded_at=at(minute),
            )

    async def open_case(self, name: str, minute: float) -> RecoveryCaseCreationResult:
        attempt = await self.attempt(name)
        async with self.sessions.begin() as session:
            return await create_or_get_recovery_case(
                session,
                payment_attempt_id=attempt.id,
                opened_at=at(minute),
                customer_contact_allowed=False,
            )

    async def failed_case(self) -> UUID:
        await self.webhook("a", "failed", 0)
        result = await self.open_case("a", 1)
        assert result.recovery_case is not None
        return result.recovery_case.id

    async def replan(
        self, case_id: UUID, minute: float = 2, *, approval_threshold_minor: int = 1_000_000
    ) -> PersistedRecoveryPlan:
        async with self.sessions.begin() as session:
            return await plan_and_persist_recovery_case(
                session,
                recovery_case_id=case_id,
                available_channels=(),
                alternate_payment_methods=(),
                planned_at=at(minute),
                approval_threshold_minor=approval_threshold_minor,
            )

    async def plan(
        self, case_id: UUID, minute: float = 2, *, approval_threshold_minor: int = 1_000_000
    ) -> UUID:
        persisted = await self.replan(
            case_id, minute, approval_threshold_minor=approval_threshold_minor
        )
        (action,) = [
            action for action in persisted.actions if action.action_type == "create_payment_link"
        ]
        return action.id

    async def send_link(self, action_id: UUID, minute: float = 3) -> object:
        return await execute_recovery_payment_link_action(
            self.sessions,
            action_id=action_id,
            provider=self.links.provider,
            executed_at=at(minute),
        )

    async def case_with_link(self) -> tuple[UUID, UUID]:
        case_id = await self.failed_case()
        action_id = await self.plan(case_id)
        await self.send_link(action_id)
        return case_id, action_id

    async def guard(self, case_id: UUID, minute: float) -> RecoveryCompensationDisposition:
        result = await compensate_late_authorized_recovery(
            self.sessions,
            recovery_case_id=case_id,
            provider=self.links.provider,
            compensated_at=at(minute),
        )
        return result.disposition

    async def guard_finds(self, case_id: UUID, minute: float) -> bool:
        async with self.sessions() as session:
            return case_id in await discover_compensatable_recovery_case_ids(
                session, reference_time=at(minute), batch_size=100
            )

    async def reconcile(self, case_id: UUID, action_id: UUID, minute: float) -> str:
        result = await reconcile_recovery_payment_link_outcome(
            self.sessions,
            recovery_case_id=case_id,
            recovery_action_id=action_id,
            provider=self.links.provider,
            reconciled_at=at(minute),
        )
        return result.outcome_status.value

    async def case(self, case_id: UUID) -> RecoveryCase:
        async with self.sessions() as session:
            return await session.get_one(RecoveryCase, case_id)

    async def action(self, action_id: UUID) -> RecoveryAction:
        async with self.sessions() as session:
            return await session.get_one(RecoveryAction, action_id)

    async def add_lab_run(self) -> UUID:
        run_id = uuid4()
        async with self.sessions.begin() as session:
            session.add(
                PaymentLabRun(
                    id=run_id,
                    client_request_id=uuid4(),
                    mode="guided",
                    provenance="razorpay_test",
                    status="checkout_ready",
                    amount_minor=AMOUNT,
                    currency="INR",
                    payment_method="upi",
                    receipt=f"rr_{run_id.hex[:24]}",
                    provider_order_id=self.order_id,
                    provider_order_status="created",
                    provider_created_at=START,
                    checkout_expires_at=at(9),
                    created_at=START,
                    updated_at=START,
                    version=1,
                )
            )
        return run_id

    async def cleanup(self) -> None:
        async with self.sessions.begin() as session:
            # Provider-API evidence carries no account, so match on this shop's IDs.
            mine = PaymentAttempt.provider_payment_id.like(f"pay_%_{self.order_id[-20:]}")
            attempts = select(PaymentAttempt.id).where(mine)
            cases = select(RecoveryCase.id).where(RecoveryCase.payment_attempt_id.in_(attempts))
            purchases = or_(
                Purchase.provider_reference.like(f"order_%{self.order_id[-20:]}"),
                Purchase.account_id == self.account_id,
                Purchase.provider_reference.contains(self.order_id[-20:]),
            )
            outcomes = select(RecoveryOutcome.id).where(RecoveryOutcome.recovery_case_id.in_(cases))
            sessions = select(ResumeSession.id).where(ResumeSession.recovery_case_id.in_(cases))
            ours = select(Purchase.id).where(purchases)
            for statement in (
                delete(ShadowJob).where(
                    or_(
                        ShadowJob.subject_id.in_(attempts),
                        ShadowJob.subject_id.in_(
                            select(RecoveryDecisionRecord.id).where(
                                RecoveryDecisionRecord.recovery_case_id.in_(cases)
                            )
                        ),
                    )
                ),
                delete(StrategyChoice).where(
                    StrategyChoice.purchase_id.in_(select(Purchase.id).where(purchases))
                ),
                delete(PurchaseOutcome).where(PurchaseOutcome.purchase_id.in_(ours)),
                delete(ExperimentAssignment).where(ExperimentAssignment.purchase_id.in_(ours)),
                delete(FailureHypothesis).where(
                    FailureHypothesis.diagnosis_id.in_(
                        select(FailureDiagnosis.id).where(FailureDiagnosis.purchase_id.in_(ours))
                    )
                ),
                delete(ResumeSessionHint).where(ResumeSessionHint.resume_session_id.in_(sessions)),
                delete(FailureDiagnosis).where(FailureDiagnosis.purchase_id.in_(ours)),
                delete(DecisionLook).where(DecisionLook.recovery_case_id.in_(cases)),
                delete(MissingPaymentCheck).where(MissingPaymentCheck.purchase_id.in_(ours)),
                delete(MerchantDelivery).where(
                    or_(
                        MerchantDelivery.account_id == self.account_id,
                        MerchantDelivery.resume_session_id.in_(sessions),
                    )
                ),
                delete(RecoveryCredit).where(RecoveryCredit.recovery_case_id.in_(cases)),
                delete(ResumeSession).where(ResumeSession.recovery_case_id.in_(cases)),
                delete(ContactPermission).where(ContactPermission.account_id == self.account_id),
                delete(PaymentLabRun).where(PaymentLabRun.provider_order_id == self.order_id),
                delete(RecoveryOutcomeObservation).where(
                    RecoveryOutcomeObservation.recovery_outcome_id.in_(outcomes)
                ),
                delete(RecoveryOutcome).where(RecoveryOutcome.recovery_case_id.in_(cases)),
                delete(RecoveryAuditEvent).where(RecoveryAuditEvent.recovery_case_id.in_(cases)),
                delete(RecoveryApproval).where(RecoveryApproval.recovery_case_id.in_(cases)),
                delete(RecoveryAction).where(RecoveryAction.recovery_case_id.in_(cases)),
                delete(RecoveryAgentRun).where(RecoveryAgentRun.recovery_case_id.in_(cases)),
                delete(RecoveryCase).where(RecoveryCase.payment_attempt_id.in_(attempts)),
                delete(PaymentStateTransition).where(
                    PaymentStateTransition.payment_attempt_id.in_(attempts)
                ),
                delete(PaymentAttempt).where(mine),
                delete(WebhookEvent).where(
                    or_(
                        WebhookEvent.account_id == self.account_id,
                        WebhookEvent.provider_event_id.contains(self.order_id[-20:]),
                    )
                ),
                delete(RecoveryStop).where(
                    or_(
                        RecoveryStop.account_id == self.account_id,
                        RecoveryStop.reason.contains(self.account_id),
                    )
                ),
                delete(OrderRegistration).where(OrderRegistration.account_id == self.account_id),
                update(Purchase).where(purchases).values(joined_into_id=None, joined_at=None),
                delete(Purchase).where(purchases),
            ):
                await session.execute(statement.execution_options(synchronize_session=False))


@pytest_asyncio.fixture
async def shop() -> AsyncIterator[Shop]:
    settings = get_settings()
    if settings.database_url is None or not settings.database_url.get_secret_value():
        pytest.skip("Database URL is not configured")
    engine = create_async_engine(settings.database_url.get_secret_value())
    suffix = uuid4().hex
    shop = Shop(
        sessions=async_sessionmaker(engine, expire_on_commit=False),
        account_id=f"acc_purchase_{suffix}",
        order_id=f"order_{suffix}",
    )
    try:
        yield shop
    finally:
        await shop.cleanup()
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("payment_lab", [True, False])
@pytest.mark.parametrize("success_state", ["authorized", "captured"])
async def test_success_on_another_attempt_withdraws_the_recovery_link(
    shop: Shop, payment_lab: bool, success_state: str
) -> None:
    run_id = await shop.add_lab_run() if payment_lab else None
    case_id, action_id = await shop.case_with_link()

    assert await shop.webhook("b", success_state, 4) is PaymentWebhookDisposition.PROJECTED

    purchase = await shop.purchase()
    assert purchase.status == "paid"
    assert purchase.paid_provider_payment_id == shop.payment_id("b")
    assert (await shop.attempt("b")).purchase_id == purchase.id
    assert (await shop.attempt("a")).current_state == "failed"

    assert await shop.guard_finds(case_id, 4)
    assert await shop.guard(case_id, 5) is RecoveryCompensationDisposition.CANCELLED

    (link,) = shop.links.links.values()
    assert link["status"] == "cancelled"
    case = await shop.case(case_id)
    assert (case.status, case.active_payment_link_id) == ("cancelled", None)
    assert not await shop.guard_finds(case_id, 60)
    assert await shop.reconcile(case_id, action_id, 6) == "duplicate_collection_prevented"
    assert (await shop.purchase()).possible_double_payment_at is None

    if run_id is not None:
        async with shop.sessions() as session:
            run = await session.get_one(PaymentLabRun, run_id)
        assert run.status == "completed"
        assert run.payment_attempt_id == (await shop.attempt("a")).id


@pytest.mark.asyncio
async def test_scheduled_follow_up_does_not_delay_the_first_withdrawal(shop: Shop) -> None:
    case_id, _ = await shop.case_with_link()
    async with shop.sessions.begin() as session:
        case = await session.get_one(RecoveryCase, case_id)
        case.status = "waiting"
        case.next_action_at = at(600)
    await shop.webhook("b", "captured", 4)

    assert await shop.guard_finds(case_id, 4)


@pytest.mark.asyncio
async def test_no_link_is_sent_when_another_attempt_already_succeeded(shop: Shop) -> None:
    case_id = await shop.failed_case()
    action_id = await shop.plan(case_id)
    await shop.webhook("b", "captured", 2.5)

    result = await shop.send_link(action_id)

    assert result.disposition is RecoveryActionExecutionDisposition.POLICY_STOPPED  # type: ignore[attr-defined]
    assert shop.links.calls == []
    action = await shop.action(action_id)
    assert "purchase_already_paid" in action.policy_guardrails
    assert (await shop.case(case_id)).status == "cancelled"


@pytest.mark.asyncio
async def test_payment_while_waiting_for_approval_closes_the_request(shop: Shop) -> None:
    case_id = await shop.failed_case()
    action_id = await shop.plan(case_id, approval_threshold_minor=1)
    assert (await shop.action(action_id)).status == "approval_required"
    await shop.webhook("b", "captured", 2.5)

    assert await shop.guard_finds(case_id, 3)
    assert await shop.guard(case_id, 3) is RecoveryCompensationDisposition.CANCELLED

    assert (await shop.action(action_id)).status == "cancelled"
    async with shop.sessions() as session:
        approval = (
            await session.execute(
                select(RecoveryApproval).where(RecoveryApproval.recovery_case_id == case_id)
            )
        ).scalar_one()
    assert approval.status == "invalidated"
    assert approval.invalidation_reason == "purchase_paid"
    assert shop.links.calls == []


@pytest.mark.asyncio
async def test_second_failure_joins_the_existing_case(shop: Shop) -> None:
    case_id, _ = await shop.case_with_link()
    await shop.webhook("b", "failed", 4)

    result = await shop.open_case("b", 5)

    assert result.disposition is RecoveryCaseCreationDisposition.EXISTING
    assert result.recovery_case is not None
    assert result.recovery_case.id == case_id
    assert len(shop.links.links) == 1


@pytest.mark.asyncio
async def test_concurrent_failures_open_one_case(shop: Shop) -> None:
    names = [f"n{index}" for index in range(6)]
    for index, name in enumerate(names):
        await shop.webhook(name, "failed", index / 10)

    results = await asyncio.gather(*(shop.open_case(name, 1) for name in names))

    assert len({result.recovery_case.id for result in results if result.recovery_case}) == 1
    assert [r.disposition for r in results].count(RecoveryCaseCreationDisposition.CREATED) == 1


@pytest.mark.asyncio
async def test_failure_arriving_after_success_opens_no_case(shop: Shop) -> None:
    await shop.webhook("b", "captured", 1)
    await shop.webhook("a", "failed", 0)

    result = await shop.open_case("a", 2)

    assert result.disposition is RecoveryCaseCreationDisposition.INELIGIBLE
    assert RecoveryCaseIneligibilityReason.PURCHASE_ALREADY_PAID in result.ineligibility_reasons


@pytest.mark.asyncio
@pytest.mark.parametrize("link_uses_original_order", [True, False])
async def test_payment_on_the_recovery_link_counts_as_recovery(
    shop: Shop, link_uses_original_order: bool
) -> None:
    """Correct whether or not Razorpay reuses the original Order for a link."""
    case_id, action_id = await shop.case_with_link()
    order_id = shop.order_id if link_uses_original_order else f"order_link_{shop.order_id[-20:]}"
    await shop.webhook("link", "captured", 4, order_id=order_id)
    shop.links.pay(shop.payment_id("link"))

    if link_uses_original_order:
        assert await shop.guard(case_id, 5) is RecoveryCompensationDisposition.RECOVERY_PAYMENT
    assert not await shop.guard_finds(case_id, 5)

    assert await shop.reconcile(case_id, action_id, 6) == "recovered"
    assert (await shop.case(case_id)).status == "recovered"
    purchase = await shop.purchase()
    assert (purchase.status, purchase.paid_source) == ("paid", "recovery_link")
    assert purchase.possible_double_payment_at is None
    assert "cancel" not in shop.links.calls


@pytest.mark.asyncio
@pytest.mark.parametrize("reconciler_first", [True, False])
async def test_paying_twice_is_sent_to_a_person_and_never_counted_as_recovery(
    shop: Shop, reconciler_first: bool
) -> None:
    case_id, action_id = await shop.case_with_link()
    await shop.webhook("b", "captured", 4)
    shop.links.pay(shop.payment_id("link"))

    if reconciler_first:
        assert await shop.reconcile(case_id, action_id, 5) == "unresolved"
    assert await shop.guard(case_id, 6) is RecoveryCompensationDisposition.ESCALATED
    assert await shop.reconcile(case_id, action_id, 7) == "unresolved"

    case = await shop.case(case_id)
    assert case.status == "escalated"
    assert case.close_reason == "possible_duplicate_payment_requires_review"
    purchase = await shop.purchase()
    assert purchase.possible_double_payment_at is not None
    assert purchase.possible_double_payment_id == shop.payment_id("link")
    assert not await shop.guard_finds(case_id, 60)


@pytest.mark.asyncio
async def test_original_payment_after_recovery_is_flagged_as_possible_double_payment(
    shop: Shop,
) -> None:
    case_id, action_id = await shop.case_with_link()
    shop.links.pay(shop.payment_id("link"))
    assert await shop.reconcile(case_id, action_id, 4) == "recovered"

    await shop.webhook("b", "captured", 5)

    purchase = await shop.purchase()
    assert purchase.possible_double_payment_id == shop.payment_id("b")
    assert (await shop.case(case_id)).status == "recovered"


@pytest.mark.asyncio
async def test_link_whose_answer_was_lost_is_found_and_withdrawn(shop: Shop) -> None:
    case_id = await shop.failed_case()
    action_id = await shop.plan(case_id)
    shop.links.lose_next_create_answer = True
    with pytest.raises(RecoveryActionProviderFailure):
        await shop.send_link(action_id)
    await shop.webhook("b", "captured", 4)

    # The normal retry must not close the action while a link may be payable.
    with pytest.raises(RecoveryActionNotExecutableError):
        await shop.send_link(action_id, 30)
    assert await shop.guard(case_id, 31) is RecoveryCompensationDisposition.CANCELLED

    (link,) = shop.links.links.values()
    assert link["status"] == "cancelled"
    assert (await shop.action(action_id)).provider_action_id == link["id"]


@pytest.mark.asyncio
async def test_guard_waits_for_a_link_request_still_in_flight(shop: Shop) -> None:
    case_id = await shop.failed_case()
    action_id = await shop.plan(case_id)
    async with shop.sessions.begin() as session:
        await prepare_recovery_payment_link_action(session, action_id=action_id, executed_at=at(3))
    await shop.webhook("b", "captured", 3.5)

    assert await shop.guard(case_id, 4) is RecoveryCompensationDisposition.DEFERRED
    assert (await shop.action(action_id)).status == RecoveryActionStatus.EXECUTING.value
    assert not await shop.guard_finds(case_id, 4.1)

    # The worker crashed before calling Razorpay, so there is no link to withdraw.
    assert await shop.guard_finds(case_id, 60)
    # Empty searches are not proof, so the case closes only once a link must have expired.
    assert await shop.guard(case_id, 60) is RecoveryCompensationDisposition.DEFERRED
    assert not await shop.guard_finds(case_id, 61)
    assert await shop.guard(case_id, 63) is RecoveryCompensationDisposition.DEFERRED
    assert await shop.guard(case_id, 75) is RecoveryCompensationDisposition.DEFERRED
    assert await shop.guard(case_id, 3 + 24 * 60) is RecoveryCompensationDisposition.CANCELLED
    assert shop.links.calls == ["find"] * 4
    assert (await shop.case(case_id)).status == "cancelled"


@pytest.mark.asyncio
async def test_guard_leaves_an_unpaid_purchase_alone(shop: Shop) -> None:
    case_id, _ = await shop.case_with_link()
    await shop.webhook("b", "failed", 4)

    assert not await shop.guard_finds(case_id, 60)
    with pytest.raises(RecoveryCompensationNotRequiredError):
        await shop.guard(case_id, 60)


def order_payments(shop: Shop, states: Sequence[tuple[str, str, float]]) -> RazorpayOrderProvider:
    payments = tuple(
        RazorpayOrderPayment.model_validate(
            {
                "id": shop.payment_id(name),
                "amount": AMOUNT,
                "currency": "INR",
                "status": status,
                "order_id": shop.order_id,
                "method": "upi",
                "created_at": int(at(minute).timestamp()),
            }
        )
        for name, status, minute in states
    )
    return cast(RazorpayOrderProvider, FakeOrders(payments))


@pytest.mark.asyncio
async def test_provider_check_finds_a_success_whose_webhook_was_lost(shop: Shop) -> None:
    case_id, _ = await shop.case_with_link()
    attempt = await shop.attempt("a")
    provider = order_payments(shop, [("a", "failed", 0), ("b", "captured", 4)])

    for _ in range(2):
        async with shop.sessions() as session:
            await _reconcile_one(
                session,
                attempt_id=attempt.id,
                provider=provider,
                reference_time=at(10),
            )

    assert (await shop.purchase()).paid_provider_payment_id == shop.payment_id("b")
    assert await shop.guard(case_id, 11) is RecoveryCompensationDisposition.CANCELLED


@pytest.mark.asyncio
async def test_lab_check_records_every_payment_on_the_order(shop: Shop) -> None:
    run_id = await shop.add_lab_run()
    provider = order_payments(shop, [("a", "captured", 1), ("b", "failed", 2)])

    async with shop.sessions() as session:
        await _verify_one(
            session, payment_lab_run_id=run_id, provider=provider, reference_time=at(3)
        )

    async with shop.sessions() as session:
        count = await session.scalar(
            select(func.count())
            .select_from(PaymentAttempt)
            .where(PaymentAttempt.provider_order_id == shop.order_id)
        )
        run = await session.get_one(PaymentLabRun, run_id)
    assert count == 2
    assert run.status == "completed"
    assert (await shop.purchase()).status == "paid"


@pytest.mark.asyncio
async def test_rejected_provider_evidence_is_rebuilt_once(shop: Shop) -> None:
    """Earlier versions stored API evidence without its entity type and rejected it."""
    run_id = await shop.add_lab_run()
    provider = order_payments(shop, [("a", "captured", 1)])
    async with shop.sessions.begin() as session:
        session.add(
            WebhookEvent(
                id=uuid4(),
                provider="razorpay",
                provider_event_id=f"provider-api:{shop.payment_id('a')}:captured",
                event_type="payment.captured",
                payload={"entity": "event"},
                payload_sha256="0" * 64,
                processing_status="failed",
                delivery_count=1,
                first_received_at=at(2),
                last_received_at=at(2),
                processed_at=at(2),
            )
        )

    outcomes = []
    for minute in (3, 4):
        async with shop.sessions() as session:
            outcomes.append(
                await _verify_one(
                    session,
                    payment_lab_run_id=run_id,
                    provider=provider,
                    reference_time=at(minute),
                )
            )

    assert outcomes == ["projected", "skipped"]
    assert (await shop.purchase()).status == "paid"


async def mark_orders_checked(shop: Shop) -> None:
    """As if Razorpay had been asked which shop purchase each order is for."""
    async with shop.sessions.begin() as session:
        await session.execute(
            update(Purchase)
            .where(Purchase.provider_reference.contains(shop.order_id[-20:]))
            .values(merchant_reference_checked_at=START)
        )


async def run_intake(
    shop: Shop,
    minute: float,
    *,
    orders_checked: bool = True,
) -> tuple[UUID, ...]:
    if orders_checked:
        await mark_orders_checked(shop)
    result = await run_failed_payment_recovery_batch(
        shop.sessions,
        reference_time=at(minute),
        batch_size=100,
        contact_key=KEY,
    )
    assert result.failed_ids == ()
    assert set(result.opened_case_ids) <= {
        *result.planned_case_ids,
        *result.waiting_for_permission_ids,
    }
    async with shop.sessions() as session:
        mine = await session.execute(
            select(RecoveryCase.id)
            .join(Purchase, Purchase.id == RecoveryCase.purchase_id)
            .where(Purchase.provider_reference.contains(shop.order_id[-20:]))
        )
        return tuple(mine.scalars())


@pytest.mark.asyncio
async def test_any_failed_payment_gets_one_planned_case(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0)
    await shop.webhook("b", "failed", 0.2)
    await shop.allow_contact()

    assert await run_intake(shop, 0.5) == ()  # still settling
    (case_id,) = await run_intake(shop, 2)
    assert await run_intake(shop, 3) == (case_id,)

    case = await shop.case(case_id)
    assert case.status == "ready"
    assert case.customer_contact_allowed is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "extra",
    [
        {"notes": {"recovery_action_id": "00000000-0000-0000-0000-000000000001"}},
        {"description": "ReclaimRail recovery for payment pay_x"},
    ],
)
async def test_failed_payment_on_our_own_link_opens_no_second_case(
    shop: Shop, extra: dict[str, object]
) -> None:
    await shop.webhook("link", "failed", 0, extra=extra)

    assert await run_intake(shop, 2) == ()


@pytest.mark.asyncio
@pytest.mark.parametrize("allowed", [True, False])
async def test_a_message_is_planned_only_with_recorded_permission(
    shop: Shop, allowed: bool
) -> None:
    await shop.webhook("a", "failed", 0)
    if allowed:
        await shop.allow_contact()
    (case_id,) = await run_intake(shop, 2)
    assert (await shop.case(case_id)).customer_contact_allowed is allowed
    async with shop.sessions() as session:
        planned = await session.scalars(
            select(RecoveryAction.action_type).where(RecoveryAction.recovery_case_id == case_id)
        )
        kinds = set(planned)
    assert ("send_recovery_message" in kinds) is allowed
    # A link nobody may send would only cost an approval.
    assert ("create_payment_link" in kinds) is allowed


@pytest.mark.asyncio
@pytest.mark.parametrize("cancelled", ["while the link is unclear", "after the link exists"])
async def test_a_link_is_still_sent_after_new_evidence_cancelled_the_message(
    shop: Shop, cancelled: str
) -> None:
    """Found by the simulator: the link existed and the customer never heard of it."""

    async def messages(status: str) -> int:
        async with shop.sessions() as session:
            return (
                await session.scalar(
                    select(func.count())
                    .select_from(RecoveryAction)
                    .where(
                        RecoveryAction.recovery_case_id == case_id,
                        RecoveryAction.action_type == "send_recovery_message",
                        RecoveryAction.status == status,
                    )
                )
                or 0
            )

    async def links_worker(minute: float) -> None:
        await run_recovery_action_batch(
            shop.sessions, provider=shop.links.provider, reference_time=at(minute)
        )

    async def new_evidence(minute: float) -> None:
        async with shop.sessions.begin() as session:
            await _invalidate_stale_recovery_plan(
                session,
                payment_attempt_id=(await shop.attempt("a")).id,
                new_truth_version=2,
                resolved_at=at(minute),
            )

    unclear = cancelled == "while the link is unclear"
    await shop.webhook("a", "failed", 0)
    await shop.allow_contact()
    shop.links.lose_next_create_answer = unclear
    (case_id,) = await run_intake(shop, 2)
    await links_worker(2)
    if unclear:
        await new_evidence(2.2)
        await links_worker(3)  # The search finds the link.
    else:
        await new_evidence(3)
    assert (await shop.case(case_id)).active_payment_link_id is not None
    assert await messages("allowed") == 0

    # The database stamps real time; the story plays in the past.
    async with shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryCase).where(RecoveryCase.id == case_id).values(updated_at=at(3))
        )
    await run_intake(shop, 5)
    assert await messages("allowed") == 1
    await run_intake(shop, 10)
    assert await messages("allowed") == 1
    assert len(shop.links.links) == 1


@pytest.mark.asyncio
async def test_a_message_refused_for_a_while_is_planned_again_later(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0)
    await shop.allow_contact()
    (case_id,) = await run_intake(shop, 2)
    await run_recovery_action_batch(
        shop.sessions, provider=shop.links.provider, reference_time=at(2)
    )

    async def message_statuses() -> list[str]:
        async with shop.sessions() as session:
            found = await session.scalars(
                select(RecoveryAction.status).where(
                    RecoveryAction.recovery_case_id == case_id,
                    RecoveryAction.action_type == "send_recovery_message",
                )
            )
            return sorted(found)

    async with shop.sessions.begin() as session:
        stop = await activate_recovery_stop(
            session,
            account_id=shop.account_id,
            reason="Test",
            activated_by="operator",
            activated_at=at(3),
        )
    await run_recovery_message_batch(
        shop.sessions,
        customer_provider=cast(RazorpayPaymentCustomerProvider, None),
        notification_provider=cast(RazorpayPaymentLinkNotificationProvider, None),
        payment_providers=cast(PreContactProviders, None),
        reference_time=at(3),
        batch_size=100,
        contact_key=KEY,
    )
    assert await message_statuses() == ["blocked"]
    async with shop.sessions.begin() as session:
        await release_recovery_stop(
            session, stop_id=stop.id, reason="Test", released_by="operator", released_at=at(4)
        )
        await session.execute(
            update(RecoveryCase).where(RecoveryCase.id == case_id).values(updated_at=at(4))
        )
    await run_intake(shop, 30)
    assert await message_statuses() == ["allowed", "blocked"]


@pytest.mark.asyncio
async def test_paid_and_payment_lab_failures_are_left_out_of_general_intake(shop: Shop) -> None:
    await shop.add_lab_run()
    await shop.webhook("a", "failed", 0)
    assert await run_intake(shop, 2) == ()


@pytest.mark.asyncio
async def test_success_during_the_settling_time_opens_no_case(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0, extra={"notes": []})
    await shop.webhook("b", "captured", 0.5)
    assert await run_intake(shop, 2) == ()


@pytest.mark.asyncio
async def test_case_left_unplanned_by_a_crash_is_planned_later(shop: Shop) -> None:
    case_id = await shop.failed_case()
    async with shop.sessions.begin() as session:
        case = await session.get_one(RecoveryCase, case_id)
        case.updated_at = at(1)
    await shop.allow_contact()

    await run_intake(shop, 5)

    assert (await shop.case(case_id)).status == "ready"
