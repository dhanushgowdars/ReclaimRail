"""The description beside the answers counts made-up sales and worlds correctly."""

from typing import Any

from studies.commercial_effect import report
from studies.commercial_effect.design import FAST_ORDER, NEW_RULES, SETS


def checkouts(*rows: tuple[int, int]) -> list[dict[str, Any]]:
    return [
        {"purchase": number, "group": f"cause {number}", "sales": sales, "net_minor": money}
        for number, (sales, money) in enumerate(rows)
    ]


def test_sales_that_went_the_other_way_are_counted_by_cause() -> None:
    ours = [checkouts((1, 900), (0, -10), (1, 500))] * len(SETS)
    theirs = [checkouts((0, 0), (1, 700), (1, 500))] * len(SETS)
    found = report.lost_and_won(ours, theirs)
    assert (found["sales_won"], found["sales_lost"]) == (30, 30)
    assert found["won_by_cause"] == {"cause 0": 30} and found["lost_by_cause"] == {"cause 1": 30}
    assert found["our_largest_losses"][0]["net_minor"] == -710
    # 900 - 710 in every set, and three times 900 taken away.
    assert found["money_a_set_without_our_three_largest_gains"] == 190 - 90
    assert report.money_by_cause(ours, theirs) == {"cause 0": 900, "cause 1": -710, "cause 2": 0}


def test_a_world_where_we_are_level_counts_as_not_ahead() -> None:
    def world(ours: int) -> dict[str, list[dict[str, int]]]:
        return {NEW_RULES: [{"net_minor": ours}] * 10, FAST_ORDER: [{"net_minor": 100}] * 10}

    found = report.signs({"a": world(200), "b": world(100), "c": world(40)}, FAST_ORDER)
    assert found == {"worlds": 3, "not_ahead": 2, "where": {"b": 0, "c": -60}}
