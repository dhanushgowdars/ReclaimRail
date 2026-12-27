"""EFF-03 and EFF-04, read from the saved smoke run of M2. Nothing is played again."""

import json
from pathlib import Path
from typing import Any, Final

from app.simulation.commercial.scoring import paired_range

SAVED: Final = Path(__file__).resolve().parents[1] / "results"
VALUE: Final = "value_today"
RULES: Final = "rules_order_today"
PRODUCT: Final = "historical_reclaimrail"
SETS_NEEDED: Final = 10


def _sign(number: int) -> str:
    return "more" if number > 0 else "less" if number < 0 else "same"


def answer() -> dict[str, Any]:
    results = json.loads((SAVED / "results.json").read_text(encoding="utf-8"))
    worlds = json.loads((SAVED / "sensitivity.json").read_text(encoding="utf-8"))["worlds"]
    net = {
        name: results["comparisons"][name]["extra_net_per_set_minor"]
        for name in (VALUE, RULES, PRODUCT)
    }
    against = {
        name: [ours - theirs for ours, theirs in zip(net[VALUE], net[name], strict=True)]
        for name in (PRODUCT, RULES)
    }
    signs = [
        _sign(world["extra_net_minor"][VALUE] - world["extra_net_minor"][RULES])
        for world in worlds.values()
    ]
    ranges = {name: paired_range(values) for name, values in against.items()}
    product = ranges[PRODUCT]
    above = product is not None and product["low"] > 0
    sets = len(net[VALUE])
    return {
        "source": "saved smoke run of M2; nothing was played again",
        "sets": sets,
        "value_against_todays_product_minor": against[PRODUCT],
        "value_against_todays_product_range_minor": ranges[PRODUCT],
        "value_against_fixed_rules_minor": against[RULES],
        "value_against_fixed_rules_range_minor": ranges[RULES],
        "changed_worlds": len(signs),
        "changed_worlds_value_against_fixed_rules": {
            sign: signs.count(sign) for sign in ("more", "same", "less")
        },
        "EFF-03": {
            "met": False,
            "whole_range_above_zero": above,
            "why": f"{sets} of {SETS_NEEDED} sets, and the declared run on today's product with "
            "outages does not exist. It needs the owner's approval",
        },
        "EFF-04": {
            "answer": "no",
            "why": "EFF-03 is not met. Halving and doubling every assumed chance was not played "
            "either; the saved worlds use other ends",
        },
    }
