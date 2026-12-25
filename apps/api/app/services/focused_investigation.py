"""Version 2 of asking a model about a purchase: less to read, less to repeat, one clear task.

Code reads the required evidence first and shows it once, in a short form that is proven to say
the same. What rules have connected is given, so the model works on what is left. Only lookups
that can still show something new are offered. The budget of 12,000 tokens stays: when another
lookup would not leave room for an answer, the answer is asked for, and when not even that fits,
no request is made.
"""

from collections.abc import Collection, Sequence
from typing import Any, Final

from app.domain.investigation import InvestigationToolObservation, InvestigatorTurn
from app.domain.purchase_investigation.connections import ConnectionKind, EvidenceConnection
from app.domain.purchase_investigation.facts import ORDER_VISIBILITY, PurchaseFacts
from app.domain.purchase_investigation.gaps import (
    APPROVALS,
    EVIDENCE,
    INCIDENTS,
    ORDERS,
    PAYMENTS,
    SHOWN_GAPS,
    STATEMENTS,
    EvidenceGap,
    Lookup,
)
from app.domain.purchase_investigation.subjects import fill_in_subjects
from app.integrations.focused_investigation_task import (
    FOCUSED_INVESTIGATION_TASK,
    FOCUSED_PROMPT_VERSION,
)
from app.services.compact_evidence import shorten, tokens
from app.services.purchase_investigation_tools import PURCHASE_TOOL_NAMES, offered_tools
from app.services.recovery_investigator_service import (
    WholePurchaseMethod,
    _Purchase,
    build_observation,
)

# Room for the thinking of the model and an answer of the greatest allowed length.
ANSWER_TOKENS: Final = 1_800
CALL_TOKENS: Final = 300
# The model keeps at least so many lookups of the eight.
LOOKUPS_FOR_THE_MODEL: Final = 2
_CONNECTED_IN: Final = {
    ConnectionKind.OUTAGE_AND_OPEN_PAYMENT: INCIDENTS,
    ConnectionKind.APPROVAL_OLDER_THAN_PAYMENT: APPROVALS,
    ConnectionKind.CLAIM_AGAINST_NAMED_PAYMENT: STATEMENTS,
    ConnectionKind.CLAIM_AND_UNCHECKED_ORDER: ORDERS,
}


def required_lookups(
    gaps: Sequence[EvidenceGap], connections: Sequence[EvidenceConnection]
) -> tuple[Lookup, ...]:
    """The payments always, then what the open questions and the connections rest on."""
    wanted = [Lookup(PAYMENTS), *(item for gap in gaps for item in gap.look_up)]
    wanted += [Lookup(_CONNECTED_IN[x.kind]) for x in connections if x.kind in _CONNECTED_IN]
    return tuple(dict.fromkeys(wanted))


def _without_repeats(results: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """A payment that stands in the list of payments is not written out a second time."""
    listed = [
        dict(zip(item["columns"], row, strict=True))
        for item in results
        if item["tool"] == PAYMENTS and "rows" in item
        for row in item["rows"]
    ]
    shown = [{key: value for key, value in row.items() if value is not None} for row in listed]
    slim = []
    for item in results:
        payment = item.get("payment")
        if isinstance(payment, dict):
            stored = {key: value for key, value in payment.items() if value is not None}
            if stored in shown:
                item = item | {"payment": f"{payment['payment_id']}, see {PAYMENTS}"}
        slim.append({key: value for key, value in item.items() if key != "gaps_left"})
    return slim


def _pages(result: dict[str, Any]) -> object:
    """The long form keeps its payload apart."""
    return result.get("payload", result).get("pages")


def _for_model(connection: EvidenceConnection) -> dict[str, object]:
    """Without the steps it speaks for: the recommendation has to be the model's own."""
    return {
        "kind": connection.kind.value,
        "statement": connection.statement,
        "evidence_ids": list(connection.evidence_ids),
        "uncertainty": [item.value for item in connection.uncertainty],
    }


class FocusedMethod(WholePurchaseMethod):
    prompt_version = FOCUSED_PROMPT_VERSION

    def read_first(self, purchase: _Purchase, *, most: int) -> tuple[Lookup, ...]:
        lookups = required_lookups(purchase.gaps, purchase.connections)
        return lookups[: max(1, most + 1 - LOOKUPS_FOR_THE_MODEL)]

    def tools(
        self, facts: PurchaseFacts, already_read: Sequence[dict[str, object]]
    ) -> tuple[dict[str, object], ...]:
        """Not the lists that were read completely, and no tool that shows the same again."""
        complete = {
            item["tool"] for item in already_read if item["tool"] != EVIDENCE and _pages(item) == 1
        }
        keep = PURCHASE_TOOL_NAMES | {"get_route_health"}
        return tuple(
            tool
            for tool in offered_tools(facts)
            if tool["name"] in keep and tool["name"] not in complete
        )

    def observation(
        self,
        sequence: int,
        seen: InvestigationToolObservation,
        gaps: Sequence[EvidenceGap],
        shown: set[str],
    ) -> dict[str, object]:
        return shorten(build_observation(sequence, seen, gaps, shown))

    def request(
        self,
        purchase: _Purchase,
        *,
        already_read: Sequence[dict[str, object]],
        case: dict[str, object],
        conversation_id: str,
        tools: Sequence[dict[str, object]],
        observations: Sequence[dict[str, object]],
        tool_calls_left: int,
        tokens_left: int,
    ) -> dict[str, object] | None:
        facts = purchase.facts
        request: dict[str, object] = {
            "conversation_id": conversation_id,
            "case": {"id": case["id"], "evidence_from": case["evidence_cutoff_at"]},
            "purchase": {
                "known_orders": len(facts.orders),
                "known_payments": len(facts.payments),
                "order_visibility": ORDER_VISIBILITY,
            },
            "connections": [_for_model(item) for item in purchase.connections[:SHOWN_GAPS]],
            "open_questions": [
                {
                    "gap": gap.key,
                    "question": gap.question,
                    "must_be_reported_unresolved": gap.must_be_said,
                }
                for gap in purchase.gaps[:SHOWN_GAPS]
            ],
            "evidence_already_read": _without_repeats(already_read),
            "lookups_left": tool_calls_left,
            "tools": tools,
            "observations": observations,
        }
        size = _estimated_size(request)
        if size + ANSWER_TOKENS > tokens_left:
            return None
        # One more lookup means this turn, the lookup, and all of it again for the answer.
        if tool_calls_left == 0 or 2 * size + CALL_TOKENS + ANSWER_TOKENS > tokens_left:
            request["_evaluation_forced_function_names"] = (FOCUSED_INVESTIGATION_TASK.answer_name,)
        return request

    def answered(
        self, turn: InvestigatorTurn, facts: PurchaseFacts, *, shown: Collection[str]
    ) -> InvestigatorTurn:
        return fill_in_subjects(turn, facts, shown=shown)


def _estimated_size(request: dict[str, object]) -> int:
    """Everything that is sent in one turn: instruction, form, tools, first message, results."""
    task = FOCUSED_INVESTIGATION_TASK
    return tokens(task.instruction) + tokens(task.answer_schema) + tokens(request)


FOCUSED: Final = FocusedMethod()
