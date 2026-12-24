"""How many tokens an investigation needs and where they go, measured without any provider.

Sizes are estimated as one token for four characters of the JSON that would be sent. The count of
a provider can differ, so budgets are planned with a margin.
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final
from uuid import UUID

from app.domain.investigation import InvestigationToolObservation
from app.domain.purchase_investigation.facts import PurchaseFacts
from app.domain.purchase_investigation.gaps import find_gaps
from app.evaluation.investigations.cases import NOW, Case
from app.integrations.groq.evidence_investigator import _tools
from app.integrations.purchase_investigation_task import PURCHASE_INVESTIGATION_TASK
from app.services.purchase_investigation_tools import (
    PURCHASE_TOOL_NAMES,
    offered_tools,
    run_purchase_tool,
)
from app.services.recovery_investigation_tools import parse_tool_arguments
from app.services.recovery_investigator_service import build_observation, build_request

CASE_ID: Final = UUID("e0000000-0000-4000-8000-000000000001")
# A long answer with three steps and their reasons, and the thinking of the model before it.
ANSWER_TOKENS: Final = 900
CALL_TOKENS: Final = 150

Lookup = tuple[str, dict[str, Any]]


def tokens(value: object) -> int:
    return len(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)) // 4


def lookups(case: Case) -> list[Lookup]:
    """What the gaps point to, plus what this case needs. Each once."""
    wanted: list[Lookup] = [
        (item.tool, dict(item.arguments)) for gap in find_gaps(case.facts) for item in gap.look_up
    ]
    wanted += [(tool, dict(arguments)) for tool, arguments in case.needed_lookups]
    return [item for i, item in enumerate(wanted) if item not in wanted[:i]]


def look(facts: PurchaseFacts, lookup: Lookup, at: datetime = NOW) -> InvestigationToolObservation:
    tool, arguments = lookup
    parsed = parse_tool_arguments(tool, {"case_id": str(CASE_ID), **arguments})
    return run_purchase_tool(facts, tool_name=tool, arguments=parsed, started_at=at)  # type: ignore[arg-type]


def compact(observation: dict[str, Any]) -> dict[str, Any]:
    """The same result with every column name once and no evidence ID twice."""
    payload = dict(observation["payload"])
    items = payload.pop("items", [])
    columns = list(dict.fromkeys(key for item in items for key in item))
    return {
        "tool": observation["tool"],
        "outcome": observation["outcome"],
        **payload,
        "columns": columns,
        "rows": [[item.get(key) for key in columns] for item in items],
        # Only the names. What must be said is in the first message already.
        "gaps_left": [gap["gap"] for gap in observation["gaps_left"]],
    }


@dataclass(frozen=True, slots=True)
class Size:
    case: str
    lookups: int
    requests: int
    # Everything that is sent, over all requests, and the answers.
    total: int
    declarations: int
    # Parts of earlier requests that are sent again.
    repeated: int
    largest_result: int


def _overview(case: Case, tools: Sequence[dict[str, object]]) -> dict[str, object]:
    return PURCHASE_INVESTIGATION_TASK.first_message(
        build_request(
            case.facts,
            find_gaps(case.facts),
            case={"id": str(CASE_ID), "version": 1, "evidence_cutoff_at": NOW.isoformat()},
            conversation_id=case.name,
            tools=tools,
            observations=[],
            tool_calls_left=8,
            tokens_left=12_000,
        )
    )


def measure(
    case: Case,
    *,
    only_purchase_tools: bool = False,
    compact_results: bool = False,
    gaps_answered_first: bool = False,
    single_call: bool = False,
) -> Size:
    """``gaps_answered_first``: our code does the lookups that the gaps name, before turn one."""
    offered = offered_tools(case.facts)
    if only_purchase_tools or single_call:
        offered = tuple(tool for tool in offered if tool["name"] in PURCHASE_TOOL_NAMES)
    declared = _tools({"tools": offered}, PURCHASE_INVESTIGATION_TASK)
    if single_call:
        declared = declared[-1:]
    gaps, shown = find_gaps(case.facts), set[str]()
    results = []
    todo = lookups(case)
    for number, lookup in enumerate(todo, start=1):
        seen = look(case.facts, lookup)
        shown |= set(seen.evidence_ids)
        result = build_observation(number, seen, gaps, shown)
        results.append(tokens(compact(result) if compact_results else result))
    fixed = tokens(PURCHASE_INVESTIGATION_TASK.instruction) + tokens(_overview(case, offered))
    declarations = tokens(declared)
    named = {(item.tool, item.arguments) for gap in gaps for item in gap.look_up}
    first = (
        len(todo)
        if single_call
        else sum((tool, tuple(given.items())) in named for tool, given in todo)
        if gaps_answered_first
        else 0
    )
    turns = [declarations + fixed + sum(results[:first])]
    for size in results[first:]:
        turns.append(turns[-1] + size + CALL_TOKENS)
    sent = sum(turns)
    once = turns[-1]
    return Size(
        case=case.name,
        lookups=len(todo),
        requests=len(turns),
        total=sent + CALL_TOKENS * (len(turns) - 1) + ANSWER_TOKENS,
        declarations=declarations * len(turns),
        repeated=sent - once,
        largest_result=max(results, default=0),
    )
