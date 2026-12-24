"""The two AI readers with answers written by us. No model is called and none is judged here."""

import json
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import httpx2
import pytest
from google.genai import types as genai_types

from app.domain.customer_messages.claims import (
    AssessmentFinding,
    Certainty,
    ClaimKind,
    ClaimVerdict,
    MessageReading,
    PaymentFact,
    ReadingOutcome,
    ReadingRequest,
    ReviewReason,
    caution_for,
    check_claim,
    review_assessments,
)
from app.domain.customer_messages.model_output import (
    ANSWER_SCHEMA,
    INSTRUCTION,
    INVESTIGATED_SCHEMA,
    InvestigatedAnswer,
    MalformedAnswerError,
    ModelAnswer,
    ModelClaim,
    ModelConclusion,
    UnreadPart,
    parse_answer,
    parse_investigation,
    prompt_for,
    request_for_investigator,
    to_reading,
)
from app.domain.investigation import InvestigatorProviderResponse
from app.evaluation.messages.dataset import Situation
from app.evaluation.messages.situations import (
    ACCOUNT_ID,
    CASE_ID,
    PURCHASE_ID,
    READ_AT,
    SENT_AT,
    facts_for,
    lookup_for,
)
from app.integrations.gemini.evidence_investigator import GoogleGenAIEvidenceInvestigator
from app.integrations.groq.evidence_investigator import GroqEvidenceInvestigator
from app.integrations.investigator import (
    EvidenceInvestigatorFailureKind,
    EvidenceInvestigatorProviderError,
)
from app.integrations.structured_output import (
    ChatCompletionsTransport,
    GeminiTransport,
    StructuredAnswer,
)
from app.services.customer_message_readers import (
    MAXIMUM_READER_LOOKUPS,
    READING_TASK,
    BoundedLookup,
    ReadingAttempt,
    SingleCallReader,
    StepByStepReader,
    attempt_reading,
)

TEXT = "Paise kat gaye Rs 3,499, stop messaging me"


def claim(kind: str, quote: str, **changes: object) -> dict[str, object]:
    return {"kind": kind, "certainty": "stated", "quote": quote, **changes}


def answer(*claims: dict[str, object], understood: str = "all", **more: object) -> dict[str, Any]:
    return {
        "understood": understood,
        "languages": ["en"],
        "claims": list(claims),
        "unread": [],
        **more,
    }


def conclude(kind: str, finding: str, evidence_ids: list[str]) -> dict[str, object]:
    return {"kind": kind, "finding": finding, "evidence_ids": evidence_ids}


GOOD = answer(claim("money_debited", "Paise kat gaye"), claim("stop_contact", "stop messaging me"))
INVESTIGATED = {**GOOD, "conclusions": []}


def request(
    text: str = TEXT, situation: Situation = Situation.FAILED, **changes: Any
) -> ReadingRequest:
    return replace(
        ReadingRequest(
            message_id=uuid4(),
            text=text,
            sent_at=SENT_AT,
            facts=facts_for(situation),
            look_up=BoundedLookup(lookup_for(situation)),
            case_id=CASE_ID,
        ),
        **changes,
    )


# --- The structure of an answer. ---------------------------------------------------------------


def test_the_schema_for_providers_and_our_own_check_agree() -> None:
    properties: Any = INVESTIGATED_SCHEMA["properties"]
    claims, unread, conclusions = (
        properties[name]["items"] for name in ("claims", "unread", "conclusions")
    )
    for schema, model in (
        (ANSWER_SCHEMA, ModelAnswer),
        (INVESTIGATED_SCHEMA, InvestigatedAnswer),
        (claims, ModelClaim),
        (unread, UnreadPart),
        (conclusions, ModelConclusion),
    ):
        fields = schema["properties"]
        assert list(fields) == list(model.model_fields) == schema["required"]  # type: ignore[call-overload]
        assert schema["additionalProperties"] is False
        assert all(field.is_required() for field in model.model_fields.values())
    assert set(claims["properties"]["kind"]["enum"]) == set(ClaimKind)
    assert all(kind.value in INSTRUCTION for kind in ClaimKind)


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "I think the customer paid.",
        "```json\n{}\n```",
        json.dumps(GOOD)[:-20],
        "[]",
        answer(claim("payment_captured", "Paise")),
        answer(claim("payment_made", "Paise", approved=True)),
        answer(action="send_link"),
        {"understood": "all", "claims": []},
        # The fields of format v1, with which a model copied our own IDs and amounts.
        answer(claim("payment_made", "Paise", payment_id="pay_KnownFail0001")),
        answer(claim("payment_made", "Paise", amount_text="3499.00")),
        answer(claim("payment_made", "Paise", assessment="supported")),
        answer(unread=[{"reason": "verified", "quote": "Paise"}]),
        answer(conclusions=[]),
        answer(claim("payment_made", "Paise"), understood="nothing"),
        answer(languages=["klingon"]),
        answer(*[claim("payment_made", "Paise")] * 21),
    ],
)
def test_any_other_structure_is_refused_without_repeating_it(bad: object) -> None:
    with pytest.raises(MalformedAnswerError) as error:
        parse_answer(bad)
    assert "customer paid" not in str(error.value) and "send_link" not in str(error.value)


def test_a_model_quotes_and_we_find_the_place_and_the_amount() -> None:
    reading = to_reading(
        TEXT,
        parse_answer(
            answer(
                claim("stop_contact", "stop messaging me"),
                claim("money_debited", "Paise kat gaye"),
            )
        ),
    )
    assert [(item.kind, item.start, item.amount_minor) for item in reading.claims] == [
        (ClaimKind.MONEY_DEBITED, 0, 349_900),
        (ClaimKind.STOP_CONTACT, 25, None),
    ]
    assert reading.complete


def test_the_same_words_twice_are_two_places_and_other_spellings_are_found() -> None:
    twice = to_reading(
        "paid, paid",
        parse_answer(
            answer(claim("payment_made", "paid"), claim("payment_made", "paid", certainty="unsure"))
        ),
    )
    assert [item.start for item in twice.claims] == [0, 6]
    # The same Hindi letter as one character and as two.
    text = "सड़क पर पैसे कट गए"
    assert to_reading(text, parse_answer(answer(claim("money_debited", "पैसे कट गए")))).claims
    assert to_reading(
        "caf\u00e9 paid", parse_answer(answer(claim("payment_made", "cafe\u0301 paid")))
    )


@pytest.mark.parametrize(
    "invented",
    [
        claim("payment_made", "I have paid"),
        claim("payment_made", "paise kat gaye"),  # Other capitals are other words.
        claim("payment_made", "   "),
        claim("money_debited", "Paise kat gaye Rs 9,999"),
        claim("money_debited", "Paise kat gaye Rs 3,49"),  # Not the whole number.
        claim("money_debited", "pay_KnownFail0001"),
        claim("stop_contact", "top messaging"),
    ],
)
@pytest.mark.asyncio
async def test_words_that_are_not_in_the_message_refuse_the_whole_answer(
    invented: dict[str, object],
) -> None:
    result = await attempt_single(answer(invented, claim("stop_contact", "stop messaging me")))
    assert (result.reading, result.failure) == (None, "invalid_reading")


def test_only_the_investigator_gets_our_records_and_nothing_else() -> None:
    raw = prompt_for(request("मुझे मैसेज मत भेजो"))
    sent = json.loads(raw)
    # The single call gets nothing of our records, so it cannot repeat them as a claim.
    assert sent.keys() == {"customer_message", "sent_at"} and "\\u" not in raw
    assert sent["customer_message"] == "मुझे मैसेज मत भेजो"
    shown = request_for_investigator(request("मुझे मैसेज मत भेजो"))
    assert shown.keys() == {"customer_message", "sent_at", "payments"}
    (payment,) = shown["payments"]  # type: ignore[misc]
    assert payment.keys() == {
        "payment_id",
        "record",
        "amount_minor",
        "last_confirmed_at",
        "evidence_ids",
    }
    assert ACCOUNT_ID not in str(shown) and str(PURCHASE_ID) not in str(shown)


# --- One call. ---------------------------------------------------------------------------------


class Scripted:
    """A transport that gives prepared answers, one for each call."""

    provider_name = "scripted"
    model_name = "model-asked-for"

    def __init__(self, *answers: object) -> None:
        self.answers = list(answers)
        self.prompts: list[str] = []

    async def ask(
        self, *, instruction: str, prompt: str, schema: Mapping[str, object]
    ) -> StructuredAnswer:
        assert instruction == INSTRUCTION and schema is ANSWER_SCHEMA
        self.prompts.append(prompt)
        item = self.answers.pop(0)
        if isinstance(item, Exception):
            raise item
        text = item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)
        return StructuredAnswer(text, "model-that-answered", 100, 20)


async def no_sleep(seconds: float) -> None:
    assert seconds <= 5


async def attempt_single(*answers: object, text: str = TEXT, **changes: Any) -> ReadingAttempt:
    return await attempt_reading(
        SingleCallReader(Scripted(*answers), sleep=no_sleep),
        request(text, **changes),
        timeout=timedelta(seconds=5),
    )


def failed(kind: EvidenceInvestigatorFailureKind) -> EvidenceInvestigatorProviderError:
    return EvidenceInvestigatorProviderError(f"it said: {TEXT}", kind=kind, retryable=False)


OUTAGE = failed(EvidenceInvestigatorFailureKind.TRANSIENT_PROVIDER)


@pytest.mark.asyncio
async def test_one_call_reads_several_intents_and_says_who_answered() -> None:
    result = await attempt_single(GOOD)
    assert result.reading is not None and result.failure is None
    assert [item.kind for item in result.reading.claims] == [
        ClaimKind.MONEY_DEBITED,
        ClaimKind.STOP_CONTACT,
    ]
    receipt = result.receipt()
    assert receipt is not None
    assert {**receipt, "latency_ms": 0} == {
        "provider": "scripted",
        "requested_model": "model-asked-for",
        "served_model": "model-that-answered",
        "calls": 1,
        "calls_with_usage": 1,
        "lookups": 0,
        "input_tokens": 100,
        "output_tokens": 20,
        "usage_complete": True,
        "latency_ms": 0,
    }


@pytest.mark.asyncio
async def test_a_model_may_give_up_or_understand_only_a_part() -> None:
    gave_up = (await attempt_single(answer(understood="nothing"))).reading
    part = (await attempt_single(answer(understood="part"))).reading
    assert gave_up is not None and gave_up.outcome is ReadingOutcome.ABSTAINED
    for reading in (gave_up, part):
        assert reading is not None
        assert caution_for(reading, ()).review == (ReviewReason.NOT_UNDERSTOOD,)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answers", "failure", "calls"),
    [
        (["not json"], "malformed_answer", 1),
        ([failed(EvidenceInvestigatorFailureKind.TIMEOUT)], "provider_timeout", 1),
        ([failed(EvidenceInvestigatorFailureKind.QUOTA_EXHAUSTED)], "provider_quota_exhausted", 1),
        ([OUTAGE, OUTAGE], "provider_transient_provider", 2),
        ([OUTAGE, GOOD], None, 2),
        ([RuntimeError(TEXT)], "reader_failed:RuntimeError", 1),
    ],
)
async def test_failures_are_bounded_named_and_counted(
    answers: list[object], failure: str | None, calls: int
) -> None:
    result = await attempt_single(*answers)
    assert (result.failure, result.meter.calls) == (failure, calls)
    assert (result.reading is None) == (failure is not None)
    # A failed call may have cost something that nobody told us.
    assert result.meter.usage_complete == (failure == "malformed_answer")
    assert "kat gaye" not in json.dumps([result.failure, result.receipt()])


@pytest.mark.asyncio
async def test_a_text_with_details_is_never_sent() -> None:
    transport = Scripted(GOOD)
    result = await attempt_reading(
        SingleCallReader(transport),
        request("call me on 98765 43210"),
        timeout=timedelta(seconds=5),
    )
    assert result.failure == "not_redacted"
    assert (transport.prompts, result.meter.calls) == ([], 0)


# --- What a model concludes about the payment. -------------------------------------------------


async def findings(
    situation: Situation, kind: str, assessment: str, evidence_ids: list[str]
) -> tuple[ClaimVerdict, AssessmentFinding | None]:
    told = answer(claim(kind, "paid"), conclusions=[conclude(kind, assessment, evidence_ids)])
    result = await attempt_steps(
        [call("report_reading", told)],
        message=request("I paid", facts=facts_for(situation)),
    )
    assert result.reading is not None
    facts = facts_for(situation)
    checked = tuple(
        check_claim(
            item,
            facts,
            account_id=ACCOUNT_ID,
            purchase_ids=frozenset({PURCHASE_ID}),
            sent_at=SENT_AT,
            checked_at=READ_AT,
        )
        for item in result.reading.claims
    )
    (finding,) = review_assessments(checked, facts)
    return checked[0].verdict, finding


def ids(situation: Situation) -> list[str]:
    return [item for fact in facts_for(situation) for item in fact.evidence_ids]


@pytest.mark.asyncio
async def test_a_model_cannot_establish_a_payment() -> None:
    failed_ids, both = ids(Situation.FAILED), ids(Situation.FAILED_THEN_PAID)
    n, s = ClaimVerdict.NOT_SUPPORTED, ClaimVerdict.SUPPORTED
    for situation, says, cites, verdict, finding in (
        # The message says "paid", the records say "failed", the model believes the message.
        (Situation.FAILED, "supported", failed_ids, n, AssessmentFinding.UNSUPPORTED),
        (Situation.FAILED, "not_supported", failed_ids, n, AssessmentFinding.AGREES),
        (Situation.FAILED, "not_supported", [], n, AssessmentFinding.WITHOUT_EVIDENCE),
        # Evidence of another purchase and evidence that does not exist look the same.
        (
            Situation.FAILED,
            "not_supported",
            ids(Situation.PAID),
            n,
            AssessmentFinding.UNKNOWN_EVIDENCE,
        ),
        (Situation.FAILED, "cannot_tell", ["made-up"], n, AssessmentFinding.UNKNOWN_EVIDENCE),
        (Situation.FAILED, "cannot_tell", [], n, AssessmentFinding.MORE_CAREFUL),
        (Situation.FAILED_THEN_PAID, "supported", both[1:], s, AssessmentFinding.AGREES),
        # The failed payment does not show that another one succeeded.
        (Situation.FAILED_THEN_PAID, "supported", both, s, AssessmentFinding.OTHER_EVIDENCE),
        (
            Situation.UNDECIDED,
            "supported",
            ids(Situation.UNDECIDED),
            ClaimVerdict.CANNOT_TELL,
            AssessmentFinding.UNSUPPORTED,
        ),
        (
            Situation.FAILED_OLD,
            "not_supported",
            ids(Situation.FAILED_OLD),
            ClaimVerdict.CANNOT_TELL,
            AssessmentFinding.UNSUPPORTED,
        ),
    ):
        assert await findings(situation, "payment_made", says, cites) == (verdict, finding)


# --- Step by step, with the real adapters. ------------------------------------------------------


def call(name: str, arguments: dict[str, object], number: int = 1) -> dict[str, object]:
    return {
        "model": "openai/gpt-oss-120b",
        "choices": [
            {
                "message": {
                    "content": None,
                    "tool_calls": [
                        {
                            "id": f"call_{number}",
                            "type": "function",
                            "function": {
                                "name": name,
                                "arguments": json.dumps(arguments, ensure_ascii=False),
                            },
                        }
                    ],
                }
            }
        ],
        "usage": {"prompt_tokens": 50, "completion_tokens": 5},
    }


def groq(
    replies: list[dict[str, object]], sent: list[dict[str, Any]]
) -> Callable[[], GroqEvidenceInvestigator]:
    def handle(http: httpx2.Request) -> httpx2.Response:
        sent.append(json.loads(http.content))
        return httpx2.Response(200, json=replies.pop(0))

    return lambda: GroqEvidenceInvestigator(
        api_key="test",
        model_name="openai/gpt-oss-120b",
        transport=httpx2.MockTransport(handle),
        task=READING_TASK,
    )


async def attempt_steps(
    replies: list[dict[str, object]],
    sent: list[dict[str, Any]] | None = None,
    message: ReadingRequest | None = None,
) -> ReadingAttempt:
    return await attempt_reading(
        StepByStepReader(
            groq(replies, sent if sent is not None else []),
            provider_name="groq",
            model_name="openai/gpt-oss-120b",
            sleep=no_sleep,
        ),
        message or request(),
        timeout=timedelta(seconds=5),
    )


CASE = {"case_id": str(CASE_ID)}


@pytest.mark.asyncio
async def test_the_investigator_looks_up_evidence_and_then_reads() -> None:
    sent: list[dict[str, Any]] = []
    result = await attempt_steps(
        [call("get_truth_snapshot", CASE), call("report_reading", INVESTIGATED, 2)], sent
    )
    assert result.failure is None and result.reading is not None
    single = (await attempt_single(GOOD)).reading
    assert result.reading == single
    meter = result.meter
    assert (meter.provider, meter.calls, meter.lookups, meter.input_tokens) == ("groq", 2, 1, 100)

    first, second = sent
    system, user = first["messages"]
    # Both readers get the same instructions, message and evidence.
    assert system["content"].startswith(INSTRUCTION)
    opened = json.loads(user["content"].removeprefix(READING_TASK.opening))
    assert json.loads(json.dumps(request_for_investigator(request()))).items() <= opened.items()
    tools = [tool["function"]["name"] for tool in first["tools"]]
    assert tools[-1] == "report_reading" and "complete_investigation" not in tools
    shown = json.loads(second["messages"][-1]["content"])
    assert (shown["outcome"], shown["payload"]["state"]) == ("succeeded", "payment_failed")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("replies", "failure"),
    [
        ([call("get_truth_snapshot", {"case_id": str(uuid4())})], "InvestigationToolRejectedError"),
        ([call("create_payment_link", CASE)], "malformed_answer"),
        ([call("complete_investigation", {"summary": "paid", "evidence_ids": ["x"]})], "malformed"),
        ([call("report_reading", answer(action="mark_paid"))], "malformed_answer"),
        ([call("report_reading", GOOD)], "malformed_answer"),  # Without conclusions.
        (
            [call("report_reading", answer(claim("payment_made", "I paid"), conclusions=[]))],
            "invalid_reading",
        ),
        (
            [call("get_route_health", CASE, n) for n in range(MAXIMUM_READER_LOOKUPS + 1)],
            "limit_reached:lookups",
        ),
    ],
)
async def test_the_investigator_stays_inside_its_limits(
    replies: list[dict[str, object]], failure: str
) -> None:
    result = await attempt_steps(replies)
    assert result.reading is None and failure in (result.failure or "")
    assert result.meter.lookups <= MAXIMUM_READER_LOOKUPS


@pytest.mark.asyncio
async def test_without_a_case_a_lookup_answers_unavailable() -> None:
    message = request(look_up=None, case_id=None)
    sent: list[dict[str, Any]] = []
    result = await attempt_steps(
        [
            call("get_truth_snapshot", {"case_id": str(message.message_id)}),
            call("report_reading", INVESTIGATED, 2),
        ],
        sent,
        message,
    )
    assert result.reading is not None
    assert json.loads(sent[1]["messages"][-1]["content"])["outcome"] == "unavailable"


@pytest.mark.asyncio
async def test_gemini_gets_the_same_task(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dict[str, Any]] = []

    async def generate(**options: Any) -> genai_types.GenerateContentResponse:
        seen.append(options)
        return genai_types.GenerateContentResponse.model_validate(
            {
                "model_version": "gemini-that-answered",
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"function_call": {"name": "report_reading", "args": INVESTIGATED}}
                            ]
                        }
                    }
                ],
                "usage_metadata": {
                    "prompt_token_count": 10,
                    "candidates_token_count": 5,
                    "thoughts_token_count": 7,
                },
            }
        )

    provider = GoogleGenAIEvidenceInvestigator(
        api_key="test", model_name="gemini-asked-for", task=READING_TASK, max_retries_per_model=0
    )
    monkeypatch.setattr(provider, "_client", lambda: fake_gemini(generate))
    result = await attempt_reading(
        StepByStepReader(lambda: provider, provider_name="gemini", model_name="gemini-asked-for"),
        request("पैसे कट गए, stop messaging me. Paise kat gaye"),
        timeout=timedelta(seconds=5),
    )
    assert result.reading is not None
    # Thinking is paid for as output.
    assert (result.meter.served_model, result.meter.output_tokens) == ("gemini-that-answered", 12)
    (options,) = seen
    assert options["config"].system_instruction == READING_TASK.instruction
    assert "पैसे कट गए" in options["contents"]


def fake_gemini(generate: Callable[..., Any]) -> SimpleNamespace:
    async def aclose() -> None:
        return None

    return SimpleNamespace(
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=generate), aclose=aclose),
        close=lambda: None,
    )


# --- Transports. -------------------------------------------------------------------------------


def chat(handle: Callable[[httpx2.Request], httpx2.Response]) -> ChatCompletionsTransport:
    return ChatCompletionsTransport(
        provider_name="groq",
        base_url="https://provider.invalid/v1",
        api_key="secret-key",
        model_name="some-model",
        transport=httpx2.MockTransport(handle),
    )


async def ask(transport: ChatCompletionsTransport | GeminiTransport) -> StructuredAnswer:
    return await transport.ask(instruction="i", prompt="p", schema=ANSWER_SCHEMA)


def completed(content: object = "{}", finish: str = "stop") -> dict[str, object]:
    return {
        "model": "served",
        "choices": [{"message": {"content": content}, "finish_reason": finish}],
        "usage": {"prompt_tokens": 7, "completion_tokens": 3},
    }


@pytest.mark.asyncio
async def test_a_chat_provider_is_asked_for_the_strict_structure() -> None:
    sent: list[httpx2.Request] = []

    def handle(http: httpx2.Request) -> httpx2.Response:
        sent.append(http)
        return httpx2.Response(200, json=completed())

    assert await ask(chat(handle)) == StructuredAnswer("{}", "served", 7, 3)
    (http,) = sent
    body = json.loads(http.content)
    assert body["response_format"]["json_schema"]["strict"] is True
    assert body["response_format"]["json_schema"]["schema"] == ANSWER_SCHEMA
    assert body["temperature"] == 0 and "tools" not in body


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "body", "kind"),
    [
        (429, {}, "quota_exhausted"),
        (401, {}, "access_denied"),
        (503, {}, "transient_provider"),
        (400, {}, "provider_rejected"),
        (200, {"choices": []}, "malformed_response"),
        (200, completed(None), "malformed_response"),
        # Cut off in the middle: claims could be missing.
        (200, completed("{}", "length"), "malformed_response"),
    ],
)
async def test_provider_failures_have_a_kind_and_no_secret(
    status: int, body: dict[str, object], kind: str
) -> None:
    with pytest.raises(EvidenceInvestigatorProviderError) as error:
        await ask(chat(lambda http: httpx2.Response(status, json=body)))
    assert error.value.kind == kind and "secret-key" not in str(error.value)


@pytest.mark.asyncio
async def test_a_slow_provider_is_a_timeout() -> None:
    def slow(http: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("slow", request=http)

    with pytest.raises(EvidenceInvestigatorProviderError) as error:
        await ask(chat(slow))
    assert error.value.kind is EvidenceInvestigatorFailureKind.TIMEOUT


@pytest.mark.asyncio
@pytest.mark.parametrize(("finish", "works"), [("STOP", True), ("MAX_TOKENS", False)])
async def test_gemini_answers_in_the_structure(finish: str, works: bool) -> None:
    async def generate(**options: Any) -> genai_types.GenerateContentResponse:
        assert options["config"].response_json_schema == ANSWER_SCHEMA
        return genai_types.GenerateContentResponse.model_validate(
            {
                "model_version": "models/served",
                "candidates": [{"finish_reason": finish, "content": {"parts": [{"text": "{}"}]}}],
                "usage_metadata": {"prompt_token_count": 7, "candidates_token_count": 3},
            }
        )

    transport = GeminiTransport(
        api_key="k",
        model_name="m",
        client=fake_gemini(generate),  # type: ignore[arg-type]
    )
    if works:
        assert await ask(transport) == StructuredAnswer("{}", "served", 7, 3)
    else:
        with pytest.raises(EvidenceInvestigatorProviderError):
            await ask(transport)


def test_no_provider_or_model_is_chosen_by_default() -> None:
    for transport in (ChatCompletionsTransport, GeminiTransport):
        with pytest.raises(TypeError):
            transport(api_key="k")  # type: ignore[call-arg]


def test_a_payment_without_evidence_is_still_a_payment() -> None:
    """It may have succeeded, so nobody can say that every known payment failed."""
    (known,) = facts_for(Situation.FAILED)
    silent = PaymentFact((), ACCOUNT_ID, PURCHASE_ID, "pay_Silent0001", None, 349_900, None)
    reading = to_reading("I paid", parse_answer(answer(claim("payment_made", "I paid"))))
    assert isinstance(reading, MessageReading)
    for facts, reason in (
        ([known], "every_known_payment_failed"),
        ([known, silent], "payment_not_decided"),
        ([known, replace(known, seen_at=READ_AT + timedelta(hours=1))], "payment_not_decided"),
        ([silent], "no_evidence"),
    ):
        result = check_claim(
            reading.claims[0],
            facts,
            account_id=ACCOUNT_ID,
            purchase_ids=frozenset({PURCHASE_ID}),
            sent_at=SENT_AT,
            checked_at=READ_AT,
        )
        assert result.reason == reason
    assert reading.claims[0].certainty is Certainty.STATED


@pytest.mark.asyncio
async def test_without_a_case_the_investigator_is_told_no_id_of_ours() -> None:
    asked: list[dict[str, Any]] = []

    class Listener:
        provider_name = "groq"

        async def next_turn(self, request: dict[str, Any]) -> InvestigatorProviderResponse:
            asked.append(request)
            nothing = parse_investigation({**answer(understood="nothing"), "conclusions": []})
            return InvestigatorProviderResponse(nothing, "served", None, 1, 1, "groq")

    message = ReadingRequest(message_id=uuid4(), text="hello", sent_at=SENT_AT, facts=())
    await StepByStepReader(Listener, provider_name="groq", model_name="asked").read(message)
    assert asked[0]["case"] == {"id": str(UUID(int=0))}
    assert str(message.message_id) not in str(asked)
