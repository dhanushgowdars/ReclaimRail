"""The groups of the document about the 24 hours agree with the logs and with the product."""

from collections import Counter

import pytest

from app.domain.payments.failures import (
    DEFAULT_FAILURE_POLICY,
    DEFINITE_ERROR_REASONS,
    UNCERTAIN_ERROR_REASONS,
    FailureClass,
)
from app.simulation.commercial.purchases import ErrorFields
from studies.incremental_value import hold
from studies.incremental_value.build import RESULTS, Saved

PAGE = (RESULTS.parent / "HOLD-24-HOURS.md").read_text("utf-8")


def test_the_table_follows_from_the_saved_logs() -> None:
    groups = hold.count(Saved())
    for name, group in groups.items():
        assert hold.row(name, group) in PAGE
    total = sum(groups.values(), Counter[str]())
    line = next(line for line in PAGE.splitlines() if line.startswith("| **All**"))
    assert line.replace("**", "").replace(",", "") == hold.row("All", total)


def test_no_candidate_is_over_or_uncertain_in_the_product_today() -> None:
    assert not hold.EXACT_NO & (DEFINITE_ERROR_REASONS | UNCERTAIN_ERROR_REASONS)
    assert hold.NO_ANSWER <= UNCERTAIN_ERROR_REASONS
    for reason in hold.EXACT_NO | hold.STOPPED | hold.NO_ANSWER | hold.VAGUE:
        assert f"`{reason}`" in PAGE
        assert (
            DEFAULT_FAILURE_POLICY.classify(error_code="BAD_REQUEST_ERROR", error_reason=reason)
            is not FailureClass.DEFINITE
        )


def test_a_reason_without_a_group_is_an_error() -> None:
    with pytest.raises(ValueError, match="No group"):
        hold.group_of(ErrorFields("BAD_REQUEST_ERROR", "new_reason", None, None))
