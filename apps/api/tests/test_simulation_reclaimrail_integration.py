"""ReclaimRail inside the simulator: real services, throwaway database, no network."""

import asyncio
from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

import app.simulation.world as world
from app.core.config import get_settings
from app.domain.payments import DEFAULT_FAILURE_POLICY, FailurePolicy, VagueFailures
from app.simulation.commercial.link_ends import links_that_end
from app.simulation.database import PREFIX, SimulationDatabases
from app.simulation.purchases import PurchaseSet, build_purchases
from app.simulation.reclaimrail import ReclaimRail
from app.simulation.resumable import order_free
from app.simulation.runner import RunResult, Setup, run_setup
from app.simulation.scoring import total

SETUP = Setup("reclaimrail", {"hold_hours": 6.0, "settle_minutes": 1.0})


@pytest.fixture(autouse=True)
def simulated_links_name_their_end() -> Iterator[None]:
    with links_that_end():
        yield


def database_url() -> str:
    url = get_settings().database_url
    if url is None:
        pytest.skip("PostgreSQL is not configured")
    return url.get_secret_value()


async def scalar(statement: str) -> Any:
    engine = create_async_engine(database_url())
    try:
        async with engine.connect() as connection:
            return await connection.scalar(text(statement))
    finally:
        await engine.dispose()


def run(*sets: PurchaseSet, setup: Setup = SETUP) -> list[RunResult]:
    created: list[str] = []

    async def play() -> list[RunResult]:
        async with SimulationDatabases(database_url()).ready() as databases:
            async with databases.engine() as engine:
                created.append(str(engine.url.database))
                assert created[0].startswith(PREFIX)
            return [await run_setup(setup, item, databases) for item in sets]

    results = asyncio.run(play())
    (name,) = created
    gone = f"SELECT count(*) FROM pg_database WHERE datname = '{name}'"
    assert asyncio.run(scalar(gone)) == 0
    assert FailurePolicy() == DEFAULT_FAILURE_POLICY, "a run changed the product"
    return results


def test_real_services_run_repeatably_and_leave_nothing_behind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(world, "END_MINUTES", 2000.0)
    purchases = build_purchases("scratch-integration", 10)
    late = 1700.0
    changed_future = replace(
        purchases,
        purchases=tuple(
            replace(item, hidden=replace(item.hidden, returned_after=late))
            for item in purchases.purchases
        ),
    )
    payments = "SELECT count(*) FROM payment_attempts"
    before = asyncio.run(scalar(payments))

    first, second, other = run(purchases, purchases, changed_future)

    assert first.problems == ()
    assert first.log == second.log
    totals = total(first.cases)
    assert totals.messages > 0
    assert totals.messages_without_permission == 0
    assert totals.double_payments_from_recovery == 0

    # A return that nobody can know about yet changes no action.
    actions = {"link_created", "message_sent", "link_cancelled", "person_worked"}

    def acted(result: RunResult) -> list[Any]:
        return [item for item in result.log if item["what"] in actions and item["at"] < late]

    assert acted(first) == acted(other)

    # The product's own database saw none of it.
    assert asyncio.run(scalar(payments)) == before


def test_a_late_success_withdraws_the_link_before_the_customer_can_pay_twice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The same customer pays the simple shop twice; ReclaimRail withdraws in time."""
    monkeypatch.setattr(world, "END_MINUTES", 2000.0)
    base = build_purchases("scratch-late", 1)
    (purchase,) = base.purchases
    assumptions = replace(
        world.DEFAULT_ASSUMPTIONS,
        responds_to_message=(1.0, 1.0, 1.0),
        response_delay=((1.0, 60, 60.01),),
        webhook_delay=((1.0, 0.1, 0.1001),),
        create_answer_lost=0.0,
        create_request_lost=0.0,
        crash_after_create=0.0,
        message_fails=0.0,
        pays_twice_unaware=1.0,
        link_payment_fails=0.0,
        link_payment_fails_in_outage=0.0,
    )
    monkeypatch.setattr(world.World.__init__, "__defaults__", (assumptions,))
    purchases = replace(
        base,
        purchases=(
            replace(
                purchase,
                checkout=replace(
                    purchase.checkout,
                    contact_allowed=True,
                    amount_minor=50_000,
                    error_code="BAD_REQUEST_ERROR",
                    error_reason="insufficient_funds",
                    method="card",
                ),
                hidden=replace(
                    purchase.hidden,
                    late_success_after=40,
                    own_retry_after=None,
                    gives_up_after=5000,
                    returned_after=None,
                ),
            ),
        ),
    )
    rules = asyncio.run(run_setup(Setup("simple_rules", {"wait_minutes": 5.0}), purchases))
    (reclaimrail,) = run(purchases)
    assert total(rules.cases).double_payments_from_recovery == 1
    assert total(reclaimrail.cases).double_payments_from_recovery == 0
    assert total(reclaimrail.cases).paid == 1
    kinds = [entry["what"] for entry in reclaimrail.log]
    assert kinds.index("message_sent") < kinds.index("link_cancelled")
    assert "link_closed_when_opened" in kinds


def test_runs_with_different_rules_can_overlap(monkeypatch: pytest.MonkeyPatch) -> None:
    """Side by side in one process they do exactly what each of them does alone."""
    monkeypatch.setattr(world, "END_MINUTES", 700.0)
    base = build_purchases("scratch-overlap", 2)
    reasons = ("payment_declined", "payment_timed_out")
    purchases = replace(
        base,
        purchases=tuple(
            replace(
                item,
                checkout=replace(
                    item.checkout,
                    contact_allowed=True,
                    amount_minor=50_000,
                    error_code="BAD_REQUEST_ERROR",
                    error_reason=reason,
                ),
                hidden=replace(
                    item.hidden,
                    late_success_after=None,
                    own_retry_after=None,
                    gives_up_after=5000,
                    returned_after=None,
                ),
            )
            for item, reason in zip(base.purchases, reasons, strict=True)
        ),
    )
    policies = [
        FailurePolicy(hold=timedelta(hours=1), vague=VagueFailures.AS_BEFORE),
        FailurePolicy(hold=timedelta(hours=5)),
        FailurePolicy(),
    ]

    async def play() -> tuple[list[str], list[str]]:
        async with SimulationDatabases(database_url()).ready() as databases:

            async def one(policy: FailurePolicy) -> str:
                async with databases.engine() as engine:
                    product = ReclaimRail(engine, purchases.seed, failure_policy=policy)
                    log = await world.World(purchases).run(product)
                    assert product.problems == []
                    return order_free(log)

            alone = [await one(policy) for policy in policies]
            return alone, list(await asyncio.gather(*(one(policy) for policy in policies)))

    alone, together = asyncio.run(play())
    assert alone == together
    assert len(set(alone)) == 3, "the rules must matter on these purchases"


def test_a_reminder_uses_the_same_link_and_only_people_who_agreed_get_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(world, "END_MINUTES", 1600.0)
    purchases = build_purchases("scratch-integration", 10)
    setup = Setup("reclaimrail", {"hold_hours": 6.0, "settle_minutes": 1.0, "reminder": 1.0})
    (with_reminder,) = run(purchases, setup=setup)
    (without,) = run(purchases, setup=replace(setup, settings=setup.settings | {"reminder": 0.0}))

    assert with_reminder.problems == without.problems == ()
    more, fewer = total(with_reminder.cases), total(without.cases)
    assert more.messages > fewer.messages
    assert more.messages_without_permission == 0
    assert more.messages_after_payment == 0
    assert more.double_payments_from_recovery == 0
    assert max(case.messages for case in with_reminder.cases) == 2
    created = [entry for entry in with_reminder.log if entry["what"] == "link_created"]
    assert len({entry["purchase"] for entry in created}) == len(created)
