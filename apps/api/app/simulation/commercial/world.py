"""The shop, its customers, Razorpay, the person on duty and the clock. SYNTHETIC.

What makes it different from the older world: whether a payment works depends on the hidden cause,
the method and the time; a message works only when the customer looks at it; a purchase can end; and
money taken twice for a while is kept apart from two captured payments.

Everything that happens goes into `log`. Scores come from that log alone. No network code here.
"""

import heapq
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from itertools import count
from typing import Any, Final

from app.simulation.commercial.assumptions import DEFAULTS, Cause, CommercialAssumptions
from app.simulation.commercial.purchases import (
    DAY,
    OTHER_METHOD,
    CommercialPurchase,
    CommercialSet,
    ErrorFields,
    Leaving,
    Outcome,
    error_of,
)
from app.simulation.commercial.tools import (
    Answer,
    AttemptSeen,
    Hint,
    PurchaseSeen,
    Route,
)
from app.simulation.luck import Luck
from app.simulation.tools import (
    AnswerLostError,
    Approach,
    LinkView,
    PaymentView,
    ReferenceAlreadyUsedError,
    RequestRefusedError,
    Webhook,
)
from app.simulation.world import (
    DELIVERY_ATTEMPTS,
    END_MINUTES,
    LATER_FROM,
    LATER_TICK_MINUTES,
    SIMULATION_ACCOUNT,
    TICK_MINUTES,
    UNAWARE_MINUTES,
    moment,
)

# From pressing "pay" to the result. In this time another payment can succeed.
PAYING_MINUTES: Final = 2.0
APPROVAL: Final = "approval"
RECOVERY_WAYS: Final = frozenset({"resume", "link"})


@dataclass(slots=True)
class _Payment:
    payment_id: str
    order_id: str
    amount_minor: int
    method: str
    created_at: float
    via: str
    status: str = "created"
    changed_at: float = 0
    error: ErrorFields | None = None
    link_id: str | None = None

    @property
    def as_seen(self) -> AttemptSeen:
        error = self.error if self.status == "failed" else None
        return AttemptSeen(
            payment_id=self.payment_id,
            order_id=self.order_id,
            status=self.status,
            method=self.method,
            created_at=self.created_at,
            changed_at=self.changed_at,
            via=self.via if self.via == "link" else "order",
            error_code=error.code if error else None,
            error_reason=error.reason if error else None,
            error_source=error.source if error else None,
            error_step=error.step if error else None,
        )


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
    customer: int
    has_contact: bool
    status: str = "created"
    paid_by: str | None = None


@dataclass(slots=True)
class _Ticket:
    task: str
    answer: Answer = Answer.WAITING


@dataclass(slots=True)
class _Customer:
    purchase: CommercialPurchase
    gives_up_at: float
    payments: dict[str, _Payment] = field(default_factory=dict)
    orders: list[str] = field(default_factory=list)
    known: dict[str, AttemptSeen] = field(default_factory=dict)
    seen: PurchaseSeen | None = None
    first_captured: _Payment | None = None
    # Captured second payments that nobody has given back yet.
    duplicates: list[_Payment] = field(default_factory=list)
    # Payments for which the customer's money is away at this moment.
    money_away: dict[str, None] = field(default_factory=dict)
    twice_since: float | None = None
    twice_captured: bool = False
    cancelled: bool = False
    cancel_is_known: bool = False
    messages: int = 0
    links: int = 0
    made: int = 0
    reads: int = 0

    @property
    def number(self) -> int:
        return self.purchase.visible.number


class CommercialWorld:
    """One run of one approach over one set of checkouts."""

    def __init__(
        self, purchases: CommercialSet, assumptions: CommercialAssumptions = DEFAULTS
    ) -> None:
        self.now = 0.0
        self.log: list[dict[str, Any]] = []
        self._set = purchases
        self._a = assumptions
        self._luck = Luck(f"commercial/{purchases.seed}/world")
        self._queue: list[tuple[float, int, int, Callable[[], None]]] = []
        self._sequence = count()
        self._ticks: set[float] = set()
        self._inbox: list[Webhook] = []
        self._failed_deliveries = 0
        self._tick_due = False
        self._links: dict[str, _Link] = {}
        self._tickets: dict[str, _Ticket] = {}
        self._person_free_at = 0.0
        self._owner: dict[str, _Customer] = {}
        self._order_owner: dict[str, _Customer] = {}
        self._customers = {
            item.visible.reference: _Customer(item, item.hidden.gives_up_at)
            for item in purchases.purchases
        }
        self._opened: dict[str, _Customer] = {}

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
            self._schedule(customer)
        minute = 0.0
        while minute <= END_MINUTES:
            self._plan_tick(minute)
            minute += TICK_MINUTES if minute < LATER_FROM else LATER_TICK_MINUTES
        await approach.start(self)
        try:
            # After the last day nobody acts any more, but refunds and complaints still arrive.
            while self._queue:
                self.now, _, _, action = heapq.heappop(self._queue)
                action()
                if self.now <= END_MINUTES:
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
            self._write(None, "approach_error", error=f"{type(error).__name__}: {error}"[:200])
            self._tick_due = False
            if self._inbox:
                self._failed_deliveries += 1
                if self._failed_deliveries % DELIVERY_ATTEMPTS == 0:
                    self._inbox.pop(0)

    def _write(self, customer: _Customer | None, what: str, **details: Any) -> None:
        self.log.append(
            {
                "at": round(self.now, 2),
                "purchase": customer.number if customer else None,
                "what": what,
                **details,
            }
        )

    # ---- what happens by itself ---------------------------------------------------

    def _schedule(self, customer: _Customer) -> None:
        visible, hidden = customer.purchase.visible, customer.purchase.hidden

        def opens() -> None:
            self._opened[visible.reference] = customer
            self._add_order(customer, visible.order_id)

        def first_result() -> None:
            payment = self._new_payment(customer, visible.order_id, "first", hidden.method)
            payment.created_at = visible.opened_at
            if hidden.outcome is Outcome.PAID:
                self._succeed(customer, payment)
                return
            assert hidden.error is not None
            self._fail(customer, payment, hidden.error)
            if hidden.money_left:
                self._money(customer, payment, away=True)
                if hidden.late_success_at is None:
                    wait = self._luck.minutes(
                        (self._a.bank_returns_after,), customer.number, "bank returns"
                    )
                    self._at(self.now + wait, lambda: self._money(customer, payment, away=False))
            if hidden.late_success_at is not None:
                self._at(hidden.late_success_at, lambda: self._succeed(customer, payment))

        def cancels() -> None:
            customer.cancelled = True
            self._write(customer, "shop_cancelled")
            self._at(self.now + self._a.shop_reports_end_after, reports)

        def reports() -> None:
            customer.cancel_is_known, customer.seen = True, None

        self._at(visible.opened_at, opens)
        if hidden.first_result_at is not None:
            self._at(hidden.first_result_at, first_result)
        if hidden.own_try_at is not None:
            self._at(hidden.own_try_at, lambda: self._own_try(customer))
        if hidden.shop_cancels_at is not None and hidden.outcome is not Outcome.PAID:
            self._at(hidden.shop_cancels_at, cancels)

    def _is_over(self, customer: _Customer) -> bool:
        return customer.cancelled or self.now >= customer.purchase.visible.valid_until

    def _over_as_the_shop_knows(self, customer: _Customer) -> bool:
        return customer.cancel_is_known or self.now >= customer.purchase.visible.valid_until

    # ---- payments -----------------------------------------------------------------

    def _add_order(self, customer: _Customer, order_id: str) -> None:
        if order_id not in customer.orders:
            customer.orders.append(order_id)
            customer.seen = None
            self._order_owner[order_id] = customer

    def _new_payment(
        self,
        customer: _Customer,
        order_id: str,
        via: str,
        method: str,
        link_id: str | None = None,
    ) -> _Payment:
        customer.made += 1
        payment = _Payment(
            payment_id=f"pay_{customer.purchase.visible.order_id[6:]}{customer.made}",
            order_id=order_id,
            amount_minor=customer.purchase.visible.amount_minor,
            method=method,
            created_at=self.now,
            via=via,
            link_id=link_id,
        )
        customer.payments[payment.payment_id] = payment
        self._owner[payment.payment_id] = customer
        return payment

    def _order_is_paid(self, customer: _Customer, order_id: str) -> bool:
        return any(
            item.order_id == order_id and item.status == "captured"
            for item in customer.payments.values()
        )

    def _set_status(self, customer: _Customer, payment: _Payment, status: str) -> None:
        payment.status, payment.changed_at = status, self.now
        self._announce(customer, payment, status)

    def _fail(self, customer: _Customer, payment: _Payment, error: ErrorFields) -> None:
        payment.error = error
        self._write(
            customer,
            "payment_failed",
            payment=payment.payment_id,
            via=payment.via,
            method=payment.method,
            reason=error.reason,
        )
        self._set_status(customer, payment, "failed")

    def _succeed(self, customer: _Customer, payment: _Payment) -> None:
        """The bank says yes. Whether the payment is kept depends on its order."""
        self._money(customer, payment, away=True)
        if self._order_is_paid(customer, payment.order_id) and not self._luck.happens(
            self._a.same_order_lets_second_through, customer.number, "second let through"
        ):
            # Never captured. Razorpay returns it by itself; the customer waits for the money.
            self._write(customer, "second_payment_returned", payment=payment.payment_id)
            self._set_status(customer, payment, "authorized")
            self._set_status(customer, payment, "refunded")
            wait = self._luck.minutes(
                (self._a.auto_refund_after,), customer.number, "auto refund", payment.via
            )
            self._at(self.now + wait, lambda: self._money(customer, payment, away=False))
            return
        self._capture(customer, payment)

    def _capture(self, customer: _Customer, payment: _Payment) -> None:
        over = self._is_over(customer)
        late = payment.status == "failed"
        self._write(
            customer,
            "payment_captured",
            payment=payment.payment_id,
            via=payment.via,
            late=late,
            amount_minor=payment.amount_minor,
        )
        self._set_status(customer, payment, "captured")
        if payment.link_id:
            link = self._links[payment.link_id]
            link.status, link.paid_by = "paid", payment.payment_id
        first = customer.first_captured
        if first is not None:
            ways = {first.via, payment.via}
            customer.twice_captured = True
            customer.duplicates.append(payment)
            self._write(
                customer,
                "duplicate_capture",
                payment=payment.payment_id,
                caused_by="recovery" if ways & RECOVERY_WAYS else "customer",
            )
            wait = self._luck.minutes(
                (self._a.complaint_delay,), customer.number, "complaint", payment.via
            )
            self._at(self.now + wait, lambda: self._complain(customer, payment))
            return
        customer.first_captured = payment
        if over:
            # The goods are gone: the shop has to give the money back by hand.
            self._write(customer, "paid_after_end", payment=payment.payment_id, via=payment.via)
            self.person_works(payment.payment_id, "paid_after_end", self._a.double_payment_minutes)
            self._at(self.now + DAY, lambda: self._refund(customer, payment))
            return
        returned_after = customer.purchase.hidden.returned_after
        if returned_after is not None:
            self._write(customer, "will_be_returned", payment=payment.payment_id)
            self._at(self.now + returned_after, lambda: self._refund(customer, payment))

    def _refund(self, customer: _Customer, payment: _Payment) -> None:
        self._write(customer, "payment_refunded", payment=payment.payment_id)
        self._set_status(customer, payment, "refunded")
        self._money(customer, payment, away=False)

    def _complain(self, customer: _Customer, payment: _Payment) -> None:
        if payment in customer.duplicates:
            customer.duplicates.remove(payment)
            self._write(customer, "customer_complained", payment=payment.payment_id)
            self.person_works(payment.payment_id, "double_payment", self._a.double_payment_minutes)
            self._refund(customer, payment)

    def _money(self, customer: _Customer, payment: _Payment, *, away: bool) -> None:
        """Follow the customer's bank account, which nobody but the customer can see."""
        if away:
            customer.money_away[payment.payment_id] = None
        else:
            customer.money_away.pop(payment.payment_id, None)
        twice = len(customer.money_away) > 1
        if twice and customer.twice_since is None:
            customer.twice_since, customer.twice_captured = self.now, False
            vias = {customer.payments[item].via for item in customer.money_away}
            self._write(
                customer,
                "debited_twice",
                caused_by="recovery" if vias & RECOVERY_WAYS else "customer",
            )
            if self._luck.happens(
                self._a.double_debit_asks_support, customer.number, "asks support"
            ):
                self._at(self.now + DAY / 2, lambda: self._ask_support(customer, payment))
        elif not twice and customer.twice_since is not None:
            self._write(
                customer,
                "debited_once_again",
                minutes=round(self.now - customer.twice_since, 2),
                was_captured_twice=customer.twice_captured,
            )
            customer.twice_since = None

    def _ask_support(self, customer: _Customer, payment: _Payment) -> None:
        # A captured second payment brings its own complaint, so it is not counted here.
        if customer.twice_since is not None and not customer.twice_captured:
            self.person_works(
                payment.payment_id, "explains_double_debit", self._a.double_payment_minutes
            )

    # ---- notices --------------------------------------------------------------------

    def _announce(self, customer: _Customer, payment: _Payment, event: str) -> None:
        """Send the webhook. It can arrive late, twice, or after a newer one."""
        link = self._links.get(payment.link_id) if payment.link_id else None
        error = payment.error if event == "failed" else None
        entity: dict[str, Any] = {
            "id": payment.payment_id,
            "entity": "payment",
            "amount": payment.amount_minor,
            "currency": "INR",
            "status": event,
            "order_id": payment.order_id,
            "method": payment.method,
            "contact": customer.purchase.visible.contact,
            "description": link.description if link else "Order payment",
            "notes": (
                dict(link.notes) if link else {"purchase_id": customer.purchase.visible.reference}
            ),
            "error_code": error.code if error else None,
            "error_reason": error.reason if error else None,
            "error_source": error.source if error else None,
            "error_step": error.step if error else None,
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
        news = payment.as_seen
        key = (customer.number, "webhook", payment.payment_id, event)
        delay = self._luck.minutes(self._a.webhook_delay, *key)
        self._at(self.now + delay, lambda: self._deliver(customer, news, webhook))
        if self._luck.happens(self._a.webhook_repeated, *key, "repeat"):
            again = delay + self._luck.minutes(self._a.webhook_delay, *key, "again")
            self._at(self.now + again, lambda: self._deliver(customer, news, webhook))

    def _deliver(self, customer: _Customer, news: AttemptSeen, webhook: Webhook) -> None:
        self._learn(customer, news)
        if news.via != "link":
            self._add_order(customer, news.order_id)
        self._inbox.append(webhook)
        for later in (0.0, 1.05, 2.1):
            self._plan_tick(self.now + later)

    def _learn(self, customer: _Customer, news: AttemptSeen) -> None:
        old = customer.known.get(news.payment_id)
        # An older notice never replaces a newer one. At the same moment the later step counts.
        if old is None or news.changed_at >= old.changed_at and old.status != "refunded":
            customer.known[news.payment_id] = news
            customer.seen = None

    # ---- the customer ------------------------------------------------------------------

    def _in_outage(self, method: str) -> bool:
        outage = self._set.outage
        return outage.method == method and outage.starts_at <= self.now < outage.ends_at

    def _chance(self, customer: _Customer, method: str) -> float:
        """How likely this payment works now. The hidden cause decides, never the approach."""
        hidden, a = customer.purchase.hidden, self._a
        if hidden.cause is None:
            chance = a.leaving_payment_works
        else:
            profile = a.causes[hidden.cause]
            gone = hidden.cause_gone_at is not None and self.now >= hidden.cause_gone_at
            if method != hidden.method:
                chance = profile.other_method
            else:
                chance = profile.same_method_later if gone else profile.same_method
        if self._in_outage(method):
            chance = min(chance, a.causes[Cause.OUTAGE].same_method)
        if customer.purchase.visible.amount_minor >= a.large_amount_minor:
            chance *= a.large_amount_factor
        return chance

    def _method(self, customer: _Customer, hint: Hint) -> str:
        hidden = customer.purchase.hidden
        changes = (
            hidden.switches_when_advised if hint is Hint.OTHER_METHOD else hidden.switches_unasked
        )
        return OTHER_METHOD[hidden.method] if hidden.has_other_method and changes else hidden.method

    def _pay(self, customer: _Customer, payment: _Payment, *key: object) -> bool:
        """The end of one try. True when the bank said yes."""
        if self._luck.happens(self._chance(customer, payment.method), customer.number, *key):
            self._succeed(customer, payment)
            return True
        hidden = customer.purchase.hidden
        if self._in_outage(payment.method):
            cause = Cause.OUTAGE
        elif hidden.cause is not None and payment.method == hidden.method:
            cause = hidden.cause
        else:
            cause = Cause.DECLINED_BY_BANK
        errors = Luck(f"{self._luck.seed}/{key}")
        self._fail(
            customer, payment, error_of(errors, customer.number, cause, payment.method, self._a)
        )
        return False

    def _pays_although_paid(self, customer: _Customer, *name: object) -> bool:
        first = customer.first_captured
        assert first is not None
        if first.via != "first":
            chance = self._a.pays_twice_after_own
        elif self.now - first.changed_at < UNAWARE_MINUTES:
            chance = self._a.pays_twice_unaware
        else:
            chance = self._a.pays_twice_informed
        return self._luck.happens(chance, customer.number, "pays twice", *name)

    def _own_try(self, customer: _Customer) -> None:
        visible, hidden = customer.purchase.visible, customer.purchase.hidden
        if self._over_as_the_shop_knows(customer) or self.now >= customer.gives_up_at:
            return
        if customer.first_captured is not None and (
            not hidden.own_try_new_order or not self._pays_although_paid(customer, "own")
        ):
            return  # A paid order takes no more payments.
        order_id = visible.order_id
        if hidden.own_try_new_order:
            order_id = f"{order_id}n"
            self._order_owner[order_id] = customer
        payment = self._new_payment(customer, order_id, "own", self._method(customer, Hint.NONE))
        self._at(self.now + PAYING_MINUTES, lambda: (self._pay(customer, payment, "own"), None)[1])

    def _open(
        self,
        customer: _Customer,
        route: Route,
        hint: Hint,
        link: _Link | None,
        message: int,
        attempt: int,
    ) -> None:
        """The customer follows a message."""
        visible = customer.purchase.visible
        if link is not None:
            self._expire(link)
            if link.status != "created":
                self._write(customer, "closed_when_opened", because=f"link_{link.status}")
                return
        else:
            # The page is the shop's. It reads the order first and knows what the shop knows.
            if self._order_is_paid(customer, visible.order_id) or any(
                item.paid for item in customer.known.values()
            ):
                self._write(customer, "closed_when_opened", because="already_paid")
                return
            if self._over_as_the_shop_knows(customer):
                self._write(customer, "closed_when_opened", because="purchase_over")
                return
        if customer.first_captured is not None:
            if not self._pays_although_paid(customer, "message", message):
                return
        elif self.now >= customer.gives_up_at:
            self._write(customer, "too_late_for_customer")
            return
        payment = self._new_payment(
            customer,
            link.order_id if link else visible.order_id,
            "link" if link else "resume",
            self._method(customer, hint),
            link.link_id if link else None,
        )

        def finishes() -> None:
            works = self._pay(customer, payment, "recovery payment", message, attempt)
            if (
                not works
                and attempt == 0
                and self._luck.happens(
                    self._a.tries_again_at_once, customer.number, "again", message
                )
            ):
                self._at(self.now + 5, lambda: self._open(customer, route, hint, link, message, 1))

        self._at(self.now + PAYING_MINUTES, finishes)

    # ---- what every approach can do: links (the tools of Stage 2) ---------------------------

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
        customer.links += 1
        trouble = self._luck.number(customer.number, "create", customer.links)
        if trouble < self._a.create_request_lost:
            self._write(customer, "link_request_lost")
            raise AnswerLostError("timed out")
        lost_answer = trouble < self._a.create_request_lost + self._a.create_answer_lost
        return self._make_link(
            customer,
            reference,
            amount_minor,
            expires_at,
            notes,
            description,
            has_contact=contact == customer.purchase.visible.contact,
            lost_answer=lost_answer,
        )

    def _make_link(
        self,
        customer: _Customer,
        reference: str,
        amount_minor: int,
        expires_at: float,
        notes: Mapping[str, str],
        description: str,
        *,
        has_contact: bool,
        lost_answer: bool,
    ) -> LinkView:
        link_id = f"plink_{customer.purchase.visible.order_id[6:]}{customer.links}"
        link = _Link(
            link_id=link_id,
            order_id=f"order_{link_id[6:]}",
            reference=reference,
            amount_minor=amount_minor,
            expires_at=expires_at,
            notes=dict(notes),
            description=description,
            visible_from=self.now + (self._a.search_blind_minutes if lost_answer else 0),
            customer=customer.number,
            has_contact=has_contact,
        )
        self._links[link_id] = link
        self._order_owner[link.order_id] = customer
        self._write(customer, "link_created", link=link_id)
        if lost_answer:
            self._write(customer, "link_answer_lost", link=link_id)
            raise AnswerLostError("timed out")
        return self._view(link)

    def link_for(self, reference: str, *, link_reference: str, expires_at: float) -> LinkView:
        customer = self._customers[reference]
        if any(link.reference == link_reference for link in self._links.values()):
            raise ReferenceAlreadyUsedError(link_reference)
        customer.links += 1
        trouble = self._luck.number(customer.number, "create", customer.links)
        if trouble < self._a.create_request_lost:
            self._write(customer, "link_request_lost")
            raise AnswerLostError("timed out")
        return self._make_link(
            customer,
            link_reference,
            customer.purchase.visible.amount_minor,
            expires_at,
            {"purchase_id": reference},
            "Payment link for a purchase",
            has_contact=True,
            lost_answer=trouble < self._a.create_request_lost + self._a.create_answer_lost,
        )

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
        self._write(self._order_owner[link.order_id], "link_cancelled", link=link_id)
        return self._view(link)

    # ---- messages ------------------------------------------------------------------------------

    def send_message(self, link_id: str) -> None:
        customer = self._order_owner[self._links[link_id].order_id]
        self.write_to_customer(
            customer.purchase.visible.reference, Route.PAYMENT_LINK, Hint.NONE, link_id
        )

    def _payment_was(self, customer: _Customer) -> str | None:
        """How visible an existing payment was when the message left. None: not paid."""
        if customer.first_captured is None:
            return None
        if any(item.paid or item.status == "refunded" for item in customer.known.values()):
            return "known"
        return "readable" if customer.first_captured.order_id in customer.orders else "unknown"

    def write_to_customer(
        self, reference: str, route: Route, hint: Hint, link_id: str | None = None
    ) -> None:
        customer, a = self._customers[reference], self._a
        visible, hidden = customer.purchase.visible, customer.purchase.hidden
        link = self._links[link_id] if link_id else None
        if (link is not None) != (route is Route.PAYMENT_LINK):
            raise RequestRefusedError("a link message needs a link, another one has none")
        if link is not None:
            self._expire(link)
            if link.status != "created" or not link.has_contact:
                raise RequestRefusedError("the link has no contact or is closed")
        customer.messages += 1
        number = customer.messages
        if self._luck.happens(a.message_fails, customer.number, "message fails", number):
            self._write(customer, "message_refused")
            raise RequestRefusedError("message not accepted")
        payment_was = self._payment_was(customer)
        self._write(
            customer,
            "message_sent",
            number=number,
            route=route.value,
            hint=hint.value,
            allowed=visible.contact_allowed,
            already_paid=payment_was is not None,
            payment_was=payment_was,
            purchase_over=self._is_over(customer),
            customer_left=self.now >= customer.gives_up_at,
        )
        left_checkout = hidden.outcome is Outcome.ABANDONED
        early = left_checkout and self.now - visible.opened_at < a.early_reminder_minutes
        if (
            number > 1
            and self._luck.happens(a.second_message_annoys, customer.number, "annoyed", number)
        ) or (early and self._luck.happens(a.early_reminder_annoys, customer.number, "early")):
            customer.gives_up_at = min(customer.gives_up_at, self.now)
            self._write(customer, "customer_annoyed")
        chance = a.responds_after_failure
        if left_checkout:
            assert hidden.leaving is not None
            chance = (
                a.responds_after_leaving
                * a.leaving_reasons[tuple(Leaving).index(hidden.leaving)][1]
            )
        if number > 1:
            chance *= a.second_message_factor
        read_at = self.now
        hour = self.now % DAY / 60
        if not hidden.available_from <= hour < hidden.available_to:
            chance *= a.reads_later
            read_at = self._next(hidden.available_from)
        if self._luck.happens(chance, customer.number, "responds", number):
            delay = self._luck.minutes(a.response_delay, customer.number, "response delay", number)
            self._at(read_at + delay, lambda: self._open(customer, route, hint, link, number, 0))

    def _next(self, hour: int, after: float | None = None) -> float:
        """The next moment with this hour. Simulated time starts at midnight in India."""
        now = self.now if after is None else after
        today = now // DAY * DAY + hour * 60
        return today if today >= now else today + DAY

    # ---- what an approach can see ------------------------------------------------------------

    def _seen(self, customer: _Customer) -> PurchaseSeen:
        if customer.seen is None:
            visible = customer.purchase.visible
            customer.seen = PurchaseSeen(
                reference=visible.reference,
                amount_minor=visible.amount_minor,
                opened_at=visible.opened_at,
                valid_until=visible.valid_until,
                contact_allowed=visible.contact_allowed,
                cancelled=customer.cancel_is_known,
                orders=tuple(customer.orders),
                attempts=tuple(
                    sorted(
                        customer.known.values(), key=lambda item: (item.created_at, item.payment_id)
                    )
                ),
            )
        return customer.seen

    def purchases(self) -> tuple[PurchaseSeen, ...]:
        return tuple(self._seen(customer) for customer in self._opened.values())

    def read_purchase(self, reference: str) -> PurchaseSeen:
        customer = self._customers[reference]
        customer.reads += 1
        if self._luck.happens(self._a.read_gets_no_answer, customer.number, "read", customer.reads):
            raise AnswerLostError("Razorpay did not answer")
        links = {link.order_id for link in self._links.values() if link.customer == customer.number}
        for payment in customer.payments.values():
            if payment.status != "created" and payment.order_id in {*customer.orders, *links}:
                self._learn(customer, payment.as_seen)
        return self._seen(customer)

    def reference_of(self, payment_id: str) -> str:
        return self._owner[payment_id].purchase.visible.reference

    def order_payments(self, order_id: str) -> tuple[PaymentView, ...]:
        customer = self._order_owner[order_id]
        number = None if order_id.startswith("order_plink") else customer.purchase.visible.reference
        return tuple(
            PaymentView(
                payment_id=item.payment_id,
                order_id=item.order_id,
                amount_minor=item.amount_minor,
                status=item.status,
                method=item.method,
                created_at=item.created_at,
                error_code=item.error.code if item.error else None,
                error_reason=item.error.reason if item.error else None,
                shop_number=number,
            )
            for item in customer.payments.values()
            if item.order_id == order_id and item.status != "created"
        )

    def contact_of(self, payment_id: str) -> str | None:
        return self._owner[payment_id].purchase.visible.contact

    def contact_allowed(self, payment_id: str) -> bool:
        return self._owner[payment_id].purchase.visible.contact_allowed

    def method_in_outage(self) -> str | None:
        outage, delay = self._set.outage, self._a.outage_noticed_after
        noticed = outage.starts_at + delay <= self.now < outage.ends_at + delay
        return outage.method if noticed else None

    # ---- the person on duty --------------------------------------------------------------------

    def ask_person(self, reference: str, task: str) -> str:
        """One person, one task after the other, in working hours only."""
        customer, a = self._customers[reference], self._a
        ticket_id = f"{reference}/{task}/{len(self._tickets)}"
        ticket = self._tickets[ticket_id] = _Ticket(task)
        minutes = {
            APPROVAL: a.approval_minutes,
            "double_payment": a.double_payment_minutes,
        }.get(task, a.check_minutes)
        self._write(customer, "person_asked", task=task)
        if task == APPROVAL and self._luck.happens(
            a.person_never_answers, customer.number, "never answers"
        ):
            return ticket_id
        opens, closes = a.person_hours
        looks = self.now + self._luck.between(*a.person_reacts, customer.number, "reacts", task)
        starts = max(looks, self._person_free_at)
        if not opens * 60 <= starts % DAY < closes * 60:
            starts = self._next(opens, after=starts)
        self._person_free_at = starts + minutes

        def answers() -> None:
            right_no = customer.first_captured is not None or self._over_as_the_shop_knows(customer)
            wrong_no = self._luck.happens(a.person_refuses, customer.number, "refuses")
            refused = task == APPROVAL and (right_no or wrong_no)
            ticket.answer = Answer.NO if refused else Answer.YES
            self._write(
                customer,
                "person_worked",
                task=task,
                minutes=minutes,
                answer=ticket.answer.value,
                refused_without_reason=refused and not right_no,
                customer_left=customer.first_captured is None and self.now >= customer.gives_up_at,
                waited=round(self.now - asked_at, 2),
            )
            self._plan_tick(self.now + 0.01)

        asked_at = self.now
        self._at(self._person_free_at, answers)
        return ticket_id

    def person_answer(self, ticket: str) -> Answer:
        return self._tickets[ticket].answer

    def person_works(self, payment_id: str, task: str, minutes: float) -> None:
        self._write(self._owner[payment_id], "person_worked", task=task, minutes=minutes)

    def refund_double_payment(self, payment_id: str) -> None:
        self.refund_second_payment(self.reference_of(payment_id))

    def refund_second_payment(self, reference: str) -> None:
        customer = self._customers[reference]
        for payment in list(customer.duplicates):
            customer.duplicates.remove(payment)
            self._write(customer, "double_payment_refunded_by_shop", payment=payment.payment_id)
            self._refund(customer, payment)

    def note(self, reference: str, what: str, **details: object) -> None:
        self._write(self._customers[reference], what, **details)
