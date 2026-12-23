"""How often Razorpay is asked about a payment, and when we stop asking.

A payment is asked about often while its answer can still change something, then less
and less, and not at all after a week. A new webhook always starts the checks again.
"""

from datetime import datetime, timedelta
from typing import Final

SHORTEST_CHECK_GAP: Final = timedelta(minutes=2)
# (payment younger than, time between checks)
CHECK_GAPS: Final = (
    (timedelta(minutes=30), SHORTEST_CHECK_GAP),
    (timedelta(hours=6), timedelta(minutes=10)),
    (timedelta(days=1), timedelta(minutes=30)),
    (timedelta(days=7), timedelta(hours=3)),
)
# Razorpay says a late success can take up to three days. A week leaves a wide margin.
CHECKS_END_AFTER: Final = CHECK_GAPS[-1][0]
LONGEST_CHECK_GAP: Final = CHECK_GAPS[-1][1]

# After the quick retries are used up Razorpay is asked again now and then, so an outage
# of a few minutes does not end the checks for good.
SLOW_RETRY_FIRST: Final = timedelta(hours=1)
SLOW_RETRY_LONGEST: Final = timedelta(hours=12)


def next_payment_check(
    payment_created_at: datetime,
    *,
    now: datetime,
    recovery_active: bool,
) -> datetime | None:
    """When to ask next, or None when the checks are finished.

    While recovery is open for the purchase, a missed success could lead to a double
    payment, so the shortest gap applies for the whole week.
    """
    age = now - payment_created_at
    if age >= CHECKS_END_AFTER:
        return now + LONGEST_CHECK_GAP if recovery_active else None
    if recovery_active:
        return now + SHORTEST_CHECK_GAP
    return now + next(gap for younger_than, gap in CHECK_GAPS if age < younger_than)


def next_slow_retry(
    payment_created_at: datetime,
    *,
    now: datetime,
    failures_after_budget: int,
) -> datetime | None:
    """When to try again after Razorpay kept failing, or None when it is too late."""
    if failures_after_budget < 0:
        raise ValueError("Failures after the budget cannot be negative")
    if now - payment_created_at >= CHECKS_END_AFTER:
        return None
    delay = SLOW_RETRY_FIRST * float(2 ** min(failures_after_budget, 10))
    return now + min(delay, SLOW_RETRY_LONGEST)
