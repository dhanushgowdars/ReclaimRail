"""The simulated shop, its customers, Razorpay and the clock.

Days pass in seconds because time jumps from one event to the next. Everything that
happens is written to `log`; scores are computed from that log alone. There is no
network code here.
"""

import heapq
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from itertools import count
from typing import Any, Final

from app.simulation.assumptions import DEFAULT_ASSUMPTIONS, Assumptions
from app.simulation.luck import Luck
from app.simulation.purchases import (
    ARRIVAL_MINUTES,
    CLEAR_ERRORS,
    PurchaseSet,
    SimulatedPurchase,
)
from app.simulation.tools import (
    AnswerLostError,
    Approach,
    LinkView,
    PaymentView,
    ProcessDiedError,
    ReferenceAlreadyUsedError,
    RequestRefusedError,
    Webhook,
)

# Far in the future, so simulated times can never be confused with real ones and
# database clocks never run ahead of them. 18:30 UTC is midnight in India.
SIMULATION_START: Final = datetime(2040, 1, 1, 18, 30, tzinfo=UTC)
SIMULATION_ACCOUNT: Final = "acc_simulation"
FOLLOW_UP_MINUTES: Final = 7200.0
END_MINUTES: Final = ARRIVAL_MINUTES + FOLLOW_UP_MINUTES
# How often an approach gets to act, besides right after every webhook. New failures
# stop after a day, so the later days need fewer looks. The same for every approach.
TICK_MINUTES: Final = 5.0
LATER_TICK_MINUTES: Final = 15.0
LATER_FROM: Final = ARRIVAL_MINUTES + 360
UNAWARE_MINUTES: Final = 120.0
DELIVERY_ATTEMPTS: Final = 5


def moment(minutes: float) -> datetime:
    return SIMULATION_START + timedelta(minutes=minutes)


@dataclass(slots=True)
class _Payment:
    payment_id: str
    order_id: str
    amount_minor: int
    method: str
    created_at: float
    via: str
    status: str
    error: tuple[str, str] | None = None
    link_id: str | None = None


@dataclass(slots=True)
class _Link:
    link_id: str
    order_id: str
    reference: str
    amount_minor: int
    expires_at: float
    notes: Mapping[str, str]
    description: str
    visible_from: float
    customer: int | None
    status: str = "created"
    paid_by: str | None = None


@dataclass(slots=True)
class _Customer:
    purchase: SimulatedPurchase
    gives_up_at: float
    payments: dict[str, _Payment] = field(default_factory=dict)
    first_paid: _Payment | None = None
    first_paid_at: float = 0
    unrefunded_doubles: list[_Payment] = field(default_factory=list)
    messages: int = 0
    links_created: int = 0
    payments_made: int = 0

    @property
    def number(self) -> int:
        return self.purchase.checkout.number


class World:
    """One run of one approach over one set of purchases."""

    def __init__(
        self,
        purchases: PurchaseSet,
        assumptions: Assumptions = DEFAULT_ASSUMPTIONS,
    ) -> None:
        self.now = 0.0
        self.log: list[dict[str, Any]] = []
        self._set = purchases
        self._a = assumptions
        self._luck = Luck(f"{purchases.seed}/world")
        self._queue: list[tuple[float, int, int, Callable[[], None]]] = []
        self._sequence = count()
        self._ticks: set[float] = set()
        self._inbox: list[Webhook] = []
        self._failed_deliveries = 0
        self._tick_due = False
        self._down_until = -1.0
        self._links: dict[str, _Link] = {}
        self._order_shop_number: dict[str, str] = {}
        self._customers = {
            item.checkout.number: _Customer(
                item, item.checkout.failed_at + item.hidden.gives_up_after
            )
            for item in purchases.purchases
        }
        self._owner: dict[str, _Customer] = {}

    # ---- the clock -------------------------------------------------------------

    def _at(self, minute: float, action: Callable[[], None], *, after_events: bool = False) -> None:
        heapq.heappush(
            self._queue, (max(minute, self.now), int(after_events), next(self._sequence), action)
        )

    def _plan_tick(self, minute: float) -> None:
        minute = round(minute, 2)
        if minute <= END_MINUTES and minute not in self._ticks:
            self._ticks.add(minute)
            self._at(minute, self._mark_tick, after_events=True)

    def _mark_tick(self) -> None:
        self._tick_due = True

    async def run(self, approach: Approach) -> list[dict[str, Any]]:
        for customer in self._customers.values():
            self._schedule_first_failure(customer)
        minute = 0.0
        while minute <= END_MINUTES:
            self._plan_tick(minute)
            minute += TICK_MINUTES if minute < LATER_FROM else LATER_TICK_MINUTES
        await approach.start(self)
        try:
            while self._queue:
                self.now, _, _, action = heapq.heappop(self._queue)
                action()
                if self.now <= END_MINUTES and self.now >= self._down_until:
                    await self._let_approach_act(approach)
        finally:
            await approach.finish()
        return self.log

    async def _let_approach_act(self, approach: Approach) -> None:
        try:
            while self._inbox:
                await approach.webhook(self._inbox[0], self.now)
                self._inbox.pop(0)
            if self._tick_due:
                self._tick_due = False
                await approach.tick(self.now)
        except Exception as error:  # noqa: BLE001 - a broken approach stays in the totals
            # The approach gets another chance at its next turn, as a restarted worker would.
            self._write(None, "approach_error", error=f"{type(error).__name__}: {error}"[:200])
            self._tick_due = False
            if self._inbox:
                self._failed_deliveries += 1
                if self._failed_deliveries % DELIVERY_ATTEMPTS == 0:
                    self._inbox.pop(0)
        except ProcessDiedError:
            self._down_until = self.now + self._a.crash_minutes
            self._tick_due = False
            self._plan_tick(self._down_until + 0.01)
            self._write(None, "process_died")

    def _write(self, customer: _Customer | None, what: str, **details: Any) -> None:
        self.log.append(
            {
                "at": round(self.now, 2),
                "purchase": customer.number if customer else None,
                "what": what,
                **details,
            }
        )

    # ---- payments and webhooks ---------------------------------------------------

    def _new_payment(
        self,
        customer: _Customer,
        *,
        order_id: str,
        via: str,
        method: str,
        payment_id: str | None = None,
        link_id: str | None = None,
    ) -> _Payment:
        customer.payments_made += 1
        payment = _Payment(
            payment_id=payment_id
            or f"{customer.purchase.checkout.payment_id}{customer.payments_made}",
            order_id=order_id,
            amount_minor=customer.purchase.checkout.amount_minor,
            method=method,
            created_at=self.now,
            via=via,
            status="created",
            link_id=link_id,
        )
        customer.payments[payment.payment_id] = payment
        self._owner[payment.payment_id] = customer
        return payment

    def _announce(self, customer: _Customer, payment: _Payment, event: str) -> None:
        """Send the webhook. It can arrive late, twice, or after a newer one."""
        link = self._links.get(payment.link_id) if payment.link_id else None
        failed = event == "failed"
        entity: dict[str, Any] = {
            "id": payment.payment_id,
            "entity": "payment",
            "amount": payment.amount_minor,
            "currency": "INR",
            "status": event,
            "order_id": payment.order_id,
            "method": payment.method,
            "contact": customer.purchase.checkout.contact,
            "description": link.description if link else "Order payment",
            "notes": (
                dict(link.notes)
                if link
                else {"purchase_id": self._order_shop_number[payment.order_id]}
            ),
            "error_code": payment.error[0] if failed and payment.error else None,
            "error_reason": payment.error[1] if failed and payment.error else None,
            "created_at": int(moment(payment.created_at).timestamp()),
        }
        if event == "refunded":
            entity["amount_refunded"] = payment.amount_minor
        name = f"payment.{event}"
        webhook = Webhook(
            event_id=f"evt_{payment.payment_id}_{event}",
            payload={
                "entity": "event",
                "account_id": SIMULATION_ACCOUNT,
                "event": name,
                "contains": ["payment"],
                "payload": {"payment": {"entity": entity}},
                "created_at": int(moment(self.now).timestamp()),
            },
        )
        key = (customer.number, "webhook", payment.payment_id, event)
        delay = self._luck.minutes(self._a.webhook_delay, *key)
        self._at(self.now + delay, lambda: self._deliver(webhook))
        if self._luck.happens(self._a.webhook_repeated, *key, "repeat"):
            again = delay + self._luck.minutes(self._a.webhook_delay, *key, "again")
            self._at(self.now + again, lambda: self._deliver(webhook))

    def _deliver(self, webhook: Webhook) -> None:
        self._inbox.append(webhook)
        for later in (0.0, 1.05, 2.1):
            self._plan_tick(self.now + later)

    def _fail(self, customer: _Customer, payment: _Payment, error: tuple[str, str]) -> None:
        payment.status, payment.error = "failed", error
        self._write(customer, "payment_failed", payment=payment.payment_id, via=payment.via)
        self._announce(customer, payment, "failed")

    def _succeed(self, customer: _Customer, payment: _Payment) -> None:
        payment.status = "captured"
        self._write(
            customer,
            "payment_succeeded",
            payment=payment.payment_id,
            via=payment.via,
            amount_minor=payment.amount_minor,
        )
        self._announce(customer, payment, "captured")
        if payment.link_id:
            link = self._links[payment.link_id]
            link.status, link.paid_by = "paid", payment.payment_id
        if customer.first_paid is None:
            customer.first_paid, customer.first_paid_at = payment, self.now
            returned_after = customer.purchase.hidden.returned_after
            if returned_after is not None:
                self._write(customer, "will_be_returned", payment=payment.payment_id)
                self._at(self.now + returned_after, lambda: self._refund(customer, payment))
            return
        by_link = "link" in {customer.first_paid.via, payment.via}
        self._write(
            customer,
            "paid_twice",
            payment=payment.payment_id,
            caused_by="recovery_link" if by_link else "customer",
        )
        customer.unrefunded_doubles.append(payment)
        delay = self._luck.minutes(
            (self._a.complaint_delay,), customer.number, "complaint", customer.payments_made
        )
        self._at(self.now + delay, lambda: self._complain(customer, payment))

    def _refund(self, customer: _Customer, payment: _Payment) -> None:
        payment.status = "refunded"
        self._write(customer, "payment_refunded", payment=payment.payment_id)
        self._announce(customer, payment, "refunded")

    def _complain(self, customer: _Customer, payment: _Payment) -> None:
        if payment in customer.unrefunded_doubles:
            self._write(customer, "customer_complained", payment=payment.payment_id)
            customer.unrefunded_doubles.remove(payment)
            self._refund(customer, payment)

    # ---- customers ---------------------------------------------------------------

    def _in_outage(self, method: str) -> bool:
        outage = self._set.outage
        return outage.method == method and outage.starts_at <= self.now < outage.ends_at

    def _schedule_first_failure(self, customer: _Customer) -> None:
        checkout, hidden = customer.purchase.checkout, customer.purchase.hidden

        def first_failure() -> None:
            self._order_shop_number[checkout.order_id] = checkout.shop_number
            payment = self._new_payment(
                customer,
                order_id=checkout.order_id,
                via="original",
                method=checkout.method,
                payment_id=checkout.payment_id,
            )
            self._fail(customer, payment, (checkout.error_code, checkout.error_reason))
            if hidden.late_success_after is not None:
                self._at(
                    self.now + hidden.late_success_after, lambda: self._succeed(customer, payment)
                )
            if hidden.own_retry_after is not None:
                self._at(self.now + hidden.own_retry_after, lambda: self._own_retry(customer))

        self._at(checkout.failed_at, first_failure)

    def _pays_although_paid(self, customer: _Customer, *name: object) -> bool:
        first = customer.first_paid
        assert first is not None
        if first.via != "original":
            chance = self._a.pays_twice_after_own_payment
        elif self.now - customer.first_paid_at < UNAWARE_MINUTES:
            chance = self._a.pays_twice_unaware
        else:
            chance = self._a.pays_twice_informed
        return self._luck.happens(chance, customer.number, "pays twice", *name)

    def _own_retry(self, customer: _Customer) -> None:
        checkout, hidden = customer.purchase.checkout, customer.purchase.hidden
        if self.now >= customer.gives_up_at and customer.first_paid is None:
            return
        if customer.first_paid is not None and (
            customer.first_paid.via != "original" or not self._pays_although_paid(customer, "own")
        ):
            return
        order_id = checkout.order_id
        if hidden.own_retry_new_order:
            order_id = f"{checkout.order_id}n"
            self._order_shop_number[order_id] = checkout.shop_number
        elif customer.first_paid is not None:
            return  # Razorpay accepts no more payments on a paid order.
        payment = self._new_payment(
            customer, order_id=order_id, via="own_retry", method=checkout.method
        )
        if hidden.own_retry_succeeds and not self._in_outage(checkout.method):
            self._succeed(customer, payment)
        else:
            self._fail(customer, payment, CLEAR_ERRORS[0])

    def _open_link(self, customer: _Customer, link: _Link, message: int, attempt: int) -> None:
        self._expire(link)
        if link.status != "created":
            self._write(customer, "link_closed_when_opened", link=link.link_id, status=link.status)
            return
        if customer.first_paid is not None:
            if not self._pays_although_paid(customer, "message", message):
                return
        elif self.now >= customer.gives_up_at:
            self._write(customer, "too_late_for_customer", link=link.link_id)
            return
        payment = self._new_payment(
            customer,
            order_id=link.order_id,
            via="link",
            method=customer.purchase.checkout.method,
            link_id=link.link_id,
        )
        chance = (
            self._a.link_payment_fails_in_outage
            if self._in_outage(payment.method)
            else self._a.link_payment_fails
        )
        key = (customer.number, "link payment", message, attempt)
        if not self._luck.happens(chance, *key):
            self._succeed(customer, payment)
            return
        self._fail(customer, payment, CLEAR_ERRORS[0])
        if attempt == 0 and self._luck.happens(self._a.link_payment_retried, *key, "again"):
            self._at(self.now + 5, lambda: self._open_link(customer, link, message, 1))

    # ---- what an approach can do (ShopTools) ---------------------------------------

    def _expire(self, link: _Link) -> None:
        if link.status == "created" and self.now >= link.expires_at:
            link.status = "expired"

    def _view(self, link: _Link) -> LinkView:
        self._expire(link)
        return LinkView(
            link.link_id,
            link.reference,
            link.status,
            link.amount_minor,
            link.paid_by,
            link.expires_at,
        )

    def create_link(
        self,
        *,
        reference: str,
        payment_id: str,
        amount_minor: int,
        expires_at: float,
        contact: str | None,
        notes: Mapping[str, str],
        description: str,
    ) -> LinkView:
        if any(link.reference == reference for link in self._links.values()):
            raise ReferenceAlreadyUsedError(reference)
        customer = self._owner[payment_id]
        customer.links_created += 1
        key = (customer.number, "create", customer.links_created)
        trouble = self._luck.number(*key)
        lost_request = trouble < self._a.create_request_lost
        lost_answer = trouble < self._a.create_request_lost + self._a.create_answer_lost
        dies = (
            trouble
            < self._a.create_request_lost + self._a.create_answer_lost + self._a.crash_after_create
        )
        if lost_request:
            self._write(customer, "link_request_lost")
            raise AnswerLostError("timed out")
        link_id = f"plink_{customer.purchase.checkout.order_id[6:]}{customer.links_created}"
        link = _Link(
            link_id=link_id,
            order_id=f"order_{link_id[6:]}",
            reference=reference,
            amount_minor=amount_minor,
            expires_at=expires_at,
            notes=dict(notes),
            description=description,
            visible_from=self.now + (self._a.search_blind_minutes if dies or lost_answer else 0),
            customer=customer.number if contact == customer.purchase.checkout.contact else None,
        )
        self._links[link_id] = link
        self._write(customer, "link_created", link=link_id)
        if lost_answer:
            self._write(customer, "link_answer_lost", link=link_id)
            raise AnswerLostError("timed out")
        if dies:
            raise ProcessDiedError
        return self._view(link)

    def find_link(self, reference: str) -> LinkView | None:
        for link in self._links.values():
            if link.reference == reference and self.now >= link.visible_from:
                return self._view(link)
        return None

    def fetch_link(self, link_id: str) -> LinkView:
        return self._view(self._links[link_id])

    def cancel_link(self, link_id: str) -> LinkView:
        link = self._links[link_id]
        self._expire(link)
        if link.status != "created":
            raise RequestRefusedError(f"a link that is {link.status} cannot be cancelled")
        link.status = "cancelled"
        self._write(self._link_owner(link), "link_cancelled", link=link_id)
        return self._view(link)

    def _link_owner(self, link: _Link) -> _Customer | None:
        return self._customers.get(link.customer) if link.customer is not None else None

    def send_message(self, link_id: str) -> None:
        link = self._links[link_id]
        self._expire(link)
        customer = self._link_owner(link)
        if customer is None or link.status != "created":
            raise RequestRefusedError("the link has no contact or is closed")
        customer.messages += 1
        number = customer.messages
        if self._luck.happens(self._a.message_fails, customer.number, "message fails", number):
            self._write(customer, "message_refused", link=link_id)
            raise RequestRefusedError("message not accepted")
        self._write(
            customer,
            "message_sent",
            link=link_id,
            number=number,
            allowed=customer.purchase.checkout.contact_allowed,
            already_paid=customer.first_paid is not None,
        )
        if number > 1 and self._luck.happens(
            self._a.extra_message_annoys, customer.number, "annoyed", number
        ):
            customer.gives_up_at = min(customer.gives_up_at, self.now)
            self._write(customer, "customer_annoyed")
        chances = self._a.responds_to_message
        chance = chances[min(number, len(chances)) - 1]
        if self._luck.happens(chance, customer.number, "responds", number):
            delay = self._luck.minutes(
                self._a.response_delay, customer.number, "response delay", number
            )
            self._at(self.now + delay, lambda: self._open_link(customer, link, number, 0))

    def order_payments(self, order_id: str) -> tuple[PaymentView, ...]:
        return tuple(
            PaymentView(
                payment_id=payment.payment_id,
                order_id=payment.order_id,
                amount_minor=payment.amount_minor,
                status=payment.status,
                method=payment.method,
                created_at=payment.created_at,
                error_code=payment.error[0] if payment.error else None,
                error_reason=payment.error[1] if payment.error else None,
                shop_number=self._order_shop_number.get(order_id),
            )
            for customer in self._customers.values()
            for payment in customer.payments.values()
            if payment.order_id == order_id
        )

    def contact_of(self, payment_id: str) -> str | None:
        return self._owner[payment_id].purchase.checkout.contact

    def contact_allowed(self, payment_id: str) -> bool:
        return self._owner[payment_id].purchase.checkout.contact_allowed

    def method_in_outage(self) -> str | None:
        outage, delay = self._set.outage, self._a.outage_noticed_after_minutes
        noticed = outage.starts_at + delay <= self.now < outage.ends_at + delay
        return outage.method if noticed else None

    def person_works(self, payment_id: str, task: str, minutes: float) -> None:
        self._write(self._owner[payment_id], "person_worked", task=task, minutes=minutes)

    def refund_double_payment(self, payment_id: str) -> None:
        customer = self._owner[payment_id]
        for payment in list(customer.unrefunded_doubles):
            customer.unrefunded_doubles.remove(payment)
            self._write(customer, "double_payment_refunded_by_shop", payment=payment.payment_id)
            self._refund(customer, payment)
