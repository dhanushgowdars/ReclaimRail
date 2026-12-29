"""The comparison differs in one thing only. Made-up purchases, none of a measured set."""

import asyncio
import os
from collections.abc import Iterator
from dataclasses import replace
from typing import Any

import pytest

from app.simulation.commercial.link_ends import links_that_end
from app.simulation.database import SimulationDatabases
from app.simulation.experiments import CAUTION, CLASSIFICATION
from app.simulation.purchases import SPLIT_SEEDS, PurchaseSet, Split, build_purchases
from app.simulation.reclaimrail import ReclaimRail
from app.simulation.resumable import order_free
from app.simulation.runner import no_network
from app.simulation.scoring import score_cases
from app.simulation.tools import Webhook
from app.simulation.world import World
from studies.purchase_grouping import study


@pytest.fixture(autouse=True)
def simulated_links_name_their_end() -> Iterator[None]:
    with links_that_end():
        yield


def test_only_the_purchase_number_is_removed_from_a_webhook() -> None:
    entity = {"id": "pay_1", "notes": {"purchase_id": "A", "for_payment": "x"}, "amount": 5}
    webhook = Webhook("evt", {"event": "e", "payload": {"payment": {"entity": entity}}})
    changed = study.without_number(webhook)
    assert changed.payment == entity | {"notes": {"for_payment": "x"}}
    assert (changed.event_id, changed.payload["event"]) == ("evt", "e")
    assert webhook.payment["notes"]["purchase_id"] == "A"


@pytest.mark.parametrize(
    "seed", ["scratch", *SPLIT_SEEDS[Split.FINAL], *SPLIT_SEEDS[Split.AFTER_AI]]
)
def test_only_the_ten_known_sets_can_be_played(seed: str) -> None:
    with pytest.raises(ValueError, match="known development"):
        study.purchases_of(study.ASSUMED, seed)


def test_the_stress_changes_only_where_an_own_retry_is_paid() -> None:
    seed = next(iter(study.SEEDS))
    before = study.purchases_of(study.ASSUMED, seed)
    after = study.purchases_of(study.STRESS, seed)
    for a, b in zip(before.purchases, after.purchases, strict=True):
        assert b == replace(a, hidden=replace(a.hidden, own_retry_new_order=True))


async def _play(purchases: PurchaseSet, grouped: bool) -> tuple[study.Studied, list[Any]]:
    option = CLASSIFICATION.candidate(CAUTION)
    server = os.environ["RECLAIMRAIL_DATABASE_URL"]
    with no_network():
        async with SimulationDatabases(server).ready() as databases, databases.engine() as engine:
            product = ReclaimRail(
                engine, purchases.seed, reminder=True, failure_policy=option.failure_policy
            )
            studied = study.Studied(product, grouped=grouped)
            return studied, await World(purchases).run(studied)


@pytest.mark.skipif("RECLAIMRAIL_DATABASE_URL" not in os.environ, reason="needs PostgreSQL")
def test_a_second_failed_order_is_one_case_with_the_number_and_two_without() -> None:
    whole = build_purchases("scratch-grouping", 6)
    first = whole.purchases[0]
    one = replace(
        first,
        checkout=replace(
            first.checkout,
            failed_at=600.0,
            contact_allowed=True,
            amount_minor=90_000,
            error_code="BAD_REQUEST_ERROR",
            error_reason="incorrect_pin",
        ),
        hidden=replace(
            first.hidden,
            late_success_after=None,
            own_retry_after=30.0,
            own_retry_new_order=True,
            own_retry_succeeds=False,
            gives_up_after=5000.0,
            returned_after=None,
        ),
    )
    alone = replace(whole, purchases=(one,))
    (with_, log_a), (without, log_b) = (
        asyncio.run(_play(alone, True)),
        asyncio.run(_play(alone, False)),
    )
    assert (len(with_.cases), len(without.cases)) == (1, 2)
    a, b = score_cases(alone, log_a)[0], score_cases(alone, log_b)[0]
    assert a.messages <= 2 and a.links == 1
    assert b.links == 2


@pytest.mark.skipif("RECLAIMRAIL_DATABASE_URL" not in os.environ, reason="needs PostgreSQL")
def test_customers_with_one_order_are_treated_exactly_the_same() -> None:
    whole = build_purchases("scratch-grouping", 6)
    single = replace(
        whole,
        purchases=tuple(
            replace(p, hidden=replace(p.hidden, own_retry_new_order=False)) for p in whole.purchases
        ),
    )
    (_, a), (_, b) = asyncio.run(_play(single, True)), asyncio.run(_play(single, False))
    assert order_free(a) == order_free(b)
