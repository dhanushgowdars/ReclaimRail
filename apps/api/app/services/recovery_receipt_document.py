"""The form of a recovery receipt and the checks that need nothing but the receipt itself.

A receipt is one JSON document. Every section has its own SHA-256, and the document has one over
everything, so a change is found and the section can be named. The canonical form is the one of
the audit chain: sorted keys, no spaces, UTC times, no floating infinities.

A hash shows that a document is the same as before. It does not show who wrote it. Whoever can
write both the document and its hash can make a new pair that fits. See ``docs/contracts.md``.
"""

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Final
from uuid import UUID

from app.services.recovery_audit import normalize_recovery_audit_event_data

RECEIPT_SCHEMA: Final = "reclaimrail.recovery.receipt.v1"
# A later version adds its schema here and keeps the older ones, so old receipts stay readable.
SUPPORTED_SCHEMAS: Final = frozenset({RECEIPT_SCHEMA})
RECEIPT_EVENT: Final = "recovery.receipt.issued"


class ReceiptKind(StrEnum):
    """What the receipt is about. Only a ledger entry with provider evidence makes a recovery."""

    RECOVERED = "recovered"
    # Paid on the original order while our address was open, without the page's report (DEC-203).
    PAID_WHILE_ADDRESS_OPEN = "paid_while_address_open"
    RECOVERY_REVERSED = "recovery_reversed"
    ALREADY_PAID = "already_paid"
    # The purchase was paid without us, so no case was opened.
    NO_ACTION_NEEDED = "no_action_needed"
    ACTION_REJECTED = "action_rejected"
    ESCALATED = "escalated"
    CONTACT_STOPPED = "contact_stopped"
    WAITING = "waiting"
    RECOVERY_IN_PROGRESS = "recovery_in_progress"
    CLOSED_WITHOUT_PAYMENT = "closed_without_payment"
    # Nothing that was stored says what was decided.
    UNDECIDED = "undecided"


class ReceiptStage(StrEnum):
    IN_PROGRESS = "in_progress"
    # Closed is not the last word: a late payment or a refund leads to a new receipt.
    CLOSED = "closed"


class ReceiptStatus(StrEnum):
    VALID = "valid"
    MODIFIED = "modified_or_inconsistent"
    INCOMPLETE = "incomplete_or_unavailable"


class CheckResult(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    UNAVAILABLE = "unavailable"
    # The receipt has nothing of this kind.
    NOT_APPLICABLE = "not_applicable"


@dataclass(frozen=True, slots=True)
class ReceiptCheck:
    name: str
    result: CheckResult
    # Section names, record IDs or a reason code. Never content of a record.
    details: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SourceRecord:
    """A stored record that never changes after it was written, and the hash of its content."""

    kind: str
    record_id: str
    sha256: str

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.record_id}"

    def as_dict(self) -> dict[str, object]:
        return {"kind": self.kind, "id": self.record_id, "sha256": self.sha256}


@dataclass(frozen=True, slots=True)
class ReceiptIdentity:
    receipt_id: UUID
    number: int
    account_id: str | None
    purchase_id: UUID | None
    recovery_case_id: UUID | None


@dataclass(frozen=True, slots=True)
class ReceiptContent:
    """Everything a receipt says, before it gets a number and a place in the chain."""

    kind: ReceiptKind
    stage: ReceiptStage
    # What could not be shown because it was never stored. Nothing is filled in for it.
    missing: tuple[str, ...]
    sections: Mapping[str, Mapping[str, object]]

    @property
    def complete(self) -> bool:
        return not self.missing

    @property
    def sha256(self) -> str:
        """The same content has the same hash, whenever it is looked at."""
        return canonical_hash(
            {
                "schema": RECEIPT_SCHEMA,
                "kind": self.kind,
                "stage": self.stage,
                "missing": self.missing,
                "section_sha256": section_hashes(self.sections),
            }
        )


@dataclass(frozen=True, slots=True)
class AuditAnchor:
    """The last event of the case's audit chain when the receipt was written."""

    sequence_number: int
    event_hash: str


def canonical_bytes(value: Mapping[str, object]) -> bytes:
    return json.dumps(
        normalize_recovery_audit_event_data(value),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()


def canonical_hash(value: Mapping[str, object]) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def section_hashes(sections: Mapping[str, Mapping[str, object]]) -> dict[str, object]:
    return {name: canonical_hash(body) for name, body in sorted(sections.items())}


def build_document(
    identity: ReceiptIdentity,
    content: ReceiptContent,
    *,
    issued_at: datetime,
    previous_receipt_sha256: str | None,
    anchor: AuditAnchor | None,
) -> dict[str, object]:
    return normalize_recovery_audit_event_data(
        {
            "schema": RECEIPT_SCHEMA,
            "header": {
                "receipt_id": identity.receipt_id,
                "number": identity.number,
                "account_id": identity.account_id,
                "purchase_id": identity.purchase_id,
                "recovery_case_id": identity.recovery_case_id,
                "kind": content.kind,
                "stage": content.stage,
                "complete": content.complete,
                "missing": content.missing,
                "content_sha256": content.sha256,
                "issued_at": issued_at,
                "previous_receipt_sha256": previous_receipt_sha256,
                "audit_anchor": (
                    {
                        "sequence_number": anchor.sequence_number,
                        "event_hash": anchor.event_hash,
                    }
                    if anchor is not None
                    else None
                ),
            },
            "sections": dict(content.sections),
            "section_sha256": section_hashes(content.sections),
        }
    )


def check_document(document: Mapping[str, object], *, stored_sha256: str) -> list[ReceiptCheck]:
    """Whether the document still has the hashes that it was issued with."""
    schema = document.get("schema")
    if schema not in SUPPORTED_SCHEMAS:
        # Not a sign of a change. This version of the product cannot judge it.
        return [
            ReceiptCheck("schema", CheckResult.UNAVAILABLE, (f"not_supported:{str(schema)[:80]}",))
        ]
    header, sections = document.get("header"), document.get("sections")
    listed = document.get("section_sha256")
    if not (
        isinstance(header, Mapping)
        and isinstance(sections, Mapping)
        and isinstance(listed, Mapping)
    ):
        return [ReceiptCheck("schema", CheckResult.FAILED, ("not_a_receipt",))]
    computed: dict[str, object] = {
        str(name): canonical_hash(body) if isinstance(body, Mapping) else None
        for name, body in sections.items()
    }
    wrong = tuple(
        sorted(
            name
            for name in computed.keys() | listed.keys()
            if computed.get(name) != listed.get(name)
        )
    )
    content = canonical_hash(
        {
            "schema": schema,
            "kind": header.get("kind"),
            "stage": header.get("stage"),
            "missing": header.get("missing"),
            "section_sha256": computed,
        }
    )
    return [
        ReceiptCheck("schema", CheckResult.PASSED),
        _check("sections", not wrong, wrong),
        _check("content", content == header.get("content_sha256"), ("content_sha256",)),
        _check("document", canonical_hash(document) == stored_sha256, ("document_sha256",)),
    ]


def _check(name: str, passed: bool, details: Iterable[str] = ()) -> ReceiptCheck:
    return ReceiptCheck(
        name,
        CheckResult.PASSED if passed else CheckResult.FAILED,
        () if passed else tuple(details),
    )


def overall_status(checks: Sequence[ReceiptCheck], *, complete: bool) -> ReceiptStatus:
    """A change outweighs a gap, and a gap outweighs everything that fits."""
    results = {check.result for check in checks}
    if CheckResult.FAILED in results:
        return ReceiptStatus.MODIFIED
    if CheckResult.UNAVAILABLE in results or not complete:
        return ReceiptStatus.INCOMPLETE
    return ReceiptStatus.VALID
