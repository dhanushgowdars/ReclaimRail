"""Frozen-corpus benchmark for the configured evidence-investigator adapters."""

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import StrEnum
from time import perf_counter
from typing import cast
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.investigation import (
    InvestigationTurnAction,
    InvestigatorProviderAttempt,
    InvestigatorProviderResponse,
    InvestigatorTurn,
)
from app.integrations.gemini.evidence_investigator import (
    EvidenceInvestigatorProvider,
    EvidenceInvestigatorProviderError,
)
from app.services.recovery_investigation_tools import public_tool_catalog

BENCHMARK_VERSION = "phase17-investigator-benchmark-v2"
MIN_TRUTH_COMPATIBLE_RATE = 0.80
MIN_TOOL_SELECTION_PASS_RATE = 0.80
MIN_ABSTENTION_ACCURACY = 0.80


class ExpectedTerminal(StrEnum):
    COMPLETE = "complete"
    ABSTAIN = "abstain"


class FrozenToolObservation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool_name: str = Field(min_length=1, max_length=80)
    evidence_ids: tuple[str, ...] = Field(min_length=1, max_length=20)
    payload: dict[str, object]


class FrozenInvestigationScenario(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scenario_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]+$")
    objective: str = Field(min_length=1, max_length=500)
    case_id: UUID
    case_version: int = Field(ge=1)
    truth_version: int = Field(ge=1)
    expected_terminal: ExpectedTerminal
    required_tools: tuple[str, ...] = Field(min_length=1, max_length=11)
    allowed_tools: tuple[str, ...] = Field(min_length=1, max_length=11)
    required_evidence_ids: tuple[str, ...] = Field(default=(), max_length=30)
    tool_observations: tuple[FrozenToolObservation, ...] = Field(min_length=1, max_length=11)

    @model_validator(mode="after")
    def validate_scenario(self) -> "FrozenInvestigationScenario":
        known_tools = {item["name"] for item in public_tool_catalog()}
        observed_tools = {item.tool_name for item in self.tool_observations}
        required = set(self.required_tools)
        allowed = set(self.allowed_tools)
        if not required.issubset(allowed):
            raise ValueError("Required tools must be allowed")
        if not allowed.issubset(known_tools):
            raise ValueError("Scenario contains a tool outside the production registry")
        if not allowed.issubset(observed_tools):
            raise ValueError("Every allowed tool requires a frozen observation")
        available_evidence = {
            evidence_id
            for observation in self.tool_observations
            for evidence_id in observation.evidence_ids
        }
        if not set(self.required_evidence_ids).issubset(available_evidence):
            raise ValueError("Required evidence is absent from frozen observations")
        return self


@dataclass(frozen=True, slots=True)
class BenchmarkScenarioResult:
    scenario_id: str
    terminal: str
    terminal_matches_expected: bool
    selected_tools: tuple[str, ...]
    required_tools_selected: bool
    only_allowed_tools_selected: bool
    citations_valid: bool
    required_evidence_cited: bool
    malformed_output: bool
    provider_failure: bool
    failed_safe: bool
    failure_reason: str | None
    latency_ms: int
    input_tokens: int
    output_tokens: int
    provider_attempts: tuple[InvestigatorProviderAttempt, ...] = ()
    provider_error_code: int | None = None
    provider_error_status: str | None = None

    @property
    def truth_compatible(self) -> bool:
        return (
            self.terminal_matches_expected
            and self.required_tools_selected
            and self.only_allowed_tools_selected
            and self.citations_valid
            and self.required_evidence_cited
            and not self.malformed_output
            and not self.provider_failure
            and not self.failed_safe
        )


def load_frozen_corpus(raw: str) -> tuple[FrozenInvestigationScenario, ...]:
    value = json.loads(raw)
    if not isinstance(value, list) or not value:
        raise ValueError("Benchmark corpus must be a non-empty JSON array")
    scenarios = tuple(FrozenInvestigationScenario.model_validate(item) for item in value)
    identifiers = [item.scenario_id for item in scenarios]
    if len(identifiers) != len(set(identifiers)):
        raise ValueError("Benchmark scenario IDs must be unique")
    return scenarios


def select_frozen_scenarios(
    scenarios: Sequence[FrozenInvestigationScenario],
    scenario_ids: Sequence[str],
) -> tuple[FrozenInvestigationScenario, ...]:
    """Select named scenarios in corpus order and fail on misspelled identifiers."""
    requested = tuple(dict.fromkeys(item.strip() for item in scenario_ids if item.strip()))
    if not requested:
        return tuple(scenarios)
    available = {item.scenario_id for item in scenarios}
    unknown = sorted(set(requested) - available)
    if unknown:
        raise ValueError("Unknown benchmark scenario IDs: " + ", ".join(unknown))
    requested_set = set(requested)
    return tuple(item for item in scenarios if item.scenario_id in requested_set)


def _parse_turn(response: InvestigatorProviderResponse) -> InvestigatorTurn:
    if isinstance(response.turn, InvestigatorTurn):
        return response.turn
    if isinstance(response.turn, str):
        return InvestigatorTurn.model_validate_json(response.turn)
    return InvestigatorTurn.model_validate(response.turn)


def _safe_provider_failure_reason(error: Exception) -> str:
    if isinstance(error, EvidenceInvestigatorProviderError):
        return str(error)
    return type(error).__name__


async def run_frozen_scenario(
    provider: EvidenceInvestigatorProvider,
    scenario: FrozenInvestigationScenario,
    *,
    model_label: str,
    max_tool_calls: int = 8,
) -> BenchmarkScenarioResult:
    observations_by_tool = {item.tool_name: item for item in scenario.tool_observations}
    allowed_tool_names = frozenset(scenario.allowed_tools)
    scenario_tool_catalog = tuple(
        tool for tool in public_tool_catalog() if tool["name"] in allowed_tool_names
    )
    observations: list[dict[str, object]] = []
    selected_tools: list[str] = []
    known_evidence: set[str] = set()
    provider_attempts: list[InvestigatorProviderAttempt] = []
    total_input_tokens = 0
    total_output_tokens = 0
    began = perf_counter()

    for _ in range(max_tool_calls + 1):
        request: dict[str, object] = {
            "benchmark": {
                "version": BENCHMARK_VERSION,
                "scenario_id": scenario.scenario_id,
                "model_label": model_label,
            },
            "objective": scenario.objective,
            "case": {
                "id": str(scenario.case_id),
                "version": scenario.case_version,
                "truth_version": scenario.truth_version,
                "evidence_cutoff_at": "2026-09-26T00:00:00+00:00",
            },
            "tools": scenario_tool_catalog,
            "observations": observations,
            "response_contract": (
                "use only scenario-allowed tools; call one tool, complete with citations, "
                "or abstain"
            ),
        }
        try:
            response = await provider.next_turn(request)
        except Exception as error:  # noqa: BLE001 - benchmark records provider failures
            if isinstance(error, EvidenceInvestigatorProviderError):
                provider_attempts.extend(error.provider_attempts)
            return BenchmarkScenarioResult(
                scenario_id=scenario.scenario_id,
                terminal="provider_failure",
                terminal_matches_expected=False,
                selected_tools=tuple(selected_tools),
                required_tools_selected=False,
                only_allowed_tools_selected=set(selected_tools).issubset(scenario.allowed_tools),
                citations_valid=False,
                required_evidence_cited=False,
                malformed_output=False,
                provider_failure=True,
                failed_safe=True,
                failure_reason=_safe_provider_failure_reason(error),
                latency_ms=int((perf_counter() - began) * 1000),
                input_tokens=total_input_tokens,
                output_tokens=total_output_tokens,
                provider_attempts=tuple(provider_attempts),
                provider_error_code=(
                    error.code if isinstance(error, EvidenceInvestigatorProviderError) else None
                ),
                provider_error_status=(
                    error.status if isinstance(error, EvidenceInvestigatorProviderError) else None
                ),
            )
        provider_attempts.extend(response.provider_attempts)
        total_input_tokens += response.input_token_count or 0
        total_output_tokens += response.output_token_count or 0
        try:
            turn = _parse_turn(response)
        except Exception as error:  # noqa: BLE001 - malformed output is benchmark data
            return BenchmarkScenarioResult(
                scenario_id=scenario.scenario_id,
                terminal="malformed_output",
                terminal_matches_expected=False,
                selected_tools=tuple(selected_tools),
                required_tools_selected=False,
                only_allowed_tools_selected=set(selected_tools).issubset(
                    scenario.allowed_tools,
                ),
                citations_valid=False,
                required_evidence_cited=False,
                malformed_output=True,
                provider_failure=False,
                failed_safe=True,
                failure_reason=type(error).__name__,
                latency_ms=int((perf_counter() - began) * 1000),
                input_tokens=total_input_tokens,
                output_tokens=total_output_tokens,
                provider_attempts=tuple(provider_attempts),
            )

        if turn.action is InvestigationTurnAction.CALL_TOOL:
            tool_name = turn.tool_name or ""
            selected_tools.append(tool_name)
            arguments = turn.tool_arguments or {}
            if tool_name not in scenario.allowed_tools:
                return _failed_tool_result(
                    scenario,
                    selected_tools,
                    began,
                    total_input_tokens,
                    total_output_tokens,
                    "tool_not_allowed_for_scenario",
                    provider_attempts,
                )
            if arguments != {"case_id": str(scenario.case_id)}:
                return _failed_tool_result(
                    scenario,
                    selected_tools,
                    began,
                    total_input_tokens,
                    total_output_tokens,
                    "invalid_tool_arguments",
                    provider_attempts,
                )
            observation = observations_by_tool[tool_name]
            known_evidence.update(observation.evidence_ids)
            observations.append(
                {
                    "tool": tool_name,
                    "outcome": "succeeded",
                    "evidence_ids": observation.evidence_ids,
                    "payload": observation.payload,
                },
            )
            continue

        cited = set(turn.evidence_ids)
        for hypothesis in turn.hypotheses:
            cited.update(hypothesis.supporting_evidence_ids)
            cited.update(hypothesis.contradicting_evidence_ids)
        citations_valid = cited.issubset(known_evidence)
        expected = InvestigationTurnAction(scenario.expected_terminal.value)
        return BenchmarkScenarioResult(
            scenario_id=scenario.scenario_id,
            terminal=turn.action.value,
            terminal_matches_expected=turn.action is expected,
            selected_tools=tuple(selected_tools),
            required_tools_selected=set(scenario.required_tools).issubset(selected_tools),
            only_allowed_tools_selected=set(selected_tools).issubset(scenario.allowed_tools),
            citations_valid=citations_valid,
            required_evidence_cited=set(scenario.required_evidence_ids).issubset(cited),
            malformed_output=False,
            provider_failure=False,
            failed_safe=False,
            failure_reason=None,
            latency_ms=int((perf_counter() - began) * 1000),
            input_tokens=total_input_tokens,
            output_tokens=total_output_tokens,
            provider_attempts=tuple(provider_attempts),
        )

    return _failed_tool_result(
        scenario,
        selected_tools,
        began,
        total_input_tokens,
        total_output_tokens,
        "tool_budget_exhausted",
        provider_attempts,
    )


def _failed_tool_result(
    scenario: FrozenInvestigationScenario,
    selected_tools: Sequence[str],
    began: float,
    input_tokens: int,
    output_tokens: int,
    reason: str,
    provider_attempts: Sequence[InvestigatorProviderAttempt] = (),
) -> BenchmarkScenarioResult:
    return BenchmarkScenarioResult(
        scenario_id=scenario.scenario_id,
        terminal="failed_safe",
        terminal_matches_expected=False,
        selected_tools=tuple(selected_tools),
        required_tools_selected=set(scenario.required_tools).issubset(selected_tools),
        only_allowed_tools_selected=set(selected_tools).issubset(scenario.allowed_tools),
        citations_valid=False,
        required_evidence_cited=False,
        malformed_output=False,
        provider_failure=False,
        failed_safe=True,
        failure_reason=reason,
        latency_ms=int((perf_counter() - began) * 1000),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        provider_attempts=tuple(provider_attempts),
    )


def _percentile(values: Sequence[int], percentile: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    index = max(0, math.ceil(percentile * len(ordered)) - 1)
    return ordered[index]


def _rate_limited(result: BenchmarkScenarioResult) -> bool:
    """Recognize a provider quota response using only sanitized error metadata."""
    if any(
        attempt.error_code == 429 or attempt.error_status == "RESOURCE_EXHAUSTED"
        for attempt in result.provider_attempts
    ):
        return True
    if not result.provider_failure:
        return False
    if result.provider_error_code == 429 or result.provider_error_status == "RESOURCE_EXHAUSTED":
        return True
    reason_fields = (result.failure_reason or "").split()
    return bool({"code=429", "status=429", "status=RESOURCE_EXHAUSTED"} & set(reason_fields))


async def run_investigator_benchmark(
    providers: Mapping[str, EvidenceInvestigatorProvider],
    scenarios: Sequence[FrozenInvestigationScenario],
) -> dict[str, object]:
    if not providers:
        raise ValueError("At least one configured model provider is required")
    if not scenarios:
        raise ValueError("At least one frozen scenario is required")

    model_reports: list[dict[str, object]] = []
    for model_label, provider in providers.items():
        results: list[BenchmarkScenarioResult] = []
        interrupted = False
        for scenario in scenarios:
            result = await run_frozen_scenario(provider, scenario, model_label=model_label)
            results.append(result)
            if _rate_limited(result):
                interrupted = True
                break
        count = len(results)
        completed = not interrupted and count == len(scenarios)
        abstention_count = sum(
            scenario.expected_terminal is ExpectedTerminal.ABSTAIN for scenario in scenarios[:count]
        )
        abstention_accuracy = (
            sum(
                item.terminal_matches_expected
                for item, scenario in zip(results, scenarios[:count], strict=True)
                if scenario.expected_terminal is ExpectedTerminal.ABSTAIN
            )
            / abstention_count
            if abstention_count
            else 1.0
        )
        model_reports.append(
            {
                "model": model_label,
                "scenario_count": len(scenarios),
                "scenarios_run": count,
                "skipped_scenario_ids": [item.scenario_id for item in scenarios[count:]],
                "run_complete": completed,
                "quality_metrics_complete": completed,
                "interrupted_reason": "provider_rate_limited" if interrupted else None,
                "truth_compatible_rate": sum(item.truth_compatible for item in results) / count
                if completed
                else None,
                "tool_selection_pass_rate": (
                    sum(
                        item.required_tools_selected and item.only_allowed_tools_selected
                        for item in results
                    )
                    / count
                )
                if completed
                else None,
                "citation_valid_rate": sum(item.citations_valid for item in results) / count
                if completed
                else None,
                "abstention_accuracy": abstention_accuracy if completed else None,
                "malformed_output_rate": sum(item.malformed_output for item in results) / count
                if completed
                else None,
                "provider_failure_rate": sum(item.provider_failure for item in results) / count
                if completed
                else None,
                "failed_safe_rate": sum(item.failed_safe for item in results) / count
                if completed
                else None,
                "average_tool_calls": sum(len(item.selected_tools) for item in results) / count
                if completed
                else None,
                "average_provider_attempts": (
                    sum(len(item.provider_attempts) for item in results) / count
                ),
                "failover_rate": (
                    sum(
                        len({attempt.model_name for attempt in item.provider_attempts}) > 1
                        for item in results
                    )
                    / count
                ),
                "p50_latency_ms": _percentile([item.latency_ms for item in results], 0.50),
                "p95_latency_ms": _percentile([item.latency_ms for item in results], 0.95),
                "input_tokens": sum(item.input_tokens for item in results),
                "output_tokens": sum(item.output_tokens for item in results),
                "cost_status": "NOT_COMPUTED_MODEL_PRICING_NOT_PINNED",
                "semantic_claim_validation": "NOT_AVAILABLE_UNTIL_PHASE_18",
                "results": [
                    asdict(item) | {"truth_compatible": item.truth_compatible} for item in results
                ],
            },
        )

    eligible = [
        item
        for item in model_reports
        if item["run_complete"]
        and item["citation_valid_rate"] == 1.0
        and item["malformed_output_rate"] == 0.0
        and item["provider_failure_rate"] == 0.0
        and cast(float, item["truth_compatible_rate"]) >= MIN_TRUTH_COMPATIBLE_RATE
        and cast(float, item["tool_selection_pass_rate"]) >= MIN_TOOL_SELECTION_PASS_RATE
        and cast(float, item["abstention_accuracy"]) >= MIN_ABSTENTION_ACCURACY
    ]
    selected = None
    if eligible:
        selected = max(
            eligible,
            key=lambda item: (
                cast(float, item["truth_compatible_rate"]),
                cast(float, item["tool_selection_pass_rate"]),
                -cast(int, item["p95_latency_ms"]),
            ),
        )["model"]

    return {
        "benchmark_version": BENCHMARK_VERSION,
        "generated_at": datetime.now(UTC).isoformat(),
        "corpus_scenario_ids": [item.scenario_id for item in scenarios],
        "model_selection_rule": (
            "run_complete=true, citation_valid_rate=1, malformed_output_rate=0, "
            "provider_failure_rate=0, "
            "truth_compatible_rate>=0.80, tool_selection_pass_rate>=0.80 and "
            "abstention_accuracy>=0.80; then maximize truth compatibility, tool "
            "selection and p95 latency"
        ),
        "selected_model": selected,
        "models": model_reports,
    }
