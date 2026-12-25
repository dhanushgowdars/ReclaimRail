"""Fills in who or what a finding is about, from the evidence that it cites.

A model that copies an ID by hand gets it wrong too often, and the ID is already in the record it
cites. Code reads it there. If the citation names nothing, or more than one thing, the finding
stays without a subject and the review refuses it. Nothing is guessed, and no statement changes.
"""

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Final

from app.domain.investigation import (
    FindingAnswer,
    FindingKind,
    InvestigationFinding,
    InvestigatorTurn,
)
from app.domain.purchase_investigation.facts import PurchaseFacts


@dataclass(frozen=True, slots=True)
class _Subjects:
    payment: Mapping[str, str]
    order: Mapping[str, str]
    incident: Mapping[str, str]
    statement: Mapping[str, str]
    approval: Mapping[str, str]


_POOL: Final = {
    FindingKind.PAYMENT_STATUS: "payment",
    FindingKind.LATE_AUTHORIZATION: "payment",
    FindingKind.DOUBLE_PAYMENT: "payment",
    FindingKind.ORDER_VERIFIED: "order",
    FindingKind.PROVIDER_INCIDENT: "incident",
    FindingKind.CUSTOMER_STATEMENT_SUPPORTED: "statement",
    FindingKind.APPROVAL_USABLE: "approval",
}


def _subjects(facts: PurchaseFacts) -> _Subjects:
    payment: dict[str, str] = {}
    for item in facts.payments:
        ids = {item.evidence_id, *(seen.evidence_id for seen in item.ledger)}
        ids |= {item.truth_id} if item.truth_id is not None else set()
        payment |= dict.fromkeys(ids, item.payment_id)
    return _Subjects(
        payment=payment,
        order={item.evidence_id: item.order_id for item in facts.orders},
        incident={item.evidence_id: item.incident_id for item in facts.incidents},
        statement={item.evidence_id: item.subject for item in facts.statements},
        approval={item.evidence_id: item.approval_id for item in facts.approvals},
    )


def _named(finding: InvestigationFinding, pools: _Subjects) -> tuple[str, ...]:
    pool: Mapping[str, str] = getattr(pools, _POOL[finding.kind])
    return tuple(dict.fromkeys(pool[ref] for ref in finding.evidence_ids if ref in pool))


def _with_subject(
    finding: InvestigationFinding, pools: _Subjects, shown: Collection[str]
) -> InvestigationFinding:
    if finding.kind not in _POOL or finding.subject is not None or finding.other_subject:
        return finding
    if finding.kind is FindingKind.PROVIDER_INCIDENT and finding.says is FindingAnswer.NO:
        return finding
    # What was not read in this investigation is refused later and names nothing here.
    read = finding.model_copy(
        update={"evidence_ids": tuple(ref for ref in finding.evidence_ids if ref in shown)}
    )
    named = _named(read, pools)
    if finding.kind is FindingKind.DOUBLE_PAYMENT:
        if len(named) != 2:
            return finding
        return finding.model_copy(update={"subject": named[0], "other_subject": named[1]})
    return finding.model_copy(update={"subject": named[0]}) if len(named) == 1 else finding


def fill_in_subjects(
    turn: InvestigatorTurn, facts: PurchaseFacts, *, shown: Collection[str]
) -> InvestigatorTurn:
    if not turn.findings:
        return turn
    pools = _subjects(facts)
    findings = tuple(_with_subject(item, pools, shown) for item in turn.findings)
    return turn.model_copy(update={"findings": findings})
