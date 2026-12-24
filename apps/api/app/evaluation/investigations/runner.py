"""Plays one case with one approach. The caller brings the model; nothing here can reach one.

Both approaches get the evidence in the same compact form and answer in the same form, and the
same check judges them. The investigator also may look further.
"""

from dataclasses import dataclass
from typing import Any, Final

from app.domain.investigation import InvestigationTurnAction, InvestigatorTurn
from app.domain.purchase_investigation.gaps import find_gaps
from app.evaluation.investigations.budget import CASE_ID, Lookup, compact, look
from app.evaluation.investigations.cases import NOW, Case
from app.evaluation.investigations.scoring import CaseScore, score
from app.integrations.investigator import EvidenceInvestigatorProvider
from app.integrations.purchase_investigation_task import ANSWER_NAME
from app.services.purchase_investigation_tools import PURCHASE_TOOL_NAMES, offered_tools
from app.services.recovery_investigator_service import build_observation, build_request

SINGLE_CALL: Final = "single_call"
WITH_TOOLS: Final = "with_tools"
MOST_LOOKUPS: Final = 4
MOST_TOKENS: Final = 12_000


@dataclass(frozen=True, slots=True)
class Played:
    score: CaseScore | None
    # Why there is no score.
    stopped: str | None
    requests: int
    tokens: int
    looked_up: tuple[str, ...]


def _named_by_gaps(case: Case) -> list[Lookup]:
    found = [
        (item.tool, dict[str, Any](item.arguments))
        for gap in find_gaps(case.facts)
        for item in gap.look_up
    ]
    return [item for i, item in enumerate(found) if item not in found[:i]]


def _everything(case: Case) -> list[Lookup]:
    """All lists with all pages, and the observations of every payment that a gap names."""
    pages: list[Lookup] = []
    for tool in offered_tools(case.facts):
        name = str(tool["name"])
        if name in PURCHASE_TOOL_NAMES and name != "get_payment_evidence":
            total = look(case.facts, (name, {})).payload["pages"]
            assert isinstance(total, int)
            pages += [(name, {"page": page}) for page in range(1, total + 1)]
    return pages + [item for item in _named_by_gaps(case) if item[0] == "get_payment_evidence"]


async def play(case: Case, approach: str, provider: EvidenceInvestigatorProvider) -> Played:
    facts, gaps = case.facts, find_gaps(case.facts)
    shown: set[str] = set()
    ready = []
    single = approach == SINGLE_CALL
    for number, lookup in enumerate(_everything(case) if single else _named_by_gaps(case), 1):
        seen = look(facts, lookup)
        shown |= set(seen.evidence_ids)
        ready.append(compact(build_observation(number, seen, gaps, shown)))
    observations: list[dict[str, object]] = []
    looked_up: list[str] = []
    used = requests = 0

    def stop(reason: str) -> Played:
        return Played(None, reason, requests, used, tuple(looked_up))

    while True:
        request = build_request(
            facts,
            gaps,
            case={"id": str(CASE_ID), "version": 1, "evidence_cutoff_at": NOW.isoformat()},
            conversation_id=f"{approach}-{case.name}",
            tools=[t for t in offered_tools(facts) if t["name"] in PURCHASE_TOOL_NAMES],
            observations=list(observations),
            tool_calls_left=0 if single else MOST_LOOKUPS - len(looked_up),
            tokens_left=MOST_TOKENS - used,
        )
        request["evidence_already_read"] = ready
        if single or len(looked_up) == MOST_LOOKUPS:
            request["_evaluation_forced_function_names"] = (ANSWER_NAME,)
        requests += 1
        response = await provider.next_turn(request)
        used += (response.input_token_count or 0) + (response.output_token_count or 0)
        if used > MOST_TOKENS:
            return stop("token_budget_exhausted")
        turn = InvestigatorTurn.model_validate(response.turn)
        if turn.action is not InvestigationTurnAction.CALL_TOOL:
            result = score(case, approach, turn, shown=shown)
            return Played(result, None, requests, used, tuple(looked_up))
        arguments = {k: v for k, v in (turn.tool_arguments or {}).items() if k != "case_id"}
        if single or len(looked_up) == MOST_LOOKUPS or turn.tool_name not in PURCHASE_TOOL_NAMES:
            return stop("lookup_not_allowed")
        observation = look(facts, (str(turn.tool_name), arguments))
        shown |= set(observation.evidence_ids)
        looked_up.append(str(turn.tool_name))
        observations.append(build_observation(len(looked_up), observation, gaps, shown))
