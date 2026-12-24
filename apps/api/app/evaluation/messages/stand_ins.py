"""Stand-ins for a model. They test the way through the system and nothing else.

They answer with what the written rules found, in the form a model must use. So a correct
pipeline gives all three approaches the same understanding, and any difference is a defect of
the pipeline. They never see an expected label.
"""

import json
from collections.abc import Mapping
from typing import Final

from app.domain.customer_messages.baseline import read_by_rules
from app.domain.customer_messages.claims import (
    OWN_WORD_KINDS,
    ClaimVerdict,
    ReadingOutcome,
    amount_words,
)
from app.domain.customer_messages.model_output import parse_answer
from app.domain.investigation import (
    InvestigationTurnAction,
    InvestigatorProviderResponse,
    InvestigatorTurn,
)
from app.evaluation.messages.runner import Approach, Source
from app.integrations.structured_output import StructuredAnswer
from app.services.customer_message_readers import SingleCallReader, StepByStepReader

PROVIDER: Final = "stand_in"
MODEL: Final = "rules-as-model"


def answer_like_rules(text: str) -> dict[str, object]:
    reading = read_by_rules(text)
    nothing = reading.outcome is ReadingOutcome.ABSTAINED
    return {
        "understood": "nothing" if nothing else "all" if reading.complete else "part",
        "languages": list(reading.languages),
        "claims": [
            {
                "kind": claim.kind.value,
                "certainty": claim.certainty.value,
                "quote": claim.quote,
                "amount_text": amount_words(text, claim.amount_minor),
                "payment_id": claim.payment_reference or "",
                "assessment": (
                    ClaimVerdict.OWN_WORD
                    if claim.kind in OWN_WORD_KINDS
                    else ClaimVerdict.CANNOT_TELL
                ).value,
                "evidence_ids": [],
            }
            for claim in reading.claims
        ],
    }


class StandInTransport:
    provider_name = PROVIDER
    model_name = MODEL

    async def ask(
        self, *, instruction: str, prompt: str, schema: Mapping[str, object]
    ) -> StructuredAnswer:
        answer = json.dumps(answer_like_rules(json.loads(prompt)["customer_message"]))
        # Not real token counts: they only show that counting works.
        return StructuredAnswer(answer, MODEL, len(instruction + prompt) // 4, len(answer) // 4)


class StandInInvestigator:
    """Looks up the payment truth once, then answers."""

    provider_name = PROVIDER

    async def next_turn(self, request: dict[str, object]) -> InvestigatorProviderResponse:
        size = len(json.dumps(request, default=str)) // 4
        turn: object
        if not request["observations"]:
            case = request["case"]
            assert isinstance(case, dict)
            turn = InvestigatorTurn(
                action=InvestigationTurnAction.CALL_TOOL,
                tool_name="get_truth_snapshot",
                tool_arguments={"case_id": case["id"]},
            )
        else:
            turn = parse_answer(answer_like_rules(str(request["customer_message"])))
        return InvestigatorProviderResponse(
            turn=turn,
            model_name=MODEL,
            input_token_count=size,
            output_token_count=1,
            provider=PROVIDER,
        )


def stand_in_approaches() -> tuple[Approach, Approach]:
    return (
        Approach(
            name="single_call",
            source=Source.STAND_IN,
            reader=SingleCallReader(StandInTransport()),
        ),
        Approach(
            name="step_by_step",
            source=Source.STAND_IN,
            reader=StepByStepReader(StandInInvestigator, provider_name=PROVIDER, model_name=MODEL),
        ),
    )
