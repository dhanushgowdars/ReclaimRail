"""What a failure reason means, and that we only ever became more careful."""

from datetime import UTC, datetime, timedelta
from itertools import product
from types import SimpleNamespace
from typing import Any, cast

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.payments import (
    DEFAULT_FAILURE_POLICY,
    FailedPayment,
    FailureClass,
    FailurePolicy,
    VagueFailures,
)
from app.domain.payments.failures import (
    DEFINITE_ERROR_REASONS,
    UNCERTAIN_ERROR_REASONS,
    VAGUE_ERROR_REASONS,
)
from app.services.recovery_limits import FAILURE_POLICY_KEY, failure_policy_of
from app.simulation.purchases import CLEAR_ERRORS, OUTAGE_ERRORS, UNCERTAIN_ERRORS

FAILED_AT = datetime(2026, 12, 1, tzinfo=UTC)
CODES = ("BAD_REQUEST_ERROR", "GATEWAY_ERROR", "SERVER_ERROR", "NEW_CODE", "", None)
METHODS = ("card", "upi", "netbanking", None)
SOURCES = ("customer", "issuer_bank", "gateway", "beneficiary_bank", "new_source", None)
UNKNOWN_REASONS = ("card_eaten", "incorrect pin", "insufficient_fund", "na", "null", " ", None)
AS_BEFORE = FailurePolicy(vague=VagueFailures.AS_BEFORE)
EVIDENCE = FailurePolicy(vague=VagueFailures.EVIDENCE)
DEFINITE, UNCERTAIN, UNKNOWN = FailureClass


# Written out, so that a reason that falls out of the product's list is noticed.
UNFINISHED = [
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
]


@pytest.mark.parametrize("reason", UNFINISHED)
def test_an_unfinished_payment_is_uncertain_whatever_the_code_says(reason: str) -> None:
    for policy, code, method in product((DEFAULT_FAILURE_POLICY, EVIDENCE), CODES, METHODS):
        found = policy.classify(
            error_code=code,
            error_reason=f" {reason.upper()} ",
            error_source="customer",
            method=method,
        )
        assert found is UNCERTAIN


def test_the_list_above_is_complete() -> None:
    assert set(UNFINISHED) == UNCERTAIN_ERROR_REASONS


def test_the_reasons_the_review_named_never_count_as_definite() -> None:
    for reason in ("deemed_transaction", "collect_request_pending"):
        assert DEFAULT_FAILURE_POLICY.hold_end(
            [FailedPayment("BAD_REQUEST_ERROR", reason, FAILED_AT)]
        ) == FAILED_AT + timedelta(hours=24)


@pytest.mark.parametrize("reason", [*UNKNOWN_REASONS, *sorted(VAGUE_ERROR_REASONS)])
def test_an_unknown_missing_or_vague_reason_waits_with_every_code(reason: str | None) -> None:
    for code, method in product(CODES, METHODS):
        found = DEFAULT_FAILURE_POLICY.classify(error_code=code, error_reason=reason, method=method)
        assert found in {UNCERTAIN, UNKNOWN}
        assert DEFAULT_FAILURE_POLICY.hold_end(
            [FailedPayment(code, reason, FAILED_AT, method=method)]
        ) == FAILED_AT + timedelta(hours=24)


def test_only_an_exact_known_reason_is_definite() -> None:
    assert {"incorrect_pin", "insufficient_funds"} == DEFINITE_ERROR_REASONS
    for code in CODES:
        for reason in DEFINITE_ERROR_REASONS:
            found = DEFAULT_FAILURE_POLICY.classify(error_code=code, error_reason=reason)
            assert found is DEFINITE


def test_no_failure_is_treated_less_carefully_than_before() -> None:
    reasons = [*UNKNOWN_REASONS, *VAGUE_ERROR_REASONS, *DEFINITE_ERROR_REASONS]
    reasons += [*UNCERTAIN_ERROR_REASONS]
    for code, reason, source, method in product(CODES, reasons, SOURCES, METHODS):
        failure: dict[str, Any] = {
            "error_code": code,
            "error_reason": reason,
            "error_source": source,
            "method": method,
        }
        if AS_BEFORE.classify(**failure) is not DEFINITE:
            assert DEFAULT_FAILURE_POLICY.classify(**failure) is not DEFINITE
            assert EVIDENCE.classify(**failure) is not DEFINITE
        # B is never less careful than C.
        if EVIDENCE.classify(**failure) is not DEFINITE:
            assert DEFAULT_FAILURE_POLICY.classify(**failure) is not DEFINITE


def test_evidence_counts_only_when_it_is_complete_and_without_contradiction() -> None:
    allowed = {
        (code, reason, source, method)
        for code, reason, source, method in product(
            CODES, (*VAGUE_ERROR_REASONS, *UNKNOWN_REASONS), SOURCES, METHODS
        )
        if EVIDENCE.classify(
            error_code=code, error_reason=reason, error_source=source, method=method
        )
        is DEFINITE
    }
    assert allowed == {
        ("BAD_REQUEST_ERROR", "payment_declined", "customer", "card"),
        ("BAD_REQUEST_ERROR", "payment_declined", "issuer_bank", "card"),
        ("BAD_REQUEST_ERROR", "payment_failed", "customer", "card"),
    }


def test_without_a_named_side_evidence_is_exactly_caution() -> None:
    """The simulator never names it, so option C needs no run of its own for this case."""
    for code, reason in (*CLEAR_ERRORS, *UNCERTAIN_ERRORS, *OUTAGE_ERRORS):
        for method in ("card", "upi", "netbanking"):
            failure = {"error_code": code, "error_reason": reason, "method": method}
            assert EVIDENCE.classify(**failure) is DEFAULT_FAILURE_POLICY.classify(**failure)


def test_a_second_failure_never_shortens_an_earlier_hold() -> None:
    first = FailedPayment("X", "new_reason", FAILED_AT)
    later = FailedPayment("BAD_REQUEST_ERROR", "incorrect_pin", FAILED_AT + timedelta(hours=1))
    end = DEFAULT_FAILURE_POLICY.hold_end([first, later])
    assert end == DEFAULT_FAILURE_POLICY.hold_end([later, first]) == FAILED_AT + timedelta(hours=24)
    assert DEFAULT_FAILURE_POLICY.hold_end([later]) is None
    checks, now = [], FAILED_AT
    while now < end:
        now = DEFAULT_FAILURE_POLICY.next_check(end, now=now)
        checks.append(now - FAILED_AT)
    assert checks == [
        timedelta(minutes=10),
        timedelta(hours=1),
        timedelta(hours=6),
        timedelta(hours=24),
    ]


def test_a_shorter_hold_for_one_reason_never_shortens_another() -> None:
    outage = FailedPayment("GATEWAY_ERROR", "bank_not_available", FAILED_AT + timedelta(hours=1))
    timeout = FailedPayment("BAD_REQUEST_ERROR", "payment_timed_out", FAILED_AT)
    hours = {"bank_not_available": timedelta(hours=10)}
    policy = FailurePolicy(hold_by_reason=hours)
    assert policy.hold_end([outage]) == FAILED_AT + timedelta(hours=11)
    assert policy.hold_end([outage, timeout]) == FAILED_AT + timedelta(hours=24)
    hours.clear()
    assert policy.hold_end([outage]) == FAILED_AT + timedelta(hours=11), "it can be changed"
    assert DEFAULT_FAILURE_POLICY.hold_end([outage]) == FAILED_AT + timedelta(hours=25)
    with pytest.raises(ValueError, match="incorrect_pin"):
        FailurePolicy(hold_by_reason={"incorrect_pin": timedelta(hours=1)})


def test_the_product_waits_24_hours_and_a_session_uses_only_its_own_policy() -> None:
    assert (
        FailurePolicy(hold=timedelta(hours=24), vague=VagueFailures.CAUTION, hold_by_reason={})
        == DEFAULT_FAILURE_POLICY
    )

    def session(**info: object) -> AsyncSession:
        return cast(AsyncSession, SimpleNamespace(info=info))

    assert failure_policy_of(session()) is DEFAULT_FAILURE_POLICY
    assert failure_policy_of(session(**{FAILURE_POLICY_KEY: AS_BEFORE})) is AS_BEFORE
    with pytest.raises(TypeError):
        failure_policy_of(session(**{FAILURE_POLICY_KEY: "none"}))
