import json
from collections.abc import Sequence
from pathlib import Path

import pytest

from app.domain.investigation import (
    InvestigationTurnAction,
    InvestigatorProviderResponse,
    InvestigatorTurn,
)
from app.integrations.gemini.evidence_investigator import EvidenceInvestigatorProviderError
from app.services.recovery_investigator_benchmark import (
    FrozenInvestigationScenario,
    load_frozen_corpus,
    run_frozen_scenario,
    run_investigator_benchmark,
)

CORPUS_PATH = Path(__file__).parents[1] / "evaluation" / "phase17-investigator-corpus.json"


class SequenceProvider:
    def __init__(self, turns: Sequence[InvestigatorTurn]) -> None:
        self.turns = list(turns)

    async def next_turn(self, request: dict[str, object]) -> InvestigatorProviderResponse:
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


def test_frozen_corpus_rejects_required_evidence_not_in_observations() -> None:
    raw = json.loads(CORPUS_PATH.read_text(encoding="utf-8"))
    raw[0]["required_evidence_ids"] = ["missing-evidence"]

    with pytest.raises(ValueError, match="Required evidence"):
        load_frozen_corpus(json.dumps(raw))
