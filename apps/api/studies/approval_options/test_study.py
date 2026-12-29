"""The options change who answers and when, and nothing else. Made-up purchases in every run."""

import asyncio
import json
import os
from collections.abc import Iterator
from typing import Any

import pytest

from app.simulation.commercial.link_ends import links_that_end
from app.simulation.database import SimulationDatabases
from app.simulation.experiments import CAUTION, CLASSIFICATION
from app.simulation.purchases import SPLIT_SEEDS, Split, build_purchases
from app.simulation.reclaimrail import ReclaimRail
from app.simulation.resumable import order_free, unpack
from app.simulation.runner import no_network
from app.simulation.world import World
from studies.approval_options import study
from studies.approval_options.afterwards import different_sales

needs_database = pytest.mark.skipif(
    "RECLAIMRAIL_DATABASE_URL" not in os.environ, reason="needs PostgreSQL"
)


@pytest.fixture(autouse=True)
def simulated_links_name_their_end() -> Iterator[None]:
    with links_that_end():
        yield


@pytest.mark.parametrize(
    "seed", ["scratch", *SPLIT_SEEDS[Split.FINAL], *SPLIT_SEEDS[Split.AFTER_AI]]
)
def test_only_the_ten_known_sets_can_be_measured(seed: str) -> None:
    with pytest.raises(ValueError, match="known development"):
        study.purchases_of(seed)


def test_nothing_was_changed_after_the_declaration() -> None:
    saved = json.loads((study.HERE / "declared.json").read_text("utf-8"))
    assert saved == study.declaration()


def test_the_saved_results_follow_from_the_saved_logs() -> None:
    saved = json.loads((study.HERE / "results.json").read_text("utf-8"))
    runs = unpack(study.HERE / "logs.json.gz")["runs"]
    assert json.loads(json.dumps(study.results(runs))) == saved


def test_the_verdicts_and_what_they_hide() -> None:
    saved = json.loads((study.HERE / "results.json").read_text("utf-8"))["conditions"]
    verdicts = {
        (c, o[0]): arm["verdict"]
        for c, arms in saved.items()
        for o, arm in arms.items()
        if "verdict" in arm
    }
    assert {arm for arm, verdict in verdicts.items() if verdict == "better"} == {
        (study.FREE, "B"),
        (study.BUSY, "B"),
    }
    assert "not safe" not in verdicts.values()
    # Three of the four sales that B adds come from a message in the middle of the night.
    won = [
        s for s in different_sales() if (s["condition"], s["option"]) == (study.FREE, study.SMALL)
    ]
    assert [(sale["won"], sale["at_night"]) for sale in won] == [
        (True, False),
        (True, True),
        (True, True),
        (True, True),
    ]


async def _product(size: int) -> str:
    """The unchanged simulated product, as in all earlier runs."""
    rule = CLASSIFICATION.candidate(CAUTION)
    server, purchases = os.environ["RECLAIMRAIL_DATABASE_URL"], build_purchases("scratch", size)
    with no_network():
        async with SimulationDatabases(server).ready() as databases, databases.engine() as db:
            product = ReclaimRail(
                db, purchases.seed, reminder=True, failure_policy=rule.failure_policy
            )
            return order_free(await World(purchases).run(product))


def _play(condition: str, option: str, size: int) -> dict[str, Any]:
    server = os.environ["RECLAIMRAIL_DATABASE_URL"]
    return asyncio.run(study.play(condition, option, build_purchases("scratch", size), server))


@needs_database
def test_today_is_exactly_the_product_of_the_earlier_runs() -> None:
    assert _play(study.FREE, study.TODAY, 8)["outcome_sha256"] == asyncio.run(_product(8))


@needs_database
def test_an_expired_question_is_asked_again_once_and_never_renewed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(study, "MINUTES_BETWEEN_ANSWERS", 10**6)  # Nobody ever answers.
    done = _play(study.BUSY, study.AGAIN, 8)
    by_payment: dict[str, list[str]] = {}
    for event in done["events"]:
        by_payment.setdefault(event["payment"], []).append(event["what"])
    assert by_payment and done["problems"] == []
    for found in by_payment.values():
        assert found == ["asked", "expired", "asked_again", "asked", "expired"]
    assert not any(e["what"] == "person_worked" and e["task"] == "approval" for e in done["log"])


def test_an_early_answer_counts_only_for_the_same_facts() -> None:
    from uuid import uuid4

    product = object.__new__(study.Studied)
    product.option, product.events = study.EARLY, []
    product._changed = set()
    case, facts = (
        uuid4(),
        {"action.id": "a", "purchase.status": "open", "payment.p.state": "failed"},
    )

    def ask(**changed: str) -> study.Ask:
        given = {**facts, **changed}
        reasons = ("uncertain_failure",)
        return study.Ask(uuid4(), 0, case, "pay_1", reasons, False, given, 0.0, False)

    product._looked = {}
    assert not product._answered_without_a_person(ask(), 1.0)
    product._looked = {case: study._without_action(facts)}
    assert product._answered_without_a_person(ask(**{"action.id": "b"}), 1.0)
    assert not product._answered_without_a_person(ask(**{"payment.p.state": "captured"}), 1.0)
    assert not product._answered_without_a_person(ask(**{"order.o.registration": "new"}), 1.0)
