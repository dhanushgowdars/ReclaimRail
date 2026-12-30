"""What a receipt says about one purchase, put together from stored records. Read only.

It uses the same facts, connections, decisions, approvals and ledger entries as the rest of the
product and works nothing out a second time. What was never stored is listed as missing. Names,
contacts, words of customers and models, link addresses, shop references and free text of people
or providers stay out.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.customer_message import (
    CustomerMessage,
    CustomerMessageAIJob,
    CustomerMessageReading,
)
from app.db.models.original_order import RecoveryCredit
from app.db.models.payment import PaymentAttempt
from app.db.models.payment_lab import PaymentLabRun
from app.db.models.payment_truth import PaymentEvidenceRecord, PaymentTruthSnapshotRecord
from app.db.models.purchase import Purchase
from app.db.models.recovery import (
    RecoveryAction,
    RecoveryAgentRun,
    RecoveryApproval,
    RecoveryApprovalStatus,
    RecoveryCase,
)
from app.db.models.recovery_decision import RecoveryDecisionRecord
from app.db.models.recovery_outcome import (
    RecoveryOutcome,
    RecoveryOutcomeObservation,
    RecoveryOutcomeStatus,
)
from app.domain.customer_messages.baseline import RuleReader
from app.domain.purchase_investigation.connections import find_connections
from app.domain.purchase_investigation.facts import (
    ORDER_VISIBILITY,
    ForeignEvidenceError,
    PurchaseFacts,
)
from app.domain.purchase_investigation.gaps import find_gaps
from app.domain.recovery.intervention import CLOSED, Intervention
from app.domain.recovery.shop_messages import Credit
from app.services.investigation_record_service import InvestigationRecord, load_investigations
from app.services.purchase_evidence import (
    PurchaseTooLargeError,
    load_facts_without_case,
    load_purchase_group,
    load_purchase_state,
)
from app.services.recovery_audit import RecoveryAuditChainEntry
from app.services.recovery_audit_store import load_recovery_audit_chain
from app.services.recovery_receipt_document import (
    RECEIPT_EVENT,
    AuditAnchor,
    ReceiptContent,
    ReceiptKind,
    ReceiptStage,
    SourceRecord,
)
from app.services.recovery_receipt_sources import bind, bind_all

# More than any real case has. What is left out is counted.
LISTED: Final = 200
NO_MODEL: Final = "deterministic_fallback"

_KIND_OF_DECISION: Final = {
    Intervention.SUPPRESS_PAID: ReceiptKind.ALREADY_PAID,
    Intervention.CLOSE_CASE: ReceiptKind.CLOSED_WITHOUT_PAYMENT,
    Intervention.HUMAN_INVESTIGATION: ReceiptKind.ESCALATED,
    Intervention.ESCALATE_CASE: ReceiptKind.ESCALATED,
    Intervention.STOP_CONTACT: ReceiptKind.CONTACT_STOPPED,
    Intervention.PAUSE_RECOVERY: ReceiptKind.WAITING,
    Intervention.WAIT_FOR_PAYMENT: ReceiptKind.WAITING,
    Intervention.CONTINUE_RECONCILIATION: ReceiptKind.WAITING,
    Intervention.SUGGEST_LINK: ReceiptKind.RECOVERY_IN_PROGRESS,
    Intervention.SUGGEST_MESSAGE: ReceiptKind.RECOVERY_IN_PROGRESS,
}

Section = dict[str, object]


@dataclass(frozen=True, slots=True)
class PreparedReceipt:
    account_id: str | None
    purchase_id: UUID | None
    content: ReceiptContent
    anchor: AuditAnchor | None
    seen_purchase_version: int | None = None
    seen_decision_id: UUID | None = None


# --- Payments, orders and what customers and models said. ---------------------------------------


async def _money(
    session: AsyncSession, facts: PurchaseFacts, missing: list[str], sources: list[SourceRecord]
) -> Section:
    """Every known payment with the newest resolved truth and the evidence that it rests on."""
    rows = (
        await session.execute(
            select(PaymentTruthSnapshotRecord).where(
                PaymentTruthSnapshotRecord.id.in_(
                    [
                        UUID(item.truth_id.removeprefix("truth:"))
                        for item in facts.payments
                        if item.truth_id is not None
                    ]
                )
            )
        )
    ).scalars()
    truths = {f"truth:{item.id}": item for item in rows}
    refs = {ref for item in truths.values() for ref in item.evidence_refs}
    evidence = {
        str(item.id): item
        for item in await session.scalars(
            select(PaymentEvidenceRecord).where(
                PaymentEvidenceRecord.id.in_([UUID(ref) for ref in refs])
            )
        )
    }
    sources += bind_all("payment_truth", truths.values())
    sources += bind_all("payment_evidence", evidence.values())
    if not facts.payments:
        missing.append("no_payment_is_stored")
    payments = []
    for item in facts.payments:
        truth = truths.get(item.truth_id or "")
        if truth is None:
            missing.append(f"payment_truth_not_resolved:{item.payment_id}")
        else:
            missing += [
                f"payment_evidence_not_stored:{ref}"
                for ref in truth.evidence_refs
                if ref not in evidence
            ]
        payments.append(
            {
                "payment_id": item.payment_id,
                "order_id": item.order_id,
                "amount_minor": item.amount_minor,
                "currency": item.currency,
                "refunded_minor": item.refunded_minor,
                "method": item.method,
                "created_at": item.created_at,
                "state": item.state,
                "state_version": item.state_version,
                "status": item.status,
                "failure": item.failure,
                "late_authorization": item.late_authorization,
                "opened_the_case": item.opened_case,
                "made_on_recovery_link": item.made_on_recovery_link,
                "truth": {
                    "id": str(truth.id),
                    "version": truth.version,
                    "state": truth.state,
                    "conflict_codes": list(truth.conflict_codes),
                    "evidence_digest": truth.evidence_digest,
                    "resolver_version": truth.resolver_version,
                    "resolved_at": truth.resolved_at,
                    "evidence": [
                        {
                            "id": ref,
                            "source": found.source,
                            "fact": found.fact_name,
                            "value": found.fact_value,
                            "observed_at": found.observed_at,
                            "verified": found.verified,
                            "signature_verified": found.signature_verified,
                            "reliability": found.reliability,
                            "content_sha256": found.content_sha256,
                        }
                        for ref in sorted(truth.evidence_refs)
                        if (found := evidence.get(ref)) is not None
                    ],
                }
                if truth is not None
                else None,
            }
        )
    return {
        "order_visibility": ORDER_VISIBILITY,
        "orders": [
            {
                "order_id": item.order_id,
                "known_from": list(item.known_from),
                "registration": item.registration,
                "open": item.open,
                "needs_person": item.needs_person,
                "review_reason": item.review_reason,
                "payment_ids": list(item.payment_ids),
            }
            for item in facts.orders
        ],
        "payments": payments,
    }


def _reading_claims(reading: CustomerMessageReading) -> list[object]:
    return [
        {
            name: claim.get(name)
            for name in ("kind", "certainty", "amount_minor", "verdict", "reason", "evidence_ids")
        }
        for claim in reading.claims
    ]


async def _messages(
    session: AsyncSession,
    purchase_ids: Sequence[UUID],
    as_of: datetime,
    missing: list[str],
    sources: list[SourceRecord],
) -> tuple[Section, list[object]]:
    """What the rules read in the messages, and apart from it what a model read."""
    rows = (
        await session.execute(
            select(CustomerMessage, CustomerMessageReading, CustomerMessageAIJob.receipt)
            .outerjoin(
                CustomerMessageReading, CustomerMessageReading.message_id == CustomerMessage.id
            )
            .outerjoin(CustomerMessageAIJob, CustomerMessageAIJob.message_id == CustomerMessage.id)
            .where(
                CustomerMessage.purchase_id.in_(purchase_ids),
                CustomerMessage.received_at <= as_of,
            )
            .order_by(
                CustomerMessage.received_at, CustomerMessage.id, CustomerMessageReading.reader
            )
            .execution_options(populate_existing=True)
        )
    ).tuples()
    messages: dict[UUID, Section] = {}
    by_model: list[object] = []
    for message, reading, compared in rows:
        listed = messages.setdefault(
            message.id,
            {
                "message_id": str(message.id),
                "sent_at": message.sent_at,
                "asked_to_stop": message.contact_stopped,
                "review_reasons": list(message.review_reasons),
                # Those of them that only a model saw. Named only if there are some ("assist").
                **(
                    {"asked_for_by_a_model": list(message.ai_review_reasons)}
                    if message.ai_review_reasons
                    else {}
                ),
                "answered_by_a_person": message.resolved_at is not None,
                "read_by": None,
                "claims": [],
            },
        )
        if reading is None:
            continue
        sources.append(bind("message_reading", reading))
        if reading.reader == RuleReader.name:
            listed["read_by"] = f"{reading.reader}/{reading.reader_version}"
            listed["claims"] = _reading_claims(reading)
            continue
        receipt = reading.receipt or {}
        by_model.append(
            {
                "message_id": str(message.id),
                "reader": reading.reader,
                "provider": receipt.get("provider"),
                "requested_model": receipt.get("requested_model"),
                "served_model": receipt.get("served_model"),
                "recorded_answer": receipt.get("recorded_answer"),
                "outcome": reading.outcome,
                "claims": _reading_claims(reading),
                # It added care ("assist"). An answer that was only compared, or that had nothing
                # to add to the rules, was not used.
                "used": not reading.shadow and (compared or {}).get("changed") != "nothing",
            }
        )
    missing += [
        f"message_reading_not_stored:{message_id}"
        for message_id, item in messages.items()
        if item["read_by"] is None
    ]
    return {
        "note": "A claim is what a customer said. It is not payment evidence.",
        "messages": list(messages.values()),
    }, by_model


def _investigations(
    records: Sequence[InvestigationRecord], missing: list[str], sources: list[SourceRecord]
) -> list[object]:
    listed: list[object] = []
    for record in records:
        item = record.session
        finished = item.completed_at is not None
        if finished:
            sources.append(bind("investigation", item))
            sources += bind_all("investigation_finding", record.findings)
            sources += bind_all(
                "investigation_advice", (*record.rules_advice, *record.model_advice)
            )
        else:
            missing.append(f"investigation_not_finished:{item.id}")
        listed.append(
            {
                "investigation_id": str(item.id),
                "started_by": item.started_by,
                "status": item.status,
                "model_took_part": item.provider != NO_MODEL,
                "provider": item.provider,
                "model": item.model_name,
                "model_version": item.model_version,
                "prompt_version": item.prompt_version,
                "terminal_reason": item.terminal_reason,
                "evidence_version": item.evidence_version,
                "truth_version": item.truth_version,
                "input_tokens": item.input_token_count,
                "output_tokens": item.output_token_count,
                "model_calls": [
                    {
                        "provider": call.provider,
                        "requested_model": call.requested_model,
                        "returned_model": call.returned_model,
                        "status": call.status,
                        "failure": call.failure_kind,
                        "used": call.selected_result,
                    }
                    for call in record.model_calls
                ],
                "accepted_findings": [
                    _finding(found) for found in record.findings if found.accepted
                ],
                "rejected_findings": [
                    {**_finding(found), "refused_because": list(found.refusals)}
                    for found in record.findings
                    if not found.accepted
                ],
                "steps_from_the_model": [
                    {
                        "step": step.step,
                        "accepted": step.accepted,
                        "reasons": list(step.reasons),
                    }
                    for step in record.model_advice
                ],
                "started_at": item.started_at,
                "completed_at": item.completed_at,
            }
        )
    return listed


def _finding(found: object) -> Section:
    return {
        name: getattr(found, name)
        for name in ("kind", "says", "subject", "other_subject", "amount_minor", "currency")
    } | {"evidence_ids": list(getattr(found, "evidence_ids", ()))}


# --- Decisions, approvals, execution and outcome. -----------------------------------------------


def _decision(decisions: Sequence[RecoveryDecisionRecord], missing: list[str]) -> Section:
    """The newest decision in full, and what was decided before it."""
    if not decisions:
        missing.append("decision_not_recorded")
        return {"selected": None, "earlier": []}
    newest = decisions[-1]
    return {
        "selected": {
            "decision_id": str(newest.id),
            "number": newest.sequence_number,
            "intervention": newest.intervention,
            "reasons": list(newest.reasons),
            "evidence_ids": list(newest.evidence_ids),
            "holds": list(newest.holds),
            "rejected_alternatives": list(newest.alternatives),
            "uncertainty": list(newest.uncertainty),
            "required_approval": list(newest.required_approval),
            "recovery_action": newest.recovery_action,
            "evidence_version": newest.evidence_version,
            "rules_version": newest.rules_version,
            "decided_at": newest.decided_at,
            "decided_by": "rules",
        },
        "earlier": [
            {
                "decision_id": str(item.id),
                "number": item.sequence_number,
                "intervention": item.intervention,
                "reasons": list(item.reasons),
                "decided_at": item.decided_at,
            }
            for item in decisions[:-1]
        ],
    }


def _approvals(
    approvals: Sequence[RecoveryApproval],
    facts: PurchaseFacts,
    missing: list[str],
    sources: list[SourceRecord],
) -> Section:
    now = {item.approval_id: item for item in facts.approvals}
    listed: list[object] = []
    for item in approvals:
        sources.append(bind("approval_request", item))
        if item.decided_at is not None:
            sources.append(bind("approval_decision", item))
        if item.invalidated_at is not None:
            sources.append(bind("approval_withdrawal", item))
        seen = item.approved_facts
        if seen is None or item.facts_sha256 is None:
            missing.append(f"approval_facts_not_recorded:{item.id}")
        current = now.get(str(item.id))
        listed.append(
            {
                "approval_id": str(item.id),
                "action_id": str(item.recovery_action_id),
                "status": item.status,
                "amount_minor": item.amount_minor,
                "currency": item.currency,
                "requested_at": item.requested_at,
                "expires_at": item.expires_at,
                "decided_at": item.decided_at,
                "decided_by": item.decided_by,
                # The state of the evidence that the person was shown.
                "facts_sha256": item.facts_sha256,
                "evidence_versions": {
                    name: value
                    for name, value in (seen or {}).items()
                    if name.endswith((".truth_version", ".evidence_sha256"))
                },
                "withdrawn_because": item.invalidation_reason,
                "usable_now": current.usable if current is not None else False,
                "not_usable_because": (
                    current.not_usable_reason if current is not None else item.invalidation_reason
                ),
                "facts_that_changed": (
                    list(current.changed_facts)
                    if current is not None
                    else [str(change["fact"]) for change in item.invalidation_changes or []]
                ),
            }
        )
    return {"approvals": listed}


def _safety(actions: Sequence[RecoveryAction], decision: RecoveryDecisionRecord | None) -> Section:
    return {
        "asked_for_the_decision": dict(decision.policy_answers) if decision is not None else None,
        "actions": [
            {
                "action_id": str(item.id),
                "outcome": item.policy_outcome,
                "guardrails": list(item.policy_guardrails),
                "checks": [
                    {"code": check.get("code"), "result": check.get("result")}
                    for check in item.policy_check_results or []
                ],
                "policy_version": item.policy_version,
                "evaluated_at": item.policy_evaluated_at,
            }
            for item in actions
        ],
    }


def _execution(
    actions: Sequence[RecoveryAction], chain: Sequence[RecoveryAuditChainEntry]
) -> Section:
    history = [item for item in chain if item.event_type != RECEIPT_EVENT]
    return {
        "actions": [
            {
                "action_id": str(item.id),
                "case_id": str(item.recovery_case_id),
                "type": item.action_type,
                "status": item.status,
                "amount_minor": item.amount_minor,
                "currency": item.currency,
                "attempts": item.execution_attempt_count,
                "slowed_down_by_provider": item.rate_limit_count,
                "searches_after_a_lost_answer": item.provider_lookup_count,
                # The provider never confirmed what happened to the last request.
                "unconfirmed_since": item.unconfirmed_since,
                "provider_id": item.provider_action_id,
                "provider_status": item.provider_action_status,
                "provider_order_id": item.provider_order_id,
                "may_have_reached_customer": item.delivery_started_at is not None,
                "ended_with_a_problem": item.last_error is not None,
                "started_at": item.started_at,
                "completed_at": item.completed_at,
            }
            for item in actions
        ],
        # What happened, in the order of the audit chain. The check walks the whole chain.
        "events": [
            {
                "sequence_number": item.sequence_number,
                "event": item.event_type,
                "actor": item.actor_type,
                "occurred_at": item.occurred_at,
                "event_hash": item.event_hash,
            }
            for item in history[-LISTED:]
        ],
        "earlier_events_left_out": max(len(history) - LISTED, 0),
    }


async def _outcome(
    session: AsyncSession,
    case: RecoveryCase | None,
    purchase: Purchase | None,
    facts: PurchaseFacts,
    missing: list[str],
    sources: list[SourceRecord],
) -> tuple[Section, str | None]:
    record: RecoveryOutcome | None = None
    observations: tuple[RecoveryOutcomeObservation, ...] = ()
    if case is not None:
        record = await session.scalar(
            select(RecoveryOutcome)
            .where(RecoveryOutcome.recovery_case_id == case.id)
            .execution_options(populate_existing=True)
        )
        if record is not None:
            seen = RecoveryOutcomeObservation
            observations = tuple(
                await session.scalars(
                    select(seen)
                    .where(seen.recovery_outcome_id == record.id)
                    .order_by(seen.occurred_at, seen.id)
                )
            )
            sources += bind_all("outcome_observation", observations)
            if not observations:
                missing.append("outcome_observations_not_stored")
        elif case.status == "recovered":
            missing.append("outcome_not_recorded")
    return {
        "note": "A payment link is not income. Only a ledger entry with provider evidence is.",
        "purchase_paid": facts.marked_paid,
        "paid_by_payment": purchase.paid_provider_payment_id if purchase is not None else None,
        "paid_source": purchase.paid_source if purchase is not None else None,
        "possible_double_payment": facts.double_payment_open,
        "ledger": {
            "status": record.status,
            "attribution": record.attribution,
            "recovered_minor": record.gross_recovered_minor,
            "returned_minor": record.reversed_minor,
            "double_collection_prevented_minor": record.duplicate_collection_prevented_minor,
            "currency": record.currency,
            "observations": [
                {
                    "id": str(item.id),
                    "status": item.status,
                    "attribution": item.attribution,
                    "recovered_minor": item.gross_recovered_minor,
                    "returned_minor": item.reversed_minor,
                    "payment_link_id": item.payment_link_id,
                    "provider_outcome_id": item.provider_outcome_id,
                    "evidence_event_ids": list(item.evidence_event_ids),
                    "occurred_at": item.occurred_at,
                }
                for item in observations
            ],
        }
        if record is not None
        else None,
    }, record.status if record is not None else None


async def _ai(
    session: AsyncSession,
    case: RecoveryCase | None,
    decisions: Sequence[RecoveryDecisionRecord],
    readings: list[object],
    investigations: list[object],
) -> Section:
    """Which model said what, what became of it, and what stood in when none was used."""
    runs = (
        tuple(
            await session.scalars(
                select(RecoveryAgentRun)
                .where(RecoveryAgentRun.recovery_case_id == case.id)
                .order_by(RecoveryAgentRun.run_number)
            )
        )
        if case is not None
        else ()
    )
    advice = decisions[-1].ai_advice if decisions else {}
    # Only a decision that made a plan has one. Later decisions do not repeat it.
    planned = next((item for item in reversed(decisions) if item.ai_advice.get("planner")), None)
    asked = [item for item in investigations if isinstance(item, dict) and item["model_took_part"]]
    return {
        "a_model_took_part": bool(readings or asked)
        or any(item.planner_provider != "deterministic" for item in runs),
        "allowed_to_act": False,
        "changed_the_decision": advice.get("changed_the_decision", False),
        "contribution": advice.get("contribution"),
        "contribution_record": advice.get("record"),
        "message_readings": readings,
        "plans": [
            {
                "run": item.run_number,
                "source": item.planner_provider,
                "model": item.model_name,
                "prompt_version": item.prompt_version,
                "status": item.status,
                "failure": item.failure_code,
            }
            for item in runs
        ],
        # Who planned last, and why the rules planned alone, as that decision recorded it.
        "planner": (
            {"decision_id": str(planned.id), "recorded": planned.ai_advice["planner"]}
            if planned is not None
            else None
        ),
        "investigations": investigations,
    }


# --- The whole receipt. -------------------------------------------------------------------------


def _uncertainty(
    facts: PurchaseFacts, decision: RecoveryDecisionRecord | None, actions: Sequence[RecoveryAction]
) -> Section:
    return {
        "always": ["the_shop_may_have_orders_that_we_do_not_know"],
        "open_questions": [
            {"question": item.key, "cannot_be_closed_from_our_records": item.must_be_said}
            for item in find_gaps(facts)
        ],
        "said_by_the_decision": list(decision.uncertainty) if decision is not None else [],
        "unconfirmed_actions": [
            str(item.id) for item in actions if item.unconfirmed_since is not None
        ],
    }


async def _origin(session: AsyncSession, facts: PurchaseFacts) -> Section:
    """Test Mode, replay and invented payments keep their own labels."""
    orders = {item.order_id for item in facts.orders}
    runs = await session.execute(
        select(PaymentLabRun.provider_order_id, PaymentLabRun.provenance)
        .where(PaymentLabRun.provider_order_id.in_(orders))
        .order_by(PaymentLabRun.provider_order_id, PaymentLabRun.provenance)
    )
    return {
        "payment_lab": [{"order_id": order, "provenance": label} for order, label in runs.tuples()],
        "controlled_synthetic_payments": [
            item.payment_id for item in facts.payments if item.checks == "controlled_synthetic"
        ],
    }


def _kind(
    decision: RecoveryDecisionRecord | None,
    approvals: Sequence[RecoveryApproval],
    outcome: str | None,
    facts: PurchaseFacts,
    credit: RecoveryCredit | None,
) -> ReceiptKind:
    # The ledger claims nothing either while the customer may have paid twice.
    if outcome == RecoveryOutcomeStatus.RECOVERED.value and not facts.double_payment_open:
        if credit is not None and credit.basis == Credit.PAID_WHILE_ADDRESS_OPEN.value:
            return ReceiptKind.PAID_WHILE_ADDRESS_OPEN
        return ReceiptKind.RECOVERED
    if outcome == RecoveryOutcomeStatus.REVERSED.value:
        return ReceiptKind.RECOVERY_REVERSED
    if decision is None:
        return ReceiptKind.UNDECIDED
    kind = _KIND_OF_DECISION[Intervention(decision.intervention)]
    refused = bool(approvals) and approvals[-1].status == RecoveryApprovalStatus.REJECTED.value
    if refused and not facts.marked_paid:
        return ReceiptKind.ACTION_REJECTED
    if kind is ReceiptKind.CLOSED_WITHOUT_PAYMENT and facts.marked_paid:
        # The case ended first and the customer paid afterwards.
        return ReceiptKind.ALREADY_PAID
    return kind


async def prepare_case_receipt(
    session: AsyncSession, recovery_case: RecoveryCase, *, as_of: datetime
) -> PreparedReceipt:
    chain = await load_recovery_audit_chain(session, recovery_case_id=recovery_case.id)
    anchor = AuditAnchor(chain[-1].sequence_number, chain[-1].event_hash) if chain else None
    attempt = await session.get_one(PaymentAttempt, recovery_case.payment_attempt_id)
    decisions = tuple(
        await session.scalars(
            select(RecoveryDecisionRecord)
            .where(RecoveryDecisionRecord.recovery_case_id == recovery_case.id)
            .order_by(RecoveryDecisionRecord.sequence_number.desc())
            .limit(LISTED)
            .execution_options(populate_existing=True)
        )
    )[::-1]
    newest = decisions[-1] if decisions else None
    missing: list[str] = [] if chain else ["audit_chain_is_empty"]
    stage = ReceiptStage.CLOSED if recovery_case.status in CLOSED else ReceiptStage.IN_PROGRESS
    try:
        facts, _ = await load_purchase_state(
            session, recovery_case_id=recovery_case.id, as_of=as_of
        )
    except (ForeignEvidenceError, PurchaseTooLargeError) as error:
        foreign = isinstance(error, ForeignEvidenceError)
        reason = "records_of_another_shop_are_attached" if foreign else "too_many_payments"
        # Not one record of the purchase is shown: nobody can say here which shop it belongs to.
        return PreparedReceipt(
            account_id=None if foreign else attempt.account_id,
            purchase_id=recovery_case.purchase_id,
            content=ReceiptContent(
                kind=ReceiptKind.ESCALATED if newest is not None else ReceiptKind.UNDECIDED,
                stage=stage,
                missing=(reason,),
                sections={
                    "subject": {"case_status": recovery_case.status, "evidence_shown": False},
                    "sources": {"records": []},
                },
            ),
            anchor=anchor,
            seen_decision_id=newest.id if newest is not None else None,
        )
    group = (
        await load_purchase_group(session, recovery_case.purchase_id)
        if recovery_case.purchase_id is not None
        else ()
    )
    purchase = next((item for item in group if item.joined_into_id is None), None)
    if purchase is None:
        missing.append("purchase_not_linked")
    account_id = (purchase.account_id if purchase is not None else None) or attempt.account_id
    if account_id is None:
        missing.append("shop_account_not_known")
    cases = tuple(
        await session.scalars(
            select(RecoveryCase.id).where(
                or_(
                    RecoveryCase.id == recovery_case.id,
                    RecoveryCase.purchase_id.in_([item.id for item in group]),
                )
            )
        )
    )
    actions = tuple(
        await session.scalars(
            select(RecoveryAction)
            .where(RecoveryAction.recovery_case_id.in_(cases))
            .order_by(RecoveryAction.created_at, RecoveryAction.id)
            .execution_options(populate_existing=True)
        )
    )
    approvals = tuple(
        await session.scalars(
            select(RecoveryApproval)
            .where(RecoveryApproval.recovery_case_id.in_(cases))
            .order_by(RecoveryApproval.requested_at, RecoveryApproval.id)
            .execution_options(populate_existing=True)
        )
    )
    sources = bind_all("decision", decisions) + bind_all("proposed_action", actions)
    money = await _money(session, facts, missing, sources)
    claims, readings = await _messages(
        session, [item.id for item in group], as_of, missing, sources
    )
    investigations = _investigations(
        await load_investigations(session, recovery_case_id=recovery_case.id), missing, sources
    )
    outcome, ledger_status = await _outcome(
        session, recovery_case, purchase, facts, missing, sources
    )
    credit = (
        await session.scalar(
            select(RecoveryCredit)
            .where(
                RecoveryCredit.purchase_id == purchase.id,
                RecoveryCredit.recovery_case_id == recovery_case.id,
            )
            .execution_options(populate_existing=True)
        )
        if purchase is not None
        else None
    )
    if credit is not None:
        outcome["credit"] = {
            "route": credit.route,
            "basis": credit.basis,
            "payment_id": credit.provider_payment_id,
            "note": "How the customer paid. It does not say that they would not have paid alone.",
        }
    approved = _approvals(approvals, facts, missing, sources)
    sections: dict[str, Section] = {
        "subject": {
            "case_status": recovery_case.status,
            "case_opened_at": recovery_case.opened_at,
            "case_closed_at": recovery_case.closed_at,
            "close_reason": recovery_case.close_reason,
            "amount_minor": recovery_case.amount_minor,
            "currency": recovery_case.currency,
            "all_cases_of_the_purchase": sorted(str(item) for item in cases),
            "joined_purchases": [str(item.id) for item in group if item.joined_into_id is not None],
            "evidence_origin": await _origin(session, facts),
            "evidence_shown": True,
        },
        "money": money,
        "customer_claims": claims,
        "connections": {
            "found_by_rules": list(newest.evidence_connections) if newest is not None else []
        },
        "decision": _decision(decisions, missing),
        "safety_checks": _safety(actions, newest),
        "approvals": approved,
        "execution": _execution(actions, chain),
        "outcome": outcome,
        "ai": await _ai(session, recovery_case, decisions, readings, investigations),
        "uncertainty": _uncertainty(facts, newest, actions),
    }
    return PreparedReceipt(
        account_id=account_id,
        purchase_id=purchase.id if purchase is not None else None,
        content=_content(
            _kind(newest, approvals, ledger_status, facts, credit),
            stage,
            missing,
            sections,
            sources,
        ),
        anchor=anchor,
        seen_purchase_version=purchase.version if purchase is not None else None,
        seen_decision_id=newest.id if newest is not None else None,
    )


async def prepare_purchase_receipt(
    session: AsyncSession, purchase: Purchase, *, as_of: datetime
) -> PreparedReceipt:
    """A purchase that was paid without us. Leaving it alone was right, and this shows why."""
    missing: list[str] = []
    try:
        facts = await load_facts_without_case(session, purchase_id=purchase.id, as_of=as_of)
    except (ForeignEvidenceError, PurchaseTooLargeError) as error:
        foreign = isinstance(error, ForeignEvidenceError)
        return PreparedReceipt(
            account_id=None if foreign else purchase.account_id,
            purchase_id=purchase.id,
            content=ReceiptContent(
                kind=ReceiptKind.UNDECIDED,
                stage=ReceiptStage.CLOSED,
                missing=(
                    "records_of_another_shop_are_attached" if foreign else "too_many_payments",
                ),
                sections={"subject": {"evidence_shown": False}, "sources": {"records": []}},
            ),
            anchor=None,
            seen_purchase_version=purchase.version,
        )
    if purchase.account_id is None:
        missing.append("shop_account_not_known")
    group = await load_purchase_group(session, purchase.id)
    sources: list[SourceRecord] = []
    money = await _money(session, facts, missing, sources)
    claims, readings = await _messages(
        session, [item.id for item in group], as_of, missing, sources
    )
    outcome, _ = await _outcome(session, None, purchase, facts, missing, sources)
    sections: dict[str, Section] = {
        "subject": {
            "case_status": None,
            "amount_minor": purchase.amount_minor,
            "currency": purchase.currency,
            "all_cases_of_the_purchase": [],
            "joined_purchases": [str(item.id) for item in group if item.joined_into_id is not None],
            "evidence_origin": await _origin(session, facts),
            "evidence_shown": True,
        },
        "money": money,
        "customer_claims": claims,
        "connections": {"found_by_rules": [item.as_dict() for item in find_connections(facts)]},
        # No decision was stored for it, and none is invented here.
        "decision": {
            "selected": None,
            "earlier": [],
            "why_none": "the_purchase_was_paid_before_a_case_was_opened",
        },
        "safety_checks": {"asked_for_the_decision": None, "actions": []},
        "approvals": {"approvals": []},
        "execution": {"actions": [], "events": [], "earlier_events_left_out": 0},
        "outcome": outcome,
        "ai": await _ai(session, None, (), readings, []),
        "uncertainty": _uncertainty(facts, None, ()),
    }
    return PreparedReceipt(
        account_id=purchase.account_id,
        purchase_id=purchase.id,
        content=_content(
            ReceiptKind.NO_ACTION_NEEDED, ReceiptStage.CLOSED, missing, sections, sources
        ),
        anchor=None,
        seen_purchase_version=purchase.version,
    )


def _content(
    kind: ReceiptKind,
    stage: ReceiptStage,
    missing: Sequence[str],
    sections: dict[str, Section],
    sources: Sequence[SourceRecord],
) -> ReceiptContent:
    records = {item.key: item for item in sources}
    return ReceiptContent(
        kind=kind,
        stage=stage,
        missing=tuple(sorted(set(missing))),
        sections={
            **sections,
            "sources": {"records": [records[key].as_dict() for key in sorted(records)]},
        },
    )
