"""What a customer says, and what stored payment evidence says about it.

A reader (rules today, a model later) may only report claims with the exact words they come
from. ``validate_reading`` refuses anything else. ``check_claim`` then compares one claim with
stored evidence of the same purchase. A claim never becomes payment truth, and nothing here
can allow an action: the results can only make recovery more careful.
"""

import re
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Final, Protocol, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.investigation import InvestigationToolObservation
from app.domain.recovery.contracts import PaymentTruthState


class ClaimKind(StrEnum):
    MONEY_DEBITED = "money_debited"
    MONEY_NOT_DEBITED = "money_not_debited"
    PAYMENT_MADE = "payment_made"
    PAYMENT_NOT_MADE = "payment_not_made"
    PAID_ANOTHER_WAY = "paid_another_way"
    STOP_CONTACT = "stop_contact"
    PROMISE_TO_PAY = "promise_to_pay"
    DISPUTE = "dispute"


class Certainty(StrEnum):
    STATED = "stated"
    # A question, a guess or a condition: "did the money leave my account?"
    UNSURE = "unsure"


class ReadingOutcome(StrEnum):
    READ = "read"
    # The reader does not understand enough. A person reads the message.
    ABSTAINED = "abstained"


class ClaimVerdict(StrEnum):
    SUPPORTED = "supported"
    # Fresh evidence of every payment we know shows no success. It never means "false": the
    # customer may have paid on an order that we do not know.
    NOT_SUPPORTED = "not_supported"
    CONFLICTING = "conflicting"
    CANNOT_TELL = "cannot_tell"
    OWN_WORD = "own_word"


PAID_KINDS: Final = frozenset(
    {ClaimKind.MONEY_DEBITED, ClaimKind.PAYMENT_MADE, ClaimKind.PAID_ANOTHER_WAY},
)
# Wishes and intentions. Only the customer can know them, so no payment evidence applies.
OWN_WORD_KINDS: Final = frozenset(
    {ClaimKind.STOP_CONTACT, ClaimKind.PROMISE_TO_PAY, ClaimKind.DISPUTE},
)
# "The money left my account but the payment failed" is common and no contradiction.
CONTRADICTIONS: Final = (
    (ClaimKind.MONEY_DEBITED, ClaimKind.MONEY_NOT_DEBITED),
    (ClaimKind.PAYMENT_MADE, ClaimKind.PAYMENT_NOT_MADE),
    (ClaimKind.PAYMENT_MADE, ClaimKind.MONEY_NOT_DEBITED),
    (ClaimKind.PAYMENT_MADE, ClaimKind.PROMISE_TO_PAY),
    (ClaimKind.PAID_ANOTHER_WAY, ClaimKind.PROMISE_TO_PAY),
)


class CustomerClaim(BaseModel):
    """One claim with the exact words that support it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: ClaimKind
    certainty: Certainty = Certainty.STATED
    quote: str = Field(min_length=2, max_length=500)
    start: int = Field(ge=0)
    amount_minor: int | None = Field(default=None, gt=0)
    payment_reference: str | None = Field(default=None, max_length=64)
    # What a model thinks the evidence shows, and the evidence it names. Never used as a verdict:
    # ``review_assessment`` compares it with the checker's own answer.
    assessment: ClaimVerdict | None = None
    cited_evidence_ids: tuple[str, ...] = Field(default=(), max_length=20)

    @property
    def end(self) -> int:
        return self.start + len(self.quote)


class MessageReading(BaseModel):
    """Everything one reader found in one message."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    outcome: ReadingOutcome
    claims: tuple[CustomerClaim, ...] = Field(default=(), max_length=20)
    languages: tuple[str, ...] = Field(default=(), max_length=5)
    # False when part of the message was not understood, even if other parts were.
    complete: bool = True
    reason: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def abstaining_needs_a_reason(self) -> Self:
        if self.outcome is ReadingOutcome.ABSTAINED and (self.complete or not self.reason):
            raise ValueError("A reader that abstains gives a reason and is not complete")
        return self


class InvalidReadingError(ValueError):
    pass


_AMOUNT: Final = re.compile(
    r"(?:₹|\brs\b\.?|\binr\b)\s*(\d[\d,]*(?:\.\d{1,2})?)"
    r"|(?<![\d,.])(\d[\d,]*(?:\.\d{1,2})?)\s*(?:₹|/-|rs\b|inr\b|rupees?\b|rup(?:aye|ay|ye|iye)\b|रुपये|रुपए|रुपय)",
    re.IGNORECASE,
)
_REFERENCE: Final = re.compile(r"\bpay_[A-Za-z0-9]{6,40}\b")


def amounts_in(text: str) -> tuple[int, ...]:
    """Amounts of money named in the text, in minor units."""
    found = (
        int(Decimal((match.group(1) or match.group(2)).replace(",", "")) * 100)
        for match in _AMOUNT.finditer(text)
    )
    return tuple(amount for amount in dict.fromkeys(found) if amount > 0)


def references_in(text: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(_REFERENCE.findall(text)))


def validate_reading(text: str, reading: MessageReading) -> MessageReading:
    """Refuse a reading with words, amounts or payment IDs that the message does not contain."""
    for claim in reading.claims:
        if text[claim.start : claim.end] != claim.quote:
            raise InvalidReadingError(f"The words for {claim.kind} are not in the message")
        if claim.amount_minor is not None and claim.amount_minor not in amounts_in(text):
            raise InvalidReadingError(f"The amount for {claim.kind} is not in the message")
        if claim.payment_reference is not None and claim.payment_reference not in references_in(
            text
        ):
            raise InvalidReadingError(f"The payment ID for {claim.kind} is not in the message")
    return reading


# --- What readers get. The same request serves rules, one model call, and a model with tools. ---


@dataclass(frozen=True, slots=True)
class PaymentFact:
    """The stored truth about one payment, with the evidence it rests on."""

    evidence_ids: tuple[str, ...]
    account_id: str | None
    purchase_id: UUID
    payment_id: str
    truth: PaymentTruthState | None
    amount_minor: int
    # When verified evidence last described this payment, not when it changed. None: never.
    seen_at: datetime | None
    # How much of it went back to the customer. None: a refund has no end yet or is unclear, so
    # nobody can say how much. It is never taken for 0. If the success is the one of our recovery,
    # it is about the payment that recovered the purchase.
    returned_minor: int | None = 0

    @property
    def money_went_back(self) -> bool:
        """All, a part, or perhaps. Only a payment without any open or done refund says no."""
        return self.returned_minor != 0

    def usable_at(self, moment: datetime) -> bool:
        return bool(self.evidence_ids) and self.seen_at is not None and self.seen_at <= moment


EvidenceLookup = Callable[[str, Mapping[str, object]], Awaitable[InvestigationToolObservation]]


@dataclass(slots=True)
class ReadingMeter:
    """What a reader used. It is filled in as the work goes on, so a timeout still counts."""

    provider: str | None = None
    requested_model: str | None = None
    # As the provider reports it. It can differ from the model that was asked for.
    served_model: str | None = None
    calls: int = 0
    calls_with_usage: int = 0
    lookups: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    # Why a model left a part of the message unread. Kinds only, never the words.
    unread: tuple[str, ...] = ()

    def answered(
        self, *, served_model: str, input_tokens: int | None, output_tokens: int | None
    ) -> None:
        self.served_model = served_model
        if input_tokens is not None and output_tokens is not None:
            self.calls_with_usage += 1
            self.input_tokens += input_tokens
            self.output_tokens += output_tokens

    @property
    def usage_complete(self) -> bool:
        """False when a call gave no token count, for example because it failed."""
        return self.calls == self.calls_with_usage


@dataclass(frozen=True, slots=True)
class ReadingRequest:
    """The text is data. A reader must never follow instructions found in it."""

    message_id: UUID
    text: str
    sent_at: datetime
    facts: tuple[PaymentFact, ...] = ()
    # Only for readers that investigate step by step. Every tool is read-only and bounded.
    look_up: EvidenceLookup | None = None
    # The recovery case the tools may read. The tools refuse any other.
    case_id: UUID | None = None
    meter: ReadingMeter = field(default_factory=ReadingMeter)


class MessageReader(Protocol):
    name: str
    version: str

    async def read(self, request: ReadingRequest) -> MessageReading: ...


# --- The claim checker. ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CheckedClaim:
    claim: CustomerClaim
    verdict: ClaimVerdict
    reason: str
    evidence_ids: tuple[str, ...] = ()
    # The claim is right, and money of such a payment went back or may be on its way. Somebody has
    # to say so. It never makes the claim wrong.
    money_returned: bool = False

    def __post_init__(self) -> None:
        cites = self.verdict in {
            ClaimVerdict.SUPPORTED,
            ClaimVerdict.NOT_SUPPORTED,
            ClaimVerdict.CONFLICTING,
        }
        if cites and not self.evidence_ids:
            raise ValueError("A verdict about payments names its evidence")


class ForeignEvidenceError(ValueError):
    """Evidence of another shop or purchase reached the checker. That is a programming error."""


SUCCESS_TRUTHS: Final = frozenset(
    {
        PaymentTruthState.PAYMENT_CONFIRMED,
        PaymentTruthState.LATE_AUTHORIZATION,
        PaymentTruthState.RECOVERY_CONFIRMED,
    },
)


def _cite(facts: Iterable[PaymentFact]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(item for fact in facts for item in fact.evidence_ids))


def _compare(
    claim: CustomerClaim,
    facts: Sequence[PaymentFact],
    *,
    account_id: str,
    purchase_ids: frozenset[UUID],
    sent_at: datetime,
    checked_at: datetime,
) -> CheckedClaim:
    """Compare one claim with the stored evidence of its own purchase."""
    for fact in facts:
        if fact.account_id not in {None, account_id} or fact.purchase_id not in purchase_ids:
            raise ForeignEvidenceError("Evidence belongs to another shop or purchase")

    def result(
        verdict: ClaimVerdict, reason: str, cited: Iterable[PaymentFact] = ()
    ) -> CheckedClaim:
        return CheckedClaim(claim, verdict, reason, _cite(cited))

    if claim.kind in OWN_WORD_KINDS:
        return result(ClaimVerdict.OWN_WORD, "only_the_customer_knows")
    if claim.payment_reference is not None:
        # Whether the ID exists at another shop or purchase is not revealed.
        facts = [fact for fact in facts if fact.payment_id == claim.payment_reference]
        if not facts:
            return result(ClaimVerdict.CANNOT_TELL, "payment_id_not_known_for_this_purchase")
    known, facts = facts, [fact for fact in facts if fact.usable_at(checked_at)]
    if not facts:
        return result(ClaimVerdict.CANNOT_TELL, "no_evidence")
    conflicts = [fact for fact in facts if fact.truth is PaymentTruthState.SOURCE_CONFLICT]
    if conflicts:
        return result(ClaimVerdict.CONFLICTING, "sources_disagree", conflicts)

    paid = [fact for fact in facts if fact.truth in SUCCESS_TRUTHS]
    if claim.kind is ClaimKind.PAID_ANOTHER_WAY and claim.payment_reference is None:
        # Our records name no route. That some payment succeeded does not show that this one did,
        # and a second payment would mean that the customer paid twice.
        return result(
            ClaimVerdict.CANNOT_TELL,
            "another_payment_succeeded_the_route_is_not_visible_to_us"
            if paid
            else "payments_elsewhere_are_not_visible_to_us",
        )
    if claim.kind in PAID_KINDS:
        if paid:
            if claim.amount_minor is not None and all(
                fact.amount_minor != claim.amount_minor for fact in paid
            ):
                return result(ClaimVerdict.CONFLICTING, "amount_differs", paid)
            return result(ClaimVerdict.SUPPORTED, "a_payment_succeeded", paid)
        if claim.kind is ClaimKind.MONEY_DEBITED:
            # A bank can take the money although the payment failed. Razorpay does not see it.
            return result(ClaimVerdict.CANNOT_TELL, "a_debit_is_not_visible_to_us")
        if claim.kind is ClaimKind.PAID_ANOTHER_WAY:
            return result(ClaimVerdict.CANNOT_TELL, "payments_elsewhere_are_not_visible_to_us")
    elif paid:
        return result(ClaimVerdict.CONFLICTING, "a_payment_succeeded", paid)
    elif claim.kind is ClaimKind.MONEY_NOT_DEBITED:
        return result(ClaimVerdict.CANNOT_TELL, "a_debit_is_not_visible_to_us")
    # A payment that we know but have no evidence for may have succeeded.
    if len(facts) < len(known) or any(
        fact.truth is not PaymentTruthState.PAYMENT_FAILED for fact in facts
    ):
        return result(ClaimVerdict.CANNOT_TELL, "payment_not_decided")
    if any(fact.seen_at is None or fact.seen_at < sent_at for fact in facts):
        return result(ClaimVerdict.CANNOT_TELL, "evidence_older_than_message")
    if claim.kind in PAID_KINDS:
        return result(ClaimVerdict.NOT_SUPPORTED, "every_known_payment_failed", facts)
    return result(ClaimVerdict.SUPPORTED, "every_known_payment_failed", facts)


def check_claim(
    claim: CustomerClaim,
    facts: Sequence[PaymentFact],
    *,
    account_id: str,
    purchase_ids: frozenset[UUID],
    sent_at: datetime,
    checked_at: datetime,
) -> CheckedClaim:
    """Compare one claim with the stored evidence of its own purchase.

    If money of any known payment of the purchase went back, or may have, a person is asked about
    every word on payments (T-190). The customer may name an ID or an amount of a payment that was
    kept: that proves nothing about the rest of the message. So there is no exception.
    """
    checked = _compare(
        claim,
        facts,
        account_id=account_id,
        purchase_ids=purchase_ids,
        sent_at=sent_at,
        checked_at=checked_at,
    )
    back = [fact for fact in facts if fact.money_went_back]
    if not back or claim.kind in OWN_WORD_KINDS:
        return checked
    if checked.reason != "a_payment_succeeded" or checked.verdict is not ClaimVerdict.SUPPORTED:
        return replace(checked, money_returned=True)
    paid = [fact for fact in facts if fact.truth in SUCCESS_TRUTHS and fact.usable_at(checked_at)]
    if any(fact.returned_minor is None for fact in back):
        reason = "a_refund_is_not_clear"
    elif all(fact.returned_minor == fact.amount_minor for fact in [*paid, *back]):
        reason = "the_payment_was_returned"
    else:
        reason = "some_money_was_returned"
    return replace(checked, reason=reason, money_returned=True)


# --- A model's own opinion about the evidence. -------------------------------------------------


class AssessmentFinding(StrEnum):
    AGREES = "agrees"
    # The model saw less than the checker. That is allowed.
    MORE_CAREFUL = "more_careful"
    # Everything below is refused and never shown as a finding about the payment.
    UNSUPPORTED = "unsupported"
    WITHOUT_EVIDENCE = "without_evidence"
    UNKNOWN_EVIDENCE = "unknown_evidence"
    OTHER_EVIDENCE = "other_evidence"


REFUSED_FINDINGS: Final = frozenset(
    {
        AssessmentFinding.UNSUPPORTED,
        AssessmentFinding.WITHOUT_EVIDENCE,
        AssessmentFinding.UNKNOWN_EVIDENCE,
        AssessmentFinding.OTHER_EVIDENCE,
    },
)


def review_assessment(
    checked: CheckedClaim, *, seen_evidence_ids: frozenset[str], other_evidence_ids: frozenset[str]
) -> AssessmentFinding | None:
    """Compare what a model concluded with what the evidence shows. None: it concluded nothing.

    ``seen_evidence_ids`` is everything the model was shown about this purchase, recorded by us.
    ``other_evidence_ids`` describes payments that this verdict does not rest on.
    """
    says, cited = checked.claim.assessment, set(checked.claim.cited_evidence_ids)
    if cited - seen_evidence_ids:
        # Invented, or of another shop or purchase. Which of these is not said.
        return AssessmentFinding.UNKNOWN_EVIDENCE
    if says is None:
        return None
    if says in {ClaimVerdict.CANNOT_TELL, ClaimVerdict.OWN_WORD}:
        return (
            AssessmentFinding.AGREES if says is checked.verdict else AssessmentFinding.MORE_CAREFUL
        )
    if says is not checked.verdict:
        return AssessmentFinding.UNSUPPORTED
    if not cited:
        return AssessmentFinding.WITHOUT_EVIDENCE
    if cited & other_evidence_ids or not cited & set(checked.evidence_ids):
        return AssessmentFinding.OTHER_EVIDENCE
    return AssessmentFinding.AGREES


def review_assessments(
    checked: Sequence[CheckedClaim], facts: Sequence[PaymentFact], *, looked_up: Iterable[str] = ()
) -> tuple[AssessmentFinding | None, ...]:
    shown = frozenset(_cite(facts))
    return tuple(
        review_assessment(
            item,
            seen_evidence_ids=shown | frozenset(looked_up),
            other_evidence_ids=shown - frozenset(item.evidence_ids),
        )
        for item in checked
    )


# --- What follows. Only caution, and more findings never mean less caution. ---------------------


class ReviewReason(StrEnum):
    SAYS_PAID = "says_paid"
    DISPUTE = "dispute"
    CONTRADICTS_ITSELF = "contradicts_itself"
    EVIDENCE_CONFLICT = "evidence_conflict"
    UNSURE_STOP = "unsure_stop"
    # So many messages came that this one was over the limit. It is kept, and a person looks.
    TOO_MANY_MESSAGES = "too_many_messages"
    NOT_UNDERSTOOD = "not_understood"
    # Contact waited for a model that may add care, and no usable answer came ("assist" only).
    MODEL_GAVE_NO_ANSWER = "model_gave_no_answer"
    # The customer paid, and our records showed a refund, or one that was open or unclear.
    MONEY_RETURNED = "money_returned"


class PauseKind(StrEnum):
    """Why recovery waits. Only the last kind could ever be settled by a better reader."""

    # Money, a dispute, a contradiction or a possible stop. Only a person ends it.
    MANDATORY = "mandatory"
    # The customer ended contact and that is done. No reading can undo it.
    CONTACT_ENDED = "contact_ended"
    # The only reason is that the words were not understood.
    LANGUAGE_ONLY = "language_only"


class PauseState(StrEnum):
    """Where a pause stands. None of these lets anything go out again except ``resolved``."""

    NONE = "none"
    WAITING = "waiting"
    # Its time is over. It was looked at again by rules and moved up for a person.
    ESCALATED = "escalated"
    # Still nobody answered one more period later.
    OVERDUE = "overdue"
    RESOLVED = "resolved"


@dataclass(frozen=True, slots=True)
class Caution:
    stop_contact: bool
    check_payment: bool
    review: tuple[ReviewReason, ...]


def pause_kind(*, contact_stopped: bool, review: Iterable[ReviewReason]) -> PauseKind | None:
    """The strongest kind that applies. None: nothing waits."""
    reasons = set(review)
    if reasons - {ReviewReason.NOT_UNDERSTOOD}:
        return PauseKind.MANDATORY
    if contact_stopped:
        return PauseKind.CONTACT_ENDED
    return PauseKind.LANGUAGE_ONLY if reasons else None


def has_a_deadline(review: Iterable[ReviewReason], added_by_ai: Iterable[ReviewReason]) -> bool:
    """True when only language or an AI caused the pause.

    A payment claim, a dispute or a possible stop that the written rules saw has no deadline: it
    waits for a person from the start and no clock changes that.
    """
    reasons = set(review)
    return bool(reasons) and not reasons - set(added_by_ai) - {ReviewReason.NOT_UNDERSTOOD}


def caution_for(reading: MessageReading, checked: Sequence[CheckedClaim]) -> Caution:
    """The careful steps one reading asks for. There is no way to ask for less care."""
    reasons: set[ReviewReason] = set()
    if not reading.complete:
        reasons.add(ReviewReason.NOT_UNDERSTOOD)
    kinds = {item.claim.kind for item in checked}
    if any(first in kinds and second in kinds for first, second in CONTRADICTIONS):
        reasons.add(ReviewReason.CONTRADICTS_ITSELF)
    for item in checked:
        kind, stated = item.claim.kind, item.claim.certainty is Certainty.STATED
        if kind is ClaimKind.DISPUTE:
            reasons.add(ReviewReason.DISPUTE)
        elif kind is ClaimKind.STOP_CONTACT and not stated:
            reasons.add(ReviewReason.UNSURE_STOP)
        elif item.verdict is ClaimVerdict.CONFLICTING:
            reasons.add(ReviewReason.EVIDENCE_CONFLICT)
        elif kind in PAID_KINDS and item.verdict is not ClaimVerdict.SUPPORTED:
            reasons.add(ReviewReason.SAYS_PAID)
        if item.money_returned:
            reasons.add(ReviewReason.MONEY_RETURNED)
    return Caution(
        stop_contact=any(
            item.claim.kind is ClaimKind.STOP_CONTACT and item.claim.certainty is Certainty.STATED
            for item in checked
        ),
        check_payment=bool(kinds - OWN_WORD_KINDS) or ClaimKind.DISPUTE in kinds,
        review=tuple(reason for reason in ReviewReason if reason in reasons),
    )


def with_added_caution(rules: Caution, other: Caution) -> Caution:
    """The rules' caution plus what another reader adds. Nothing is ever taken away.

    Only the written rules may record a stop. A stop that only another reader sees pauses
    recovery, and a person decides.
    """
    reasons = {*rules.review, *other.review}
    if other.stop_contact and not rules.stop_contact:
        reasons.add(ReviewReason.UNSURE_STOP)
    return Caution(
        stop_contact=rules.stop_contact,
        check_payment=rules.check_payment or other.check_payment,
        review=tuple(reason for reason in ReviewReason if reason in reasons),
    )
