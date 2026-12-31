"""The search over more wider stories, and the same stories with a product broken on purpose.

Copy this file into apps/api/tests as test_search.py and run it there with pytest. Nothing here runs
in CI. The database is a local one, and Razorpay is simulated.

SEEDS=2000-2100  which stories
OUT=counts.json  where the counts go
FAULT=stop       optional, one of the names in FAULTS
"""

import json
import os
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import app.services.collect_guard_service as guard
import app.services.recovery_outcome_batch as outcomes
import pytest
import tests.test_wider_random_stories_integration as stories
from tests.test_wider_random_stories_integration import begin, come_to_an_end, play, shop

__all__ = ["shop"]
FIRST, BEHIND = map(int, os.environ["SEEDS"].split("-"))
COUNTS: Counter[str] = Counter()
judge = guard.judge


async def nothing(*_: Any, **__: Any) -> Any:
    return 0


def blind_for(**hidden: Any) -> Callable[..., Any]:
    return lambda facts, action, **more: judge(replace(facts, **hidden), action, **more)


def blind_for_payments(facts: Any, action: Any, **more: Any) -> Any:
    paid = {"captured", "refunded", "partially_refunded"}
    failed = tuple(item for item in facts.payments if str(item.status.value) not in paid)
    return judge(replace(facts, marked_paid=False, payments=failed), action, **more)


# What is replaced, and by what. The stories have to notice each one.
FAULTS: dict[str, tuple[tuple[Any, str, Any], ...]] = {
    "stop": ((guard, "judge", blind_for(asked_to_stop=False, contact_refusal=None)),),
    "ended": ((guard, "judge", blind_for(shop_stop=None)),),
    "guard_paid": ((guard, "judge", blind_for_payments),),
    "refunds": (
        (stories, "settle_recovery_refunds", nothing),
        (outcomes, "settle_recovery_refunds", nothing),
    ),
    "endings": ((stories, "withdraw_reported_recoveries", nothing),),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("seed", range(FIRST, BEHIND))
async def test_story(shop: Any, seed: int, monkeypatch: pytest.MonkeyPatch) -> None:
    for place, name, fault in FAULTS.get(os.environ.get("FAULT", ""), ()):
        monkeypatch.setattr(place, name, fault)
    story = await begin(shop, seed)
    try:
        await play(story)
        await come_to_an_end(story)
        story.happened["stories that came to their end"] += 1
    except BaseException:
        print("\n".join(story.log), story.closed, story.books.made, story.books.refunds, sep="\n")
        raise
    finally:
        COUNTS.update(story.happened)
        Path(os.environ["OUT"]).write_text(json.dumps(COUNTS, indent=1), encoding="utf-8")
