"""The stored records that a receipt binds by hash.

Only what never changes after it was written is bound: observations, resolved truth, decisions,
what a person approved, finished investigations, ledger observations. The current state of an
action or a case changes as part of normal work, so a receipt shows it but does not bind it. That
is why an old receipt stays valid when the recovery goes on.
"""

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Final
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.customer_message import CustomerMessageReading
from app.db.models.investigation import (
    RecoveryInvestigationAdvice,
    RecoveryInvestigationFinding,
    RecoveryInvestigationSession,
)
from app.db.models.payment_truth import PaymentEvidenceRecord, PaymentTruthSnapshotRecord
from app.db.models.recovery import RecoveryAction, RecoveryApproval
from app.db.models.recovery_decision import RecoveryDecisionRecord
from app.db.models.recovery_outcome import RecoveryOutcomeObservation
from app.services.recovery_receipt_document import (
    CheckResult,
    ReceiptCheck,
    SourceRecord,
    canonical_hash,
)

# The fields of each kind that are written once. A link to a case can be added later, and other
# fields that are left out here can change too.
_BOUND: Final[Mapping[str, tuple[Any, tuple[str, ...]]]] = {
    "payment_evidence": (
        PaymentEvidenceRecord,
        (
            "payment_attempt_id",
            "source",
            "source_reference",
            "fact_name",
            "fact_value",
            "content_sha256",
            "event_at",
            "observed_at",
            "fresh_until",
            "verified",
            "signature_verified",
            "normalized_fields",
            "reliability",
            "unavailable_reason",
        ),
    ),
    "payment_truth": (
        PaymentTruthSnapshotRecord,
        (
            "payment_attempt_id",
            "version",
            "state",
            "evidence_refs",
            "conflict_codes",
            "evidence_digest",
            "resolver_version",
            "resolved_at",
        ),
    ),
    "message_reading": (
        CustomerMessageReading,
        (
            "message_id",
            "reader",
            "reader_version",
            "outcome",
            "reason",
            "complete",
            "languages",
            "claims",
            "receipt",
            "shadow",
            "read_at",
        ),
    ),
    "decision": (
        RecoveryDecisionRecord,
        (
            "recovery_case_id",
            "sequence_number",
            "noticed_by",
            "intervention",
            "reasons",
            "evidence_ids",
            "hold",
            "holds",
            "alternatives",
            "uncertainty",
            "required_approval",
            "recovery_action",
            "verified_facts",
            "customer_claims",
            "evidence_connections",
            "policy_answers",
            "evidence_version",
            "basis_sha256",
            "rules_version",
            "decided_at",
        ),
    ),
    "proposed_action": (
        RecoveryAction,
        (
            "recovery_case_id",
            "agent_run_id",
            "sequence_number",
            "idempotency_key",
            "action_type",
            "amount_minor",
            "currency",
            "target_payment_method",
        ),
    ),
    "approval_request": (
        RecoveryApproval,
        (
            "recovery_case_id",
            "recovery_action_id",
            "amount_minor",
            "currency",
            "threshold_minor",
            "approved_facts",
            "facts_sha256",
            "requested_at",
        ),
    ),
    # Only once a person decided or the time ran out.
    "approval_decision": (
        RecoveryApproval,
        ("recovery_action_id", "facts_sha256", "decided_at", "decided_by", "decision_reason"),
    ),
    # Only once the approval was withdrawn, because something changed.
    "approval_withdrawal": (
        RecoveryApproval,
        ("recovery_action_id", "invalidated_at", "invalidation_reason", "invalidation_changes"),
    ),
    # Only once it is finished.
    "investigation": (
        RecoveryInvestigationSession,
        (
            "recovery_case_id",
            "truth_version",
            "evidence_version",
            "started_by",
            "status",
            "provider",
            "model_name",
            "model_version",
            "prompt_version",
            "tool_registry_version",
            "evidence_connections",
            "answer_problems",
            "model_summary",
            "tool_call_count",
            "input_token_count",
            "output_token_count",
            "terminal_reason",
            "result_evidence_ids",
            "result_digest",
            "started_at",
            "completed_at",
        ),
    ),
    "investigation_finding": (
        RecoveryInvestigationFinding,
        (
            "session_id",
            "position",
            "kind",
            "says",
            "subject",
            "other_subject",
            "amount_minor",
            "currency",
            "evidence_ids",
            "accepted",
            "refusals",
        ),
    ),
    "investigation_advice": (
        RecoveryInvestigationAdvice,
        ("session_id", "source", "position", "step", "accepted", "reasons", "evidence_ids"),
    ),
    "outcome_observation": (
        RecoveryOutcomeObservation,
        (
            "recovery_outcome_id",
            "recovery_action_id",
            "status",
            "attribution",
            "gross_recovered_minor",
            "reversed_minor",
            "duplicate_collection_prevented_minor",
            "payment_link_id",
            "provider_outcome_id",
            "evidence_event_ids",
            "observation_fingerprint",
            "occurred_at",
        ),
    ),
}


def bind(kind: str, record: object) -> SourceRecord:
    _, fields = _BOUND[kind]
    return SourceRecord(
        kind,
        str(record.id),  # type: ignore[attr-defined]
        canonical_hash({"kind": kind, **{name: getattr(record, name) for name in fields}}),
    )


def bind_all(kind: str, records: Iterable[object]) -> list[SourceRecord]:
    return [bind(kind, record) for record in records]


async def check_sources(session: AsyncSession, listed: Sequence[object]) -> list[ReceiptCheck]:
    """Hash the stored records again and compare them with what the receipt holds."""
    wanted: dict[str, dict[UUID, str]] = defaultdict(dict)
    unreadable: list[str] = []
    for item in listed:
        try:
            assert isinstance(item, Mapping)
            kind = str(item["kind"])
            _ = _BOUND[kind]
            wanted[kind][UUID(str(item["id"]))] = str(item["sha256"])
        except (AssertionError, KeyError, ValueError):
            unreadable.append(f"unknown_source:{str(item)[:60]}")
    changed, gone = [], []
    for kind, hashes in wanted.items():
        model, _ = _BOUND[kind]
        found = {
            row.id: bind(kind, row).sha256
            for row in await session.scalars(
                select(model).where(model.id.in_(hashes)).execution_options(populate_existing=True)
            )
        }
        for record_id, expected in hashes.items():
            if record_id not in found:
                gone.append(f"{kind}:{record_id}")
            elif found[record_id] != expected:
                changed.append(f"{kind}:{record_id}")
    if not listed:
        return [ReceiptCheck("evidence", CheckResult.NOT_APPLICABLE)]
    checks = []
    if changed:
        checks.append(
            ReceiptCheck("evidence_unchanged", CheckResult.FAILED, tuple(sorted(changed)))
        )
    else:
        checks.append(ReceiptCheck("evidence_unchanged", CheckResult.PASSED))
    if gone or unreadable:
        checks.append(
            ReceiptCheck(
                "evidence_available", CheckResult.UNAVAILABLE, tuple(sorted(gone + unreadable))
            )
        )
    else:
        checks.append(ReceiptCheck("evidence_available", CheckResult.PASSED))
    return checks
