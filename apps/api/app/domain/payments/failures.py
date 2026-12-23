"""Clear and uncertain payment failures.

A clear failure (wrong PIN, low balance, declined) means no money moved. After an
uncertain one (timeout, no answer from the bank) the payment can still succeed late,
so asking the customer to pay again could charge them twice.
"""

from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from types import MappingProxyType
from typing import Final

UNCERTAIN_ERROR_CODES: Final = frozenset({"gateway_error", "server_error"})
UNCERTAIN_ERROR_REASONS: Final = frozenset(
    {
        "bank_not_available",
        "bank_technical_error",
        "gateway_technical_error",
        "issuer_technical_error",
        "payment_pending",
        "payment_risk_check_pending",
        "payment_session_expired",
        "payment_timed_out",
        "request_timed_out",
        "server_error",
        "upi_app_technical_error",
    },
)

# When an uncertain failure is looked at again, counted from the failure. These are
# starting values; the Stage 2 simulator is used to choose them.
UNCERTAIN_FAILURE_CHECKS: Final = (
    timedelta(minutes=10),
    timedelta(hours=1),
    timedelta(hours=6),
    timedelta(hours=24),
)
UNCERTAIN_FAILURE_HOLD: Final = UNCERTAIN_FAILURE_CHECKS[-1]
# Another hold for one exact reason. Empty in the product: nothing here has been approved.
# Only the simulation fills it, to try a policy before anyone decides about it.
UNCERTAIN_FAILURE_HOLD_BY_REASON: Final[Mapping[str, timedelta]] = MappingProxyType({})


def payment_failure_is_uncertain(*, error_code: str | None, error_reason: str | None) -> bool:
    """Whether the bank's answer may still be on its way.

    A specific reason outranks the general code, because Razorpay reports a declined
    card and a lost bank answer under the same broad codes.
    """
    reason = (error_reason or "").strip().casefold()
    if reason and reason not in {"payment_failed", "na", "null"}:
        return reason in UNCERTAIN_ERROR_REASONS
    return (error_code or "").strip().casefold() in UNCERTAIN_ERROR_CODES


def uncertain_failure_hold(error_reason: str | None) -> timedelta:
    return UNCERTAIN_FAILURE_HOLD_BY_REASON.get(
        (error_reason or "").strip().casefold(), UNCERTAIN_FAILURE_HOLD
    )


def uncertain_failure_hold_end(
    failures: Iterable[tuple[str | None, str | None, datetime]],
) -> datetime | None:
    """When the longest hold ends, or None when no failure is uncertain.

    Each failure is its code, its reason and when it happened. Every uncertain failure of
    the purchase counts, so a second attempt can never shorten an earlier hold.
    """
    return max(
        (
            failed_at + uncertain_failure_hold(error_reason)
            for error_code, error_reason, failed_at in failures
            if payment_failure_is_uncertain(error_code=error_code, error_reason=error_reason)
        ),
        default=None,
    )


def next_uncertain_failure_check(hold_ends_at: datetime, *, now: datetime) -> datetime:
    failed_at = hold_ends_at - UNCERTAIN_FAILURE_HOLD
    return next(
        (failed_at + delay for delay in UNCERTAIN_FAILURE_CHECKS if failed_at + delay > now),
        hold_ends_at,
    )
