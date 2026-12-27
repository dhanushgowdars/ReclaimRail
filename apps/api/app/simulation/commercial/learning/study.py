"""The declared study of the methods: what is run, how it is judged, and the summary."""

import json
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
from math import sqrt
from pathlib import Path
from statistics import mean
from typing import Any, Final

from app.domain.experiments.assignment import ControlSettings, assign
from app.domain.experiments.draws import ONE
from app.domain.strategy.options import short_list
from app.domain.strategy.selection import choose, exploring, learned
from app.domain.strategy.states import FLOOR_PPM, LearningState
from app.simulation.commercial.learning.intervals import SCENARIOS, looks, repetition, truth
from app.simulation.commercial.learning.learner import Course, play
from app.simulation.commercial.learning.worlds import (
    ALLOWED,
    FIXED,
    NO_EFFECT,
    SECRET,
    START,
    WORLDS,
)

HERE: Final = Path(__file__).resolve().parent
SEED: Final = "m9-m5-declared-1"
REPEATS: Final = 2_000
LOOK_REPEATS: Final = 1_000
LEARNER_REPEATS: Final[Mapping[str, int]] = {
    name: 400 if name == NO_EFFECT.name else 40 for name in WORLDS
}
SMALL_SHOP: Final = Course(a_day=8)
SMALL_REPEATS: Final = 20
FREQUENCY_PURCHASES: Final = 200_000
# Chi-square: a true list is above this in one of 1,000 tries. By options less one.
CHI_LIMITS: Final = {1: 10.828, 2: 13.816, 3: 16.266}
COVERAGE, GAIN, AGAINST_SINGLE, BETTER_RUNS = 0.93, 0.5, 0.95, 0.9
MUST: Final = {
    "coverage_at_least": COVERAGE,
    "share_of_possible_gain_at_least": GAIN,
    "against_best_single_option_at_least": AGAINST_SINGLE,
    "runs_better_than_fixed_rule_at_least": BETTER_RUNS,
    # Of a rate that should be 5%: false findings, and ranges after learning that miss the truth.
    "misses_at_most": "5% and three standard errors of the number of repetitions",
}


def misses_at_most(repetitions: int) -> float:
    return 0.05 + 3 * sqrt(0.05 * 0.95 / repetitions)


_FOUND: Final = {"more_than_left_alone", "less_than_left_alone"}


def code() -> dict[str, str]:
    app = HERE.parents[2]
    files = [
        *HERE.glob("*.py"),
        *(app / "domain/experiments").glob("*.py"),
        *(app / "domain/strategy").glob("*.py"),
    ]
    return {
        path.relative_to(app).as_posix(): sha256(
            path.read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        for path in sorted(files)
    }


def declaration() -> dict[str, Any]:
    return {
        "label": "SIMULATION of methods against a known truth. No real customer, no real money.",
        "seed": SEED,
        "interval_repetitions": REPEATS,
        "look_repetitions": LOOK_REPEATS,
        "learner_repetitions": dict(LEARNER_REPEATS),
        "small_shop_repetitions": SMALL_REPEATS,
        "frequency_purchases": FREQUENCY_PURCHASES,
        "scenarios": {name: item.what for name, item in SCENARIOS.items()},
        "worlds": {name: item.what for name, item in WORLDS.items()},
        "must": MUST,
        "reported_without_a_goal": [
            "the usual resampling",
            "ten looks",
            "the small shop",
            "how often a real rise is seen",
            "a rule that gives the hint that fits the cause",
            "the loss when nothing has an effect: at most the price of the messages",
        ],
        "seen_before": "development runs with other seeds chose the method of the range, and an "
        "independent read of the code led to corrections and to the scenarios `steep`",
        "code_sha256": code(),
    }


# ---- frequencies --------------------------------------------------------------------------------


def _lists() -> dict[str, tuple[int, ...]]:
    known = (True,) * 4
    return {
        "exploring_4": exploring(4, floor_ppm=FLOOR_PPM),
        "exploring_3": exploring(3, floor_ppm=FLOOR_PPM),
        "exploring_1": exploring(1, floor_ppm=FLOOR_PPM),
        "learned_4": learned((117, 1301, 82, 500), known, floor_ppm=FLOOR_PPM),
        "learned_4_two_new": learned(
            (800, 1200, 0, 0), (True, True, False, False), floor_ppm=FLOOR_PPM
        ),
        "learned_2": learned((700, 1300), known[:2], floor_ppm=FLOOR_PPM),
        "learned_uneven_floor": learned((1, 1, 1, 0), known, floor_ppm=33_333),
        "fixed_4": (ONE, 0, 0, 0),
    }


def frequencies(seed: str, purchases: int = FREQUENCY_PURCHASES) -> dict[str, Any]:
    found: dict[str, Any] = {}
    controls, both = 0, 0
    settings = ControlSettings("shop", 100_000)
    everything = short_list(fixed=FIXED, allowed=ALLOWED, cause="wrong_details")
    for name, chances in _lists().items():
        options = everything[: len(chances)]
        counts = dict.fromkeys((option.key for option in options), 0)
        for number in range(purchases):
            choice = choose(
                options,
                chances,
                shop_id="shop",
                purchase_id=f"{seed}-{name}-{number}",
                state=LearningState.LEARNED,
                secret=SECRET,
                now=START,
            )
            counts[choice.drawn.key] += 1
            if name == "exploring_4":
                group = assign(settings, purchase_id=choice.purchase_id, secret=SECRET, now=START)
                alone = group.group.value == "control"
                controls += alone
                both += alone and choice.drawn != FIXED
        found[name] = {"ppm": list(chances), "drawn": list(counts.values())}
    found["control_group"] = {"ppm": [100_000, 900_000], "drawn": [controls, purchases - controls]}
    # The two draws of one purchase must not know each other.
    found["other_option_inside_control"] = {
        "ppm": [150_000, 850_000],
        "drawn": [both, controls - both],
    }
    return found


def chi_square(ppm: Sequence[int], drawn: Sequence[int]) -> tuple[float, int]:
    total = sum(drawn)
    if any(count and not chance for chance, count in zip(ppm, drawn, strict=True)):
        return float("inf"), 1
    terms = [
        (count - total * chance / ONE) ** 2 / (total * chance / ONE)
        for chance, count in zip(ppm, drawn, strict=True)
        if chance
    ]
    return sum(terms), len(terms) - 1


# ---- run ----------------------------------------------------------------------------------------


def _task(task: tuple[str, str, int]) -> Any:
    kind, name, number = task
    seed = f"{SEED}/{name}/{number}"
    if kind == "intervals":
        return repetition(name, seed)
    if kind == "looks":
        return looks(seed)
    if kind == "frequencies":
        return frequencies(seed)
    return play(WORLDS[name], seed, SMALL_SHOP if kind == "small_shop" else Course())


def tasks() -> list[tuple[str, str, int]]:
    return [
        ("frequencies", "all", 0),
        *(("learner", name, n) for name, count in LEARNER_REPEATS.items() for n in range(count)),
        *(("small_shop", name, n) for name in WORLDS for n in range(SMALL_REPEATS)),
        *(("looks", "ten", n) for n in range(LOOK_REPEATS)),
        *(("intervals", name, n) for name in SCENARIOS for n in range(REPEATS)),
    ]


def run(processes: int = 4) -> dict[str, dict[str, list[Any]]]:
    raw: dict[str, dict[str, list[Any]]] = {}
    todo = tasks()
    with ProcessPoolExecutor(max_workers=processes) as pool:
        for (kind, name, _), result in zip(todo, pool.map(_task, todo, chunksize=4), strict=True):
            raw.setdefault(kind, {}).setdefault(name, []).append(result)
    return json.loads(json.dumps(raw))  # type: ignore[no-any-return]


def again(kind: str, name: str, number: int) -> Any:
    """One repetition once more, to compare it with the saved one."""
    return json.loads(json.dumps(_task((kind, name, number))))


# ---- judge --------------------------------------------------------------------------------------


def _share(items: Sequence[Any], test: Callable[[Any], bool]) -> float:
    return round(sum(map(test, items)) / len(items), 4)


def _intervals(raw: Mapping[str, Sequence[Any]]) -> dict[str, Any]:
    found = {}
    for name, items in raw.items():
        true_share, true_money = truth(SCENARIOS[name])
        used = [item for item in items if "share" in item]
        row: dict[str, Any] = {
            "repetitions": len(items),
            "too_few_to_estimate": len(items) - len(used),
            "true_share": round(true_share, 5),
            "true_money_minor": round(true_money),
        }
        for what, true in (("share", true_share), ("money", true_money)):
            row[what] = {
                "covered": _share(used, lambda i, w=what, t=true: i[w][0] <= t <= i[w][1]),  # type: ignore[misc]
                "found_more": _share(used, lambda i, w=what: i[w][2] == "more_than_left_alone"),  # type: ignore[misc]
                "found_less": _share(used, lambda i, w=what: i[w][2] == "less_than_left_alone"),  # type: ignore[misc]
            }
        if used and "resampled" in used[0]:
            row["usual_resampling"] = {
                "covered": _share(
                    used,
                    lambda i, t=true_money: i["resampled"][0] <= t <= i["resampled"][1],  # type: ignore[misc]
                ),
                "found_more": _share(used, lambda i: i["resampled"][0] > 0),
            }
        found[name] = row
    return found


def _learner(raw: Mapping[str, Sequence[Any]]) -> dict[str, Any]:
    found = {}
    for name, items in raw.items():
        worth = {
            key: mean(item["per_purchase_minor"][key] for item in items)
            for key in items[0]["per_purchase_minor"]
        }
        possible = worth["best_with_floor"] - worth["fixed"]
        found[name] = {
            "repetitions": len(items),
            "per_purchase_minor": {key: round(value) for key, value in worth.items()},
            # Without an effect there is next to nothing to gain, so this share means nothing.
            "share_of_possible_gain": None
            if name == NO_EFFECT.name
            else round((worth["learner"] - worth["fixed"]) / possible, 3),
            "against_best_single_option": round(worth["learner"] / worth["best_single"], 4),
            "better_than_fixed_rule": _share(
                items,
                lambda i: i["per_purchase_minor"]["learner"] > i["per_purchase_minor"]["fixed"],
            ),
            "covered": _share(items, lambda i: i["covers"]),
            "found": _share(items, lambda i: i["finding"] in _FOUND),
            "money_found": _share(items, lambda i: i["money_finding"] in _FOUND),
        }
    return found


def summary(raw: Mapping[str, Mapping[str, Sequence[Any]]]) -> dict[str, Any]:
    drawn = raw["frequencies"]["all"][0]
    chi = {name: chi_square(item["ppm"], item["drawn"]) for name, item in drawn.items()}
    ranges, learner = _intervals(raw["intervals"]), _learner(raw["learner"])
    ten = raw["looks"]["ten"]
    checks: dict[str, bool] = {}
    for name, (value, freedom) in chi.items():
        checks[f"frequencies: {name}"] = not freedom or value <= CHI_LIMITS[freedom]
    for name, row in ranges.items():
        for what in ("share", "money"):
            checks[f"coverage of {what}: {name}"] = row[what]["covered"] >= COVERAGE
            if SCENARIOS[name].no_effect:
                checks[f"false findings of {what}: {name}"] = row[what]["found_more"] + row[what][
                    "found_less"
                ] <= misses_at_most(row["repetitions"] - row["too_few_to_estimate"])
    for name, row in learner.items():
        limit = misses_at_most(row["repetitions"])
        checks[f"coverage after learning: {name}"] = 1 - row["covered"] <= limit
        if name == NO_EFFECT.name:
            checks[f"false findings of money after learning: {name}"] = row["money_found"] <= limit
            continue
        checks[f"possible gain: {name}"] = row["share_of_possible_gain"] >= GAIN
        checks[f"best single option: {name}"] = row["against_best_single_option"] >= AGAINST_SINGLE
        checks[f"better than the fixed rule: {name}"] = row["better_than_fixed_rule"] >= BETTER_RUNS
    return {
        "checks": checks,
        "passed": all(checks.values()),
        "frequencies": {
            name: {**drawn[name], "chi_square": round(value, 3), "freedom": freedom}
            for name, (value, freedom) in chi.items()
        },
        "intervals": ranges,
        "ten_looks_without_effect": {
            "repetitions": len(ten),
            "ever_found_each_95": _share(ten, lambda i: i["each_95"]),
            "ever_found_each_99_5": _share(ten, lambda i: i["each_99_5"]),
        },
        "learner": learner,
        "small_shop": _learner(raw["small_shop"]),
    }
