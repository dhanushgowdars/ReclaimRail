import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from google.genai import types
from pydantic import ValidationError

from app.domain.investigation import (
    InvestigatorProviderResponse,
    InvestigatorTurn,
)
from app.integrations.gemini.evidence_investigator import (
    INVESTIGATOR_RESPONSE_JSON_SCHEMA,
    EvidenceInvestigatorProviderError,
    ResilientEvidenceInvestigator,
    _normalize_structured_turn,
    _safe_provider_error_suffix,
    build_investigator_generation_config,
)
from app.services.recovery_investigator_benchmark import (
    load_frozen_corpus,
    run_investigator_benchmark,
)


class GoogleStyleClientError(Exception):
    code = 429
    status = "RESOURCE_EXHAUSTED"


class LegacyStatusCodeError(Exception):
    status_code = 503


class UnsafeProviderError(Exception):
    code = True
    status = "bad status: key=secret"


class InvalidSchemaProviderError(Exception):
    code = 400
    status = "INVALID_ARGUMENT"

    def __str__(self) -> str:
        return (
            "Invalid JSON payload received: unknown additional_properties "
            "at response_json_schema; secret=must-not-be-retained"
        )


class SequenceProvider:
    def __init__(self, outcomes: list[object]) -> None:
        self.outcomes = outcomes
        self.call_count = 0

    async def next_turn(self, request: dict[str, object]) -> InvestigatorProviderResponse:
        outcome = self.outcomes[self.call_count]
        self.call_count += 1
        if isinstance(outcome, Exception):
            raise outcome
        assert isinstance(outcome, InvestigatorProviderResponse)
        return outcome


def _response(model_name: str) -> InvestigatorProviderResponse:
    return InvestigatorProviderResponse(turn={"action": "abstain"}, model_name=model_name)


def _provider_error(
    code: int,
    status: str,
    *,
    retryable: bool,
    fallback_eligible: bool,
) -> EvidenceInvestigatorProviderError:
    return EvidenceInvestigatorProviderError(
        f"Gemini evidence investigation failed: ClientError code={code} status={status}",
        code=code,
        status=status,
        retryable=retryable,
        fallback_eligible=fallback_eligible,
    )


def test_safe_provider_error_suffix_reads_google_genai_taxonomy() -> None:
    assert _safe_provider_error_suffix(GoogleStyleClientError()) == (
        " code=429 status=RESOURCE_EXHAUSTED"
    )


def test_safe_provider_error_suffix_supports_legacy_status_code() -> None:
    assert _safe_provider_error_suffix(LegacyStatusCodeError()) == " code=503"


def test_safe_provider_error_suffix_rejects_untrusted_error_content() -> None:
    assert _safe_provider_error_suffix(UnsafeProviderError("raw provider secret")) == ""


def test_safe_provider_error_suffix_classifies_schema_failure_without_raw_text() -> None:
    suffix = _safe_provider_error_suffix(InvalidSchemaProviderError())

    assert suffix == (
        " code=400 status=INVALID_ARGUMENT "
        "diagnostic=invalid_json_payload,schema_additional_properties,response_json_schema"
    )
    assert "must-not-be-retained" not in suffix


def test_generation_config_uses_common_model_contract_without_sdk_tools() -> None:
    config = build_investigator_generation_config(
        temperature=0.0,
        max_output_tokens=2048,
    )

    assert config.thinking_config is not None
    assert config.thinking_config.thinking_level is types.ThinkingLevel.LOW
    assert config.response_mime_type == "application/json"
    assert config.response_schema is None
    assert config.response_json_schema == INVESTIGATOR_RESPONSE_JSON_SCHEMA
    assert config.tools is None
    assert config.automatic_function_calling is not None
    assert config.automatic_function_calling.disable is True


def test_investigator_response_schema_uses_provider_supported_json_schema() -> None:
    forbidden = {
        "$defs",
        "$ref",
        "additionalProperties",
        "maxItems",
        "default",
        "pattern",
        "title",
    }

    def visit(value: object) -> None:
        if isinstance(value, dict):
            assert forbidden.isdisjoint(value)
            if "type" in value:
                assert isinstance(value["type"], str)
            for item in value.values():
                visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)

    visit(INVESTIGATOR_RESPONSE_JSON_SCHEMA)
    required = INVESTIGATOR_RESPONSE_JSON_SCHEMA["required"]
    properties = INVESTIGATOR_RESPONSE_JSON_SCHEMA["properties"]
    assert isinstance(required, list)
    assert isinstance(properties, dict)
    assert required == [
        "action",
        "tool_name",
        "tool_arguments",
        "hypotheses",
        "summary",
        "evidence_ids",
        "abstention_reason",
    ]
    tool_arguments = properties["tool_arguments"]
    assert isinstance(tool_arguments, dict)
    assert tool_arguments["required"] == ["case_id"]
    hypothesis = properties["hypotheses"]
    assert isinstance(hypothesis, dict)
    hypothesis_items = hypothesis["items"]
    assert isinstance(hypothesis_items, dict)
    assert hypothesis_items["required"] == ["key", "claim", "status"]


@pytest.mark.asyncio
async def test_resilient_provider_retries_transient_failure_with_backoff() -> None:
    provider = SequenceProvider(
        [
            _provider_error(
                503,
                "UNAVAILABLE",
                retryable=True,
                fallback_eligible=True,
            ),
            _response("gemini-primary"),
        ],
    )
    sleep = AsyncMock()
    resilient = ResilientEvidenceInvestigator(
        (("gemini-primary", provider),),
        retry_base_seconds=1.0,
        retry_max_seconds=2.0,
        retry_jitter_ratio=0.0,
        sleep=sleep,
    )

    response = await resilient.next_turn({"case": {"id": "case-1"}})

    assert response.model_name == "gemini-primary"
    assert [item.outcome for item in response.provider_attempts] == [
        "transient_failure",
        "succeeded",
    ]
    sleep.assert_awaited_once_with(1.0)


@pytest.mark.asyncio
async def test_resilient_provider_fails_over_after_transient_retry_budget() -> None:
    primary = SequenceProvider(
        [
            _provider_error(
                503,
                "UNAVAILABLE",
                retryable=True,
                fallback_eligible=True,
            ),
            _provider_error(
                503,
                "UNAVAILABLE",
                retryable=True,
                fallback_eligible=True,
            ),
        ],
    )
    fallback = SequenceProvider([_response("gemini-fallback")])
    resilient = ResilientEvidenceInvestigator(
        (("gemini-primary", primary), ("gemini-fallback", fallback)),
        retry_jitter_ratio=0.0,
        sleep=AsyncMock(),
    )

    response = await resilient.next_turn({"case": {"id": "case-1"}})

    assert response.model_name == "gemini-fallback"
    assert [item.model_name for item in response.provider_attempts] == [
        "gemini-primary",
        "gemini-primary",
        "gemini-fallback",
    ]


@pytest.mark.asyncio
async def test_resilient_provider_does_not_retry_invalid_request() -> None:
    primary = SequenceProvider(
        [
            _provider_error(
                400,
                "INVALID_ARGUMENT",
                retryable=False,
                fallback_eligible=False,
            ),
        ],
    )
    fallback = SequenceProvider([_response("must-not-run")])
    resilient = ResilientEvidenceInvestigator(
        (("gemini-primary", primary), ("gemini-fallback", fallback)),
        sleep=AsyncMock(),
    )

    with pytest.raises(EvidenceInvestigatorProviderError) as captured:
        await resilient.next_turn({"case": {"id": "case-1"}})

    assert captured.value.code == 400
    assert len(captured.value.provider_attempts) == 1
    assert fallback.call_count == 0


@pytest.mark.asyncio
async def test_resilient_provider_falls_back_without_retry_for_missing_model() -> None:
    unavailable_model = SequenceProvider(
        [
            _provider_error(
                404,
                "NOT_FOUND",
                retryable=False,
                fallback_eligible=True,
            ),
        ],
    )
    fallback = SequenceProvider([_response("gemini-fallback")])
    resilient = ResilientEvidenceInvestigator(
        (("missing-model", unavailable_model), ("gemini-fallback", fallback)),
        sleep=AsyncMock(),
    )

    response = await resilient.next_turn({"case": {"id": "case-1"}})

    assert response.model_name == "gemini-fallback"
    assert unavailable_model.call_count == 1
    assert fallback.call_count == 1


def test_provider_placeholders_normalize_without_weakening_turn_validation() -> None:
    raw = {
        "action": "complete",
        "tool_name": "",
        "tool_arguments": {"case_id": ""},
        "hypotheses": [],
        "summary": "The signed failure webhook confirms the failed payment.",
        "evidence_ids": ["truth_failure", "ev_failure_webhook"],
        "abstention_reason": "null",
    }

    normalized = _normalize_structured_turn(json.dumps(raw))
    turn = InvestigatorTurn.model_validate(normalized)

    assert turn.action.value == "complete"
    assert turn.tool_name is None
    assert turn.tool_arguments is None
    assert turn.abstention_reason is None
    assert turn.summary == raw["summary"]


def test_provider_cannot_complete_without_summary_or_evidence() -> None:
    raw = {
        "action": "complete",
        "tool_name": "",
        "tool_arguments": {"case_id": ""},
        "hypotheses": [],
        "summary": "",
        "evidence_ids": [],
        "abstention_reason": "",
    }

    normalized = _normalize_structured_turn(json.dumps(raw))
    with pytest.raises(
        ValidationError,
        match="Completed investigation requires summary and evidence",
    ):
        InvestigatorTurn.model_validate(normalized)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("code", "status", "retryable", "fallback_eligible"),
    [
        (429, "RESOURCE_EXHAUSTED", True, True),
        (429, None, True, True),
        (None, "RESOURCE_EXHAUSTED", True, True),
        (429, "RESOURCE_EXHAUSTED", False, False),
    ],
)
async def test_benchmark_quota_never_retries_or_calls_fallback(
    code: int | None,
    status: str | None,
    retryable: bool,
    fallback_eligible: bool,
) -> None:
    primary = SequenceProvider(
        [
            EvidenceInvestigatorProviderError(
                "Provider quota exhausted",
                code=code,
                status=status,
                retryable=retryable,
                fallback_eligible=fallback_eligible,
            ),
            _response("must-not-retry"),
        ]
    )
    fallback = SequenceProvider([_response("must-not-fallback")])
    sleep = AsyncMock()
    resilient = ResilientEvidenceInvestigator(
        (("primary", primary), ("fallback", fallback)),
        sleep=sleep,
    )

    with pytest.raises(EvidenceInvestigatorProviderError) as captured:
        await resilient.next_turn({"benchmark": {"scenario_id": "quota-test"}})

    assert primary.call_count == 1
    assert fallback.call_count == 0
    sleep.assert_not_awaited()
    assert captured.value.code == code
    assert captured.value.status == status
    assert captured.value.retryable is False
    assert captured.value.fallback_eligible is False
    assert "benchmark_quota_exhausted" in str(captured.value)
    assert len(captured.value.provider_attempts) == 1
    assert captured.value.provider_attempts[0].error_code == code
    assert captured.value.provider_attempts[0].error_status == status


@pytest.mark.asyncio
async def test_normal_investigation_retains_configured_quota_retry() -> None:
    primary = SequenceProvider(
        [
            _provider_error(429, "RESOURCE_EXHAUSTED", retryable=True, fallback_eligible=True),
            _response("primary"),
        ]
    )
    sleep = AsyncMock()
    resilient = ResilientEvidenceInvestigator(
        (("primary", primary),),
        sleep=sleep,
        retry_jitter_ratio=0.0,
    )

    response = await resilient.next_turn({"case": {"id": "case-1"}})

    assert primary.call_count == 2
    assert response.model_name == "primary"
    assert len(response.provider_attempts) == 2
    sleep.assert_awaited_once()


@pytest.mark.asyncio
async def test_benchmark_503_retains_transient_retry_and_fallback() -> None:
    primary = SequenceProvider(
        [
            _provider_error(503, "UNAVAILABLE", retryable=True, fallback_eligible=True),
            _provider_error(503, "UNAVAILABLE", retryable=True, fallback_eligible=True),
        ]
    )
    fallback = SequenceProvider([_response("fallback")])
    sleep = AsyncMock()
    resilient = ResilientEvidenceInvestigator(
        (("primary", primary), ("fallback", fallback)),
        sleep=sleep,
        retry_jitter_ratio=0.0,
    )

    response = await resilient.next_turn({"benchmark": {"scenario_id": "transient-test"}})

    assert primary.call_count == 2
    assert fallback.call_count == 1
    assert response.model_name == "fallback"
    sleep.assert_awaited_once()


@pytest.mark.asyncio
async def test_full_benchmark_guard_and_resilient_provider_stop_after_one_quota_call() -> None:
    corpus_path = Path(__file__).parents[1] / "evaluation" / "phase17-investigator-corpus.json"
    scenarios = load_frozen_corpus(corpus_path.read_text(encoding="utf-8"))
    primary = SequenceProvider(
        [
            _provider_error(429, "RESOURCE_EXHAUSTED", retryable=True, fallback_eligible=True),
            _response("must-not-retry"),
        ]
    )
    fallback = SequenceProvider([_response("must-not-fallback")])
    sleep = AsyncMock()
    resilient = ResilientEvidenceInvestigator(
        (("primary", primary), ("fallback", fallback)),
        sleep=sleep,
    )

    report = await run_investigator_benchmark({"quota-route": resilient}, scenarios)

    model = report["models"][0]
    assert primary.call_count == 1
    assert fallback.call_count == 0
    sleep.assert_not_awaited()
    assert model["scenarios_run"] == 1
    assert model["skipped_scenario_ids"] == [item.scenario_id for item in scenarios[1:]]
    assert model["run_complete"] is False
    assert model["quality_metrics_complete"] is False
    assert model["truth_compatible_rate"] is None
    assert model["results"][0]["provider_attempts"][0]["error_code"] == 429
    assert report["selected_model"] is None
