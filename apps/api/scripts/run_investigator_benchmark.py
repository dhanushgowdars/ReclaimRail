"""Run the frozen Phase 17 corpus against one or more real Gemini models."""

import argparse
import asyncio
import json
from pathlib import Path

from app.core.config import get_settings
from app.integrations.gemini.evidence_investigator import (
    GoogleGenAIEvidenceInvestigator,
    ResilientEvidenceInvestigator,
)
from app.services.recovery_investigator_benchmark import (
    load_frozen_corpus,
    run_investigator_benchmark,
    select_frozen_scenarios,
)


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--corpus",
        type=Path,
        default=Path("evaluation/phase17-investigator-corpus.json"),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("../../.runtime/phase17-investigator-benchmark.json"),
    )
    parser.add_argument(
        "--models",
        help="Comma-separated Gemini model names; defaults to GEMINI_MODEL_NAME.",
    )
    parser.add_argument(
        "--scenario-id",
        action="append",
        default=[],
        help="Run one named corpus scenario; repeat to select more than one.",
    )
    return parser.parse_args()


async def _run() -> int:
    args = _arguments()
    settings = get_settings()
    if settings.gemini_api_key is None:
        raise SystemExit("GEMINI_API_KEY is required for the live benchmark")
    api_key = settings.gemini_api_key.get_secret_value().strip()
    if not api_key:
        raise SystemExit("GEMINI_API_KEY is empty")

    models = tuple(
        dict.fromkeys(
            item.strip()
            for item in (args.models or settings.gemini_model_name).split(",")
            if item.strip()
        ),
    )
    if not models:
        raise SystemExit("At least one Gemini model name is required")

    corpus = load_frozen_corpus(args.corpus.read_text(encoding="utf-8-sig"))
    try:
        corpus = select_frozen_scenarios(corpus, args.scenario_id)
    except ValueError as error:
        raise SystemExit(str(error)) from error
    providers = {
        model: ResilientEvidenceInvestigator(
            (
                (
                    model,
                    GoogleGenAIEvidenceInvestigator(
                        api_key=api_key,
                        model_name=model,
                        temperature=0.0,
                        max_output_tokens=settings.gemini_max_output_tokens,
                        request_timeout_seconds=settings.gemini_request_timeout_seconds,
                    ),
                ),
            ),
            max_attempts_per_model=(
                settings.recovery_investigator_transport_max_attempts_per_model
            ),
            retry_base_seconds=settings.recovery_investigator_retry_base_seconds,
            retry_max_seconds=settings.recovery_investigator_retry_max_seconds,
            retry_jitter_ratio=settings.recovery_investigator_retry_jitter_ratio,
            max_route_duration_seconds=settings.recovery_investigator_provider_budget_seconds,
        )
        for model in models
    }
    report = await run_investigator_benchmark(providers, corpus)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"Phase 17 benchmark report: {args.output.resolve()}")
    print(f"Selected model: {report['selected_model'] or 'NONE'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_run()))
