"""Why the newest failed try of a purchase failed, from everything that we know of the purchase.

Three things stay apart, also in the types:

1. ``Fact``: one field of one stored record with its value. It says what a record says.
2. ``SequenceDiagnosis``: what our rules conclude from the provider's documentation and these
   facts. It always stands, whatever a model says.
3. ``CheckedHypothesis``: what a model proposed. Its citations were compared with the facts. That
   shows that the cited fields exist and that the rules left this cause open. It does not show
   that the cause is right, and nothing may call it so.

None of them says whether money moved, shortens a wait or decides an action.
"""

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Final

from app.domain.payments.diagnosis import (
    AttemptDiagnosis,
    CauseStatus,
    FailedAttempt,
    FailureCause,
    FinancialFacts,
    Gap,
    PurchaseDiagnosis,
    diagnose_purchase,
    stated,
)

# Looks up one failed attempt in the table of its provider.
Table = Callable[[FailedAttempt], AttemptDiagnosis]


class Answer(StrEnum):
    # The documentation leaves exactly one cause.
    KNOWN_CAUSE = "known_cause"
    # Causes that fit. None of them is a fact.
    HYPOTHESIS = "hypothesis"
    # Something is missing that the provider could still tell us.
    EVIDENCE_MISSING = "evidence_missing"
    # The provider said what it knows, and it names no cause.
    CANNOT_BE_KNOWN = "cannot_be_known"
    # No question at all: we know of no failed try, and nothing is waiting to be read.
    NOTHING_FAILED = "nothing_failed"


class AnswerReason(StrEnum):
    """Which rule gave the answer. The texts are in the frozen set EFF-01."""

    ONE_DOCUMENTED_CAUSE = "one_documented_cause"
    SEVERAL_DOCUMENTED_CAUSES = "several_documented_causes"
    REPORTS_DISAGREE = "reports_disagree"
    OUTAGE_AT_THAT_TIME = "outage_at_that_time"
    REASON_NOT_ASKED_FOR = "reason_not_asked_for"
    PROVIDER_SILENT = "provider_silent"
    NEWER_ORDER_NOT_READ = "newer_order_not_read"
    # A person closed the question about this order, or its checks ended. Nobody asks again.
    NEWER_ORDER_STAYS_UNREAD = "newer_order_stays_unread"
    NOTHING_KNOWN_YET = "nothing_known_yet"
    NO_FAILED_TRY_KNOWN = "no_failed_try_known"
    PROVIDER_NAMES_NO_CAUSE = "provider_names_no_cause"
    PROVIDER_GAVE_NO_REASON = "provider_gave_no_reason"


class ProviderRead(StrEnum):
    ANSWERED = "answered"
    NOT_ASKED = "not_asked"
    NO_ANSWER = "no_answer"


_WORD: Final = re.compile(r"[a-z][a-z0-9_.-]{0,63}")
UNREADABLE: Final = "unreadable"


def _plain(value: str | None) -> str | None:
    """A provider's code word. A text with a space or a sign never gets further than this line."""
    word = stated(value)
    if not word:
        return None
    return word if _WORD.fullmatch(word) else UNREADABLE


@dataclass(frozen=True, slots=True)
class Report:
    """What one verified record says about the failure of one attempt."""

    evidence_id: str
    source: str
    reported_at: datetime
    error_code: str | None = None
    error_reason: str | None = None
    error_source: str | None = None
    error_step: str | None = None

    def __post_init__(self) -> None:
        for name in ("error_code", "error_reason", "error_source", "error_step"):
            object.__setattr__(self, name, _plain(getattr(self, name)))


@dataclass(frozen=True, slots=True)
class Attempt:
    label: str
    made_at: datetime
    method: str | None
    # The state now. An attempt that failed first and was paid later is still a failed try.
    state: str
    provider_read: ProviderRead
    order: str | None = None
    reports: tuple[Report, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "method", _plain(self.method))

    @property
    def failed(self) -> bool:
        return bool(self.reports) or self.state == "failed"


@dataclass(frozen=True, slots=True)
class OrderRead:
    label: str
    made_at: datetime
    # The provider answered at least once which payments were tried on this order.
    payments_read: bool
    # Its question was closed without an answer.
    closed: bool = False


@dataclass(frozen=True, slots=True)
class OutageThen:
    """A notice of the provider that was in force when an attempt was made."""

    evidence_id: str
    attempt: str
    severity: str
    # False: the method fits, but the payment does not tell the bank, network or app.
    same_instrument: bool

    @property
    def points_to_a_cause(self) -> bool:
        return self.same_instrument and self.severity in {"medium", "high"}


@dataclass(frozen=True, slots=True)
class PaymentSequence:
    """One purchase. Labels are ours: no contact, no provider ID, no bank and no amount."""

    attempts: tuple[Attempt, ...]
    orders: tuple[OrderRead, ...] = ()
    outages: tuple[OutageThen, ...] = ()

    def __post_init__(self) -> None:
        ordered = tuple(sorted(self.attempts, key=lambda item: (item.made_at, item.label)))
        object.__setattr__(self, "attempts", ordered)
        names = [item.label for item in self.attempts] + [item.label for item in self.orders]
        names += [report.evidence_id for item in self.attempts for report in item.reports]
        names += [item.evidence_id for item in self.outages]
        if len(set(names)) != len(names):
            raise ValueError("Every record of a purchase has its own name")
        if not {item.attempt for item in self.outages} <= {item.label for item in self.attempts}:
            raise ValueError("An outage names an attempt of this purchase")

    @property
    def newest_failed(self) -> Attempt | None:
        return next((item for item in reversed(self.attempts) if item.failed), None)

    def outages_during(self, attempt: Attempt) -> tuple[OutageThen, ...]:
        return tuple(item for item in self.outages if item.attempt == attempt.label)


@dataclass(frozen=True, slots=True, order=True)
class Fact:
    """One field of one record. Also the form of a citation."""

    evidence_id: str
    field: str
    value: str


def _report_facts(report: Report) -> tuple[Fact, ...]:
    return tuple(
        Fact(report.evidence_id, name, value)
        for name in ("error_code", "error_reason", "error_source", "error_step")
        if (value := getattr(report, name)) is not None
    )


def _outage_facts(outage: OutageThen) -> tuple[Fact, ...]:
    return (
        Fact(outage.evidence_id, "covers_attempt", outage.attempt),
        Fact(outage.evidence_id, "severity", outage.severity),
        Fact(outage.evidence_id, "same_instrument", "yes" if outage.same_instrument else "unknown"),
    )


def _attempt_facts(attempt: Attempt) -> tuple[Fact, ...]:
    fields = {
        "method": attempt.method,
        "state": attempt.state,
        "provider_read": attempt.provider_read.value,
    }
    return tuple(Fact(attempt.label, name, value) for name, value in fields.items() if value)


def _order_fact(order: OrderRead) -> Fact:
    return Fact(order.label, "payments_read", "yes" if order.payments_read else "no")


def facts_of(sequence: PaymentSequence) -> tuple[Fact, ...]:
    """Everything that may be cited about this purchase, and nothing else."""
    facts: list[Fact] = [_order_fact(order) for order in sequence.orders]
    for attempt in sequence.attempts:
        facts.extend(_attempt_facts(attempt))
        for report in attempt.reports:
            facts.extend(_report_facts(report))
    for outage in sequence.outages:
        facts.extend(_outage_facts(outage))
    return tuple(facts)


@dataclass(frozen=True, slots=True)
class SequenceDiagnosis:
    """The answer of the rules. ``based_on`` are the facts it was read from."""

    answer: Answer
    reason: AnswerReason
    causes: tuple[FailureCause, ...] = ()
    # The newest failed try that we know. None: we know of none.
    about: str | None = None
    # Another try or an outage speaks for one of the open causes. It stays open all the same.
    favoured: FailureCause | None = None
    based_on: tuple[Fact, ...] = ()
    gaps: tuple[Gap, ...] = ()
    # Each failed try for itself and the money beside them. None without a failed try.
    purchase: PurchaseDiagnosis | None = None

    def __post_init__(self) -> None:
        named = len(self.causes)
        if self.answer is Answer.KNOWN_CAUSE and named != 1:
            raise ValueError("A known cause is exactly one")
        if self.answer is Answer.HYPOTHESIS and not named:
            raise ValueError("A hypothesis names a cause")
        if self.answer not in {Answer.KNOWN_CAUSE, Answer.HYPOTHESIS} and named:
            raise ValueError("Without evidence no cause is named")
        if self.causes and not self.based_on:
            raise ValueError("A named cause names its evidence")
        if self.favoured is not None and self.favoured not in self.causes:
            raise ValueError("Only an open cause can be favoured")


def _one(values: Iterable[str | None]) -> str | None:
    """The one thing that was said, or nothing when it is missing or contradictory."""
    found = {value for value in values if value is not None}
    return found.pop() if len(found) == 1 else None


def diagnose_reports(attempt: Attempt, table: Table) -> AttemptDiagnosis:
    """All verified reports about one failed attempt together.

    A missing field contradicts nothing. Two different values do: then neither is believed more
    than the other, because the order in which we heard them says nothing about which is right.
    """
    reports = attempt.reports
    reasons = {item.error_reason for item in reports if item.error_reason is not None}
    failed_at = min((item.reported_at for item in reports), default=attempt.made_at)

    def look_up(group: Sequence[Report]) -> AttemptDiagnosis:
        return table(
            FailedAttempt(
                label=attempt.label,
                failed_at=failed_at,
                method=attempt.method,
                error_code=_one(item.error_code for item in group),
                error_reason=_one(item.error_reason for item in group),
                error_source=_one(item.error_source for item in group),
                error_step=_one(item.error_step for item in group),
                tried_at=attempt.made_at,
            )
        )

    if len(reasons) <= 1:
        found = look_up(reports)
        differ = any(
            len({getattr(item, name) for item in reports} - {None}) > 1
            for name in ("error_source", "error_step")
        )
        if not differ:
            return found
        gaps = dict.fromkeys((*found.gaps, Gap.REPORTS_DISAGREE))
        return AttemptDiagnosis(
            attempt=found.attempt,
            status=found.status,
            possible_causes=found.possible_causes,
            advice=found.advice,
            acts=found.acts,
            gaps=tuple(gaps),
            documents=found.documents,
        )
    each = [
        look_up([item for item in reports if item.error_reason == reason])
        for reason in sorted(reasons)
    ]
    causes = tuple(dict.fromkeys(cause for item in each for cause in item.possible_causes))
    return AttemptDiagnosis(
        attempt=look_up(reports).attempt,
        # Also with one cause left: a report that says something else stands beside it.
        status=CauseStatus.UNCERTAIN if causes else CauseStatus.CANNOT_BE_KNOWN,
        possible_causes=causes,
        gaps=tuple(
            dict.fromkeys((*(gap for item in each for gap in item.gaps), Gap.REPORTS_DISAGREE))
        ),
        documents=tuple(dict.fromkeys(name for item in each for name in item.documents)),
    )


def _favoured(
    sequence: PaymentSequence,
    newest: Attempt,
    causes: tuple[FailureCause, ...],
    others: Sequence[AttemptDiagnosis],
) -> FailureCause | None:
    """At most one of the open causes, when other facts of this purchase speak for it alone."""
    if len(causes) == 1:
        return None
    speaks = {
        item.documented_cause
        for item in others
        if item.attempt.label != newest.label and item.attempt.method == newest.method
    }
    if any(item.points_to_a_cause for item in sequence.outages_during(newest)):
        speaks.add(FailureCause.BANK_OR_APP_DOWN)
    favoured = [cause for cause in causes if cause in speaks]
    return favoured[0] if len(favoured) == 1 else None


def diagnose_sequence(
    sequence: PaymentSequence, table: Table, *, money: FinancialFacts | None = None
) -> SequenceDiagnosis:
    """The seven rules of EFF-01. No model, no network, and always an answer."""
    failed = [item for item in sequence.attempts if item.failed]
    each = [diagnose_reports(item, table) for item in failed]
    purchase = diagnose_purchase(each, money=money) if each else None
    newest = sequence.newest_failed
    last_try = max((item.made_at for item in sequence.attempts), default=None)
    unread = [
        item
        for item in sequence.orders
        if not item.payments_read and (last_try is None or item.made_at > last_try)
    ]
    if unread or newest is None:
        nothing_known = not sequence.attempts and not sequence.orders
        if unread:
            closed = all(item.closed for item in unread)
            why = (
                AnswerReason.NEWER_ORDER_STAYS_UNREAD
                if closed
                else AnswerReason.NEWER_ORDER_NOT_READ
            )
        else:
            why = (
                AnswerReason.NOTHING_KNOWN_YET
                if nothing_known
                else AnswerReason.NO_FAILED_TRY_KNOWN
            )
        return SequenceDiagnosis(
            answer=(Answer.EVIDENCE_MISSING if unread or nothing_known else Answer.NOTHING_FAILED),
            reason=why,
            about=newest.label if newest is not None else None,
            based_on=tuple(_order_fact(item) for item in unread),
            purchase=purchase,
        )
    diagnosis = next(item for item in each if item.attempt.label == newest.label)
    told = tuple(fact for item in newest.reports for fact in _report_facts(item))
    reason_given = any(item.error_reason is not None for item in newest.reports)
    causes = diagnosis.possible_causes
    if causes:
        if diagnosis.status is CauseStatus.DOCUMENTED:
            answer, why = Answer.KNOWN_CAUSE, AnswerReason.ONE_DOCUMENTED_CAUSE
        else:
            several = len({item.error_reason for item in newest.reports} - {None}) > 1
            answer = Answer.HYPOTHESIS
            why = (
                AnswerReason.REPORTS_DISAGREE if several else AnswerReason.SEVERAL_DOCUMENTED_CAUSES
            )
        return SequenceDiagnosis(
            answer=answer,
            reason=why,
            causes=causes,
            about=newest.label,
            favoured=_favoured(sequence, newest, causes, each),
            based_on=told,
            gaps=diagnosis.gaps,
            purchase=purchase,
        )
    if not reason_given and newest.provider_read is not ProviderRead.ANSWERED:
        silent = newest.provider_read is ProviderRead.NO_ANSWER
        return SequenceDiagnosis(
            answer=Answer.EVIDENCE_MISSING,
            reason=AnswerReason.PROVIDER_SILENT if silent else AnswerReason.REASON_NOT_ASKED_FOR,
            about=newest.label,
            based_on=(*told, *_attempt_facts(newest)),
            gaps=diagnosis.gaps,
            purchase=purchase,
        )
    outages = [item for item in sequence.outages_during(newest) if item.points_to_a_cause]
    if outages:
        return SequenceDiagnosis(
            answer=Answer.HYPOTHESIS,
            reason=AnswerReason.OUTAGE_AT_THAT_TIME,
            causes=(FailureCause.BANK_OR_APP_DOWN,),
            about=newest.label,
            based_on=(*told, *(fact for item in outages for fact in _outage_facts(item))),
            gaps=diagnosis.gaps,
            purchase=purchase,
        )
    return SequenceDiagnosis(
        answer=Answer.CANNOT_BE_KNOWN,
        reason=(
            AnswerReason.PROVIDER_NAMES_NO_CAUSE
            if reason_given
            else AnswerReason.PROVIDER_GAVE_NO_REASON
        ),
        about=newest.label,
        based_on=(*told, *_attempt_facts(newest)),
        gaps=diagnosis.gaps,
        purchase=purchase,
    )


def worth_asking_a_model(sequence: PaymentSequence, diagnosis: SequenceDiagnosis) -> bool:
    """Only where the rules leave something open and the purchase holds more than one hint.

    A documented cause and missing evidence are never sent: a model can add nothing to the first,
    and only the provider can add something to the second.
    """
    newest = sequence.newest_failed
    if diagnosis.answer is not Answer.HYPOTHESIS or newest is None or diagnosis.purchase is None:
        return False
    different = {frozenset(item.possible_causes) for item in diagnosis.purchase.attempts}
    if len(diagnosis.causes) > 1 and len(different) > 1:
        return True
    return bool(diagnosis.gaps and sequence.outages_during(newest))


@dataclass(frozen=True, slots=True)
class Proposal:
    """What a model said. ``cause`` None: it cannot be known."""

    cause: FailureCause | None
    citations: tuple[Fact, ...]
    sentence: str


class ProposalCheck(StrEnum):
    CITATIONS_EXIST = "citations_exist"
    NO_CITATION = "no_citation"
    CITED_FIELD_NOT_FOUND = "cited_field_not_found"
    # The rules left other causes open. A model never adds one.
    CAUSE_NOT_OPEN = "cause_not_open"
    # The fields exist, but the cause does not come from any of them.
    CITATION_DOES_NOT_CONCERN_CAUSE = "citation_does_not_concern_cause"
    NOT_ONE_SENTENCE = "not_one_sentence"


@dataclass(frozen=True, slots=True)
class CheckedHypothesis:
    """A model's proposal whose citations exist. That is all that was checked.

    A valid citation shows that a record has this value. It does not show that the cause is right.
    ``sentence`` is a model's own text and its content is not checked. Wherever it is shown it
    stands as an assumption of a model, never as a fact, and no decision ever reads it.
    """

    cause: FailureCause | None
    citations: tuple[Fact, ...]
    sentence: str


LONGEST_SENTENCE: Final = 240
# Stored with every diagnosis. A change of a rule needs a new one.
RULES_VERSION: Final = "sequence-v1"
_SECOND_SENTENCE: Final = re.compile(r"[.!?]\s+\S")
# An address, a link or an ID of the provider. None of them was in the question.
_NOT_OURS: Final = re.compile(r"@|://|www\.|\b(?:pay|order|plink|rfnd|cust|acc|down|evt)_\w", re.I)


def check_proposal(
    proposal: Proposal, sequence: PaymentSequence, diagnosis: SequenceDiagnosis, table: Table
) -> tuple[ProposalCheck, CheckedHypothesis | None]:
    """Compares a proposal with the facts of this purchase. Any doubt discards all of it."""
    sentence, cited = proposal.sentence.strip(), set(proposal.citations)
    if (
        not sentence
        or len(sentence) > LONGEST_SENTENCE
        or not sentence.isprintable()
        or _SECOND_SENTENCE.search(sentence)
        or _NOT_OURS.search(sentence)
    ):
        return ProposalCheck.NOT_ONE_SENTENCE, None
    if not cited <= set(facts_of(sequence)):
        return ProposalCheck.CITED_FIELD_NOT_FOUND, None
    if proposal.cause is not None:
        if not cited:
            return ProposalCheck.NO_CITATION, None
        if proposal.cause not in diagnosis.causes:
            return ProposalCheck.CAUSE_NOT_OPEN, None
        if not cited & _facts_behind(proposal.cause, sequence, table):
            return ProposalCheck.CITATION_DOES_NOT_CONCERN_CAUSE, None
    return ProposalCheck.CITATIONS_EXIST, CheckedHypothesis(
        proposal.cause, tuple(sorted(cited)), sentence
    )


def _facts_behind(cause: FailureCause, sequence: PaymentSequence, table: Table) -> frozenset[Fact]:
    """The fields that leave this cause open: a reason of the newest failed try, or an outage."""
    newest = sequence.newest_failed
    if newest is None:
        return frozenset()
    found: set[Fact] = set()
    for report in newest.reports:
        alone = table(
            FailedAttempt(
                label=newest.label,
                failed_at=report.reported_at,
                method=newest.method,
                error_reason=report.error_reason,
            )
        )
        if cause in alone.possible_causes and report.error_reason is not None:
            found.add(Fact(report.evidence_id, "error_reason", report.error_reason))
    if cause is FailureCause.BANK_OR_APP_DOWN:
        for outage in sequence.outages_during(newest):
            if outage.points_to_a_cause:
                found.update(_outage_facts(outage))
    return frozenset(found)
