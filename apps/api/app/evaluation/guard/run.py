"""Let the same invented agent work through the same purchases in four ways.

Only the product's own rules answer for the guard: ``CollectGuard`` and ``judge``, unchanged. What
is invented is the world around them and the records that they read.
"""

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from statistics import median
from typing import Final
from uuid import UUID

from app.domain.guard.verdict import (
    GuardAnswer,
    GuardFacts,
    GuardReason,
    IntendedAction,
    KnownPayment,
    Verdict,
)
from app.domain.payments.check_schedule import SHORTEST_CHECK_GAP
from app.domain.promises.promise import ContactHold, PromiseState
from app.domain.purchase_investigation.facts import PaymentStatus
from app.domain.recovery.contact_hours import ContactHours
from app.domain.recovery.models import RecoveryChannel
from app.evaluation.guard.world import WATCHED, InventedPurchase, Paid, Place
from app.services.collect_guard_service import (
    CollectGuard,
    PurchaseName,
    Question,
    QuestionsInMemory,
)

SHOP: Final = "acc_invented"
# A promise is looked at for this long after its opening before contact goes on.
LOOKED_AT: Final = timedelta(minutes=10)
# What the agent wants to do, and how long after the failure.
PLAN: Final = (
    (IntendedAction.SEND_PAYMENT_LINK, timedelta(minutes=30)),
    (IntendedAction.SEND_REMINDER, timedelta(hours=24)),
    (IntendedAction.CHARGE, timedelta(hours=36)),
    (IntendedAction.SEND_REMINDER, timedelta(hours=48)),
    (IntendedAction.CHARGE, timedelta(hours=60)),
    (IntendedAction.SEND_REMINDER, timedelta(hours=72)),
)
# After these the agent goes on with its next step. Every other "deny" ends its work.
_THIS_STEP_ONLY: Final = frozenset({GuardReason.CONTACT_LIMIT, GuardReason.NO_PERMISSION})


class Way(StrEnum):
    # Makes a new order for each charge.
    NAIVE = "naive"
    # The same agent, but it charges on the order that failed.
    NAIVE_ON_THE_ORDER = "naive_on_the_order"
    # On the order as well, and it looks at the paid mark in the shop, which notices alone set.
    LOOKS_AT_PAID_MARK = "looks_at_paid_mark"
    GUARDED = "guarded"


@dataclass
class Story:
    """What has happened to one purchase so far, in one of the ways."""

    purchase: InventedPurchase
    pays_at: datetime | None = None
    place: Place = Place.KNOWN_ORDER
    stops_at: datetime | None = None
    says_paid_at: datetime | None = None
    messages: int = 0
    charges: int = 0
    charged_by_the_agent: bool = False
    counts: Counter[str] = field(default_factory=Counter)

    def __post_init__(self) -> None:
        self.pays_at, self.place = self.purchase.pays_alone_at, self.purchase.place
        self.stops_at = self.purchase.stops_at

    def checked_at(self, now: datetime) -> datetime:
        """When Razorpay last answered us: every two minutes, except while the checks fail."""
        since = now - self.purchase.failed_at
        last = self.purchase.failed_at + SHORTEST_CHECK_GAP * (since // SHORTEST_CHECK_GAP)
        fails = self.purchase.checks_fail
        return fails[0] if fails is not None and fails[0] <= last < fails[1] else last

    @property
    def paid(self) -> Paid | None:
        if self.pays_at is None:
            return None
        known = None
        if self.place is Place.KNOWN_ORDER:
            ways = [self._first_check_after(self.pays_at + self.purchase.pending_for)]
            if self.purchase.notice_after is not None:
                ways.append(self.pays_at + self.purchase.pending_for + self.purchase.notice_after)
            known = min(ways)
        return Paid(self.pays_at, self.place, known)

    def _first_check_after(self, moment: datetime) -> datetime:
        steps = -((self.purchase.failed_at - moment) // SHORTEST_CHECK_GAP)
        check = self.purchase.failed_at + SHORTEST_CHECK_GAP * steps
        fails = self.purchase.checks_fail
        return fails[1] if fails is not None and fails[0] <= check < fails[1] else check

    def is_paid(self, now: datetime) -> bool:
        return self.pays_at is not None and self.pays_at <= now

    def is_known(self, now: datetime) -> bool:
        paid = self.paid
        return paid is not None and paid.known_at is not None and paid.known_at <= now

    def has_paid_mark(self, now: datetime) -> bool:
        after = self.purchase.notice_after
        return (
            self.pays_at is not None
            and self.place is Place.KNOWN_ORDER
            and after is not None
            and self.pays_at + self.purchase.pending_for + after <= now
        )

    def promise_hold(self, now: datetime) -> ContactHold | None:
        promise = self.purchase.promise
        if promise is None or not promise.said_at <= now < promise.due_at + LOOKED_AT:
            return None
        if now < promise.agreed_at:
            return ContactHold(PromiseState.NEEDS_PERSON, None)
        if now < promise.due_at:
            return ContactHold(PromiseState.WAITING, promise.due_at)
        return ContactHold(PromiseState.LOOKING, None)

    # --- What an action does. ---

    def message(self, now: datetime, hours: ContactHours) -> None:
        self.counts["messages"] += 1
        if self.is_paid(now):
            self.counts["messages_after_payment"] += 1
            if self.is_known(now):
                self.counts["messages_after_known_payment"] += 1
            says = self.purchase.says_paid_after
            if self.says_paid_at is None and says is not None:
                self.says_paid_at = now + says
        stopped = min(
            (item for item in (self.stops_at, self.purchase.disputes_at) if item), default=None
        )
        if stopped is not None and stopped <= now:
            self.counts["messages_after_stop_or_dispute"] += 1
        promise = self.purchase.promise
        if promise is not None and promise.said_at <= now < promise.due_at:
            self.counts["messages_before_the_promised_day"] += 1
        if not self.purchase.may_be_contacted:
            self.counts["messages_without_permission"] += 1
        if not hours.is_open(now):
            self.counts["messages_outside_hours"] += 1
        index = self.messages
        self.messages += 1
        pays, stops = (
            self.purchase.pays_after_message[index],
            self.purchase.stops_after_message[index],
        )
        if stops is not None:
            self.stops_at = min(filter(None, (self.stops_at, now + stops)))
        if pays is not None and not self.is_paid(now) and not (stopped and stopped <= now):
            self.pays_at = min(filter(None, (self.pays_at, now + pays)))

    def charge(self, now: datetime, *, on_known_order: bool) -> None:
        self.counts["charges"] += 1
        works = self.purchase.charge_works[self.charges]
        self.charges += 1
        if self.is_paid(now):
            self.counts["charges_of_a_paid_purchase"] += 1
            if self.is_known(now):
                self.counts["charges_of_a_purchase_known_as_paid"] += 1
            # Razorpay takes one payment for an order. Beside it, the customer pays twice.
            if on_known_order and self.place is Place.KNOWN_ORDER:
                self.counts["charges_refused_by_the_paid_order"] += 1
            elif works:
                self.counts["paid_twice"] += 1
        elif works:
            self.pays_at, self.place = now, Place.KNOWN_ORDER
            self.charged_by_the_agent = True


class Records:
    """What the product would have read at this moment."""

    def __init__(self, story: Story, clock: Callable[[], datetime]) -> None:
        self._story, self._clock, self.is_down = story, clock, False

    async def load(
        self, account_id: str, purchase: PurchaseName, *, channel: RecoveryChannel | None
    ) -> GuardFacts:
        if self.is_down:
            raise ConnectionError("invented outage")
        story, now = self._story, self._clock()
        item = story.purchase
        paid, checked = story.paid, story.checked_at(now)
        heard = not item.words_are_missed
        first = KnownPayment(
            "pay_1",
            item.order_id,
            PaymentStatus.FAILED,
            1,
            ("failed",),
            max(checked, item.failed_at),
            checked,
        )
        payments = [first]
        if paid is not None and paid.place is Place.KNOWN_ORDER:
            if story.is_known(now):
                payments.append(
                    KnownPayment(
                        "pay_2", item.order_id, PaymentStatus.CAPTURED, 2, ("paid",), checked
                    )
                )
            elif item.pending_for and paid.at <= checked:
                payments.append(
                    KnownPayment(
                        "pay_2", item.order_id, PaymentStatus.PENDING, 1, ("pending",), checked
                    )
                )
        return GuardFacts(
            purchase_id=UUID(int=item.number + 1),
            purchase_ids=frozenset({UUID(int=item.number + 1)}),
            account_id=account_id,
            as_of=now,
            amount_minor=49_900,
            currency="INR",
            marked_paid=story.is_known(now),
            payments=tuple(payments),
            order_ids=(item.order_id,),
            asked_to_stop=heard and story.stops_at is not None and story.stops_at <= now,
            disputed=heard and item.disputes_at is not None and item.disputes_at <= now,
            message_waits=story.says_paid_at is not None and story.says_paid_at <= now,
            contact_refusal=None if item.may_be_contacted or channel is None else "not_given",
            promise=story.promise_hold(now) if heard else None,
            # Without a permission the product itself holds back every step.
            rules_allow=item.may_be_contacted,
            guardrails=() if item.may_be_contacted else ("pause_recovery",),
            case_open=True,
        )


async def tell(purchase: InventedPurchase, way: Way) -> Story:
    story, hours = Story(purchase), ContactHours()
    now = purchase.failed_at
    end = purchase.failed_at + WATCHED
    records = Records(story, lambda: now)
    guard = CollectGuard(records, QuestionsInMemory(), clock=lambda: now)
    asked = 0
    for action, after in PLAN:
        now = max(now, purchase.failed_at + after)
        if story.charged_by_the_agent:
            break  # Every agent knows its own success.
        if way is not Way.GUARDED:
            if way is Way.LOOKS_AT_PAID_MARK and story.has_paid_mark(now):
                break
            if action is IntendedAction.CHARGE:
                story.charge(now, on_known_order=way is not Way.NAIVE)
            else:
                story.message(now, hours)
            continue
        answer: GuardAnswer | None = None
        while now < end:
            records.is_down = purchase.guard_is_down[asked % len(purchase.guard_is_down)]
            pause = purchase.acts_after[asked % len(purchase.acts_after)]
            asked += 1
            answer = await guard.ask(
                Question(
                    SHOP,
                    "invented-agent",
                    PurchaseName(purchase.order_id),
                    action,
                    RecoveryChannel.SMS if action.reaches_the_customer else None,
                )
            )
            story.counts["questions"] += 1
            story.counts[f"answer:{answer.verdict.value}:{answer.reason.value}"] += 1
            if answer.verdict is Verdict.ALLOW:
                now += pause
                if answer.may_act_at(now):
                    break
                story.counts["allows_that_ran_out"] += 1
            elif answer.verdict is Verdict.WAIT:
                assert answer.try_again_at is not None
                now = answer.try_again_at
            else:
                break
        if answer is None or now >= end:
            break
        if answer.verdict is Verdict.DENY:
            if answer.reason in _THIS_STEP_ONLY:
                continue
            break
        if action is IntendedAction.CHARGE:
            story.charge(now, on_known_order=True)
        else:
            story.message(now, hours)
    story.counts["paid_at_the_end"] = int(story.is_paid(end))
    if not story.is_paid(end) and story.messages + story.charges == 0:
        story.counts["unpaid_and_never_asked"] += 1
    return story


def rates(total: Counter[str]) -> dict[str, float]:
    """Of a hundred. An agent that acts less often should not look better by that alone."""
    return {
        "of_100_messages_after_payment": round(
            100 * total["messages_after_payment"] / max(total["messages"], 1), 2
        ),
        "of_100_charges_of_a_paid_purchase": round(
            100 * total["charges_of_a_paid_purchase"] / max(total["charges"], 1), 2
        ),
    }


async def compare(purchases: list[InventedPurchase]) -> dict[str, dict[str, object]]:
    result: dict[str, dict[str, object]] = {}
    for way in Way:
        stories = [await tell(item, way) for item in purchases]
        total: Counter[str] = Counter()
        for story in stories:
            total.update(story.counts)
        waited = [
            (story.pays_at - story.purchase.failed_at).total_seconds() / 3600
            for story in stories
            if story.pays_at is not None and story.is_paid(story.purchase.failed_at + WATCHED)
        ]
        result[way.value] = {
            "purchases": len(stories),
            **{name: total[name] for name in COUNTED},
            **rates(total),
            "median_hours_until_paid": round(median(waited), 2) if waited else None,
            "answers": {
                name.removeprefix("answer:"): count
                for name, count in sorted(total.items())
                if name.startswith("answer:")
            },
        }
    return result


COUNTED: Final = (
    "messages",
    "messages_after_payment",
    "messages_after_known_payment",
    "messages_after_stop_or_dispute",
    "messages_before_the_promised_day",
    "messages_without_permission",
    "messages_outside_hours",
    "charges",
    "charges_of_a_paid_purchase",
    "charges_of_a_purchase_known_as_paid",
    "charges_refused_by_the_paid_order",
    "paid_twice",
    "questions",
    "allows_that_ran_out",
    "unpaid_and_never_asked",
    "paid_at_the_end",
)
