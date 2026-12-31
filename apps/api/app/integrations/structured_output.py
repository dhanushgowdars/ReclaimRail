"""One request, one JSON answer in an agreed structure, from any provider.

A transport only carries text. It never retries, never picks another model and never judges an
answer. Failures use the same kinds as the investigator, so both AI readers report them alike.
No provider or model is a default here: whoever builds a transport names both.
"""

import asyncio
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Protocol

import httpx
import httpx2
from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types

from app.integrations.gemini.evidence_investigator import (
    _classify_provider_error,
    _thinking_level,
    billed_output_tokens,
)
from app.integrations.groq.evidence_investigator import GROQ_BASE_URL, _error, _seconds
from app.integrations.investigator import (
    EvidenceInvestigatorFailureKind,
    EvidenceInvestigatorProviderError,
    EvidenceInvestigatorProviderReason,
    EvidenceInvestigatorRateLimitCategory,
    EvidenceInvestigatorRateLimitMetadata,
)

MISTRAL_BASE_URL: Final = "https://api.mistral.ai/v1"
# More than any request of ours can use. A larger number is a mistake of the provider.
MOST_TOKENS: Final = 1_000_000


@dataclass(frozen=True, slots=True)
class StructuredAnswer:
    """What a provider says about itself is stored and counted, so it is made harmless here."""

    text: str
    served_model: str
    # None: not told, or no believable number. Then what was reserved stays counted.
    input_tokens: int | None
    output_tokens: int | None
    # How many of ``output_tokens`` the model only thought. None: not told.
    thinking_tokens: int | None = None

    def __post_init__(self) -> None:
        name = "".join(letter for letter in self.served_model if letter.isprintable())[:200]
        object.__setattr__(self, "served_model", name or "unknown")
        for field in ("input_tokens", "output_tokens", "thinking_tokens"):
            number = getattr(self, field)
            if number is not None and not 0 <= number <= MOST_TOKENS:
                object.__setattr__(self, field, None)


class StructuredTransport(Protocol):
    provider_name: str
    model_name: str

    async def ask(
        self, *, instruction: str, prompt: str, schema: Mapping[str, object]
    ) -> StructuredAnswer: ...


def malformed(message: str) -> EvidenceInvestigatorProviderError:
    return EvidenceInvestigatorProviderError(
        message, kind=EvidenceInvestigatorFailureKind.MALFORMED_RESPONSE, retryable=False
    )


def cut_off() -> EvidenceInvestigatorProviderError:
    """The structure may even be right, but claims can be missing."""
    return EvidenceInvestigatorProviderError(
        "The answer was cut off at its limit",
        kind=EvidenceInvestigatorFailureKind.MALFORMED_RESPONSE,
        retryable=False,
        reason_code=EvidenceInvestigatorProviderReason.ANSWER_CUT_OFF,
    )


def _count(usage: object, name: str) -> int | None:
    value = usage.get(name) if isinstance(usage, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


class ChatCompletionsTransport:
    """Providers with an OpenAI-compatible chat API, such as Groq and Mistral."""

    # A name for settings that differ from those of the product (``connection_to``).
    variant: str | None = None

    def __init__(
        self,
        *,
        provider_name: str,
        base_url: str,
        api_key: str,
        model_name: str,
        max_output_tokens: int = 1024,
        timeout_seconds: float = 20.0,
        # The two providers use another name for the same limit.
        output_limit_field: str = "max_completion_tokens",
        # None leaves it to the provider's default.
        reasoning_effort: str | None = None,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        if not api_key.strip() or not model_name.strip():
            raise ValueError("A provider key and a model name are needed")
        self.provider_name, self.model_name = provider_name, model_name.strip()
        self._base_url, self._api_key = base_url, api_key.strip()
        self._settings: dict[str, object] = {output_limit_field: max_output_tokens}
        if reasoning_effort is not None:
            self._settings["reasoning_effort"] = reasoning_effort
        self._timeout, self._transport = timeout_seconds, transport

    async def ask(
        self, *, instruction: str, prompt: str, schema: Mapping[str, object]
    ) -> StructuredAnswer:
        payload = {
            "model": self.model_name,
            "messages": [
                {"role": "system", "content": instruction},
                {"role": "user", "content": prompt},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "answer", "strict": True, "schema": dict(schema)},
            },
            "temperature": 0,
            **self._settings,
        }
        try:
            async with httpx2.AsyncClient(
                base_url=self._base_url,
                headers={"Authorization": f"Bearer {self._api_key}"},
                timeout=httpx2.Timeout(self._timeout),
                transport=self._transport,
            ) as client:
                response = await client.post("/chat/completions", json=payload)
        except httpx2.HTTPError as error:
            raise _error(error) from None
        if response.status_code >= 400:
            raise _error(RuntimeError("http failure"), response.status_code, response.headers)
        try:
            body = response.json()
            (choice,) = body["choices"]
            text = choice["message"]["content"]
        except (KeyError, TypeError, ValueError):
            raise malformed("The provider answered in an unknown form") from None
        # Even valid JSON can then miss claims.
        if choice.get("finish_reason") == "length":
            raise cut_off()
        if choice.get("finish_reason") != "stop" or not isinstance(text, str) or not text:
            raise malformed("The provider gave no complete answer")
        usage = body.get("usage")
        details = usage.get("completion_tokens_details") if isinstance(usage, dict) else None
        return StructuredAnswer(
            text=text,
            served_model=str(body.get("model") or "unknown"),
            input_tokens=_count(usage, "prompt_tokens"),
            output_tokens=_count(usage, "completion_tokens"),
            thinking_tokens=_count(details, "reasoning_tokens"),
        )


def groq_transport(
    *,
    api_key: str,
    model_name: str,
    max_output_tokens: int = 1024,
    timeout_seconds: float = 20.0,
    reasoning_effort: str | None = None,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> ChatCompletionsTransport:
    return ChatCompletionsTransport(
        provider_name="groq",
        base_url=GROQ_BASE_URL,
        api_key=api_key,
        model_name=model_name,
        max_output_tokens=max_output_tokens,
        timeout_seconds=timeout_seconds,
        reasoning_effort=reasoning_effort,
        transport=transport,
    )


def mistral_transport(*, api_key: str, model_name: str) -> ChatCompletionsTransport:
    return ChatCompletionsTransport(
        provider_name="mistral",
        base_url=MISTRAL_BASE_URL,
        api_key=api_key,
        model_name=model_name,
        output_limit_field="max_tokens",
    )


def _asked_to_wait(error: Exception) -> float | None:
    """Google may name the wait in a header or in the body. None: no short wait helps.

    When a limit of the day is used up, the body can still name a few seconds. Then nobody waits.
    """
    body = getattr(error, "details", None)
    inner = body.get("error") if isinstance(body, dict) else None
    listed = inner.get("details") if isinstance(inner, dict) else None
    details = (
        [item for item in listed if isinstance(item, dict)] if isinstance(listed, list) else []
    )
    if "PerDay" in json.dumps([item.get("violations") for item in details]):
        return None
    named = [item["retryDelay"] for item in details if isinstance(item.get("retryDelay"), str)]
    headers = getattr(getattr(error, "response", None), "headers", None) or {}
    return _seconds(named[0] if named else headers.get("retry-after"))


def _gemini_error(error: Exception) -> EvidenceInvestigatorProviderError:
    """The same failure gets the same name as with the other providers.

    Without this a broken line to Gemini was "unknown", which counts as an answer nobody can use,
    and the circuit of the provider never opened. The SDK may bring either HTTP library.
    """
    found = _classify_provider_error(error)
    if found.kind is EvidenceInvestigatorFailureKind.QUOTA_EXHAUSTED:
        found.rate_limit_metadata = EvidenceInvestigatorRateLimitMetadata(
            category=EvidenceInvestigatorRateLimitCategory.UNKNOWN,
            retry_after_seconds=_asked_to_wait(error),
        )
    if found.kind is not EvidenceInvestigatorFailureKind.UNKNOWN_PROVIDER:
        return found
    if isinstance(error, (json.JSONDecodeError, genai_errors.UnknownApiResponseError)):
        return malformed("The provider answered in an unknown form")
    no_connection = isinstance(error, (httpx.RequestError, httpx2.RequestError))
    if no_connection or 500 <= (found.status_code or 0) <= 599:
        return EvidenceInvestigatorProviderError(
            "Gemini is not available",
            kind=EvidenceInvestigatorFailureKind.TRANSIENT_PROVIDER,
            retryable=True,
            status_code=found.status_code,
        )
    return found


class GeminiTransport:
    provider_name = "gemini"
    variant: str | None = None

    def __init__(
        self,
        *,
        api_key: str,
        model_name: str,
        max_output_tokens: int = 1024,
        timeout_seconds: float = 20.0,
        # None leaves it to the provider's default.
        thinking_level: str | None = None,
        client: genai.Client | None = None,
        # For tests and rehearsals: every request goes here and not over the network.
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        if not api_key.strip() or not model_name.strip():
            raise ValueError("A provider key and a model name are needed")
        self.model_name = model_name.strip()
        self._api_key, self._timeout = api_key.strip(), timeout_seconds
        self._max_output_tokens, self._given_client = max_output_tokens, client
        self._transport = transport
        self._thinking = (
            genai_types.ThinkingConfig(thinking_level=_thinking_level(thinking_level))
            if thinking_level is not None
            else None
        )

    def _client(self) -> genai.Client:
        here = httpx2.AsyncClient(transport=self._transport) if self._transport else None
        return self._given_client or genai.Client(
            api_key=self._api_key,
            http_options=genai_types.HttpOptions(
                api_version="v1beta",
                timeout=max(1, int(self._timeout * 1000)),
                retry_options=genai_types.HttpRetryOptions(attempts=1),
                httpx_async_client=here,
            ),
        )

    async def ask(
        self, *, instruction: str, prompt: str, schema: Mapping[str, object]
    ) -> StructuredAnswer:
        client = self._client()
        async_client = client.aio
        try:
            async with asyncio.timeout(self._timeout):
                response = await async_client.models.generate_content(
                    model=self.model_name,
                    contents=prompt,
                    config=genai_types.GenerateContentConfig(
                        system_instruction=instruction,
                        max_output_tokens=self._max_output_tokens,
                        thinking_config=self._thinking,
                        seed=0,
                        automatic_function_calling=genai_types.AutomaticFunctionCallingConfig(
                            disable=True
                        ),
                        response_mime_type="application/json",
                        response_json_schema=dict(schema),
                    ),
                )
        except Exception as error:
            raise _gemini_error(error) from None
        finally:
            await async_client.aclose()
            client.close()
        finished = [item.finish_reason for item in response.candidates or []]
        if finished == [genai_types.FinishReason.MAX_TOKENS]:
            raise cut_off()
        if finished != [genai_types.FinishReason.STOP] or not response.text:
            raise malformed("The provider gave no complete answer")
        usage = response.usage_metadata
        return StructuredAnswer(
            text=response.text,
            served_model=str(response.model_version or "unknown").removeprefix("models/"),
            input_tokens=usage.prompt_token_count if usage else None,
            output_tokens=billed_output_tokens(usage),
            thinking_tokens=usage.thoughts_token_count if usage else None,
        )
