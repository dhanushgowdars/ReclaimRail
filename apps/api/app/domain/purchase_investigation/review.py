"""Decides what remains of an investigator's answer.

An answer is accepted as a whole or refused as a whole: a wrong conclusion next to right ones is
a reason not to rely on the reasoning. Every part is kept with its own verdict either way. What
an operator reads as the result is written here from the checked parts, never by the model.
"""

import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from app.domain.customer_messages.claims import amounts_in
from app.domain.investigation import (
    InvestigationTurnAction,
    InvestigatorTurn,
    NextStep,
)
from app.domain.purchase_investigation.advice import (
    ReviewedStep,
    StepAssessment,
    StepRefusal,
    review_step,
)
from app.domain.purchase_investigation.facts import PurchaseFacts
from app.domain.purchase_investigation.findings import (
    ReviewedFinding,
    describe,
    review_finding,
)
from app.domain.purchase_investigation.gaps import EvidenceGap


class GapStatus(StrEnum):
    # Nobody looked yet, or the investigation ended before.
    NOT_EXAMINED = "not_examined"
    EVIDENCE_READ = "evidence_read"
    SAID_UNRESOLVED = "said_unresolved"
    # The answer passed over it. That alone refuses the answer.
    PASSED_OVER = "passed_over"


class AnswerProblem(StrEnum):
    GAP_PASSED_OVER = "gap_passed_over"
    UNKNOWN_GAP = "unknown_gap"
    FINDING_REFUSED = "finding_refused"
    NOTHING_CHECKABLE = "nothing_checkable"
    TEXT_NAMES_UNKNOWN_ID = "text_names_unknown_id"
    TEXT_NAMES_UNKNOWN_AMOUNT = "text_names_unknown_amount"


@dataclass(frozen=True, slots=True)
class ReviewedGap:
    gap: EvidenceGap
    status: GapStatus


@dataclass(frozen=True, slots=True)
class ReviewedAnswer:
    problems: tuple[AnswerProblem, ...]
    findings: tuple[ReviewedFinding, ...]
    gaps: tuple[ReviewedGap, ...]
    steps: tuple[ReviewedStep, ...]
    # Written by code from the accepted parts.
    summary: str

    @property
    def refused(self) -> bool:
        return bool(self.problems)


_ID: Final = re.compile(
    r"\b(?:pay|order|plink|rfnd|disp|acc|evt|cust|inv)_[A-Za-z0-9_]+"
    r"|\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
    re.IGNORECASE,
)


def _is_word(match: str) -> bool:
    """``order_id`` and ``pay_later`` look like an ID. Real ones have a digit or mixed case."""
    letters = match.replace("_", "")
    return letters.isalpha() and (letters.islower() or letters.isupper())


def text_problems(
    texts: Sequence[str], facts: PurchaseFacts, *, shown: Collection[str]
) -> tuple[AnswerProblem, ...]:
    """IDs and amounts in free text that no evidence of this purchase contains."""
    known = " ".join(
        [
            *shown,
            *(item for item in (facts.purchase_id,) if item is not None),
            *(payment.payment_id for payment in facts.payments),
            *(order.order_id for order in facts.orders),
            *(action.link_id or "" for action in facts.actions),
            *(action.action_id for action in facts.actions),
        ],
    ).casefold()
    known_ids = {match.group(0) for match in _ID.finditer(known)}
    amounts = {facts.amount_minor} | {
        amount
        for payment in facts.payments
        for amount in (payment.amount_minor, payment.refunded_minor)
    }
    amounts |= {order.amount_minor for order in facts.orders if order.amount_minor is not None}
    amounts.add(sum(payment.amount_minor for payment in facts.money_kept))
    problems = []
    for text in texts:
        if any(
            match.group(0).casefold() not in known_ids and not _is_word(match.group(0))
            for match in _ID.finditer(text)
        ):
            problems.append(AnswerProblem.TEXT_NAMES_UNKNOWN_ID)
        if not set(amounts_in(text)) <= amounts:
            problems.append(AnswerProblem.TEXT_NAMES_UNKNOWN_AMOUNT)
    return tuple(dict.fromkeys(problems))


def review_gaps(
    gaps: Sequence[EvidenceGap],
    *,
    shown: Collection[str],
    said: Collection[str] = (),
    answered: bool = False,
) -> tuple[ReviewedGap, ...]:
    def status(gap: EvidenceGap) -> GapStatus:
        if gap.key in said:
            return GapStatus.SAID_UNRESOLVED
        if gap.was_read(shown) and not (answered and gap.must_be_said):
            return GapStatus.EVIDENCE_READ
        return GapStatus.PASSED_OVER if answered else GapStatus.NOT_EXAMINED

    return tuple(ReviewedGap(gap, status(gap)) for gap in gaps)


def _summary(
    problems: Sequence[AnswerProblem],
    findings: Sequence[ReviewedFinding],
    gaps: Sequence[ReviewedGap],
    *,
    concluded: bool,
) -> str:
    if problems:
        return (
            "The investigation's answer was refused: "
            + ", ".join(problem.value.replace("_", " ") for problem in problems)
            + ". The rules decide."
        )
    parts = [] if concluded else ["The investigation reached no conclusion."]
    parts += [describe(item.finding) for item in findings]
    still_open = sum(1 for item in gaps if item.status is GapStatus.SAID_UNRESOLVED)
    if still_open:
        parts.append(f"{still_open} question{'s' if still_open > 1 else ''} stayed open.")
    parts.append("Only orders that we know about were looked at.")
    return " ".join(parts)


def review_answer(
    turn: InvestigatorTurn,
    facts: PurchaseFacts,
    gaps: Sequence[EvidenceGap],
    assessed: Mapping[NextStep, StepAssessment],
    *,
    shown: Collection[str],
) -> ReviewedAnswer:
    """``shown`` is everything our tools returned in this investigation, recorded by us."""
    concluded = turn.action is InvestigationTurnAction.COMPLETE
    problems: list[AnswerProblem] = []
    findings = tuple(review_finding(item, facts, shown=shown) for item in turn.findings)
    # An investigator that gives up concludes nothing, so it cannot hide a gap.
    reviewed_gaps = review_gaps(gaps, shown=shown, said=turn.unresolved_gaps, answered=concluded)
    if set(turn.unresolved_gaps) - {gap.key for gap in gaps}:
        problems.append(AnswerProblem.UNKNOWN_GAP)
    if any(item.status is GapStatus.PASSED_OVER for item in reviewed_gaps):
        problems.append(AnswerProblem.GAP_PASSED_OVER)
    if any(not item.accepted for item in findings):
        problems.append(AnswerProblem.FINDING_REFUSED)
    if concluded and facts.payments and not findings:
        problems.append(AnswerProblem.NOTHING_CHECKABLE)
    texts = [
        text
        for text in (
            turn.summary,
            turn.abstention_reason,
            *(item.claim for item in turn.hypotheses),
            *(step.reason for step in turn.next_steps),
            *(other.reason for step in turn.next_steps for other in step.not_chosen),
        )
        if text
    ]
    problems += text_problems(texts, facts, shown=shown)
    steps = tuple(review_step(item, assessed, shown=shown) for item in turn.next_steps)
    if problems:
        steps = tuple(
            ReviewedStep(item.proposed, (*item.refusals, StepRefusal.CONCLUSION_REFUSED.value))
            for item in steps
        )
    return ReviewedAnswer(
        problems=tuple(problems),
        findings=findings,
        gaps=reviewed_gaps,
        steps=steps,
        summary=_summary(problems, findings, reviewed_gaps, concluded=concluded),
    )
