"""The numbers of the diagnosis follow from the saved answers. No model is asked."""

import json

from studies.ai_headroom import pilot_2_afterwards as afterwards


def test_the_saved_numbers_follow_from_the_raw_answers() -> None:
    built = json.loads(json.dumps(afterwards.build()))
    assert built == json.loads(afterwards.RESULTS.read_text("utf-8"))


def test_what_the_diagnosis_rests_on() -> None:
    saved = json.loads(afterwards.RESULTS.read_text("utf-8"))
    single, tools = (saved["totals"][name] for name in afterwards.APPROACHES)
    # A milder check of the same answers would have credited nothing either.
    assert [single["value"][step] for step in afterwards.LADDER] == [0, 0, 0, 2]
    assert [tools["value"][step] for step in afterwards.LADDER] == [0, 0, 0, 0]
    # Without a lookup two cases were in reach. Three were needed.
    assert tools["connection_in_view_without_a_lookup"] == 2
    assert (tools["lookups_left"], tools["lookups_made"]) == (18, 0)
    assert saved["lookups_of_the_investigator"] == {"pilot-1": 9, "pilot-2": 0}
    for found in (single, tools):
        assert found["undecided_payments_passed_over"] == found["undecided_payments"] == 5
        assert found["of_these_refused_by_the_rules"] == found["asks_for_a_new_payment"]
    assert (single["asks_for_a_new_payment"], tools["asks_for_a_new_payment"]) == (1, 4)
    assert saved["four_comparisons_by_plain_code"] == {
        "right_connections": 4,
        "of": 4,
        "wrong_connections": 0,
    }
