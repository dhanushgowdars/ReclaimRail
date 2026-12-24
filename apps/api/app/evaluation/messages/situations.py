"""The stored evidence behind each situation, the same for every approach.

All approaches get the same payments and evidence IDs. Only the step-by-step reader can also
look things up. Here, as in the product, its tools show the payment that opened the recovery
case and nothing that is not already implied by the facts. No reader gets the name of the
situation, a label, or anything that happened after the message was read.
"""

from collections.abc import Mapping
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
        found = payload is not None and fact is not None
        return InvestigationToolObservation(
            tool_name=tool_name,
            outcome=InvestigationToolOutcome.SUCCEEDED
            if found
            else InvestigationToolOutcome.UNAVAILABLE,
            evidence_ids=fact.evidence_ids if found and fact is not None else (),
            payload=payload or {"available": False},
            started_at=READ_AT,
            completed_at=READ_AT,
        )

    return look_up
