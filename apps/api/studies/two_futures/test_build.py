"""The saved comparison follows from the saved logs, purchase by purchase."""

import gzip
import json
from typing import Any

import pytest

from app.evaluation.two_futures import SAVED, SAVED_SHA256, Rival, content_digest
from app.simulation.experiments import CAUTION, CLASSIFICATION, TIMING
from app.simulation.purchases import build_purchases
from app.simulation.scoring import score_cases, total
from studies.two_futures import build
from studies.two_futures.build import load_evidence


def test_the_saved_file_is_what_the_logs_say() -> None:
    saved = json.loads(gzip.decompress(SAVED.read_bytes()))
    assert content_digest(saved) == SAVED_SHA256
    assert build.build() == saved


def test_both_sides_have_the_same_purchase_and_their_own_log() -> None:
    evidence = load_evidence()
    for seed, size in list(CLASSIFICATION.seeds.items())[:2]:
        drawn = build_purchases(seed, size)
        ours, _ = build._runs(CLASSIFICATION, {CAUTION})
        theirs, _ = build._runs(TIMING, {"Simple rules, 180 min"})
        for name, runs, side in (
            (CAUTION, ours, evidence.ours),
            ("Simple rules, 180 min", theirs, evidence.rivals[Rival.SIMPLE_RULES]),
        ):
            log = runs[name, seed]["log"]
            for score in score_cases(drawn, log):
                key = build.scenario_id(seed, score.purchase)
                assert side.scores[key] == score
                assert list(side.events[key]) == [
                    event for event in log if event["purchase"] == score.purchase
                ]


def test_the_totals_of_the_whole_table_are_sums_of_its_lines() -> None:
    evidence = load_evidence()
    ours = total(evidence.ours.scores.values())
    theirs = total(evidence.rivals[Rival.SIMPLE_RULES].scores.values())
    lines = evidence.lines[Rival.SIMPLE_RULES].values()
    assert sum(line.net_minor for line in lines) == ours.net_minor - theirs.net_minor


def test_nothing_is_built_from_a_changed_log(monkeypatch: pytest.MonkeyPatch) -> None:
    real = build.unpack

    def changed(path: Any) -> Any:
        logs = real(path)
        for run in logs["runs"]:
            if run["candidate"] == CAUTION:
                run["log"] = run["log"][1:]
        return logs

    load_evidence.cache_clear()
    monkeypatch.setattr(build, "unpack", changed)
    try:
        with pytest.raises(build.TwoFuturesError, match="was changed"):
            load_evidence()
    finally:
        load_evidence.cache_clear()
