"""One shop over half a year: fixed rule, exploring, learned. With the product's own code."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta
from functools import cache
from random import Random
from typing import Any, Final

from app.domain.experiments.assignment import (
    PROPOSED_CONTROL_PPM,
    ControlSettings,
    Group,
    assign,
)
from app.domain.experiments.draws import ONE
from app.domain.experiments.estimate import Finding, amount_band, estimate
from app.domain.experiments.outcomes import AssignedPurchase, PurchaseMoney, finish
from app.domain.strategy.beliefs import Observation
from app.domain.strategy.options import NO_CONTACT, Hint, RecoveryOption
from app.domain.strategy.selection import Choice, choose, exploring
from app.domain.strategy.states import (
    FLOOR_PPM,
    Authorization,
    LearningSettings,
    LearningState,
    effective_state,
)
from app.domain.strategy.table import learn
from app.domain.strategy.value import Costs, value_minor
from app.simulation.commercial.assumptions import DEFAULTS
from app.simulation.commercial.learning.worlds import (
    FIXED,
    KEPT,
    LATER,
    PRICES,
    RETURNED,
    SECRET,
    START,
    World,
    money_of,
)

# The costs of the commercial simulation. Nobody is asked and nobody complains in these worlds.
COSTS: Final = Costs(
    fee_ppm=round(DEFAULTS.payment_fee * ONE), message_minor=DEFAULTS.message_cost_minor
)


@dataclass(frozen=True, slots=True)
class Course:
    days: int = 182
    a_day: int = 60
    # The owner agrees to learned choices on this day. Exploring is agreed from the first day.
    learned_from: int = 63
    # The table is worked out again this often.
    table_every: int = 7
    # The result is judged on the purchases from this day on.
    judged_from: int = 140


def _state(day: int, course: Course, finished: int) -> LearningState:
    now = START + timedelta(days=day)
    state = LearningState.LEARNED if day >= course.learned_from else LearningState.EXPLORING
    settings = LearningSettings("shop", state, Authorization("shop", state, "owner", START))
    return effective_state(settings, finished_outcomes=finished, now=now).state


def play(world: World, seed: str, course: Course = Course()) -> dict[str, Any]:  # noqa: B008
    luck = Random(f"learning/{world.name}/{seed}")
    causes, shares = list(world.causes), [item.share for item in world.causes.values()]
    prices, price_shares = [item[0] for item in PRICES], [item[1] for item in PRICES]
    waiting: list[tuple[AssignedPurchase, Choice | None, str]] = []
    done: list[AssignedPurchase] = []
    rows: list[Observation] = []
    money: dict[str, PurchaseMoney] = {}
    judged: dict[tuple[str, int], list[Choice]] = defaultdict(list)
    chosen: list[tuple[int, str, int, RecoveryOption]] = []

    for day in range(course.days + 9):
        now = START + timedelta(days=day)
        # What is old enough is read. Everything else keeps waiting, also when it is paid.
        still = []
        for item, choice, cause in waiting:
            (seen,) = finish([item], money, read_at=now)
            if seen.outcome is None:
                still.append((item, choice, cause))
                continue
            done.append(seen)
            if choice is not None:
                rows.append(
                    Observation(
                        choice.purchase_id,
                        cause,
                        amount_band(seen.price_minor),
                        choice.by_key(),
                        choice.drawn.key,
                        seen.outcome.success,
                    )
                )
        waiting = still
        if day >= course.days:
            continue
        state = _state(day, course, len(rows))
        if day % course.table_every == 0:
            known = tuple(rows)

            @cache
            def by_table(
                cause: str, price: int, known: tuple[Observation, ...] = known
            ) -> tuple[int, ...]:
                return learn(
                    known,
                    world.options(cause),
                    cause=cause,
                    amount_minor=price,
                    costs=COSTS,
                    floor_ppm=FLOOR_PPM,
                ).probabilities_ppm

        for number in range(course.a_day):
            purchase = f"{seed}-{day}-{number}"
            (cause,) = luck.choices(causes, shares)
            (price,) = luck.choices(prices, price_shares)
            assignment = assign(
                ControlSettings("shop", PROPOSED_CONTROL_PPM),
                purchase_id=purchase,
                secret=SECRET,
                now=now,
            )
            choice = None
            if assignment.group is Group.CONTACTED:
                options = world.options(cause)
                if state is LearningState.LEARNED:
                    ppm = by_table(cause, price)
                elif state is LearningState.EXPLORING:
                    ppm = exploring(len(options), floor_ppm=FLOOR_PPM)
                else:
                    ppm = (ONE, *(0 for _ in options[1:]))
                choice = choose(
                    options,
                    ppm,
                    shop_id="shop",
                    purchase_id=purchase,
                    state=state,
                    secret=SECRET,
                    now=now,
                )
                chosen.append((day, cause, price, choice.drawn))
                if day >= course.judged_from:
                    judged[cause, price].append(choice)
            chance = world.chance(cause, choice.drawn if choice else NO_CONTACT)
            paid = luck.random() < chance
            money[purchase] = money_of(purchase, price, paid, now, luck)
            waiting.append((AssignedPurchase(assignment, price, "INR"), choice, cause))

    return _judge(world, course, judged, chosen, done)


def _judge(
    world: World,
    course: Course,
    judged: dict[tuple[str, int], list[Choice]],
    chosen: list[tuple[int, str, int, RecoveryOption]],
    done: list[AssignedPurchase],
) -> dict[str, Any]:
    """With the true chances, so luck of single customers does not disturb the comparison."""

    def worth(cause: str, price: int, option: RecoveryOption) -> float:
        return value_minor(world.chance(cause, option) * KEPT, option, price, COSTS)

    names = ("learner", "fixed", "fitting_hint", "best_single", "best", "best_with_floor")
    sums = dict.fromkeys(names, 0.0)
    single = dict.fromkeys((FIXED, NO_CONTACT, LATER), 0.0)
    for (cause, price), choices in judged.items():
        options = world.options(cause)
        values = {option: worth(cause, price, option) for option in options}
        top = max(values.values())
        for choice in choices:
            # The stored probabilities say more than the one option that was drawn.
            sums["learner"] += sum(
                values[option] * chance / ONE
                for option, chance in zip(options, choice.probabilities_ppm, strict=True)
            )
        size = len(choices)
        sums["fixed"] += size * values[FIXED]
        sums["best"] += size * top
        # A rule without any learning: the hint that fits the cause, or else the fixed rule.
        hint = next((option for option in options if option.hint is not Hint.NONE), FIXED)
        sums["fitting_hint"] += size * values[hint]
        sums["best_with_floor"] += size * (
            top + sum(item - top for item in values.values()) * FLOOR_PPM / ONE
        )
        for option in single:
            single[option] += size * values[option]
    sums["best_single"] = max(single.values())
    count = sum(map(len, judged.values()))
    found = estimate(done)
    # What the drawn options really changed, in chance to pay, over the whole time.
    truth = (
        sum(
            world.chance(cause, option) - world.chance(cause, NO_CONTACT)
            for _, cause, _, option in chosen
        )
        * (1 - RETURNED)
        / len(chosen)
    )
    assert found.share is not None and found.money_per_purchase_minor is not None
    return {
        "per_purchase_minor": {name: value / count for name, value in sums.items()},
        "true_extra_share": truth,
        "share_range": [found.share.whole.low, found.share.whole.high],
        "covers": found.share.whole.low <= truth <= found.share.whole.high,
        "finding": found.share.finding.value,
        "money_finding": found.money_per_purchase_minor.finding.value,
        "false_finding": truth == 0 and found.share.finding is not Finding.NOT_KNOWN,
    }
