"""A shop reports its orders, Razorpay is asked, and the existing recovery reacts.

Everything runs against PostgreSQL with the real services. Razorpay is a small in-memory
stand-in, so nothing here is evidence about how Razorpay behaves.
"""

import asyncio
import json
import time
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from sqlalchemy import func, select, text, update

from app.api.routes.customer_messages import message_signature
from app.core.config import Settings, get_settings
from app.db.models.order_registration import OrderRegistration, OrderRegistrationEvent
from app.db.models.payment import PaymentAttempt
from app.db.models.payment_truth import PaymentEvidenceRecord
from app.db.models.purchase import Purchase
from app.db.models.recovery import RecoveryAction, RecoveryCase
from app.db.models.webhook import WebhookEvent
from app.integrations.razorpay.orders import (
    RazorpayOrder,
    RazorpayOrderPayment,
    RazorpayOrderProvider,
    RazorpayOrderProviderError,
    RazorpayProviderFailureKind,
)
from app.main import app
from app.services import order_registration_facts
from app.services.order_registration_facts import load_registered_orders
from app.services.order_registration_service import (
    MAXIMUM_OTHER_CLAIMS,
    OrderRegistrationCheckResult,
    OrderToRegister,
    RegistrationConflictError,
    RegistrationDecision,
    RegistrationDisposition,
    RegistrationReceipt,
    check_registered_orders,
    decide_order_registration,
    register_order,
    registration_history_is_intact,
)
from app.services.payment_check_service import check_purchase_payments_now
from app.services.purchase_service import attach_recovery_link_order
from app.services.recovery_action_executor import (
    RecoveryActionExecutionDisposition,
    RecoveryActionNotExecutableError,
)
from app.services.recovery_approval_service import RecoveryApprovalDecisionDisposition
from app.services.recovery_audit_store import verify_persisted_recovery_audit_chain
from app.services.recovery_compensation_service import RecoveryCompensationDisposition
from app.services.recovery_purchase_view import load_recovery_purchase_view
from app.services.recovery_stop_service import activate_recovery_stop, release_recovery_stop
from app.webhook_main import app as webhook_app
from tests.test_purchase_recovery_integration import AMOUNT, Shop, at, run_intake, shop
from tests.test_recovery_reminder_integration import MORNING, Razorpay, razorpay
from tests.test_safe_core_integration import (
    approval_of,
    approve,
    events_of,
    outcome_of_sending,
    root_of,
    second_order,
    settle,
    waiting_for_approval,
)

__all__ = ["razorpay", "shop"]  # Shared fixtures.

SECRET = "a signing secret that only these tests use"
WEEK = 7 * 24 * 60


def number(shop: Shop) -> str:  # noqa: F811
    return f"P-{shop.order_id[-20:]}"


@dataclass
class Orders:
    """Razorpay's side of the shop's orders."""

    shop: Shop
    orders: dict[str, dict[str, Any]] = field(default_factory=dict)
    payments: dict[str, list[RazorpayOrderPayment]] = field(default_factory=dict)
    error: RazorpayOrderProviderError | None = None
    asked: list[str] = field(default_factory=list)
    before_payments: Any = None

    def create(self, order_id: str, **changes: Any) -> str:
        self.orders[order_id] = {
            "id": order_id,
            "amount": AMOUNT,
            "amount_paid": 0,
            "amount_due": AMOUNT,
            "currency": "INR",
            "receipt": f"receipt-{len(self.orders)}",
            "status": "created",
            "attempts": 0,
            "created_at": int(at(0).timestamp()),
            "notes": [],
        } | changes
        return order_id

    def pay(self, order_id: str, name: str, status: str, minute: float) -> None:
        payments = self.payments.setdefault(order_id, [])
        payment_id = self.shop.payment_id(name)
        self.payments[order_id] = [p for p in payments if p.payment_id != payment_id] + [
            RazorpayOrderPayment.model_validate(
                {
                    "id": payment_id,
                    "amount": AMOUNT,
                    "currency": "INR",
                    "status": status,
                    "order_id": order_id,
                    "method": "upi",
                    "created_at": int(at(minute).timestamp()),
                    "error_code": "BAD_REQUEST_ERROR" if status == "failed" else None,
                    "error_reason": "incorrect_pin" if status == "failed" else None,
                }
            )
        ]

    async def fetch_order(self, order_id: str) -> RazorpayOrder:
        self.asked.append(f"order {order_id}")
        if self.error is not None:
            raise self.error
        if order_id not in self.orders:
            raise RazorpayOrderProviderError(
                "no such order",
                retryable=False,
                status_code=400,
                kind=RazorpayProviderFailureKind.VALIDATION_REJECTED,
            )
        return RazorpayOrder.model_validate(self.orders[order_id])

    async def fetch_order_payments(self, order_id: str) -> tuple[RazorpayOrderPayment, ...]:
        self.asked.append(f"payments {order_id}")
        if self.error is not None:
            raise self.error
        if self.before_payments is not None:
            hook, self.before_payments = self.before_payments, None
            await hook()
        return tuple(self.payments.get(order_id, ()))

    async def check(
        self, minute: float, *, own_account: str | None = "ours", **options: Any
    ) -> OrderRegistrationCheckResult:
        async with self.shop.sessions() as session:
            mine = tuple(
                await session.scalars(
                    select(OrderRegistration.id).where(
                        OrderRegistration.account_id == self.shop.account_id
                    )
                )
            )
        return await check_registered_orders(
            self.shop.sessions,
            provider=cast(RazorpayOrderProvider, self),
            reference_time=at(minute),
            own_account_id=self.shop.account_id if own_account == "ours" else own_account,
            registration_ids=options.pop("registration_ids", mine),
            **options,
        )


@pytest.fixture
def orders(shop: Shop) -> Orders:  # noqa: F811
    return Orders(shop)


async def register(
    shop: Shop,  # noqa: F811
    order_id: str,
    minute: float,
    *,
    purchase: str | None = None,
    amount: int = AMOUNT,
    currency: str = "INR",
    account_id: str | None = None,
) -> RegistrationReceipt:
    async with shop.sessions.begin() as session:
        return await register_order(
            session,
            account_id=account_id or shop.account_id,
            order=OrderToRegister(
                order_id=order_id,
                purchase_number=purchase or number(shop),
                amount_minor=amount,
                currency=currency,
            ),
            received_at=at(minute),
        )


async def report(
    shop: Shop,  # noqa: F811
    order_id: str,
    account_id: str | None = None,
) -> OrderRegistration:
    async with shop.sessions() as session:
        return (
            await session.scalars(
                select(OrderRegistration).where(
                    OrderRegistration.provider_order_id == order_id,
                    OrderRegistration.account_id == (account_id or shop.account_id),
                )
            )
        ).one()


async def order_row(shop: Shop, order_id: str) -> Purchase:  # noqa: F811
    async with shop.sessions() as session:
        return (
            await session.scalars(select(Purchase).where(Purchase.provider_reference == order_id))
        ).one()


async def history(shop: Shop, order_id: str) -> list[str]:  # noqa: F811
    item = await report(shop, order_id)
    async with shop.sessions() as session:
        assert await registration_history_is_intact(session, item.id)
        return list(
            await session.scalars(
                select(OrderRegistrationEvent.event_type)
                .where(OrderRegistrationEvent.registration_id == item.id)
                .order_by(OrderRegistrationEvent.sequence_number)
            )
        )


async def decide(
    shop: Shop,  # noqa: F811
    order_id: str,
    decision: RegistrationDecision,
    minute: float,
) -> None:
    async with shop.sessions.begin() as session:
        await decide_order_registration(
            session,
            registration_id=(await report(shop, order_id)).id,
            decision=decision,
            operator_id="asha",
            reason="Asked the shop",
            decided_at=at(minute),
        )


async def first_order_registered(orders: Orders) -> str:
    """The usual start: order A is registered, checked, and its payment fails."""
    first = orders.create(orders.shop.order_id)
    await register(orders.shop, first, -5)
    await orders.check(-4)
    return first


async def stop_reasons(shop: Shop, case_id: UUID, minute: float) -> tuple[str, ...]:  # noqa: F811
    async with shop.sessions() as session:
        view = await load_recovery_purchase_view(
            session, recovery_case_id=case_id, viewed_at=at(minute)
        )
    return view.stop_reasons


# --- The point of it all: a payment on the second order is found and recovery stops. -----------


@pytest.mark.asyncio
async def test_a_paid_second_order_is_found_and_the_link_is_withdrawn(orders: Orders) -> None:
    """Razorpay never tells us about the second order. Only the shop does."""
    shop = orders.shop  # noqa: F811
    await first_order_registered(orders)
    case_id, action_id = await shop.case_with_link()

    second = orders.create(second_order(shop))
    orders.pay(second, "b", "captured", 6)
    await register(shop, second, 5)
    assert (await shop.purchase()).status == "unpaid", "a report is not a payment"
    assert not await shop.guard_finds(case_id, 5)

    result = await orders.check(7)

    assert (result.verified, result.payments_stored) == (1, 1)
    root = await root_of(shop, "b")
    assert (root.reference_type, root.status) == ("merchant", "paid")
    assert root.paid_provider_payment_id == shop.payment_id("b")
    assert (await shop.case(case_id)).purchase_id == root.id
    assert await shop.guard_finds(case_id, 8)
    assert await shop.guard(case_id, 8) is RecoveryCompensationDisposition.CANCELLED
    (link,) = shop.links.links.values()
    assert link["status"] == "cancelled"
    assert await shop.reconcile(case_id, action_id, 9) == "duplicate_collection_prevented"
    names = await events_of(shop, case_id)
    assert [name for name in names if name.startswith("purchase.order.")] == [
        "purchase.order.registered",
        "purchase.order.verified",
        "purchase.order.payments_checked",
    ]
    async with shop.sessions() as session:
        assert (
            await verify_persisted_recovery_audit_chain(session, recovery_case_id=case_id)
        ).valid


@pytest.mark.asyncio
async def test_without_the_report_the_same_payment_stays_invisible(orders: Orders) -> None:
    """The limit that stays: nobody told us about the second order, so nothing stops."""
    shop = orders.shop  # noqa: F811
    await first_order_registered(orders)
    case_id, _ = await shop.case_with_link()
    second = orders.create(second_order(shop))
    orders.pay(second, "b", "captured", 6)

    await orders.check(7)

    assert not await shop.guard_finds(case_id, 8)
    async with shop.sessions() as session:
        view = await load_recovery_purchase_view(session, recovery_case_id=case_id, viewed_at=at(8))
    assert view.order_visibility == "known_orders_only"
    assert [item.provider_order_id for item in view.registered_orders] == [shop.order_id]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["captured", "authorized", "refunded"])
async def test_a_link_that_was_only_planned_is_never_sent(orders: Orders, status: str) -> None:
    shop = orders.shop  # noqa: F811
    await first_order_registered(orders)
    action_id = await shop.plan(await shop.failed_case())
    second = orders.create(second_order(shop))
    orders.pay(second, "b", status, 2.5)
    await register(shop, second, 2.5)
    await orders.check(2.6)

    with suppress(RecoveryActionNotExecutableError):
        assert await outcome_of_sending(shop, action_id, 3) is (
            RecoveryActionExecutionDisposition.POLICY_STOPPED
        )
    assert shop.links.calls == []


@pytest.mark.asyncio
async def test_the_first_message_is_not_sent_after_a_paid_second_order(
    razorpay: Razorpay,  # noqa: F811
    orders: Orders,
) -> None:
    shop = razorpay.shop  # noqa: F811
    await first_order_registered(orders)
    await razorpay.link_is_ready()
    second = orders.create(second_order(shop))
    orders.pay(second, "b", "captured", 2.5)
    await register(shop, second, 2.5)

    await razorpay.messages(3)
    assert razorpay.sent == [], "the report alone already pauses the message"

    await orders.check(4)
    await razorpay.messages(60)
    assert razorpay.sent == []
    assert (await root_of(shop, "a")).status == "paid"


@pytest.mark.asyncio
async def test_the_fresh_check_asks_about_a_registered_order_without_a_payment_try(
    razorpay: Razorpay,  # noqa: F811
    orders: Orders,
) -> None:
    """The order was empty when we looked. It is paid just before the message, without a notice."""
    shop = razorpay.shop  # noqa: F811
    await first_order_registered(orders)
    await razorpay.link_is_ready()
    second = orders.create(second_order(shop))
    await register(shop, second, 2.5)
    await orders.check(2.6)
    orders.pay(second, "b", "captured", 40)
    original = razorpay.fetch_order_payments

    async def fetch(order_id: str) -> tuple[RazorpayOrderPayment, ...]:
        return (*await original(order_id), *orders.payments.get(order_id, ()))

    razorpay.fetch_order_payments = fetch  # type: ignore[method-assign]
    result = await razorpay.messages(45)

    assert second in razorpay.asked
    assert (razorpay.sent, result.postponed) == ([], 1)
    await orders.check(46)
    assert (await root_of(shop, "a")).status == "paid"


@pytest.mark.asyncio
async def test_the_message_still_goes_out_when_nobody_pays_on_the_new_order(
    razorpay: Razorpay,  # noqa: F811
    orders: Orders,
) -> None:
    """The pause is a delay. It must not swallow the message."""
    shop = razorpay.shop  # noqa: F811
    await first_order_registered(orders)
    case_id = await razorpay.link_is_ready()
    await register(shop, orders.create(second_order(shop)), 2.5)
    await razorpay.messages(3)
    await orders.check(3.5)
    assert razorpay.sent == []

    for minute in (4, 20, 34, 50):
        async with shop.sessions.begin() as session:
            # The database stamps real time; the story plays in the past.
            await session.execute(
                update(RecoveryCase)
                .where(RecoveryCase.id == case_id)
                .values(updated_at=at(minute - 3))
            )
        await run_intake(shop, minute)
        await razorpay.messages(minute + 0.5)
        assert len(razorpay.sent) == (1 if minute == 50 else 0)


@pytest.mark.asyncio
async def test_a_reminder_is_not_sent_after_a_paid_second_order(
    razorpay: Razorpay,  # noqa: F811
    orders: Orders,
) -> None:
    shop = razorpay.shop  # noqa: F811
    await first_order_registered(orders)
    case_id = await razorpay.first_message()
    second = orders.create(second_order(shop))
    orders.pay(second, "b", "captured", 600)
    await register(shop, second, 600)
    await orders.check(601)

    await razorpay.reminders(MORNING)

    assert len(razorpay.sent) == 1
    assert await shop.guard_finds(case_id, MORNING)


# --- A report is a claim, never a payment. ------------------------------------------------------


@pytest.mark.asyncio
async def test_a_report_and_a_paid_order_flag_never_mark_a_purchase_paid(orders: Orders) -> None:
    """Razorpay calls the order paid but lists no payment. That is not proof, and not "unpaid"."""
    shop = orders.shop  # noqa: F811
    await first_order_registered(orders)
    case_id = await shop.failed_case()
    second = orders.create(second_order(shop), status="paid", amount_paid=AMOUNT, amount_due=0)
    await register(shop, second, 2)
    await orders.check(3)

    item = await report(shop, second)
    assert (item.status, item.check_problem) == ("verified", "paid_without_payment")
    assert item.payments_checked_at is None
    assert (await root_of(shop, "a")).status == "unpaid"
    assert "order_registration_open" in await stop_reasons(shop, case_id, 4)
    async with shop.sessions() as session:
        assert not await session.scalar(
            select(func.count()).where(PaymentAttempt.provider_order_id == second)
        )

    orders.pay(second, "b", "captured", 3)
    await orders.check(6)
    assert (await root_of(shop, "a")).status == "paid"


@pytest.mark.asyncio
async def test_the_report_pauses_until_razorpay_was_asked_and_the_customer_had_time(
    orders: Orders,
) -> None:
    shop = orders.shop  # noqa: F811
    await first_order_registered(orders)
    case_id = await shop.failed_case()
    assert await stop_reasons(shop, case_id, 2) == ()

    second = orders.create(second_order(shop))
    await register(shop, second, 2)
    assert await stop_reasons(shop, case_id, 2.5) == ("order_registration_open",)
    planned = await shop.replan(case_id, 2.5)
    assert [action.action_type for action in planned.actions] == ["wait"]

    await orders.check(3)
    assert await stop_reasons(shop, case_id, 3.5) == ("new_order_started",)
    hold = get_settings().new_order_hold_minutes
    assert hold == 30
    assert await stop_reasons(shop, case_id, 2 + hold - 0.1) == ("new_order_started",)
    assert await stop_reasons(shop, case_id, 2 + hold) == ()


@pytest.mark.asyncio
async def test_a_failed_second_order_leaves_recovery_open(orders: Orders) -> None:
    """More caution must not mean that nobody is ever helped."""
    shop = orders.shop  # noqa: F811
    await first_order_registered(orders)
    case_id = await shop.failed_case()
    second = orders.create(second_order(shop))
    orders.pay(second, "b", "failed", 3)
    await register(shop, second, 2)
    await orders.check(4)

    assert await stop_reasons(shop, case_id, 5) == ()
    await shop.send_link(await shop.plan(case_id, 5), 6)
    assert len(shop.links.links) == 1
    assert (await report(shop, second)).next_check_at is None, "the normal checks took over"


# --- Before, after and at the same time as payment events. --------------------------------------


@pytest.mark.asyncio
async def test_registered_before_any_event_two_orders_are_one_purchase(orders: Orders) -> None:
    """Neither order carries a note. The signed report alone groups them."""
    shop = orders.shop  # noqa: F811
    first = await first_order_registered(orders)
    second = orders.create(second_order(shop))
    await register(shop, second, -3)
    await orders.check(-2)

    await shop.webhook("a", "failed", 0)
    await shop.webhook("b", "failed", 1, order_id=second)

    assert (await root_of(shop, "a")).id == (await root_of(shop, "b")).id
    one, two = await shop.open_case("a", 2), await shop.open_case("b", 2)
    assert one.recovery_case is not None and two.recovery_case is not None
    assert one.recovery_case.id == two.recovery_case.id
    assert await history(shop, first) == ["registered", "verified", "payments_checked"]


@pytest.mark.asyncio
async def test_registered_after_the_events_the_orders_are_joined(orders: Orders) -> None:
    """Both orders already have payments and one has a case. The join worker merges them."""
    shop = orders.shop  # noqa: F811
    case_id, _ = await shop.case_with_link()
    second = orders.create(second_order(shop))
    await shop.webhook("b", "captured", 4, order_id=second)
    assert not await shop.guard_finds(case_id, 4), "two separate purchases so far"

    orders.create(shop.order_id)
    await register(shop, shop.order_id, 5)
    await register(shop, second, 5)
    await orders.check(6)
    assert "purchase_join_pending" in await stop_reasons(shop, case_id, 6)
    await settle(shop, 7)

    assert (await root_of(shop, "a")).id == (await root_of(shop, "b")).id
    assert (await root_of(shop, "a")).status == "paid"
    assert await shop.guard_finds(case_id, 8)
    assert await shop.guard(case_id, 8) is RecoveryCompensationDisposition.CANCELLED


@pytest.mark.asyncio
@pytest.mark.parametrize("webhook_first", [True, False])
async def test_the_same_payment_from_razorpay_and_from_an_event_counts_once(
    orders: Orders, webhook_first: bool
) -> None:
    shop = orders.shop  # noqa: F811
    await first_order_registered(orders)
    await shop.failed_case()
    second = orders.create(second_order(shop))
    orders.pay(second, "b", "captured", 3)
    await register(shop, second, 3)
    if webhook_first:
        await shop.webhook("b", "captured", 3, order_id=second)
        await orders.check(4)
    else:
        await orders.check(4)
        await shop.webhook("b", "captured", 3, order_id=second)

    root = await root_of(shop, "b")
    assert (root.status, root.possible_double_payment_at) == ("paid", None)
    async with shop.sessions() as session:
        assert (
            await session.scalar(
                select(func.count()).where(
                    PaymentAttempt.provider_payment_id == shop.payment_id("b")
                )
            )
            == 1
        )


@pytest.mark.asyncio
async def test_an_event_that_arrives_while_razorpay_answers_is_not_lost(orders: Orders) -> None:
    shop = orders.shop  # noqa: F811
    await first_order_registered(orders)
    case_id, _ = await shop.case_with_link()
    second = orders.create(second_order(shop))
    await register(shop, second, 5)

    async def paid_meanwhile() -> None:
        await shop.webhook("b", "captured", 6, order_id=second)

    orders.before_payments = paid_meanwhile
    await orders.check(6)

    assert (await root_of(shop, "b")).status == "paid"
    assert await shop.guard_finds(case_id, 7)


@pytest.mark.asyncio
async def test_two_successful_orders_are_shown_as_a_possible_double_payment(
    orders: Orders,
) -> None:
    shop = orders.shop  # noqa: F811
    await first_order_registered(orders)
    await shop.webhook("a", "captured", 0)
    second = orders.create(second_order(shop))
    orders.pay(second, "b", "captured", 1)
    await register(shop, second, 1)
    await orders.check(2)

    root = await root_of(shop, "a")
    assert root.paid_provider_payment_id == shop.payment_id("a")
    assert root.possible_double_payment_id == shop.payment_id("b")


@pytest.mark.asyncio
async def test_a_stop_for_the_shop_reaches_a_payment_that_only_razorpay_told_us_about(
    orders: Orders,
) -> None:
    """Razorpay's order API names no account. The payment used to miss a stop for its shop."""
    shop = orders.shop  # noqa: F811
    first = orders.create(shop.order_id)
    orders.pay(first, "a", "failed", 0)
    await register(shop, first, 0)
    await orders.check(1)
    assert (await shop.attempt("a")).account_id == shop.account_id
    opened = await shop.open_case("a", 2)
    assert opened.recovery_case is not None
    action_id = await shop.plan(opened.recovery_case.id, 2)

    async with shop.sessions.begin() as session:
        stop = await activate_recovery_stop(
            session,
            account_id=shop.account_id,
            reason=f"test {shop.account_id}",
            activated_by="asha",
            activated_at=at(2.5),
        )
    try:
        assert await outcome_of_sending(shop, action_id, 3) is (
            RecoveryActionExecutionDisposition.POLICY_BLOCKED
        )
    finally:
        async with shop.sessions.begin() as session:
            await release_recovery_stop(
                session,
                stop_id=stop.id,
                reason="done",
                released_by="asha",
                released_at=at(4),
            )
    assert shop.links.calls == []


# --- Approvals given before the report. ---------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("approved_first", [False, True])
@pytest.mark.parametrize("checked", [False, True])
async def test_a_new_order_makes_an_older_approval_useless(
    orders: Orders, approved_first: bool, checked: bool
) -> None:
    shop = orders.shop  # noqa: F811
    await first_order_registered(orders)
    _, action_id = await waiting_for_approval(shop)
    if approved_first:
        assert await approve(shop, action_id, 2.2) is RecoveryApprovalDecisionDisposition.DECIDED
    second = orders.create(second_order(shop))
    await register(shop, second, 2.5)
    if checked:
        await orders.check(2.6)

    if approved_first:
        assert await outcome_of_sending(shop, action_id, 3) in {
            RecoveryActionExecutionDisposition.APPROVAL_INVALIDATED,
            RecoveryActionExecutionDisposition.POLICY_BLOCKED,
        }
    else:
        assert await approve(shop, action_id, 3) is (
            RecoveryApprovalDecisionDisposition.INVALIDATED
        )
    approval = await approval_of(shop, action_id)
    assert approval.status == "invalidated"
    if not approved_first:
        # Not only the pause: the order itself is something the person had not seen.
        change = {
            "fact": f"order.{second}.registration",
            "before": None,
            "after": "verified" if checked else "pending",
        }
        assert change in (approval.invalidation_changes or [])
    assert shop.links.calls == []


# --- What does not fit is kept, pauses recovery and goes to a person. ---------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("order", "said", "reason"),
    [
        ({"amount": AMOUNT - 100}, {}, "order_amount_differs"),
        ({"currency": "USD"}, {}, "order_amount_differs"),
        ({"notes": {"purchase_id": "another purchase"}}, {}, "purchase_number_differs"),
        ({"notes": {"recovery_action_id": str(uuid4())}}, {}, "belongs_to_another_purchase"),
        ({"amount": 100}, {"amount": 100}, "purchase_amount_differs"),
        ({"currency": "USD"}, {"currency": "usd"}, "purchase_currency_differs"),
        (None, {}, "order_not_found"),
    ],
)
async def test_a_report_that_does_not_fit_is_refused_and_pauses(
    orders: Orders, order: dict[str, Any] | None, said: dict[str, Any], reason: str
) -> None:
    shop = orders.shop  # noqa: F811
    await first_order_registered(orders)
    case_id = await shop.failed_case()
    second = second_order(shop)
    if order is not None:
        orders.create(second, **order)
        orders.pay(second, "b", "captured", 1)
    await register(shop, second, 1, **said)
    for minute in (2, 3, 5, 10):
        await orders.check(minute)

    item = await report(shop, second)
    assert (item.status, item.review_reason, item.purchase_id) == ("refused", reason, None)
    assert item.next_check_at is None
    assert (await root_of(shop, "a")).status == "unpaid"
    assert "order_registration_open" in await stop_reasons(shop, case_id, 11)
    assert (await history(shop, second)) == ["registered", "refused"]

    await decide(shop, second, RegistrationDecision.DISMISS, 12)
    assert "order_registration_open" not in await stop_reasons(shop, case_id, 60)
    with pytest.raises(RegistrationConflictError):
        await decide(shop, second, RegistrationDecision.DISMISS, 13)


@pytest.mark.asyncio
async def test_razorpay_is_never_asked_about_an_order_with_made_up_payments(
    orders: Orders,
) -> None:
    shop = orders.shop  # noqa: F811
    await shop.webhook("a", "failed", 0)
    async with shop.sessions.begin() as session:
        event = await session.get_one(
            WebhookEvent, (await shop.attempt("a")).state_webhook_event_id
        )
        event.payload = event.payload | {"reclaimrail_evidence_source": "controlled_synthetic"}
    await register(shop, orders.create(shop.order_id), 1)
    await orders.check(2)

    assert orders.asked == []
    assert (await report(shop, shop.order_id)).review_reason == "made_up_order"


@pytest.mark.asyncio
async def test_the_order_behind_our_own_link_cannot_be_registered_as_a_new_one(
    orders: Orders,
) -> None:
    shop = orders.shop  # noqa: F811
    await first_order_registered(orders)
    case_id, action_id = await shop.case_with_link()
    own = orders.create(f"order_link_{shop.order_id[-20:]}")
    async with shop.sessions.begin() as session:
        await attach_recovery_link_order(
            session,
            action=await session.get_one(RecoveryAction, action_id),
            recovery_case=await session.get_one(RecoveryCase, case_id),
            provider="razorpay",
            order_id=own,
            observed_at=at(4),
        )

    await register(shop, own, 5)
    await orders.check(6)

    item = await report(shop, own)
    assert (item.status, item.review_reason) == ("refused", "belongs_to_another_purchase")


@pytest.mark.asyncio
async def test_a_person_can_say_that_another_amount_is_the_same_purchase(orders: Orders) -> None:
    shop = orders.shop  # noqa: F811
    await first_order_registered(orders)
    case_id, _ = await shop.case_with_link()
    second = orders.create(second_order(shop), amount=AMOUNT - 5_000)
    await register(shop, second, 4, amount=AMOUNT - 5_000)
    await orders.check(5)
    assert (await report(shop, second)).review_reason == "purchase_amount_differs"

    await decide(shop, second, RegistrationDecision.SAME_PURCHASE, 6)
    await orders.check(7)

    item = await report(shop, second)
    assert (item.status, item.review_reason) == ("verified", None)
    await shop.webhook("b", "captured", 8, order_id=second, extra={"amount": AMOUNT - 5_000})
    assert await shop.guard_finds(case_id, 9)
    assert await history(shop, second) == [
        "registered",
        "refused",
        "decided",
        "verified",
        "payments_checked",
    ]


@pytest.mark.asyncio
async def test_an_order_reported_for_two_purchases_pauses_both(orders: Orders) -> None:
    shop = orders.shop  # noqa: F811
    first = await first_order_registered(orders)
    case_id = await shop.failed_case()
    third = orders.create(f"order_third_{shop.order_id[-20:]}")
    await register(shop, third, 0, purchase="OTHER-1")
    await orders.check(0.5)
    await shop.webhook("c", "failed", 1, order_id=third)
    opened = await shop.open_case("c", 2)
    assert opened.recovery_case is not None
    other_case = opened.recovery_case.id

    receipt = await register(shop, first, 3, purchase="OTHER-1")

    assert receipt.disposition is RegistrationDisposition.CONFLICT
    assert (await report(shop, first)).merchant_reference == number(shop), "the first one stays"
    for paused in (case_id, other_case):
        assert "order_registration_open" in await stop_reasons(shop, paused, 4)

    await decide(shop, first, RegistrationDecision.DISMISS, 5)
    for free in (case_id, other_case):
        assert "order_registration_open" not in await stop_reasons(shop, free, 6)
    again = await register(shop, first, 7, purchase="OTHER-1")
    assert (again.disposition, again.needs_person) == (RegistrationDisposition.CONFLICT, False)


@pytest.mark.asyncio
async def test_different_reports_do_not_grow_without_end(orders: Orders) -> None:
    shop = orders.shop  # noqa: F811
    first = orders.create(shop.order_id)
    await register(shop, first, 0)
    for index in range(MAXIMUM_OTHER_CLAIMS + 5):
        await register(shop, first, 1, purchase=f"OTHER-{index}")
    assert len((await report(shop, first)).other_claims) == MAXIMUM_OTHER_CLAIMS
    assert await history(shop, first) == ["registered", "reported_differently"]


# --- Repeats and races. -------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ten_copies_at_once_make_one_report(orders: Orders) -> None:
    shop = orders.shop  # noqa: F811
    receipts = await asyncio.gather(*(register(shop, shop.order_id, 0) for _ in range(10)))

    assert len({item.registration_id for item in receipts}) == 1
    assert sorted(item.disposition for item in receipts).count("accepted") == 1
    assert await history(shop, shop.order_id) == ["registered"]


@pytest.mark.asyncio
async def test_many_orders_at_once_are_one_purchase_and_checked_once(orders: Orders) -> None:
    """Five workers and five reports at the same time, with an event in between."""
    shop = orders.shop  # noqa: F811
    names = [orders.create(f"order_{index}_{shop.order_id[-20:]}") for index in range(5)]
    await asyncio.gather(*(register(shop, name, 0) for name in names))
    orders.pay(names[3], "b", "captured", 0)
    await asyncio.gather(
        *(orders.check(1) for _ in range(5)),
        shop.webhook("c", "failed", 0.5, order_id=names[1]),
    )

    rows = [await order_row(shop, name) for name in names]
    assert len({row.joined_into_id for row in rows}) == 1
    async with shop.sessions() as session:
        root = await session.get_one(Purchase, rows[0].joined_into_id)
    assert root.status == "paid"
    assert sorted(orders.asked) == sorted(
        f"{kind} {name}" for kind in ("order", "payments") for name in names
    )
    for name in names:
        assert await history(shop, name) == ["registered", "verified", "payments_checked"]


@pytest.mark.asyncio
async def test_a_worker_that_was_too_slow_changes_nothing(orders: Orders) -> None:
    shop = orders.shop  # noqa: F811
    first = orders.create(shop.order_id)
    await register(shop, first, 0)

    async def somebody_else() -> None:
        await orders.check(10)

    orders.before_payments = somebody_else
    await orders.check(1)

    item = await report(shop, first)
    assert (item.payments_checked_at, item.claim_token) == (at(10), None)
    assert await history(shop, first) == ["registered", "verified", "payments_checked"]


@pytest.mark.asyncio
async def test_the_failure_of_a_late_worker_does_not_undo_a_finished_check(orders: Orders) -> None:
    shop = orders.shop  # noqa: F811
    first = orders.create(shop.order_id)
    await register(shop, first, 0)

    async def finished_by_another_and_then_no_answer() -> None:
        await orders.check(10)
        raise RazorpayOrderProviderError("lost", retryable=True, status_code=503)

    orders.before_payments = finished_by_another_and_then_no_answer
    await orders.check(1)

    item = await report(shop, first)
    assert (item.consecutive_failures, item.check_problem) == (0, None)
    assert item.next_check_at is not None and item.next_check_at > at(10)


@pytest.mark.asyncio
async def test_a_crash_between_verification_and_payments_is_picked_up(orders: Orders) -> None:
    shop = orders.shop  # noqa: F811
    await first_order_registered(orders)
    case_id = await shop.failed_case()
    second = orders.create(second_order(shop))
    orders.pay(second, "b", "captured", 1)
    await register(shop, second, 1)

    class Died(BaseException):
        pass

    async def die() -> None:
        raise Died

    orders.before_payments = die
    with pytest.raises(Died):
        await orders.check(2)
    assert "order_registration_open" in await stop_reasons(shop, case_id, 2.5)
    assert (await orders.check(3)).checked == 0, "still claimed"

    await orders.check(5)
    assert (await root_of(shop, "a")).status == "paid"


# --- One shop never sees or stops another. ------------------------------------------------------


@pytest.mark.asyncio
async def test_another_shop_can_neither_claim_nor_pause_nor_learn(orders: Orders) -> None:
    shop = orders.shop  # noqa: F811
    await first_order_registered(orders)
    case_id = await shop.failed_case()
    stranger = f"{shop.account_id}_x"
    known = await register(shop, shop.order_id, 1, account_id=stranger)
    unknown = await register(shop, "order_nobody_has", 1, account_id=stranger)
    try:
        ids = (known.registration_id, unknown.registration_id)
        result = await orders.check(2, registration_ids=ids)

        assert result.provider_calls == 0, "our key is not used for a shop it does not belong to"
        assert known.disposition is RegistrationDisposition.ACCEPTED
        views = []
        for order_id in (shop.order_id, "order_nobody_has"):
            item = await report(shop, order_id, stranger)
            views.append((item.status, item.review_reason, item.purchase_id, item.check_problem))
        assert views == [("pending", "account_not_proven", None, None)] * 2
        assert await stop_reasons(shop, case_id, 3) == ()
        assert (await report(shop, shop.order_id)).status == "verified"
        async with shop.sessions() as session:
            root = await root_of(shop, "a")
            seen = await load_registered_orders(session, purchase_id=root.id)
        assert [item.registration_id for item in seen] == [(await report(shop, shop.order_id)).id]
        assert "purchase.order.registered" not in await events_of(shop, case_id)
    finally:
        async with shop.sessions.begin() as session:
            await session.execute(
                text("DELETE FROM merchant_order_registrations WHERE account_id = :name"),
                {"name": stranger},
            )


@pytest.mark.asyncio
async def test_an_account_is_proven_by_a_signed_event_when_our_key_does_not_say(
    orders: Orders,
) -> None:
    shop = orders.shop  # noqa: F811
    first = orders.create(shop.order_id)
    await register(shop, first, 0)
    assert (await orders.check(1, own_account=None)).provider_calls == 0
    assert (await report(shop, first)).review_reason == "account_not_proven"

    case_id = await shop.failed_case()
    assert "order_registration_open" in await stop_reasons(shop, case_id, 2)
    await orders.check(62, own_account=None)

    item = await report(shop, first)
    assert (item.status, item.review_reason) == ("verified", None)
    assert await history(shop, first) == [
        "registered",
        "account_not_proven",
        "account_proven",
        "verified",
        "payments_checked",
    ]


# --- Razorpay is asked a limited number of times. -----------------------------------------------


@pytest.mark.asyncio
async def test_an_outage_ends_with_a_person_and_without_endless_calls(orders: Orders) -> None:
    shop = orders.shop  # noqa: F811
    first = orders.create(shop.order_id)
    await register(shop, first, 0)
    orders.error = RazorpayOrderProviderError("down", retryable=True, status_code=503)
    minute: float = 0
    while (due := (await report(shop, first)).next_check_at) is not None:
        minute = (due - at(0)).total_seconds() / 60
        await orders.check(minute)
        await orders.check(minute), "the same moment again asks nothing"
        assert len(orders.asked) < 40

    assert WEEK <= minute < WEEK + 13 * 60
    item = await report(shop, first)
    assert (item.status, item.review_reason) == ("pending", "checks_ended")
    assert item.check_problem == "razorpay_unavailable"
    assert await history(shop, first) == ["registered", "checks_ended"]
    asked = len(orders.asked)
    await orders.check(minute + WEEK)
    assert len(orders.asked) == asked

    orders.error = None
    await decide(shop, first, RegistrationDecision.CHECK_AGAIN, minute + 1)
    await orders.check(minute + 1)
    assert (await report(shop, first)).status == "verified"


@pytest.mark.asyncio
async def test_an_order_nobody_pays_is_asked_about_less_and_less(orders: Orders) -> None:
    shop = orders.shop  # noqa: F811
    first = orders.create(shop.order_id)
    await register(shop, first, 0)
    while (due := (await report(shop, first)).next_check_at) is not None:
        await orders.check((due - at(0)).total_seconds() / 60)

    # The schedule of ordinary payment checks: 15 + 33 + 36 + 48, and the start.
    assert len(orders.asked) < 140
    item = await report(shop, first)
    assert (item.status, item.review_reason) == ("verified", None)
    assert await history(shop, first) == ["registered", "verified", "payments_checked"]
    async with shop.sessions() as session:
        assert not await session.scalar(
            select(func.count())
            .select_from(PaymentEvidenceRecord)
            .where(PaymentEvidenceRecord.source_reference.contains(shop.order_id))
        )


@pytest.mark.asyncio
async def test_too_many_requests_stops_the_whole_round(orders: Orders) -> None:
    shop = orders.shop  # noqa: F811
    names = [orders.create(f"order_{index}_{shop.order_id[-20:]}") for index in range(4)]
    for name in names:
        await register(shop, name, 0)
    orders.error = RazorpayOrderProviderError(
        "slow down",
        retryable=True,
        status_code=429,
        kind=RazorpayProviderFailureKind.RATE_LIMITED,
    )
    result = await orders.check(1)
    assert (len(orders.asked), result.rate_limited) == (1, True)
    assert (await orders.check(1.9)).checked == 0
    orders.error = None
    assert (await orders.check(2)).verified == 4


@pytest.mark.asyncio
async def test_a_payment_question_brings_a_quiet_order_forward(orders: Orders) -> None:
    shop = orders.shop  # noqa: F811
    first = orders.create(shop.order_id)
    await register(shop, first, 0)
    await orders.check(1)
    await orders.check(60)
    assert (await report(shop, first)).next_check_at == at(70)
    row = await order_row(shop, first)
    assert row.joined_into_id is not None
    async with shop.sessions.begin() as session:
        await check_purchase_payments_now(session, purchase_id=row.joined_into_id, now=at(60.5))
    assert (await report(shop, first)).next_check_at == at(62), "the normal gap stays"


# --- The history cannot be changed unseen. ------------------------------------------------------


@pytest.mark.asyncio
async def test_a_changed_or_missing_event_is_noticed(orders: Orders) -> None:
    shop = orders.shop  # noqa: F811
    first = await first_order_registered(orders)
    item = await report(shop, first)
    event = OrderRegistrationEvent
    async with shop.sessions() as session:
        assert await registration_history_is_intact(session, item.id)
        await session.execute(
            update(event)
            .where(event.registration_id == item.id, event.sequence_number == 2)
            .values(event_data={"status": "refused"})
        )
        assert not await registration_history_is_intact(session, item.id)
        await session.rollback()
        await session.execute(
            text(
                "DELETE FROM merchant_order_registration_events "
                "WHERE registration_id = :id AND sequence_number = 1"
            ),
            {"id": item.id},
        )
        assert not await registration_history_is_intact(session, item.id)
        await session.rollback()


# --- The signed entry. --------------------------------------------------------------------------


@pytest.fixture
def client(shop: Shop) -> Iterator[TestClient]:  # noqa: F811
    base = get_settings()

    def settings() -> Settings:
        return base.model_copy(
            update={
                "merchant_message_keys": {shop.account_id: SecretStr(SECRET)},
                "recovery_operator_access_token": SecretStr("operator-secret"),
            }
        )

    app.dependency_overrides[get_settings] = settings
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.pop(get_settings)


def request(
    shop: Shop,  # noqa: F811
    *,
    secret: str = SECRET,
    age: int = 0,
    account_id: str | None = None,
    **changes: object,
) -> dict[str, Any]:
    body = json.dumps(
        {
            "order_id": shop.order_id,
            "purchase_number": number(shop),
            "amount_minor": AMOUNT,
            "currency": "INR",
        }
        | changes
    ).encode()
    stamp, account = str(int(time.time()) - age), account_id or shop.account_id
    return {
        "url": "/merchant/orders",
        "content": body,
        "headers": {
            "X-ReclaimRail-Account": account,
            "X-ReclaimRail-Timestamp": stamp,
            "X-ReclaimRail-Signature": message_signature(
                secret, account_id=account, timestamp=stamp, body=body
            ),
        },
    }


def test_the_entry_accepts_repeats_and_reports_conflicts(client: TestClient, shop: Shop) -> None:  # noqa: F811
    first = client.post(**request(shop))
    again = client.post(**request(shop, purchase_number=f"  {number(shop)} "))
    other = client.post(**request(shop, amount_minor=AMOUNT + 1))

    assert [item.status_code for item in (first, again, other)] == [202, 200, 409]
    assert first.json() == {
        "result": "accepted",
        "registration_id": again.json()["registration_id"],
        "status": "pending",
        "waits_for_person": False,
        "reason": None,
    }
    assert other.json()["reason"] == "reported_differently"

    headers = {"X-ReclaimRail-Reviewer-Token": "reviewer-secret"}
    assert client.get("/recovery/order-registrations").status_code == 401
    listed = client.get(
        "/recovery/order-registrations", headers=headers, params={"limit": 100}
    ).json()["registrations"]
    (mine,) = [item for item in listed if item["account_id"] == shop.account_id]
    assert mine["other_claims"][0]["amount_minor"] == AMOUNT + 1

    url = f"/recovery/order-registrations/{mine['id']}/decision"
    decision = {"decision": "dismiss", "operator_id": "asha", "reason": "Typing error"}
    assert client.post(url, json=decision).status_code == 401
    operator = {"X-ReclaimRail-Operator-Token": "operator-secret"}
    assert client.post(url, json=decision, headers=operator).status_code == 200
    assert client.post(url, json=decision, headers=operator).status_code == 409


@pytest.mark.parametrize(
    ("changes", "status"),
    [
        ({"secret": "a wrong secret that is long enough"}, 401),
        ({"age": 400}, 401),
        ({"account_id": "acc_unknown"}, 401),
        ({"amount_minor": 0}, 422),
        ({"amount_minor": "349900"}, 422),
        ({"amount_minor": 3499.5}, 422),
        ({"currency": "RUPEE"}, 422),
        ({"purchase_number": " "}, 422),
        ({"purchase_number": "x" * 129}, 422),
        ({"order_id": "order_1/payments"}, 422),
        ({"order_id": "pay_1"}, 422),
        ({"customer_phone": "9876543210"}, 422),
        ({"paid": True}, 422),
        ({"text": "x" * 40_000}, 413),
    ],
)
def test_the_entry_refuses_everything_else(
    client: TestClient,
    shop: Shop,  # noqa: F811
    changes: dict[str, Any],
    status: int,
) -> None:
    answer = client.post(**request(shop, **changes))
    assert answer.status_code == status
    assert "9876543210" not in answer.text


def test_the_entry_is_closed_without_a_key_and_also_on_the_public_app(shop: Shop) -> None:  # noqa: F811
    with TestClient(app) as test_client:
        assert test_client.post(**request(shop)).status_code == 503
    assert "/merchant/orders" in webhook_app.openapi()["paths"]
    assert not any("order-registrations" in path for path in webhook_app.openapi()["paths"])


def test_no_customer_detail_can_be_registered() -> None:
    assert set(OrderToRegister.model_fields) == {
        "order_id",
        "purchase_number",
        "amount_minor",
        "currency",
    }
    with pytest.raises(ValidationError):
        OrderToRegister(
            order_id="order_1", purchase_number="A\u0000B", amount_minor=1, currency="INR"
        )


@pytest.mark.asyncio
async def test_the_wait_after_a_new_order_can_be_changed(
    orders: Orders, monkeypatch: pytest.MonkeyPatch
) -> None:
    shop = orders.shop  # noqa: F811
    await first_order_registered(orders)
    case_id = await shop.failed_case()
    await register(shop, orders.create(second_order(shop)), 2)
    await orders.check(3)

    longer = get_settings().model_copy(update={"new_order_hold_minutes": 45})
    monkeypatch.setattr(order_registration_facts, "get_settings", lambda: longer)

    assert await stop_reasons(shop, case_id, 2 + 44.9) == ("new_order_started",)
    assert await stop_reasons(shop, case_id, 2 + 45) == ()


@pytest.mark.parametrize("minutes", [0, -30, 9, 24 * 60 + 1])
def test_the_wait_after_a_new_order_cannot_be_switched_off(minutes: int) -> None:
    with pytest.raises(ValidationError):
        Settings(new_order_hold_minutes=minutes)
