"""The plain words about one message: complete, true to what is stored, and never a confirmation."""

import ast
import inspect
from dataclasses import dataclass, replace
from itertools import product

import pytest

from app.domain.customer_messages import explanation
from app.domain.customer_messages.ai_modes import ReaderOutcome
from app.domain.customer_messages.claims import (
    ClaimKind,
    ReviewReason,
    check_claim,
)
from app.domain.customer_messages.explanation import MessageState, explain
from app.domain.customer_messages.model_output import UnreadReason


@dataclass(frozen=True)
class Claim:
    kind: str = "payment_made"
    certainty: str = "stated"
    quote: str | None = "I paid"
    verdict: str = "not_verifiable"
    reason: str = "no_evidence"
    evidence_ids: tuple[str, ...] = ()


QUIET = MessageState(
    contact_stopped=False,
    payment_check_requested=False,
    needs_person=False,
    review_reasons=(),
    ai_review_reasons=(),
    questions=(),
    ai_outcome=ReaderOutcome.ABSENT,
    assisted=False,
    unread=(),
)


def test_there_are_words_for_everything_that_can_be_stored() -> None:
    assert set(explanation.SAYS) == set(ClaimKind)
    assert set(explanation.WHY) == set(ReviewReason)
    assert set(explanation.UNREAD) == set(UnreadReason)
    assert set(explanation.AI_PART) == set(ReaderOutcome) - {ReaderOutcome.READ}


def test_every_reason_of_the_claim_checker_has_words() -> None:
    """Read from the code itself, so a new reason without words is noticed."""
    found = {
        node.value
        for node in ast.walk(ast.parse(inspect.getsource(check_claim)))
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and "_" in node.value
        and " " not in node.value
    }
    assert found and found <= set(explanation.CHECKED)


@pytest.mark.parametrize("kind", list(ClaimKind))
def test_what_a_customer_says_about_money_is_told_as_their_word(kind: ClaimKind) -> None:
    assert explanation.SAYS[kind].startswith("The customer ")


def test_no_word_for_the_customer_confirms_a_payment_or_promises_money() -> None:
    texts = set()
    for stopped, check, person, kind in product(
        (False, True), (False, True), (False, True), ClaimKind
    ):
        state = replace(
            QUIET, contact_stopped=stopped, payment_check_requested=check, needs_person=person
        )
        texts.add(explain(state, rules=[Claim(kind=kind.value)], model=()).acknowledgement)
    assert len(texts) > 3
    for text in texts:
        assert text and len(text) < 200
        words = text.lower()
        assert not any(word in words for word in ("refund", "received your payment", "http", "₹"))
        assert "confirm" not in words or "does not confirm" in words


def test_a_model_without_an_effect_promises_no_check() -> None:
    state = replace(QUIET, ai_outcome=ReaderOutcome.READ)
    said = explain(state, rules=(), model=[Claim()])
    assert (said.acknowledgement, said.ai) == (explanation.THANKS, explanation.COMPARED)
    checking = replace(state, assisted=True, payment_check_requested=True)
    assert explain(checking, rules=(), model=[Claim()]).acknowledgement == explanation.CHECKING


def test_the_same_claim_of_both_is_one_line_and_the_rules_stay_first() -> None:
    said = explain(QUIET, rules=[Claim()], model=[Claim(quote="paid"), Claim(kind="dispute")])
    assert [(item.seen_by, item.words) for item in said.detected] == [
        ("both", "I paid"),
        ("model", "I paid"),
    ]


def test_only_our_records_confirm() -> None:
    supported = Claim(verdict="supported", reason="a_payment_succeeded", evidence_ids=("e1",))
    (line,) = explain(QUIET, rules=[supported], model=()).detected
    assert (line.confirmed, line.evidence_ids) == (True, ("e1",))
    assert explain(QUIET, rules=[supported], model=()).uncertain == ()
    (line,) = explain(QUIET, rules=[Claim()], model=()).detected
    assert line.confirmed is False


def test_a_possible_stop_comes_before_every_other_step() -> None:
    state = replace(
        QUIET,
        needs_person=True,
        review_reasons=("says_paid", "dispute", "unsure_stop"),
        ai_review_reasons=("unsure_stop",),
    )
    said = explain(state, rules=(), model=())
    assert "decide whether it is a stop" in said.next_step
    assert said.why_a_person[-1].endswith("Only the model saw this.")
    only_seen = explain(replace(QUIET, questions=("is_it_a_stop",)), rules=(), model=())
    assert only_seen.why_a_person == (explanation.ONLY_A_MODEL,)
