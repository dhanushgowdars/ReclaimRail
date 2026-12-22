"""Three of the four approaches. ReclaimRail is in `reclaimrail.py`.

They keep their notes in memory that survives a crash, as a database would.
"""

from dataclasses import dataclass, field
from typing import Any

from app.simulation.tools import (
    AnswerLostError,
    LinkView,
    ReferenceAlreadyUsedError,
    RequestRefusedError,
    ShopTools,
    Webhook,
)

LINK_LIFETIME_MINUTES = 1440.0


class DoNothing:
    """The shop sends nothing. Customers who come back by themselves still pay."""

    name = "do_nothing"

    async def start(self, tools: ShopTools) -> None:
        pass

    async def webhook(self, webhook: Webhook, now: float) -> None:
        pass

    async def tick(self, now: float) -> None:
        pass

    async def finish(self) -> None:
        pass


@dataclass(slots=True)
class _Job:
    payment_id: str
    order_id: str
    amount_minor: int
    reference: str
    next_at: float
    link_id: str | None = None
    link_unclear: bool = False
    messages: int = 0
    done: bool = False


@dataclass(slots=True)
class _LinkSender:
    """Shared plumbing: create a link once, send it, remind, remember."""

    jobs: dict[str, _Job] = field(default_factory=dict)
    tools: ShopTools | None = None

    async def start(self, tools: ShopTools) -> None:
        self.tools = tools

    async def finish(self) -> None:
        pass

    def _shop(self) -> ShopTools:
        assert self.tools is not None
        return self.tools

    def _ensure_link(self, job: _Job, now: float) -> bool:
        """Create the link. After an unclear answer, look for it before trying again."""
        shop = self._shop()
        if job.link_id is not None:
            return True
        view: LinkView | None = None
        if job.link_unclear:
            view = shop.find_link(job.reference)
        if view is None:
            job.link_unclear = True  # Written down before the call, in case we crash.
            try:
                view = shop.create_link(
                    reference=job.reference,
                    payment_id=job.payment_id,
                    amount_minor=job.amount_minor,
                    expires_at=now + LINK_LIFETIME_MINUTES,
                    contact=shop.contact_of(job.payment_id),
                    notes={"for_payment": job.payment_id},
                    description=f"Payment for order {job.order_id}",
                )
            except (AnswerLostError, ReferenceAlreadyUsedError):
                job.next_at = now + 1
                return False
        job.link_id, job.link_unclear = view.link_id, False
        return True

    def _message(self, job: _Job, now: float, reminders: tuple[float, ...]) -> None:
        assert job.link_id is not None
        try:
            self._shop().send_message(job.link_id)
        except RequestRefusedError:
            job.done = True
            return
        job.messages += 1
        if job.messages > len(reminders):
            job.done = True
        else:
            job.next_at = now + reminders[job.messages - 1]


@dataclass(slots=True)
class SimpleRules(_LinkSender):
    """A careful shop with a timer.

    It waits, asks Razorpay whether the order is paid, sends one link per order and one
    reminder. It does not know that two orders can be one purchase, and it does not
    withdraw a link after the customer has paid.
    """

    wait_minutes: float = 60
    reminders: tuple[float, ...] = (1200,)
    name: str = "simple_rules"

    async def webhook(self, webhook: Webhook, now: float) -> None:
        payment: dict[str, Any] = dict(webhook.payment)
        own_link = "for_payment" in payment["notes"]
        if payment["status"] == "failed" and not own_link and payment["order_id"] not in self.jobs:
            self.jobs[payment["order_id"]] = _Job(
                payment_id=payment["id"],
                order_id=payment["order_id"],
                amount_minor=payment["amount"],
                reference=f"rules-{payment['order_id'][:30]}",
                next_at=now + self.wait_minutes,
            )

    async def tick(self, now: float) -> None:
        shop = self._shop()
        for job in self.jobs.values():
            if job.done or job.next_at > now:
                continue
            link_paid = job.link_id is not None and shop.fetch_link(job.link_id).status == "paid"
            order_paid = any(payment.paid for payment in shop.order_payments(job.order_id))
            if link_paid or order_paid or not shop.contact_allowed(job.payment_id):
                job.done = True
            elif self._ensure_link(job, now):
                self._message(job, now, self.reminders)


@dataclass(slots=True)
class BasicAgent(_LinkSender):
    """A scripted stand-in for an agent that reacts to each failed payment. No AI runs.

    Every failed payment gets its own link at once and up to two reminders. It stops when
    that payment or its link is paid. It has no memory of the purchase as a whole.
    """

    reminders: tuple[float, ...] = (240, 960)
    name: str = "basic_agent"

    async def webhook(self, webhook: Webhook, now: float) -> None:
        payment: dict[str, Any] = dict(webhook.payment)
        job = self.jobs.get(payment["id"])
        if payment["status"] == "captured" and job is not None:
            job.done = True
        elif payment["status"] == "failed" and job is None:
            self.jobs[payment["id"]] = _Job(
                payment_id=payment["id"],
                order_id=payment["order_id"],
                amount_minor=payment["amount"],
                reference=f"agent-{payment['id'][:30]}",
                next_at=now,
            )

    async def tick(self, now: float) -> None:
        shop = self._shop()
        for job in list(self.jobs.values()):
            if job.done or job.next_at > now:
                continue
            link_paid = job.link_id is not None and shop.fetch_link(job.link_id).status == "paid"
            if link_paid or not shop.contact_allowed(job.payment_id):
                job.done = True
            elif self._ensure_link(job, now):
                self._message(job, now, self.reminders)
