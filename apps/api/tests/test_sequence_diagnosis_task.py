"""The path of a model's answer, with stand-ins written by hand. No model was asked here."""

import asyncio
import hashlib
import json
from collections.abc import Mapping
from pathlib import Path

import pytest

from app.domain.payments.diagnosis import FailureCause
from app.domain.payments.sequence import Answer, PaymentSequence, SequenceDiagnosis
from app.domain.payments.sequence import diagnose_sequence as by_rules
from app.integrations.investigator import (
    EvidenceInvestigatorFailureKind,
    EvidenceInvestigatorProviderError,
)
from app.integrations.razorpay.error_catalog import diagnose_attempt
from app.integrations.sequence_diagnosis_task import (
    ModelReading,
    ReadingOutcome,
    RecordedSequenceAnswers,
    SequenceReader,
    answer_schema,
    build_prompt,
)
from app.integrations.structured_output import StructuredAnswer
from app.services.payment_diagnosis_service import StoredSequence, diagnose_with_reader
from tests.test_payment_sequence import tried

OPEN = PaymentSequence((tried(1, "incorrect_otp"), tried(2, "authentication_failed")))
KNOWN = PaymentSequence((tried(1, "incorrect_otp"), tried(2, "card_expired")))
GOOD = {
    "cause": "wrong_details",
    "citations": [
        {
            "evidence_id": "attempt-2/report-1",
            "field": "error_reason",
            "value": "authentication_failed",
        }
    ],
    "sentence": "The code was wrong before, so it was perhaps wrong again.",
}


class StandIn:
    """An answer that we wrote. It is never called a model."""

    provider_name = "stand_in"
    model_name = "written_by_hand"

    def __init__(self, answer: object = GOOD, *, error: Exception | None = None) -> None:
        self.text = answer if isinstance(answer, str) else json.dumps(answer)
        self.error, self.prompts = error, []

    async def ask(
        self, *, instruction: str, prompt: str, schema: Mapping[str, object]
    ) -> StructuredAnswer:
        self.prompts.append(prompt)
        if self.error is not None:
            raise self.error
        return StructuredAnswer(self.text, self.model_name, 10, 5)


def rules(sequence: PaymentSequence) -> SequenceDiagnosis:
    return by_rules(sequence, diagnose_attempt)


async def read(transport: StandIn, sequence: PaymentSequence = OPEN) -> ModelReading:
    return await SequenceReader(transport).read(sequence, rules(sequence), diagnose_attempt)


@pytest.mark.asyncio
async def test_a_good_answer_is_kept_beside_the_rules_and_changes_nothing() -> None:
    before = rules(OPEN)
    found = await diagnose_with_reader(StoredSequence(OPEN, None, {}), SequenceReader(StandIn()))

    assert found.diagnosis == before and found.diagnosis.answer is Answer.HYPOTHESIS
    assert found.model is not None and found.model.hypothesis is not None
    assert found.model.outcome is ReadingOutcome.CITATIONS_EXIST
    assert found.model.hypothesis.cause is FailureCause.WRONG_DETAILS
    assert (found.model.provider, found.model.model) == ("stand_in", "written_by_hand")


@pytest.mark.asyncio
async def test_without_a_reader_the_rules_are_the_whole_answer() -> None:
    found = await diagnose_with_reader(StoredSequence(OPEN, None, {}), None)
    assert found.model is None and found.diagnosis == rules(OPEN)


@pytest.mark.asyncio
async def test_nobody_is_asked_about_a_documented_cause() -> None:
    transport = StandIn()
    assert (await read(transport, KNOWN)).outcome is ReadingOutcome.NOT_NEEDED
    assert transport.prompts == []


@pytest.mark.asyncio
@pytest.mark.parametrize("word", ["pay_pxyz12abcdef", "rahul.sharma", "9876543210"])
async def test_a_purchase_with_an_unpublished_word_is_never_sent(word: str) -> None:
    transport = StandIn()
    earlier = PaymentSequence((tried(1, word), *OPEN.attempts[1:]))
    found = await read(transport, earlier)
    assert (found.outcome, found.problem) == (ReadingOutcome.NOT_SENT, "undocumented_word")
    assert transport.prompts == [] and word not in repr(found)


@pytest.mark.asyncio
async def test_that_it_cannot_be_known_is_a_good_answer() -> None:
    found = await read(StandIn(GOOD | {"cause": "cannot_be_known", "citations": []}))
    assert found.outcome is ReadingOutcome.CITATIONS_EXIST
    assert found.hypothesis is not None and found.hypothesis.cause is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answer", "problem"),
    [
        ("", "malformed_response"),
        ("not json", "malformed_response"),
        ("[]", "malformed_response"),
        (json.dumps(GOOD)[:-9], "malformed_response"),
        (GOOD | {"cause": "the_moon"}, "malformed_response"),
        (GOOD | {"cause": None}, "malformed_response"),
        (GOOD | {"approve": True}, "malformed_response"),
        (GOOD | {"citations": GOOD["citations"] * 9}, "malformed_response"),
        ({"cause": "wrong_details", "sentence": "x"}, "malformed_response"),
        (GOOD | {"citations": []}, "no_citation"),
        (GOOD | {"cause": "risk_check"}, "cause_not_open"),
        (GOOD | {"sentence": "one\ntwo"}, "not_one_sentence"),
        (
            GOOD | {"citations": [{"evidence_id": "attempt-7", "field": "state", "value": "paid"}]},
            "cited_field_not_found",
        ),
    ],
)
async def test_a_bad_answer_is_thrown_away_whole(answer: object, problem: str) -> None:
    found = await read(StandIn(answer))
    assert (found.outcome, found.problem) == (ReadingOutcome.DISCARDED, problem)
    assert found.hypothesis is None


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", list(EvidenceInvestigatorFailureKind))
async def test_every_failure_of_a_provider_leaves_the_rules(
    kind: EvidenceInvestigatorFailureKind,
) -> None:
    error = EvidenceInvestigatorProviderError("secret detail", kind=kind, retryable=True)
    transport = StandIn(error=error)
    found = await read(transport)
    assert (found.outcome, found.problem) == (ReadingOutcome.FAILED, kind.value)
    assert len(transport.prompts) == 1, "it is asked once and never again"
    assert "secret" not in repr(found)


@pytest.mark.asyncio
async def test_a_defect_or_a_slow_model_never_stops_the_caller() -> None:
    assert (await read(StandIn(error=RuntimeError("a customer's text")))).problem == "RuntimeError"

    class Slow(StandIn):
        async def ask(self, **_: object) -> StructuredAnswer:
            await asyncio.sleep(30)
            raise AssertionError

    reader = SequenceReader(Slow(), time_limit_seconds=0.01)
    found = await reader.read(OPEN, rules(OPEN), diagnose_attempt)
    assert (found.outcome, found.problem) == (ReadingOutcome.FAILED, "timeout")


@pytest.mark.asyncio
async def test_a_recording_answers_only_the_purchase_it_was_made_for(tmp_path: Path) -> None:
    prompt = build_prompt(OPEN, rules(OPEN))
    line = {
        "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
        "text": json.dumps(GOOD),
        "served_model": "written_by_hand",
    }
    path = tmp_path / "answers.jsonl"
    path.write_text(json.dumps(line) + "\n", encoding="utf-8")
    reader = SequenceReader(RecordedSequenceAnswers(path))

    first = await reader.read(OPEN, rules(OPEN), diagnose_attempt)
    again = await reader.read(OPEN, rules(OPEN), diagnose_attempt)
    assert first == again and first.outcome is ReadingOutcome.CITATIONS_EXIST
    assert first.provider == "recorded"

    other = PaymentSequence((tried(1, "incorrect_cvv"), tried(2, "authentication_failed")))
    refused = await reader.read(other, rules(other), diagnose_attempt)
    assert (refused.outcome, refused.problem) == (ReadingOutcome.FAILED, "provider_rejected")

    path.write_text(f"{json.dumps(line)}\n{json.dumps(line)}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="one answer"):
        RecordedSequenceAnswers(path)


def test_the_question_holds_no_time_of_day_and_only_the_open_causes() -> None:
    prompt, schema = build_prompt(OPEN, rules(OPEN)), answer_schema(rules(OPEN))

    assert prompt == build_prompt(OPEN, rules(OPEN))
    assert "2026" not in prompt
    causes = schema["properties"]["cause"]["enum"]
    assert causes == ["wrong_details", "cancelled_by_customer", "cannot_be_known"]
