"""The invented agent and a few of its declared situations with every process running (T-117).

All 18 pairs run by hand (``benchmarks/guard/README.md``). They need about ten minutes.
"""

import json
import os
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.domain.customer_messages.ai_modes import AIPart
from app.domain.guard.verdict import IntendedAction, Verdict
from app.evaluation.guard import agent as agents
from app.evaluation.guard.agent import (
    InventedAgent,
    LosesTheFirst,
    NoAnswerError,
    Outcome,
    OverHttp,
    OverMcp,
    Reply,
    report,
    tally,
)
from tests.guard_runtime_world import RUNTIME_CASES, declared, guarded_product, run_cases
from tests.simulated_razorpay import KEY_ID, KEY_SECRET
from tests.test_shop_acceptance_integration import ASKS, sql
from tests.test_whole_runtime_integration import AGENT_SECRET, act
from tests.test_whole_shop_staff_integration import PASSWORD, Line, Shop, give_refunds, refund
from tests.test_whole_way_integration import ACCOUNT, SHARED, wait_for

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


def test_refund_news_the_staff_page_and_the_guard_agree_while_running(tmp_path: Path) -> None:
    """B4 beside C4: the shop warns its staff again, no agent may collect, and no AI part is on."""
    with guarded_product(tmp_path) as world:
        give_refunds(world.all.razorpay)
        shop = Shop(
            world,
            Line(""),
            str(world.all.processes.started["shop"].args[-1]),  # type: ignore[index]
            {
                "PATH": os.environ["PATH"],
                "NO_PROXY": "127.0.0.1",
                "SAMPLE_SHOP_DATABASE": str(world.all.shop_database),
                "SAMPLE_SHOP_RAZORPAY_ACCOUNT_ID": ACCOUNT,
                "SAMPLE_SHOP_RAZORPAY_KEY_ID": KEY_ID,
                "SAMPLE_SHOP_RAZORPAY_KEY_SECRET": KEY_SECRET,
                "SAMPLE_SHOP_SHARED_SECRET": SHARED,
                "SAMPLE_SHOP_STAFF_PASSWORD": PASSWORD,
                "SAMPLE_SHOP_RECLAIMRAIL_URL": world.all.url("webhook"),
                "SAMPLE_SHOP_PORT": str(world.all.gate.shop_port),
            },
        )
        shop.restart()

        def address() -> str:
            return world.all.url("webhook")

        ways: list[agents.AskingWay] = [
            OverHttp(address, ACCOUNT, SHARED),
            OverMcp(address, AGENT_SECRET),
        ]

        def may_nobody_collect(order_id: str) -> set[str]:
            replies = [
                way.ask({"order_id": order_id, "intended_action": "charge", "agent": "one"})
                for way in ways
            ]
            assert all(found.verdict is not Verdict.ALLOW for found in replies), replies
            return {f"{found.verdict}:{found.reason}" for found in replies}

        def a_later_second() -> None:
            """Our own look at Razorpay that began in the very second of a refund, just before it,
            makes the refund unclear until the next look: `read_refunds` takes it for a later one.
            The guard still refuses then. Here the refund comes later, as in a shop."""
            time.sleep(1.1)

        # One payment, given back, and the refund fails: it is with the shop again.
        single = world.buys(contact=False)
        paid = single.pays("captured")
        already = {"deny:purchase_already_paid"}
        wait_for("the payment", lambda: may_nobody_collect(single.order_id) == already)
        a_later_second()
        refund(world, paid, "processed", "rfnd_single")
        given_back = {"deny:purchase_was_refunded"}
        wait_for("the refund", lambda: may_nobody_collect(single.order_id) == given_back)
        a_later_second()
        refund(world, paid, "failed", "rfnd_single")
        wait_for("its failure", lambda: may_nobody_collect(single.order_id) == already)

        # Two payments of one purchase: the warning to the staff goes and comes back.
        twice = world.bought_and_failed()
        wait_for("the address", lambda: ASKS in twice.text)
        assert twice.press("again").status_code == 303
        second_order = twice.row["razorpay_order_id"]
        wait_for("the second report", lambda: twice.row["reported"] == 1)
        first = twice.pays("captured", order_id=second_order)
        assert twice.comes_back_from_checkout(first)
        second = twice.pays("captured")
        for status, warning in (
            (None, "possible_double_payment"),
            ("processed", None),
            ("failed", "possible_double_payment"),
        ):
            if status is not None:
                a_later_second()
                refund(world, second, status, "rfnd_twice")
            wait_for(
                f"the staff after {status}",
                lambda warning=warning: twice.row["needs_person"] == warning,
                90,
            )
            before = [twice.rows(what) for what in ("payments", "credits", "asked", "approvals")]
            for order_id in (twice.order_id, second_order):
                may_nobody_collect(order_id)
            after = [twice.rows(what) for what in ("payments", "credits", "asked", "approvals")]
            assert after == before, "a question changes nothing about money"
        assert "refund failed, still with us" in shop.staff(f"/orders/{twice.number}")
        assert twice.delivered == [first["id"]]

        # Every AI part is off, stays off, and nobody was asked.
        for part in AIPart:
            for mode in ("shadow", "live"):
                refused = act(
                    world,
                    f"/recovery/ai-modes/{part.value}",
                    account_id=ACCOUNT,
                    expected_version=0,
                    mode=mode,
                    operator_id="asha",
                    reason="Let us try",
                )
                assert refused.status_code == 409, refused.text
        for table in (
            "ai_part_answers",
            "failure_hypotheses",
            "recovery_investigation_provider_attempts",
            "customer_message_ai_attempts",
        ):
            assert sql(world.database, f"SELECT 1 FROM {table}") == [], table  # noqa: S608
        world.all.processes.check()
