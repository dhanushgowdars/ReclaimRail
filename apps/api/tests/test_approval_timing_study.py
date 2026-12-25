import json

from studies.approval_timing.study import RESULTS, study


def test_the_saved_study_still_follows_from_the_saved_logs() -> None:
    found = study()

    assert found == json.loads(RESULTS.read_text(encoding="utf-8"))
    assert found["approvals"] == 434
    assert found["result"]["customer had left"] == 360
    assert sum(found["why_the_customer_had_left"].values()) == 360
    assert sum(sum(group.values()) for group in found["result_by_reason"].values()) == 434
