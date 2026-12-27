"""One choice from end to end, the strategist and the adjudicator: AR-03, DEC-201, DEC-204."""

import asyncio
import json
from collections import Counter
from dataclasses import fields, replace
from datetime import UTC, datetime, timedelta

import pytest

from app.domain.experiments.assignment import ControlSettings, Group, assign
from app.domain.experiments.draws import ONE
from app.domain.experiments.outcomes import Outcome, Result
from app.domain.strategy.beliefs import Observation
from app.domain.strategy.options import (
    NO_CONTACT,
    Hint,
    RecoveryOption,
    Route,
    Timing,
)
from app.domain.strategy.states import (
    FLOOR_PPM,
    Authorization,
    LearningSettings,
    LearningState,
    WhyFixed,
)
from app.domain.strategy.strategist import (
    DecidedBy,
    Evidence,
    Packet,
    RecordedStrategist,
    Ruling,
    StrategistMode,
    Why,
)
from app.services import recovery_strategy_service as service
from app.services.recovery_strategy_service import (
    StrategyDecision,
    StrategyRequest,
    StrategySettings,
    decide_strategy,
    observation_of,
)

NOW = datetime(2026, 12, 1, 10, tzinfo=UTC)
SECRET = "a-secret-only-for-these-tests-123456"
FIXED = RecoveryOption(Route.ORIGINAL_ORDER)
METHOD = RecoveryOption(Route.ORIGINAL_ORDER, Hint.OTHER_METHOD)
LATER = RecoveryOption(Route.ORIGINAL_ORDER, timing=Timing.NEXT_WINDOW)
LIST = (FIXED, METHOD, NO_CONTACT, LATER)
SAID = Evidence("statement:1", "customer_named_method", "upi")


def settings(state: LearningState = LearningState.LEARNED, **changes) -> StrategySettings:
    given = Authorization("shop", state, "owner", NOW - timedelta(days=1))
    return StrategySettings(LearningSettings("shop", state, given), **changes)


def request(purchase: str = "p-1", *, control_ppm: int = 0, **changes) -> StrategyRequest:
    assignment = assign(
        ControlSettings("shop", control_ppm), purchase_id=purchase, secret=SECRET, now=NOW
    )
    base = StrategyRequest(assignment, 50_000, "declined_by_bank", True, FIXED, LIST)
    return replace(base, **changes)


# 40% of the customers with the hint pay, 10% of all others.
SEEN = [
    Observation(
        f"{option.key}-{n}",
        "declined_by_bank",
        "below_1000",
        dict.fromkeys((o.key for o in LIST), ONE // 4),
        option.key,
        n < (120 if option == METHOD else 30),
    )
    for option in LIST
    for n in range(300)
]


def decide(
    asked: StrategyRequest | None = None,
    using: StrategySettings | None = None,
    *,
    seen=SEEN,
    outcomes: int = 1200,
    strategist=None,
) -> StrategyDecision:
    return asyncio.run(
        decide_strategy(
            asked or request(),
            using or settings(),
            observations=seen,
            finished_outcomes=outcomes,
            secret=SECRET,
            now=NOW,
            strategist=strategist,
        )
    )


# ---- the order of steps -------------------------------------------------------------------------


def test_a_customer_who_is_left_alone_gets_no_option_in_any_state() -> None:
    for state in LearningState:
        found = [decide(request(f"p-{n}", control_ppm=500_000), settings(state)) for n in range(12)]
        assert {item.group for item in found} == set(Group)
        assert all((item.choice is None) == (item.group is Group.CONTROL) for item in found)


def test_when_the_policy_refuses_the_fixed_rule_nothing_is_proposed() -> None:
    for allowed in ((), (METHOD, NO_CONTACT)):
        assert decide(request(allowed=allowed)).choice is None


@pytest.mark.parametrize("state", LearningState)
def test_each_state_draws_from_its_own_probabilities(state: LearningState) -> None:
    expected = {
        LearningState.FIXED: (ONE, 0, 0, 0),
        LearningState.EXPLORING: (850_000, 50_000, 50_000, 50_000),
        LearningState.LEARNED: (50_000, 850_000, 50_000, 50_000),
    }[state]
    found = decide(using=settings(state)).choice
    assert (found.options, found.probabilities_ppm, found.state) == (LIST, expected, state)


def test_too_few_outcomes_or_no_permission_means_the_fixed_rule() -> None:
    few = decide(outcomes=99)
    assert few.effective.why_fixed is WhyFixed.TOO_FEW_OUTCOMES
    asked = StrategySettings(LearningSettings("shop", LearningState.LEARNED))
    none = decide(using=asked)
    assert none.effective.why_fixed is WhyFixed.NOT_AUTHORIZED
    for item in (few, none):
        assert item.choice.drawn == FIXED and item.choice.probabilities_ppm == (ONE, 0, 0, 0)


def test_a_refused_option_is_never_drawn_even_if_it_was_the_best() -> None:
    allowed = (FIXED, NO_CONTACT)
    found = [decide(request(f"p-{n}", allowed=allowed)) for n in range(40)]
    assert {item.choice.options for item in found} == {allowed}
    assert METHOD.key not in {key for item in found for key in item.as_record()["options"]}


def test_a_broken_table_means_the_fixed_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_: object, **__: object) -> None:
        raise ZeroDivisionError

    monkeypatch.setattr(service, "learn", broken)
    found = decide()
    assert (found.failed, found.choice.drawn_ppm) == ("ZeroDivisionError", ONE)
    assert found.choice.drawn == FIXED and found.choice.state is LearningState.FIXED


def test_the_drawn_shares_of_the_whole_path_match_the_stored_ones() -> None:
    using = settings(LearningState.EXPLORING)
    drawn = Counter(decide(request(f"p-{n}"), using).choice.drawn for n in range(5000))
    off = sum(
        (drawn[option] - 5000 * chance) ** 2 / (5000 * chance)
        for option, chance in zip(LIST, (0.85, 0.05, 0.05, 0.05), strict=True)
    )
    assert off < 16.266


def test_a_shop_never_uses_the_settings_of_another() -> None:
    with pytest.raises(ValueError):
        decide(using=StrategySettings(LearningSettings("other")))


def test_the_record_is_plain_and_complete() -> None:
    record = decide().as_record()
    assert json.loads(json.dumps(record)) == record
    assert sum(record["options"].values()) == ONE and sum(record["wins"]) == 2000
    assert record["options"][record["drawn"]] == record["drawn_ppm"]
    assert record["value_status"] == "NOT_CALIBRATED"
    assert SECRET not in json.dumps(record)


# ---- the strategist -----------------------------------------------------------------------------


class Says:
    """A stand-in, not a model."""

    def __init__(self, answer: object) -> None:
        self.answer, self.packets = answer, []

    async def propose(self, packet: Packet) -> str:
        self.packets.append(packet)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer  # type: ignore[return-value]


def answer(option: str = LATER.key, evidence: tuple[str, ...] = (SAID.evidence_id,), **more) -> str:
    return json.dumps(
        {"option": option, "reasons": ["customer_named_time"], "evidence_ids": evidence} | more
    )


RECORDED = settings(strategist=StrategistMode.RECORDED)


def with_statement(half: DecidedBy, **changes) -> StrategyRequest:
    """The first purchase that the coin gives to this half."""
    for number in range(100):
        asked = request(f"s-{number}", statement=True, evidence=(SAID,), **changes)
        if decide(asked, RECORDED, strategist=Says(None)).half is half:
            return asked
    raise AssertionError("The coin has only one side")


def test_an_accepted_answer_moves_the_probabilities_and_keeps_every_floor() -> None:
    found = decide(with_statement(DecidedBy.STRATEGIST), RECORDED, strategist=Says(answer()))
    assert found.ruling is Ruling.ACCEPTED and found.strategist_option == LATER.key
    assert found.choice.probabilities_ppm == (50_000, 50_000, 50_000, 850_000)
    assert sum(found.choice.probabilities_ppm) == ONE


@pytest.mark.parametrize(
    ("said", "ruling"),
    (
        (None, Ruling.NO_ANSWER),
        (TimeoutError(), Ruling.NO_ANSWER),
        (RuntimeError("broken"), Ruling.NO_ANSWER),
        (17, Ruling.NO_ANSWER),
        ("Use UPI!", Ruling.BAD_FORM),
        (answer(amount_minor=1), Ruling.BAD_FORM),
        (answer(evidence=()), Ruling.BAD_FORM),
        (answer("refund/none/first_allowed"), Ruling.NOT_ON_LIST),
        (answer("payment_link/none/first_allowed"), Ruling.NOT_ON_LIST),
        (answer(evidence=("statement:1", "statement:2")), Ruling.UNKNOWN_EVIDENCE),
    ),
)
def test_any_other_answer_leaves_the_table_alone(said: object, ruling: Ruling) -> None:
    asked = with_statement(DecidedBy.STRATEGIST)
    found = decide(asked, RECORDED, strategist=Says(said))
    table = decide(asked)
    assert found.ruling is ruling and found.half is DecidedBy.STRATEGIST
    assert found.choice == table.choice and found.failed is None


def test_an_answer_that_takes_too_long_is_none() -> None:
    class Slow:
        async def propose(self, packet: Packet) -> str:
            await asyncio.sleep(5)
            return answer()

    using = replace(RECORDED, strategist_seconds=0.01)
    found = decide(with_statement(DecidedBy.STRATEGIST), using, strategist=Slow())
    assert found.ruling is Ruling.NO_ANSWER


def test_the_strategist_cannot_lift_an_option_with_too_few_outcomes() -> None:
    few = [row for row in SEEN if row.drawn != LATER.key or row.purchase_id.endswith("-1")]
    asked = with_statement(DecidedBy.STRATEGIST)
    found = decide(asked, RECORDED, seen=few, strategist=Says(answer()))
    assert found.ruling is Ruling.TOO_FEW_OUTCOMES
    assert found.choice.by_key()[LATER.key] == FLOOR_PPM


def test_the_other_half_is_decided_by_the_table_and_nobody_is_asked() -> None:
    says = Says(answer())
    asked = with_statement(DecidedBy.TABLE)
    found = decide(asked, RECORDED, strategist=says)
    assert found.ruling is Ruling.TABLE_HALF and not says.packets
    assert found.choice == decide(asked).choice


def test_the_coin_is_fair_and_knows_nothing_of_the_option_drawn() -> None:
    using = settings(LearningState.LEARNED, strategist=StrategistMode.RECORDED)
    found = [
        decide(request(f"c-{n}", statement=True), using, seen=SEEN[::6], strategist=Says(None))
        for n in range(600)
    ]
    halves = Counter(item.half for item in found)
    assert abs(halves[DecidedBy.STRATEGIST] - 300) < 5 * 150**0.5
    drawn = {
        half: sum(i.choice.drawn == METHOD for i in found if i.half is half) / halves[half]
        for half in DecidedBy
    }
    assert abs(drawn[DecidedBy.TABLE] - drawn[DecidedBy.STRATEGIST]) < 0.2


def test_only_hard_cases_go_to_the_strategist() -> None:
    even = [replace(row, success=int(row.purchase_id.split("-")[-1]) < 60) for row in SEEN]

    def why(seen=even, using=RECORDED, **changes) -> Why | None:
        return decide(request(**changes), using, seen=seen, strategist=Says(None)).eligible

    band = replace(RECORDED, large_from_minor=50_000)
    assert why() is None
    assert why(statement=True) is Why.STATEMENT
    assert why(cause_is_certain=False) is Why.UNCERTAIN_AND_CLOSE
    assert why(using=band) is Why.LARGE_AND_CLOSE
    # One option is clearly the best: nothing to ask.
    assert why(SEEN, cause_is_certain=False) is None and why(SEEN, using=band) is None


@pytest.mark.parametrize("state", (LearningState.FIXED, LearningState.EXPLORING))
def test_before_learning_or_switched_off_nobody_is_asked(state: LearningState) -> None:
    says = Says(answer())
    asked = with_statement(DecidedBy.STRATEGIST)
    decide(asked, settings(state, strategist=StrategistMode.RECORDED), strategist=says)
    decide(asked, settings(), strategist=says)
    assert not says.packets
    assert set(StrategistMode) == {"off", "recorded"}


def test_the_strategist_sees_no_amount_no_purchase_and_no_person() -> None:
    says = Says(answer())
    asked = with_statement(DecidedBy.STRATEGIST, amount_minor=50_123)
    decide(asked, RECORDED, strategist=says)
    (packet,) = says.packets
    assert {item.name for item in fields(Packet)} == {"cause", "amount_band", "options", "evidence"}
    for hidden in ("50123", asked.assignment.purchase_id, "shop"):
        assert hidden not in repr(packet)


def test_saved_answers_are_played_and_a_new_packet_has_none() -> None:
    asked = with_statement(DecidedBy.STRATEGIST)
    says = Says(answer())
    decide(asked, RECORDED, strategist=says)
    saved = RecordedStrategist({says.packets[0]: answer()})
    assert decide(asked, RECORDED, strategist=saved).ruling is Ruling.ACCEPTED
    assert decide(asked, RECORDED, strategist=RecordedStrategist({})).ruling is Ruling.NO_ANSWER


def test_a_finished_choice_teaches_with_its_true_probabilities() -> None:
    def taught(decision: StrategyDecision, result: Result = Result.PAID):
        outcome = Outcome(decision.purchase_id, result, 0, 50_000, "INR", NOW)
        return observation_of(
            decision, cause="declined_by_bank", amount_minor=50_000, outcome=outcome
        )

    plain = taught(decide())
    assert plain.success and plain.probabilities_ppm[METHOD.key] == 850_000
    assert (plain.table_ppm, plain.by_strategist) == (ONE, False)
    assert taught(decide(), Result.UNKNOWN).success is None
    assert taught(decide(), Result.RETURNED).success is False
    for half in DecidedBy:
        found = taught(decide(with_statement(half), RECORDED, strategist=Says(answer())))
        assert (found.table_ppm, found.by_strategist) == (ONE // 2, half is DecidedBy.STRATEGIST)
    alone = next(
        item
        for n in range(50)
        if (item := decide(request(f"p-{n}", control_ppm=500_000))).group is Group.CONTROL
    )
    assert taught(alone) is None
