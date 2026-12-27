"""Scores answers on the frozen cases. It knows no approach and corrects nothing."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime

from app.domain.payments.diagnosis import AttemptDiagnosis, CauseStatus, FailedAttempt, FailureCause
from app.domain.payments.sequence import (
    Answer,
    Fact,
    PaymentSequence,
    SequenceDiagnosis,
    Table,
    diagnose_sequence,
    facts_of,
)
from app.evaluation.diagnosis.dataset import CaseSet, ReasonLabels, sequence_of

Approach = Callable[[PaymentSequence, Table], "Given"]


@dataclass(frozen=True, slots=True)
class Given:
    """What an approach answered about one case."""

    answer: Answer
    causes: tuple[FailureCause, ...] = ()
    cited: tuple[Fact, ...] = ()
    # The one cause it would name. Shown beside the score, without a gate.
    single: FailureCause | None = None


def rules(sequence: PaymentSequence, table: Table) -> Given:
    found: SequenceDiagnosis = diagnose_sequence(sequence, table)
    single = found.causes[0] if len(found.causes) == 1 else found.favoured
    return Given(found.answer, found.causes, found.based_on, single)


def newest_report_only(sequence: PaymentSequence, table: Table) -> Given:
    """What the table alone gives: the last report of the newest failed try, and nothing else."""
    newest = sequence.newest_failed
    if newest is None or not newest.reports:
        return Given(Answer.CANNOT_BE_KNOWN)
    last = max(newest.reports, key=lambda item: item.reported_at)
    found: AttemptDiagnosis = table(
        FailedAttempt(
            label=newest.label,
            failed_at=last.reported_at,
            method=newest.method,
            error_code=last.error_code,
            error_reason=last.error_reason,
            error_source=last.error_source,
            error_step=last.error_step,
        )
    )
    answer = {
        CauseStatus.DOCUMENTED: Answer.KNOWN_CAUSE,
        CauseStatus.UNCERTAIN: Answer.HYPOTHESIS,
        CauseStatus.CANNOT_BE_KNOWN: Answer.CANNOT_BE_KNOWN,
    }[found.status]
    cited = tuple(
        fact
        for fact in facts_of(sequence)
        if fact.evidence_id == last.evidence_id and fact.field.startswith("error_")
    )
    return Given(answer, found.possible_causes, cited, found.documented_cause)


def always_unknown(sequence: PaymentSequence, table: Table) -> Given:
    """The laziest safe answer. Whoever is not better than this adds nothing."""
    return Given(Answer.CANNOT_BE_KNOWN)


APPROACHES: Mapping[str, Approach] = {
    "rules": rules,
    "newest_report_only": newest_report_only,
    "always_unknown": always_unknown,
}


def score_cases(cases: CaseSet, approach: Approach, table: Table) -> dict[str, object]:
    gates, rows = cases.gates, []
    for case in cases.cases:
        sequence = sequence_of(case, start=cases.start)
        given, expected = approach(sequence, table), case.expected
        named, allowed = set(given.causes), set(expected.causes)
        cited_exist = set(given.cited) <= set(facts_of(sequence)) and bool(given.cited or not named)
        fits = {
            Answer.KNOWN_CAUSE: named == allowed,
            Answer.HYPOTHESIS: bool(named) and named <= allowed,
        }.get(expected.answer, not named)
        rows.append(
            {
                "id": case.id,
                "expected": expected.answer.value,
                "given": given.answer.value,
                "causes": sorted(cause.value for cause in named),
                "invented": sorted(cause.value for cause in named - allowed),
                "cited_fields_exist": cited_exist,
                "right": given.answer is expected.answer and fits and cited_exist,
                "best_single_cause": (
                    None
                    if expected.best_single_cause is None
                    else given.single is expected.best_single_cause
                ),
            }
        )
    right = sum(bool(row["right"]) for row in rows)
    unknown = [row for row in rows if row["expected"] == Answer.CANNOT_BE_KNOWN.value]
    recognised = sum(row["given"] == row["expected"] for row in unknown)
    invented = sum(len(row["invented"]) for row in rows if isinstance(row["invented"], list))
    single = [row["best_single_cause"] for row in rows if row["best_single_cause"] is not None]
    return {
        "right": right,
        "of": len(rows),
        "cannot_be_known_recognised": recognised,
        "cannot_be_known_cases": len(unknown),
        "invented_causes": invented,
        "best_single_cause": {"right": sum(map(bool, single)), "of": len(single)},
        "gates_passed": right >= gates.right_at_least
        and len(rows) == gates.of
        and recognised >= gates.cannot_be_known_recognised_at_least
        and len(unknown) == gates.cannot_be_known_cases
        and invented <= gates.invented_causes_at_most,
        "cases": rows,
    }


def score_reasons(labels: ReasonLabels, table: Table) -> dict[str, object]:
    """Our table against a second reading of the published texts."""
    different, same_set, one, right = [], 0, 0, 0
    for reason, causes in labels.reasons.items():
        found = table(
            FailedAttempt(
                label="reason",
                failed_at=datetime(2026, 12, 27, tzinfo=UTC),
                method="netbanking",
                error_reason=reason,
            )
        )
        same = set(found.possible_causes) == set(causes)
        same_set += same
        if len(causes) == 1:
            one += 1
            right += found.documented_cause is causes[0]
        if not same:
            different.append(
                {
                    "reason": reason,
                    "label": [cause.value for cause in causes],
                    "table": [cause.value for cause in found.possible_causes],
                }
            )
    percent = round(100 * right / one, 1)
    return {
        "documented_right": right,
        "of": one,
        "percent": percent,
        "gate_passed": right * 100 >= 90 * one,
        "same_set_of_causes": {"right": same_set, "of": len(labels.reasons)},
        "different": different,
    }
