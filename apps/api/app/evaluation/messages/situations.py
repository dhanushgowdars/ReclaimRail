"""The stored evidence behind each situation, the same for every approach.

All approaches get the same payments and evidence IDs. Only the step-by-step reader can also
look things up. Here, as in the product, its tools show the payment that opened the recovery
case. In most situations they add nothing to the facts. In three they show one more stored
record, as when a webhook came in after the last payment check. No reader gets the name of the
situation, a label, or anything that happened after the message was read.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final
from uuid import UUID

from app.domain.customer_messages.claims import EvidenceLookup, PaymentFact
from app.domain.investigation import InvestigationToolObservation, InvestigationToolOutcome
from app.domain.recovery.contracts import PaymentTruthState
from app.evaluation.messages.dataset import Situation
from app.services.recovery_investigation_tools import (
    CaseToolArguments,
    InvestigationToolRejectedError,
    public_tool_catalog,
)

ACCOUNT_ID: Final = "acc_evaluation"
PURCHASE_ID: Final = UUID("00000000-0000-4000-8000-0000000000a1")
CASE_ID: Final = UUID("00000000-0000-4000-8000-0000000000c1")
SENT_AT: Final = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
READ_AT: Final = SENT_AT + timedelta(minutes=5)
AMOUNT_MINOR: Final = 349_900
FAILED_ID: Final = "pay_KnownFail0001"
PAID_ID: Final = "pay_KnownPaid0001"


def _fact(
    payment_id: str, number: int, truth: PaymentTruthState, *, seen_after: int = 2
) -> PaymentFact:
    return PaymentFact(
        evidence_ids=(f"00000000-0000-4000-8000-{number:012d}",),
        account_id=ACCOUNT_ID,
        purchase_id=PURCHASE_ID,
        payment_id=payment_id,
        truth=truth,
        amount_minor=AMOUNT_MINOR,
        seen_at=SENT_AT + timedelta(minutes=seen_after),
    )


_FAILED: Final = _fact(FAILED_ID, 1, PaymentTruthState.PAYMENT_FAILED)
_FACTS: Final[dict[Situation, tuple[PaymentFact, ...]]] = {
    Situation.FAILED: (_FAILED,),
    Situation.FAILED_OLD: (_fact(FAILED_ID, 2, PaymentTruthState.PAYMENT_FAILED, seen_after=-600),),
    Situation.PAID: (_fact(PAID_ID, 3, PaymentTruthState.PAYMENT_CONFIRMED),),
    Situation.FAILED_THEN_PAID: (
        _FAILED,
        _fact(PAID_ID, 4, PaymentTruthState.PAYMENT_CONFIRMED),
    ),
    Situation.UNDECIDED: (_fact(FAILED_ID, 5, PaymentTruthState.PAYMENT_PENDING),),
    Situation.CONFLICT: (_fact(FAILED_ID, 6, PaymentTruthState.SOURCE_CONFLICT),),
    Situation.NOTHING: (),
    Situation.WEBHOOK_WAITING: (_fact(FAILED_ID, 7, PaymentTruthState.PAYMENT_PENDING),),
    Situation.SECOND_LINK_PAID: (_fact(FAILED_ID, 8, PaymentTruthState.PAYMENT_FAILED),),
    Situation.ROUTE_DOWN: (_fact(FAILED_ID, 9, PaymentTruthState.PAYMENT_FAILED),),
}


@dataclass(frozen=True, slots=True)
class HiddenRecord:
    """A stored record that only a lookup shows. The claim checker does not know it either."""

    tools: frozenset[str]
    evidence_id: str
    payload: dict[str, object]


def _observation(number: int, source: str, fact: str, value: str) -> dict[str, object]:
    return {
        "observations": [
            {
                "evidence_id": f"00000000-0000-4000-8000-{number:012d}",
                "source": source,
                "fact": fact,
                "value": value,
                "observed_at": (SENT_AT + timedelta(minutes=4)).isoformat(),
                "verified": True,
            }
        ]
    }


HIDDEN: Final[dict[Situation, HiddenRecord]] = {
    Situation.WEBHOOK_WAITING: HiddenRecord(
        frozenset({"get_verified_webhooks"}),
        "00000000-0000-4000-8000-000000000071",
        _observation(71, "verified_webhook", "payment.status", "captured"),
    ),
    Situation.SECOND_LINK_PAID: HiddenRecord(
        frozenset({"get_payment_link_status", "get_recovery_history"}),
        "00000000-0000-4000-8000-000000000081",
        _observation(81, "recovery_link", "payment_link.status", "paid"),
    ),
    Situation.ROUTE_DOWN: HiddenRecord(
        frozenset({"get_route_health"}),
        "incident:00000000-0000-4000-8000-000000000091",
        {
            "incident_id": "00000000-0000-4000-8000-000000000091",
            "status": "open",
            "severity": "high",
            "scope": "bank",
            "dimension": "SBIN",
            "last_detected_at": (SENT_AT - timedelta(minutes=20)).isoformat(),
        },
    ),
}
_STATUS: Final = {
    PaymentTruthState.PAYMENT_FAILED: "failed",
    PaymentTruthState.PAYMENT_CONFIRMED: "captured",
    PaymentTruthState.PAYMENT_PENDING: "created",
}


def facts_for(situation: Situation) -> tuple[PaymentFact, ...]:
    return _FACTS[situation]


def lookup_for(situation: Situation) -> EvidenceLookup:
    """The read-only tools over the same facts, with the same names and refusals."""
    names = {str(tool["name"]) for tool in public_tool_catalog()}

    async def look_up(
        tool_name: str, arguments: Mapping[str, object]
    ) -> InvestigationToolObservation:
        if tool_name not in names:
            raise InvestigationToolRejectedError("Tool is not in the read-only allow-list")
        if CaseToolArguments.model_validate(dict(arguments)).case_id != CASE_ID:
            raise InvestigationToolRejectedError("Tool arguments belong to another case")
        fact = next(iter(facts_for(situation)), None)
        payload: dict[str, object] | None = None
        if fact is not None and fact.truth is not None and fact.seen_at is not None:
            observed = fact.seen_at.isoformat()
            if tool_name == "get_truth_snapshot":
                payload = {"state": fact.truth.value, "resolved_at": observed}
            elif tool_name in {"get_provider_payment", "get_verified_webhooks"} and (
                status := _STATUS.get(fact.truth)
            ):
                payload = {
                    "observations": [
                        {"fact": "payment.status", "value": status, "observed_at": observed}
                    ]
                }
        evidence_ids = fact.evidence_ids if payload is not None and fact is not None else ()
        hidden = HIDDEN.get(situation)
        if hidden is not None and tool_name in hidden.tools:
            evidence_ids, payload = (hidden.evidence_id,), hidden.payload
        return InvestigationToolObservation(
            tool_name=tool_name,
            outcome=InvestigationToolOutcome.SUCCEEDED
            if payload is not None
            else InvestigationToolOutcome.UNAVAILABLE,
            evidence_ids=evidence_ids,
            payload=payload or {"available": False},
            started_at=READ_AT,
            completed_at=READ_AT,
        )

    return look_up
