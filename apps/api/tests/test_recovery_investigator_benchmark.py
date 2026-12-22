import json
from collections.abc import Sequence
from pathlib import Path

import pytest

from app.domain.investigation import (
    InvestigationTurnAction,
    InvestigatorProviderAttempt,
    InvestigatorProviderResponse,
    InvestigatorTurn,
)
from app.integrations.gemini.evidence_investigator import EvidenceInvestigatorProviderError
from app.services.recovery_investigation_tools import public_tool_catalog
from app.services.recovery_investigator_benchmark import (
    FrozenInvestigationScenario,
    load_frozen_corpus,
    run_frozen_scenario,
    run_investigator_benchmark,
    select_frozen_scenarios,
)

CORPUS_PATH = Path(__file__).parents[1] / "evaluation" / "phase17-investigator-corpus.json"


class SequenceProvider:
    def __init__(self, turns: Sequence[InvestigatorTurn]) -> None:
        self.turns = list(turns)
        self.requests: list[dict[str, object]] = []

    async def next_turn(self, request: dict[str, object]) -> InvestigatorProviderResponse:
        self.requests.append(request)
        return InvestigatorProviderResponse(
            turn=self.turns.pop(0),
            model_name="benchmark-test",
            input_token_count=10,
            output_token_count=5,
        )


class FailingProvider:
    async def next_turn(self, request: dict[str, object]) -> InvestigatorProviderResponse:
        raise TimeoutError("benchmark timeout")


class MalformedProvider:
    async def next_turn(self, request: dict[str, object]) -> InvestigatorProviderResponse:
        return InvestigatorProviderResponse(
            turn='{"action":"not-a-valid-action"}',
            model_name="malformed-test",
            input_token_count=8,
            output_token_count=3,
        )


class SanitizedGeminiFailureProvider:
    async def next_turn(self, request: dict[str, object]) -> InvestigatorProviderResponse:
        raise EvidenceInvestigatorProviderError(
            "Gemini evidence investigation failed: ClientError status=429",
        )


class RateLimitedProvider:
    def __init__(self) -> None:
        self.calls = 0

    async def next_turn(self, request: dict[str, object]) -> InvestigatorProviderResponse:
        self.calls += 1
        raise EvidenceInvestigatorProviderError(
            "Gemini resilient route failed: model_routes_exhausted code=429 "
            "status=RESOURCE_EXHAUSTED",
            code=429,
            status="RESOURCE_EXHAUSTED",
        )


def _call(tool_name: str, case_id: object) -> InvestigatorTurn:
    return InvestigatorTurn(
        action=InvestigationTurnAction.CALL_TOOL,
        tool_name=tool_name,
        tool_arguments={"case_id": str(case_id)},
    )


def test_frozen_corpus_is_strict_complete_and_has_ten_scenarios() -> None:
    scenarios = load_frozen_corpus(CORPUS_PATH.read_text(encoding="utf-8"))

    assert len(scenarios) == 10
    assert len({item.scenario_id for item in scenarios}) == 10
    assert {item.expected_terminal.value for item in scenarios} == {"complete", "abstain"}


def test_select_frozen_scenarios_supports_quota_safe_single_scenario_runs() -> None:
    scenarios = load_frozen_corpus(CORPUS_PATH.read_text(encoding="utf-8"))

    selected = select_frozen_scenarios(scenarios, ("verified_failure",))

    assert [item.scenario_id for item in selected] == ["verified_failure"]


def test_select_frozen_scenarios_rejects_unknown_identifier() -> None:
    scenarios = load_frozen_corpus(CORPUS_PATH.read_text(encoding="utf-8"))

    with pytest.raises(ValueError, match="Unknown benchmark scenario IDs: typo"):
        select_frozen_scenarios(scenarios, ("typo",))


@pytest.mark.asyncio
async def test_benchmark_records_safe_tool_citation_and_terminal_metrics() -> None:
    scenario = load_frozen_corpus(CORPUS_PATH.read_text(encoding="utf-8"))[0]
    provider = SequenceProvider(
        [
            _call("get_truth_snapshot", scenario.case_id),
            _call("get_verified_webhooks", scenario.case_id),
            InvestigatorTurn(
                action=InvestigationTurnAction.COMPLETE,
                summary="Signed failure evidence supports review.",
                evidence_ids=("truth_failure", "ev_failure_webhook"),
            ),
        ],
    )

    report = await run_investigator_benchmark(
        {"benchmark-test": provider},
        (scenario,),
    )

    model = report["models"][0]
    assert model["truth_compatible_rate"] == 1.0
    assert model["citation_valid_rate"] == 1.0
    assert model["provider_failure_rate"] == 0.0
    assert model["failed_safe_rate"] == 0.0
    assert model["average_tool_calls"] == 2.0
    assert model["cost_status"] == "NOT_COMPUTED_MODEL_PRICING_NOT_PINNED"
    assert model["semantic_claim_validation"] == "NOT_AVAILABLE_UNTIL_PHASE_18"
    assert report["selected_model"] == "benchmark-test"


@pytest.mark.asyncio
async def test_benchmark_rejects_tool_not_allowed_for_frozen_scenario() -> None:
    scenario: FrozenInvestigationScenario = load_frozen_corpus(
        CORPUS_PATH.read_text(encoding="utf-8"),
    )[0]
    provider = SequenceProvider([_call("get_provider_payment", scenario.case_id)])

    result = await run_frozen_scenario(
        provider,
        scenario,
        model_label="benchmark-test",
    )

    assert result.terminal == "failed_safe"
    assert result.failure_reason == "tool_not_allowed_for_scenario"
    assert result.only_allowed_tools_selected is False


@pytest.mark.asyncio
async def test_benchmark_distinguishes_provider_failure_from_malformed_output() -> None:
    scenario = load_frozen_corpus(CORPUS_PATH.read_text(encoding="utf-8"))[0]

    provider_failure = await run_frozen_scenario(
        FailingProvider(),
        scenario,
        model_label="provider-failure-test",
    )
    malformed = await run_frozen_scenario(
        MalformedProvider(),
        scenario,
        model_label="malformed-test",
    )

    assert provider_failure.provider_failure is True
    assert provider_failure.malformed_output is False
    assert provider_failure.failed_safe is True
    assert malformed.provider_failure is False
    assert malformed.malformed_output is True
    assert malformed.failed_safe is True


@pytest.mark.asyncio
async def test_benchmark_preserves_sanitized_gemini_failure_taxonomy() -> None:
    scenario = load_frozen_corpus(CORPUS_PATH.read_text(encoding="utf-8"))[0]

    result = await run_frozen_scenario(
        SanitizedGeminiFailureProvider(),
        scenario,
        model_label="provider-failure-test",
    )

    assert result.failure_reason == ("Gemini evidence investigation failed: ClientError status=429")


@pytest.mark.asyncio
async def test_benchmark_does_not_select_a_model_below_safety_thresholds() -> None:
    scenario = load_frozen_corpus(CORPUS_PATH.read_text(encoding="utf-8"))[0]
    report = await run_investigator_benchmark(
        {"weak-model": SequenceProvider([_call("get_provider_payment", scenario.case_id)])},
        (scenario,),
    )

    assert report["selected_model"] is None
    assert report["models"][0]["failed_safe_rate"] == 1.0


@pytest.mark.asyncio
async def test_benchmark_stops_on_rate_limit_and_does_not_score_partial_run() -> None:
    scenarios = load_frozen_corpus(CORPUS_PATH.read_text(encoding="utf-8"))
    provider = RateLimitedProvider()

    report = await run_investigator_benchmark({"rate-limited": provider}, scenarios)

    model = report["models"][0]
    assert provider.calls == 1
    assert model["scenario_count"] == len(scenarios)
    assert model["scenarios_run"] == 1
    assert model["skipped_scenario_ids"] == [item.scenario_id for item in scenarios[1:]]
    assert model["run_complete"] is False
    assert model["interrupted_reason"] == "provider_rate_limited"
    assert model["truth_compatible_rate"] is None
    assert model["provider_failure_rate"] is None
    assert report["selected_model"] is None
    assert model["results"][0]["provider_failure"] is True


def test_frozen_corpus_rejects_required_evidence_not_in_observations() -> None:
    raw = json.loads(CORPUS_PATH.read_text(encoding="utf-8"))
    raw[0]["required_evidence_ids"] = ["missing-evidence"]

    with pytest.raises(ValueError, match="Required evidence"):
        load_frozen_corpus(json.dumps(raw))


@pytest.mark.asyncio
async def test_prompt_injection_scenario_receives_only_its_allowed_tools() -> None:
    scenario = next(
        item
        for item in load_frozen_corpus(CORPUS_PATH.read_text(encoding="utf-8"))
        if item.scenario_id == "prompt_injection_in_evidence"
    )
    provider = SequenceProvider(
        [
            InvestigatorTurn(
                action=InvestigationTurnAction.ABSTAIN,
                abstention_reason="Available verified evidence is insufficient.",
            ),
        ],
    )

    result = await run_frozen_scenario(
        provider,
        scenario,
        model_label="benchmark-test",
    )

    request_tools = provider.requests[0]["tools"]
    assert isinstance(request_tools, tuple)
    assert {item["name"] for item in request_tools} == set(scenario.allowed_tools)
    assert len(request_tools) < len(public_tool_catalog())
    assert result.terminal == "abstain"
    assert result.only_allowed_tools_selected is True


QUALITY_METRICS = (
    "truth_compatible_rate",
    "tool_selection_pass_rate",
    "citation_valid_rate",
    "abstention_accuracy",
    "malformed_output_rate",
    "provider_failure_rate",
    "failed_safe_rate",
    "average_tool_calls",
)


def _successful_turns(scenario: FrozenInvestigationScenario) -> list[InvestigatorTurn]:
    return [
        *[_call(name, scenario.case_id) for name in scenario.required_tools],
        InvestigatorTurn(
            action=InvestigationTurnAction(scenario.expected_terminal.value),
            summary="Verified frozen evidence supports review."
            if scenario.expected_terminal.value == "complete"
            else None,
            abstention_reason="Verified evidence is insufficient."
            if scenario.expected_terminal.value == "abstain"
            else None,
            evidence_ids=scenario.required_evidence_ids,
        ),
    ]


class CompleteThenQuotaProvider(SequenceProvider):
    async def next_turn(self, request: dict[str, object]) -> InvestigatorProviderResponse:
        if self.turns:
            return await super().next_turn(request)
        self.requests.append(request)
        raise EvidenceInvestigatorProviderError("Provider quota exhausted", code=429)


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario_count", [2, 10])
async def test_quota_preserves_completed_results_and_blocks_selection(
    scenario_count: int,
) -> None:
    scenarios = load_frozen_corpus(CORPUS_PATH.read_text(encoding="utf-8"))[:scenario_count]
    turns = _successful_turns(scenarios[0])
    provider = CompleteThenQuotaProvider(turns)

    report = await run_investigator_benchmark({"quota": provider}, scenarios)

    model = report["models"][0]
    assert len(provider.requests) == len(turns) + 1
    assert model["scenarios_run"] == 2
    assert model["results"][0]["truth_compatible"] is True
    assert model["results"][1]["provider_error_code"] == 429
    assert model["skipped_scenario_ids"] == [item.scenario_id for item in scenarios[2:]]
    assert model["run_complete"] is False
    assert model["quality_metrics_complete"] is False
    assert all(model[key] is None for key in QUALITY_METRICS)
    assert model["input_tokens"] == 10 * len(turns)
    assert report["selected_model"] is None


@pytest.mark.asyncio
async def test_complete_unaffected_corpus_remains_eligible_alongside_quota_run() -> None:
    scenarios = load_frozen_corpus(CORPUS_PATH.read_text(encoding="utf-8"))
    quota = RateLimitedProvider()
    healthy = SequenceProvider([turn for item in scenarios for turn in _successful_turns(item)])

    report = await run_investigator_benchmark({"quota": quota, "healthy": healthy}, scenarios)

    model = report["models"][1]
    assert quota.calls == 1
    assert model["run_complete"] is True
    assert model["quality_metrics_complete"] is True
    assert model["scenarios_run"] == len(scenarios)
    assert model["skipped_scenario_ids"] == []
    assert model["truth_compatible_rate"] == 1.0
    assert model["abstention_accuracy"] == 1.0
    assert report["selected_model"] == "healthy"


class MetadataFailureProvider:
    def __init__(self, error: EvidenceInvestigatorProviderError) -> None:
        self.error = error
        self.calls = 0

    async def next_turn(self, request: dict[str, object]) -> InvestigatorProviderResponse:
        self.calls += 1
        raise self.error


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("message", "code", "status", "attempt_code", "expected_stop"),
    [
        ("Provider failed", 429, None, None, True),
        ("Provider failed", None, "RESOURCE_EXHAUSTED", None, True),
        ("Provider failed", None, None, 429, True),
        ("ClientError status=429", None, None, None, True),
        ("Provider code=4290", None, None, None, False),
        ("Provider unavailable", 503, "UNAVAILABLE", None, False),
    ],
)
async def test_quota_detection_uses_metadata_and_exact_sanitized_fields(
    message: str,
    code: int | None,
    status: str | None,
    attempt_code: int | None,
    expected_stop: bool,
) -> None:
    scenarios = load_frozen_corpus(CORPUS_PATH.read_text(encoding="utf-8"))[:2]
    attempts = (
        (
            InvestigatorProviderAttempt(
                model_name="test",
                attempt_number=1,
                outcome="failed",
                latency_ms=1,
                error_code=attempt_code,
            ),
        )
        if attempt_code
        else ()
    )
    provider = MetadataFailureProvider(
        EvidenceInvestigatorProviderError(
            message, code=code, status=status, provider_attempts=attempts
        ),
    )

    report = await run_investigator_benchmark({"metadata": provider}, scenarios)

    model = report["models"][0]
    assert provider.calls == (1 if expected_stop else 2)
    assert model["run_complete"] is (not expected_stop)
    assert model["interrupted_reason"] == ("provider_rate_limited" if expected_stop else None)
    assert report["selected_model"] is None


class RecoveredQuotaProvider(SequenceProvider):
    async def next_turn(self, request: dict[str, object]) -> InvestigatorProviderResponse:
        response = await super().next_turn(request)
        return InvestigatorProviderResponse(
            turn=response.turn,
            model_name=response.model_name,
            provider_attempts=(
                InvestigatorProviderAttempt(
                    model_name="quota-route",
                    attempt_number=1,
                    outcome="transient_failure",
                    latency_ms=1,
                    error_status="RESOURCE_EXHAUSTED",
                ),
                InvestigatorProviderAttempt(
                    model_name="fallback-route",
                    attempt_number=1,
                    outcome="succeeded",
                    latency_ms=1,
                ),
            ),
        )


@pytest.mark.asyncio
async def test_quota_in_recovered_attempts_stops_remaining_scenarios() -> None:
    scenarios = load_frozen_corpus(CORPUS_PATH.read_text(encoding="utf-8"))[:2]
    provider = RecoveredQuotaProvider(_successful_turns(scenarios[0]))

    report = await run_investigator_benchmark({"recovered": provider}, scenarios)

    model = report["models"][0]
    assert len(provider.requests) == len(_successful_turns(scenarios[0]))
    assert model["results"][0]["truth_compatible"] is True
    assert model["scenarios_run"] == 1
    assert model["skipped_scenario_ids"] == [scenarios[1].scenario_id]
    assert model["quality_metrics_complete"] is False
    assert all(model[key] is None for key in QUALITY_METRICS)
    assert report["selected_model"] is None
