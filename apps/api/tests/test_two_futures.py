"""What the comparison of recovery approaches serves, against the published tables."""

import gzip
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.evaluation import two_futures
from app.evaluation.two_futures import Order, Result, Rival
from app.main import app
from app.simulation import resumable
from app.simulation.experiments import CAUTION

TOKEN = {"X-ReclaimRail-Reviewer-Token": "reviewer-secret"}
ROOT = "/recovery/two-futures"
SAVED_AS = {
    "simple_rules": "Simple rules, 180 min",
    "basic_agent": "Basic agent",
    "do_nothing": "Do nothing",
}


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    yield TestClient(app)


def get(client: TestClient, path: str = "", **params: Any) -> Any:
    answer = client.get(ROOT + path, params=params, headers=TOKEN)
    assert answer.status_code == 200, answer.text
    return answer.json()


def published(name: str) -> Any:
    return json.loads((resumable.RESULTS / name / "results.json").read_text())


def test_the_totals_are_the_published_ones(client: TestClient) -> None:
    body = get(client)
    totals = {item["approach"]: item["totals"] for item in body["approaches"]}
    saved = published("timing")["candidates"]
    for rival, name in SAVED_AS.items():
        assert totals[rival] == saved[name]["all_sets"]
    ours = published("classification")["secondary"]
    nothing = next(c for c in body["comparisons"] if c["against"] == "do_nothing")
    assert nothing["difference_minor"] == ours["approaches"][CAUTION]["better_than_nothing_minor"]
    assert totals["reclaimrail"]["paid"] == 477


def test_the_comparison_that_reclaimrail_loses_is_the_default(client: TestClient) -> None:
    body = get(client)
    assert body["relevant_baseline"] == "simple_rules"
    against = {item["against"]: item for item in body["comparisons"]}
    for rival in ("simple_rules", "basic_agent"):
        assert against[rival]["difference_minor"] < 0
    counts = against["simple_rules"]["scenarios"]
    assert counts == {"all": 1200, "better": 153, "worse": 481, "equal": 566}
    assert body["reclaimrail_waited_without_need"] > 0


@pytest.mark.parametrize("rival", list(Rival))
def test_every_scenario_is_served_and_they_add_up(client: TestClient, rival: Rival) -> None:
    whole = next(c for c in get(client)["comparisons"] if c["against"] == rival)
    found: list[Any] = []
    for offset in range(0, 1200, 200):
        page = get(client, "/scenarios", against=rival.value, offset=offset, limit=200)
        found += page["scenarios"]
    assert len({item["scenario_id"] for item in found}) == len(found) == 1200
    assert sum(item["difference_minor"] for item in found) == whole["difference_minor"]
    for result in Result:
        filtered = get(client, "/scenarios", against=rival.value, result=result.value, limit=1)
        assert filtered["matching"] == whole["scenarios"][result.value]
        # A filter never hides how the whole comparison went.
        assert filtered["all_scenarios"] == whole["scenarios"]


@pytest.mark.parametrize("order", [Order.WORST_FIRST, Order.BEST_FIRST])
def test_one_scenario_shows_two_futures_and_why_they_differ(
    client: TestClient, order: Order
) -> None:
    head = get(client, "/scenarios", order=order.value, limit=1)["scenarios"][0]
    body = get(client, f"/scenarios/{head['scenario_id']}")
    assert (head["difference_minor"] < 0) == (order is Order.WORST_FIRST)
    ours, theirs = body["futures"]
    assert (ours["approach"], theirs["approach"]) == ("reclaimrail", "simple_rules")
    # The same failure starts both.
    assert ours["timeline"][0] == theirs["timeline"][0]
    assert ours["timeline"][0]["event"] == "payment_failed"
    assert ours["net_minor"] - theirs["net_minor"] == body["difference"]["net_minor"]
    assert sum(body["difference"]["parts_minor"].values()) == head["difference_minor"]
    for side in (ours, theirs):
        assert side["net_minor"] == side["outcome"]["kept_minor"] - sum(
            side["costs_minor"].values()
        )
        assert side["messages"]["sent"] == sum(
            event["event"] == "message_sent" for event in side["timeline"]
        )
        assert side["decisions"][0]["basis"] == "rule_of_the_approach"
    assert head["why"] in body["difference"]["reasons"][0]


def test_a_needless_wait_says_so(client: TestClient) -> None:
    page = get(client, "/scenarios", waited_without_need=True, result="worse", limit=200)
    assert page["scenarios"]
    for head in page["scenarios"][:5]:
        body = get(client, f"/scenarios/{head['scenario_id']}")
        assert body["known_only_to_the_simulation"]["first_payment_succeeds_after_minutes"] is None
        assert body["futures"][0]["decisions"][0]["decision"] == "wait_24_hours"
        assert (
            "ReclaimRail waited for a late payment that never came."
            in (body["difference"]["reasons"])
        )


def test_doing_nothing_is_not_blamed_on_a_timer(client: TestClient) -> None:
    found = get(client, "/scenarios", against="do_nothing", result="better", limit=200)
    reasons = {item["why"] for item in found["scenarios"] if item["why"] is not None}
    assert "this approach never writes to a customer" in reasons
    assert not any("wait" in reason for reason in reasons)


def test_every_answer_says_that_it_is_a_simulation(client: TestClient) -> None:
    for path in ("", "/scenarios", "/scenarios/timing-2026-12-01:0"):
        body = get(client, path)
        assert body["label"] == "SIMULATION"
        said = " ".join(body["not_claimed"])
        assert (
            "not Razorpay Test Mode evidence" in said and "No side of a scenario happened" in said
        )


def test_nobody_reads_it_without_the_token_and_unknown_ones_are_not_found(
    client: TestClient,
) -> None:
    for path in ("", "/scenarios", "/scenarios/timing-2026-12-01:0"):
        assert client.get(ROOT + path).status_code == 401
        assert client.post(ROOT + path, headers=TOKEN).status_code == 405
    # The protected evaluation is not among them.
    for unknown in ("nothing", "final-2026-12-a:0", "timing-2026-12-01:5000"):
        assert client.get(f"{ROOT}/scenarios/{unknown}", headers=TOKEN).status_code == 404


@pytest.mark.parametrize("damage", ["changed", "missing", "no_file_at_all"])
def test_a_changed_file_is_not_served(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, damage: str
) -> None:
    file = tmp_path / "two_futures.json.gz"
    if damage == "changed":
        content = json.loads(gzip.decompress(two_futures.SAVED.read_bytes()))
        # One loss made into a win.
        content["overview"]["comparisons"][0]["difference_minor"] *= -1
        file.write_bytes(gzip.compress(json.dumps(content).encode()))
    elif damage == "no_file_at_all":
        file.write_bytes(b"not a file")
    two_futures.load_comparison.cache_clear()
    monkeypatch.setattr(two_futures, "SAVED", file)
    try:
        answer = client.get(ROOT, headers=TOKEN)
        assert answer.status_code == 503 and "/" not in answer.json()["detail"]
    finally:
        monkeypatch.undo()
        two_futures.load_comparison.cache_clear()
    assert client.get(ROOT, headers=TOKEN).status_code == 200
