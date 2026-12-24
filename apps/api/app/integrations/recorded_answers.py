"""Answers that a real model once gave to our invented messages, played again without a network.

This is how the shadow path runs today. It works only for the exact texts of the second run
(``benchmarks/message-pilots/round-2``). Any other text, so any real one, gets a refusal and is
read by the rules alone. A replay shows that the path works. It says nothing new about a model.
"""

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from app.integrations.investigator import (
    EvidenceInvestigatorFailureKind,
    EvidenceInvestigatorProviderError,
)
from app.integrations.structured_output import StructuredAnswer

RECORDED_PROVIDER: Final = "recorded"
RECORDING: Final = (
    Path(__file__).parents[2] / "benchmarks" / "message-pilots" / "round-2" / "responses.jsonl"
)


class RecordedTransport:
    """A ``StructuredTransport``. The provider is called "recorded", never the original one."""

    provider_name = RECORDED_PROVIDER

    def __init__(self, recording: Path = RECORDING) -> None:
        asked: dict[int, str] = {}
        self._answers: dict[str, StructuredAnswer] = {}
        for line in recording.read_text("utf-8").splitlines():
            entry = json.loads(line)
            if entry["event"] == "request" and entry["reader"] == "single_call":
                prompt = json.loads(entry["messages"][0]["content"])
                asked[entry["number"]] = prompt["customer_message"]
            elif entry["event"] == "answer" and entry["number"] in asked:
                body = entry["body"]
                (choice,) = body["choices"]
                self._answers[asked[entry["number"]]] = StructuredAnswer(
                    text=choice["message"]["content"],
                    served_model=body["model"],
                    input_tokens=body["usage"]["prompt_tokens"],
                    output_tokens=body["usage"]["completion_tokens"],
                )
        models = {answer.served_model for answer in self._answers.values()}
        if len(models) != 1:
            raise ValueError("A recording holds the answers of exactly one model")
        (self.model_name,) = models

    async def ask(
        self, *, instruction: str, prompt: str, schema: Mapping[str, object]
    ) -> StructuredAnswer:
        answer = self._answers.get(json.loads(prompt)["customer_message"])
        if answer is None:
            raise EvidenceInvestigatorProviderError(
                "There is no recorded answer for this text",
                kind=EvidenceInvestigatorFailureKind.PROVIDER_REJECTED,
                retryable=False,
            )
        return answer
