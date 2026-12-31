"""Random stories with everything that was built since A1 (T-116).

``test_random_event_sequences_integration.py`` knows failures, links, crashes and full refunds. Here
the customer can also pay on the original order, write to the shop and name a day; the shop can end
the purchase or name a new amount; another agent asks; and refunds are given in parts, only
started, or fail. Every payment and refund stands in ``Books``: what is true at Razorpay. The
product hears of it only through events, which may come late, and answers.

The seed is in the test name, so a failing story can be replayed exactly.
"""

import asyncio
import random
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field, replace
from datetime import timedelta
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import String, delete, func, or_, select, update
from sqlalchemy import cast as cast_to_text

from app.core.config import get_settings
from app.db.models.customer_message import CustomerMessage, CustomerMessageUsage
from app.db.models.original_order import (
    LIVE_ADDRESS_STATES,
    DeliveryKind,
    MerchantDelivery,
    RecoveryCredit,
    ResumeSession,
)
from app.db.models.payment import PaymentAttempt
from app.db.models.payment_promise import PaymentPromiseRecord
from app.db.models.purchase import Purchase
from app.db.models.recovery import RecoveryAction, RecoveryCase
from app.db.models.recovery_receipt import RecoveryReceipt
from app.domain.guard.verdict import (
    GuardAnswer,
    GuardFacts,
    GuardReason,
    IntendedAction,
    SafeRoute,
    Verdict,
    judge,
)
from app.domain.recovery.models import RecoveryChannel
from app.domain.recovery.original_order import PageAnswer, address_token
from app.integrations.razorpay.orders import RazorpayOrder, RazorpayOrderPayment
from app.reconciliation import Verdict as MoneyVerdict
from app.services.collect_guard_service import (
    CollectGuard,
    PurchaseName,
    Question,
    QuestionsInMemory,
    StoredFacts,
)
from app.services.customer_message_service import (
    MAY_BE_A_STOP,
    MessageConflictError,
    MessageFinding,
    resolve_customer_message,
)
from app.services.payment_promise_service import PromiseConflictError
from app.services.payment_promise_store import load_promise_hold
from app.services.payment_truth_reconciliation import reconcile_payment_truth_batch
from app.services.promise_runtime import consider_message, promises_of
from app.services.purchase_ending_effects import withdraw_reported_recoveries
from app.services.purchase_ending_service import look_for_late_payments
from app.services.purchase_report_store import StoredReports
from app.services.recovery_dashboard_service import (
    LedgerEntryType,
    LedgerPurchase,
    list_ledger_purchases,
)
from app.services.recovery_outcome_batch import record_double_payments, settle_recovery_refunds
from app.services.recovery_receipt_service import issue_due_receipts
from tests.money_check import codes, no_difference
from tests.test_collect_guard_integration import ALWAYS
from tests.test_customer_message_integration import say
from tests.test_ended_and_held_recoveries_integration import tell
from tests.test_order_registration_integration import Orders, register
from tests.test_original_order_recovery_integration import (
    ADDRESS_KEY,
    SHOP_SECRET,
    SHOP_URL,
    OriginalOrderRules,
    World,
    signed,
)
from tests.test_purchase_recovery_integration import (
    AMOUNT,
    KEY,
    Shop,
    at,
    mark_orders_checked,
    shop,
)
from tests.test_random_event_sequences_integration import Story
from tests.test_refund_finality_integration import process, store_refund
from tests.test_safe_core_integration import second_order, shop_number

__all__ = ["shop"]

SEEDS = tuple(range(60))
STEPS = 45
NEW_AMOUNT = AMOUNT - 100
PROMISE, STOP = "I will pay tomorrow", "Stop messaging me"
WORDS = {PROMISE: 8, STOP: 1, "I have already paid": 1}
# What the raw events alone cannot settle. Each one is a known limit with its number.
KNOWN_LIMITS = {
    "newest_answer_may_be_old",  # T-173
    "way_of_payment_not_in_events",  # T-137
    "link_payment_not_in_events",  # T-137
}
# Every new kind of step has to happen this often in all stories together, or they prove nothing.
AT_LEAST = 20
PAID_ON_THE_ORIGINAL_ORDER = 4
NEW_STEPS = (
    "paid on the original order",
    "ended by the shop",
    "new amount",
    "promise decided",
    "another agent asked",
    "part refunded",
    "refund started",
    "refund failed",
)
HAPPENED: Counter[str] = Counter()
PLAYED: set[int] = set()


@pytest_asyncio.fixture(autouse=True)
async def nothing_stays(shop: Shop) -> AsyncIterator[None]:
    """Receipts and counted uses. The shop of the tests does not remove them. What a shop reported
    stays: the database lets nobody delete it, and it names this shop only."""
    yield
    async with shop.sessions.begin() as session:
        purchases = select(cast_to_text(Purchase.id, String)).where(
            Purchase.provider_reference.contains(shop.order_id[-20:])
        )
        for rows in (
            delete(RecoveryReceipt).where(RecoveryReceipt.account_id == shop.account_id),
            delete(CustomerMessageUsage).where(
                or_(
                    CustomerMessageUsage.subject == shop.account_id,
                    CustomerMessageUsage.subject.in_(purchases),
                )
            ),
        ):
            await session.execute(rows)


@dataclass
class Refund:
    name: str
    amount: int
    made: float
    state: str = "created"
    last: float = 0


@dataclass
class Books(Orders):
    """What is true at Razorpay. Its answers are always current; its events may come late."""

    # Razorpay does not document whether the total rises when a refund is made or when it is
    # processed. Each story takes one of the two.
    early: bool = False
    made: dict[str, dict[str, Any]] = field(default_factory=dict)
    refunds: dict[str, Refund] = field(default_factory=dict)

    # What Razorpay says about each order for the shop: its own number, if the shop gave one.
    notes: dict[str, str] = field(default_factory=dict)

    def note(self, name: str, order_id: str, status: str, amount: int, minute: float) -> float:
        """What happens to one payment has an order in time. Its events may still come in any."""
        if order_id not in self.orders:
            notes = {} if name.startswith("link") else self.notes
            self.create(order_id, amount=amount, amount_due=amount, notes=notes)
        found = self.made.setdefault(
            name, {"order": order_id, "status": status, "amount": amount, "at": minute, "words": {}}
        )
        better, words = ["failed", "authorized", "captured"], found["words"]
        if status not in words:
            words[status] = max(minute, *words.values()) if words else minute
            found["status"] = max(found["status"], status, key=better.index)
        # Told before: the same word again, with the same time.
        return cast(float, words[status])

    def of(self, name: str, *states: str) -> int:
        return sum(r.amount for r in self.refunds.values() if r.name == name and r.state in states)

    def total(self, name: str) -> int:
        return self.of(name, "processed", *(["created"] if self.early else []))

    def entity(self, name: str) -> dict[str, Any]:
        found, total = self.made[name], self.total(name)
        return {
            "id": self.shop.payment_id(name),
            "amount": found["amount"],
            "currency": "INR",
            "status": "refunded" if total == found["amount"] else found["status"],
            "amount_refunded": total,
            "order_id": found["order"],
            "method": "upi",
            "created_at": int(at(found["at"]).timestamp()),
            "error_code": "BAD_REQUEST_ERROR" if found["status"] == "failed" else None,
            "error_reason": "incorrect_pin" if found["status"] == "failed" else None,
        }

    async def fetch_order(self, order_id: str) -> RazorpayOrder:
        if order_id in self.orders:
            mine = [item for item in self.made.values() if item["order"] == order_id]
            paid = max((item["amount"] for item in mine if item["status"] == "captured"), default=0)
            self.orders[order_id] |= {
                "amount_paid": paid,
                "amount_due": self.orders[order_id]["amount"] - paid,
                "status": "paid" if paid else "attempted" if mine else "created",
                "attempts": len(mine),
            }
        return await super().fetch_order(order_id)

    async def fetch_order_payments(self, order_id: str) -> tuple[RazorpayOrderPayment, ...]:
        self.asked.append(f"payments {order_id}")
        return tuple(
            RazorpayOrderPayment.model_validate(self.entity(name))
            for name, item in self.made.items()
            if item["order"] == order_id
        )

    async def fetch_payment_customer(self, payment_id: str) -> Any:
        return type("Customer", (), {"email": None, "contact": "+919999999999"})()


@dataclass(kw_only=True)
class WiderStory(Story):
    world: World
    books: Books
    happened: Counter[str] = field(default_factory=Counter)
    on_the_way: list[Callable[[], Awaitable[None]]] = field(default_factory=list)
    questions: QuestionsInMemory = field(default_factory=QuestionsInMemory)
    registered: set[str] = field(default_factory=set)
    # Orders whose purchase nobody may be asked to pay any more, and why. The product knows it.
    closed: dict[str, str] = field(default_factory=dict)
    sequence: int = 0
    all_answer: bool = False
    # "f" and "s": two orders of one purchase, "n": a third one with the new amount.
    orders: str = "fs"

    async def run(self, event: Callable[[], Awaitable[None]]) -> None:
        try:
            await super().run(event)
        except ExceptionGroup as errors:
            # The ledger worker collects its errors. A deadlock among them ends one row of this
            # round, and the next round writes it (T-177). Anything else is a fault.
            if errors.split(lambda error: "deadlock" in str(error).casefold())[1] is not None:
                raise
            self.happened["deadlock in the ledger worker"] += 1
            self.log.append("  deadlock, the next round writes the row")
            await self.run(event)

    # --- Orders and payments. ---

    @property
    def third(self) -> str:
        return f"order_third_{self.shop.order_id[-20:]}"

    def order_of(self, name: str) -> str | None:
        return self.third if name.startswith("n") else super().order_of(name)

    def new_name(self, order: str | None = None) -> str:
        return super().new_name(
            order or self.rng.choice(self.orders + "nn" * (self.third in self.registered))
        )

    async def now_or_later(self, arrives: Callable[[], Awaitable[None]]) -> None:
        if self.rng.random() < 0.15:
            self.on_the_way.append(arrives)
            self.happened["event came late"] += 1
        else:
            await arrives()

    async def payment(self, status: str, name: str | None = None, *, now: bool = False) -> None:
        name = name or self.new_name()
        order_id = self.order_of(name) or self.shop.order_id
        amount = NEW_AMOUNT if name.startswith("n") else AMOUNT
        # It may have happened a little while ago, but never before our own page was opened.
        when = self.minute if now else max(0.0, self.minute - self.rng.choice([0, 0, 1, 5]))
        when = self.books.note(name, order_id, status, amount, when)
        extra: dict[str, object] = {"amount": amount}
        if self.number_known:
            extra |= shop_number(self.shop)

        async def arrives() -> None:
            await self.shop.webhook(name, status, when, order_id=order_id, extra=extra)
            if status == "captured":
                self.closed.setdefault(order_id, "paid")

        await self.now_or_later(arrives)

    async def is_repeated(self) -> None:
        failed = [name for name, item in self.books.made.items() if "failed" in item["words"]]
        await self.payment("failed", self.rng.choice(failed))

    async def late_events_arrive(self) -> None:
        waiting, self.on_the_way = self.on_the_way, []
        self.rng.shuffle(waiting)
        for arrives in waiting:
            await arrives()

    async def register(self, order_id: str, amount: int = AMOUNT) -> None:
        if order_id not in self.registered:
            self.registered.add(order_id)
            self.books.create(order_id, amount=amount, amount_due=amount, notes=self.books.notes)
            await register(self.shop, order_id, self.minute, amount=amount)
            await self.books.check(self.minute)

    async def second_order_is_registered(self) -> None:
        if any(name.startswith("s") for name in self.names):
            await self.register(second_order(self.shop))

    async def orders_are_checked(self) -> None:
        await self.books.check(self.minute)

    async def customer_pays_the_link(self) -> None:
        payable = [link for link in self.shop.links.links.values() if link["status"] == "created"]
        if not payable or self.rng.random() < 0.3:
            return
        link = self.rng.choice(payable)
        name = f"link{link['id'][-6:]}"
        order_id = f"order_{name}_{self.shop.order_id[-20:]}"
        self.books.note(name, order_id, "captured", link["amount"], self.minute)
        link |= {
            "status": "paid",
            "amount_paid": link["amount"],
            "payments": [{"payment_id": self.shop.payment_id(name), "status": "captured"}],
        }
        self.happened["paid on a link"] += 1
        minute = self.minute

        async def arrives() -> None:
            await self.shop.webhook(
                name, "captured", minute, order_id=order_id, extra={"amount": link["amount"]}
            )

        await self.now_or_later(arrives)

    async def customer_opens_the_address(self) -> None:
        async with self.shop.sessions() as session:
            live = (
                await session.scalars(
                    select(ResumeSession).where(
                        ResumeSession.account_id == self.shop.account_id,
                        ResumeSession.state.in_(LIVE_ADDRESS_STATES),
                    )
                )
            ).all()
        if not live:
            return
        address, desk = self.rng.choice(live), self.world.desk
        token, minute = address_token(ADDRESS_KEY, address.id), self.minute
        page = await desk.open(token, providers=self.world.providers, clock=lambda: at(minute))
        self.happened[f"address says {page.answer}"] += 1
        if page.answer is not PageAnswer.OPEN:
            return
        order_id = address.provider_order_id
        letters = {self.shop.order_id: "f", second_order(self.shop): "s", self.third: "n"}
        name = self.new_name(letters[order_id])
        if self.rng.random() < 0.2:
            await self.payment("failed", name, now=True)
            return
        payment_id = self.shop.payment_id(name)

        async def browser() -> None:
            await desk.report(
                token,
                payment_id=payment_id,
                signature=signed(order_id, payment_id),
                now=at(minute),
            )

        # The browser and the event race. Sometimes the customer closes the page too early.
        ways = [browser, lambda: self.payment("captured", name, now=True)]
        self.rng.shuffle(ways)
        for way in ways:
            if way is not browser or self.rng.random() < 0.8:
                await way()
        self.happened["paid on the original order"] += 1

    # --- The shop. ---

    async def tells(self, status: str, **more: Any) -> None:
        self.sequence += 1
        await tell(self.shop, status, self.minute, self.sequence, **more)

    async def shop_ends_the_purchase(self) -> None:
        if self.registered and self.rng.random() < 0.5:
            await self.is_ended(self.shop.order_id)

    async def is_ended(self, order_id: str) -> None:
        # The shop speaks about its purchase, so it means every order of it.
        known = set(self.registered)
        await self.tells(self.rng.choice(["cancelled", "expired"]))
        for order_id in known:
            self.closed.setdefault(order_id, "ended by the shop")
        self.happened["ended by the shop"] += 1

    async def is_paid(self, order_id: str) -> None:
        letters = {self.shop.order_id: "f", second_order(self.shop): "s", self.third: "n"}
        await self.payment("captured", self.new_name(letters[order_id]))
        await self.late_events_arrive()

    async def shop_names_a_new_amount(self) -> None:
        if not self.registered or self.rng.random() < 0.2:
            return
        amount = self.rng.choice([NEW_AMOUNT, NEW_AMOUNT, AMOUNT])
        await self.tells("amount_changed", amount_minor=amount, currency="INR")
        if amount == NEW_AMOUNT:
            await self.register(self.third, NEW_AMOUNT)
        self.happened["new amount"] += 1

    # --- The customer writes, and a person reads. ---

    async def customer_writes(self) -> None:
        roots = await self.roots()
        if not roots or self.rng.random() < 0.4:
            return
        order_id = self.rng.choice(sorted(roots))
        await self.writes(order_id, self.rng.choices(list(WORDS), list(WORDS.values()))[0])

    async def is_stopped(self, order_id: str) -> None:
        await self.writes(order_id, STOP)

    async def writes(self, order_id: str, words: str) -> None:
        message = await say(self.shop, words, self.minute, order_id=order_id)
        if words == STOP:
            assert message.contact_stopped
            self.closed.setdefault(order_id, "stopped by the customer")
            self.happened["stopped"] += 1
        await consider_message(
            self.shop.sessions,
            settings=get_settings(),
            message_id=message.message_id,
            now=at(self.minute),
        )

    async def person_reads(self) -> None:
        mine = {"account_id": self.shop.account_id}
        promises = promises_of(self.shop.sessions, get_settings())
        async with self.shop.sessions() as session:
            waiting = (
                await session.scalars(
                    select(PaymentPromiseRecord)
                    .filter_by(**mine, state="needs_person")
                    .order_by(PaymentPromiseRecord.created_at)
                )
            ).all()
            unread = [
                message
                for message in await session.scalars(
                    select(CustomerMessage).filter_by(**mine, resolved_at=None)
                )
                if message.review_reasons
            ]
        for promise in waiting:
            day = promise.day if self.rng.random() < 0.5 else None
            try:
                await promises.decide(
                    promise.promise_id,
                    **mine,
                    expected_version=promise.version,
                    day=day,
                    operator_id="asha",
                    now=at(self.minute),
                )
            except PromiseConflictError:
                continue  # Somebody else was faster.
            self.happened["promise decided"] += 1
        for message in unread:
            with suppress(MessageConflictError):  # Another person was faster.
                async with self.shop.sessions.begin() as session:
                    await resolve_customer_message(
                        session,
                        message_id=message.id,
                        operator_id="asha",
                        reason="Random story",
                        resolved_at=at(self.minute),
                        finding=MessageFinding.HARMLESS
                        if set(message.review_reasons) & set(MAY_BE_A_STOP)
                        else None,
                    )

    # --- Another agent. ---

    async def another_agent_asks(self) -> None:
        roots = await self.roots()
        if not roots:
            return
        if self.rng.random() < 0.5:
            # The workers were faster than the agent.
            await self.razorpay_is_asked()
            await self.opens_cases()
        order_id = self.rng.choice(sorted(roots))
        answer = await self.ask(order_id, self.questions)
        if answer.verdict is not Verdict.ALLOW:
            return
        # Nothing spoke against it. Now the purchase ends, and an agent that never asked before
        # comes. The rule about repeated questions cannot help: only the end itself can say no.
        ends = [self.is_stopped, self.is_paid]
        if order_id in self.registered:
            ends.append(self.is_ended)
        await self.rng.choice(ends)(order_id)
        self.happened["ended right after an allow"] += 1
        answer = await self.ask(order_id, QuestionsInMemory())
        assert answer.verdict is Verdict.DENY, answer.reason

    async def ask(self, order_id: str, questions: QuestionsInMemory) -> GuardAnswer:
        roots, closed = await self.roots(), await self.closed_roots()
        minute, action = self.minute, self.rng.choice(list(IntendedAction))
        facts = StoredFacts(
            self.shop.sessions,
            clock=lambda: at(minute),
            contact_key=KEY,
            original_order=self.world.rules,
            approval_threshold_minor=1_000_000,
            promise_hold=load_promise_hold,
        )
        answer = await CollectGuard(facts, questions, clock=lambda: at(minute), hours=ALWAYS).ask(
            Question(
                self.shop.account_id,
                "another agent",
                PurchaseName(order_id),
                action,
                RecoveryChannel.SMS if action.reaches_the_customer else None,
            )
        )
        self.happened["another agent asked"] += 1
        self.happened[f"guard says {answer.verdict}: {answer.reason}"] += 1
        self.log.append(f"  {action} for {order_id[:12]}: {answer.verdict}, {answer.reason}")
        self.log.append(f"    {answer.details}")
        if roots[order_id] in closed:
            self.happened["another agent asked after the end"] += 1
            assert answer.verdict is not Verdict.ALLOW, closed[roots[order_id]]
        return answer

    # --- Money goes back. ---

    async def refund_event(self, refund_id: str, state: str) -> None:
        refund, minute = self.books.refunds[refund_id], self.minute
        refund.state, refund.last = state, minute
        payment = self.books.entity(refund.name)

        async def arrives() -> None:
            event_id = await store_refund(
                self.shop,
                refund.name,
                state,
                minute,
                amount=refund.amount,
                refund_id=refund_id,
                made=refund.made,
                told=payment["amount_refunded"],
                order_id=payment["order_id"],
                payment_changes={key: payment[key] for key in ("amount", "status", "created_at")},
            )
            await process(self.shop, event_id, max(minute, self.minute))

        await self.now_or_later(arrives)

    async def give_back(self, state: str, *, whole: bool) -> None:
        left = {
            name: item["amount"] - self.books.of(name, "created", "processed")
            for name, item in self.books.made.items()
            if item["status"] == "captured"
        }
        left = {name: amount for name, amount in left.items() if amount > 0}
        if not left:
            return
        name = self.rng.choice(sorted(left))
        amount = left[name] if whole else min(left[name], self.rng.choice([100, 2_468, 100_000]))
        refund_id = f"r{len(self.books.refunds)}"
        self.books.refunds[refund_id] = Refund(name, amount, self.minute)
        await self.refund_event(refund_id, state)
        kind = "started" if state == "created" else "whole" if whole else "part"
        self.happened["refund started" if kind == "started" else f"{kind} refunded"] += 1

    async def refunds(self) -> None:
        if self.rng.random() < 0.3:
            await self.give_back("processed", whole=True)

    async def a_part_goes_back(self) -> None:
        await self.give_back("processed", whole=False)

    async def a_refund_starts(self) -> None:
        await self.give_back("created", whole=self.rng.random() < 0.4)

    async def a_refund_ends(self) -> None:
        await self.move_a_refund(("created",), "processed")

    async def a_refund_fails(self) -> None:
        # Razorpay can also say "failed" after "processed".
        await self.move_a_refund(("created", "processed"), "failed")

    async def move_a_refund(self, before: tuple[str, ...], state: str) -> None:
        # Two words about one refund in the same second exclude each other. That is another story.
        found = [
            name
            for name, refund in self.books.refunds.items()
            if refund.state in before and refund.last < self.minute - 0.05
        ]
        if found:
            await self.refund_event(self.rng.choice(found), state)
            self.happened[f"refund {state}"] += 1

    # --- The workers of the product. ---

    async def intake(self) -> None:
        await mark_orders_checked(self.shop)
        threshold = self.rng.choice([1, 1_000_000, 1_000_000])
        await self.world.intake(self.minute, approval_threshold_minor=threshold)

    async def razorpay_is_asked(self) -> None:
        """The real worker reads our payments at Razorpay again and stores the answers."""
        await reconcile_payment_truth_batch(
            self.shop.sessions,
            provider=cast(Any, self.books),
            reference_time=at(self.minute),
            batch_size=100,
            payment_attempt_ids=[payment.id for payment in await self.rows(PaymentAttempt)],
            own_account_id=self.shop.account_id,
        )

    async def opens_cases(self) -> None:
        await super().opens_cases()
        purchase = await self.shop.purchase()
        async with self.shop.sessions.begin() as session:
            # As the intake does once it has read the permission in the shop's order.
            await session.execute(
                update(RecoveryCase)
                .where(RecoveryCase.purchase_id == (purchase.joined_into_id or purchase.id))
                .values(customer_contact_allowed=True)
            )

    async def link_worker(self) -> None:
        await self.world.execute(self.minute)

    async def shop_is_told(self) -> None:
        answers = ["confirm"] if self.all_answer else ["confirm", "confirm", "confirm", "silent"]
        self.world.server.mode = self.rng.choice(answers)
        await self.world.deliver(self.minute)

    async def addresses(self) -> None:
        await self.world.look(self.minute)

    async def endings(self) -> None:
        await withdraw_reported_recoveries(self.shop.sessions, now=at(self.minute))
        async with self.shop.sessions.begin() as session:
            look = await look_for_late_payments(
                session, store=StoredReports(session), now=at(self.minute)
            )
        assert look.failed == 0

    async def ledger_and_receipts(self) -> None:
        now = {"reference_time": at(self.minute), "batch_size": 100}
        await settle_recovery_refunds(self.shop.sessions, **cast(Any, now))
        await record_double_payments(self.shop.sessions, **cast(Any, now))
        await issue_due_receipts(self.shop.sessions, **cast(Any, now))

    # --- What must hold. ---

    async def roots(self) -> dict[str, UUID]:
        """Every order the product knows, and the purchase it belongs to."""
        async with self.shop.sessions() as session:
            found = await session.execute(
                select(
                    Purchase.provider_reference, func.coalesce(Purchase.joined_into_id, Purchase.id)
                ).where(
                    Purchase.provider_reference.in_(
                        [self.shop.order_id, second_order(self.shop), self.third]
                    )
                )
            )
            return {name: root for name, root in found}

    async def closed_roots(self) -> dict[UUID, str]:
        roots = await self.roots()
        return {roots[name]: why for name, why in self.closed.items() if name in roots}

    async def contacts(self) -> dict[object, UUID]:
        """Every step towards the customer that has left us: a letter of the shop, a link."""
        async with self.shop.sessions() as session:
            root = func.coalesce(Purchase.joined_into_id, Purchase.id)
            letters = await session.execute(
                select(MerchantDelivery.id, root)
                .join(ResumeSession, ResumeSession.id == MerchantDelivery.resume_session_id)
                .join(RecoveryCase, RecoveryCase.id == ResumeSession.recovery_case_id)
                .join(Purchase, Purchase.id == RecoveryCase.purchase_id)
                .where(
                    MerchantDelivery.account_id == self.shop.account_id,
                    MerchantDelivery.kind == DeliveryKind.INTENT.value,
                    MerchantDelivery.status.in_(["sending", "confirmed"]),
                )
            )
            links = await session.execute(
                select(RecoveryAction.provider_action_id, root)
                .join(RecoveryCase, RecoveryCase.id == RecoveryAction.recovery_case_id)
                .join(Purchase, Purchase.id == RecoveryCase.purchase_id)
                .join(PaymentAttempt, PaymentAttempt.id == RecoveryCase.payment_attempt_id)
                .where(
                    PaymentAttempt.account_id == self.shop.account_id,
                    RecoveryAction.provider_action_id.is_not(None),
                )
            )
            return {name: found for name, found in [*letters, *links]}

    async def credits(self) -> list[RecoveryCredit]:
        ours = [self.shop.payment_id(name) for name in self.books.made]
        async with self.shop.sessions() as session:
            return list(
                await session.scalars(
                    select(RecoveryCredit).where(RecoveryCredit.provider_payment_id.in_(ours))
                )
            )

    async def ledger(self) -> list[LedgerPurchase]:
        """What was recovered, and beside it what was only paid while our address was open."""
        mine = {purchase.id for purchase in await self.rows(Purchase)}
        async with self.shop.sessions() as session:
            return [
                row
                for entry in (LedgerEntryType.RECOVERED, LedgerEntryType.PAID_WHILE_ADDRESS_OPEN)
                for row in await list_ledger_purchases(
                    session, currency="INR", entry=entry, limit=1000
                )
                if row.purchase_id in mine
            ]

    async def paid_another_way(self) -> set[UUID | None]:
        return {
            credit.recovery_case_id
            for credit in await self.credits()
            if credit.route == "original_order"
        }

    async def check(self) -> None:
        await super().check()
        names = {self.shop.payment_id(name): name for name in self.books.made}
        credits = await self.credits()
        roots = [credit.purchase_id for credit in credits]
        assert len(roots) == len(set(roots)), "one purchase is credited twice"
        in_ledger = [row.purchase_id for row in await self.ledger()]
        assert len(in_ledger) == len(set(in_ledger)), "one purchase stands in the ledger twice"
        for credit in credits:
            truth = self.books.made[names[credit.provider_payment_id]]
            assert truth["status"] == "captured", "a credit for money that never came"
            assert credit.amount_minor == truth["amount"]

    async def check_no_contact_after(
        self, closed: dict[UUID, str], before: dict[object, UUID]
    ) -> None:
        """No step towards the customer leaves in a step that began after the end was known."""
        for name, root in (await self.contacts()).items():
            assert name in before or root not in closed, f"contact after: {closed[root]}"

    async def check_nothing_is_left_to_pay(self) -> None:
        """After the workers catch up, no ended purchase has an address that opens Checkout, or a
        link that can be paid."""
        closed = await self.closed_roots()
        async with self.shop.sessions() as session:
            open_ones = await session.scalars(
                select(func.coalesce(Purchase.joined_into_id, Purchase.id))
                .join(RecoveryCase, RecoveryCase.purchase_id == Purchase.id)
                .join(ResumeSession, ResumeSession.recovery_case_id == RecoveryCase.id)
                .where(
                    ResumeSession.account_id == self.shop.account_id,
                    ResumeSession.state.in_(LIVE_ADDRESS_STATES),
                )
            )
            assert not closed.keys() & set(open_ones)
            payable = {
                name for name, link in self.shop.links.links.items() if link["status"] == "created"
            }
            owners = await session.scalars(
                select(func.coalesce(Purchase.joined_into_id, Purchase.id))
                .join(RecoveryCase, RecoveryCase.purchase_id == Purchase.id)
                .join(RecoveryAction, RecoveryAction.recovery_case_id == RecoveryCase.id)
                .where(RecoveryAction.provider_action_id.in_(payable))
            )
            left = [closed[root] for root in owners if root in closed]
            assert not left, f"a link can still be paid: {left}"

    async def check_the_money(self) -> None:
        """All events are there and the workers are done. Now our records must be the truth."""
        stored_ones = {
            payment.provider_payment_id.split("_")[1]: payment
            for payment in await self.rows(PaymentAttempt)
        }
        assert stored_ones.keys() == self.books.made.keys()
        for name, payment in stored_ones.items():
            truth = self.books.made[name]
            if truth["status"] != "captured":
                continue
            stored = (
                payment.current_state in {"captured", "refunded"},
                payment.amount_refunded_minor,
                payment.refund_started_minor,
                payment.refund_unclear_minor,
            )
            said = (True, self.books.of(name, "processed"), self.books.of(name, "created"), 0)
            assert stored == said, f"{name}: stored {stored}, true {said}"
        paid_by = {item.id: item.paid_provider_payment_id for item in await self.rows(Purchase)}
        names = {self.shop.payment_id(name): name for name in self.books.made}
        for row in await self.ledger():
            name = names[str(paid_by[row.purchase_id])]
            kept = self.books.made[name]["amount"] - self.books.of(name, "processed")
            assert row.amount_minor == kept, f"{name}: ledger {row.amount_minor}, true {kept}"
            self.happened["purchase in the ledger"] += 1
        checks = await no_difference(self.shop, self.minute)
        doubts = codes(checks, MoneyVerdict.CANNOT_BE_CHECKED)
        if "no_events_of_this_purchase" in doubts:
            # An order that the shop made and nobody tried to pay. There is nothing to calculate.
            tried = {item["order"] for item in self.books.made.values()}
            for check in checks:
                if "no_events_of_this_purchase" in codes([check]):
                    assert check.reference not in tried
            doubts.remove("no_events_of_this_purchase")
        assert doubts <= KNOWN_LIMITS, doubts - KNOWN_LIMITS
        for check in checks:
            self.happened[f"money {check.verdict}"] += 1
        for doubt in doubts:
            self.happened[f"limit {doubt}"] += 1


def events_of(story: WiderStory) -> dict[Callable[[], Awaitable[None]], int]:
    return {
        story.fails: 3,
        story.succeeds: 1,
        story.succeeds_late: 1,
        story.is_repeated: 1,
        story.late_events_arrive: 2,
        story.second_order_is_registered: 1,
        story.orders_are_checked: 2,
        story.razorpay_is_asked: 7,
        story.customer_opens_the_address: 16,
        story.customer_pays_the_link: 6,
        story.shop_ends_the_purchase: 1,
        story.shop_names_a_new_amount: 2,
        story.customer_writes: 6,
        story.person_reads: 3,
        story.another_agent_asks: 6,
        story.refunds: 1,
        story.a_part_goes_back: 2,
        story.a_refund_starts: 3,
        story.a_refund_ends: 2,
        story.a_refund_fails: 4,
        story.intake: 6,
        story.approves: 3,
        story.link_worker: 5,
        story.link_worker_crashes: 1,
        story.loses_the_next_answer: 1,
        story.search_breaks_or_heals: 1,
        story.person_checks_the_link: 1,
        story.guard: 3,
        story.outcomes: 2,
        story.shop_is_told: 6,
        story.addresses: 2,
        story.endings: 3,
        story.ledger_and_receipts: 2,
        story.shop_number_is_learned: 1,
        story.stop_switch: 1,
    }


async def begin(shop: Shop, seed: int) -> WiderStory:
    rng = random.Random(seed)
    books = Books(shop, early=rng.random() < 0.5)
    rules = OriginalOrderRules(
        # A third of the shops only use links.
        account_id=shop.account_id if rng.random() < 0.7 else "another_shop",
        shop_name="Example Shop",
        shop_url=SHOP_URL,
        page_url="https://pay.example",
        lifetime=timedelta(minutes=60),
        link_fallback=True,
        address_key=ADDRESS_KEY,
        shop_secret=SHOP_SECRET,
    )
    world = World(shop, rules, cast(Any, books))
    story = WiderStory(shop, rng, number_known=rng.random() < 0.6, world=world, books=books)
    # With two open orders nobody else may ask for money. So half of the stories have one.
    story.orders = rng.choice(["f", "fs"])
    if story.number_known:
        books.notes = cast(Any, shop_number(shop)["notes"])
    if rng.random() < 0.85:
        await story.register(shop.order_id)
    for order in rng.choice({"f": ["f"], "fs": ["f", "fs"]}[story.orders]):
        await story.payment("failed", story.new_name(order))
        await story.late_events_arrive()
    await shop.allow_contact()
    story.minute = 2
    first: tuple[Callable[[], Awaitable[None]], ...]
    if rng.random() < 0.8:
        first = (story.intake, story.approves, story.link_worker, story.shop_is_told)
    else:
        # Another agent is faster than our own recovery.
        first = (story.opens_cases, story.razorpay_is_asked, story.another_agent_asks)
    for event in first:
        await story.run(event)
    # Left to chance alone, these would happen in too few stories.
    if rng.random() < 0.3:
        await story.writes(shop.order_id, PROMISE)
    story.minute += rng.choice([1, 5, 20])
    if world.rules.account_id == shop.account_id and rng.random() < 0.9:
        await story.run(story.customer_opens_the_address)
    elif story.registered and rng.random() < 0.6:
        await story.is_ended(shop.order_id)
    return story


async def play(story: WiderStory, steps: int = STEPS) -> None:
    events, rng = events_of(story), story.rng
    for _ in range(steps):
        story.minute += rng.choice([0, 0.1, 0.6, 2, 5, 12])
        together = rng.choices(list(events), list(events.values()), k=rng.choice([1, 1, 2]))
        story.log.append(
            f"{story.minute:.1f} min: " + " + ".join(event.__name__ for event in together)
        )
        closed, before = await story.closed_roots(), await story.contacts()
        results = await asyncio.gather(
            *(story.run(event) for event in together), return_exceptions=True
        )
        for result in results:
            if isinstance(result, BaseException):
                raise result
        await story.check()
        await story.check_no_contact_after(closed, before)


async def come_to_an_end(story: WiderStory) -> None:
    """Everything that was on its way arrives, everybody answers again, and the workers catch up."""
    links, story.all_answer = story.shop.links, True
    links.lose_next_create_answer = links.lose_next_create_request = False
    links.search_fails = links.search_is_blind = False
    await story.late_events_arrive()
    if story.number_known or story.rng.random() < 0.5:
        await story.shop_number_is_learned()
    # Six hours. An address lives for one.
    for _ in range(6):
        story.minute += 60
        for event in (
            story.orders_are_checked,
            story.razorpay_is_asked,
            story.endings,
            story.guard,
            story.link_worker,
            story.addresses,
            story.outcomes,
            story.ledger_and_receipts,
            story.shop_is_told,
        ):
            await story.run(event)
    await story.check()
    await story.check_nothing_payable_is_left()
    await story.check_nothing_is_left_to_pay()
    await story.check_the_money()


@pytest.mark.asyncio
@pytest.mark.parametrize("seed", SEEDS)
async def test_no_wider_story_breaks_a_rule(shop: Shop, seed: int) -> None:
    story = await begin(shop, seed)
    try:
        await play(story)
        await come_to_an_end(story)
    except Exception:
        print("\n".join(story.log))
        raise
    HAPPENED.update(story.happened)
    PLAYED.add(seed)


@pytest.mark.asyncio
async def test_the_new_checks_can_fail(shop: Shop, monkeypatch: pytest.MonkeyPatch) -> None:
    """A story checker that accepts anything would prove nothing. Each fault is planted alone."""
    story = await begin(shop, seed=PAID_ON_THE_ORIGINAL_ORDER)
    await play(story)
    await come_to_an_end(story)
    credit, closed = (await story.credits())[0], await story.closed_roots()
    assert await story.ledger()
    assert credit.purchase_id in closed

    # 1. A letter or a link that leaves after the end.
    assert await story.contacts()
    with pytest.raises(AssertionError, match="contact after"):
        await story.check_no_contact_after(closed, {})

    # 2. A second credit for the same purchase. 3. One with a wrong amount.
    columns = [column.key for column in RecoveryCredit.__table__.columns]
    copy = RecoveryCredit(**{key: getattr(credit, key) for key in columns})
    copy.id, copy.provider_payment_id = uuid4(), f"pay_twin_{shop.order_id[-20:]}"
    story.books.note("twin", shop.order_id, "captured", AMOUNT, 0)
    monkeypatch.setattr(story, "credits", lambda: _soon([credit, copy]))
    with pytest.raises(AssertionError, match="credited twice"):
        await story.check()
    del story.books.made["twin"]
    copy.provider_payment_id, copy.amount_minor = credit.provider_payment_id, AMOUNT - 1
    monkeypatch.setattr(story, "credits", lambda: _soon([copy]))
    with pytest.raises(AssertionError):
        await story.check()
    monkeypatch.undo()

    # 4. Money that went back, and our record does not know it.
    paid = next(name for name, item in story.books.made.items() if item["status"] == "captured")
    await story.check_the_money()
    story.books.refunds["unknown"] = Refund(paid, 1, 0, "processed")
    with pytest.raises(AssertionError, match="stored"):
        await story.check_the_money()
    del story.books.refunds["unknown"]

    # 5. A ledger that names another amount than the payment had.
    story.books.made[paid]["amount"] += 1
    with pytest.raises(AssertionError, match="ledger"):
        await story.check_the_money()
    story.books.made[paid]["amount"] -= 1
    await story.check_the_money()

    # 6. An address that still opens Checkout. The database itself refuses to reopen a paid one,
    # so here "paid" is read as open.
    await story.check_nothing_is_left_to_pay()
    monkeypatch.setattr(f"{__name__}.LIVE_ADDRESS_STATES", ("paid",))
    with pytest.raises(AssertionError):
        await story.check_nothing_is_left_to_pay()

    # 7. A guard that allows everything.
    def allows(facts: GuardFacts, action: IntendedAction, *, now: Any, **more: Any) -> GuardAnswer:
        return replace(
            judge(facts, action, now=now, **more),
            verdict=Verdict.ALLOW,
            reason=GuardReason.NOTHING_AGAINST_IT,
            details=(),
            try_again_at=None,
            route=SafeRoute(facts.order_ids[0]),
        )

    monkeypatch.setattr("app.services.collect_guard_service.judge", allows)
    with pytest.raises(AssertionError):
        await story.ask(shop.order_id, QuestionsInMemory())


async def _soon(value: Any) -> Any:
    return value


def test_every_new_step_really_happened(request: pytest.FixtureRequest) -> None:
    """The numbers are counted, not assumed. This test runs behind the stories."""
    name = test_no_wider_story_breaks_a_rule.__name__
    chosen = {
        cast(Any, item).callspec.params["seed"]
        for item in request.session.items
        if getattr(item, "originalname", None) == name
    }
    if chosen != set(SEEDS):
        pytest.skip("Only some of the stories were chosen, so there is nothing to count")
    assert set(SEEDS) == PLAYED, "a story did not come to its end"
    print("\n".join(f"{number:5} {what}" for what, number in sorted(HAPPENED.items())))
    seldom = {step: HAPPENED[step] for step in NEW_STEPS if HAPPENED[step] < AT_LEAST}
    assert not seldom
    assert HAPPENED["another agent asked after the end"] >= AT_LEAST
    assert HAPPENED["ended right after an allow"] > 0
