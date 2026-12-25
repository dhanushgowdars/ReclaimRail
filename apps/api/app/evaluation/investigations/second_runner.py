"""Plays one case of the second pilot. The caller brings the model; nothing here can reach one.

It asks as the product asks since the correction: ``FOCUSED`` reads first, writes the request and
fills in the subjects. The single call gets the same form, the same connections of the rules and
all the evidence at once, and may look nothing up.
"""

from dataclasses import dataclass
from typing import Any, Final

from app.domain.investigation import InvestigationTurnAction, InvestigatorTurn
from app.domain.purchase_investigation.facts import PurchaseFacts
from app.domain.purchase_investigation.gaps import EVIDENCE
from app.evaluation.investigations.budget import CASE_ID, Lookup, look
from app.evaluation.investigations.cases import NOW
from app.evaluation.investigations.runner import MOST_TOKENS, SINGLE_CALL
from app.evaluation.investigations.second_cases import SecondCase
from app.evaluation.investigations.second_scoring import SecondScore, second_score
from app.integrations.investigator import EvidenceInvestigatorProvider
from app.services.focused_investigation import FOCUSED
from app.services.purchase_investigation_tools import PURCHASE_TOOL_NAMES, offered_tools
from app.services.recovery_investigator_service import _Purchase

# One less than in the first pilot, so that every reading, the check of the connection and five
# repeats after a failure of the network stay within 36 requests.
MOST_LOOKUPS: Final = 3
# As in the product: eight lookups together, and code leaves two of them to the model.
PRODUCT_LOOKUPS: Final = 8


@dataclass(frozen=True, slots=True)
class SecondPlayed:
    score: SecondScore | None
    stopped: str | None
    requests: int
    tokens: int
    looked_up: tuple[str, ...]
    shown: frozenset[str]


def _everything(facts: PurchaseFacts, needed: list[Lookup]) -> list[Lookup]:
    """All pages of all lists, and the observations of every payment that code reads first."""
    pages: list[Lookup] = []
    for tool in offered_tools(facts):
        name = str(tool["name"])
        if name in PURCHASE_TOOL_NAMES and name != EVIDENCE:
            total = look(facts, (name, {})).payload["pages"]
            assert isinstance(total, int)
            pages += [(name, {"page": page}) for page in range(1, total + 1)]
    return pages + [item for item in needed if item[0] == EVIDENCE]


async def play_second(
    case: SecondCase, approach: str, provider: EvidenceInvestigatorProvider
) -> SecondPlayed:
    facts, single = case.facts, approach == SINGLE_CALL
    purchase = _Purchase.of(facts)
    shown: set[str] = set()

    def read(number: int, lookup: Lookup) -> dict[str, object]:
        seen = look(facts, lookup)
        shown.update(seen.evidence_ids)
        return FOCUSED.observation(number, seen, purchase.gaps, shown)

    needed: list[Lookup] = [
        (item.tool, dict[str, Any](item.arguments))
        for item in FOCUSED.read_first(purchase, most=PRODUCT_LOOKUPS - 1)
    ]
    first = _everything(facts, needed) if single else needed
    already_read = [read(number, item) for number, item in enumerate(first, start=1)]
    # The answer is forced below when nothing may be looked up. The adapter wants a tool list.
    tools = [
        tool
        for tool in (offered_tools(facts) if single else FOCUSED.tools(facts, already_read))
        if tool["name"] in PURCHASE_TOOL_NAMES
    ]
    offered = {str(tool["name"]) for tool in tools}
    allowed = 0 if single else MOST_LOOKUPS
    observations: list[dict[str, object]] = []
    looked_up: list[str] = []
    used = requests = 0

    def ended(score: SecondScore | None, stopped: str | None) -> SecondPlayed:
        return SecondPlayed(score, stopped, requests, used, tuple(looked_up), frozenset(shown))

    while True:
        request = FOCUSED.request(
            purchase,
            already_read=already_read,
            case={"id": str(CASE_ID), "evidence_cutoff_at": NOW.isoformat()},
            conversation_id=f"{approach}-{case.name}",
            tools=tools,
            observations=list(observations),
            tool_calls_left=allowed - len(looked_up),
            tokens_left=MOST_TOKENS - used,
        )
        if request is None:
            return ended(None, "token_budget_exhausted")
        forced = "_evaluation_forced_function_names" in request
        requests += 1
        response = await provider.next_turn(request)
        used += (response.input_token_count or 0) + (response.output_token_count or 0)
        if used > MOST_TOKENS:
            return ended(None, "token_budget_exhausted")
        turn = InvestigatorTurn.model_validate(response.turn)
        if turn.action is not InvestigationTurnAction.CALL_TOOL:
            turn = FOCUSED.answered(turn, facts, shown=shown)
            return ended(second_score(case, approach, turn, shown=shown), None)
        name = str(turn.tool_name)
        if forced or name not in offered:
            return ended(None, "lookup_not_allowed")
        arguments = {k: v for k, v in (turn.tool_arguments or {}).items() if k != "case_id"}
        looked_up.append(name)
        observations.append(read(len(already_read) + len(looked_up), (name, arguments)))
