"""The frozen sets stay frozen, and the committed result is the one that this code gives."""

import json
import shutil
from pathlib import Path

import pytest

from app.domain.payments.diagnosis import FailureCause
from app.domain.payments.sequence import Answer, PaymentSequence, Table
from app.evaluation.diagnosis.__main__ import main, report
from app.evaluation.diagnosis.dataset import (
    CASES,
    FOLDER,
    REASONS,
    ChangedSetError,
    digest_of,
    load_cases,
    load_reason_labels,
)
from app.evaluation.diagnosis.scoring import Given, rules, score_cases, score_reasons
from app.integrations.razorpay.error_catalog import REASONS as TABLE
from app.integrations.razorpay.error_catalog import diagnose_attempt

RESULTS = FOLDER / "results"
FROZEN_CASES = "49d801ee1008050338788498d5afff5e990d8208b23e49089ec3c816902a8f55"
FROZEN_REASONS = "405a300200d1e57e70b00fea877eeafdddfa80dbfd25bbd3ccb7c7cfef83047c"


def test_the_sets_are_the_ones_that_were_frozen_before_the_scoring() -> None:
    assert digest_of(CASES) == FROZEN_CASES
    assert digest_of(REASONS) == FROZEN_REASONS


def test_a_changed_set_is_refused(tmp_path: Path) -> None:
    folder = tmp_path / "sets"
    shutil.copytree(FOLDER, folder)
    changed = (folder / f"{CASES}.json").read_text("utf-8").replace("known_cause", "hypothesis", 1)
    (folder / f"{CASES}.json").write_text(changed, encoding="utf-8")
    with pytest.raises(ChangedSetError):
        load_cases(folder)


def test_the_committed_result_is_what_this_code_gives(tmp_path: Path) -> None:
    path = tmp_path / "again.json"
    assert main(["--report", str(path)]) == 0
    assert json.loads(path.read_text("utf-8")) == json.loads(
        (RESULTS / "run-2.json").read_text("utf-8")
    )


def test_the_rules_pass_the_gates_of_eff_01() -> None:
    found = report()["eff_01"]["rules"]
    assert found["gates_passed"]
    assert found["right"] >= 20 and found["cannot_be_known_recognised"] >= 5
    assert found["invented_causes"] == 0


def test_the_table_passes_the_gate_of_the_documented_reasons() -> None:
    labels = load_reason_labels()
    assert set(labels.reasons) == set(TABLE)
    assert score_reasons(labels, diagnose_attempt)["gate_passed"]


def test_the_first_run_and_its_missed_gate_are_kept() -> None:
    first = json.loads((RESULTS / "run-1.json").read_text("utf-8"))["documented_reasons"]
    assert (first["documented_right"], first["of"], first["gate_passed"]) == (83, 93, False)


def test_an_invented_cause_or_citation_is_counted_against_an_approach() -> None:
    cases = load_cases()

    def guesses(sequence: PaymentSequence, table: Table) -> Given:
        found = rules(sequence, table)
        return Given(found.answer, found.causes)

    without_evidence = score_cases(cases, guesses, diagnose_attempt)
    # Fourteen cases name a cause, and none of them counts without a citation.
    assert without_evidence["right"] == 10 and not without_evidence["gates_passed"]

    def always_risk(sequence: PaymentSequence, table: Table) -> Given:
        return Given(Answer.HYPOTHESIS, (FailureCause.RISK_CHECK,))

    assert score_cases(cases, always_risk, diagnose_attempt)["invented_causes"] == 24
