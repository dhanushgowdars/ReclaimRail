"""ReclaimRail inside the simulation: the real Stage 1 services on real PostgreSQL.

Nothing about recovery is decided here. This file delivers webhooks to the services,
runs the same batches the workers run, and plays the person who answers approvals. The
only simulated parts are the adapters to Razorpay and the outage notice.
"""

import json
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.db.models.incident import RevenueIncident
from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import Purchase
from app.db.models.recovery import RecoveryAction, RecoveryApproval, RecoveryCase
from app.domain.payments import FailurePolicy
from app.domain.recovery import DEFAULT_REMINDER_POLICY
from app.integrations.razorpay.orders import (
    RazorpayOrder,
    RazorpayOrderPayment,
    RazorpayOrderProvider,
)
from app.integrations.razorpay.payment_customers import (
    RazorpayPaymentCustomer,
    RazorpayPaymentCustomerProvider,
)
from app.integrations.razorpay.payment_link_notifications import (
    RazorpayPaymentLinkNotificationError,
    RazorpayPaymentLinkNotificationMedium,
    RazorpayPaymentLinkNotificationProvider,
    RazorpayPaymentLinkNotificationResult,
)
from app.integrations.razorpay.payment_links import (
    RazorpayPaymentLink,
    RazorpayPaymentLinkProvider,
    RazorpayPaymentLinkProviderError,
    RazorpayPaymentLinkRequest,
)
from app.integrations.razorpay.webhooks import RazorpayWebhookEnvelope
from app.services.contact_permission_service import ContactKey
from app.services.failed_payment_recovery_batch import (
    RECOVERY_LINK_DESCRIPTION_PREFIX,
    run_failed_payment_recovery_batch,
)
from app.services.payment_truth_reconciliation import reconcile_payment_truth_batch
from app.services.payment_webhook_processor import process_canonical_payment_webhook
from app.services.pre_contact_check import PreContactProviders
from app.services.recovery_action_batch import run_recovery_action_batch
from app.services.recovery_action_executor import (
    UnconfirmedLinkDecision,
    build_payment_link_reference_id,
    decide_unconfirmed_payment_link,
)
from app.services.recovery_approval_service import (
    RecoveryApprovalConflictError,
    RecoveryApprovalDecision,
    RecoveryApprovalStateError,
    decide_recovery_approval,
)
from app.services.recovery_compensation_batch import run_recovery_compensation_batch
from app.services.recovery_invariant_monitor import find_invariant_violations
from app.services.recovery_limits import FAILURE_POLICY_KEY
from app.services.recovery_message_batch import run_recovery_message_batch
from app.services.recovery_outcome_batch import run_recovery_outcome_batch
from app.services.recovery_reminder_service import (
    RecoveryReminderBatchResult,
    ReminderProviders,
    run_recovery_reminder_batch,
)
from app.services.webhook_ingestion import ingest_verified_webhook
from app.simulation.assumptions import DEFAULT_ASSUMPTIONS, Assumptions
from app.simulation.luck import Luck
from app.simulation.tools import (
    AnswerLostError,
    LinkView,
    ReferenceAlreadyUsedError,
    RequestRefusedError,
    ShopTools,
    Webhook,
)
from app.simulation.world import LATER_FROM, SIMULATION_START, moment

BATCH_SIZE = 100
# The product re-reads Razorpay every few seconds. Here it does so after every webhook and
# at least this often, which keeps a run short and can only make ReclaimRail slower to react.
POLL_MINUTES = 15.0
LATER_POLL_MINUTES = 60.0
# Adapter errors the batches report and handle by design.
EXPECTED_FAILURES = frozenset(
    {
        "RecoveryActionProviderFailure",
        "RecoveryCompensationProviderFailure",
        "RecoveryMessageProviderFailure",
        "RecoveryOutcomeReconciliationProviderFailure",
    }
)
# Made up. Only fingerprints made with it are stored, in a throwaway database.
CONTACT_KEY = ContactKey(b"simulation-only-contact-fingerprint-key")
INDIA_OFFSET_MINUTES = 330


@dataclass(slots=True)
class _Links:
    tools: ShopTools

    def _view(self, link: LinkView) -> RazorpayPaymentLink:
        paid = link.paid_by is not None
        return RazorpayPaymentLink.model_validate(
            {
                "id": link.link_id,
                "short_url": f"https://rzp.io/i/{link.link_id}",
                "status": link.status,
                "amount": link.amount_minor,
                "amount_paid": link.amount_minor if paid else 0,
                "currency": "INR",
                "expire_by": int(moment(link.expires_at).timestamp()),
                "reference_id": link.reference,
                "payments": (
                    [{"payment_id": link.paid_by, "status": "captured"}] if paid else None
                ),
            }
        )

    async def create_payment_link(self, request: RazorpayPaymentLinkRequest) -> RazorpayPaymentLink:
        assert request.expire_by is not None
        payment_id = request.description.removeprefix(RECOVERY_LINK_DESCRIPTION_PREFIX).strip()
        expires_at = (request.expire_by - SIMULATION_START).total_seconds() / 60
        try:
            return self._view(
                self.tools.create_link(
                    reference=request.reference_id,
                    payment_id=payment_id,
                    amount_minor=request.amount_minor,
                    expires_at=expires_at,
                    contact=request.customer_contact,
                    notes=request.notes,
                    description=request.description,
                )
            )
        except AnswerLostError as error:
            raise RazorpayPaymentLinkProviderError(str(error), retryable=True) from error
        except ReferenceAlreadyUsedError as error:
            raise RazorpayPaymentLinkProviderError(
                "reference already used",
                retryable=False,
                status_code=400,
                reference_already_used=True,
            ) from error

    async def find_payment_link_by_reference(self, reference_id: str) -> RazorpayPaymentLink | None:
        link = self.tools.find_link(reference_id)
        return self._view(link) if link else None

    async def fetch_payment_link(self, payment_link_id: str) -> RazorpayPaymentLink:
        return self._view(self.tools.fetch_link(payment_link_id))

    async def cancel_payment_link(self, payment_link_id: str) -> RazorpayPaymentLink:
        try:
            return self._view(self.tools.cancel_link(payment_link_id))
        except RequestRefusedError as error:
            raise RazorpayPaymentLinkProviderError(
                str(error), retryable=False, status_code=400
            ) from error


@dataclass(slots=True)
class _Customers:
    tools: ShopTools

    async def fetch_payment_customer(self, provider_payment_id: str) -> RazorpayPaymentCustomer:
        return RazorpayPaymentCustomer.model_validate(
            {"id": provider_payment_id, "contact": self.tools.contact_of(provider_payment_id)}
        )


@dataclass(slots=True)
class _Messages:
    tools: ShopTools

    async def send_notification(
        self, *, payment_link_id: str, medium: RazorpayPaymentLinkNotificationMedium
    ) -> RazorpayPaymentLinkNotificationResult:
        try:
            self.tools.send_message(payment_link_id)
        except RequestRefusedError as error:
            raise RazorpayPaymentLinkNotificationError(str(error), retryable=False) from error
        return RazorpayPaymentLinkNotificationResult(success=True)


@dataclass(slots=True)
class _Orders:
    tools: ShopTools
    who_refused: str | None = None

    async def fetch_order(self, order_id: str) -> RazorpayOrder:
        payments = self.tools.order_payments(order_id)
        paid = sum(payment.amount_minor for payment in payments if payment.paid)
        amount = payments[0].amount_minor
        number = payments[0].shop_number
        return RazorpayOrder.model_validate(
            {
                "id": order_id,
                "amount": amount,
                "amount_paid": paid,
                "amount_due": max(amount - paid, 0),
                "currency": "INR",
                "receipt": f"receipt-{order_id[-20:]}",
                "status": "paid" if paid else "attempted",
                "attempts": len(payments),
                "created_at": int(moment(payments[0].created_at).timestamp()),
                "notes": ({"purchase_id": number} if number else {})
                # The shop says in the order who agreed to be contacted.
                | (
                    {"recovery_contact": "sms"}
                    if self.tools.contact_allowed(payments[0].payment_id)
                    else {}
                ),
            }
        )

    async def fetch_order_payments(self, order_id: str) -> tuple[RazorpayOrderPayment, ...]:
        return tuple(
            RazorpayOrderPayment.model_validate(
                {
                    "id": payment.payment_id,
                    "amount": payment.amount_minor,
                    "currency": "INR",
                    "status": payment.status,
                    "order_id": payment.order_id,
                    "method": payment.method,
                    "created_at": int(moment(payment.created_at).timestamp()),
                    "error_code": payment.error_code if payment.status == "failed" else None,
                    "error_reason": payment.error_reason if payment.status == "failed" else None,
                    "error_source": (
                        self.who_refused
                        if payment.status == "failed" and payment.method == "card"
                        else None
                    ),
                    "amount_refunded": (
                        payment.amount_minor if payment.status == "refunded" else None
                    ),
                    "notes": {"purchase_id": payment.shop_number} if payment.shop_number else {},
                }
            )
            for payment in self.tools.order_payments(order_id)
        )


@dataclass(slots=True)
class ReclaimRail:
    """AI is off. Every setting not given here is the product's own default."""

    engine: AsyncEngine
    seed: str
    hold_hours: float = 24
    settle_minutes: float = 1
    reminder: bool = False
    assumptions: Assumptions = DEFAULT_ASSUMPTIONS
    # The product's rules after a failed payment, with ``hold_hours`` when none are given.
    # They go into this run's own database sessions and nowhere else.
    failure_policy: FailurePolicy | None = None
    # An assumption of one declared candidate: Razorpay names who refused every card payment.
    who_refused: str | None = None
    name: str = "reclaimrail"
    problems: list[str] = field(default_factory=list)
    _tools: ShopTools | None = None
    _asked_at: dict[UUID, float] = field(default_factory=dict)
    _seen: set[UUID] = field(default_factory=set)
    _payment_of: dict[UUID, str] = field(default_factory=dict)
    _incident: UUID | None = None
    _poll_at: float = 0
    _settings: Settings = field(
        default_factory=lambda: Settings(_env_file=None)  # type: ignore[call-arg]
    )

    @property
    def _sessions(self) -> async_sessionmaker[AsyncSession]:
        policy = self.failure_policy or FailurePolicy(hold=timedelta(hours=self.hold_hours))
        return async_sessionmaker(
            self.engine, expire_on_commit=False, info={FAILURE_POLICY_KEY: policy}
        )

    def _shop(self) -> ShopTools:
        assert self._tools is not None
        return self._tools

    async def start(self, tools: ShopTools) -> None:
        self._tools = tools

    async def finish(self) -> None:
        pass

    async def webhook(self, webhook: Webhook, now: float) -> None:
        self._poll_at = now
        payload = webhook.payload
        if (
            self.who_refused is not None
            and webhook.payment["status"] == "failed"
            and webhook.payment["method"] == "card"
        ):
            entity = {**webhook.payment, "error_source": self.who_refused}
            payload = {**payload, "payload": {"payment": {"entity": entity}}}
        body = json.dumps(payload).encode()
        async with self._sessions() as session:
            received = await ingest_verified_webhook(
                session,
                provider_event_id=webhook.event_id,
                signature="simulated",
                raw_body=body,
                envelope=RazorpayWebhookEnvelope.model_validate_json(body),
            )
        async with self._sessions.begin() as session:
            await process_canonical_payment_webhook(
                session, received.canonical_event_id, processed_at=moment(now)
            )

    async def tick(self, now: float) -> None:
        settings, tools, at = self._settings, self._shop(), moment(now)
        links = cast(RazorpayPaymentLinkProvider, _Links(tools))
        customers = cast(RazorpayPaymentCustomerProvider, _Customers(tools))
        orders = cast(RazorpayOrderProvider, _Orders(tools, self.who_refused))
        notifications = cast(RazorpayPaymentLinkNotificationProvider, _Messages(tools))
        lifetime = timedelta(hours=settings.recovery_payment_link_expiry_hours)
        await self._note_outage(now)

        polling = now >= self._poll_at
        if polling:
            self._poll_at = now + (POLL_MINUTES if now < LATER_FROM else LATER_POLL_MINUTES)
            await reconcile_payment_truth_batch(
                self._sessions,
                provider=orders,
                reference_time=at,
                batch_size=BATCH_SIZE,
            )
        intake = await run_failed_payment_recovery_batch(
            self._sessions,
            reference_time=at,
            batch_size=BATCH_SIZE,
            settle_delay=timedelta(minutes=self.settle_minutes),
            approval_threshold_minor=settings.recovery_approval_threshold_minor,
            approval_window=timedelta(seconds=settings.recovery_approval_ttl_seconds),
            contact_key=CONTACT_KEY,
        )
        self.problems += [f"{now:.0f}: could not recover {item}" for item in intake.failed_ids]
        await self._person_answers(now)
        actions = await run_recovery_action_batch(
            self._sessions,
            provider=links,
            customer_provider=customers,
            reference_time=at,
            batch_size=BATCH_SIZE,
            payment_link_lifetime=lifetime,
        )
        messages = await run_recovery_message_batch(
            self._sessions,
            customer_provider=customers,
            notification_provider=notifications,
            payment_providers=PreContactProviders(links=links, orders=orders),
            reference_time=at,
            batch_size=BATCH_SIZE,
            contact_key=CONTACT_KEY,
            reminder_policy=DEFAULT_REMINDER_POLICY if self.reminder else None,
        )
        reminders = RecoveryReminderBatchResult()
        if self.reminder:
            reminders = await run_recovery_reminder_batch(
                self._sessions,
                providers=ReminderProviders(
                    links=links,
                    orders=orders,
                    customers=customers,
                    notifications=notifications,
                ),
                reference_time=at,
                batch_size=BATCH_SIZE,
                contact_key=CONTACT_KEY,
            )
        self.problems += [f"{now:.0f}: reminder {item}" for item in reminders.failed_case_ids]
        guard = await run_recovery_compensation_batch(
            self._sessions,
            provider=links,
            reference_time=at,
            batch_size=BATCH_SIZE,
            payment_link_lifetime=lifetime,
        )
        failures = [
            *(item.error_type for item in actions.failures),
            *(item.error_type for item in messages.failures),
            *(item.error_type for item in guard.failures),
        ]
        if polling:
            outcomes = await run_recovery_outcome_batch(
                self._sessions, provider=links, reference_time=at, batch_size=BATCH_SIZE
            )
            failures += [item.error_type for item in outcomes.failures]
        self.problems += [
            f"{now:.0f}: {kind}" for kind in failures if kind not in EXPECTED_FAILURES
        ]
        if not polling:
            return
        async with self._sessions() as session:
            self.problems += [
                f"{now:.0f}: rule broken {violation}"
                for violation in await find_invariant_violations(session, checked_at=at)
            ]

    async def _note_outage(self, now: float) -> None:
        """The outage notice every approach can read becomes an incident here."""
        method, at = self._shop().method_in_outage(), moment(now)
        if (method is None) == (self._incident is None):
            return
        async with self._sessions.begin() as session:
            if method is None:
                incident = await session.get_one(RevenueIncident, self._incident)
                incident.status, incident.resolved_at = "resolved", at
                self._incident = None
                return
            incident = RevenueIncident(
                id=uuid4(),
                fingerprint=f"simulated-{self.seed}",
                scope="payment_method",
                dimension_value=method,
                currency="INR",
                status="open",
                severity="high",
                first_detected_at=at,
                last_detected_at=at,
                current_window_start=at - timedelta(minutes=15),
                current_window_end=at,
                total_attempts=0,
                failed_attempts=0,
                failure_rate=0,
                baseline_failure_rate=0,
                absolute_uplift=0,
                robust_z_score=0,
                confidence=0,
                total_amount_minor=0,
                revenue_at_risk_minor=0,
            )
            session.add(incident)
            self._incident = incident.id

    # ---- the person on duty --------------------------------------------------------

    def _person_is_ready(self, question: UUID, payment_id: str, kind: str, now: float) -> bool:
        """A person answers a while after the question appears, in working hours only."""
        asked = self._asked_at.setdefault(question, now)
        wait = Luck(f"{self.seed}/person").between(
            *self.assumptions.person_answers, payment_id, kind
        )
        opens, closes = self.assumptions.working_hours
        # Simulated time starts at midnight in India.
        return now >= asked + wait and opens * 60 <= now % 1440 < closes * 60

    async def _payment(self, session: AsyncSession, case_id: UUID) -> str:
        if case_id not in self._payment_of:
            self._payment_of[case_id] = (
                await session.scalars(
                    select(PaymentAttempt.provider_payment_id)
                    .join(RecoveryCase, RecoveryCase.payment_attempt_id == PaymentAttempt.id)
                    .where(RecoveryCase.id == case_id)
                )
            ).one()
        return self._payment_of[case_id]

    async def _person_answers(self, now: float) -> None:
        a, tools = self.assumptions, self._shop()
        async with self._sessions() as session:
            approvals = [
                (item.id, item.version, await self._payment(session, item.recovery_case_id))
                for item in await session.scalars(
                    select(RecoveryApproval).where(RecoveryApproval.status == "pending")
                )
            ]
            unclear = [
                (item.id, item.link_reference_action_id, item.recovery_case_id)
                for item in await session.scalars(
                    select(RecoveryAction)
                    .join(RecoveryCase, RecoveryCase.id == RecoveryAction.recovery_case_id)
                    .where(
                        RecoveryAction.status == "needs_check",
                        RecoveryAction.execute_after.is_(None),
                        RecoveryCase.status == "escalated",
                    )
                )
            ]
            unclear_payments = {case: await self._payment(session, case) for _, _, case in unclear}
            stuck = [
                (item.id, await self._payment(session, item.id))
                for item in await session.scalars(
                    select(RecoveryCase).where(
                        RecoveryCase.status == "escalated",
                        RecoveryCase.id.not_in(unclear_payments),
                    )
                )
            ]
            doubles = (
                await session.execute(
                    select(Purchase.id, PaymentAttempt.provider_payment_id)
                    .join(PaymentAttempt, PaymentAttempt.purchase_id == Purchase.id)
                    .where(Purchase.possible_double_payment_at.is_not(None))
                    .distinct(Purchase.id)
                    .order_by(Purchase.id, PaymentAttempt.provider_payment_id)
                )
            ).all()

        for approval_id, version, payment_id in approvals:
            if self._person_is_ready(approval_id, payment_id, "approval", now):
                await self._approve(approval_id, version, payment_id, now)
        for action_id, reused, case_id in unclear:
            payment_id = unclear_payments[case_id]
            if self._person_is_ready(action_id, payment_id, "unclear link", now):
                await self._check_link(action_id, reused or action_id, payment_id, now)
        double_payments = set()
        for purchase_id, payment_id in doubles:
            double_payments.add(payment_id)
            if purchase_id not in self._seen and self._person_is_ready(
                purchase_id, payment_id, "double payment", now
            ):
                self._seen.add(purchase_id)
                tools.person_works(payment_id, "double_payment", a.double_payment_minutes)
                tools.refund_double_payment(payment_id)
        for case_id, payment_id in stuck:
            if (
                case_id not in self._seen
                and payment_id not in double_payments
                and self._person_is_ready(case_id, payment_id, "stuck case", now)
            ):
                self._seen.add(case_id)
                tools.person_works(payment_id, "stuck_case", a.check_minutes)

    async def _approve(self, approval_id: UUID, version: int, payment_id: str, now: float) -> None:
        self._shop().person_works(payment_id, "approval", self.assumptions.approval_minutes)
        try:
            async with self._sessions.begin() as session:
                await decide_recovery_approval(
                    session,
                    approval_id=approval_id,
                    decision=RecoveryApprovalDecision.APPROVE,
                    reviewer_id="simulated-person",
                    reason="Simulated approval",
                    expected_version=version,
                    decided_at=moment(now),
                )
        except (RecoveryApprovalConflictError, RecoveryApprovalStateError):
            pass  # The facts changed while the person was deciding.

    async def _check_link(
        self, action_id: UUID, reference_action_id: UUID, payment_id: str, now: float
    ) -> None:
        tools = self._shop()
        found = tools.find_link(build_payment_link_reference_id(reference_action_id))
        tools.person_works(payment_id, "unclear_link", self.assumptions.check_minutes)
        async with self._sessions.begin() as session:
            await decide_unconfirmed_payment_link(
                session,
                action_id=action_id,
                decision=(
                    UnconfirmedLinkDecision.SEARCH_AGAIN
                    if found
                    else UnconfirmedLinkDecision.CONFIRM_NO_LINK
                ),
                operator_id="simulated-person",
                reason="Looked in the simulated dashboard",
                decided_at=moment(now),
            )

    def describe(self) -> dict[str, Any]:
        return {
            "hold_hours": self.hold_hours,
            "settle_minutes": self.settle_minutes,
            "approval_threshold_minor": self._settings.recovery_approval_threshold_minor,
            "approval_window_seconds": self._settings.recovery_approval_ttl_seconds,
            "link_lifetime_hours": self._settings.recovery_payment_link_expiry_hours,
            "reminder": self.reminder,
            "ai": "off",
        }
