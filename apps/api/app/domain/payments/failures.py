"""Definite, uncertain and unknown payment failures.

A definite failure (wrong PIN, low balance) is over: enough evidence that no extra waiting
time is needed. It never means "the customer was not debited", so every message still gets
its fresh check. After an uncertain failure (timeout, no answer from the bank) the payment
can still succeed late, and asking for money again could charge the customer twice. A reason
we do not know, or no reason at all, is treated with the same care.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from types import MappingProxyType
from typing import Final

UNCERTAIN_ERROR_CODES: Final = frozenset({"gateway_error", "server_error"})
UNCERTAIN_ERROR_REASONS: Final = frozenset(
    {
        "bank_not_available",
        "bank_technical_error",
        "capture_failed",
        "collect_request_pending",
        "deemed_transaction",
        "gateway_technical_error",
        "issuer_technical_error",
        "payment_collect_request_expired",
        "payment_pending",
        "payment_risk_check_pending",
        "payment_session_expired",
        "payment_timed_out",
        "request_timed_out",
        "server_error",
        "upi_app_technical_error",
        "verification_failed",
    },
)
# The customer lacks the money or typed something wrong. Razorpay lists some of them under
# GATEWAY_ERROR too, so for these exact reasons the broad code says nothing more.
DEFINITE_ERROR_REASONS: Final = frozenset({"incorrect_pin", "insufficient_funds"})
# They say that the payment failed, not why, and not whether money moved.
VAGUE_ERROR_REASONS: Final = frozenset({"payment_declined", "payment_failed"})
# Who refused, as documented by Razorpay for cards. Not yet seen in a real payload.
WHO_REFUSED: Final[Mapping[str, frozenset[str]]] = MappingProxyType(
    {
        "payment_declined": frozenset({"customer", "issuer_bank"}),
        "payment_failed": frozenset({"customer"}),
    }
)

# When an uncertain failure is looked at again, counted from the failure.
UNCERTAIN_FAILURE_CHECKS: Final = (
    timedelta(minutes=10),
    timedelta(hours=1),
    timedelta(hours=6),
    timedelta(hours=24),
)
UNCERTAIN_FAILURE_HOLD: Final = UNCERTAIN_FAILURE_CHECKS[-1]


class FailureClass(StrEnum):
    DEFINITE = "definite"
    UNCERTAIN = "uncertain"
    UNKNOWN = "unknown"


class VagueFailures(StrEnum):
    """What a "declined" or "failed" without a cause means. The product uses CAUTION."""

    CAUTION = "caution"
    # Only after Test Mode has shown how Razorpay fills ``error_source``.
    EVIDENCE = "evidence"
    # The product before Stage 2.5d. Kept to measure what the change costs.
    AS_BEFORE = "as_before"


@dataclass(frozen=True, slots=True)
class FailedPayment:
    error_code: str | None
    error_reason: str | None
    failed_at: datetime
    error_source: str | None = None
    method: str | None = None


def _word(value: str | None) -> str:
    return (value or "").strip().casefold()


@dataclass(frozen=True, slots=True)
class FailurePolicy:
    """How careful we are after a failed payment. It cannot be changed once made.

    The product has no setting for it. A simulated run gives its own policy to its own
    database sessions, so runs next to each other cannot change one another.
    """

    hold: timedelta = UNCERTAIN_FAILURE_HOLD
    vague: VagueFailures = VagueFailures.CAUTION
    # Another hold for one exact uncertain reason. Empty in the product.
    hold_by_reason: Mapping[str, timedelta] = field(default_factory=dict, hash=False)

    def __post_init__(self) -> None:
        if min([self.hold, *self.hold_by_reason.values()]) <= timedelta(0):
            raise ValueError("A hold must be positive")
        if wrong := set(self.hold_by_reason) - UNCERTAIN_ERROR_REASONS:
            raise ValueError(f"The product does not hold after {sorted(wrong)}")
        # A copy, so that nobody can change the policy through the caller's dictionary.
        object.__setattr__(self, "hold_by_reason", MappingProxyType(dict(self.hold_by_reason)))

    def classify(
        self,
        *,
        error_code: str | None,
        error_reason: str | None,
        error_source: str | None = None,
        method: str | None = None,
    ) -> FailureClass:
        code, reason = _word(error_code), _word(error_reason)
        if reason in UNCERTAIN_ERROR_REASONS:
            return FailureClass.UNCERTAIN
        if reason in DEFINITE_ERROR_REASONS:
            return FailureClass.DEFINITE
        if self.vague is VagueFailures.AS_BEFORE:
            if reason in {"", "payment_failed", "na", "null"} and code in UNCERTAIN_ERROR_CODES:
                return FailureClass.UNCERTAIN
            return FailureClass.DEFINITE
        if code in UNCERTAIN_ERROR_CODES:
            return FailureClass.UNCERTAIN
        if (
            self.vague is VagueFailures.EVIDENCE
            and code == "bad_request_error"
            and _word(method) == "card"
            and _word(error_source) in WHO_REFUSED.get(reason, frozenset())
        ):
            return FailureClass.DEFINITE
        return FailureClass.UNKNOWN

    def hold_end(self, failures: Iterable[FailedPayment]) -> datetime | None:
        """When the longest hold ends, or None when every failure is definite.

        Every failure of the purchase counts, so a second attempt can never shorten an
        earlier hold.
        """
        return max(
            (
                failure.failed_at + self.hold_by_reason.get(_word(failure.error_reason), self.hold)
                for failure in failures
                if self.classify(
                    error_code=failure.error_code,
                    error_reason=failure.error_reason,
                    error_source=failure.error_source,
                    method=failure.method,
                )
                is not FailureClass.DEFINITE
            ),
            default=None,
        )

    def next_check(self, hold_ends_at: datetime, *, now: datetime) -> datetime:
        failed_at = hold_ends_at - self.hold
        return next(
            (
                failed_at + delay
                for delay in UNCERTAIN_FAILURE_CHECKS
                if delay < self.hold and failed_at + delay > now
            ),
            hold_ends_at,
        )


DEFAULT_FAILURE_POLICY: Final = FailurePolicy()
