# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy==2.3.5", "scipy==1.16.3"]
# ///
"""How often do two ranges for the average of 20 sets hold the true average?

    uv run scripts/interval_coverage.py

This judges the two methods, not ReclaimRail. Only known development results are read, and
only to get two realistic shapes. The other shapes are textbook ones. Every method sees the
same samples. Where the true average is 0, coverage does not depend on who is ahead.
"""

import json
from pathlib import Path

import numpy as np
from scipy import stats

SETS, TRIALS, DRAWS, SEED = 20, 20_000, 2_000, 20261223
RESULTS = (
    Path(__file__).parents[1]
    / "apps/api/app/simulation/results/classification/results.json"
)
OURS = "B. Caution: 24 h, then a person"
RIVALS = ("Simple rules, 180 min", "Basic agent", "Do nothing")
rng = np.random.default_rng(SEED)
known = json.loads(RESULTS.read_text())["secondary"]["ours_minus_theirs"][OURS]
gaps = {name: np.array([*known[name]["by_set_minor"].values()]) / 100 for name in RIVALS}


def smooth(values):
    """Draws around the ten known values, blurred by 0.3 of their spread, true average 0."""
    centre, blur = values.mean(), 0.3 * values.std(ddof=1)
    return lambda n: rng.choice(values, (n, SETS)) - centre + rng.normal(0, blur, (n, SETS))


def outlier(n):
    return rng.normal(size=(n, SETS)) * np.where(rng.random((n, SETS)) < 0.05, 5, 1)


def dependent(share):
    """All sets of one evaluation share a part of their luck."""
    return lambda n: np.sqrt(share) * rng.normal(size=(n, 1)) + np.sqrt(1 - share) * rng.normal(
        size=(n, SETS)
    )


SHAPES = {
    "normal": lambda n: rng.normal(size=(n, SETS)),
    "known sets, simple rules, blurred": smooth(gaps[RIVALS[0]]),
    "known sets, basic agent, blurred": smooth(gaps[RIVALS[1]]),
    "moderately skewed (gamma, skew 1)": lambda n: rng.gamma(4, size=(n, SETS)) - 4,
    "strongly skewed (exponential, skew 2)": lambda n: rng.exponential(size=(n, SETS)) - 1,
    "extremely skewed (log-normal, skew 6)": lambda n: rng.lognormal(size=(n, SETS)) - np.exp(0.5),
    "heavy tails (t with 3 degrees)": lambda n: rng.standard_t(3, size=(n, SETS)),
    "5% outliers, five times wider": outlier,
    "dependent sets, correlation 0.05": dependent(0.05),
    "dependent sets, correlation 0.20": dependent(0.20),
}


def coverage(shape):
    held = np.zeros(4)
    for _ in range(TRIALS // 500):
        x = shape(500)
        average, spread = x.mean(1), x.std(1, ddof=1) / SETS**0.5
        weights = rng.multinomial(SETS, np.full(SETS, 1 / SETS), DRAWS) / SETS
        drawn = np.sort(x @ weights.T, axis=1)
        for i, tail in enumerate((0.025, 0.0125)):
            held[i] += (np.abs(average) <= stats.t.ppf(1 - tail, SETS - 1) * spread).sum()
            cut = int(DRAWS * tail)
            held[2 + i] += ((drawn[:, cut] <= 0) & (drawn[:, -cut - 1] >= 0)).sum()
    return held / TRIALS


print(f"{TRIALS} trials of {SETS} sets, {DRAWS} draws, start {SEED}")
print(f"{'true shape':40} t 95%  boot 95%  t 97.5%  boot 97.5%")
for name, shape in SHAPES.items():
    t95, t97, b95, b97 = coverage(shape)
    print(f"{name:40} {t95:.1%}  {b95:.1%}     {t97:.1%}    {b97:.1%}")

narrow = stats.norm.ppf(0.975) * ((SETS - 1) / SETS) ** 0.5
print(f"Theory, normal shape: bootstrap is about +- {narrow:.3f} standard errors, so it holds "
      f"{1 - 2 * stats.t.sf(narrow, SETS - 1):.1%}; t uses {stats.t.ppf(0.975, SETS - 1):.6f}")

print("\nThe ten known development sets, Rs per set, option B minus rival")
for name, x in gaps.items():
    error, free = x.std(ddof=1) / len(x) ** 0.5, len(x) - 1
    drawn = np.sort(rng.choice(x, (100_000, len(x))).mean(1))
    print(f"{name}: average {x.mean():,.0f}, spread {x.std(ddof=1):,.0f}, "
          f"skew {stats.skew(x, bias=False):.2f}, excess tails {stats.kurtosis(x, bias=False):.2f}")
    for level in (0.95, 0.975):
        tail = (1 - level) / 2
        half = stats.t.ppf(1 - tail, free) * error
        low, high = np.quantile(drawn, (tail, 1 - tail))
        print(f"   {level:.1%}: t {x.mean() - half:,.0f} to {x.mean() + half:,.0f}"
              f" | bootstrap {low:,.0f} to {high:,.0f}")
