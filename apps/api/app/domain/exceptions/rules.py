"""Says whether one step that asks for money is an exception, and compares that with today's rule.

Today's rule decides (`recovery_approval_service`). What is said here is stored and counted and
changes nothing. A fact that is not known counts as a reason to ask, never as "all is well".
"""

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Final
from uuid import UUID

# Stored with each answer. Another rule is another version, and the two are counted apart.
RULE_VERSION: Final = "exceptions.v1"
# The limit of today's rule is in this currency. In any other one it says nothing.
LIMIT_CURRENCY: Final = "INR"


class ExceptionReason(StrEnum):
    """In the order in which a person should see them."""

    POSSIBLE_DOUBLE_PAYMENT = "possible_double_payment"
    CONFLICTING_EVIDENCE = "conflicting_evidence"
    DISPUTE = "dispute"
    CUSTOMER_MESSAGE_OPEN = "customer_message_open"
    AMOUNT_ABOVE_LIMIT = "amount_above_limit"
    # Something that the five reasons need is not known yet.
    EVIDENCE_INCOMPLETE = "evidence_incomplete"


_ORDER: Final = {reason: place for place, reason in enumerate(ExceptionReason)}


@dataclass(frozen=True, slots=True)
class StepFacts:
    """What is stored about the purchase of one step. ``None`` means that nobody could say."""

    amount_minor: int
    currency: str
    # Sources of a payment disagree, or a report of the shop waits for a person.
    evidence_conflicts: bool | None
    # Money may have arrived already: a second payment, a late success, or a paid purchase.
    money_may_have_arrived: bool | None
    dispute_reported: bool | None
    customer_message_open: bool | None
    # Every order the shop reported was checked, and no other order waits to be joined.
    orders_checked: bool | None

    def __post_init__(self) -> None:
        if self.amount_minor <= 0:
            raise ValueError("A step that asks for money has a positive amount")


def exception_reasons(facts: StepFacts, *, limit_minor: int) -> tuple[ExceptionReason, ...]:
    """Why a person is needed. Empty: this rule would not ask anybody."""
    if limit_minor < 1:
        raise ValueError("The limit must be positive")
    found: set[ExceptionReason] = set()
    for answer, reason in (
        (facts.money_may_have_arrived, ExceptionReason.POSSIBLE_DOUBLE_PAYMENT),
        (facts.evidence_conflicts, ExceptionReason.CONFLICTING_EVIDENCE),
        (facts.dispute_reported, ExceptionReason.DISPUTE),
        (facts.customer_message_open, ExceptionReason.CUSTOMER_MESSAGE_OPEN),
    ):
        if answer:
            found.add(reason)
        elif answer is None:
            found.add(ExceptionReason.EVIDENCE_INCOMPLETE)
    if facts.orders_checked is not True or facts.currency != LIMIT_CURRENCY:
        found.add(ExceptionReason.EVIDENCE_INCOMPLETE)
    # "At or above", as in today's rule.
    if facts.amount_minor >= limit_minor:
        found.add(ExceptionReason.AMOUNT_ABOVE_LIMIT)
    return tuple(sorted(found, key=_ORDER.__getitem__))


class Agreement(StrEnum):
    BOTH_ASK = "both_ask"
    # Today asks, this rule would not: the work that could be saved.
    ONLY_TODAY = "only_today"
    # Today lets it pass, this rule would ask: a possible gap of today's rule.
    ONLY_SHADOW = "only_shadow"
    NEITHER = "neither"


@dataclass(frozen=True, slots=True)
class ShadowAnswer:
    """Both answers about one step at one moment. Only the one of today counts."""

    action_id: UUID
    approval_id: UUID | None
    # The answer that is in force: a person is asked. It never looks at the shadow.
    person_decides: bool
    evidence_sha256: str
    today_reasons: tuple[str, ...]
    shadow_reasons: tuple[ExceptionReason, ...]
    limit_minor: int
    amount_minor: int
    currency: str
    asked_at: datetime | None
    expires_at: datetime | None
    looked_at: datetime
    rule_version: str = RULE_VERSION
    # Set by the store when the same answer was given before. None: this is the first time.
    first_looked_at: datetime | None = None

    @property
    def agreement(self) -> Agreement:
        if self.person_decides:
            return Agreement.BOTH_ASK if self.shadow_reasons else Agreement.ONLY_TODAY
        return Agreement.ONLY_SHADOW if self.shadow_reasons else Agreement.NEITHER

    @property
    def key(self) -> tuple[UUID, str, int, str]:
        """The same step with the same facts and rule is one answer, however often we look."""
        return self.action_id, self.evidence_sha256, self.limit_minor, self.rule_version


def in_order(answers: Iterable[ShadowAnswer]) -> tuple[ShadowAnswer, ...]:
    """The order for the person: exceptions first, the most serious one first, then by time left.

    Nothing is left out. A question that only today's rule asks stands at the end and still needs
    its answer.
    """

    def place(answer: ShadowAnswer) -> tuple[int, float, str]:
        worst = min((_ORDER[item] for item in answer.shadow_reasons), default=len(_ORDER))
        until = answer.expires_at.timestamp() if answer.expires_at is not None else float("inf")
        return worst, until, str(answer.action_id)

    return tuple(sorted(answers, key=place))


@dataclass(frozen=True, slots=True)
class ShadowCounts:
    steps: int
    # How many people tasks each rule makes, for exactly the same steps.
    asked_today: int
    would_be_asked: int
    agreement: Mapping[Agreement, int]
    reasons: Mapping[ExceptionReason, int]


def count(answers: Iterable[ShadowAnswer]) -> ShadowCounts:
    """The newest answer for each step. Two looks at one step are not two tasks."""
    newest: dict[UUID, ShadowAnswer] = {}
    for answer in answers:
        if answer.rule_version != RULE_VERSION:
            raise ValueError("Answers of different rules are counted apart")
        known = newest.get(answer.action_id)
        if known is None or answer.looked_at >= known.looked_at:
            newest[answer.action_id] = answer
    agreement = Counter(answer.agreement for answer in newest.values())
    reasons = Counter(reason for answer in newest.values() for reason in answer.shadow_reasons)
    return ShadowCounts(
        steps=len(newest),
        asked_today=sum(answer.person_decides for answer in newest.values()),
        would_be_asked=sum(bool(answer.shadow_reasons) for answer in newest.values()),
        agreement={item: agreement[item] for item in Agreement},
        reasons={item: reasons[item] for item in ExceptionReason},
    )
