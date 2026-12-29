"""The numbers of the README follow from the saved results, and the arithmetic holds."""

import json
from typing import Any

import pytest

from studies.ai_headroom import build
from studies.ai_headroom.build import RESULTS, best_afterwards, best_for_each_cause, compared


def test_the_saved_answer_is_what_the_saved_results_say() -> None:
    assert build.build() == json.loads(RESULTS.read_text(encoding="utf-8"))


def test_the_readme_names_the_same_numbers() -> None:
    text = RESULTS.with_name("README.md").read_text(encoding="utf-8")
    found = build.build()["strategist"]
    for name, gain, range_ in (
        ("perfect_chooser_against_todays_product", 718, "-266 to 745"),
        ("perfect_chooser_against_simple_rules", 228, "12 to 140"),
        (
            "perfect_chooser_with_only_the_list_of_today_against_todays_product",
            317,
            "33 to 178",
        ),
        ("best_arm_for_each_hidden_cause_against_todays_product", 694, "-287 to 750"),
        ("best_arm_for_each_hidden_cause_against_simple_rules", 204, "5 to 131"),
    ):
        row = found[name]
        limits = row["range_per_set_minor"]
        assert round(row["gain_minor"] / 100) == gain and f"Rs {gain} |" in text
        assert f"{limits['low'] / 100:.0f} to {limits['high'] / 100:.0f}" == range_
        assert range_ in text and row["purchases"] == 120
        # Three sets can never meet a rule that asks for seven of ten.
        assert not row["rule_of_eff_03"]["enough_sets"]


def case(net: int, group: str = "a", sales: int = 0) -> dict[str, Any]:
    return {"net_minor": net, "group": group, "sales": sales}


def test_a_perfect_chooser_takes_the_best_arm_of_each_purchase() -> None:
    cases = {
        "one": [[case(5), case(-3)], [case(0, "b"), case(7, "b")]],
        "two": [[case(4), case(0)], [case(100, "b", 1), case(6, "b")]],
    }
    assert best_afterwards(cases, ("one", "two")) == [
        [case(5), case(0)],
        [case(100, "b", 1), case(7, "b")],
    ]
    # With one arm for each cause: "two" for both, 4 against 2 and 106 against 7.
    assert best_for_each_cause(cases, ("one", "two")) == cases["two"]


def test_the_comparison_counts_sets_sales_and_the_three_largest_gains() -> None:
    ours = [[case(9, sales=1), case(1)], [case(5), case(4)]]
    found = compared(ours, [[case(0), case(0)], [case(0), case(4)]])
    assert (found["gain_minor"], found["gain_per_set_minor"]) == (15, [10, 5])
    assert (found["purchases_with_a_better_arm"], found["of_these_by_a_sale"]) == (3, 1)
    assert found["three_largest_gains_minor"] == [9, 5, 1]
    assert found["without_the_three_largest"]["gain_minor"] == 0


def test_purchases_that_do_not_belong_together_are_refused() -> None:
    with pytest.raises(ValueError, match="zip"):
        compared([[case(1)]], [[case(1), case(2)]])
