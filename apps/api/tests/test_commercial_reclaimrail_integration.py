"""The real ReclaimRail services inside the commercial world, on a throwaway database."""

import asyncio
from typing import Any

import pytest

from app.core.config import get_settings
from app.simulation.commercial.assumptions import DEFAULTS, CommercialAssumptions, changed
from app.simulation.commercial.purchases import DAY, build_commercial
from app.simulation.commercial.runner import play_all_historical
from app.simulation.commercial.scoring import score_cases, total


def database_url() -> str:
    url = get_settings().database_url
    if url is None:
        pytest.skip("PostgreSQL is not configured")
    return url.get_secret_value()


def play_all(*worlds: CommercialAssumptions) -> list[tuple[Any, dict[str, float]]]:
    runs = [(build_commercial("m2-real-services", 14, a), a) for a in worlds]
    played = asyncio.run(play_all_historical(runs, database_url()))
    found = []
    for (purchases, a), (log, problems) in zip(runs, played, strict=True):
        assert problems == []
        assert not [entry for entry in log if entry["what"] == "approach_error"]
        found.append((log, total(score_cases(purchases, log, a))))
    return found


def test_real_services_share_the_world_and_the_person_with_everybody() -> None:
    many = {"pays_first_try": 0.0, "fails": 1.0, "abandons": 0.0, "contact_allowed": 1.0}
    no_trouble = {"create_answer_lost": 0.0, "create_request_lost": 0.0}
    usual, refused, silent = play_all(
        changed({**many, **no_trouble, "person_refuses": 0.0, "person_never_answers": 0.0}),
        changed({**many, **no_trouble, "person_refuses": 1.0, "person_never_answers": 0.0}),
        changed({**many, **no_trouble, "person_never_answers": 1.0}),
    )

    log, found = usual
    assert found["messages"] > 0 and found["approvals_asked"] > 0
    sent = [entry for entry in log if entry["what"] == "message_sent"]
    assert {entry["route"] for entry in sent} == {"payment_link"}
    # The hours of the product hold here too, for the first message and for the reminder.
    assert all(9 * 60 <= entry["at"] % DAY < 21 * 60 for entry in sent)
    # The shared person books each task once.
    assert found["approvals_asked"] == sum(
        entry["what"] == "person_worked" and entry["task"] == "approval" for entry in log
    )

    assert refused[1]["approvals_refused"] == refused[1]["approvals_asked"] > 0
    assert refused[1]["messages"] < found["messages"]
    assert silent[1]["approvals_without_answer"] == silent[1]["approvals_asked"] > 0
    assert silent[1]["person_minutes"] < found["person_minutes"]
    assert DEFAULTS.person_refuses == 0.10
