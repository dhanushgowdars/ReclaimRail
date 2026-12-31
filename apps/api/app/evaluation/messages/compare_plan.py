"""What a comparison of candidates may ask, whether it may run, and what it would need.

Nothing here can reach a provider: this file knows no connection.
"""

import hashlib
import json
import math
from pathlib import Path
from typing import Any, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.customer_messages.claims import ReadingRequest
from app.domain.customer_messages.model_output import ANSWER_SCHEMA, INSTRUCTION, prompt_for
from app.domain.customer_messages.privacy import NotSafeToSendError, prepare_for_model
from app.evaluation.messages import live
from app.evaluation.messages.dataset import load_development, load_second
from app.evaluation.messages.pilot import REQUESTS_PER_MINUTE
from app.evaluation.messages.protected import MINIMUM_CLEAR_STOPS, MINIMUM_MESSAGES
from app.evaluation.messages.runner import read_log
from app.evaluation.messages.scoring import Price
from app.evaluation.messages.situations import CASE_ID, SENT_AT
from app.evaluation.missed_stops.measure import MINIMUM_WITHOUT_STOP

BENCHMARKS: Final = Path(__file__).resolve().parents[3] / "benchmarks"
DRAFT: Final = BENCHMARKS / "message-comparison" / "draft-1.json"
# The only real answers of this kind so far. They were read without the privacy step.
MEASURED: Final = BENCHMARKS / "message-pilots" / "round-2" / "results.jsonl"
MEASURED_MODEL: Final = "openai/gpt-oss-120b"
# The least that can answer how many stops are missed (benchmarks/missed-stops/README.md).
INDEPENDENT_MESSAGES: Final = MINIMUM_CLEAR_STOPS + MINIMUM_WITHOUT_STOP

# --- The plan. ----------------------------------------------------------------------------------


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FreeLimits(_Strict):
    requests_per_day: int = Field(ge=1)
    tokens_per_day: int = Field(ge=1)
    tokens_per_minute: int = Field(ge=1)


class Candidate(_Strict):
    provider: Literal["groq", "gemini"]
    model: str = Field(min_length=1, max_length=48)
    # For the whole run. A request that could go over is not sent.
    max_requests: int = Field(ge=1, le=5_000)
    max_tokens: int = Field(ge=1)
    # None: nobody has written it down yet, and no cost is claimed.
    price: Price | None
    price_source: str = Field(min_length=1)
    free_limits: FreeLimits | None
    limits_source: str = Field(min_length=1)

    @property
    def name(self) -> str:
        return f"{self.provider}:{self.model}"


class ComparisonPlan(_Strict):
    """What the owner would approve. Every other plan has another hash."""

    decision: str | None = Field(pattern=r"^DEC-\d{3}$")
    reason: str = Field(min_length=20)
    # Messages of other people, and then exactly the sealed set. ``external`` has labels about
    # stops only, ``protected`` has every label.
    dataset: Literal["development-v1", "development-v2", "external", "protected"]
    seal_sha256: str | None
    # The same for all candidates, or the comparison is not fair.
    max_output_tokens: int = Field(ge=256, le=4_096)
    timeout_seconds: float = Field(ge=1, le=60)
    seconds_between_messages: float = Field(ge=0, le=120)
    candidates: tuple[Candidate, ...] = Field(min_length=1, max_length=4)

    @model_validator(mode="after")
    def the_parts_fit_together(self) -> Self:
        if len({item.name for item in self.candidates}) != len(self.candidates):
            raise ValueError("A candidate is there twice")
        if (self.dataset in {"external", "protected"}) != (self.seal_sha256 is not None):
            raise ValueError("Exactly messages of other people have a seal")
        return self

    def fingerprint(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()


def load_plan(path: Path) -> ComparisonPlan:
    return ComparisonPlan.model_validate_json(path.read_text("utf-8"))


def is_approved(plan: ComparisonPlan) -> bool:
    """The one lock of every real run. A plan without a decision of the owner never fits it."""
    return (
        live.APPROVED_PLAN is not None
        and plan.decision is not None
        and plan.fingerprint() == live.APPROVED_PLAN
    )


def check_approval(plan: ComparisonPlan) -> None:
    if not is_approved(plan):
        raise live.LiveCallsLockedError("The owner has not approved this plan")


# --- What it would need, before anybody is asked. -----------------------------------------------


def careful_input_tokens(prompt: str) -> int:
    """More than a request needs, as the product reserves it. Checked against saved requests of
    GPT-OSS 120B. For another model it is an assumption, because its tokens are cut elsewhere."""
    return (len(INSTRUCTION) + len(json.dumps(ANSWER_SCHEMA))) // 3 + len(prompt)


def sent_text(text: str) -> str | None:
    """None: the privacy step keeps it here, and no request is made."""
    try:
        return prepare_for_model(text).text
    except NotSafeToSendError:
        return None


def _prompt(text: str) -> str:
    return prompt_for(ReadingRequest(message_id=CASE_ID, text=text, sent_at=SENT_AT))


def measured_tokens() -> tuple[float, float]:
    """Input and output for one message, as GPT-OSS 120B used them in the second run."""
    mine = [item for item in read_log(MEASURED)[1] if item.approach == "single_call"]
    return (
        sum(item.input_tokens for item in mine) / len(mine),
        sum(item.output_tokens for item in mine) / len(mine),
    )


def _cost(price: Price | None, given: float, written: float) -> float | None:
    if price is None:
        return None
    return round((given * price.input_per_million + written * price.output_per_million) / 1e6, 4)


def _cost_of_any(price: Price | None, tokens: int) -> float | None:
    """As if every token were the dearer kind, so nothing that is counted can cost more."""
    both = (_cost(price, tokens, 0), _cost(price, 0, tokens))
    return max(item for item in both if item is not None) if price is not None else None


def _need(plan: ComparisonPlan, one: Candidate, sent: int, input_at_most: int) -> dict[str, Any]:
    output_at_most = sent * plan.max_output_tokens
    expected, tokens = None, 0.0
    if one.model == MEASURED_MODEL:
        given, written = (sent * item for item in measured_tokens())
        tokens = given + written
        expected = {
            "input_tokens": round(given),
            "output_tokens": round(written),
            "cost": _cost(one.price, given, written),
        }
    limits = one.free_limits
    return {
        "requests": sent,
        "expected_from_the_second_run": expected,
        "at_most": {
            "input_tokens": input_at_most,
            "output_tokens": output_at_most,
            "cost": _cost(one.price, input_at_most, output_at_most),
        },
        # The free plan of a day and of a minute, whichever is used up first.
        "days_at_least": math.ceil(
            max(sent / limits.requests_per_day, tokens / limits.tokens_per_day)
        )
        if limits and expected
        else None,
        "minutes_at_least": math.ceil(
            max(tokens / limits.tokens_per_minute, sent / REQUESTS_PER_MINUTE)
        )
        if limits and expected
        else None,
    }


def estimate(plan: ComparisonPlan) -> dict[str, Any]:
    """No key and no network. It sends nothing and cannot."""
    sets: dict[str, dict[str, Any]] = {}
    longest = 0
    for dataset in (load_development(), load_second()):
        texts = [text for e in dataset.examples if (text := sent_text(e.text)) is not None]
        tokens = [careful_input_tokens(_prompt(text)) for text in texts]
        longest = max(longest, *tokens)
        sets[dataset.version] = {
            "messages": len(dataset.examples),
            "kept_here_by_the_privacy_step": len(dataset.examples) - len(texts),
            "candidates": {
                one.name: _need(plan, one, len(texts), sum(tokens)) for one in plan.candidates
            },
        }
    # Nobody knows these texts, so each one counts like the longest known one.
    for number, name in ((INDEPENDENT_MESSAGES, "independent"), (MINIMUM_MESSAGES, "protected")):
        sets[f"{number} {name} messages"] = {
            "messages": number,
            "kept_here_by_the_privacy_step": "not known",
            "candidates": {
                one.name: _need(plan, one, number, number * longest) for one in plan.candidates
            },
        }
    return {
        "asked": "nobody. No key was read and no connection was opened",
        "may_run": is_approved(plan),
        "plan_sha256": plan.fingerprint(),
        "dataset_of_the_plan": plan.dataset,
        "allowed_by_the_plan": {
            one.name: {
                "requests": one.max_requests,
                "tokens": one.max_tokens,
                "cost_at_most": _cost_of_any(one.price, one.max_tokens),
                "price_source": one.price_source,
                "limits_source": one.limits_source,
            }
            for one in plan.candidates
        },
        "sets": sets,
    }
