"""Both providers as invented HTTP answers. They test our connections and no model.

The answers have the form that each provider sends over the network, so everything of ours is
used: the request, the reading of the answer, the names of failures, the count of tokens.
"""

import json
from collections.abc import Callable, Mapping
from typing import Any, Final

import httpx2

from app.evaluation.messages.compare_limits import NAMED_IN_ANSWERS
from app.evaluation.messages.compare_plan import Candidate

INVENTED: Final = "invented"


def asked_text(provider: str, request: httpx2.Request) -> str:
    """The words of the customer in a request, wherever this provider wants them."""
    body = json.loads(request.content)
    prompt = (
        body["contents"][0]["parts"][0]["text"]
        if provider == "gemini"
        else body["messages"][-1]["content"]
    )
    return str(json.loads(prompt)["customer_message"])


def says(
    provider: str,
    text: str | None,
    *,
    finished: bool = True,
    tokens: tuple[int, int] = (70, 30),
    limits: Mapping[str, str] | None = None,
) -> httpx2.Response:
    """An answer with status 200. Not ``finished``: the limit of the answer cut it off."""
    given, written = tokens
    body: dict[str, Any]
    if provider == "gemini":
        body = {
            "modelVersion": f"models/{INVENTED}",
            "candidates": [
                {
                    "finishReason": "STOP" if finished else "MAX_TOKENS",
                    "content": {"role": "model", "parts": [] if text is None else [{"text": text}]},
                }
            ],
            # Gemini counts its thinking apart, and it is billed as output.
            "usageMetadata": {
                "promptTokenCount": given,
                "candidatesTokenCount": written - 10,
                "thoughtsTokenCount": 10,
            },
        }
    else:
        body = {
            "model": INVENTED,
            "choices": [
                {
                    "finish_reason": "stop" if finished else "length",
                    "message": {"role": "assistant", "content": text},
                }
            ],
            "usage": {
                "prompt_tokens": given,
                "completion_tokens": written,
                "completion_tokens_details": {"reasoning_tokens": 10},
                "total_tokens": given + written,
            },
        }
    return httpx2.Response(200, json=body, headers=dict(limits or {}))


def invented_limits(candidate: Candidate) -> dict[str, str]:
    """An account with exactly the limits of the plan, as Groq names them in each answer."""
    if candidate.limits is None:
        return {}
    return {
        header: str(getattr(candidate.limits, name)) for header, name in NAMED_IN_ANSWERS.items()
    }


def invented_provider(
    provider: str, answer: Callable[[str], str], *, limits: Mapping[str, str] | None = None
) -> httpx2.MockTransport:
    """``answer`` gets the words of the customer and gives the text of the model."""
    return httpx2.MockTransport(
        lambda request: says(provider, answer(asked_text(provider, request)), limits=limits)
    )
