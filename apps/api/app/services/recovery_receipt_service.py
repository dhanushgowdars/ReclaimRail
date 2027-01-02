"""Issues, reads and verifies receipts of whole recoveries.

A receipt is written when something changed, never afterwards for old cases, and never changed.
It reads what the product stored and allows nothing. The hash of a case's receipt is written into
the audit chain of the case, which is the anchor that a check compares it with.
"""

import logging
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final
from uuid import UUID, uuid4

from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from app.db.models.investigation import RecoveryInvestigationSession
from app.db.models.payment import PaymentAttempt, PaymentStateTransition
from app.db.models.payment_truth import PaymentTruthSnapshotRecord
from app.db.models.purchase import Purchase, PurchaseStatus
from app.db.models.recovery import RecoveryAuditActor, RecoveryAuditEvent, RecoveryCase
from app.db.models.recovery_decision import RecoveryDecisionRecord
from app.db.models.recovery_receipt import RecoveryReceipt
from app.domain.payments import PaymentState
from app.services.blind_messages import waits_for_a_decision
from app.services.recovery_audit import RecoveryAuditChainEntry, verify_recovery_audit_chain
from app.services.recovery_audit_store import (
    RecoveryAuditAppendRequest,
    append_recovery_audit_event,
    load_recovery_audit_chain,
)
from app.services.recovery_receipt_builder import (
    PreparedReceipt,
    prepare_case_receipt,
    prepare_purchase_receipt,
)
from app.services.recovery_receipt_document import (
    RECEIPT_EVENT,
    RECEIPT_SCHEMA,
    CheckResult,
    ReceiptCheck,
    ReceiptIdentity,
    ReceiptStatus,
    build_document,
    canonical_hash,
    check_document,
    overall_status,
)
from app.services.recovery_receipt_sources import check_sources

LOGGER = logging.getLogger(__name__)
SessionFactory = async_sessionmaker[AsyncSession]

# Cases that were finished before receipts existed get none.
LOOK_BACK: Final = timedelta(days=7)
# A record can be committed a little after the time that it carries.
OVERLAP: Final = timedelta(minutes=10)
LISTED: Final = 50


# --- Issuing. -----------------------------------------------------------------------------------


async def _newest(
    session: AsyncSession, *, recovery_case_id: UUID | None, purchase_id: UUID | None
) -> RecoveryReceipt | None:
    subject = (
        RecoveryReceipt.recovery_case_id == recovery_case_id
        if recovery_case_id is not None
        else and_(
            RecoveryReceipt.recovery_case_id.is_(None), RecoveryReceipt.purchase_id == purchase_id
        )
    )
    receipt: RecoveryReceipt | None = await session.scalar(
        select(RecoveryReceipt).where(subject, RecoveryReceipt.superseded_at.is_(None))
    )
    return receipt


async def _store(
    session: AsyncSession,
    prepared: PreparedReceipt,
    recovery_case: RecoveryCase | None,
    *,
    issued_at: datetime,
) -> RecoveryReceipt | None:
    """Write a new version, or only note that nothing changed. The caller holds the lock."""
    case_id = recovery_case.id if recovery_case is not None else None
    content = prepared.content
    before = await _newest(session, recovery_case_id=case_id, purchase_id=prepared.purchase_id)
    seen: dict[str, Any] = {
        "seen_case_version": recovery_case.version if recovery_case is not None else None,
        "seen_purchase_version": prepared.seen_purchase_version,
        "seen_decision_id": prepared.seen_decision_id,
        "seen_audit_sequence": (
            prepared.anchor.sequence_number if prepared.anchor is not None else None
        ),
    }
    if before is not None and before.content_sha256 == content.sha256:
        before.checked_at = max(before.checked_at, issued_at)
        for name, value in seen.items():
            setattr(before, name, value)
        await session.flush()
        return None
    number = 1
    if before is not None:
        number, issued_at = before.receipt_number + 1, max(issued_at, before.issued_at)
        before.superseded_at = issued_at
        await session.flush()
    identity = ReceiptIdentity(uuid4(), number, prepared.account_id, prepared.purchase_id, case_id)
    previous = before.document_sha256 if before is not None else None
    document = build_document(
        identity,
        content,
        issued_at=issued_at,
        previous_receipt_sha256=previous,
        anchor=prepared.anchor,
    )
    receipt = RecoveryReceipt(
        id=identity.receipt_id,
        account_id=identity.account_id,
        purchase_id=identity.purchase_id,
        recovery_case_id=identity.recovery_case_id,
        receipt_number=number,
        schema_version=RECEIPT_SCHEMA,
        kind=content.kind.value,
        stage=content.stage.value,
        missing=list(content.missing),
        document=document,
        document_sha256=canonical_hash(document),
        content_sha256=content.sha256,
        previous_receipt_sha256=previous,
        issued_at=issued_at,
        checked_at=issued_at,
        **seen,
    )
    session.add(receipt)
    await session.flush()
    if case_id is not None:
        event = await append_recovery_audit_event(
            session,
            recovery_case_id=case_id,
            request=RecoveryAuditAppendRequest(
                event_type=RECEIPT_EVENT,
                actor_type=RecoveryAuditActor.SYSTEM,
                event_data={
                    "receipt_id": receipt.id,
                    "receipt_number": number,
                    "document_sha256": receipt.document_sha256,
                    "kind": receipt.kind,
                    "stage": receipt.stage,
                },
                occurred_at=issued_at,
            ),
        )
        receipt.seen_audit_sequence = event.sequence_number
        await session.flush()
    return receipt


async def issue_case_receipt(
    session: AsyncSession, *, recovery_case_id: UUID, issued_at: datetime
) -> RecoveryReceipt | None:
    """A new version of the receipt of one case. None: nothing changed, or the case is in use."""
    recovery_case = await session.scalar(
        select(RecoveryCase)
        .where(RecoveryCase.id == recovery_case_id)
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )
    if recovery_case is None:
        return None
    prepared = await prepare_case_receipt(session, recovery_case, as_of=issued_at)
    return await _store(session, prepared, recovery_case, issued_at=issued_at)


async def issue_purchase_receipt(
    session: AsyncSession, *, purchase_id: UUID, issued_at: datetime
) -> RecoveryReceipt | None:
    """The receipt of a paid purchase that needed no case."""
    purchase = await session.scalar(
        select(Purchase)
        .where(Purchase.id == purchase_id)
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )
    if purchase is None:
        return None
    prepared = await prepare_purchase_receipt(session, purchase, as_of=issued_at)
    return await _store(session, prepared, None, issued_at=issued_at)


async def _due_cases(
    session: AsyncSession, *, reference_time: datetime, limit: int
) -> tuple[UUID, ...]:
    """Cases whose newest receipt may no longer say everything, the longest unseen first."""
    receipt, decision = RecoveryReceipt, RecoveryDecisionRecord
    own, root, member = aliased(Purchase), aliased(Purchase), aliased(Purchase)
    since = receipt.checked_at - OVERLAP
    truth_changed = (
        select(PaymentTruthSnapshotRecord.id)
        .join(PaymentAttempt, PaymentAttempt.id == PaymentTruthSnapshotRecord.payment_attempt_id)
        .outerjoin(member, member.id == PaymentAttempt.purchase_id)
        .where(
            PaymentTruthSnapshotRecord.resolved_at > since,
            or_(
                PaymentAttempt.id == RecoveryCase.payment_attempt_id,
                member.id == root.id,
                member.joined_into_id == root.id,
            ),
        )
        .exists()
    )
    investigated = (
        select(RecoveryInvestigationSession.id)
        .where(
            RecoveryInvestigationSession.recovery_case_id == RecoveryCase.id,
            RecoveryInvestigationSession.completed_at > since,
        )
        .exists()
    )
    happened = (
        select(RecoveryAuditEvent.id)
        .where(
            RecoveryAuditEvent.recovery_case_id == RecoveryCase.id,
            RecoveryAuditEvent.sequence_number > func.coalesce(receipt.seen_audit_sequence, 0),
        )
        .exists()
    )
    return tuple(
        await session.scalars(
            select(RecoveryCase.id)
            .outerjoin(
                receipt,
                (receipt.recovery_case_id == RecoveryCase.id) & receipt.superseded_at.is_(None),
            )
            .outerjoin(
                decision,
                (decision.recovery_case_id == RecoveryCase.id) & decision.ended_at.is_(None),
            )
            .outerjoin(own, own.id == RecoveryCase.purchase_id)
            .outerjoin(root, root.id == func.coalesce(own.joined_into_id, own.id))
            .where(
                or_(
                    receipt.id.is_(None) & (RecoveryCase.updated_at >= reference_time - LOOK_BACK),
                    receipt.seen_case_version != RecoveryCase.version,
                    receipt.id.is_not(None)
                    & or_(
                        receipt.seen_decision_id.is_distinct_from(decision.id),
                        receipt.seen_purchase_version.is_distinct_from(root.version)
                        # Records of two shops: nothing is read, so no version was seen.
                        & receipt.seen_purchase_version.is_not(None),
                        truth_changed,
                        investigated,
                        happened,
                    ),
                )
            )
            .order_by(func.coalesce(receipt.checked_at, RecoveryCase.updated_at), RecoveryCase.id)
            .limit(limit)
        )
    )


async def _due_purchases(
    session: AsyncSession, *, reference_time: datetime, limit: int
) -> tuple[UUID, ...]:
    """Paid purchases with a failed attempt for which nobody had to open a case."""
    receipt, member, failed = RecoveryReceipt, aliased(Purchase), PaymentStateTransition
    members = (
        select(member.id)
        .where(or_(member.id == Purchase.id, member.joined_into_id == Purchase.id))
        .correlate(Purchase)
    )
    return tuple(
        await session.scalars(
            select(Purchase.id)
            .outerjoin(
                receipt,
                (receipt.purchase_id == Purchase.id)
                & receipt.recovery_case_id.is_(None)
                & receipt.superseded_at.is_(None),
            )
            .where(
                Purchase.status == PurchaseStatus.PAID.value,
                Purchase.joined_into_id.is_(None),
                or_(
                    receipt.id.is_(None) & (Purchase.paid_at >= reference_time - LOOK_BACK),
                    receipt.seen_purchase_version != Purchase.version,
                    select(PaymentTruthSnapshotRecord.id)
                    .join(
                        PaymentAttempt,
                        PaymentAttempt.id == PaymentTruthSnapshotRecord.payment_attempt_id,
                    )
                    .where(
                        PaymentAttempt.purchase_id.in_(members),
                        PaymentTruthSnapshotRecord.resolved_at > receipt.checked_at - OVERLAP,
                    )
                    .exists(),
                ),
                ~select(RecoveryCase.id).where(RecoveryCase.purchase_id.in_(members)).exists(),
                select(failed.id)
                .join(PaymentAttempt, PaymentAttempt.id == failed.payment_attempt_id)
                .where(
                    PaymentAttempt.purchase_id.in_(members),
                    failed.resulting_state == PaymentState.FAILED.value,
                )
                .exists(),
            )
            .order_by(func.coalesce(receipt.checked_at, Purchase.paid_at), Purchase.id)
            .limit(limit)
        )
    )


@dataclass(frozen=True, slots=True)
class ReceiptBatchResult:
    issued: int = 0
    unchanged: int = 0
    failed: int = 0


async def issue_due_receipts(
    session_factory: SessionFactory, *, reference_time: datetime, batch_size: int = 25
) -> ReceiptBatchResult:
    """Write what changed since the last look. It changes no case and asks no provider."""
    async with session_factory() as session:
        cases = await _due_cases(session, reference_time=reference_time, limit=batch_size)
        purchases = await _due_purchases(session, reference_time=reference_time, limit=batch_size)
    issued = unchanged = failed = 0
    for case_id, purchase_id in [(item, None) for item in cases] + [
        (None, item) for item in purchases
    ]:
        try:
            async with session_factory.begin() as session:
                if case_id is not None:
                    receipt = await issue_case_receipt(
                        session, recovery_case_id=case_id, issued_at=reference_time
                    )
                else:
                    assert purchase_id is not None
                    receipt = await issue_purchase_receipt(
                        session, purchase_id=purchase_id, issued_at=reference_time
                    )
            issued += receipt is not None
            unchanged += receipt is None
        except Exception:
            failed += 1
            LOGGER.exception("Could not write the receipt of %s", case_id or purchase_id)
    return ReceiptBatchResult(issued, unchanged, failed)


# --- Reading. A shop only finds its own receipts. ------------------------------------------------


async def list_receipts(
    session: AsyncSession,
    *,
    recovery_case_id: UUID | None = None,
    purchase_id: UUID | None = None,
    order_id: str | None = None,
    account_id: str | None = None,
    limit: int = LISTED,
    offset: int = 0,
) -> tuple[RecoveryReceipt, ...]:
    """The newest first. For one case, purchase or order every version, for a shop the newest one
    of each receipt."""
    return tuple(
        await session.scalars(
            _asked_receipts(
                recovery_case_id=recovery_case_id,
                purchase_id=purchase_id,
                order_id=order_id,
                account_id=account_id,
            )
            .order_by(
                RecoveryReceipt.issued_at.desc(),
                RecoveryReceipt.receipt_number.desc(),
                RecoveryReceipt.id.desc(),
            )
            .limit(limit)
            .offset(offset)
        )
    )


async def count_receipts(
    session: AsyncSession,
    *,
    recovery_case_id: UUID | None = None,
    purchase_id: UUID | None = None,
    account_id: str | None = None,
) -> int:
    """How many receipts the same list has on all its pages together."""
    asked = _asked_receipts(
        recovery_case_id=recovery_case_id, purchase_id=purchase_id, account_id=account_id
    )
    return await session.scalar(asked.with_only_columns(func.count())) or 0


def subjects_of_receipts(receipt_ids: Collection[UUID]) -> Select[Any]:
    """What a receipt is about, as ``evidence_origin`` and ``shop_order_numbers`` ask for it.

    A receipt names the purchase of its time. If that was joined since, its payments moved.
    """
    return (
        select(
            RecoveryReceipt.id.label("key"),
            func.coalesce(Purchase.joined_into_id, RecoveryReceipt.purchase_id).label(
                "purchase_id"
            ),
            RecoveryCase.payment_attempt_id.label("payment_id"),
        )
        .select_from(RecoveryReceipt)
        .outerjoin(Purchase, Purchase.id == RecoveryReceipt.purchase_id)
        .outerjoin(RecoveryCase, RecoveryCase.id == RecoveryReceipt.recovery_case_id)
        .where(RecoveryReceipt.id.in_(receipt_ids))
    )


def _asked_receipts(
    *,
    recovery_case_id: UUID | None = None,
    purchase_id: UUID | None = None,
    order_id: str | None = None,
    account_id: str | None = None,
) -> Select[tuple[RecoveryReceipt]]:
    subjects = 3 - [recovery_case_id, purchase_id, order_id].count(None)
    if subjects > 1 or (subjects == 0 and account_id is None):
        raise ValueError("Name exactly one of a case, a purchase or an order, or a shop")
    if subjects == 0:
        return select(RecoveryReceipt).where(
            RecoveryReceipt.account_id == account_id,
            RecoveryReceipt.superseded_at.is_(None),
            ~waits_for_a_decision(),
        )
    if recovery_case_id is not None:
        subject = RecoveryReceipt.recovery_case_id == recovery_case_id
    else:
        named = select(Purchase.id).where(
            Purchase.id == purchase_id
            if purchase_id is not None
            else or_(
                and_(Purchase.reference_type == "order", Purchase.provider_reference == order_id),
                Purchase.id.in_(
                    select(PaymentAttempt.purchase_id).where(
                        PaymentAttempt.provider_order_id == order_id
                    )
                ),
            )
        )
        # Receipts from before two orders were joined name the purchase of that time.
        roots = select(func.coalesce(Purchase.joined_into_id, Purchase.id)).where(
            Purchase.id.in_(named)
        )
        subject = RecoveryReceipt.purchase_id.in_(
            select(Purchase.id).where(
                or_(Purchase.id.in_(roots), Purchase.joined_into_id.in_(roots))
            )
        )
        if purchase_id is not None:
            subject = or_(subject, RecoveryReceipt.purchase_id == purchase_id)
    query = select(RecoveryReceipt).where(subject, ~waits_for_a_decision())
    if account_id is not None:
        query = query.where(RecoveryReceipt.account_id == account_id)
    return query


async def load_receipt(
    session: AsyncSession, *, receipt_id: UUID, account_id: str | None = None
) -> RecoveryReceipt | None:
    """None when it does not exist, and just the same when it belongs to another shop."""
    query = select(RecoveryReceipt).where(RecoveryReceipt.id == receipt_id)
    if account_id is not None:
        query = query.where(RecoveryReceipt.account_id == account_id)
    receipt: RecoveryReceipt | None = await session.scalar(query)
    return receipt


# --- Verifying. ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ReceiptVerification:
    status: ReceiptStatus
    # Whether what was issued is unchanged, apart from what was missing when it was issued.
    integrity: ReceiptStatus
    checks: tuple[ReceiptCheck, ...]
    # What the receipt itself says it could not show.
    missing: tuple[str, ...]
    # Nothing outside this database confirms the hash unless the caller brought one.
    compared_with_outside_hash: bool


def _check_row(receipt: RecoveryReceipt, header: Mapping[str, object]) -> ReceiptCheck:
    """The columns are what lists and access checks use, so they must say what the document says."""
    expected: dict[str, object] = {
        "receipt_id": str(receipt.id),
        "number": receipt.receipt_number,
        "account_id": receipt.account_id,
        "purchase_id": str(receipt.purchase_id) if receipt.purchase_id is not None else None,
        "recovery_case_id": (
            str(receipt.recovery_case_id) if receipt.recovery_case_id is not None else None
        ),
        "kind": receipt.kind,
        "stage": receipt.stage,
        "missing": receipt.missing,
        "content_sha256": receipt.content_sha256,
        "previous_receipt_sha256": receipt.previous_receipt_sha256,
    }
    wrong = tuple(name for name, value in expected.items() if header.get(name) != value)
    return ReceiptCheck("identity", CheckResult.FAILED if wrong else CheckResult.PASSED, wrong)


async def _check_previous(session: AsyncSession, receipt: RecoveryReceipt) -> ReceiptCheck:
    if receipt.receipt_number == 1 and receipt.previous_receipt_sha256 is None:
        return ReceiptCheck("previous_receipt", CheckResult.NOT_APPLICABLE)
    subject = (
        RecoveryReceipt.recovery_case_id == receipt.recovery_case_id
        if receipt.recovery_case_id is not None
        else and_(
            RecoveryReceipt.recovery_case_id.is_(None),
            RecoveryReceipt.purchase_id == receipt.purchase_id,
        )
    )
    previous = await session.scalar(
        select(RecoveryReceipt).where(
            subject, RecoveryReceipt.receipt_number == receipt.receipt_number - 1
        )
    )
    if previous is None:
        return ReceiptCheck("previous_receipt", CheckResult.UNAVAILABLE, ("not_stored",))
    # Hashed again: the older document may have been changed and its column left alone.
    fits = canonical_hash(previous.document) == receipt.previous_receipt_sha256
    return ReceiptCheck(
        "previous_receipt",
        CheckResult.PASSED if fits else CheckResult.FAILED,
        () if fits else (str(previous.id),),
    )


def _check_audit(
    receipt: RecoveryReceipt,
    header: Mapping[str, object],
    chain: tuple[RecoveryAuditChainEntry, ...],
) -> list[ReceiptCheck]:
    if receipt.recovery_case_id is None:
        # Without a case there is no audit chain. Only a later receipt holds this one's hash.
        return [ReceiptCheck("audit_chain", CheckResult.NOT_APPLICABLE)]
    if not chain:
        return [ReceiptCheck("audit_chain", CheckResult.UNAVAILABLE, ("no_event_is_stored",))]
    walked = verify_recovery_audit_chain(chain)
    checks = [
        ReceiptCheck("audit_chain", CheckResult.PASSED)
        if walked.valid
        else ReceiptCheck(
            "audit_chain",
            CheckResult.FAILED,
            (walked.reason.value, f"event:{walked.broken_sequence_number}"),
        )
    ]
    anchor = header.get("audit_anchor")
    if isinstance(anchor, Mapping):
        number = anchor.get("sequence_number")
        fits = isinstance(number, int) and 1 <= number <= len(chain)
        fits = fits and chain[int(str(number)) - 1].event_hash == anchor.get("event_hash")
        checks.append(
            ReceiptCheck(
                "audit_anchor",
                CheckResult.PASSED if fits else CheckResult.FAILED,
                () if fits else (f"event:{number}",),
            )
        )
    recorded = [
        item.event_data.get("document_sha256")
        for item in chain
        if item.event_type == RECEIPT_EVENT and item.event_data.get("receipt_id") == str(receipt.id)
    ]
    # The hash is written in the same transaction, so a receipt without it was not issued by us.
    fits = recorded == [canonical_hash(receipt.document)]
    checks.append(
        ReceiptCheck(
            "recorded_in_audit_chain",
            CheckResult.PASSED if fits else CheckResult.FAILED,
            () if fits else ("another_hash" if recorded else "not_recorded",),
        )
    )
    return checks


async def verify_receipt(
    session: AsyncSession, receipt: RecoveryReceipt, *, expected_sha256: str | None = None
) -> ReceiptVerification:
    """Check the document, its place among the others, and every record that it binds."""
    document = receipt.document
    checks = check_document(document, stored_sha256=receipt.document_sha256)
    header, sections = document.get("header"), document.get("sections")
    readable = checks[0].result is CheckResult.PASSED
    if readable and isinstance(header, Mapping) and isinstance(sections, Mapping):
        checks.append(_check_row(receipt, header))
        checks.append(await _check_previous(session, receipt))
        chain = (
            await load_recovery_audit_chain(session, recovery_case_id=receipt.recovery_case_id)
            if receipt.recovery_case_id is not None
            else ()
        )
        checks += _check_audit(receipt, header, chain)
        listed = sections.get("sources")
        records = listed.get("records") if isinstance(listed, Mapping) else None
        checks += await check_sources(session, records if isinstance(records, list) else [])
    if expected_sha256 is not None:
        same = canonical_hash(document) == expected_sha256.strip().casefold()
        checks.append(
            ReceiptCheck(
                "outside_hash",
                CheckResult.PASSED if same else CheckResult.FAILED,
                () if same else ("not_the_document_that_the_holder_knows",),
            )
        )
    return ReceiptVerification(
        status=overall_status(checks, complete=not receipt.missing),
        integrity=overall_status(checks, complete=True),
        checks=tuple(checks),
        missing=tuple(receipt.missing),
        compared_with_outside_hash=expected_sha256 is not None,
    )
