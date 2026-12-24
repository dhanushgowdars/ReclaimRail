"""Real models. Locked, except for the one plan whose hash stands below.

A live run needs three things at once: its exact plan approved by a commit that names the
owner's decision, the limits in that plan, and a key in the settings. The key is never part of a
plan, a log or an error. Another message, model or limit gives another hash and is refused.
"""

import hashlib
import time
from collections.abc import Callable
from pathlib import Path
from typing import Final, Literal

import httpx2
from pydantic import BaseModel, ConfigDict, Field

from app.core.config import Settings
from app.domain.customer_messages.claims import MessageReader
from app.evaluation.messages.runner import Approach, Result, Source, StopRunError
from app.evaluation.messages.scoring import Price
from app.integrations.gemini.evidence_investigator import GoogleGenAIEvidenceInvestigator
from app.integrations.groq.evidence_investigator import GroqEvidenceInvestigator
from app.integrations.investigator import EvidenceInvestigatorProvider
from app.integrations.structured_output import (
    GeminiTransport,
    StructuredTransport,
    groq_transport,
)
from app.services.customer_message_readers import (
    MAXIMUM_READER_LOOKUPS,
    READING_TASK,
    SingleCallReader,
    StepByStepReader,
)

# The hash of the one approved plan, set only by the commit that records the owner's approval in
# DECISIONS.md, and set back to None when that run is over.
# DEC-106: ten messages, at most 80 requests.
APPROVED_PLAN: Final[str | None] = (
    "2e284ad8112ad5996b6838d0f0b20b71fbd2af6b7ff0e4156b9e2dffd74e1b14"
)
RETRIES: Final = 1
# Every turn may be repeated once. Step by step: one turn for each lookup, and the last one.
MOST_CALLS: Final = {
    "single_call": 1 + RETRIES,
    "step_by_step": (MAXIMUM_READER_LOOKUPS + 1) * (1 + RETRIES),
}
OUTAGES: Final = frozenset(
    {"provider_quota_exhausted", "provider_transient_provider", "provider_timeout"}
)


class LivePlan(BaseModel):
    """What the owner approves: which models, why, and how much at most."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    decision: str = Field(pattern=r"^DEC-\d{3}$")
    reason: str = Field(min_length=20)
    dataset: Literal["development-v1"]
    # Chosen before any result is known, in the order they are played.
    example_ids: tuple[str, ...] = Field(min_length=1)
    provider: Literal["groq", "gemini"]
    model: str = Field(min_length=1, max_length=48)
    approaches: tuple[Literal["single_call", "step_by_step"], ...] = Field(min_length=1)
    # Every request counts, also checks of the connection, repeats and failures.
    max_calls: int = Field(ge=1, le=5000)
    max_tokens: int = Field(ge=1)
    max_output_tokens: int = Field(ge=256, le=8192)
    reasoning_effort: Literal["low", "medium", "high"] | None
    seconds_between_messages: float = Field(ge=0, le=120)
    stop_after_outages_in_a_row: int = Field(ge=1, le=10)
    price: Price
    log: Path

    def fingerprint(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()


class LiveCallsLockedError(PermissionError):
    pass


class LiveLimits:
    """Stops a run before a message that could break the plan, never in the middle of one."""

    def __init__(self, plan: LivePlan, *, sleep: Callable[[float], None] = time.sleep) -> None:
        self._plan, self._sleep = plan, sleep
        self._largest = max(MOST_CALLS[name] for name in plan.approaches)
        self.calls = 0
        self._outages = 0
        self._started = False

    def resume(self, results: list[Result]) -> None:
        """Calls of an earlier part of the same run count too."""
        self.calls = sum(item.calls for item in results)

    def before_each(self) -> None:
        if self._outages >= self._plan.stop_after_outages_in_a_row:
            raise StopRunError("The provider is not available")
        if self.calls + self._largest > self._plan.max_calls:
            raise StopRunError("The next message could go over the approved number of calls")
        if self._started:
            self._sleep(self._plan.seconds_between_messages)
        self._started = True

    def after_each(self, result: Result) -> None:
        self.calls += result.calls
        self._outages = self._outages + 1 if result.failure in OUTAGES else 0


def check_approval(plan: LivePlan) -> None:
    if APPROVED_PLAN is None or plan.fingerprint() != APPROVED_PLAN:
        raise LiveCallsLockedError("The owner has not approved this plan")


def live_approaches(
    plan: LivePlan, settings: Settings, *, transport: httpx2.AsyncBaseTransport | None = None
) -> tuple[Approach, ...]:
    check_approval(plan)
    return build_approaches(plan, settings, transport=transport)


def build_approaches(
    plan: LivePlan, settings: Settings, *, transport: httpx2.AsyncBaseTransport | None = None
) -> tuple[Approach, ...]:
    """Both AI approaches with the same model, instructions and retries. Building calls nobody."""
    secret = settings.groq_api_key if plan.provider == "groq" else settings.gemini_api_key
    key = secret.get_secret_value().strip() if secret is not None else ""
    if not key:
        raise ValueError(f"No key for {plan.provider} in the settings")
    model = plan.model
    single: StructuredTransport
    if plan.provider == "groq":
        single = groq_transport(
            api_key=key,
            model_name=model,
            max_output_tokens=plan.max_output_tokens,
            reasoning_effort=plan.reasoning_effort,
            transport=transport,
        )
    else:
        single = GeminiTransport(
            api_key=key, model_name=model, max_output_tokens=plan.max_output_tokens
        )

    def investigator() -> EvidenceInvestigatorProvider:
        if plan.provider == "groq":
            return GroqEvidenceInvestigator(
                api_key=key,
                model_name=model,
                max_output_tokens=plan.max_output_tokens,
                request_timeout_seconds=20.0,
                reasoning_effort=plan.reasoning_effort,
                transport=transport,
                task=READING_TASK,
            )
        return GoogleGenAIEvidenceInvestigator(
            api_key=key,
            model_name=model,
            max_output_tokens=plan.max_output_tokens,
            request_timeout_seconds=20.0,
            # The reader repeats a call itself, so that every call is counted.
            max_retries_per_model=0,
            task=READING_TASK,
        )

    def reader(name: str) -> MessageReader:
        if name == "single_call":
            return SingleCallReader(single, retries=RETRIES)
        return StepByStepReader(
            investigator, provider_name=plan.provider, model_name=model, retries=RETRIES
        )

    return tuple(
        Approach(name=name, source=Source.LIVE_MODEL, reader=reader(name))
        for name in dict.fromkeys(plan.approaches)
    )
