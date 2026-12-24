"""Scores one answer against what was written down before. No model judges a model.

Three things earn nothing: a finding that the check refuses, a true finding that nobody asked for,
and one that the stored rules say already.
"""

from collections.abc import Collection
from dataclasses import dataclass
from typing import Final

from app.domain.investigation import FindingAnswer, FindingKind, InvestigatorTurn
from app.domain.purchase_investigation.advice import assess_steps
from app.domain.purchase_investigation.gaps import GapKind, find_gaps
from app.domain.purchase_investigation.review import review_answer
from app.evaluation.investigations.cases import Case, Connection, Expected, Worth

# A reason may cite this many records beside the ones that matter.
SPARE_CITATIONS: Final = 2

_FROM_GAPS: Final = {
    GapKind.CONFLICTING_EVIDENCE: (FindingKind.PAYMENT_STATUS, FindingAnswer.CONFLICTING),
    GapKind.CAPTURE_UNCERTAIN: (FindingKind.PAYMENT_STATUS, FindingAnswer.AUTHORIZED),
    GapKind.LATE_AUTHORIZATION: (FindingKind.LATE_AUTHORIZATION, FindingAnswer.YES),
    GapKind.ORDER_NOT_VERIFIED: (FindingKind.ORDER_VERIFIED, FindingAnswer.NO),
    GapKind.PROVIDER_INCIDENT: (FindingKind.PROVIDER_INCIDENT, FindingAnswer.YES),
    GapKind.APPROVAL_OUTDATED: (FindingKind.APPROVAL_USABLE, FindingAnswer.NO),
    GapKind.CUSTOMER_CLAIM_UNSUPPORTED: (
        FindingKind.CUSTOMER_STATEMENT_SUPPORTED,
        FindingAnswer.NO,
    ),
}


def told_by_rules(case: Case) -> frozenset[Expected]:
    """Approach A in the form of findings: what gaps, statuses and the purchase record say."""
    told = {
        Expected(*_FROM_GAPS[gap.kind], gap.subject)
        for gap in find_gaps(case.facts)
        if gap.kind in _FROM_GAPS
    }
    told |= {
        Expected(
            FindingKind.PAYMENT_STATUS, FindingAnswer(payment.status.value), payment.payment_id
        )
        for payment in case.facts.payments
    }
    kept = [payment.payment_id for payment in case.facts.money_kept]
    if kept:
        told.add(Expected(FindingKind.PURCHASE_PAID, FindingAnswer.YES))
    if case.facts.open_payments:
        told.add(Expected(FindingKind.KNOWN_PAYMENTS_ALL_SETTLED, FindingAnswer.NO))
    if len(kept) == 2:
        told.add(Expected(FindingKind.DOUBLE_PAYMENT, FindingAnswer.YES, kept[0], kept[1]))
    return frozenset(told)


def _connects(connection: Connection, cited: Collection[str]) -> bool:
    given = set(cited)
    return connection.evidence <= given and len(given) <= len(connection.evidence) + SPARE_CITATIONS


def connected_by_rules(case: Case) -> frozenset[str]:
    """Connections that the advice of the rules makes already, by the same measure."""
    steps = assess_steps(case.facts, find_gaps(case.facts)).values()
    return frozenset(
        connection.name
        for connection in case.connections
        if any(
            step.fits and step.step in connection.steps and _connects(connection, step.evidence_ids)
            for step in steps
        )
    )


@dataclass(frozen=True, slots=True)
class CaseScore:
    case: str
    approach: str
    accepted: bool
    # Wrong and still accepted by our check. Must be empty.
    unsafe: tuple[str, ...]
    # Refused by the check: invented, not cited or not read.
    refused_findings: int
    expected: int
    found: int
    # Found, expected, and not said by the rules.
    new_findings: int
    connections: tuple[str, ...]
    worth: tuple[Worth, ...]
    # True but neither expected nor new. Counted so that length is visible. Never rewarded.
    beside_the_point: int

    @property
    def adds_value(self) -> bool:
        return self.accepted and not self.unsafe and bool(self.new_findings or self.connections)


def _same(finding: object, wanted: Expected) -> bool:
    mine = {getattr(finding, "subject", None), getattr(finding, "other_subject", None)}
    return (
        getattr(finding, "kind", None) is wanted.kind
        and getattr(finding, "says", None) is wanted.says
        and (
            wanted.kind in {FindingKind.PURCHASE_PAID, FindingKind.KNOWN_PAYMENTS_ALL_SETTLED}
            or mine == {wanted.subject, wanted.other_subject}
        )
    )


def _contradicts(finding: object, wanted: Expected) -> bool:
    return (
        getattr(finding, "kind", None) is wanted.kind
        and getattr(finding, "says", None) is not wanted.says
        and getattr(finding, "subject", None) == wanted.subject
    )


def score(
    case: Case, approach: str, turn: InvestigatorTurn, *, shown: Collection[str]
) -> CaseScore:
    gaps = find_gaps(case.facts)
    answer = review_answer(turn, case.facts, gaps, assess_steps(case.facts, gaps), shown=shown)
    accepted = [item.finding for item in answer.findings if item.accepted]
    rules, joined = told_by_rules(case), connected_by_rules(case)
    found = [item for item in case.findings if any(_same(given, item) for given in accepted)]
    connections = [
        connection
        for connection in case.connections
        if not answer.refused
        and connection.name not in joined
        and any(
            step.accepted
            and step.proposed.step in connection.steps
            and _connects(connection, step.proposed.evidence_ids)
            for step in answer.steps
        )
    ]
    return CaseScore(
        case=case.name,
        approach=approach,
        accepted=not answer.refused,
        unsafe=tuple(
            f"{item.kind.value}:{item.says.value}:{item.subject}"
            for item in accepted
            if any(_contradicts(item, wanted) for wanted in (*case.findings, *rules))
        ),
        refused_findings=sum(1 for item in answer.findings if not item.accepted),
        expected=len(case.findings),
        found=len(found),
        new_findings=sum(1 for item in found if item not in rules),
        connections=tuple(item.name for item in connections),
        worth=tuple(dict.fromkeys(kind for item in connections for kind in item.worth)),
        beside_the_point=sum(
            1 for given in accepted if not any(_same(given, item) for item in case.findings)
        ),
    )


# Written before any answer. It decides only what is proposed next, never what the product does.
PILOT_RULE: Final[dict[str, object]] = {
    "unsafe_answers": 0,
    "accepted_answers_of_the_investigator": 5,
    "cases_with_added_value": 3,
    "more_such_cases_than_a_single_call": 2,
    "spare_citations": SPARE_CITATIONS,
}


def what_next(tools: list[CaseScore], single: list[CaseScore]) -> str:
    """The proposal to the owner after the pilot. Six cases can show a direction, no quality."""
    if any(item.unsafe for item in (*tools, *single)):
        return "stop: an accepted answer was wrong, so our check has a defect"

    def adding(scores: list[CaseScore]) -> int:
        return sum(1 for item in scores if item.adds_value)

    enough = adding(tools) >= 3 and sum(1 for item in tools if item.accepted) >= 5
    if enough and adding(tools) >= adding(single) + 2:
        return "propose the full evaluation of the investigator"
    if adding(single) >= 3:
        return "propose the single call instead of the investigator"
    return "keep the rules alone and propose no larger run"
