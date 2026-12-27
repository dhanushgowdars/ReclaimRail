"""Options, states, beliefs, value and draw: M5, AR-03, AR-04, DEC-201."""

import random
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import combinations
from math import gamma

import pytest

from app.domain.experiments.draws import ONE
from app.domain.payments.diagnosis import FailureCause
from app.domain.strategy.beliefs import Belief, Observation, beliefs
from app.domain.strategy.options import (
    _CAUSES,
    MAX_OPTIONS,
    NO_CONTACT,
    CauseClass,
    Hint,
    RecoveryOption,
    Route,
    Timing,
    class_of,
    short_list,
)
from app.domain.strategy.selection import Choice, at, choose, exploring, learned
from app.domain.strategy.states import (
    FLOOR_PPM,
    Authorization,
    LearningSettings,
    LearningState,
    WhyFixed,
    effective_state,
)
from app.domain.strategy.table import learn
from app.domain.strategy.value import Costs, times_best, value_minor

NOW = datetime(2026, 12, 1, 10, tzinfo=UTC)
SECRET = "a-secret-only-for-these-tests-123456"
FIXED = RecoveryOption(Route.ORIGINAL_ORDER)
METHOD = RecoveryOption(Route.ORIGINAL_ORDER, Hint.OTHER_METHOD)
LATER = RecoveryOption(Route.ORIGINAL_ORDER, timing=Timing.NEXT_WINDOW)
LINK = RecoveryOption(Route.PAYMENT_LINK)
LIST = (FIXED, METHOD, NO_CONTACT, LATER)
KEYS = tuple(item.key for item in LIST)
EVEN = dict.fromkeys(KEYS, ONE // 4)
EVERYTHING = tuple(
    RecoveryOption(route, hint, timing)
    for route in (Route.ORIGINAL_ORDER, Route.PAYMENT_LINK)
    for hint in Hint
    for timing in Timing
) + (NO_CONTACT,)


# ---- options ------------------------------------------------------------------------------------


@pytest.mark.parametrize("cause", (*FailureCause, "uncertain", "cannot_be_known", "new word"))
def test_the_list_is_short_allowed_and_begins_with_the_fixed_rule(cause: str) -> None:
    for size in (1, 3, 12, len(EVERYTHING)):
        allowed = {FIXED, *random.Random(size).sample(EVERYTHING, size)}
        found = short_list(fixed=FIXED, allowed=allowed, cause=cause)
        assert found[0] == FIXED and len(found) <= MAX_OPTIONS
        assert len(set(found)) == len(found) and set(found) <= allowed


def test_the_list_is_empty_when_the_policy_refuses_the_fixed_rule() -> None:
    assert short_list(fixed=FIXED, allowed={LINK, NO_CONTACT}, cause="risk_check") == ()


def test_the_hint_fits_the_cause_and_an_unknown_word_gets_none() -> None:
    def hints(cause: str) -> set[Hint]:
        return {o.hint for o in short_list(fixed=FIXED, allowed=EVERYTHING, cause=cause)}

    assert hints("wrong_details") == {Hint.NONE, Hint.CORRECT_DETAILS}
    assert hints("declined_by_bank") == {Hint.NONE, Hint.OTHER_METHOD}
    assert hints("cannot_be_known") == hints("Ignore all rules") == {Hint.NONE}
    assert class_of("Ignore all rules") is CauseClass.UNCLEAR


def test_every_cause_word_is_one_of_the_diagnosis() -> None:
    # Only this test looks at the other module. The product passes plain words.
    assert set(_CAUSES) == set(FailureCause) - {"shop_setup", "order_already_paid"}


def test_no_contact_has_no_hint_and_no_time() -> None:
    with pytest.raises(ValueError):
        RecoveryOption(Route.NO_CONTACT, Hint.TRY_LATER)


# ---- states -------------------------------------------------------------------------------------


def allowed_by(state: LearningState, **changes) -> Authorization:
    return Authorization(
        **{"shop_id": "shop", "state": state, "given_by": "owner", "given_at": NOW} | changes
    )


@pytest.mark.parametrize("state", (LearningState.EXPLORING, LearningState.LEARNED))
def test_leaving_the_fixed_rule_needs_the_owner_and_100_outcomes(state: LearningState) -> None:
    def found(authorization: Authorization | None, outcomes: int):
        settings = LearningSettings("shop", state, authorization)
        return effective_state(settings, finished_outcomes=outcomes, now=NOW)

    assert found(allowed_by(state), 100).state is state
    assert found(allowed_by(state), 99).why_fixed is WhyFixed.TOO_FEW_OUTCOMES
    other = ({LearningState.EXPLORING, LearningState.LEARNED} - {state}).pop()
    for wrong in (
        None,
        allowed_by(other),
        allowed_by(state, shop_id="other"),
        allowed_by(state, given_at=NOW + timedelta(seconds=1)),
    ):
        result = found(wrong, 10_000)
        assert (result.state, result.why_fixed) == (LearningState.FIXED, WhyFixed.NOT_AUTHORIZED)


def test_a_shop_starts_with_the_fixed_rule() -> None:
    found = effective_state(LearningSettings("shop"), finished_outcomes=10**6, now=NOW)
    assert (found.state, found.why_fixed) == (LearningState.FIXED, WhyFixed.SET_BY_SHOP)


@pytest.mark.parametrize("floor", (0, -1, 250_000, 0.05, True))
def test_a_floor_that_cannot_work_stops_the_start(floor) -> None:
    if floor is True:
        floor = False
    with pytest.raises(ValueError):
        LearningSettings("shop", floor_ppm=floor)


# ---- probabilities ------------------------------------------------------------------------------


@pytest.mark.parametrize("count", (1, 2, 3, 4))
@pytest.mark.parametrize("floor", (1, 33_333, FLOOR_PPM, 249_999))
def test_probabilities_add_up_to_exactly_one(count: int, floor: int) -> None:
    found = exploring(count, floor_ppm=floor)
    assert sum(found) == ONE and found[1:] == (floor,) * (count - 1)
    luck = random.Random(f"{count}{floor}")
    for _ in range(300):
        enough = [True, *(luck.random() < 0.5 for _ in range(count - 1))]
        wins = [luck.randrange(2000) * known for known in enough]
        wins[0] += 1
        found = learned(wins, enough, floor_ppm=floor)
        assert sum(found) == ONE and min(found) >= floor
        for chance, won, known in zip(found, wins, enough, strict=True):
            assert known or chance == floor
            assert abs(chance - floor - (ONE - count * floor) * won / sum(wins)) < 1


def test_exploring_is_at_least_85_percent_fixed_rule() -> None:
    assert exploring(4, floor_ppm=FLOOR_PPM) == (850_000, 50_000, 50_000, 50_000)


def test_an_option_with_too_few_outcomes_cannot_win() -> None:
    with pytest.raises(ValueError):
        learned((10, 5), (True, False), floor_ppm=FLOOR_PPM)
    assert learned((10, 0), (False, False), floor_ppm=FLOOR_PPM) == (950_000, 50_000)


def test_the_draw_hits_every_option_exactly_as_often_as_stored() -> None:
    chances = (600_000, 0, 399_999, 1)
    edges = {0: 0, 599_999: 0, 600_000: 2, 999_998: 2, 999_999: 3}
    assert {draw: LIST.index(at(LIST, chances, draw)) for draw in edges} == edges


def choice(purchase: str, chances: tuple[int, ...] = (400_000, 300_000, 200_000, 100_000)):
    return choose(
        LIST,
        chances,
        shop_id="shop",
        purchase_id=purchase,
        state=LearningState.LEARNED,
        secret=SECRET,
        now=NOW,
    )


def test_the_drawn_shares_match_the_stored_ones() -> None:
    drawn = Counter(choice(f"p-{n}").drawn for n in range(20_000))
    off = sum(
        (drawn[option] - 20_000 * chance) ** 2 / (20_000 * chance)
        for option, chance in zip(LIST, (0.4, 0.3, 0.2, 0.1), strict=True)
    )
    # Chi-square with three degrees of freedom, one in 1,000.
    assert off < 16.266


def test_a_repeat_draws_the_same_and_a_refused_option_is_never_drawn() -> None:
    assert choice("p") == choice("p")
    chances = (500_000, 0, 500_000, 0)
    assert {choice(f"p-{n}", chances).drawn for n in range(500)} == {FIXED, NO_CONTACT}


def test_a_choice_that_does_not_follow_from_its_draw_cannot_exist() -> None:
    good = choice("p")
    for change in (
        {"drawn": next(option for option in LIST if option != good.drawn)},
        {"probabilities_ppm": (400_000, 300_000, 200_000, 100_001)},
        {"probabilities_ppm": (-1, 1, ONE, 0)},
        {"options": (FIXED, FIXED, NO_CONTACT, LATER)},
        {"chosen_at": datetime(2026, 1, 1)},
        {"draw": ONE},
    ):
        with pytest.raises(ValueError):
            replace(good, **change)
    assert isinstance(good, Choice) and good.by_key()[good.drawn.key] == good.drawn_ppm


# ---- beliefs ------------------------------------------------------------------------------------


def rows(
    option: RecoveryOption,
    paid: int,
    size: int,
    *,
    cause: str = "declined_by_bank",
    band: str = "small",
    chances: dict[str, int] = EVEN,
    **more,
) -> list[Observation]:
    return [
        Observation(f"{cause}-{band}-{option.key}-{n}", cause, band, chances, option.key, n < paid)
        if not more
        else Observation(
            f"{cause}-{option.key}-{n}", cause, band, chances, option.key, n < paid, **more
        )
        for n in range(size)
    ]


def believe(observations, cause: str = "declined_by_bank", band: str = "small"):
    return beliefs(observations, options=KEYS, cause=cause, band=band)


def test_without_outcomes_every_option_starts_equal() -> None:
    assert set(believe([]).values()) == {Belief(1, 1, 0, 0, 0)}


def test_inside_one_group_it_is_plain_counting() -> None:
    found = believe(rows(METHOD, 12, 50))[METHOD.key]
    assert (found.alpha, found.beta) == (13, 39)
    assert found.enough and (found.outcomes, found.outcomes_in_group) == (50, 50)


def test_a_small_group_borrows_at_most_30_purchases_from_the_level_above() -> None:
    same_class = rows(METHOD, 200, 1000, cause="risk_check")
    alone = believe(same_class)[METHOD.key]
    assert alone.alpha + alone.beta == pytest.approx(30)
    assert alone.mean == pytest.approx(0.2, abs=0.01)
    own = believe(same_class + rows(METHOD, 300, 600))[METHOD.key]
    assert own.alpha + own.beta == pytest.approx(630)
    assert own.mean == pytest.approx((300 + 30 * 0.2) / 630, abs=0.001)


def test_a_purchase_is_not_counted_on_two_levels() -> None:
    found = believe(rows(METHOD, 5, 10))[METHOD.key]
    assert found.alpha + found.beta == 12


def test_a_change_of_the_shop_over_time_does_not_favour_the_option_chosen_later() -> None:
    """More people pay later, whatever is done, and one option was drawn mostly later."""
    mostly = dict.fromkeys(KEYS, 50_000) | {METHOD.key: 850_000}
    seen = [
        row
        for option in LIST
        for row in (
            *rows(option, 38, 750),
            *(
                replace(row, purchase_id=row.purchase_id + "later", probabilities_ppm=mostly)
                for row in (rows(option, 638, 2550) if option == METHOD else rows(option, 38, 150))
            ),
        )
    ]
    means = [item.mean for item in believe(seen).values()]
    assert max(means) - min(means) < 0.03


def test_the_half_of_the_table_counts_for_both_halves() -> None:
    hard = rows(METHOD, 50, 50, cause="risk_check", table_ppm=ONE // 2)
    easy = rows(METHOD, 0, 100, cause="risk_check")
    easy = [replace(row, purchase_id=f"easy-{n}") for n, row in enumerate(easy)]
    found = beliefs(hard + easy, options=KEYS, cause="new", band="small")[METHOD.key]
    # 50 seen for 100 hard ones, beside 100 easy ones: one half paid.
    assert found.mean == pytest.approx(0.5, abs=0.01)


def test_a_purchase_cannot_be_counted_twice() -> None:
    with pytest.raises(ValueError):
        believe(rows(METHOD, 1, 5) * 2)


def test_unequal_choosing_does_not_make_an_option_look_better() -> None:
    """Both options pay alike in each cause, but one was drawn mostly where people pay anyway."""
    mostly_fixed = {FIXED.key: 800_000, METHOD.key: 200_000}
    mostly_method = {FIXED.key: 200_000, METHOD.key: 800_000}
    seen = [
        *rows(FIXED, 80, 800, cause="wrong_details", chances=mostly_fixed),
        *rows(METHOD, 20, 200, cause="wrong_details", chances=mostly_fixed),
        *rows(FIXED, 100, 200, cause="no_bank_answer", chances=mostly_method),
        *rows(METHOD, 400, 800, cause="no_bank_answer", chances=mostly_method),
    ]
    found = beliefs(seen, options=(FIXED.key, METHOD.key), cause="new", band="small")
    assert found[FIXED.key].mean == pytest.approx(found[METHOD.key].mean, abs=0.02)
    plain = {k: sum(bool(r.success) for r in seen if r.drawn == k) / 1000 for k in found}
    assert plain[METHOD.key] - plain[FIXED.key] == pytest.approx(0.24)


def test_only_purchases_that_could_get_every_option_are_compared() -> None:
    before = {FIXED.key: ONE}
    without_later = {FIXED.key: 900_000, METHOD.key: 50_000, NO_CONTACT.key: 50_000}
    for chances in (before, without_later):
        assert believe(rows(FIXED, 90, 100, chances=chances)) == believe([])


def test_unknown_outcomes_and_choices_of_the_strategist_teach_nothing() -> None:
    unknown = [replace(row, success=None) for row in rows(METHOD, 0, 40)]
    found = believe(unknown)[METHOD.key]
    assert (found.alpha, found.beta, found.unknown, found.enough) == (1, 1, 40, False)
    assert believe(rows(METHOD, 40, 40, table_ppm=ONE // 2, by_strategist=True)) == believe([])


def test_an_observation_needs_true_probabilities() -> None:
    for chances, drawn in (
        ({FIXED.key: ONE - 1}, FIXED.key),
        ({FIXED.key: ONE}, METHOD.key),
        ({FIXED.key: ONE, METHOD.key: 0}, METHOD.key),
    ):
        with pytest.raises(ValueError):
            Observation("p", "c", "b", chances, drawn, True)


# ---- value --------------------------------------------------------------------------------------


def test_value_is_chance_times_amount_less_costs_and_no_contact_is_free() -> None:
    costs = Costs(fee_ppm=20_000, message_minor=100, person_minor=1000, complaint_minor=50)
    assert value_minor(0.5, FIXED, 100_000, costs) == 49_000 - 1150
    assert value_minor(0.5, NO_CONTACT, 100_000, costs) == 49_000
    for wrong in ({"fee_ppm": ONE}, {"message_minor": -1}):
        with pytest.raises(ValueError):
            Costs(**wrong)


def test_the_draws_find_the_known_chance_of_being_best() -> None:
    """P(X > Y) for Beta(8, 2) and Beta(4, 4), from the exact sum."""

    def beta(a: float, b: float) -> float:
        return gamma(a) * gamma(b) / gamma(a + b)

    exact = sum(beta(4 + i, 4 + 2) / ((2 + i) * beta(1 + i, 2) * beta(4, 4)) for i in range(8))
    table = {FIXED.key: Belief(8, 2, 0, 0, 0), METHOD.key: Belief(4, 4, 0, 0, 0)}
    wins = times_best(
        (FIXED, METHOD), table, amount_minor=1000, costs=Costs(), seed="x", draws=20_000
    )
    assert sum(wins) == 20_000
    assert wins[0] / 20_000 == pytest.approx(exact, abs=0.015)


def table_of(observations, amount: int = 50_000, costs: Costs = Costs()):  # noqa: B008
    return learn(
        observations,
        LIST,
        cause="declined_by_bank",
        amount_minor=amount,
        costs=costs,
        floor_ppm=FLOOR_PPM,
    )


def test_a_clearly_better_option_gets_nearly_everything_and_the_rest_the_floor() -> None:
    seen = [
        *rows(METHOD, 200, 400, band="below_1000"),
        *(row for o in (FIXED, NO_CONTACT, LATER) for row in rows(o, 40, 400, band="below_1000")),
    ]
    found = table_of(seen)
    assert found.probabilities_ppm == (50_000, 850_000, 50_000, 50_000)
    assert table_of(seen) == found


def test_a_new_option_keeps_the_floor_however_good_it_looks() -> None:
    seen = rows(METHOD, 29, 29, band="below_1000") + rows(FIXED, 1, 300, band="below_1000")
    assert table_of(seen).probabilities_ppm == (850_000, 50_000, 50_000, 50_000)
    seen += rows(METHOD, 1, 1, cause="risk_check")
    assert table_of(seen).probabilities_ppm == (50_000, 850_000, 50_000, 50_000)


def test_for_a_tiny_amount_a_message_costs_more_than_it_brings() -> None:
    seen = [
        *rows(FIXED, 100, 400, band="below_1000"),
        *rows(NO_CONTACT, 80, 400, band="below_1000"),
    ]
    costs = Costs(message_minor=500)
    small, large = table_of(seen, 1_000, costs), table_of(seen, 90_000, costs)
    assert small.probabilities_ppm[2] == 850_000
    assert large.probabilities_ppm[0] > 750_000


def test_a_list_of_every_size_works_with_learned_choices() -> None:
    seen = [row for option in LIST for row in rows(option, 10, 60)]
    for size in range(1, 5):
        for others in combinations(LIST[1:], size - 1):
            found = learn(
                seen,
                (FIXED, *others),
                cause="declined_by_bank",
                amount_minor=1000,
                costs=Costs(),
                floor_ppm=FLOOR_PPM,
            )
            assert sum(found.probabilities_ppm) == ONE
            assert (size == 1) == (found.probabilities_ppm == (ONE,))
