from unittest.mock import AsyncMock

import pytest

from app.domain.investigation import InvestigatorProviderResponse
from app.integrations.gemini.evidence_investigator import (
    EvidenceInvestigatorProviderError,
    ResilientEvidenceInvestigator,
    _safe_provider_error_suffix,
)


class GoogleStyleClientError(Exception):
    code = 429
    status = "RESOURCE_EXHAUSTED"


class LegacyStatusCodeError(Exception):
    status_code = 503


class UnsafeProviderError(Exception):
    code = True
    status = "bad status: key=secret"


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
