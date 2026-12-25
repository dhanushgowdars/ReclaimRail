"""Who is affected: one customer, one shop, one bank, one method, or every method."""

from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import pytest

from app.domain.incidents import IncidentDetectionOutcome, IncidentScope
from app.domain.incidents.cohorts import (
    ALL_METHODS,
    CohortComparer,
    CohortFinding,
    CohortKey,
    OutageExtent,
    PaymentOutcome,
    WindowPlan,
)
from app.domain.incidents.detector import DEFAULT_INCIDENT_DETECTOR_POLICY

PLAN = WindowPlan(
    end=datetime(2026, 8, 24, 12, tzinfo=UTC), size=timedelta(minutes=5), baseline_count=12
)
METHOD, BANK, GLOBAL = IncidentScope.PAYMENT_METHOD, IncidentScope.BANK, IncidentScope.GLOBAL


@dataclass
class Payments:
    """One hour of ordinary payments, then a newest window that each test describes."""

    outcomes: list[PaymentOutcome] = field(default_factory=list)

    def add(
        self,
        method: str,
        total: int,
        failed: int,
        *,
        bank: str | None = None,
        shop: str | None = "a",
        one_customer: bool = False,
        simulated: bool = False,
        usual: tuple[int, int] | None = (80, 4),
        reason: str = "bank_technical_error",
    ) -> "Payments":
        windows = [(i, *usual) for i in range(PLAN.baseline_count)] if usual else []
        for window, count, bad in [*windows, (PLAN.current, total, failed)]:
            now = window == PLAN.current
            for i in range(count):
                number = 0 if now and one_customer and i < bad else i
                self.outcomes.append(
                    PaymentOutcome(
                        occurred_at=PLAN.start + window * PLAN.size + timedelta(seconds=i),
                        amount_minor=50_000,
                        failed=i < bad,
                        purchase=f"{shop}-{method}-{bank}-{simulated}-{window}-{number}",
                        method=method,
                        bank=bank,
                        shop=shop,
                        simulated=simulated,
                        error_reason=reason if i < bad else None,
                    )
                )
        return self

    def judge(self, watched: Collection[CohortKey] = ()) -> dict[CohortKey, CohortFinding]:
        found = CohortComparer(self.outcomes, PLAN, DEFAULT_INCIDENT_DETECTOR_POLICY).compare(
            watched
        )
        assert len({finding.metrics.fingerprint for finding in found}) == len(found)
        return {finding.key: finding for finding in found}

    def outages(self) -> dict[tuple[str, str | None], OutageExtent]:
        return {
            (key.value, key.shop): finding.extent
            for key, finding in self.judge().items()
            if finding.is_outage
        }


def test_ordinary_payments_are_no_outage() -> None:
    found = Payments().add("upi", 80, 2).add("card", 80, 3).judge()

    assert {finding.extent for finding in found.values()} == {OutageExtent.NONE}
    # Banks and "every method" are only written down when there is something to say.
    assert {key.scope for key in found} == {METHOD}


@pytest.mark.parametrize("others_failed", [2, 3])
def test_one_customer_who_fails_all_the_time_is_no_outage(others_failed: int) -> None:
    payments = Payments().add("upi", 30, 30, one_customer=True)
    payments.add("upi", 80, others_failed, usual=None, bank="hdfc")

    found = payments.judge()[CohortKey(METHOD, "upi", "a")]

    assert not found.is_outage
    assert found.extent is OutageExtent.INDIVIDUAL_CUSTOMERS


def test_one_very_busy_customer_does_not_hide_a_real_outage() -> None:
    payments = Payments().add("upi", 20, 20, one_customer=True)
    payments.add("upi", 80, 50, usual=None, bank="hdfc")

    assert payments.outages()[("upi", "a")] in {OutageExtent.WHOLE_METHOD, OutageExtent.ONE_BANK}


def test_one_bank_is_told_apart_from_its_method() -> None:
    payments = Payments().add("netbanking", 80, 60, bank="hdfc")
    payments.add("netbanking", 80, 2, bank="icici")

    assert payments.outages() == {("netbanking:hdfc", "a"): OutageExtent.ONE_BANK}
    whole = payments.judge()[CohortKey(METHOD, "netbanking", "a")]
    assert whole.extent is OutageExtent.ONE_BANK
    assert whole.comparison["left_out"] == ["the_banks_that_fail"]
    assert whole.comparison["failure_reasons"] == [{"reason": "bank_technical_error", "failed": 2}]


def test_failures_at_every_bank_are_one_outage_of_the_method() -> None:
    payments = Payments().add("netbanking", 80, 60, bank="hdfc")
    payments.add("netbanking", 80, 56, bank="icici").add("upi", 80, 2)

    assert payments.outages() == {("netbanking", "a"): OutageExtent.WHOLE_METHOD}


def test_too_little_data_about_other_banks_keeps_the_wider_conclusion() -> None:
    """A pause that is too narrow can charge a customer twice."""
    payments = Payments().add("netbanking", 80, 60, bank="hdfc")
    payments.add("netbanking", 2, 0, usual=None, bank="icici")

    assert payments.outages()[("netbanking", "a")] is OutageExtent.WHOLE_METHOD


def test_every_method_is_only_named_when_no_method_works() -> None:
    payments = Payments().add("upi", 80, 60).add("card", 80, 56)
    assert payments.outages()[(ALL_METHODS, "a")] is OutageExtent.ALL_METHODS

    payments.add("netbanking", 80, 2)

    # One method works, which contradicts it. The two broken methods keep their own outages.
    assert payments.outages() == {
        ("upi", "a"): OutageExtent.WHOLE_METHOD,
        ("card", "a"): OutageExtent.WHOLE_METHOD,
    }


def test_one_broken_method_is_not_every_method_although_the_total_looks_bad() -> None:
    payments = Payments().add("upi", 200, 180, usual=(200, 10)).add("card", 3, 0, usual=(3, 0))

    assert payments.outages() == {("upi", "a"): OutageExtent.WHOLE_METHOD}


def test_the_outage_of_one_shop_stays_with_that_shop() -> None:
    payments = Payments().add("upi", 80, 70, shop="a").add("upi", 80, 2, shop="b")

    assert payments.outages() == {("upi", "a"): OutageExtent.WHOLE_METHOD}
    shared = payments.judge()[CohortKey(METHOD, "upi", None)]
    assert shared.extent is OutageExtent.ONE_SHOP
    # A conclusion about several shops names none of them.
    assert "'a'" not in str(shared.comparison) and "'b'" not in str(shared.comparison)


def test_failures_at_several_shops_are_shared() -> None:
    payments = Payments().add("upi", 80, 60, shop="a").add("upi", 80, 60, shop="b")
    payments.add("upi", 80, 60, shop="c")

    assert payments.outages() == {
        ("upi", shop): OutageExtent.WHOLE_METHOD for shop in ("a", "b", "c", None)
    }


def test_made_up_payments_are_judged_alone() -> None:
    payments = Payments().add("upi", 80, 2).add("upi", 80, 80, simulated=True)

    found = payments.judge()

    assert not found[CohortKey(METHOD, "upi", "a")].is_outage
    assert found[CohortKey(METHOD, "upi", "a", simulated=True)].is_outage


def test_a_known_outage_is_watched_when_nobody_pays_any_more() -> None:
    watched = (
        CohortKey(BANK, "netbanking:hdfc", "gone"),
        CohortKey(GLOBAL, ALL_METHODS, "gone"),
        CohortKey(METHOD, "upi", None),
    )

    found = Payments().add("upi", 80, 2).judge(watched)

    assert set(watched) <= set(found)
    for key in watched[:2]:
        assert found[key].decision.outcome is IncidentDetectionOutcome.INSUFFICIENT_DATA
        assert found[key].metrics.total_attempts == 0
    assert found[watched[2]].decision.outcome is IncidentDetectionOutcome.NORMAL


def test_the_order_of_payments_does_not_change_the_answer() -> None:
    payments = Payments().add("netbanking", 80, 60, bank="hdfc", shop="a")
    payments.add("netbanking", 80, 60, bank="icici", shop="b").add("upi", 80, 2)
    first = payments.judge()

    payments.outcomes.reverse()

    assert payments.judge() == first
