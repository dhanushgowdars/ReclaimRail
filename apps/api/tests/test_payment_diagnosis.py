"""What Razorpay documents, what stays uncertain, and that neither changes the money's state."""

from datetime import UTC, datetime, timedelta
from itertools import product

import pytest

from app.domain.payments.diagnosis import (
    AttemptDiagnosis,
    CauseStatus,
    DocumentedStep,
    FailedAttempt,
    FailureCause,
    FinancialFacts,
    Gap,
    diagnose_purchase,
)
from app.domain.payments.failures import (
    DEFAULT_FAILURE_POLICY,
    UNCERTAIN_ERROR_REASONS,
    FailureClass,
)
from app.domain.payments.state_machine import PaymentState
from app.integrations.razorpay.error_catalog import REASONS, SOURCES, STEPS, diagnose_attempt

NOW = datetime(2026, 12, 25, 12, tzinfo=UTC)


def attempt(
    reason: str | None = "insufficient_funds",
    *,
    method: str | None = "upi",
    source: str | None = "customer",
    step: str | None = "payment_response",
    minutes: int = 0,
    code: str | None = "BAD_REQUEST_ERROR",
) -> FailedAttempt:
    return FailedAttempt(
        "attempt 1", NOW + timedelta(minutes=minutes), method, code, reason, source, step
    )


def test_every_documented_reason_gives_an_honest_answer_for_every_method_and_source() -> None:
    assert len(REASONS) == 110
    for reason, method in product(REASONS, (*SOURCES, None)):
        for source in (*SOURCES.get(method or "card", ()), "made_up", None):
            found = diagnose_attempt(attempt(reason, method=method, source=source))
            assert found.documents
            # The source may narrow what the documentation names. It never adds a cause.
            without = diagnose_attempt(attempt(reason, method=method, source=None))
            assert set(found.possible_causes) <= set(without.possible_causes)
            assert bool(found.possible_causes) == bool(without.possible_causes)


def test_a_documented_cause_is_named_with_its_document_and_advice() -> None:
    found = diagnose_attempt(attempt())

    assert found.documented_cause is FailureCause.INSUFFICIENT_FUNDS
    assert found.acts == "customer"
    assert found.gaps == ()
    assert all(page.startswith("https://razorpay.com/docs/") for page in found.documents)


@pytest.mark.parametrize("reason", ["payment_timed_out", "payment_cancelled"])
def test_several_documented_causes_stay_uncertain(reason: str) -> None:
    found = diagnose_attempt(attempt(reason, method="card", source=None))

    assert found.status is CauseStatus.UNCERTAIN
    assert len(found.possible_causes) > 1
    assert found.documented_cause is None


@pytest.mark.parametrize(
    ("reason", "gap"),
    [
        (None, Gap.REASON_MISSING),
        ("", Gap.REASON_MISSING),
        ("a_reason_of_next_year", Gap.REASON_NOT_DOCUMENTED),
        ("payment_failed", Gap.DOCUMENTATION_NAMES_NO_CAUSE),
    ],
)
def test_what_nobody_can_know_is_not_guessed(reason: str | None, gap: Gap) -> None:
    found = diagnose_attempt(attempt(reason))

    assert found.status is CauseStatus.CANNOT_BE_KNOWN
    assert found.possible_causes == ()
    assert gap in found.gaps


def test_the_real_netbanking_failure_of_m1_shows_its_undocumented_source() -> None:
    """Test Mode, M1: netbanking came with the source `bank`, which no page lists for it."""
    found = diagnose_attempt(attempt("payment_failed", method="netbanking", source="bank"))

    assert Gap.SOURCE_NOT_DOCUMENTED_FOR_METHOD in found.gaps
    assert found.acts is None
    assert found.status is CauseStatus.CANNOT_BE_KNOWN


def test_missing_and_unknown_fields_are_reported() -> None:
    found = diagnose_attempt(attempt(method=None, source=None, step=None))
    assert {Gap.METHOD_MISSING, Gap.SOURCE_MISSING, Gap.STEP_MISSING} <= set(found.gaps)

    assert "payment_eligibility" not in STEPS["netbanking"]
    odd = diagnose_attempt(attempt(method="netbanking", step="payment_eligibility"))
    assert Gap.STEP_NOT_DOCUMENTED_FOR_METHOD in odd.gaps


def test_a_diagnosis_never_makes_the_wait_shorter() -> None:
    """The cause can be documented while the money is still unclear. Both answers stay."""
    documented_but_unclear = 0
    for reason in REASONS:
        failed = attempt(reason, method="card")
        before = DEFAULT_FAILURE_POLICY.classify(
            error_code=failed.error_code, error_reason=reason, method="card"
        )
        found = diagnose_attempt(failed)
        facts = FinancialFacts(PaymentState.UNKNOWN, 7, before)
        purchase = diagnose_purchase([found], money=facts)
        assert purchase.money is facts
        documented_but_unclear += (
            found.status is CauseStatus.DOCUMENTED and before is not FailureClass.DEFINITE
        )
        if reason in UNCERTAIN_ERROR_REASONS:
            assert before is FailureClass.UNCERTAIN
    assert documented_but_unclear > 20


def test_the_history_is_counted_and_sorted() -> None:
    purchase = diagnose_purchase(
        [
            diagnose_attempt(attempt("insufficient_funds", method="card", minutes=30)),
            diagnose_attempt(attempt("insufficient_funds", method="card", minutes=20)),
            diagnose_attempt(attempt("payment_failed", method="upi", minutes=0)),
        ]
    )

    assert [item.attempt.method for item in purchase.attempts] == ["upi", "card", "card"]
    assert purchase.history.methods == ("upi", "card")
    assert purchase.history.switched_method
    assert purchase.history.same_failure_in_a_row == 2
    assert purchase.history.minutes_between == (20, 10)
    assert not purchase.explained
    assert purchase.money is None


def test_a_contradictory_diagnosis_cannot_be_made() -> None:
    one, two = FailureCause.INSUFFICIENT_FUNDS, FailureCause.DECLINED_BY_BANK
    for status, causes in (
        (CauseStatus.DOCUMENTED, (one, two)),
        (CauseStatus.UNCERTAIN, (one,)),
        (CauseStatus.CANNOT_BE_KNOWN, (one, two)),
    ):
        with pytest.raises(ValueError):
            AttemptDiagnosis(
                attempt(), status, causes, (DocumentedStep.TRY_AGAIN,), documents=("x",)
            )
    with pytest.raises(ValueError, match="document"):
        AttemptDiagnosis(attempt(), CauseStatus.DOCUMENTED, (one,))
    with pytest.raises(ValueError):
        diagnose_purchase([])
