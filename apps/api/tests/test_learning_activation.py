"""Why no choice of the shadow may decide yet. The list explains; it is no switch (A3)."""

from datetime import UTC, datetime

from app.services.commercial_measurement_service import Measurement
from app.services.learning_activation import learning_blockers


def measured(missing: int = 0, overdue: int = 0, given_up: int = 0) -> Measurement:
    return Measurement(
        account_id="acc",
        as_of=datetime(2026, 12, 27, tzinfo=UTC),
        extra=(),
        shadow={},
        joined_unresolved_in_force={},
        joined_unresolved_shadow={},
        overdue=overdue,
        without_choice=0,
        given_up=given_up,
        payment_missing={"control": 0, "contacted": missing},
        through_us=(),
    )


def test_the_open_decisions_and_missed_goals_always_stand() -> None:
    codes = {item.code: item.who for item in learning_blockers(measured())}
    assert codes == {
        "which_draw_counts_for_joined_purchases": "owner",
        "strategy_gate_not_met": "development",
        "plan_ignores_the_choice": "development",
        "not_allowed_by_the_owner": "owner",
    }


def test_records_that_make_the_groups_unlike_are_added_with_their_number() -> None:
    before = {item.code for item in learning_blockers(measured())}
    added = [
        item
        for item in learning_blockers(measured(missing=3, overdue=2, given_up=1))
        if item.code not in before
    ]
    assert [(item.code, item.says.split()[0]) for item in added[:1]] == [
        ("payments_only_a_link_names", "3")
    ]
    assert {item.code for item in added} == {
        "payments_only_a_link_names",
        "outcomes_overdue",
        "decisions_without_a_draw",
    }
