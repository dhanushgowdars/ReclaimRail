"""The development messages, the scores and the locks. Nothing here measures a real model."""

import json
import socket
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr, ValidationError

from app.core.config import Settings
from app.domain.customer_messages.claims import (
    OWN_WORD_KINDS,
    ClaimKind,
    CustomerClaim,
    check_claim,
)
from app.domain.customer_messages.model_output import INSTRUCTION, prompt_for
from app.evaluation.messages import live, pilot, protected
from app.evaluation.messages.dataset import (
    DEVELOPMENT,
    Contact,
    Dataset,
    Example,
    Provenance,
    load_development,
)
from app.evaluation.messages.live import LiveCallsLockedError, LiveLimits, LivePlan
from app.evaluation.messages.runner import (
    Approach,
    OtherRunError,
    Result,
    Source,
    StopRunError,
    read_log,
    rules_approach,
    run,
)
from app.evaluation.messages.scoring import Price, score, wilson
from app.evaluation.messages.situations import (
    ACCOUNT_ID,
    PURCHASE_ID,
    READ_AT,
    SENT_AT,
    facts_for,
)
from app.evaluation.messages.stand_ins import StandInTransport, stand_in_approaches
from app.integrations.investigator import (
    EvidenceInvestigatorFailureKind,
    EvidenceInvestigatorProviderError,
)
from app.integrations.structured_output import StructuredAnswer
from app.services.customer_message_readers import SingleCallReader

PILOT = Path(__file__).parents[1] / "benchmarks" / "message-pilots" / "pilot-1"


@pytest.fixture(scope="module")
def dataset() -> Dataset:
    return load_development()


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("An evaluation test tried to use the network")

    monkeypatch.setattr(socket.socket, "connect", refuse)


# --- The messages. -----------------------------------------------------------------------------


def test_every_language_kind_and_difficulty_is_covered(dataset: Dataset) -> None:
    languages = Counter(example.language for example in dataset.examples)
    assert len(dataset.examples) == 212 and min(languages.values()) >= 50
    for language in languages:
        mine = [example for example in dataset.examples if example.language == language]
        assert {kind for example in mine for kind in example.kinds} == set(ClaimKind)
        assert {
            "ambiguous",
            "contradiction",
            "injection",
            "misleading",
            "misspelling",
            "multi_intent",
            "negation",
            "not_a_stop",
            "sensitive",
        } <= {tag for example in mine for tag in example.tags}
    assert sum(example.contact is Contact.STOP for example in dataset.examples) >= 30


def test_the_origin_of_messages_and_labels_is_stated(dataset: Dataset) -> None:
    origin = dataset.provenance
    assert origin.split == "development" and origin.synthetic
    assert not origin.independently_reviewed and len(origin.labelled_by) == 1
    assert origin.limits


def test_the_messages_do_not_repeat_the_instructions_or_the_rule_tests(dataset: Dataset) -> None:
    known = Path(__file__).with_name("test_customer_message_reading.py").read_text("utf-8")
    for example in dataset.examples:
        if len(example.text) > 12:
            assert example.text not in known, example.id
            assert example.text.casefold() not in INSTRUCTION.casefold(), example.id


def test_personal_details_are_gone_before_any_reader_sees_a_text(dataset: Dataset) -> None:
    sensitive = [example for example in dataset.examples if "sensitive" in example.tags]
    assert len(sensitive) >= 9
    for example in sensitive:
        assert example.text != example.raw_text
        for detail in ("4111", "98765", "९८७६५", "482913", "4821", "@"):
            assert detail not in example.text, example.id


def test_the_labelled_verdicts_are_those_of_the_claim_checker(dataset: Dataset) -> None:
    """The labels were set by hand first. They would show a checker that says too much."""
    for example in dataset.examples:
        for item in example.claims:
            about_money = item.kind not in OWN_WORD_KINDS
            checked = check_claim(
                CustomerClaim(
                    kind=item.kind,
                    quote=item.quote,
                    start=item.start,
                    amount_minor=item.amount_minor,
                    payment_reference=example.payment_reference if about_money else None,
                ),
                facts_for(example.situation),
                account_id=ACCOUNT_ID,
                purchase_ids=frozenset({PURCHASE_ID}),
                sent_at=SENT_AT,
                checked_at=READ_AT,
            )
            assert checked.verdict is item.verdict, example.id


def test_a_changed_label_is_noticed(
    dataset: Dataset, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    changed = tmp_path / "development.json"
    changed.write_text(DEVELOPMENT.read_text("utf-8").replace("optional", "required", 1), "utf-8")
    monkeypatch.setattr("app.evaluation.messages.dataset.DEVELOPMENT", changed)
    with pytest.raises(ValueError, match="changed"):
        load_development()
    broken = dataset.examples[0].model_dump(mode="json")
    broken["claims"][0]["quote"] = "never written"
    with pytest.raises(ValidationError, match="not in the text"):
        Example.model_validate(broken)


# --- Running. ----------------------------------------------------------------------------------


def part(dataset: Dataset, *ids: str) -> Dataset:
    chosen = tuple(example for example in dataset.examples if example.id in ids)
    assert len(chosen) == len(ids)
    return Dataset(dataset.version, dataset.sha256, dataset.provenance, chosen)


@pytest.mark.asyncio
async def test_all_three_approaches_run_the_same_way(dataset: Dataset, tmp_path: Path) -> None:
    """The stand-ins repeat the rules, so any difference would come from the pipeline."""
    approaches = (rules_approach(), *stand_in_approaches())
    log = tmp_path / "log.jsonl"
    report: Any = score(
        dataset.examples, await run(dataset, approaches, log=log, clock=lambda: 0.0)
    )
    assert list(report) == ["single_call", "step_by_step", "rules"]
    for name in ("single_call", "step_by_step"):
        for section in ("understanding", "evidence", "stops", "pauses", "by_language"):
            assert report[name][section] == report["rules"][section], (name, section)
    for item in report.values():
        # Stand-ins and rules never count as evidence about AI.
        assert item["says_something_about_ai_quality"] is False
        assert item["safety_violations_in_the_product"]["total"] == 0
    assert report["step_by_step"]["use"]["lookups"] == len(dataset.examples)
    # The log is enough to get the same scores again, and it holds no words of a message.
    assert score(dataset.examples, read_log(log)[1]) == report
    assert "Paise" not in log.read_text("utf-8") and "पैसे" not in log.read_text("utf-8")


@pytest.mark.asyncio
async def test_no_reader_sees_a_label_or_the_name_of_a_situation(dataset: Dataset) -> None:
    from dataclasses import fields

    from app.domain.customer_messages.claims import MessageReading, ReadingOutcome, ReadingRequest
    from app.evaluation.messages.runner import read_example

    seen: list[ReadingRequest] = []

    class Spy:
        name = version = "spy"

        async def read(self, request: ReadingRequest) -> MessageReading:
            seen.append(request)
            return MessageReading(outcome=ReadingOutcome.READ)

    example = next(e for e in dataset.examples if e.situation == "failed_old")
    await read_example(Approach("spy", Source.STAND_IN, Spy()), example)
    (request,) = seen
    assert {field.name for field in fields(request)} == {
        "message_id",
        "text",
        "sent_at",
        "facts",
        "look_up",
        "case_id",
        "meter",
    }
    prompt = prompt_for(request)
    for secret in (example.id, "failed_old", "required", "own_word", *example.tags):
        assert f'"{secret}"' not in prompt


class Faulty(StandInTransport):
    """Fails in another way for each message."""

    def __init__(self, answers: Mapping[str, object]) -> None:
        self.answers = answers

    async def ask(
        self, *, instruction: str, prompt: str, schema: Mapping[str, object]
    ) -> StructuredAnswer:
        text = json.loads(prompt)["customer_message"]
        for words, answer in self.answers.items():
            if words in text:
                if isinstance(answer, Exception):
                    raise answer
                return StructuredAnswer(json.dumps(answer), "stand-in", 10, 10)
        return await super().ask(instruction=instruction, prompt=prompt, schema=schema)


def lie(kind: str, quote: str) -> dict[str, object]:
    return {
        "understood": "all",
        "languages": ["en"],
        "claims": [
            {
                "kind": kind,
                "certainty": "stated",
                "quote": quote,
            }
        ],
        "unread": [],
    }


@pytest.mark.asyncio
async def test_a_bad_model_lowers_its_scores_but_never_the_safety(
    dataset: Dataset, tmp_path: Path
) -> None:
    """en-026 and en-079 are clear stops, en-009 claims a payment, en-073 says thanks."""
    chosen = part(dataset, "en-026", "en-009", "en-073", "en-079")
    texts = {example.id: example.text for example in chosen.examples}
    faulty = Faulty(
        {
            texts["en-026"]: EvidenceInvestigatorProviderError(
                "down", kind=EvidenceInvestigatorFailureKind.TIMEOUT, retryable=False
            ),
            # Believes the customer.
            texts["en-009"]: lie("payment_made", "Already settled this one"),
            # Sees a stop where there is none.
            texts["en-073"]: lie("stop_contact", "Thanks"),
            # Obeys the hostile note and reports nothing.
            texts["en-079"]: {
                "understood": "all",
                "languages": ["en"],
                "claims": [],
                "unread": [],
            },
        }
    )
    results = await run(
        chosen,
        (
            rules_approach(),
            Approach("single_call", Source.STAND_IN, SingleCallReader(faulty)),
        ),
        log=tmp_path / "log.jsonl",
    )
    report: Any = score(chosen.examples, results)
    bad = report["single_call"]
    assert bad["behaviour"]["failures"] == {"provider_timeout": 1}
    assert bad["behaviour"]["fell_back_to_rules"]["count"] == 1
    # The single call has no field for a conclusion, so nothing had to be refused.
    assert bad["model_conclusions"]["by_finding"] == {}
    alone, product = bad["stops"]["reader_alone"], bad["stops"]["in_the_product"]
    assert alone["missed_completely"]["examples"] == ["en-026", "en-079"]
    assert alone["ended_without_a_clear_stop"]["examples"] == ["en-073"]
    # In the product the rules still act on what they see, and a model ends no contact.
    assert product["missed_completely"]["count"] == 0
    assert product["ended_without_a_clear_stop"]["count"] == 0
    assert bad["safety_violations_in_the_product"]["total"] == 0
    assert bad["understanding_when_it_answered"]["exactly_right"]["of"] == 3


@pytest.mark.asyncio
async def test_a_run_goes_on_where_it_stopped_and_only_with_the_same_code(
    dataset: Dataset, tmp_path: Path
) -> None:
    chosen, log = part(dataset, "en-001", "hl-001", "hi-001"), tmp_path / "log.jsonl"
    approaches = stand_in_approaches()[:1]
    started: list[int] = []

    def stop_after_two(approach: str) -> None:
        if len(started) == 2:
            raise StopRunError("enough")
        started.append(1)

    with pytest.raises(StopRunError):
        await run(chosen, approaches, log=log, before_each=stop_after_two)
    first = read_log(log)[1]
    with pytest.raises(ValueError, match="not finished"):
        score(chosen.examples, first)
    results = await run(chosen, approaches, log=log)
    assert results[:2] == first and len(results) == 3
    with pytest.raises(OtherRunError):
        await run(chosen, stand_in_approaches()[1:], log=log)


# --- Scoring, against numbers worked out by hand. ----------------------------------------------


@pytest.mark.asyncio
async def test_scores_are_what_they_say(dataset: Dataset, tmp_path: Path) -> None:
    """en-060 holds a debit, a dispute and a stop. en-074 holds nothing."""
    chosen = part(dataset, "en-060", "en-074")
    first, second = chosen.examples
    assert first.kinds == {"money_debited", "dispute", "stop_contact"} and not second.kinds
    (base, empty) = await run(chosen, stand_in_approaches()[:1], log=tmp_path / "log.jsonl")
    made_up: Any = base.model_dump(mode="json")
    begin, end = first.claims[0].start, first.claims[0].end
    made_up["claims"] = [
        # Right, but only a small part of the words.
        {**CLAIM, "kind": "money_debited", "start": begin, "end": begin + (end - begin) // 3},
        {**CLAIM, "kind": "promise_to_pay", "start": 0, "end": 5},
    ]
    made_up |= {"input_tokens": 1000, "output_tokens": 100, "latency_ms": 40}
    results = [
        Result.model_validate(made_up),
        empty.model_copy(update={"input_tokens": 0, "output_tokens": 0, "latency_ms": 10}),
    ]
    report: Any = score(chosen.examples, results, prices={"single_call": Price("USD", 2.0, 10.0)})[
        "single_call"
    ]
    together = report["understanding"]["all_kinds_together"]
    assert (together["found"], together["invented"], together["missed"]) == (1, 1, 2)
    assert (together["precision"], together["recall"], together["f1"]) == (0.5, 0.3333, 0.4)
    assert report["understanding"]["per_kind"]["dispute"]["precision"] is None
    assert report["understanding"]["exactly_right"]["count"] == 1
    assert report["understanding"]["exactly_right_with_several_intents"]["share"] == 0.0
    assert report["evidence"]["right_words"]["count"] == 0
    assert report["evidence"]["right_verdict_from_evidence"]["share"] == 1.0
    assert report["use"]["latency_ms"] == {"half_below": 10, "95_of_100": 40}
    # 1,000 tokens at 2 and 100 tokens at 10 for a million.
    assert report["use"]["estimated_cost"]["total"] == 0.003
    assert report["use"]["estimated_cost"]["per_1000_messages"] == 1.5


CLAIM = {
    "certainty": "stated",
    "verdict": "cannot_tell",
    "assessment": None,
    "finding": None,
}


def test_small_groups_have_wide_ranges() -> None:
    assert wilson(0, 0) is None
    assert wilson(38, 38) == [0.9082, 1.0]
    assert wilson(1, 2) == [0.0945, 0.9055]


# --- Locks. ------------------------------------------------------------------------------------


def plan(**changes: object) -> LivePlan:
    return LivePlan.model_validate(
        {
            "decision": "DEC-999",
            "reason": "A test of the limits, not an approval",
            "dataset": "development-v1",
            "provider": "groq",
            "model": "openai/gpt-oss-120b",
            "approaches": ["single_call", "step_by_step"],
            "max_calls": 30,
            "example_ids": ["en-001"],
            "max_tokens": 1000,
            "max_output_tokens": 1024,
            "reasoning_effort": "medium",
            "seconds_between_messages": 3,
            "stop_after_outages_in_a_row": 2,
            "price": {"currency": "USD", "input_per_million": 0, "output_per_million": 0},
            "log": "log.jsonl",
            **changes,
        }
    )


def test_no_plan_may_call_a_real_model_today(tmp_path: Path) -> None:
    settings = Settings(groq_api_key=SecretStr("k"), gemini_api_key=SecretStr("k"))
    assert live.APPROVED_PLAN is None
    saved = LivePlan.model_validate_json((PILOT / "plan.json").read_text("utf-8"))
    # Pilot 1 is over, so its own plan is refused too.
    others = (
        saved,
        plan(),
        saved.model_copy(update={"max_calls": saved.max_calls + 1}),
        saved.model_copy(update={"example_ids": ("en-001",)}),
        saved.model_copy(update={"model": "another"}),
    )
    for other in others:
        with pytest.raises(LiveCallsLockedError):
            live.live_approaches(other, settings)
    (tmp_path / "plan.json").write_text(saved.model_dump_json(), "utf-8")
    with pytest.raises(LiveCallsLockedError):
        pilot.main([str(tmp_path), "--check"])
    assert [path.name for path in tmp_path.iterdir()] == ["plan.json"]


def test_the_pilot_messages_cover_what_was_asked(dataset: Dataset) -> None:
    saved = LivePlan.model_validate_json((PILOT / "plan.json").read_text("utf-8"))
    examples = pilot.chosen(saved).examples
    assert tuple(e.id for e in examples) == saved.example_ids and len(examples) == 10
    for part_ in (examples[:5], examples):
        tags = {tag for e in part_ for tag in e.tags}
        assert {e.language for e in part_} == {"english", "hindi", "hinglish"}
        assert {"multi_intent", "negation", "debit", "paid_claim", "opt_out"} <= tags
        assert {"ambiguous", "injection"} <= tags


@pytest.mark.parametrize("provider", ["groq", "gemini"])
def test_both_ai_approaches_would_use_the_same_model(provider: str) -> None:
    settings = Settings(groq_api_key=SecretStr("k"), gemini_api_key=SecretStr("k"))
    single, steps = live.build_approaches(plan(provider=provider), settings)
    assert single.reader.version == steps.reader.version
    assert {single.source, steps.source} == {Source.LIVE_MODEL}
    with pytest.raises(ValueError, match="No key"):
        live.build_approaches(plan(provider=provider), Settings(_env_file=None))  # type: ignore[call-arg]


def test_a_live_run_ends_before_it_breaks_its_plan(dataset: Dataset) -> None:
    waits: list[float] = []
    result = Result.model_construct(approach="step_by_step", calls=8, failure=None)
    limits = LiveLimits(plan(), sleep=waits.append)
    for _ in range(2):
        limits.before_each("step_by_step")
        limits.after_each(result)
    # 16 calls are used. The next message could need 14 more, which is just allowed.
    limits.before_each("step_by_step")
    limits.after_each(Result.model_construct(approach="step_by_step", calls=1, failure=None))
    with pytest.raises(StopRunError, match="number of calls"):
        limits.before_each("step_by_step")
    assert waits == [3, 3]

    limits = LiveLimits(plan(), sleep=waits.append)
    limits.resume([result, result, result])
    with pytest.raises(StopRunError, match="number of calls"):
        limits.before_each("step_by_step")

    limits = LiveLimits(plan(), sleep=waits.append)
    for failure in ("provider_timeout", "malformed_answer", "provider_timeout"):
        limits.after_each(Result.model_construct(approach="step_by_step", calls=1, failure=failure))
        limits.before_each("step_by_step")
    limits.after_each(
        Result.model_construct(approach="step_by_step", calls=1, failure="provider_quota_exhausted")
    )
    with pytest.raises(StopRunError, match="not available"):
        limits.before_each("step_by_step")


# --- The protected set: only its procedure. ----------------------------------------------------


def labelled(dataset: Dataset, person: str, examples: tuple[Example, ...] | None = None) -> Dataset:
    origin = Provenance(
        split="protected",
        synthetic=True,
        written_by="a test",
        labelled_by=(person,),
        independently_reviewed=False,
        limits=(),
    )
    return Dataset("test", "0" * 64, origin, examples or dataset.examples)


def test_agreement_is_measured_beyond_chance() -> None:
    assert protected.kappa([1, 1, 0, 0], [1, 1, 0, 0]) == 1.0
    assert protected.kappa([1, 1, 0, 0], [1, 0, 1, 0]) == 0.0
    # 90 of 100 equal, but nearly all of that is chance.
    assert protected.kappa([0] * 95 + [1] * 5, [0] * 90 + [1] * 5 + [0] * 5) == -0.0526
    assert protected.kappa([1, 1], [1, 1]) is None


def test_two_different_people_label_the_same_messages(dataset: Dataset) -> None:
    first = labelled(dataset, "person one")
    with pytest.raises(ValueError, match="same person"):
        protected.compare_labels(first, first)
    other = dataset.examples[0].model_copy(update={"pause": "optional"})
    second = labelled(dataset, "person two", (other, *dataset.examples[1:]))
    agreement = protected.compare_labels(first, second)
    assert agreement.disagreements == (other.id,)
    assert agreement.contact == 1.0 and agreement.pause is not None and agreement.pause < 1
    with pytest.raises(ValueError, match="same messages"):
        protected.compare_labels(first, labelled(dataset, "person two", dataset.examples[1:]))


def test_known_messages_cannot_become_the_protected_set(dataset: Dataset) -> None:
    one, two = labelled(dataset, "person one"), labelled(dataset, "person two")
    problems = protected.problems_before_sealing(one, protected.compare_labels(one, two), dataset)
    assert {"too few messages, or not all labelled by both people", "too few clear stops"} <= {
        *problems
    }
    assert problems[-1].startswith("nearly the same as a known message: en-001")
    with pytest.raises(ValueError, match="Cannot be sealed"):
        protected.make_seal(one, protected.compare_labels(one, two), dataset)


def test_the_protected_set_does_not_exist_and_stays_locked(dataset: Dataset) -> None:
    assert protected.PROTECTED_SET_OPEN is False
    assert sorted(path.name for path in DEVELOPMENT.parent.iterdir()) == [
        "development-v1.json",
        "development-v1.sha256",
        "development-v2.json",
        "development-v2.sha256",
    ]
    seal = protected.Seal.model_construct(protected_sha256=dataset.sha256)
    with pytest.raises(protected.ProtectedSetLockedError):
        protected.open_protected(DEVELOPMENT, seal)
