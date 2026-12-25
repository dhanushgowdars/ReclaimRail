"""Does the compact form of evidence still say the same? Checked before the product may use it.

The pilot measured it with these six cases. The product uses it only where ``shorten`` has proved
that nothing is lost; ``test_focused_investigation.py`` checks that with new cases.
"""

from typing import Any

import pytest

from app.domain.purchase_investigation.facts import SourcedIncidentRecord
from app.domain.purchase_investigation.gaps import find_gaps
from app.evaluation.investigations.budget import CASE_ID, compact, look, tokens
from app.evaluation.investigations.cases import NOW, Case, pilot_cases
from app.evaluation.investigations.runner import _everything
from app.integrations.purchase_investigation_task import PURCHASE_INVESTIGATION_TASK
from app.services.purchase_investigation_tools import offered_tools
from app.services.recovery_investigator_service import build_observation, build_request

CASES = {case.name: case for case in pilot_cases()}


def results(case: Case) -> list[dict[str, Any]]:
    """Every page of every list, and every payment that a gap names."""
    gaps, shown = find_gaps(case.facts), set[str]()
    found = []
    for number, lookup in enumerate(_everything(case), 1):
        seen = look(case.facts, lookup)
        shown |= set(seen.evidence_ids)
        found.append(build_observation(number, seen, gaps, shown))
    return found


def filled(item: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in item.items() if value is not None}


@pytest.mark.parametrize("name", CASES)
def test_every_value_can_be_read_back_from_the_table(name: str) -> None:
    for result in results(CASES[name]):
        small = compact(result)
        rows = [dict(zip(small["columns"], row, strict=True)) for row in small["rows"]]
        items = result["payload"].get("items", [])

        assert [filled(row) for row in rows] == [filled(item) for item in items]
        rest = {key: value for key, value in result["payload"].items() if key != "items"}
        assert {key: small[key] for key in rest} == rest
        assert (small["tool"], small["outcome"]) == (result["tool"], result["outcome"])


@pytest.mark.parametrize("name", CASES)
def test_an_empty_cell_never_has_two_meanings(name: str) -> None:
    """A table cannot tell "not given" from "empty", so one column may only use one of them."""
    for result in results(CASES[name]):
        items = result["payload"].get("items", [])
        for column in {key for item in items for key in item}:
            left_out = any(column not in item for item in items)
            empty = any(column in item and item[column] is None for item in items)
            assert not (left_out and empty), (result["tool"], column)


@pytest.mark.parametrize("name", CASES)
def test_every_evidence_id_that_may_be_cited_is_still_shown(name: str) -> None:
    for result in results(CASES[name]):
        assert all(repr(item)[1:-1] in str(compact(result)) for item in result["evidence_ids"])


@pytest.mark.parametrize("name", CASES)
def test_what_must_be_said_is_in_the_first_message(name: str) -> None:
    """The table names a gap only. Whether it must be said has to be somewhere else."""
    case = CASES[name]
    first = str(
        PURCHASE_INVESTIGATION_TASK.first_message(
            build_request(
                case.facts,
                find_gaps(case.facts),
                case={"id": str(CASE_ID), "version": 1, "evidence_cutoff_at": NOW.isoformat()},
                conversation_id=name,
                tools=offered_tools(case.facts),
                observations=[],
                tool_calls_left=8,
                tokens_left=12_000,
            )
        )
    )
    for result in results(case):
        assert compact(result)["gaps_left"] == [gap["gap"] for gap in result["gaps_left"]]
        assert all(gap["gap"] in first for gap in result["gaps_left"])


def test_the_table_is_smaller_for_long_lists() -> None:
    longest = max((result for case in CASES.values() for result in results(case)), key=tokens)
    assert tokens(compact(longest)) < 0.7 * tokens(longest)


def test_the_frozen_cases_do_not_get_the_newer_source_field() -> None:
    """The product also says where an outage comes from. The frozen pilot stays as it was."""
    case = CASES["outage_with_old_evidence"]
    items = look(case.facts, ("get_provider_incidents", {})).payload["items"]
    assert isinstance(items, list) and items
    assert all("source" not in item for item in items)
    assert SourcedIncidentRecord("i", "global", "all", "INR", "high", "open", True, NOW, NOW).source
