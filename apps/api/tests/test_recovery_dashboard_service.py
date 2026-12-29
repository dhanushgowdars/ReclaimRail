from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.incident import RevenueIncident
from app.services.outage_review_service import money_at_risk_once
from app.services.recovery_dashboard_service import (
    load_recovery_dashboard_summary,
    normalize_dashboard_currency,
)


def build_query_result(*values: int) -> MagicMock:
    result = MagicMock()
    result.one.return_value = values
    return result


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("inr", "INR"),
        (" INR ", "INR"),
        ("usd", "USD"),
    ],
)
def test_normalizes_dashboard_currency(
    value: str,
    expected: str,
) -> None:
    assert normalize_dashboard_currency(value) == expected


@pytest.mark.parametrize(
    "value",
    ["", "IN", "INR1", "12A", "₹₹₹"],
)
def test_rejects_invalid_dashboard_currency(value: str) -> None:
    with pytest.raises(
        ValueError,
        match="three-letter alphabetic code",
    ):
        normalize_dashboard_currency(value)


@pytest.mark.asyncio
async def test_loads_currency_scoped_verified_dashboard_summary() -> None:
    session = AsyncMock(spec=AsyncSession)
    session.execute.side_effect = (
        None,
        build_query_result(725_000, 4),
        build_query_result(349_900, 2),
        build_query_result(70_000, 1),
        build_query_result(100, 1),
        build_query_result(50_000, 1),
    )
    session.scalar.return_value = 1
    session.scalars.return_value.all = lambda: [
        incident("upi", 300_000),
        incident("card", 200_000),
        # The same payments as "upi", seen as one bank. They are not added again.
        incident("upi:hdfc", 90_000, scope="bank"),
    ]

    summary = await load_recovery_dashboard_summary(
        session,
        currency=" inr ",
    )

    assert summary.currency == "INR"
    assert summary.revenue_at_risk_minor == 725_000
    assert summary.verified_recovered_minor == 349_900
    # Beside "recovered", never inside it (DEC-203).
    assert summary.paid_while_address_open_minor == 70_000
    assert summary.duplicate_collection_prevented_minor == 100
    assert summary.link_withdrawn_count == 1
    assert summary.possible_double_payment_minor == 50_000
    assert summary.possible_double_payment_count == 1
    assert summary.active_incident_revenue_at_risk_minor == 500_000
    assert summary.active_case_count == 4
    assert summary.recovered_case_count == 2
    assert summary.pending_outcome_count == 1
    assert summary.open_incident_count == 3
    # Five totals, and before them the one line that keeps PostgreSQL from compiling each of them.
    assert str(session.execute.await_args_list[0].args[0]) == "SET LOCAL jit = off"
    assert session.execute.await_count == 1 + 5


@pytest.mark.asyncio
async def test_rejects_invalid_currency_before_database_access() -> None:
    session = AsyncMock(spec=AsyncSession)

    with pytest.raises(ValueError):
        await load_recovery_dashboard_summary(
            session,
            currency="INR1",
        )

    session.execute.assert_not_awaited()


def incident(
    affects: str,
    amount: int,
    *,
    scope: str = "payment_method",
    shop: str | None = None,
    kind: str = "provider_events",
) -> RevenueIncident:
    return RevenueIncident(
        scope=scope,
        dimension_value=affects,
        account_id=shop,
        evidence_kind=kind,
        revenue_at_risk_minor=amount,
    )


def test_one_payment_in_several_outages_is_counted_once() -> None:
    bank = incident("netbanking:hdfc", 40, scope="bank", shop="a")
    method = incident("netbanking", 100, shop="a")
    upi = incident("upi", 30, shop="a")

    assert money_at_risk_once([]) == 0
    assert money_at_risk_once([bank]) == 40
    assert money_at_risk_once([bank, method, upi]) == 130
    everything = incident("all-methods", 140, scope="global", shop="a")
    assert money_at_risk_once([bank, method, upi, everything]) == 140
    # The shared view holds the same payments again, together with those of shop b.
    other = incident("netbanking", 50, shop="b")
    shared = incident("netbanking", 150)
    assert money_at_risk_once([method, other, shared]) == 150
    assert money_at_risk_once([method, upi, other, shared]) == 180


@pytest.mark.parametrize("kind", ["drill", "simulated_events"])
def test_a_drill_puts_no_money_at_risk(kind: str) -> None:
    assert money_at_risk_once([incident("upi", 80_000, kind=kind)]) == 0
