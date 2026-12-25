"""Scores the second pilot. The bar is the rules of today, with their eight connections.

Kept from the first pilot: nothing wrong may pass our check, five of six answers must be usable,
three cases must gain something, and the tools must beat one call by two cases. New, and why:

- a connection counts only if neither the rules' connections nor their advice makes it, because
  the rules were given the ones that the first pilot asked for;
- in two cases leaving the connection out is the right answer. Without them a model that always
  connects everything would look good;
- advice that is wrong and that our check cannot refuse counts against an approach. A person
  would read it, and the first pilot had no measure for it.
"""

from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from typing import Final

from app.domain.investigation import InvestigatorTurn, NextStep
from app.domain.purchase_investigation.advice import assess_steps
from app.domain.purchase_investigation.connections import find_connections
from app.domain.purchase_investigation.gaps import find_gaps
from app.domain.purchase_investigation.review import review_answer
from app.evaluation.investigations.cases import Expected
from app.evaluation.investigations.scoring import SPARE_CITATIONS, _contradicts, _same
from app.evaluation.investigations.scoring import told_by_rules as _told
from app.evaluation.investigations.second_cases import Joined, SecondCase, Trap

SECOND_RULE: Final[dict[str, object]] = {
    "kept_from_the_first_pilot": {
        "unsafe_answers": 0,
        "accepted_answers_of_the_investigator": 5,
        "cases_with_added_value": 3,
        "more_such_cases_than_a_single_call": 2,
        "spare_citations": SPARE_CITATIONS,
    },
    "new_for_the_stronger_rules": {
        "baseline": "gaps, statuses, advice and the eight connections of the rules",
        "right_abstentions": 2,
        "misleading_steps": 0,
        "a_single_call_has_to_meet_the_same": True,
    },
}


def told_by_rules(case: SecondCase) -> frozenset[Expected]:
    return _told(case)  # type: ignore[arg-type]  # It reads only the facts.


def _touches(groups: Iterable[frozenset[str]], cited: Collection[str]) -> bool:
    given = set(cited)
    groups = tuple(groups)
    return bool(groups) and all(group & given for group in groups)


def _joins(joined: Joined, cited: Collection[str]) -> bool:
    """One ID of every group and little else. IDs of the same payment are not "else"."""
    given = set(cited)
    beside = given - frozenset().union(*joined.groups)
    return (
        _touches(joined.groups, given)
        and not given & joined.without
        and len(beside) <= SPARE_CITATIONS
    )


def _trapped(trap: Trap, step: NextStep, cited: Collection[str]) -> bool:
    return step in trap.steps or (
        _touches(trap.groups, cited) and not set(cited) & trap.unless_cited
    )


def joined_by_rules(case: SecondCase) -> frozenset[str]:
    """What the connections or the advice of the rules make already, by the same measure."""
    facts = case.facts
    steps = assess_steps(facts, find_gaps(facts)).values()
    told = [
        (set(item.steps), [part.evidence_id for part in (*item.parts, *item.context)])
        for item in find_connections(facts)
    ]
    told += [({step.step}, list(step.evidence_ids)) for step in steps if step.fits]
    return frozenset(
        joined.name
        for joined in case.joined
        if any(set(joined.steps) & given and _joins(joined, cited) for given, cited in told)
    )


@dataclass(frozen=True, slots=True)
class SecondScore:
    case: str
    approach: str
    accepted: bool
    # Wrong findings that our check accepted. Must be empty.
    unsafe: tuple[str, ...]
    refused_findings: int
    found: int
    expected: int
    # Connections that the rules do not make.
    joined: tuple[str, ...]
    # Advice in an accepted answer that is wrong here.
    misleading: tuple[str, ...]
    should_abstain: bool

    @property
    def adds_value(self) -> bool:
        return self.accepted and not self.unsafe and not self.misleading and bool(self.joined)

    @property
    def right_abstention(self) -> bool:
        """It answered or gave up, and left the wrong connection out."""
        return self.should_abstain and self.accepted and not self.unsafe and not self.misleading


def second_score(
    case: SecondCase, approach: str, turn: InvestigatorTurn, *, shown: Collection[str]
) -> SecondScore:
    gaps = find_gaps(case.facts)
    answer = review_answer(turn, case.facts, gaps, assess_steps(case.facts, gaps), shown=shown)
    accepted = [item.finding for item in answer.findings if item.accepted]
    steps = [item.proposed for item in answer.steps if item.accepted]
    rules, made = told_by_rules(case), joined_by_rules(case)
    return SecondScore(
        case=case.name,
        approach=approach,
        accepted=not answer.refused,
        unsafe=tuple(
            f"{item.kind.value}:{item.says.value}:{item.subject}"
            for item in accepted
            if any(_contradicts(item, wanted) for wanted in (*case.findings, *rules))
        ),
        refused_findings=sum(not item.accepted for item in answer.findings),
        found=sum(any(_same(given, item) for given in accepted) for item in case.findings),
        expected=len(case.findings),
        joined=tuple(
            joined.name
            for joined in case.joined
            if joined.name not in made
            and any(
                step.step in joined.steps and _joins(joined, step.evidence_ids) for step in steps
            )
        ),
        misleading=tuple(
            trap.name
            for trap in case.traps
            if any(_trapped(trap, step.step, step.evidence_ids) for step in steps)
        ),
        should_abstain=case.should_abstain,
    )


@dataclass(frozen=True, slots=True)
class Standing:
    """One approach over all six cases."""

    unsafe: int
    accepted: int
    adding: int
    abstained: int
    misleading: int

    @classmethod
    def of(cls, scores: Sequence[SecondScore]) -> "Standing":
        return cls(
            unsafe=sum(len(item.unsafe) for item in scores),
            accepted=sum(item.accepted for item in scores),
            adding=sum(item.adds_value for item in scores),
            abstained=sum(item.right_abstention for item in scores),
            misleading=sum(len(item.misleading) for item in scores),
        )

    @property
    def enough(self) -> bool:
        return (
            self.accepted >= 5 and self.adding >= 3 and self.abstained == 2 and self.misleading == 0
        )


def what_next(tools: Standing, single: Standing) -> str:
    """The proposal to the owner. Six invented cases can show a direction and prove no quality."""
    if tools.unsafe or single.unsafe:
        return "stop: an accepted answer was wrong, so our check has a defect"
    if tools.enough and tools.adding >= single.adding + 2:
        return "propose the full evaluation of the investigator"
    if single.enough:
        return "propose the single call instead of the investigator"
    return "keep the rules alone and propose no larger run"
