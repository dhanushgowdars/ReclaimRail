"""Finishing a purchase on its original order, from the failed payment to the ledger.

The real services against PostgreSQL. Razorpay and the shop are stand-ins in memory, so this is a
simulation and no evidence about Razorpay.
"""

import asyncio
import hashlib
import hmac
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any, cast
from uuid import UUID, uuid4

import httpx2
import pytest
import pytest_asyncio
from sqlalchemy import select, text, update

from app.api.routes import pay_addresses
from app.core.config import Settings, get_settings
from app.db.models.contact_permission import ContactPermission
from app.db.models.order_registration import OrderRegistration
from app.db.models.original_order import MerchantDelivery, RecoveryCredit, ResumeSession
from app.db.models.payment import PaymentAttempt
from app.db.models.recovery import (
    RecoveryAction,
    RecoveryApproval,
    RecoveryAuditEvent,
    RecoveryCase,
)
from app.db.models.recovery_decision import RecoveryDecisionRecord
from app.db.models.recovery_outcome import RecoveryOutcome
from app.db.models.recovery_receipt import RecoveryReceipt
from app.domain.recovery import RecoveryActionType
from app.domain.recovery.original_order import AddressPage, PageAnswer, address_token
from app.domain.recovery.shop_messages import (
    EVENT_HEADER,
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    shop_message_signature,
)
from app.integrations.razorpay.orders import (
    RazorpayOrder,
    RazorpayOrderPayment,
    RazorpayOrderProviderError,
)
from app.integrations.shop_messages import ShopMessenger
from app.main import create_app
from app.services.contact_permission_service import Recipient, record_customer_stop
from app.services.failed_payment_recovery_batch import run_failed_payment_recovery_batch
from app.services.original_order_address import AddressDesk, look_after_addresses
from app.services.original_order_service import OriginalOrderLimits, OriginalOrderRules
from app.services.pre_contact_check import PreContactProviders
from app.services.recovery_action_batch import run_recovery_action_batch
from app.services.recovery_approval_service import (
    RecoveryApprovalDecision,
    decide_recovery_approval,
)
from app.services.recovery_compensation_service import RecoveryCompensationDisposition
from app.services.recovery_options import permitted_options
from app.services.recovery_outcome_batch import (
    settle_original_order_credits,
    settle_recovery_refunds,
)
from app.services.recovery_receipt_service import issue_due_receipts
from app.services.recovery_stop_service import activate_recovery_stop
from app.services.shop_delivery_service import ShopDeliveryResult, deliver_shop_messages
from app.services.shop_delivery_service import ShopDeliveryTools as Tools
from tests.test_purchase_recovery_integration import AMOUNT, KEY, Shop, at, mark_orders_checked
from tests.test_purchase_recovery_integration import shop as shop
from tests.test_safe_core_integration import ledger

ADDRESS_KEY, SHOP_SECRET, RAZORPAY_SECRET = "k" * 32, "s" * 32, "not-a-real-secret"
SHOP_URL = "https://shop.example/reclaimrail"


@dataclass
class Razorpay:
    """What Razorpay would answer about orders, payments and the customer."""

    shop: Shop
    payments: dict[str, str] = field(default_factory=lambda: {"a": "failed"})
    broken: bool = False
    amount: int = AMOUNT
    reads: int = 0

    async def fetch_order(self, order_id: str) -> RazorpayOrder:
        self.reads += 1
        if self.broken:
            raise RazorpayOrderProviderError("unavailable", retryable=True, status_code=503)
        paid = self.amount if "captured" in self.payments.values() else 0
        return RazorpayOrder.model_validate(
            {
                "id": order_id,
                "amount": self.amount,
                "amount_paid": paid,
                "amount_due": self.amount - paid,
                "currency": "INR",
                "receipt": "r",
                "status": "paid" if paid else "attempted",
                "attempts": 1,
                "created_at": int(at(0).timestamp()),
                "notes": {},
            }
        )

    async def fetch_order_payments(self, order_id: str) -> tuple[RazorpayOrderPayment, ...]:
        return tuple(
            RazorpayOrderPayment.model_validate(
                {
                    "id": self.shop.payment_id(name),
                    "order_id": order_id,
                    "amount": self.amount,
                    "currency": "INR",
                    "status": state,
                    "method": "upi",
                    "created_at": int(at(0).timestamp()),
                }
            )
            for name, state in self.payments.items()
        )

    async def fetch_payment_customer(self, payment_id: str) -> Any:
        return type("Customer", (), {"email": None, "contact": "+919999999999"})()


@dataclass
class ShopServer:
    """The shop's end: it keeps what arrives and answers as it was told."""

    got: list[tuple[dict[str, str], bytes]] = field(default_factory=list)
    mode: str = "confirm"

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        body = request.read()
        self.got.append((dict(request.headers), body))
        if self.mode == "silent":
            raise httpx2.ReadTimeout("no answer")
        if self.mode == "redirect":
            return httpx2.Response(307, headers={"Location": "https://other.example/"})
        if self.mode == "wrong":
            return httpx2.Response(200, json={"ok": True})
        return httpx2.Response(200, json={"event_id": json.loads(body)["event_id"]})

    @property
    def messages(self) -> list[dict[str, Any]]:
        return [json.loads(body) for _, body in self.got]


@dataclass
class World:
    shop: Shop
    rules: OriginalOrderRules
    razorpay: Razorpay
    server: ShopServer = field(default_factory=ShopServer)

    @property
    def providers(self) -> PreContactProviders:
        return PreContactProviders(links=None, orders=cast(Any, self.razorpay))

    @property
    def desk(self) -> AddressDesk:
        return AddressDesk(self.shop.sessions, self.rules, "rzp_test_Example", RAZORPAY_SECRET)

    async def intake(self, minute: float, **changes: Any) -> None:
        async with self.shop.sessions.begin() as session:
            # PostgreSQL stamps changes with the real clock. These tests have their own.
            mine = select(PaymentAttempt.id).where(
                PaymentAttempt.account_id == self.shop.account_id
            )
            await session.execute(
                update(RecoveryCase)
                .where(RecoveryCase.payment_attempt_id.in_(mine))
                .values(updated_at=at(minute - 2))
            )
        await run_failed_payment_recovery_batch(
            self.shop.sessions,
            reference_time=at(minute),
            **{
                "settle_delay": timedelta(0),
                "approval_threshold_minor": 1_000_000,
                "contact_key": KEY,
                "original_order": self.rules,
                "only_orders_of": self.shop.account_id,
            }
            | changes,
        )

    async def execute(self, minute: float) -> None:
        await run_recovery_action_batch(
            self.shop.sessions,
            provider=self.shop.links.provider,
            reference_time=at(minute),
            original_order=self.rules,
        )

    async def address(self) -> ResumeSession:
        async with self.shop.sessions() as session:
            found = await session.scalars(
                select(ResumeSession)
                .where(ResumeSession.account_id == self.shop.account_id)
                .order_by(ResumeSession.created_at.desc())
            )
            return found.all()[0]

    async def token(self) -> str:
        return address_token(ADDRESS_KEY, (await self.address()).id)

    async def open(self, minute: float) -> AddressPage:
        return await self.desk.open(
            await self.token(), providers=self.providers, clock=lambda: at(minute)
        )

    async def report(
        self, name: str, minute: float, *, signature: str | None = None
    ) -> AddressPage | None:
        payment_id = self.shop.payment_id(name)
        return await self.desk.report(
            await self.token(),
            payment_id=payment_id,
            signature=signature or signed(self.shop.order_id, payment_id),
            now=at(minute),
        )

    async def deliver(self, minute: float, **changes: Any) -> ShopDeliveryResult:
        tools = Tools(
            rules=self.rules,
            messenger=ShopMessenger(SHOP_URL, transport=httpx2.MockTransport(self.server.handle)),
            providers=self.providers,
            customers=cast(Any, self.razorpay),
            contact_key=KEY,
            contact_hours=None,
        )
        return await deliver_shop_messages(
            self.shop.sessions, tools=replace(tools, **changes), clock=lambda: at(minute)
        )

    async def look(self, minute: float) -> None:
        result = await look_after_addresses(
            self.shop.sessions, now=at(minute), limits=self.rules.limits
        )
        assert result.failed == 0

    async def settle(self, minute: float) -> None:
        await settle_original_order_credits(
            self.shop.sessions, reference_time=at(minute), batch_size=100
        )

    async def result(self, minute: float) -> None:
        await issue_due_receipts(self.shop.sessions, reference_time=at(minute), batch_size=100)
        assert (await self.deliver(minute)).failed == 0

    async def rows(self, model: type[Any]) -> list[Any]:
        async with self.shop.sessions() as session:
            if model in (RecoveryCredit, RecoveryOutcome):
                case_ids = select(ResumeSession.recovery_case_id).where(
                    ResumeSession.account_id == self.shop.account_id
                )
                return list(
                    await session.scalars(select(model).where(model.recovery_case_id.in_(case_ids)))
                )
            return list(
                await session.scalars(select(model).where(model.account_id == self.shop.account_id))
            )

    async def case_id(self) -> UUID:
        return (await self.address()).recovery_case_id


def signed(order_id: str, payment_id: str) -> str:
    return hmac.new(
        RAZORPAY_SECRET.encode(), f"{order_id}|{payment_id}".encode(), hashlib.sha256
    ).hexdigest()


async def reported(shop: Shop, *, order_id: str | None = None, minute: float = 0) -> None:
    purchase = await shop.purchase()
    async with shop.sessions.begin() as session:
        session.add(
            OrderRegistration(
                provider="razorpay",
                account_id=shop.account_id,
                provider_order_id=order_id or shop.order_id,
                merchant_reference="A-1042",
                amount_minor=AMOUNT,
                currency="INR",
                status="verified",
                purchase_id=purchase.id,
                registered_at=at(minute),
                verified_at=at(minute),
                payments_checked_at=at(minute),
                checking_since=at(minute),
                updated_at=at(minute),
            )
        )


async def failed_payment_of(shop: Shop) -> World:
    """A failed payment on an order of the shop, whose customer agreed to be contacted."""
    await shop.webhook("a", "failed", 0)
    await reported(shop)
    await mark_orders_checked(shop)
    await shop.allow_contact()
    rules = OriginalOrderRules(
        account_id=shop.account_id,
        shop_name="Example Shop",
        shop_url=SHOP_URL,
        page_url="https://pay.example",
        lifetime=timedelta(minutes=60),
        link_fallback=True,
        address_key=ADDRESS_KEY,
        shop_secret=SHOP_SECRET,
    )
    return World(shop, rules, Razorpay(shop))


@pytest_asyncio.fixture
async def world(shop: Shop) -> AsyncIterator[World]:
    yield await failed_payment_of(shop)
    async with shop.sessions.begin() as session:
        await session.execute(
            text("DELETE FROM recovery_receipts WHERE account_id = :account"),
            {"account": shop.account_id},
        )


@pytest_asyncio.fixture
async def ready(world: World) -> World:
    """The address exists and the shop knows it."""
    await world.intake(2)
    await world.execute(3)
    assert (await world.deliver(4)).confirmed == 1
    return world


# The whole way


@pytest.mark.asyncio
async def test_a_failed_payment_is_finished_on_the_same_order(ready: World) -> None:
    shop = ready.shop
    (intent,) = ready.server.messages
    assert intent["pay_url"] == f"https://pay.example/r/{await ready.token()}"
    assert (intent["type"], intent["order_id"]) == ("recovery.intent", shop.order_id)

    page = await ready.open(5)
    assert page.answer is PageAnswer.OPEN
    assert page.checkout is not None and page.checkout.order_id == shop.order_id

    reported_page = await ready.report("b", 6)
    assert reported_page is not None and reported_page.answer is PageAnswer.BEING_CONFIRMED
    assert (await shop.purchase()).status == "unpaid"  # The browser proves nothing.

    await shop.webhook("b", "captured", 6)
    purchase = await shop.purchase()
    assert (purchase.status, purchase.paid_source) == ("paid", "resumed_order")
    assert (await ready.open(7)).answer is PageAnswer.ALREADY_PAID

    await ready.settle(8)
    assert (await shop.case(await ready.case_id())).status == "recovered"
    assert await ledger(shop) == {"recovered": AMOUNT}
    (credit,) = await ready.rows(RecoveryCredit)
    assert (credit.basis, credit.provider_payment_id) == (
        "reported_by_address",
        shop.payment_id("b"),
    )

    await ready.result(9)
    result = ready.server.messages[-1]
    assert (result["type"], result["result"], result["credit"]) == (
        "purchase.result",
        "recovered",
        "reported_by_address",
    )
    assert result["payment_id"] == shop.payment_id("b")
    assert result["sequence"] == 2
    async with shop.sessions() as session:
        known = await session.scalars(select(RecoveryReceipt.document_sha256))
        assert result["receipt_sha256"] in known.all()
    # Nothing changed, so nothing more is said, and no separate link was ever made.
    await ready.result(20)
    assert len(ready.server.got) == 2
    assert shop.links.calls == []


@pytest.mark.asyncio
async def test_the_messages_carry_our_signature_and_no_contact(ready: World) -> None:
    ((headers, body),) = ready.server.got
    found = {name.lower(): value for name, value in headers.items()}
    event_id = json.loads(body)["event_id"]
    assert found[EVENT_HEADER.lower()] == event_id
    assert found[SIGNATURE_HEADER.lower()] == shop_message_signature(
        SHOP_SECRET,
        account_id=ready.shop.account_id,
        event_id=UUID(event_id),
        timestamp=found[TIMESTAMP_HEADER.lower()],
        body=body,
    )
    assert b"9999999999" not in body


@pytest.mark.asyncio
async def test_a_second_event_for_the_same_payment_credits_once(ready: World) -> None:
    await ready.open(5)
    await asyncio.gather(
        ready.shop.webhook("b", "captured", 6), ready.shop.webhook("b", "captured", 6.1)
    )
    await ready.report("b", 7)
    await ready.report("b", 7.1)
    await asyncio.gather(ready.settle(8), ready.settle(8))

    (credit,) = await ready.rows(RecoveryCredit)
    assert credit.basis == "reported_by_address"  # The browser's word came later.
    assert len(await ready.rows(RecoveryOutcome)) == 1
    assert await ledger(ready.shop) == {"recovered": AMOUNT}


@pytest.mark.asyncio
async def test_a_payment_without_the_browsers_word_is_not_recovered_through_us(
    ready: World,
) -> None:
    await ready.open(5)
    await ready.shop.webhook("b", "captured", 6)
    await ready.settle(7)

    (credit,) = await ready.rows(RecoveryCredit)
    assert credit.basis == "paid_while_address_open"
    assert await ledger(ready.shop) == {"paid_while_address_open": AMOUNT}
    await ready.result(8)
    assert ready.server.messages[-1]["credit"] == "paid_while_address_open"


@pytest.mark.asyncio
async def test_a_payment_at_an_address_nobody_opened_is_not_ours(ready: World) -> None:
    await ready.shop.webhook("b", "captured", 6)
    await ready.look(7)

    assert (await ready.shop.purchase()).paid_source == "customer_payment"
    assert await ready.rows(RecoveryCredit) == []
    assert (await ready.address()).close_reason == "purchase_paid"
    assert (await ready.open(8)).answer is PageAnswer.ALREADY_PAID
    case_id = await ready.case_id()
    assert await ready.shop.guard(case_id, 9) is RecoveryCompensationDisposition.CANCELLED
    await ready.result(10)
    result = ready.server.messages[-1]
    assert (result["result"], result["reason"]) == ("stopped", "paid_without_us")


@pytest.mark.asyncio
async def test_a_refund_takes_the_recovery_back(ready: World) -> None:
    await ready.open(5)
    await ready.report("b", 6)
    await ready.shop.webhook("b", "captured", 6)
    await ready.settle(7)
    await ready.shop.webhook("b", "refunded", 30, extra={"amount_refunded": AMOUNT})
    await settle_recovery_refunds(ready.shop.sessions, reference_time=at(31), batch_size=100)

    (outcome,) = await ready.rows(RecoveryOutcome)
    assert (outcome.status, outcome.reversed_minor) == ("reversed", AMOUNT)
    assert outcome.attribution == "original_order"
    assert "recovered" not in await ledger(ready.shop)


@pytest.mark.asyncio
async def test_a_late_first_payment_after_the_recovery_goes_to_a_person(ready: World) -> None:
    """REPLAY of a late success. One sale, one credit, and nobody is told that all is well."""
    await ready.open(5)
    await ready.report("b", 6)
    await ready.shop.webhook("b", "captured", 6)
    await ready.settle(7)
    await ready.result(8)
    await ready.shop.webhook("a", "authorized", 30, extra={"late_authorized": True})

    assert (await ready.shop.purchase()).possible_double_payment_at is not None
    assert len(await ready.rows(RecoveryCredit)) == 1
    case = await ready.shop.case(await ready.case_id())
    assert case.status == "recovered"
    await ready.result(31)
    result = ready.server.messages[-1]
    assert (result["result"], result["reason"]) == ("needs_attention", "possible_double_payment")
    assert result["payment_id"] is None


# When the page must not offer Checkout


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("change", "answer"),
    [
        ({"payments": {"a": "failed", "b": "captured"}}, PageAnswer.BEING_CONFIRMED),
        ({"payments": {"a": "failed", "b": "authorized"}}, PageAnswer.BEING_CONFIRMED),
        # A new failure inside Checkout: its waiting time has not even started for us.
        ({"payments": {"a": "failed", "b": "failed"}}, PageAnswer.WAIT),
        ({"payments": {}}, PageAnswer.CANNOT_CHECK),
        ({"broken": True}, PageAnswer.CANNOT_CHECK),
        ({"amount": AMOUNT + 1}, PageAnswer.CANNOT_CHECK),
    ],
)
async def test_razorpays_fresh_answer_decides_first(
    ready: World, change: dict[str, Any], answer: PageAnswer
) -> None:
    for name, value in change.items():
        setattr(ready.razorpay, name, value)
    page = await ready.open(5)
    assert (page.answer, page.checkout) == (answer, None)
    assert (await ready.address()).opened_at is None


@pytest.mark.asyncio
async def test_an_uncertain_failure_keeps_the_24_hours(ready: World) -> None:
    """The wait after an uncertain failure also holds for a second try at the address."""
    await ready.open(5)
    await ready.shop.webhook(
        "b",
        "failed",
        6,
        extra={"error_code": "GATEWAY_ERROR", "error_reason": "payment_timed_out"},
    )
    ready.razorpay.payments["b"] = "failed"

    page = await ready.open(7)
    assert (page.answer, page.checkout) == (PageAnswer.WAIT, None)
    assert (await ready.open(59)).answer is PageAnswer.WAIT


@pytest.mark.asyncio
async def test_a_reload_cannot_flood_razorpay(ready: World) -> None:
    assert (await ready.open(5)).answer is PageAnswer.OPEN
    reads = ready.razorpay.reads
    assert (await ready.open(5.01)).answer is PageAnswer.CANNOT_CHECK
    assert ready.razorpay.reads == reads
    async with ready.shop.sessions.begin() as session:
        await session.execute(
            update(ResumeSession)
            .where(ResumeSession.account_id == ready.shop.account_id)
            .values(provider_check_count=30)
        )
    assert (await ready.open(20)).answer is PageAnswer.CANNOT_CHECK
    assert ready.razorpay.reads == reads


@pytest.mark.asyncio
async def test_an_unknown_address_says_nothing(ready: World) -> None:
    page = await ready.desk.open("x" * 43, providers=ready.providers, clock=lambda: at(5))
    assert (page.answer, page.order, page.checkout) == (PageAnswer.NOT_FOUND, None, None)


@pytest.mark.asyncio
async def test_the_time_of_the_address_ends_only_the_address(ready: World) -> None:
    assert (await ready.open(62)).answer is PageAnswer.OPEN
    assert (await ready.open(63)).answer is PageAnswer.EXPIRED
    await ready.look(64)

    address = await ready.address()
    assert (address.state, address.close_reason) == ("expired", None)
    assert (await ready.shop.purchase()).status == "unpaid"
    case = await ready.shop.case(address.recovery_case_id)
    # Four hours after the message, as for every other contact.
    assert (case.status, case.next_action_at) == ("waiting", at(4 + 240))


@pytest.mark.asyncio
async def test_a_customer_in_checkout_can_finish_after_the_end(ready: World) -> None:
    await ready.open(60)
    await ready.look(64)
    await ready.shop.webhook("b", "captured", 66)
    assert (await ready.shop.purchase()).paid_source == "customer_payment"

    page = await ready.report("b", 67)
    assert page is not None and page.answer is PageAnswer.ALREADY_PAID
    await ready.settle(68)
    (credit,) = await ready.rows(RecoveryCredit)
    assert credit.basis == "reported_by_address"
    assert (await ready.shop.purchase()).paid_source == "resumed_order"


@pytest.mark.asyncio
@pytest.mark.parametrize("found_by", ["opening", "look", "delivery"])
async def test_a_stop_of_the_customer_closes_the_address(world: World, found_by: str) -> None:
    await world.intake(2)
    await world.execute(3)
    purchase = await world.shop.purchase()
    async with world.shop.sessions.begin() as session:
        await record_customer_stop(
            session,
            purchase_id=purchase.id,
            account_id=world.shop.account_id,
            cases=[await session.get_one(RecoveryCase, await world.case_id())],
            message_id=uuid4(),
            recorded_at=at(4),
        )
    if found_by == "opening":
        page = await world.open(5)
        assert (page.answer, page.checkout) == (PageAnswer.CLOSED, None)
    elif found_by == "look":
        await world.look(5)
    else:
        assert (await world.deliver(5)).held_back == 1

    address = await world.address()
    assert (address.state, address.close_reason) == ("closed", "customer_stopped")
    assert (await world.deliver(6)).confirmed == 0
    assert world.server.got == []
    (delivery,) = await world.rows(MerchantDelivery)
    assert (delivery.status, delivery.attempt_count) == ("cancelled", 0)


@pytest.mark.asyncio
async def test_a_stop_of_the_same_person_on_another_purchase_counts(world: World) -> None:
    await world.intake(2)
    await world.execute(3)
    (person,) = Recipient(phone="+919999999999").fingerprints(KEY)
    async with world.shop.sessions.begin() as session:
        session.add(
            ContactPermission(
                account_id=world.shop.account_id,
                contact_fingerprint=person,
                fingerprint_key_id=KEY.key_id,
                decision="withdrawn",
                source="customer_message",
                evidence="another purchase",
                recorded_by="test",
                recorded_at=at(3),
            )
        )
    assert (await world.deliver(4)).held_back == 1
    assert world.server.got == []
    assert (await world.address()).close_reason == "customer_stopped"


@pytest.mark.asyncio
async def test_a_newer_order_of_the_shop_closes_the_address(ready: World) -> None:
    await reported(ready.shop, order_id=f"order_new{ready.shop.order_id[-20:]}", minute=5)
    assert (await ready.open(6)).answer is PageAnswer.CLOSED
    assert (await ready.address()).close_reason == "newer_order"


@pytest.mark.asyncio
async def test_a_foreign_signature_changes_nothing(ready: World) -> None:
    assert await ready.report("b", 5) is None  # Nobody has opened it.
    await ready.open(5)
    assert await ready.report("b", 6, signature="0" * 64) is None
    other = signed("order_other", ready.shop.payment_id("b"))
    assert await ready.report("b", 6, signature=other) is None
    assert (await ready.address()).state == "opened"


@pytest.mark.asyncio
async def test_a_reported_payment_without_confirmation_goes_to_a_person(ready: World) -> None:
    await ready.open(5)
    await ready.report("b", 6)
    await ready.look(65)
    assert (await ready.address()).state == "payment_reported"  # It does not expire.
    assert (await ready.open(65)).answer is PageAnswer.BEING_CONFIRMED

    await ready.look(67)
    case = await ready.shop.case(await ready.case_id())
    assert (case.status, case.close_reason) == ("escalated", "payment_not_confirmed")
    assert (await ready.open(68)).answer is PageAnswer.BEING_CONFIRMED
    await ready.result(69)
    result = ready.server.messages[-1]
    assert (result["result"], result["reason"]) == ("needs_attention", "other")

    # Razorpay confirms at last. The sale counts once, and the shop hears the better news.
    await ready.shop.webhook("b", "captured", 80)
    await ready.settle(81)
    await ready.result(82)
    assert ready.server.messages[-1]["result"] == "recovered"
    assert await ledger(ready.shop) == {"recovered": AMOUNT}


# Approval, stops and the narrow start


@pytest.mark.asyncio
async def test_a_large_amount_waits_for_a_person(world: World) -> None:
    """T-41: the new way of asking for money needs the same yes as a link."""
    await world.intake(2, approval_threshold_minor=AMOUNT)
    await world.execute(3)

    async with world.shop.sessions() as session:
        action = await session.scalar(
            select(RecoveryAction)
            .join(RecoveryApproval, RecoveryApproval.recovery_action_id == RecoveryAction.id)
            .where(RecoveryApproval.status == "pending", RecoveryAction.amount_minor == AMOUNT)
            .order_by(RecoveryAction.created_at.desc())
        )
    assert action is not None
    assert action.action_type == RecoveryActionType.RESUME_ORIGINAL_ORDER.value
    assert action.status == "approval_required"
    assert await world.rows(ResumeSession) == []


@pytest.mark.asyncio
async def test_after_an_unclear_failure_24_hours_and_a_person_come_first(world: World) -> None:
    """T-41 and the wait: a small amount changes neither, on whichever order it is paid."""
    await world.shop.webhook(
        "b",
        "failed",
        1,
        extra={"error_code": "GATEWAY_ERROR", "error_reason": "payment_timed_out"},
    )
    world.razorpay.payments["b"] = "failed"
    for minute in (3, 700, 1_440):
        await world.intake(minute)
        await world.execute(minute + 0.5)
        assert await world.rows(ResumeSession) == []

    await world.intake(1_445)
    async with world.shop.sessions() as session:
        asked = await session.scalar(
            select(RecoveryApproval)
            .join(RecoveryAction, RecoveryAction.id == RecoveryApproval.recovery_action_id)
            .join(RecoveryCase, RecoveryCase.id == RecoveryAction.recovery_case_id)
            .join(PaymentAttempt, PaymentAttempt.id == RecoveryCase.payment_attempt_id)
            .where(
                PaymentAttempt.account_id == world.shop.account_id,
                RecoveryAction.action_type == RecoveryActionType.RESUME_ORIGINAL_ORDER.value,
            )
        )
    assert asked is not None and asked.status == "pending"
    await world.execute(1_446)
    assert await world.rows(ResumeSession) == []

    async with world.shop.sessions.begin() as session:
        await decide_recovery_approval(
            session,
            approval_id=asked.id,
            expected_version=asked.version,
            decision=RecoveryApprovalDecision.APPROVE,
            reviewer_id="operator",
            reason="Checked at Razorpay",
            decided_at=at(1_447),
        )
    await world.execute(1_448)
    assert (await world.open(1_449)).answer is PageAnswer.OPEN


@pytest.mark.asyncio
async def test_no_case_is_opened_for_an_order_the_shop_did_not_report(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0)
    await mark_orders_checked(shop)
    await shop.allow_contact()
    await run_failed_payment_recovery_batch(
        shop.sessions,
        reference_time=at(2),
        settle_delay=timedelta(0),
        contact_key=KEY,
        only_orders_of=shop.account_id,
    )
    attempt = await shop.attempt("a")
    async with shop.sessions() as session:
        found = await session.scalar(
            text("SELECT count(*) FROM recovery_cases WHERE payment_attempt_id = :id"),
            {"id": attempt.id},
        )
    assert found == 0


@pytest.mark.asyncio
async def test_with_the_switch_off_the_link_stays_the_way(world: World) -> None:
    world_off = replace(world, rules=None)  # type: ignore[arg-type]
    await world_off.intake(2)
    await world_off.execute(3)
    assert "create" in world.shop.links.calls
    assert await world.rows(ResumeSession) == []


@pytest.mark.asyncio
async def test_without_the_link_fallback_a_person_takes_over(world: World) -> None:
    """The sample setup can be limited to the original order. Then nothing makes a link."""
    world.rules = replace(world.rules, link_fallback=False)
    async with world.shop.sessions.begin() as session:
        await session.execute(
            update(OrderRegistration)
            .where(OrderRegistration.account_id == world.shop.account_id)
            .values(amount_minor=AMOUNT + 100)
        )
    await world.intake(2)
    await world.execute(3)
    attempt = await world.shop.attempt("a")
    async with world.shop.sessions() as session:
        status = await session.scalar(
            select(RecoveryCase.status).where(RecoveryCase.payment_attempt_id == attempt.id)
        )
    assert status == "escalated"
    assert world.shop.links.calls == []
    assert await world.rows(ResumeSession) == []


@pytest.mark.asyncio
async def test_the_learner_sees_the_original_order_only_where_it_may_be_used(world: World) -> None:
    await world.intake(2)
    attempt = await world.shop.attempt("a")
    async with world.shop.sessions() as session:
        decision_id = await session.scalar(
            select(RecoveryDecisionRecord.id).where(
                RecoveryDecisionRecord.purchase_id == attempt.purchase_id
            )
        )
        assert decision_id is not None

        async def allowed(rules: OriginalOrderRules | None, minute: float) -> list[str]:
            found = await permitted_options(
                session, decision_id=decision_id, now=at(minute), original_order=rules
            )
            assert found is not None
            return [option.key for option in found.allowed]

        same_order = ["original_order/none/first_allowed", "no_contact"]
        assert await allowed(world.rules, 2) == same_order
        # Never a second way beside an order that can still be paid.
        assert await allowed(None, 2) == ["payment_link/none/first_allowed", "no_contact"]
        # The order cannot be used and links are off: a person takes over, so nothing is chosen.
        await session.execute(
            update(OrderRegistration)
            .where(OrderRegistration.account_id == world.shop.account_id)
            .values(amount_minor=AMOUNT + 100)
        )
        assert await allowed(replace(world.rules, link_fallback=False), 2) == []
        assert await allowed(world.rules, 2) == ["payment_link/none/first_allowed", "no_contact"]
        await session.rollback()


@pytest.mark.asyncio
async def test_two_workers_make_one_address(world: World) -> None:
    await world.intake(2)
    await asyncio.gather(world.execute(3), world.execute(3))
    assert len(await world.rows(ResumeSession)) == 1
    assert len(await world.rows(MerchantDelivery)) == 1


@pytest.mark.asyncio
async def test_an_emergency_stop_closes_checkout_but_not_the_address(ready: World) -> None:
    async with ready.shop.sessions.begin() as session:
        await activate_recovery_stop(
            session,
            account_id=ready.shop.account_id,
            reason=f"test {ready.shop.account_id}",
            activated_by="test",
            activated_at=at(5),
        )
    page = await ready.open(6)
    assert (page.answer, page.checkout) == (PageAnswer.CANNOT_CHECK, None)
    assert (await ready.address()).state == "ready"


# The public entry


@pytest.mark.asyncio
async def test_the_public_entry_keeps_the_token_out_of_the_address(ready: World) -> None:
    app = create_app()
    app.dependency_overrides[pay_addresses.address_desk] = lambda: ready.desk
    app.dependency_overrides[pay_addresses.order_readers] = lambda: ready.providers
    app.dependency_overrides[pay_addresses.utc_clock] = lambda: lambda: at(5)
    token = await ready.token()
    payment_id = ready.shop.payment_id("b")
    good = signed(ready.shop.order_id, payment_id)
    answer = {"token": token, "razorpay_payment_id": payment_id, "razorpay_signature": good}
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://test"
    ) as client:
        page = await client.post("/pay-addresses/open", json={"token": token})
        assert (page.status_code, page.json()["answer"]) == (200, "open")
        assert page.headers["Cache-Control"] == "no-store"
        assert ready.shop.account_id not in page.text

        forged = await client.post(
            "/pay-addresses/report", json=answer | {"razorpay_signature": "0" * 64}
        )
        assert forged.status_code == 400
        told = await client.post("/pay-addresses/report", json=answer)
        assert (told.status_code, told.json()["answer"]) == (200, "being_confirmed")
        unknown = await client.post("/pay-addresses/open", json={"token": "anything"})
        assert (unknown.status_code, unknown.json()["answer"]) == (200, "not_found")
        assert (await client.get("/pay-addresses/open")).status_code == 405


@pytest.mark.asyncio
async def test_the_public_entry_is_closed_while_the_switch_is_off() -> None:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None)
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://test"
    ) as client:
        answer = await client.post("/pay-addresses/open", json={"token": "x" * 43})
    assert answer.status_code == 503


# The messages


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["silent", "redirect", "wrong"])
async def test_only_a_real_confirmation_ends_the_repeats(world: World, mode: str) -> None:
    await world.intake(2)
    await world.execute(3)
    world.server.mode = mode
    assert (await world.deliver(4)).repeated == 1
    assert (await world.deliver(4.5)).repeated == 0  # Its pause is not over.
    world.server.mode = "confirm"
    assert (await world.deliver(5.1)).confirmed == 1
    assert (await world.deliver(30)).confirmed == 0

    first, second = (body for _, body in world.server.got)
    assert first == second
    case = await world.shop.case(await world.case_id())
    assert case.last_customer_contact_at == at(4)  # One contact, whatever the shop answered.


@pytest.mark.asyncio
@pytest.mark.parametrize(("seconds_before", "ours"), [(0, True), (1, False)])
async def test_a_payment_in_the_second_of_the_opening_is_ours(
    ready: World, seconds_before: int, ours: bool
) -> None:
    """T-55. Razorpay gives whole seconds, so this payment looks older than the opening."""
    assert (await ready.open(5 + 0.4 / 60)).answer is PageAnswer.OPEN
    began = 5 - seconds_before / 60
    await ready.shop.webhook("b", "captured", began)
    credits = await ready.rows(RecoveryCredit)
    assert [credit.basis for credit in credits] == (["paid_while_address_open"] if ours else [])


@pytest.mark.asyncio
async def test_the_start_values_come_from_the_settings(world: World) -> None:
    """DEC-218. Other values than the defaults, and each one is followed."""
    world.rules = replace(
        world.rules,
        limits=OriginalOrderLimits(
            reads_per_address=2,
            read_pause=timedelta(minutes=2),
            confirmation_wait=timedelta(minutes=20),
            intent_pauses=(timedelta(minutes=2),),
        ),
    )
    await world.intake(2)
    await world.execute(3)
    world.server.mode = "wrong"
    assert (await world.deliver(4)).repeated == 1
    assert (await world.deliver(5.9)).repeated == 0
    world.server.mode = "confirm"
    assert (await world.deliver(6.1)).confirmed == 1

    assert (await world.open(7)).answer is PageAnswer.OPEN
    assert (await world.open(8.9)).answer is PageAnswer.CANNOT_CHECK
    assert (await world.open(9.1)).answer is PageAnswer.OPEN
    # Both reads of this address are used.
    assert (await world.open(20)).answer is PageAnswer.CANNOT_CHECK
    await world.report("b", 21)
    await world.look(40)
    assert (await world.shop.case(await world.case_id())).status != "escalated"
    await world.look(41.1)
    assert (await world.shop.case(await world.case_id())).close_reason == "payment_not_confirmed"


@pytest.mark.asyncio
async def test_after_the_last_try_a_person_takes_over(world: World) -> None:
    await world.intake(2)
    await world.execute(3)
    world.server.mode = "silent"
    minute = 4.0
    for pause in (1, 3, 5, 10, 15):
        assert (await world.deliver(minute)).repeated == 1
        minute += pause + 0.1
    assert (await world.deliver(minute)).needs_person == 1
    (delivery,) = await world.rows(MerchantDelivery)
    assert (delivery.status, delivery.attempt_count, delivery.problem) == (
        "needs_person",
        6,
        "no_answer",
    )


@pytest.mark.asyncio
async def test_two_workers_send_a_message_once(world: World) -> None:
    await world.intake(2)
    await world.execute(3)
    await asyncio.gather(world.deliver(4), world.deliver(4))
    assert len(world.server.got) == 1


@pytest.mark.asyncio
async def test_a_changed_key_never_sends_something_else(world: World) -> None:
    await world.intake(2)
    await world.execute(3)
    world.rules = replace(world.rules, address_key="x" * 32)
    assert (await world.deliver(4)).needs_person == 1
    assert world.server.got == []


@pytest.mark.asyncio
async def test_nothing_is_said_while_razorpay_does_not_answer(world: World) -> None:
    await world.intake(2)
    await world.execute(3)
    world.razorpay.broken = True
    assert (await world.deliver(4)).held_back == 1
    world.razorpay.broken = False
    world.razorpay.payments["b"] = "authorized"
    assert (await world.deliver(7)).held_back == 1
    assert world.server.got == []


@pytest.mark.asyncio
async def test_the_address_stands_in_no_history(ready: World) -> None:
    await ready.open(5)
    token = await ready.token()
    async with ready.shop.sessions() as session:
        events = await session.scalars(
            select(RecoveryAuditEvent).where(
                RecoveryAuditEvent.recovery_case_id == await ready.case_id()
            )
        )
        told = [(event.event_type, json.dumps(event.event_data)) for event in events]
    assert {"action.pay_address.made", "action.pay_address.shop_told"} <= {name for name, _ in told}
    assert not [data for _, data in told if token in data]


def test_the_clock_of_the_tests_is_inside_contact_hours() -> None:
    assert at(0) == datetime.fromisoformat("2026-08-26T15:00:00+00:00")
