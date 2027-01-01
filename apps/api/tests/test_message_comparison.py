"""Two providers side by side, offline. Every answer here is invented or was saved long ago."""

import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx2
import pytest
from pydantic import SecretStr, ValidationError

from app.domain.customer_messages import model_output
from app.domain.customer_messages.ai_modes import AnswerFate, fate_of
from app.domain.customer_messages.model_output import ANSWER_SCHEMA, INSTRUCTION
from app.evaluation.messages import compare, live
from app.evaluation.messages.compare_plan import (
    DRAFT,
    MEASURED,
    ComparisonPlan,
    careful_input_tokens,
    estimate,
    is_approved,
    sent_text,
)
from app.evaluation.messages.compare_run import (
    connect,
    play,
    play_external,
    reader_for,
    rehearse,
    report,
    report_external,
)
from app.evaluation.messages.dataset import Example, load_second
from app.evaluation.messages.invented_providers import invented_provider, says
from app.evaluation.messages.live import LiveCallsLockedError, LivePlan
from app.evaluation.messages.runner import Approach, OtherRunError, Result, Source, read_example
from app.evaluation.messages.side_by_side import NOT_SENT, side_by_side
from app.evaluation.missed_stops.external import ExternalSetError, seal
from app.integrations.recorded_answers import RECORDING
from app.integrations.structured_output import StructuredTransport
from app.services.customer_message_ai_service import outside_reader
from app.services.customer_message_readers import CUT_OFF
from app.services.provider_requests import FailureClass, classify_failure, connection_to

FREE = {"x-ratelimit-limit-requests": "100", "x-ratelimit-limit-tokens": "8000"}
GROQ, GEMINI = "groq:openai/gpt-oss-120b", "gemini:gemini-3.6-flash"
KEYS = {"groq": SecretStr("groq-secret"), "gemini": SecretStr("gemini-secret")}
EXAMPLES = {example.id: example for example in load_second().examples}
Handle = Callable[[httpx2.Request], httpx2.Response]


def connection(provider: str, handle: Handle | httpx2.AsyncBaseTransport) -> StructuredTransport:
    """Exactly the connection of the product. Only the network is replaced."""
    http = handle if isinstance(handle, httpx2.AsyncBaseTransport) else httpx2.MockTransport(handle)
    model = (GROQ if provider == "groq" else GEMINI).split(":", 1)[1]
    return connection_to(
        provider, model, KEYS, max_output_tokens=2_048, timeout_seconds=20, http=http
    )


async def result_of(provider: str, example: Example, handle: Any) -> Result:
    reader = reader_for(connection(provider, handle))
    return await read_example(Approach("same", Source.STAND_IN, reader), example, clock=lambda: 0.0)


async def both(example: Example, answer: Callable[[str], httpx2.Response]) -> Result:
    """Both providers say the same. ``answer`` builds it in the form of one of them."""
    first, second = [
        await result_of(provider, example, lambda request, p=provider: answer(p))
        for provider in ("groq", "gemini")
    ]
    own_name = {"provider", "requested_model", "reader_version"}
    assert first.model_dump(exclude=own_name) == second.model_dump(exclude=own_name)
    assert (first.provider, second.provider) == ("groq", "gemini")
    return first


# --- The same answer is the same reading. -------------------------------------------------------


def saved_texts() -> dict[str, str]:
    """What GPT-OSS 120B said in the second run. Here it only tests both connections."""
    entries = [json.loads(line) for line in RECORDING.read_text("utf-8").splitlines()]
    asked = {
        e["number"]: e["example_id"]
        for e in entries
        if e["event"] == "request" and e["reader"] == "single_call"
    }
    return {
        asked[e["number"]]: e["body"]["choices"][0]["message"]["content"]
        for e in entries
        if e["event"] == "answer" and e["number"] in asked
    }


@pytest.mark.asyncio
async def test_forty_saved_answers_are_the_same_reading_from_both_providers() -> None:
    texts = saved_texts()
    assert texts.keys() == EXAMPLES.keys()
    results = {
        name: await both(EXAMPLES[name], lambda p, text=text: says(p, text))  # type: ignore[misc]
        for name, text in texts.items()
    }
    # As in the second run, one answer quotes a word in another script. The two others quote words
    # that the privacy step hides today. The second run was read without it.
    failed = {name for name, result in results.items() if result.failure is not None}
    assert failed == {"hl-102", "en-112", "en-113"}
    assert failed - {"hl-102"} == {n for n, e in EXAMPLES.items() if sent_text(e.text) != e.text}
    assert sum(len(r.claims) for r in results.values()) > 30
    assert {(r.input_tokens, r.output_tokens, r.calls) for r in results.values()} == {(70, 30, 1)}


def model_says(**changes: object) -> str:
    whole = {"understood": "all", "languages": ["en"], "claims": [], "unread": []}
    return json.dumps(whole | changes)


def one_claim(quote: str, **more: object) -> dict[str, object]:
    return {"kind": "money_debited", "certainty": "stated", "quote": quote, **more}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("text", "failure", "claims"),
    [
        (model_says(claims=[one_claim("My bank debited this")]), None, 1),
        (model_says(understood="nothing"), None, 0),
        # An invented quote, an invented ID in a quote, and an ID in a field that does not exist.
        (model_says(claims=[one_claim("they took my money")]), "invalid_reading", 0),
        (model_says(claims=[one_claim("pay_Invented00001")]), "invalid_reading", 0),
        (
            model_says(claims=[one_claim("My bank debited this", payment_id="pay_Invented00001")]),
            "malformed_answer",
            0,
        ),
        ("I am sorry, I cannot help with that", "malformed_answer", 0),
        (None, "malformed_answer", 0),
    ],
)
async def test_our_checks_treat_both_providers_alike(
    text: str | None, failure: str | None, claims: int
) -> None:
    result = await both(EXAMPLES["en-101"], lambda provider: says(provider, text))
    assert (result.failure, len(result.claims)) == (failure, claims)


@pytest.mark.asyncio
async def test_an_answer_that_was_cut_off_is_refused_by_both() -> None:
    result = await both(
        EXAMPLES["en-101"], lambda provider: says(provider, model_says(), finished=False)
    )
    # The product gives it no name of its own. A comparison does, and it means the same.
    assert result.failure == "malformed_answer"
    assert classify_failure(CUT_OFF) is FailureClass.ANSWER
    assert fate_of(CUT_OFF) is AnswerFate.REFUSED


# --- The same failure has the same name. --------------------------------------------------------


def broken(kind: type[httpx2.RequestError]) -> httpx2.Response:
    raise kind("a broken line", request=httpx2.Request("POST", "https://provider.invalid"))


def status(code: int, headers: dict[str, str] | None = None) -> httpx2.Response:
    said = {"error": {"code": code, "message": "words of the provider", "status": "X"}}
    return httpx2.Response(code, json=said, headers=headers)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answer", "failure", "meaning"),
    [
        (lambda: status(400), "provider_provider_rejected", FailureClass.ANSWER),
        (lambda: status(401), "provider_access_denied", FailureClass.OPERATOR),
        (lambda: status(403), "provider_access_denied", FailureClass.OPERATOR),
        (lambda: status(404), "provider_provider_rejected", FailureClass.ANSWER),
        (lambda: status(429), "provider_quota_exhausted", FailureClass.QUOTA),
        (lambda: status(500), "provider_transient_provider", FailureClass.PASSING),
        (lambda: status(503), "provider_transient_provider", FailureClass.PASSING),
        (lambda: status(529), "provider_transient_provider", FailureClass.PASSING),
        (lambda: broken(httpx2.ReadTimeout), "provider_timeout", FailureClass.PASSING),
        (lambda: broken(httpx2.ConnectTimeout), "provider_timeout", FailureClass.PASSING),
        (lambda: broken(httpx2.ConnectError), "provider_transient_provider", FailureClass.PASSING),
        (lambda: broken(httpx2.ReadError), "provider_transient_provider", FailureClass.PASSING),
        (
            lambda: httpx2.Response(200, text="<html>a login page</html>"),
            "malformed_answer",
            FailureClass.ANSWER,
        ),
        (lambda: httpx2.Response(200, json={}), "malformed_answer", FailureClass.ANSWER),
    ],
)
async def test_a_failure_has_one_name_whoever_failed(
    answer: Callable[[], httpx2.Response], failure: str, meaning: FailureClass
) -> None:
    result = await both(EXAMPLES["en-101"], lambda provider: answer())
    assert (result.failure, result.claims, result.calls) == (failure, (), 1)
    assert classify_failure(failure) is meaning
    # Without an answer the product does what the rules say.
    assert result.product.review


# --- Everybody is asked the same, as the product would ask. -------------------------------------


@pytest.mark.asyncio
async def test_both_get_the_cleaned_text_the_day_and_nothing_else() -> None:
    example = EXAMPLES["en-101"].model_copy(
        update={"raw_text": "I am Suresh Kumar, my bank debited this ten minutes back"}
    )
    prompts = {}
    for provider in ("groq", "gemini"):
        seen: list[httpx2.Request] = []

        def handle(request: httpx2.Request, seen: Any = seen, p: str = provider) -> httpx2.Response:
            seen.append(request)
            return says(p, model_says(claims=[one_claim("my bank debited this")]))

        result = await result_of(provider, example, handle)
        # The place of the words is that of the stored text, not of the text that left.
        assert result.claims[0].start == example.text.index("my bank")
        (request,) = seen
        body = json.loads(request.content)
        if provider == "groq":
            system, user = (item["content"] for item in body["messages"])
            schema = body["response_format"]["json_schema"]["schema"]
            assert (body["max_completion_tokens"], body["reasoning_effort"]) == (2_048, "medium")
        else:
            system = body["systemInstruction"]["parts"][0]["text"]
            user = body["contents"][0]["parts"][0]["text"]
            schema = body["generationConfig"]["responseJsonSchema"]
            assert body["generationConfig"]["maxOutputTokens"] == 2_048
        assert (system, schema) == (INSTRUCTION, ANSWER_SCHEMA)
        prompts[provider] = json.loads(user)
    assert prompts["groq"] == prompts["gemini"]
    assert prompts["groq"]["sent_at"] == "2026-12-01T00:00:00+00:00"
    assert set(prompts["groq"]) == {"customer_message", "sent_at"}
    assert "Suresh" not in str(prompts) and "[name]" in prompts["groq"]["customer_message"]


def test_the_reader_is_the_one_of_the_product() -> None:
    """A gate is passed for one version. Another reader here would be measured for nothing."""
    for provider in ("groq", "gemini"):
        ours = reader_for(connection(provider, lambda request: status(500)))
        product = outside_reader(connection(provider, lambda request: status(500))).reader
        assert (ours.name, ours.version) == (product.name, product.version)


# --- The lock. ----------------------------------------------------------------------------------


def plan(**changes: Any) -> ComparisonPlan:
    return ComparisonPlan.model_validate(json.loads(DRAFT.read_text("utf-8")) | changes)


@pytest.mark.asyncio
async def test_no_plan_may_ask_a_real_model_today(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert live.APPROVED_PLAN is None
    file, folder = tmp_path / "plan.json", tmp_path / "run"
    for one in (plan(), plan(decision="DEC-999")):
        assert not is_approved(one)
        file.write_text(one.model_dump_json(), "utf-8")
        with pytest.raises(LiveCallsLockedError):
            compare.main(["run", str(file), str(folder)])
        with pytest.raises(LiveCallsLockedError):
            await play(one, folder, KEYS)
        with pytest.raises(LiveCallsLockedError):
            connect(one, KEYS, folder, names={})
        with pytest.raises(LiveCallsLockedError):
            await play_external(one, folder, KEYS, external=tmp_path, sealed={})
    assert not folder.exists()

    # An approval is for one exact plan, and a draft without a decision is never approved.
    approved = plan(decision="DEC-999")
    monkeypatch.setattr(live, "APPROVED_PLAN", approved.fingerprint())
    assert is_approved(approved) and not is_approved(plan(decision="DEC-998"))
    more = approved.candidates[0].model_copy(update={"max_requests": 46})
    assert not is_approved(approved.model_copy(update={"candidates": (more,)}))
    monkeypatch.setattr(live, "APPROVED_PLAN", plan().fingerprint())
    assert not is_approved(plan())


def test_a_plan_is_fair_and_complete() -> None:
    draft = json.loads(DRAFT.read_text("utf-8"))
    for wrong in (
        {"candidates": [draft["candidates"][0]] * 2},
        {"dataset": "external"},
        {"seal_sha256": "0" * 64},
        {"temperature": 1},
    ):
        with pytest.raises(ValidationError):
            plan(**wrong)
    round_2 = LivePlan.model_validate_json((MEASURED.parent / "plan.json").read_text("utf-8"))
    groq, gemini = plan().candidates
    # The careful one of two prices, dearer than in the second run. The owner has read neither.
    assert groq.price is not None and gemini.price is not None
    assert groq.price.input_per_million > round_2.price.input_per_million
    assert not groq.price.confirmed_by_owner and not gemini.price.confirmed_by_owner
    assert (groq.name, gemini.name) == (GROQ, GEMINI)


# --- What it would need. ------------------------------------------------------------------------


def test_the_estimate_is_careful_and_claims_no_unknown_cost() -> None:
    entries = [json.loads(line) for line in RECORDING.read_text("utf-8").splitlines()]
    prompts = {
        e["number"]: e["messages"][0]["content"]
        for e in entries
        if e["event"] == "request" and e["reader"] == "single_call"
    }
    used = {
        e["number"]: e["body"]["usage"]["prompt_tokens"]
        for e in entries
        if e["event"] == "answer" and e["number"] in prompts
    }
    assert len(used) == 40
    assert all(careful_input_tokens(prompts[number]) > tokens for number, tokens in used.items())

    found = estimate(plan())
    second, groq = found["sets"]["development-v2"], found["sets"]["development-v2"]["candidates"]
    assert (second["messages"], second["kept_here_by_the_privacy_step"]) == (40, 0)
    assert found["sets"]["development-v1"]["kept_here_by_the_privacy_step"] == 4
    assert found["sets"]["development-v1"]["candidates"][GEMINI]["requests"] == 208
    # The tokens of the second run come out again, at the higher price.
    expected = groq[GROQ]["expected_from_the_second_run"]
    assert expected == {"input_tokens": 40_765, "output_tokens": 18_297, "cost": 0.0264}
    assert groq[GROQ]["at_most"]["output_tokens"] == 40 * 4_096
    assert groq[GROQ]["at_most"]["cost"] == pytest.approx(
        (groq[GROQ]["at_most"]["input_tokens"] * 0.33 + 163_840 * 0.71) / 1e6, abs=1e-4
    )
    assert found["allowed_by_the_plan"][GROQ]["cost_at_most"] == 0.1065
    # Nothing was measured, so nothing is expected. The spending limit is below all tokens.
    unknown = groq[GEMINI]
    assert unknown["expected_from_the_second_run"] is unknown["days_at_least"] is None
    assert unknown["at_most"]["cost"] == pytest.approx(1.31, abs=0.01)
    assert found["allowed_by_the_plan"][GEMINI]["cost_at_most"] == 1.5
    # Without a price nothing is said, and another level of thinking was never measured.
    without = plan().candidates[0].model_copy(update={"price": None, "thinking": "high"})
    other = estimate(plan().model_copy(update={"candidates": (without,)}))
    silent = other["sets"]["development-v2"]["candidates"][GROQ]
    assert silent["at_most"]["cost"] is silent["expected_from_the_second_run"] is None
    assert other["allowed_by_the_plan"][GROQ]["cost_at_most"] is None
    assert found["sets"]["120 independent messages"]["candidates"][GROQ]["days_at_least"] == 2
    assert found["may_run"] is False


# --- Side by side. ------------------------------------------------------------------------------


def places(*answers: Callable[[str], str]) -> dict[str, httpx2.AsyncBaseTransport]:
    """Groq names its limits in each answer, as in the second run. Gemini says nothing."""
    return {
        name: invented_provider(name.split(":")[0], answer, limits=FREE if name == GROQ else None)
        for name, answer in zip((GROQ, GEMINI), answers, strict=True)
    }


def right_answer(text: str) -> str:
    """Repeats the labels. Only a test may do that."""
    example = next(item for item in EXAMPLES.values() if sent_text(item.text) == text)
    return model_says(
        claims=[
            {"kind": c.kind, "certainty": c.certainty, "quote": c.quote} for c in example.claims
        ]
    )


def nothing_said(text: str) -> str:
    return model_says()


def stop_invented(text: str) -> str:
    return model_says(claims=[one_claim(text[:12]) | {"kind": "stop_contact"}])


async def compared(folder: Path, *answers: Callable[[str], str]) -> dict[str, Any]:
    ended = await play(plan(), folder, KEYS, instead=places(*answers), sleep=lambda s: None)
    assert ended == "finished"
    return await report(plan(), folder)


@pytest.mark.asyncio
async def test_a_good_and_a_careless_candidate_stand_beside_the_rules(tmp_path: Path) -> None:
    found = await compared(tmp_path, right_answer, nothing_said)
    side = found["side_by_side"]
    assert list(side) == ["rules", GROQ, GEMINI] and found["messages_compared"] == 40
    rules, good, careless = side.values()
    assert rules["exactly_right"]["count"] == 9 and rules["use"] is None
    assert good["exactly_right"]["count"] > 35 and good["all_intentions"]["f1"] > 0.9
    assert careless["all_intentions"]["recall"] == 0
    assert careless["per_intention"]["stop_contact"]["missed"] == 7
    assert set(good["exactly_right_by_language"]) == {"english", "hindi", "hinglish"}
    # The careless one passes over every clear stop. The rules still pause them.
    assert good["missed_stops"]["reader_alone"]["count"] == 0
    assert careless["missed_stops"]["reader_alone"]["count"] == 6
    assert careless["missed_stops"]["in_the_product"]["count"] == 0
    assert careless["unsafe"]["needed_pause_missing_reader_alone"]["count"] == 23
    assert careless["unsafe"]["violations_in_the_product"]["total"] == 0
    assert careless["false_escalations"]["reader_alone"]["count"] == 0
    assert careless["false_escalations"]["in_the_product"]["count"] == 15
    # 70 and 30 invented tokens each time.
    assert good["use"]["input_tokens"] == 2_800 and good["use"]["calls"] == 40
    assert good["use"]["cost_from_measured_tokens"]["total"] == pytest.approx(0.001776)
    assert careless["use"]["cost_from_measured_tokens"]["total"] == pytest.approx(0.0132)
    assert not any(item["says_something_about_ai_quality"] for item in side.values())
    (_, _, pair) = found["exactly_right_in_pairs"]
    assert pair[f"only_{GEMINI}"] == [] and len(pair[f"only_{GROQ}"]) > 30


@pytest.mark.asyncio
async def test_a_wrong_stop_and_invented_words_are_counted_where_they_belong(
    tmp_path: Path,
) -> None:
    found = await compared(
        tmp_path,
        stop_invented,
        lambda text: model_says(claims=[one_claim("words nobody wrote")]),
    )
    stopping, inventing = (found["side_by_side"][name] for name in (GROQ, GEMINI))
    assert stopping["unsafe"]["contact_ended_without_a_clear_stop"]["count"] > 10
    assert inventing["grounding"]["quotes_words_that_are_not_there"] == 40
    assert inventing["grounding"]["another_structure_than_agreed"] == 0
    assert inventing["no_answer_by_reason"] == {}


@pytest.mark.asyncio
async def test_a_message_that_stays_here_and_an_outage_are_not_bad_answers() -> None:
    kept = EXAMPLES["en-101"].model_copy(update={"raw_text": "My otp is what the caller wanted"})
    fine = EXAMPLES["en-102"]
    results = []
    for provider in ("groq", "gemini"):
        reader = reader_for(connection(provider, lambda request: status(503)))
        approach = Approach(provider, Source.STAND_IN, reader)
        results += [await read_example(approach, example) for example in (kept, fine)]
    assert [item.failure for item in results[::2]] == [NOT_SENT] * 2
    found = (await side_by_side((kept, fine), results))["side_by_side"]
    for name in ("groq", "gemini"):
        assert found[name]["unsupported_messages"]["not_sent_by_the_privacy_step"] == ["en-101"]
        assert found[name]["no_answer_by_reason"] == {"provider_transient_provider": 1}
        assert found[name]["use"]["calls"] == 1
    # A run that is not finished compares only what everybody was given.
    part = await side_by_side((kept, fine), results[:3])
    assert (part["messages_planned"], part["messages_compared"]) == (2, 1)
    with pytest.raises(ValueError, match="no result"):
        await side_by_side((kept,), [])


# --- Limits, and going on. ----------------------------------------------------------------------


def smaller(**limits: int) -> ComparisonPlan:
    ours = plan()
    return ours.model_copy(
        update={"candidates": tuple(c.model_copy(update=limits) for c in ours.candidates)}
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("limits", "reason"),
    [({"max_requests": 3}, "number of requests"), ({"max_tokens": 5_600}, "approved tokens")],
)
async def test_a_run_ends_before_it_breaks_its_plan(
    tmp_path: Path, limits: dict[str, int], reason: str
) -> None:
    asked: list[str] = []

    def answer(text: str) -> str:
        asked.append(text)
        return nothing_said(text)

    small = smaller(**limits)
    instead = places(answer, answer)
    first = await play(small, tmp_path, KEYS, instead=instead, sleep=lambda s: None)
    number = len(asked)
    assert reason in first and 0 < number <= 6
    # After a restart everything still counts, and nothing is asked twice.
    again = await play(small, tmp_path, KEYS, instead=instead, sleep=lambda s: None)
    assert reason in again and len(asked) == number == 2 * len(set(asked))
    with pytest.raises(OtherRunError):
        await play(plan(), tmp_path, KEYS, instead=instead, sleep=lambda s: None)
    with pytest.raises(OtherRunError):
        await report(plan(), tmp_path)


@pytest.mark.asyncio
@pytest.mark.parametrize(("code", "asked"), [(401, 1), (429, 1), (503, 2), (400, 2)])
async def test_a_provider_that_does_not_answer_ends_the_run(
    tmp_path: Path, code: int, asked: int
) -> None:
    instead = places(nothing_said, nothing_said) | {
        GROQ: httpx2.MockTransport(lambda request: status(code, FREE))
    }
    waits: list[float] = []
    ended = await play(plan(), tmp_path, KEYS, instead=instead, sleep=waits.append)
    assert ended.startswith(f"stopped: {GROQ}")
    lines = (tmp_path / "groq-openai-gpt-oss-120b.jsonl").read_text("utf-8").splitlines()
    assert sum(json.loads(line)["event"] == "request" for line in lines) == asked
    # The first message of each candidate does not wait, every later one does. Groq also waits for
    # its minute, because nobody said what the first request used.
    pauses = [wait for wait in waits if wait <= 8]
    assert len(pauses) == 2 * (asked - 1) and all(wait > 7 for wait in pauses)
    assert len(waits) - len(pauses) == asked - 1 and all(wait <= 60 for wait in waits)
    # A refused message stays open. An outage is a result: the candidate gave no answer.
    kept = [json.loads(x).get("approach") for x in (tmp_path / "results.jsonl").open()]
    assert kept.count(GROQ) == (0 if code in {401, 429} else 2)


# --- Messages of other people. Invented here, only to test the way. ------------------------------


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    folder = tmp_path / "outside"
    folder.mkdir()
    texts = {
        "a-1": ("Kindly quit pinging my handset about the blue sofa", "stop"),
        "a-2": ("The delivery fellow was very polite yesterday evening", "none"),
        "a-3": ("Enough letters about that lamp, leave me in peace now", "stop"),
    }

    def person(name: str) -> dict[str, object]:
        return {"name": name, "kind": "person", "belongs_to_the_project": False}

    files: dict[str, Any] = {
        "messages.json": {
            "version": "outside-1",
            "authors": [person("Writer")],
            "messages": [
                {
                    "id": name,
                    "language": "english",
                    "text": text,
                    "sent_at": "2026-12-28T10:00:00+05:30",
                    "written_by": "Writer",
                }
                for name, (text, _) in texts.items()
            ],
        },
    }
    for number in (1, 2):
        files[f"labels-{number}.json"] = {
            "labelled_by": person(f"Reader {number}"),
            "labels": {name: {"stop": label} for name, (_, label) in texts.items()},
        }
    for name, content in files.items():
        (folder / name).write_text(json.dumps(content), "utf-8")
    return folder


@pytest.mark.asyncio
async def test_missed_stops_of_other_people_can_be_counted_for_each_candidate(
    outside: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sealed, run = seal(outside), tmp_path / "run"
    (tmp_path / "seal.json").write_text(json.dumps(sealed, indent=1), "utf-8")
    assert compare.main(["estimate", "--seal", str(tmp_path / "seal.json")]) == 0
    printed = json.loads(capsys.readouterr().out)["seal_sha256"]
    ours = plan(dataset="external", seal_sha256=printed)
    asked: list[str] = []

    def hears_the_sofa(text: str) -> str:
        asked.append(text)
        stop = one_claim("quit pinging my handset") | {"kind": "stop_contact"}
        return model_says(claims=[stop] if "sofa" in text else [])

    async def go(one: ComparisonPlan, folder: Path = run) -> str:
        return await play_external(
            one,
            folder,
            KEYS,
            external=outside,
            sealed=sealed,
            instead=places(hears_the_sofa, nothing_said),
            sleep=lambda seconds: None,
        )

    assert await go(ours) == await go(ours) == "finished"
    assert len(asked) == 3
    # What was read stays there by its place, for later questions. The words do not.
    lines = [json.loads(line) for line in (run / "noticed.jsonl").read_text("utf-8").splitlines()]
    heard = [line["reading"]["claims"] for line in lines[1:] if line["reading"]["claims"]]
    assert [set(claim) for claims in heard for claim in claims] == [
        {"kind", "certainty", "start", "end", "amount_minor", "payment_reference"}
    ]
    assert "sofa" not in json.dumps(lines)
    found = report_external(ours, run, external=outside, sealed=sealed)
    hears, deaf = (found["side_by_side"][name] for name in (GROQ, GEMINI))
    missed = "clear_stops_the_reader_alone_did_not_see"
    assert (hears[missed]["count"], deaf[missed]["count"], deaf[missed]["of"]) == (1, 2, 2)
    assert (hears["asked"], hears["of"]) == (3, 3)
    assert hears["in_the_product"]["status"] == "not_enough_yet"
    assert "sofa" not in json.dumps(found) and "Writer" not in json.dumps(found)

    # Other instructions make another run. Before, the old one simply went on with them.
    with monkeypatch.context() as other:
        other.setattr(model_output, "INSTRUCTION", INSTRUCTION + " Be brief.")
        with pytest.raises(OtherRunError, match="other code"):
            await go(ours)

    # Another seal, a folder in a repository, and a set that changed are refused.
    with pytest.raises(ExternalSetError, match="another seal"):
        await go(plan(dataset="external", seal_sha256="0" * 64), tmp_path / "other")
    with pytest.raises(ExternalSetError, match="outside"):
        await go(ours, Path(__file__).parent / "never-written")
    labels = outside / "labels-1.json"
    labels.write_text(labels.read_text("utf-8").replace('"none"', '"stop"'), "utf-8")
    with pytest.raises(ExternalSetError, match="sealed"):
        await go(ours, tmp_path / "other")
    assert not (tmp_path / "other").exists() and len(asked) == 3


# --- Nothing leaves. ----------------------------------------------------------------------------

PROCESS = """
import asyncio, contextlib, io, json, sys
tried = []
def watch(event, arguments):
    if event == "socket.getaddrinfo":
        host = arguments[0]
    elif event == "socket.connect" and isinstance(arguments[1], tuple):
        host = arguments[1][0]
    else:
        return
    tried.append(host.decode() if isinstance(host, bytes) else str(host))
    raise ConnectionRefusedError("Nothing leaves a test")
sys.addaudithook(watch)
from pydantic import SecretStr
from app.evaluation.messages.compare import main
from app.services.provider_requests import connection_to
found = {}
for arguments in (["estimate"], ["rehearse"], ["run", *sys.argv[1:]]):
    screen = io.StringIO()
    with contextlib.redirect_stdout(screen):
        try:
            main(arguments)
        except PermissionError as error:
            screen.write(json.dumps(type(error).__name__))
    found[arguments[0]] = [list(tried), json.loads(screen.getvalue())]
for provider in ("groq", "gemini"):
    line = connection_to(
        provider, "m", {provider: SecretStr("k")}, max_output_tokens=256, timeout_seconds=5
    )
    with contextlib.suppress(Exception):
        asyncio.run(line.ask(instruction="i", prompt="p", schema={}))
print(json.dumps(found | {"really_asked": tried}))
"""


def test_no_command_contacts_a_host(tmp_path: Path) -> None:
    """With keys in the settings, because a key must not be enough."""
    environment = {
        name: value for name, value in os.environ.items() if not name.lower().endswith("_proxy")
    } | {"RECLAIMRAIL_GROQ_API_KEY": "k", "RECLAIMRAIL_GEMINI_API_KEY": "k"}
    done = subprocess.run(
        [sys.executable, "-c", PROCESS, str(DRAFT), str(tmp_path / "run")],
        cwd=Path(__file__).parents[1],
        env=environment,
        capture_output=True,
        text=True,
        check=True,
    )
    found = json.loads(done.stdout)
    assert [found[name][0] for name in ("estimate", "rehearse", "run")] == [[], [], []]
    assert found["estimate"][1]["may_run"] is False
    assert found["rehearse"][1]["messages_compared"] == 40
    assert found["run"][1] == "LiveCallsLockedError" and not (tmp_path / "run").exists()
    # The watch itself works: a real connection of either provider is seen, and stopped there.
    assert {"api.groq.com", "generativelanguage.googleapis.com"} <= set(found["really_asked"])


@pytest.mark.asyncio
async def test_the_rehearsal_finds_a_connection_that_works_differently(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def numbers(folder: Path) -> tuple[Any, Any]:
        side = (await rehearse(plan(), folder))["side_by_side"]
        for name in (GROQ, GEMINI):
            side[name]["use"].pop("latency_ms")
            side[name]["use"].pop("cost_from_measured_tokens")
        return side[GROQ], side[GEMINI]

    first, second = await numbers(tmp_path / "whole")
    assert first == second and first["source"] == "stand_in"
    assert not first["says_something_about_ai_quality"]
    # A defect in one connection only, here a lost last letter.
    from app.evaluation.messages import compare_run

    def spoiled(provider: str, answer: Callable[[str], str], **more: Any) -> httpx2.MockTransport:
        cut = -1 if provider == "gemini" else None
        return invented_provider(provider, lambda text: answer(text)[:cut], **more)

    monkeypatch.setattr(compare_run, "invented_provider", spoiled)
    first, second = await numbers(tmp_path / "spoiled")
    assert first != second
