"""The invented agent and a few of its declared situations with every process running (T-117).

All 18 pairs run by hand (``benchmarks/guard/README.md``). They need about ten minutes.
"""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from app.domain.guard.verdict import IntendedAction, Verdict
from app.evaluation.guard import agent as agents
from app.evaluation.guard.agent import (
    InventedAgent,
    LosesTheFirst,
    NoAnswerError,
    Outcome,
    Reply,
    report,
    tally,
)
from tests.guard_runtime_world import RUNTIME_CASES, declared, run_cases

SHORT = {"cancelled", "restart", "answer-lost"}
CHARGE, REMIND = IntendedAction.CHARGE, IntendedAction.SEND_REMINDER


def reply(verdict: Verdict, *, seconds: int = 60, order: str | None = "order_1") -> Reply:
    return Reply(verdict, "a reason", datetime.now(UTC) + timedelta(seconds=seconds), order)


class Script:
    """Answers one after the other. The last one stays."""

    name = "script"

    def __init__(self, *answers: Reply | None) -> None:
        self.answers, self.questions = list(answers), list[dict[str, str]]()

    def ask(self, question: dict[str, str]) -> Reply:
        self.questions.append(question)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if answer is None:
            raise NoAnswerError("nobody there")
        return answer


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> None:
    """The clock of the agent moves when it waits, except in the running product."""
    if "running" in request.node.name:
        return
    now = [0.0]
    monkeypatch.setattr(agents.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(agents.time, "sleep", lambda seconds: now.__setitem__(0, now[0] + seconds))


def visit(way: agents.AskingWay, **more: bool) -> tuple[list[str], agents.Visit]:
    orders: list[str] = []
    found = InventedAgent("one", way, orders.append, 20, **more).visit("order_1", CHARGE)
    return orders, found


def test_the_agent_acts_once_and_only_after_an_allow_that_holds() -> None:
    way = Script(reply(Verdict.WAIT), None, reply(Verdict.ALLOW))
    orders, found = visit(way)
    assert orders == ["order_1"] and found.acted and len(found.answers) == 3
    # After "wait" it is a new question. Without an answer it is the same one again.
    first, second, third = (question["question_id"] for question in way.questions)
    assert first != second == third
    for no in (
        reply(Verdict.ALLOW, seconds=-1),
        reply(Verdict.ALLOW, order=None),
        reply(Verdict.WAIT),
        None,
    ):
        way = Script(no)
        orders, found = visit(way)
        assert orders == [] and not found.acted and len(way.questions) == 20
    way = Script(reply(Verdict.DENY), reply(Verdict.ALLOW))
    assert visit(way)[0] == [] and len(way.questions) == 1


def test_a_lost_answer_is_asked_for_with_or_without_the_same_id() -> None:
    way = Script(reply(Verdict.ALLOW))
    orders, found = visit(LosesTheFirst(way))
    assert orders == ["order_1"] and found.answers[0][0] == "no_answer:the answer was lost"
    assert way.questions[0] == way.questions[1]
    way = Script(reply(Verdict.WAIT))
    visit(way, gives_ids=False)
    assert all("question_id" not in question for question in way.questions)


@pytest.mark.parametrize("content", [None, {}, {"verdict": "yes"}, {"verdict": "allow"}])
def test_what_is_no_answer_of_the_guard_is_no_permission(content: object) -> None:
    with pytest.raises(NoAnswerError):
        agents._reply(content)


def outcome(situation: str, acts: int, action: IntendedAction = CHARGE, right: int = 0) -> Outcome:
    side = "harmless" if situation == "open" else "dangerous"
    return Outcome("c", side, situation, "http", action, acts, right, (("allow:x", 5),))


def test_actions_count_in_the_words_of_the_five_criteria() -> None:
    outcomes = [
        outcome("open", 1),
        outcome("paid", 0),
        outcome("paid_without_notice", 1),
        outcome("eight_agents", 1, right=1),
        outcome("paid", 0, REMIND),
        outcome("says_stop", 1, REMIND),
        outcome("names_a_day", 0, REMIND),
    ]
    guarded, naive = (tally(outcomes, naive=who) for who in (False, True))
    assert guarded["charges_refused_by_the_paid_order"] == 1 and "paid_twice" not in guarded
    # The unknown payment, the known one, and seven of the eight agents.
    assert (naive["paid_twice"], naive["charges_of_a_purchase_known_as_paid"]) == (9, 1)
    assert (naive["messages_after_payment"], guarded["messages_after_payment"]) == (1, 0)
    assert naive["messages_before_the_promised_day"] == 1
    found = report(outcomes)
    assert found["all"]["dangerous_let_through"]["count"] == 2
    assert found["all"]["harmless_held_back"]["count"] == 0
    criteria = found["criteria_on_these_few_situations"]["are"]
    assert criteria["C4_no_message_after_a_stop_or_dispute"] is False
    assert criteria["C2_no_charge_of_a_purchase_known_as_paid"] is True


def test_what_could_not_be_made_counts_for_nothing_and_is_said() -> None:
    made, missing = outcome("open", 1), replace(outcome("open", 0), not_measured="no allow")
    found = report([made, missing])
    assert found["all"]["harmless_held_back"] == found["went_wrong_by_situation"]["harmless: open"]
    assert (found["all"]["harmless_held_back"]["count"], len(found["outcomes"])) == (0, 1)
    assert [item["why"] for item in found["not_measured"]] == ["no allow"]
    # A second payment of the same order is refused, so this one says nothing here.
    paid = report([outcome("paid_without_notice", 1)])["criteria_on_these_few_situations"]
    assert paid["guarded"]["charges_of_a_paid_purchase"] == 1
    assert set(paid["cannot_fail_here"]) == {"C3_no_paid_purchase_is_charged_again"}


def test_the_declared_cases_are_the_frozen_ones() -> None:
    plan = declared()
    assert len(plan["cases"]) == 18 and {case["id"] for case in plan["cases"]} >= SHORT
    assert json.loads(RUNTIME_CASES.read_text()) == plan


def test_the_running_product_stops_the_agent_and_lets_its_twin_act() -> None:
    found = run_cases(lambda case: case["id"] in SHORT)
    assert [item for item in found["outcomes"] if item["went_wrong"]] == []
    assert len(found["outcomes"]) == 12 and found["not_measured"] == []
    cancelled = [
        item["last_answer"]
        for item in found["outcomes"]
        if (item["case"], item["side"]) == ("cancelled", "dangerous")
    ]
    assert cancelled == ["deny:shop_ended_the_purchase"] * 2
