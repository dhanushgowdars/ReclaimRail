from datetime import UTC, datetime, timedelta

import pytest

from app.domain.payments import next_payment_check, next_slow_retry

PAID_AT = datetime(2026, 11, 17, 9, 0, tzinfo=UTC)
DAY = timedelta(days=1)


def checks_until(days: float, *, recovery_active: bool) -> int:
    now, count = PAID_AT, 0
    while now - PAID_AT < days * DAY:
        count += 1
        following = next_payment_check(PAID_AT, now=now, recovery_active=recovery_active)
        if following is None:
            break
        assert following > now
        now = following
    return count


def test_an_old_payment_costs_few_reads_and_then_none() -> None:
    assert checks_until(1000, recovery_active=False) == 133
    # Without the schedule: one read every two minutes, for ever.
    assert checks_until(7, recovery_active=True) == 7 * 24 * 30


def test_open_recovery_keeps_the_shortest_gap_and_never_ends_by_itself() -> None:
    late = PAID_AT + 6.9 * DAY
    assert next_payment_check(PAID_AT, now=late, recovery_active=True) == late + timedelta(
        minutes=2
    )
    later = PAID_AT + 30 * DAY
    assert next_payment_check(PAID_AT, now=later, recovery_active=True) is not None
    assert next_payment_check(PAID_AT, now=later, recovery_active=False) is None


@pytest.mark.parametrize(
    ("failures", "hours"), [(0, 1), (1, 2), (2, 4), (3, 8), (4, 12), (1_000_000, 12)]
)
def test_slow_retries_get_rarer_and_end_after_a_week(failures: int, hours: int) -> None:
    now = PAID_AT + DAY
    assert next_slow_retry(PAID_AT, now=now, failures_after_budget=failures) == now + timedelta(
        hours=hours
    )
    assert next_slow_retry(PAID_AT, now=PAID_AT + 7 * DAY, failures_after_budget=failures) is None


def test_failures_cannot_be_negative() -> None:
    with pytest.raises(ValueError, match="negative"):
        next_slow_retry(PAID_AT, now=PAID_AT, failures_after_budget=-1)
