"""The report follows from the saved logs, and its most important numbers stand in it."""

import json
from typing import Any

import pytest

from app.domain.payments.failures import DEFINITE_ERROR_REASONS
from app.simulation.commercial.assumptions import DEFAULTS
from studies.incremental_value import build


@pytest.fixture(scope="module")
def saved() -> dict[str, Any]:
    found: dict[str, Any] = json.loads(build.RESULTS.read_text("utf-8"))
    return found


def test_the_numbers_follow_from_the_saved_logs(saved: dict[str, Any]) -> None:
    assert json.loads(json.dumps(build.build())) == saved


def test_every_checkout_is_counted_once(saved: dict[str, Any]) -> None:
    left = saved["what_the_best_reminder_leaves"]
    assert sum(place["checkouts"] for place in left.values()) == 3_600
    for parts in saved["gap_by_question_to_a_person"].values():
        assert sum(part["checkouts"] for part in parts.values()) == 3_600


def test_the_new_rules_and_the_fast_reminder_chose_the_same(saved: dict[str, Any]) -> None:
    assert saved["choices_in_both"] == 1_604
    assert saved["choices_that_differ"] == 0


def test_the_report_shows_the_range_that_holds_zero(saved: dict[str, Any]) -> None:
    gain = saved["advice_about_the_method"]["expected_gain_a_set"]
    low, high = gain["range_95_percent"]
    assert low < 0 < high
    page = (build.RESULTS.parent / "README.md").read_text("utf-8")
    assert f"Rs +{gain['average']} a set ({low} to +{high:,})" in page


def test_the_number_of_purchases_needed_agrees_with_the_measurement_plan() -> None:
    assert build.purchases_in_each_group(0.08, 0.12) == pytest.approx(880, abs=5)


def test_the_plan_names_the_repeated_failures_as_counted(saved: dict[str, Any]) -> None:
    found = saved["failed_again"]
    counts, reasons = found["counts"], found["by_first_reason"]
    assert counts["customers"] == sum(reasons.values()) == 94
    assert counts["failed once more"] + counts["failed more often"] == 94
    plan = (build.RESULTS.parent / "PLAN.md").read_text("utf-8")
    assert f"**{counts['failed more often']} more often**" in plan
    assert f"for {reasons['cannot_be_known'] + reasons['uncertain']} of the 94" in plan
    reach = counts["first reason names another method, without risk checks"]
    assert f"**{reach} is the most" in plan


def test_the_pages_say_how_few_failures_are_over_at_once(saved: dict[str, Any]) -> None:
    found = saved["over_at_once_by_the_products_rule"]
    folder = build.RESULTS.parent
    page = (folder / "PACKAGES-1-AND-3.md").read_text("utf-8")
    assert f"| all | {found['failed, with permission']:,} | {found['of these clear']} |" in page
    assert found["of these clear (outage)"] == 0
    assert found["hit by the outage, need help"] == saved["outage"]["need help"] == 92
    assert f"could not pay | 94 | **{found['of these clear (came back)']}** |" in page
    assert {"incorrect_pin", "insufficient_funds"} == DEFINITE_ERROR_REASONS


def test_the_checklist_hides_nothing_and_names_each_way_once() -> None:
    page = (build.RESULTS.parent / "PACKAGE-2-TEST-MODE.md").read_text("utf-8")
    sent = json.loads(page.split("```json\n")[1].split("```")[0])
    display = sent["config"]["display"]
    assert set(display) == {"sequence", "preferences"}
    assert sorted(display["sequence"]) == ["card", "netbanking", "upi", "wallet"]


def test_the_specification_of_the_table_says_what_the_logs_say(saved: dict[str, Any]) -> None:
    page = (build.RESULTS.parent / "PACKAGE-5-DECISION-TABLE.md").read_text("utf-8")
    found = saved["within_todays_waits"]
    clear, other = found["customers"]["clear"], found["customers"]["not clear"]
    rows = {
        "customers": "failed, with permission",
        "would not buy without help": "need help",
        "of these, still want it 24 hours later": "still want it 24 hours later",
        "sales won by the reminder after 5 minutes": "won by order_reminders_5",
        "sales won by today's product": "won by todays_rules",
    }
    for words, key in rows.items():
        assert f"| {words} | {clear[key]:,} | {other[key]:,} |" in page.replace("**", "")
    gap = found["todays_rules_minus_order_reminders_5_a_set"]
    assert gap == [-3835, -6244, -1425]
    assert "Rs 3,835 a set behind** the fast reminder (range -6,244 to -1,425)" in page
    assert found["of_the_gap_from_those_who_need_help"] == {"clear": -5, "not clear": -3817}
    assert "**Rs 3,817 of it** comes from the 882" in page
    helped = found["advice_followed_and_worth_a_set"]["todays_rules"]["clear"]
    assert helped == {"customers": 6, "rupees": [372, -162, 907]}
    assert "Rs 372 a set (range -162 to +907), from **6 customers" in page
    minutes = saved["minutes_by_task"]["todays_rules"]["approval"]
    assert f"{minutes:,} minutes" in page and minutes / DEFAULTS.approval_minutes == 735
    assert round(minutes / other["won by todays_rules"]) == 61


def test_when_a_question_to_a_person_pays_for_its_time() -> None:
    page = (build.RESULTS.parent / "PACKAGE-5-DECISION-TABLE.md").read_text("utf-8")
    question = DEFAULTS.approval_minutes * DEFAULTS.person_cost_minor_per_minute
    for rupees in (300, 1_000, 10_000):
        worth = rupees * 100 * (0.2 - DEFAULTS.payment_fee)
        assert f"| Rs {rupees:,} | {question / worth:.1%}"[:-1] in page


def test_the_size_that_the_specification_asks_for(saved: dict[str, Any]) -> None:
    page = (build.RESULTS.parent / "PACKAGE-5-DECISION-TABLE.md").read_text("utf-8")
    gain, low, high = saved["within_todays_waits"]["advice_followed_and_worth_a_set"][
        "todays_rules"
    ]["clear"]["rupees"]
    # 2.045: 95% with 30 sets. 2.8: two-sided 5% and a chance of 80% to see it.
    sets = (2.8 * (high - low) / 2 / 2.045 / gain) ** 2 * 30
    assert f"about **{round(sets)} sets**" in page
