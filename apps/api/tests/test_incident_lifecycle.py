"""In which steps recovery starts again after an outage."""

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.domain.incidents.lifecycle import EVIDENCE_LABELS, EvidenceKind, LifecyclePolicy
from app.services.outage_resumption import lifecycle_policy_of

END = datetime(2026, 8, 24, 12, tzinfo=UTC)


def test_each_step_is_twice_as_large_up_to_a_limit() -> None:
    policy = LifecyclePolicy(first_step=5, largest_step=30)

    assert [policy.size_of(step) for step in range(6)] == [5, 10, 20, 30, 30, 30]
    steps = [policy.step_of(position) for position in range(95)]
    assert [steps.count(step) for step in range(5)] == [5, 10, 20, 30, 30]
    assert steps == sorted(steps)
    assert policy.release_at(END, 0) == END
    assert policy.release_at(END, 3) == END + timedelta(minutes=30)


@pytest.mark.parametrize(
    "wrong",
    [
        {"good_windows_to_resume": 1},
        {"first_step": 0},
        {"first_step": 11, "largest_step": 10},
        {"step_every": timedelta(0)},
    ],
)
def test_a_policy_that_would_let_everybody_start_at_once_is_refused(wrong: dict) -> None:
    with pytest.raises(ValueError):
        LifecyclePolicy(**wrong)


def test_settings_give_the_provisional_defaults() -> None:
    settings = Settings(_env_file=None)

    assert lifecycle_policy_of(settings) == LifecyclePolicy()
    assert settings.incident_good_windows_to_resume == 2
    assert settings.incident_minimum_failed_purchases == 3


@pytest.mark.parametrize(
    "wrong",
    [
        {"incident_good_windows_to_resume": 1},
        {"incident_minimum_failed_purchases": 1},
        {"outage_resume_first_step_cases": 50, "outage_resume_largest_step_cases": 10},
        {"outage_resume_step_minutes": 0},
    ],
)
def test_settings_cannot_weaken_the_rules(wrong: dict) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **wrong)


def test_only_provider_events_are_labelled_as_measured_from_razorpay() -> None:
    assert set(EVIDENCE_LABELS) == set(EvidenceKind)
    real = [kind for kind, label in EVIDENCE_LABELS.items() if "Razorpay reported" in label]
    assert real == [EvidenceKind.PROVIDER_EVENTS]
    assert EVIDENCE_LABELS[EvidenceKind.DRILL].startswith("DRILL")
    assert EVIDENCE_LABELS[EvidenceKind.SIMULATED_EVENTS].startswith("SIMULATED")
