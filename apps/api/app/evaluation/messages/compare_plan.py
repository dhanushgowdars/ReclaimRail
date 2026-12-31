"""What a comparison of candidates may ask, whether it may run, and what it would need.

Nothing here can reach a provider: this file knows no connection.
"""

import hashlib
import json
import math
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.customer_messages.claims import ReadingRequest
from app.domain.customer_messages.model_output import ANSWER_SCHEMA, INSTRUCTION, prompt_for
from app.domain.customer_messages.privacy import NotSafeToSendError, prepare_for_model
from app.evaluation.messages import live
from app.evaluation.messages.dataset import load_development, load_second
from app.evaluation.messages.gate import FREE_REQUESTS_PER_DAY, FREE_TOKENS_PER_MINUTE
from app.evaluation.messages.protected import MINIMUM_CLEAR_STOPS, MINIMUM_MESSAGES
from app.evaluation.messages.runner import read_log
from app.evaluation.messages.scoring import Price
from app.evaluation.messages.situations import CASE_ID, SENT_AT
from app.evaluation.missed_stops.measure import MINIMUM_WITHOUT_STOP

BENCHMARKS: Final = Path(__file__).resolve().parents[3] / "benchmarks"
# ``draft-1.json`` has the older form, without statements of the owner. It cannot be loaded.
DRAFT: Final = BENCHMARKS / "message-comparison" / "draft-2.json"
# The only real answers of this kind so far. They were read without the privacy step.
MEASURED: Final = BENCHMARKS / "message-pilots" / "round-2" / "results.jsonl"
MEASURED_MODEL: Final = "openai/gpt-oss-120b"
MEASURED_THINKING: Final = "medium"
# The least that can answer how many stops are missed (benchmarks/missed-stops/README.md).
INDEPENDENT_MESSAGES: Final = MINIMUM_CLEAR_STOPS + MINIMUM_WITHOUT_STOP

# --- The plan. ----------------------------------------------------------------------------------


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class _Read(_Strict):
    """A number of a provider: where it stands, when it was read, and whether the owner read it."""

    source: str = Field(min_length=1)
    read_on: date
    confirmed_by_owner: bool


class NamedPrice(_Read):
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    input_per_million: float = Field(gt=0, allow_inf_nan=False)
    # Thinking is paid for as output.
    output_per_million: float = Field(gt=0, allow_inf_nan=False)


class NamedLimits(_Read):
    requests_per_minute: int = Field(ge=1)
    requests_per_day: int = Field(ge=1)
    tokens_per_minute: int = Field(ge=1)
    # None: the provider names none.
    tokens_per_day: int | None = Field(ge=1)

    @property
    def too_large_for_free(self) -> bool:
        """The ceiling of the earlier runs, for every provider. A confirmation does not lift it."""
        return (
            self.requests_per_day > FREE_REQUESTS_PER_DAY
            or self.tokens_per_minute > FREE_TOKENS_PER_MINUTE
        )


# What each provider knows. ``minimal`` exists for Gemini only.
THINKING: Final = {
    "groq": ("low", "medium", "high"),
    "gemini": ("minimal", "low", "medium", "high"),
}


TOO_LARGE_FOR_FREE: Final = (
    f"a free plan with at most {FREE_REQUESTS_PER_DAY:,} requests a day and "
    f"{FREE_TOKENS_PER_MINUTE:,} tokens a minute"
)


class Candidate(_Strict):
    provider: Literal["groq", "gemini"]
    model: str = Field(min_length=1, max_length=48)
    # Sent with each request, and part of the reader's version unless the product asks alike.
    thinking: Literal["minimal", "low", "medium", "high"]
    # For the whole run. A request that could go over is not sent.
    max_requests: int = Field(ge=1, le=5_000)
    max_tokens: int = Field(ge=1)
    # In the currency of the price. A paid plan does not run without it.
    spending_limit: float | None = Field(gt=0, allow_inf_nan=False)
    # Which plan the account of the owner has. Never guessed from numbers.
    access: Literal["free", "paid"]
    # None: nobody has written it down yet. Then nothing is claimed, and nothing runs.
    limits: NamedLimits | None
    price: NamedPrice | None

    @model_validator(mode="after")
    def the_provider_knows_the_level(self) -> Self:
        if self.thinking not in THINKING[self.provider]:
            raise ValueError("This provider has no such level of thinking")
        return self

    @property
    def name(self) -> str:
        return f"{self.provider}:{self.model}"

    @property
    def price_for_scores(self) -> Price | None:
        if (one := self.price) is None:
            return None
        return Price(one.currency, one.input_per_million, one.output_per_million)

    def missing(self) -> tuple[str, ...]:
        """What the owner has to write down before this candidate may be asked."""
        found = []
        if self.limits is None or not self.limits.confirmed_by_owner:
            found.append("the limits of the account, confirmed by the owner")
        if self.access == "free" and self.limits is not None and self.limits.too_large_for_free:
            found.append(TOO_LARGE_FOR_FREE)
        if self.access == "paid":
            if self.price is None or not self.price.confirmed_by_owner:
                found.append("the price, confirmed by the owner")
            if self.spending_limit is None:
                found.append("a spending limit")
        elif self.price is not None and not self.price.confirmed_by_owner:
            found.append("the price, confirmed by the owner, or none")
        return tuple(f"{self.name}: {item}" for item in found)


class ComparisonPlan(_Strict):
    """What the owner would approve. Every other plan has another hash."""

    decision: str | None = Field(pattern=r"^DEC-\d{3}$")
    reason: str = Field(min_length=20)
    # Messages of other people, and then exactly the sealed set. ``external`` has labels about
    # stops only, ``protected`` has every label.
    dataset: Literal["development-v1", "development-v2", "external", "protected"]
    seal_sha256: str | None
    # The same for all candidates, or the comparison is not fair.
    # Thinking and answer together.
    max_output_tokens: int = Field(ge=256, le=32_768)
    timeout_seconds: float = Field(ge=1, le=60)
    seconds_between_messages: float = Field(ge=0, le=120)
    candidates: tuple[Candidate, ...] = Field(min_length=1, max_length=4)

    @model_validator(mode="after")
    def the_parts_fit_together(self) -> Self:
        if len({item.name for item in self.candidates}) != len(self.candidates):
            raise ValueError("A candidate is there twice")
        if (self.dataset in {"external", "protected"}) != (self.seal_sha256 is not None):
            raise ValueError("Exactly messages of other people have a seal")
        for one in self.candidates:
            if one.limits is not None and one.limits.tokens_per_minute < (
                careful_input_tokens("") + self.max_output_tokens
            ):
                raise ValueError(f"{one.name}: one request can be larger than its minute allows")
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


def missing_before_a_run(plan: ComparisonPlan) -> list[str]:
    found = [] if plan.decision is not None else ["the number of the owner's decision"]
    found += [item for one in plan.candidates for item in one.missing()]
    if not is_approved(plan):
        found.append("the approval of exactly this plan (APPROVED_PLAN)")
    return found


def check_approval(plan: ComparisonPlan) -> None:
    if not is_approved(plan):
        raise live.LiveCallsLockedError("The owner has not approved this plan")
    # An approval does not replace a price or a limit that nobody has read.
    if missing := missing_before_a_run(plan):
        raise live.LiveCallsLockedError("Still missing: " + "; ".join(missing))


# --- What it would need, before anybody is asked. -----------------------------------------------


def careful_input_tokens(prompt: str) -> int:
    """More than a request needs. Our own English text at three letters a token, and the message at
    one token a byte, because no model cuts it finer. Checked against the saved requests of GPT-OSS
    120B. If a provider ever counts more, the run stops (``compare_limits``)."""
    return (len(INSTRUCTION) + len(json.dumps(ANSWER_SCHEMA))) // 3 + len(prompt.encode())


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


def cost_of(price: NamedPrice | None, given: int, written: int) -> Decimal | None:
    """Exact, because it is compared with a limit."""
    if price is None:
        return None
    dear, dearer = Decimal(str(price.input_per_million)), Decimal(str(price.output_per_million))
    return (given * dear + written * dearer) / 1_000_000


def _cost(price: NamedPrice | None, given: float, written: float) -> float | None:
    exact = cost_of(price, round(given), round(written))
    return None if exact is None else round(float(exact), 4)


def _cost_of_any(price: NamedPrice | None, tokens: int) -> float | None:
    """As if every token were the dearer kind, so nothing that is counted can cost more."""
    both = (_cost(price, tokens, 0), _cost(price, 0, tokens))
    return max(item for item in both if item is not None) if price is not None else None


def _need(plan: ComparisonPlan, one: Candidate, sent: int, input_at_most: int) -> dict[str, Any]:
    output_at_most = sent * plan.max_output_tokens
    expected, tokens = None, 0.0
    if (one.model, one.thinking) == (MEASURED_MODEL, MEASURED_THINKING):
        given, written = (sent * item for item in measured_tokens())
        tokens = given + written
        expected = {
            "input_tokens": round(given),
            "output_tokens": round(written),
            "cost": _cost(one.price, given, written),
        }
    limits = one.limits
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
            max(sent / limits.requests_per_day, tokens / (limits.tokens_per_day or math.inf))
        )
        if limits and expected
        else None,
        "minutes_at_least": math.ceil(
            max(tokens / limits.tokens_per_minute, sent / limits.requests_per_minute)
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
        "may_run": not missing_before_a_run(plan),
        "missing_before_a_run": missing_before_a_run(plan),
        "plan_sha256": plan.fingerprint(),
        "dataset_of_the_plan": plan.dataset,
        "allowed_by_the_plan": {
            one.name: {
                "requests": one.max_requests,
                "tokens": one.max_tokens,
                # Free costs nothing, if it is free. This is the price of a paid plan.
                "cost_at_most": min(
                    item
                    for item in (_cost_of_any(one.price, one.max_tokens), one.spending_limit)
                    if item is not None
                )
                if one.price is not None
                else None,
                "access": one.access,
                "thinking": one.thinking,
                "price": one.price and one.price.model_dump(mode="json"),
                "limits": one.limits and one.limits.model_dump(mode="json"),
            }
            for one in plan.candidates
        },
        # Calculated before anybody was asked. What was used stands in the report.
        "sets": sets,
    }
