"""May another agent ask this customer for money now? Allow, wait or deny.

The rules only read. An answer names its reason, the version of the payment truth it rests on and
a digest of the facts, and it ends after two minutes. What we do not know, cannot read or have not
checked lately is "wait", never "allow". We see the orders we know: a customer who paid in another
way stays invisible, and every answer says so.
"""

import hashlib
import json
from collections.abc import Collection, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final
from uuid import UUID

from app.domain.promises.promise import ContactHold
from app.domain.purchase_endings.reports import StopReason, can_change_again
from app.domain.purchase_investigation.facts import ORDER_VISIBILITY, PaymentStatus
from app.domain.recovery.contact_hours import ContactHours
from app.domain.recovery.models import RecoveryGuardrail
from app.domain.recovery.policy import DEFAULT_RECOVERY_POLICY

VALID_FOR: Final = timedelta(seconds=120)
RULES_VERSION: Final = "collect-guard-v2"
TRY_AGAIN_AFTER: Final = timedelta(minutes=10)
# When a person or the customer has to do something first. Asking every few minutes changes nothing.
TRY_LATER_AFTER: Final = timedelta(hours=1)


class IntendedAction(StrEnum):
    # Take money without writing to the customer, for example with a saved card.
    CHARGE = "charge"
    SEND_PAYMENT_LINK = "send_payment_link"
    SEND_REMINDER = "send_reminder"

    @property
    def reaches_the_customer(self) -> bool:
        return self is not IntendedAction.CHARGE


class Verdict(StrEnum):
    ALLOW = "allow"
    # Not now. It can change: ask again.
    WAIT = "wait"
    # No. Only new evidence or a person changes it.
    DENY = "deny"


class GuardReason(StrEnum):
    # allow
    NOTHING_AGAINST_IT = "nothing_known_against_it"
    # deny
    ALREADY_PAID = "purchase_already_paid"
    REFUNDED = "purchase_was_refunded"
    ASKED_TO_STOP = "customer_asked_to_stop"
    DISPUTE = "customer_disputes"
    PURCHASE_ENDED = "shop_ended_the_purchase"
    NO_PERMISSION = "no_permission_to_contact"
    CONTACT_LIMIT = "contact_limit_reached"
    CHARGE_LIMIT = "charge_limit_reached"
    RECOVERY_ENDED = "recovery_has_ended"
    # The product would ask a person first. That approval is for its own step, not for others.
    ONLY_THE_PRODUCT = "only_the_product_may_collect_here"
    # wait
    NOT_KNOWN = "purchase_not_known"
    TRUTH_UNAVAILABLE = "payment_truth_unavailable"
    TRUTH_TOO_OLD = "payment_truth_too_old"
    RECORDS_DISAGREE = "payment_records_disagree"
    PAYMENT_IN_PROGRESS = "payment_in_progress"
    PAYMENT_NOT_DECIDED = "payment_not_decided"
    POSSIBLE_DOUBLE_PAYMENT = "possible_double_payment"
    ORDERS_NOT_CLEAR = "orders_of_the_purchase_are_not_clear"
    # The shop said that it costs something else now. Our route would ask for the old amount.
    AMOUNT_CHANGED = "amount_of_the_purchase_changed"
    MESSAGE_WAITS = "customer_message_waits_for_a_person"
    PROMISED = "customer_named_a_day"
    ALREADY_RUNNING = "recovery_is_already_running"
    CONTACTED_RECENTLY = "customer_was_contacted_recently"
    JUST_ALLOWED = "another_question_was_just_allowed"
    OUTSIDE_HOURS = "outside_contact_hours"
    STOPPED_BY_OPERATOR = "recovery_is_stopped_by_an_operator"
    RULES_SAY_WAIT = "recovery_rules_say_wait"
    # This question ID has an answer that is over. A new question needs a new ID.
    ANSWER_ENDED = "this_answer_is_over_ask_with_a_new_question_id"
    NOT_RECORDED = "question_could_not_be_recorded"


@dataclass(frozen=True, slots=True)
class GuardPolicy:
    """Start values, not measured, except where the product has the same rule."""

    # Open payments are checked every two minutes, so an older answer means that checks fail.
    truth_max_age: timedelta = timedelta(minutes=15)
    quiet_period: timedelta = DEFAULT_RECOVERY_POLICY.customer_quiet_period
    maximum_messages: int = DEFAULT_RECOVERY_POLICY.maximum_customer_messages
    # A charge has no quiet period: each one waits until the payments were checked after it.
    maximum_charges: int = 3


@dataclass(frozen=True, slots=True)
class KnownPayment:
    payment_id: str
    order_id: str | None
    status: PaymentStatus
    truth_version: int | None
    evidence_ids: tuple[str, ...]
    last_verified_at: datetime | None
    # When Razorpay last answered a question of ours. A notice may repeat an old event.
    last_answer_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class GuardFacts:
    """What our records say about one purchase at one moment. No name, contact or words."""

    purchase_id: UUID
    # Every order row of the purchase.
    purchase_ids: frozenset[UUID]
    account_id: str
    as_of: datetime
    amount_minor: int
    currency: str
    marked_paid: bool
    payments: tuple[KnownPayment, ...]
    order_ids: tuple[str, ...]
    double_payment_open: bool = False
    orders_not_clear: bool = False
    asked_to_stop: bool = False
    disputed: bool = False
    # What the shop itself reported against asking for this amount.
    shop_stop: StopReason | None = None
    message_waits: bool = False
    # None: a contact is permitted on the asked channel. Not looked at for a charge.
    contact_refusal: str | None = None
    messages_sent: int = 0
    last_contact_at: datetime | None = None
    promise: ContactHold | None = None
    # What the recovery rules say about a step now. False: they hold back, and the names say why.
    rules_allow: bool = False
    guardrails: tuple[str, ...] = ()
    # Why the product itself would ask a person before this step.
    needs_approval: tuple[str, ...] = ()
    case_open: bool = False
    # A link, address or message of ours is planned, waits for approval, is being made or was
    # perhaps made. The case names a link only after Razorpay has answered.
    own_step_open: bool = False
    # The same steps one by one, also the finished ones. It only tells whether one moved since.
    own_steps: tuple[str, ...] = ()
    # False: we do not know who the customer is, so a stop on another purchase stays unseen.
    person_known: bool = False

    @property
    def truth_version(self) -> int | None:
        """Grows with every new decision about any payment of the purchase, and never shrinks."""
        versions = [item.truth_version for item in self.payments if item.truth_version is not None]
        return sum(versions) if versions else None

    @property
    def digest(self) -> str:
        """The same digest means: the same facts. The moment of reading is no fact."""
        return _hash(self._content())

    def _content(self) -> dict[str, object]:
        content = asdict(self)
        del content["as_of"], content["own_steps"]
        content["purchase_ids"] = sorted(map(str, self.purchase_ids))
        return content

    def judged_digest(
        self,
        action: "IntendedAction",
        *,
        earlier: "Sequence[EarlierAllow]",
        hours: ContactHours,
        policy: GuardPolicy,
    ) -> str:
        """Of everything but the clock that an answer rests on."""
        return _hash(
            {
                "facts": self._content(),
                "action": action.value,
                "earlier": sorted((item.at.isoformat(), item.action.value) for item in earlier),
                "hours": asdict(hours),
                "policy": asdict(policy),
                "rules": RULES_VERSION,
            }
        )


def _hash(content: object) -> str:
    return hashlib.sha256(
        json.dumps(content, sort_keys=True, default=_text, separators=(",", ":")).encode()
    ).hexdigest()


def _text(value: object) -> str:
    return value.isoformat() if isinstance(value, datetime) else str(value)


@dataclass(frozen=True, slots=True)
class EarlierAllow:
    action: IntendedAction
    at: datetime


@dataclass(frozen=True, slots=True)
class SafeRoute:
    """How to ask for the money: on the order that exists. Razorpay takes one payment for it.

    A new order or link beside it could be paid as well, and then the customer paid twice.
    """

    order_id: str
    kind: str = "existing_order"
    make_no_new_order: bool = True


@dataclass(frozen=True, slots=True)
class GuardAnswer:
    verdict: Verdict
    reason: GuardReason
    answered_at: datetime
    truth_version: int | None = None
    evidence_digest: str | None = None
    # The names of the rules behind the reason.
    details: tuple[str, ...] = ()
    # Only beside "wait": asking earlier gives the same answer.
    try_again_at: datetime | None = None
    route: SafeRoute | None = None
    purchase_id: UUID | None = field(default=None, repr=False)
    rules_version: str = RULES_VERSION
    visibility: str = ORDER_VISIBILITY

    def __post_init__(self) -> None:
        if self.answered_at.tzinfo is None or self.answered_at.utcoffset() is None:
            raise ValueError("The time of an answer must be timezone-aware")
        if self.verdict is Verdict.ALLOW and (
            self.route is None or self.truth_version is None or self.evidence_digest is None
        ):
            raise ValueError("Allow names the truth it rests on and the safe route")
        if self.verdict is not Verdict.ALLOW and self.route is not None:
            raise ValueError("Only allow names a route")

    @property
    def valid_until(self) -> datetime:
        return self.answered_at + VALID_FOR

    def may_act_at(self, moment: datetime) -> bool:
        """What an agent checks right before it acts. After the end it asks again."""
        return self.verdict is Verdict.ALLOW and self.answered_at <= moment < self.valid_until


_RUNNING: Final = frozenset(
    {RecoveryGuardrail.DUPLICATE_PAYMENT_LINK.value, RecoveryGuardrail.PAY_ADDRESS_LIVE.value}
)
_STOPPED: Final = frozenset(
    {
        RecoveryGuardrail.EMERGENCY_STOP_GLOBAL.value,
        RecoveryGuardrail.EMERGENCY_STOP_ACCOUNT.value,
    }
)
_LIMIT: Final = frozenset(
    {
        RecoveryGuardrail.CONTACT_LIMIT_REACHED.value,
        RecoveryGuardrail.MAX_ATTEMPTS_REACHED.value,
    }
)
_ENDED: Final = frozenset({RecoveryGuardrail.CASE_TERMINAL.value})

_NEEDS_SOMEBODY: Final = frozenset(
    {
        GuardReason.POSSIBLE_DOUBLE_PAYMENT,
        GuardReason.ORDERS_NOT_CLEAR,
        GuardReason.AMOUNT_CHANGED,
        GuardReason.MESSAGE_WAITS,
        GuardReason.PROMISED,
        GuardReason.STOPPED_BY_OPERATOR,
        GuardReason.ALREADY_RUNNING,
        GuardReason.RULES_SAY_WAIT,
    }
)


def was_refunded(states: Collection[PaymentStatus]) -> bool:
    """The purchase keeps its mark "paid" after a refund. An authorized payment is still money."""
    return PaymentStatus.REFUNDED in states and not (
        {PaymentStatus.CAPTURED, PaymentStatus.AUTHORIZED} & set(states)
    )


def judge(
    facts: GuardFacts,
    action: IntendedAction,
    *,
    earlier: Sequence[EarlierAllow],
    hours: ContactHours,
    now: datetime,
    policy: GuardPolicy | None = None,
) -> GuardAnswer:
    """The first rule that applies answers. What speaks most strongly against it comes first."""
    policy = policy or GuardPolicy()
    digest = facts.judged_digest(action, earlier=earlier, hours=hours, policy=policy)

    def answer(
        verdict: Verdict,
        reason: GuardReason,
        *,
        details: Sequence[str] = (),
        again: datetime | None = None,
        route: SafeRoute | None = None,
    ) -> GuardAnswer:
        return GuardAnswer(
            verdict,
            reason,
            now,
            facts.truth_version,
            digest,
            tuple(details),
            again if again is None or again > now else now + TRY_AGAIN_AFTER,
            route,
            facts.purchase_id,
        )

    def deny(reason: GuardReason, *details: str) -> GuardAnswer:
        return answer(Verdict.DENY, reason, details=details)

    def wait(reason: GuardReason, *details: str, until: datetime | None = None) -> GuardAnswer:
        pause = TRY_LATER_AFTER if reason in _NEEDS_SOMEBODY else TRY_AGAIN_AFTER
        return answer(Verdict.WAIT, reason, details=details, again=until or now + pause)

    states = {item.status for item in facts.payments}
    if was_refunded(states):
        return deny(GuardReason.REFUNDED)
    if facts.marked_paid or PaymentStatus.CAPTURED in states:
        return deny(GuardReason.ALREADY_PAID)
    if facts.asked_to_stop:
        return deny(GuardReason.ASKED_TO_STOP)
    if facts.disputed:
        return deny(GuardReason.DISPUTE)
    if facts.shop_stop is not None and not can_change_again(facts.shop_stop):
        return deny(GuardReason.PURCHASE_ENDED, facts.shop_stop.value)
    # --- From here on we have to know that nothing was paid. ---
    if PaymentStatus.CONFLICTING in states:
        return wait(GuardReason.RECORDS_DISAGREE)
    if states & {PaymentStatus.AUTHORIZED, PaymentStatus.PENDING}:
        return wait(GuardReason.PAYMENT_IN_PROGRESS)
    if not states or states != {PaymentStatus.FAILED}:
        return wait(GuardReason.PAYMENT_NOT_DECIDED)
    oldest = min(
        (item.last_verified_at for item in facts.payments if item.last_verified_at is not None),
        default=None,
    )
    if (
        oldest is None
        or any(item.last_verified_at is None for item in facts.payments)
        or not timedelta(0) <= now - oldest <= policy.truth_max_age
    ):
        return wait(GuardReason.TRUTH_TOO_OLD)
    if facts.double_payment_open:
        return wait(GuardReason.POSSIBLE_DOUBLE_PAYMENT)
    if facts.orders_not_clear or len(facts.order_ids) != 1:
        # With two open orders the customer could pay both.
        return wait(GuardReason.ORDERS_NOT_CLEAR)
    if facts.shop_stop is not None:
        return wait(GuardReason.AMOUNT_CHANGED, facts.shop_stop.value)
    if facts.message_waits:
        return wait(GuardReason.MESSAGE_WAITS)
    if facts.promise is not None:
        return wait(GuardReason.PROMISED, facts.promise.reason.value, until=facts.promise.until)
    named = set(facts.guardrails)
    if named & _STOPPED:
        return wait(GuardReason.STOPPED_BY_OPERATOR)
    if facts.own_step_open or named & _RUNNING:
        return wait(GuardReason.ALREADY_RUNNING)
    if not facts.case_open or named & _ENDED:
        # No case yet, or it was closed. The customer may still be paying by themselves.
        return (
            deny(GuardReason.RECOVERY_ENDED)
            if named & _ENDED
            else wait(GuardReason.RULES_SAY_WAIT, "no_open_recovery_case")
        )
    if action.reaches_the_customer:
        if facts.contact_refusal is not None:
            return deny(GuardReason.NO_PERMISSION, facts.contact_refusal)
        # An allow is counted as a message. We never learn whether the agent sent it.
        contacts = [item.at for item in earlier if item.action.reaches_the_customer]
        if facts.messages_sent + len(contacts) >= policy.maximum_messages:
            return deny(GuardReason.CONTACT_LIMIT)
        last = max(
            [*contacts, *([facts.last_contact_at] if facts.last_contact_at else [])], default=None
        )
        if last is not None and now < last + policy.quiet_period:
            return wait(GuardReason.CONTACTED_RECENTLY, until=last + policy.quiet_period)
    if named & _LIMIT:
        return deny(GuardReason.CONTACT_LIMIT, *sorted(named & _LIMIT))
    if any(now < item.at + VALID_FOR for item in earlier):
        last_allow = max(item.at for item in earlier)
        return wait(GuardReason.JUST_ALLOWED, until=last_allow + VALID_FOR)
    charges = [item.at for item in earlier if item.action is IntendedAction.CHARGE]
    if charges and any(
        item.last_answer_at is None or item.last_answer_at < max(charges) + VALID_FOR
        for item in facts.payments
    ):
        # The agent may have charged. Only an answer of Razorpay from after that time can show it.
        return wait(GuardReason.JUST_ALLOWED, until=now + VALID_FOR)
    if action is IntendedAction.CHARGE and len(charges) >= policy.maximum_charges:
        return deny(GuardReason.CHARGE_LIMIT)
    if facts.needs_approval:
        return deny(GuardReason.ONLY_THE_PRODUCT, *facts.needs_approval)
    if not facts.rules_allow:
        return wait(GuardReason.RULES_SAY_WAIT, *facts.guardrails)
    if action.reaches_the_customer and not (hours.is_open(now) and hours.is_open(now + VALID_FOR)):
        # The whole two minutes have to be inside the hours.
        opening = hours.next_open(now + VALID_FOR)
        return wait(GuardReason.OUTSIDE_HOURS, until=opening)
    return answer(
        Verdict.ALLOW,
        GuardReason.NOTHING_AGAINST_IT,
        details=()
        if facts.person_known or not action.reaches_the_customer
        else ("a_stop_on_another_purchase_cannot_be_seen",),
        route=SafeRoute(facts.order_ids[0]),
    )


def without_facts(reason: GuardReason, *, now: datetime) -> GuardAnswer:
    """We could not look. That is "wait", whatever the agent wants to do."""
    return GuardAnswer(Verdict.WAIT, reason, now, try_again_at=now + TRY_AGAIN_AFTER)
