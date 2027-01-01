"""What the strategist would be told, and what of its answer reaches the adjudicator (AR-03).

The answers here were written by hand. No model is asked.
"""

import json
from dataclasses import replace
from hashlib import sha256

import pytest

from app.domain.strategy.strategist import Evidence, Packet, Ruling, adjudicate
from app.integrations.sequence_diagnosis_task import INSTRUCTION as EXPLAINING
from app.integrations.sequence_diagnosis_task import PROMPT_VERSION
from app.integrations.strategist_task import (
    INSTRUCTION,
    STRATEGIST_PROMPT_VERSION,
    AskingStrategist,
    NotSentError,
    answer_schema,
    build_prompt,
    may_leave,
    with_our_ids,
)
from tests.test_sequence_diagnosis_task import StandIn

LINK, NOBODY = "payment_link/none/first_allowed", "no_contact"
PACKET = Packet(
    "wrong_details",
    "1000_to_9999",
    (LINK, NOBODY),
    (
        Evidence("pay_Private1/report-1", "cause", "wrong_details"),
        Evidence("message:7f3a", "customer_claim", "payment_not_made"),
        Evidence("message:7f3a", "customer_claim", "money_not_debited"),
    ),
)
ANSWER = {
    "option": NOBODY,
    "reasons": ["contact_unlikely_to_help"],
    "evidence_ids": ["evidence-2"],
}


def test_changed_instructions_need_a_new_version_and_so_a_gate_of_their_own() -> None:
    """A gate names the version, and the version names no text. So they are tied here: whoever
    changes what is sent raises the version and then this line."""

    def print_of(*texts: str) -> str:
        return sha256("\n".join(texts).encode()).hexdigest()[:16]

    asked = print_of(INSTRUCTION, build_prompt(PACKET), json.dumps(answer_schema(PACKET)))
    assert (STRATEGIST_PROMPT_VERSION, asked) == ("strategist-v2", "49968ea92a0b8e8e")
    assert (PROMPT_VERSION, print_of(EXPLAINING)) == ("sequence-diagnosis-v1", "ae125e4630941dc8")


def test_the_request_holds_only_the_packet_with_labels_of_ours() -> None:
    prompt = build_prompt(PACKET)
    assert prompt == build_prompt(PACKET)
    for ours in ("pay_Private1", "7f3a", "report"):
        assert ours not in prompt + json.dumps(answer_schema(PACKET))
    said = json.loads(prompt)
    assert set(said) == {"version", "cause", "amount_band", "options", "evidence"}
    # Two values of one record share its label.
    assert [item["id"] for item in said["evidence"]] == ["evidence-1", "evidence-2", "evidence-2"]


@pytest.mark.parametrize(
    "changed",
    [
        {"cause": "The customer Asha says"},
        {"amount_band": "Rs 4,999"},
        {"amount_band": "9876543210"},
        {"options": (LINK,)},
        {"options": (LINK, "call +91 98765 43210")},
        {"evidence": ()},
        {"evidence": PACKET.evidence * 7},
        {"evidence": (Evidence("a", "customer_claim", "please call me"),)},
        {"evidence": (Evidence("a", "Note", "wrong_details"),)},
        {"evidence": (Evidence("a", "cause", "pay_Private1"),)},
    ],
    ids=str,
)
@pytest.mark.asyncio
async def test_anything_but_short_code_words_is_never_sent(changed: dict[str, object]) -> None:
    packet, transport = replace(PACKET, **changed), StandIn()  # type: ignore[arg-type]
    assert may_leave(PACKET) and not may_leave(packet)
    with pytest.raises(NotSentError):
        await AskingStrategist(transport).propose(packet)
    assert transport.prompts == []


def ruled(answer: object, *, enough: bool = True) -> tuple[Ruling, tuple[int, ...]]:
    text = with_our_ids(answer if isinstance(answer, str) else json.dumps(answer), PACKET)
    found = adjudicate(
        text, PACKET, by_table_ppm=(900_000, 100_000), enough=(True, enough), floor_ppm=50_000
    )
    return found.ruling, found.probabilities_ppm


@pytest.mark.parametrize(
    ("answer", "ruling"),
    [
        (ANSWER, Ruling.ACCEPTED),
        (ANSWER | {"option": "payment_link/none/next_window"}, Ruling.NOT_ON_LIST),
        (ANSWER | {"evidence_ids": ["evidence-3"]}, Ruling.UNKNOWN_EVIDENCE),
        # The ID of a record of ours was never shown, so nobody can have read it.
        (ANSWER | {"evidence_ids": ["message:7f3a"]}, Ruling.UNKNOWN_EVIDENCE),
        (ANSWER | {"evidence_ids": [["evidence-1"]]}, Ruling.UNKNOWN_EVIDENCE),
        (ANSWER | {"evidence_ids": []}, Ruling.BAD_FORM),
        (ANSWER | {"evidence_ids": "evidence-1"}, Ruling.BAD_FORM),
        (ANSWER | {"reasons": ["I feel so"]}, Ruling.BAD_FORM),
        (ANSWER | {"approve": True}, Ruling.BAD_FORM),
        ([ANSWER], Ruling.BAD_FORM),
        ("no JSON", Ruling.BAD_FORM),
        ("[" * 100_000, Ruling.BAD_FORM),
    ],
    ids=lambda value: str(value)[:60],
)
def test_the_existing_adjudicator_judges_what_came_back(answer: object, ruling: Ruling) -> None:
    found, chances = ruled(answer)
    assert found is ruling
    if ruling is not Ruling.ACCEPTED:
        assert chances == (900_000, 100_000), "the table stays"


def test_an_option_that_nobody_tried_often_enough_does_not_count() -> None:
    assert ruled(ANSWER, enough=False) == (Ruling.TOO_FEW_OUTCOMES, (900_000, 100_000))


@pytest.mark.asyncio
async def test_a_good_answer_comes_back_with_the_id_of_our_record() -> None:
    transport = StandIn(ANSWER)
    text = await AskingStrategist(transport).propose(PACKET)
    assert json.loads(text) == ANSWER | {"evidence_ids": ["message:7f3a"]}
    assert len(transport.prompts) == 1
