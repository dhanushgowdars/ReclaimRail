"""Take in what a customer wrote to the shop, read it, and act with care.

The text is data. It can stop contact, ask for a payment check and pause recovery until a
person has read it. It can never confirm a payment, allow contact, create a link, send a
message, approve anything or refund money. Those decisions stay where they were: payment
truth, contact permission and the recovery rules.
"""

import hashlib
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final, Literal, Self, TypedDict, Unpack
from uuid import UUID, uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import ColumnElement, Select, String, cast, exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.customer_message import (
    CustomerMessage,
    CustomerMessageAIJob,
    CustomerMessageReading,
)
from app.db.models.payment import PaymentAttempt
from app.db.models.payment_promise import NoticedStopReview, PaymentPromiseRecord
from app.db.models.payment_truth import (
    PaymentEvidenceRecord,
    PaymentTruthReconciliationState,
    PaymentTruthSnapshotRecord,
)
from app.db.models.purchase import Purchase, PurchaseReferenceType
from app.db.models.recovery import RecoveryAuditActor, RecoveryCase
from app.domain.customer_messages.ai_modes import outcome_of
from app.domain.customer_messages.baseline import RuleReader, read_by_rules
from app.domain.customer_messages.claims import (
    PAID_KINDS,
    REFUSED_FINDINGS,
    SUCCESS_TRUTHS,
    AssessmentFinding,
    Caution,
    CheckedClaim,
    ClaimKind,
    CustomerClaim,
    MessageReader,
    MessageReading,
    PauseState,
    PaymentFact,
    ReadingRequest,
    ReviewReason,
    caution_for,
    check_claim,
    has_a_deadline,
    pause_kind,
    review_assessments,
    validate_reading,
    with_added_caution,
)
from app.domain.customer_messages.explanation import (
    SHOWN_AFTERWARDS,
    MessageExplanation,
    MessageState,
    explain,
)
from app.domain.customer_messages.redaction import MAXIMUM_MESSAGE_LENGTH, redact_message
from app.domain.investigation import InvestigationToolObservation
from app.domain.payments import PaymentState
from app.domain.promises.promise import HOLDING, PromiseReason, PromiseState
from app.domain.recovery.contracts import PaymentTruthState
from app.services.awaited_readings import (
    is_held_for_its_reading,
    reading_is_abandoned,
    shop_lets_a_model_add_care,
)
from app.services.blind_messages import HIDDEN_REASON, is_blind
from app.services.contact_permission_service import (
    MAY_BE_A_STOP,
    newer_yes,
    record_customer_stop,
)
from app.services.customer_message_limits import MessageLimits, message_uses, next_utc_day, take
from app.services.customer_message_readers import BoundedLookup, attempt_reading
from app.services.decision_source import DecisionSource, reading_source
from app.services.message_link_store import keep_links
from app.services.message_question import ask_about
from app.services.payment_truth_reconciliation import request_payment_checks
from app.services.purchase_service import TERMINAL_CASE_STATUS_VALUES, merchant_purchase_reference
from app.services.recovery_audit_store import (
    RecoveryAuditAppendRequest,
    append_recovery_audit_event,
)
from app.services.recovery_investigation_tools import execute_investigation_tool
from app.services.recovery_limits import customer_message_is_open

SessionFactory = async_sessionmaker[AsyncSession]

MAXIMUM_CLOCK_DIFFERENCE: Final = timedelta(minutes=5)
DEFAULT_READER_TIMEOUT: Final = timedelta(seconds=20)
DEFAULT_PAUSE_LIMIT: Final = timedelta(hours=24)
DEFAULT_AI_JOB_LIFETIME: Final = timedelta(hours=1)
_DAY_IS_OPEN: Final = frozenset({PromiseState.NEEDS_PERSON.value, PromiseState.PROPOSED.value})
PURCHASE_REFERENCE: Final = r"^[^\x00-\x1f]{1,200}$"


class IncomingCustomerMessage(BaseModel):
    """What a shop sends. There is no field for a name, a number or an address."""

    model_config = ConfigDict(extra="forbid")

    message_id: str = Field(pattern=r"^[A-Za-z0-9._:-]{1,128}$")
    order_id: str | None = Field(default=None, pattern=r"^order_[A-Za-z0-9_]{1,120}$")
    purchase_number: str | None = Field(default=None, pattern=PURCHASE_REFERENCE)
    channel: Literal["sms", "email", "whatsapp", "chat", "phone", "other"]
    # Cleaning can shorten a text, so the exact limit is checked after it.
    text: str = Field(min_length=1, max_length=MAXIMUM_MESSAGE_LENGTH * 2, repr=False)
    sent_at: AwareDatetime

    @model_validator(mode="after")
    def names_one_purchase(self) -> Self:
        if (self.order_id is None) == (self.purchase_number is None):
            raise ValueError("Name the purchase by order_id or by purchase_number")
        return self


MESSAGE_RESOLVED_EVENT: Final = "customer.message.resolved"


class UnknownPurchaseError(LookupError):
    """No such purchase at this shop. Another shop's purchase looks exactly the same."""


class MessageFinding(StrEnum):
    """What a person found in a message that may be a stop."""

    HARMLESS = "harmless"


class MessageConflictError(ValueError):
    pass


class MessageLimitError(RuntimeError):
    """Over the daily limit, and recovery of this purchase is paused already. Nothing is stored."""

    def __init__(self, limit: str, *, again_at: datetime) -> None:
        super().__init__(limit)
        self.limit, self.again_at = limit, again_at


@dataclass(frozen=True, slots=True)
class IngestedMessage:
    message_id: UUID
    duplicate: bool
    contact_stopped: bool
    review_reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Subject:
    """The purchase a message is about, locked with its recovery cases."""

    named: Purchase
    purchase_ids: frozenset[UUID]
    cases: tuple[RecoveryCase, ...]

    @property
    def root_id(self) -> UUID:
        return self.named.joined_into_id or self.named.id


def _require_aware(value: datetime) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("The time must be timezone-aware")


async def _find_purchase_id(
    session: AsyncSession, *, account_id: str, message: IncomingCustomerMessage
) -> UUID:
    if message.order_id is not None:
        kind, reference = PurchaseReferenceType.ORDER, message.order_id
    else:
        kind = PurchaseReferenceType.MERCHANT
        reference = merchant_purchase_reference(account_id, message.purchase_number or "")
    purchase_id = await session.scalar(
        select(Purchase.id).where(
            Purchase.provider == "razorpay",
            Purchase.reference_type == kind.value,
            Purchase.provider_reference == reference,
            # The account comes from the signature. An order without a known account fails too.
            Purchase.account_id == account_id,
        ),
    )
    if purchase_id is None:
        raise UnknownPurchaseError("This shop has no such purchase")
    return purchase_id


async def lock_subject(session: AsyncSession, purchase_id: UUID) -> Subject:
    """Lock in the order every other path uses: cases first, then the purchase."""
    root_id = await session.scalar(
        select(Purchase.joined_into_id).where(Purchase.id == purchase_id),
    )
    ids = [purchase_id, *([root_id] if root_id is not None else [])]
    cases = tuple(
        await session.scalars(
            select(RecoveryCase)
            .where(RecoveryCase.purchase_id.in_(ids))
            .order_by(RecoveryCase.id)
            .with_for_update(),
        ),
    )
    named: Purchase | None = None
    for item in ids:
        locked = await session.scalar(
            select(Purchase).where(Purchase.id == item).with_for_update(),
        )
        named = named or locked
    assert named is not None
    return Subject(
        named=named, purchase_ids=await _whole_purchase(session, purchase_id), cases=cases
    )


async def _whole_purchase(session: AsyncSession, purchase_id: UUID) -> frozenset[UUID]:
    """Every order row of the purchase that this row belongs to."""
    root_id = await session.scalar(
        select(func.coalesce(Purchase.joined_into_id, Purchase.id)).where(
            Purchase.id == purchase_id
        ),
    )
    return frozenset(
        await session.scalars(
            select(Purchase.id).where(
                or_(Purchase.id == root_id, Purchase.joined_into_id == root_id),
            ),
        ),
    )


def _returned(payment: PaymentAttempt) -> int | None:
    if payment.refund_started_minor or payment.refund_unclear_minor:
        return None
    if payment.current_state == PaymentState.REFUNDED.value:
        # Also a row from before the amount was kept. "Refunded" is always the whole payment.
        return payment.amount_minor
    return payment.amount_refunded_minor


async def _payments_that_settled(
    session: AsyncSession, purchase_ids: frozenset[UUID]
) -> tuple[PaymentAttempt | None, ...]:
    """The payments that a purchase names as paid. None: one is named and we do not have it.

    A payment of our link belongs to an order of its own, so it is not among those of the purchase.
    """
    rows = await session.execute(
        select(
            Purchase.account_id,
            Purchase.paid_provider_payment_id,
            Purchase.possible_double_payment_id,
        ).where(Purchase.id.in_(purchase_ids))
    )
    shop_of = {item: account for account, *ids in rows.tuples() for item in ids if item is not None}
    found = {
        item.provider_payment_id: item
        for item in await session.scalars(
            select(PaymentAttempt).where(PaymentAttempt.provider_payment_id.in_(shop_of))
        )
        if item.account_id in {None, shop_of[item.provider_payment_id]}
    }
    return tuple(found.get(item) for item in sorted(shop_of))


def _returned_of_the_purchase(
    own: PaymentAttempt, settled: Sequence[PaymentAttempt | None], *, recovered: bool
) -> int | None:
    """For a success: what went back of it and of the payments that the purchase names as paid.

    A payment on our link is among those, and "recovered" says nothing about the first payment.
    """
    behind = [
        item
        for item in settled
        if item is None or item.provider_payment_id != own.provider_payment_id
    ]
    taken = {PaymentState.CAPTURED.value, PaymentState.REFUNDED.value}
    if not recovered or own.current_state in taken:
        behind.append(own)
    amounts = [(item.amount_minor, _returned(item)) for item in behind if item is not None]
    if not behind or None in behind or any(returned is None for _, returned in amounts):
        return None
    if all(returned == amount for amount, returned in amounts):
        return own.amount_minor
    # Never the whole, because something was kept.
    return min(sum(returned or 0 for _, returned in amounts), own.amount_minor - 1)


async def load_payment_facts(
    session: AsyncSession, *, purchase_ids: frozenset[UUID]
) -> tuple[PaymentFact, ...]:
    """The stored truth of every known payment of a purchase, with its evidence."""
    truth, control = PaymentTruthSnapshotRecord, PaymentTruthReconciliationState
    # Only verified evidence of the payment itself counts, whatever a snapshot refers to.
    verified = (
        select(func.array_agg(cast(PaymentEvidenceRecord.id, String)))
        .where(
            PaymentEvidenceRecord.payment_attempt_id == PaymentAttempt.id,
            PaymentEvidenceRecord.verified.is_(True),
        )
        .correlate(PaymentAttempt)
        .scalar_subquery()
    )
    last_seen = (
        select(func.max(PaymentEvidenceRecord.observed_at))
        .where(
            PaymentEvidenceRecord.payment_attempt_id == PaymentAttempt.id,
            PaymentEvidenceRecord.verified.is_(True),
        )
        .correlate(PaymentAttempt)
        .scalar_subquery()
    )
    rows = await session.execute(
        select(PaymentAttempt, truth, func.greatest(last_seen, control.last_success_at), verified)
        # A payment without a decision is still a payment that we know.
        .outerjoin(truth, truth.payment_attempt_id == PaymentAttempt.id)
        .outerjoin(control, control.payment_attempt_id == PaymentAttempt.id)
        .where(PaymentAttempt.purchase_id.in_(purchase_ids))
        .order_by(PaymentAttempt.id, truth.version.desc())
        .distinct(PaymentAttempt.id),
    )
    found = rows.tuples().all()
    succeeded = {truth_state.value for truth_state in SUCCESS_TRUTHS}
    settled = (
        await _payments_that_settled(session, purchase_ids)
        if any(snapshot is not None and snapshot.state in succeeded for _, snapshot, *_ in found)
        else ()
    )
    return tuple(
        PaymentFact(
            evidence_ids=(
                tuple(item for item in snapshot.evidence_refs if item in set(proofs or ()))
                if snapshot is not None
                else ()
            ),
            account_id=attempt.account_id,
            purchase_id=attempt.purchase_id,
            payment_id=attempt.provider_payment_id,
            truth=PaymentTruthState(snapshot.state) if snapshot is not None else None,
            amount_minor=attempt.amount_minor,
            seen_at=seen_at,
            returned_minor=(
                _returned_of_the_purchase(
                    attempt,
                    settled,
                    recovered=snapshot.state == PaymentTruthState.RECOVERY_CONFIRMED.value,
                )
                if snapshot is not None and snapshot.state in succeeded
                else _returned(attempt)
            ),
        )
        for attempt, snapshot, seen_at, proofs in found
        if attempt.purchase_id is not None
    )


def check_all(
    claims: Sequence[CustomerClaim],
    facts: Sequence[PaymentFact],
    *,
    account_id: str,
    purchase_ids: frozenset[UUID],
    sent_at: datetime,
    checked_at: datetime,
) -> tuple[CheckedClaim, ...]:
    return tuple(
        check_claim(
            claim,
            facts,
            account_id=account_id,
            purchase_ids=purchase_ids,
            sent_at=sent_at,
            checked_at=checked_at,
        )
        for claim in claims
    )


def _stored_claim(
    item: CheckedClaim, finding: AssessmentFinding | None = None
) -> dict[str, object]:
    """The words are left out, so deleting the text deletes them everywhere."""
    claim = item.claim
    return {
        "kind": claim.kind.value,
        "certainty": claim.certainty.value,
        "start": claim.start,
        "end": claim.end,
        "amount_minor": claim.amount_minor,
        "payment_reference": claim.payment_reference,
        "verdict": item.verdict.value,
        "reason": item.reason,
        "evidence_ids": list(item.evidence_ids),
        # A model's own conclusion, kept only to show that it was compared and, if so, refused.
        "assessment": claim.assessment.value if claim.assessment is not None else None,
        "assessment_finding": finding.value if finding is not None else None,
    }


async def save_reading(
    session: AsyncSession,
    *,
    message_id: UUID,
    reader: str,
    version: str,
    reading: MessageReading | None,
    checked: Sequence[CheckedClaim],
    failure: str | None,
    shadow: bool,
    read_at: datetime,
    findings: Sequence[AssessmentFinding | None] | None = None,
    receipt: dict[str, object] | None = None,
) -> bool:
    """Save what one reader found, once. False when this reader was here before."""
    return bool(
        await session.scalar(
            insert(CustomerMessageReading)
            .values(
                id=uuid4(),
                message_id=message_id,
                reader=reader,
                reader_version=version,
                outcome=reading.outcome.value if reading is not None else "failed",
                reason=reading.reason if reading is not None else failure,
                complete=reading.complete if reading is not None else False,
                languages=list(reading.languages) if reading is not None else [],
                claims=[
                    _stored_claim(item, finding)
                    for item, finding in zip(
                        checked, findings or [None] * len(checked), strict=True
                    )
                ],
                receipt=receipt,
                shadow=shadow,
                read_at=read_at,
            )
            .on_conflict_do_nothing(constraint="uq_customer_message_readings_reader")
            .returning(CustomerMessageReading.id),
        ),
    )


async def audit_message(
    session: AsyncSession,
    *,
    cases: Sequence[RecoveryCase],
    event_type: str,
    actor: RecoveryAuditActor,
    data: dict[str, object],
    occurred_at: datetime,
) -> None:
    """Add an event to the open case, or to the last one. Without a case the message is proof."""
    if not cases:
        return
    recovery_case = max(
        cases, key=lambda item: (item.status not in TERMINAL_CASE_STATUS_VALUES, item.opened_at)
    )
    await append_recovery_audit_event(
        session,
        recovery_case_id=recovery_case.id,
        request=RecoveryAuditAppendRequest(
            event_type=event_type, actor_type=actor, event_data=data, occurred_at=occurred_at
        ),
    )


async def ingest_customer_message(
    session: AsyncSession,
    *,
    account_id: str,
    message: IncomingCustomerMessage,
    received_at: datetime,
    retention: timedelta,
    limits: MessageLimits | None = None,
    pause_limit: timedelta = DEFAULT_PAUSE_LIMIT,
    compare_with_ai: timedelta | None = None,
    model_may_add_care: bool = True,
) -> IngestedMessage:
    """Store a message once and act on it in the same transaction, without any provider.

    ``account_id`` is the shop that signed the request. ``compare_with_ai`` also queues the message
    for the AI reader, for that long at most. The rules have acted before anybody looks at it.
    ``model_may_add_care``: false if this installation only compares, whatever the shop chose.
    """
    _require_aware(received_at)
    if message.sent_at > received_at + MAXIMUM_CLOCK_DIFFERENCE:
        raise ValueError("The message was sent in the future")
    redacted = redact_message(message.text)
    digest = hashlib.sha256(redacted.text.encode()).hexdigest()
    purchase_id = await _find_purchase_id(session, account_id=account_id, message=message)
    subject = await lock_subject(session, purchase_id)

    message_id = await session.scalar(
        insert(CustomerMessage)
        .values(
            id=uuid4(),
            account_id=account_id,
            shop_message_id=message.message_id,
            purchase_id=purchase_id,
            channel=message.channel,
            text=redacted.text,
            text_sha256=digest,
            removed_details=redacted.removed,
            text_expires_at=received_at + retention,
            sent_at=message.sent_at,
            received_at=received_at,
        )
        .on_conflict_do_nothing(constraint="uq_customer_messages_shop_message")
        .returning(CustomerMessage.id),
    )
    if message_id is None:
        return await _known_message(
            session,
            account_id=account_id,
            shop_message_id=message.message_id,
            purchase_id=purchase_id,
            digest=digest,
        )

    reading = validate_reading(redacted.text, read_by_rules(redacted.text))
    checked = check_all(
        reading.claims,
        await load_payment_facts(session, purchase_ids=subject.purchase_ids),
        account_id=account_id,
        purchase_ids=subject.purchase_ids,
        sent_at=message.sent_at,
        checked_at=received_at,
    )
    caution = alone = caution_for(reading, checked)
    # Counted after reading, so that a clear stop works however many messages came before it.
    over = await take(
        session,
        message_uses(limits or MessageLimits(), purchase_id=subject.root_id, account_id=account_id),
        at=received_at,
    )
    if over is not None and not caution.stop_contact:
        if await customer_message_is_open(session, subject.root_id):
            raise MessageLimitError(over.name, again_at=next_utc_day(received_at))
        # Nothing else holds recovery back, and this message may matter. It is kept and pauses.
        caution = replace(
            caution,
            review=tuple(
                item
                for item in ReviewReason
                if item in {*caution.review, ReviewReason.TOO_MANY_MESSAGES}
            ),
        )
    await save_reading(
        session,
        message_id=message_id,
        reader=RuleReader.name,
        version=RuleReader.version,
        reading=reading,
        checked=checked,
        failure=None,
        shadow=False,
        read_at=received_at,
    )
    await _apply(
        session,
        message_id=message_id,
        account_id=account_id,
        subject=subject,
        caution=caution,
        at=received_at,
        pause_limit=pause_limit,
    )
    if compare_with_ai is not None and over is None:
        session.add(
            CustomerMessageAIJob(
                message_id=message_id,
                state="queued",
                next_attempt_at=received_at,
                give_up_at=received_at + compare_with_ai,
                holds_contact=(
                    model_may_add_care and await shop_lets_a_model_add_care(session, account_id)
                ),
                created_at=received_at,
            ),
        )
    await audit_message(
        session,
        cases=subject.cases,
        event_type="customer.message.received",
        actor=RecoveryAuditActor.SYSTEM,
        data={
            "message_id": str(message_id),
            "channel": message.channel,
            "text_sha256": digest,
            "reader": f"{RuleReader.name}/{RuleReader.version}",
            "claims": [
                {"kind": item.claim.kind.value, "verdict": item.verdict.value} for item in checked
            ],
            "contact_stopped": caution.stop_contact,
            "payment_check_requested": caution.check_payment,
            "review_reasons": [reason.value for reason in caution.review],
            "over_limit": over.name if over is not None else None,
        },
        occurred_at=received_at,
    )
    # Last, when everything is done: an error in it takes nothing along.
    await keep_links(
        session,
        message_id=message_id,
        account_id=account_id,
        reader=RuleReader.name,
        reader_version=RuleReader.version,
        text=redacted.text,
        sent_at=message.sent_at,
        reading=reading,
        caution=alone,
        cases=subject.cases,
        at=received_at,
    )
    await ask_about(
        session, message_id=message_id, account_id=account_id, caution=caution, at=received_at
    )
    return IngestedMessage(
        message_id=message_id,
        duplicate=False,
        contact_stopped=caution.stop_contact,
        review_reasons=tuple(reason.value for reason in caution.review),
    )


async def _known_message(
    session: AsyncSession,
    *,
    account_id: str,
    shop_message_id: str,
    purchase_id: UUID,
    digest: str,
) -> IngestedMessage:
    """The same message again changes nothing. Another text under its ID is refused."""
    stored = (
        await session.scalars(
            select(CustomerMessage).where(
                CustomerMessage.account_id == account_id,
                CustomerMessage.shop_message_id == shop_message_id,
            ),
        )
    ).one()
    if stored.purchase_id != purchase_id or stored.text_sha256 not in {None, digest}:
        raise MessageConflictError("This message ID was already used for another message")
    return IngestedMessage(
        message_id=stored.id,
        duplicate=True,
        contact_stopped=stored.contact_stopped,
        review_reasons=tuple(stored.review_reasons),
    )


async def _apply(
    session: AsyncSession,
    *,
    message_id: UUID,
    account_id: str,
    subject: Subject,
    caution: Caution,
    at: datetime,
    pause_limit: timedelta,
) -> None:
    if caution.stop_contact:
        await record_customer_stop(
            session,
            purchase_id=subject.named.id,
            account_id=account_id,
            cases=subject.cases,
            message_id=message_id,
            recorded_at=at,
        )
    if caution.check_payment:
        await request_payment_checks(session, purchase_ids=subject.purchase_ids, requested_at=at)
    await session.execute(
        update(CustomerMessage)
        .where(CustomerMessage.id == message_id)
        .values(
            contact_stopped=caution.stop_contact,
            payment_check_requested=caution.check_payment,
            review_reasons=[reason.value for reason in caution.review],
            pause_state=(PauseState.WAITING if caution.review else PauseState.NONE).value,
            pause_due_at=at + pause_limit if has_a_deadline(caution.review, ()) else None,
        ),
    )


# --- Other readers: a single model call, or a model that looks things up step by step. ----------


def _case_lookup(
    session_factory: SessionFactory, *, recovery_case_id: UUID, cutoff_at: datetime
) -> BoundedLookup:
    """The existing read-only tools, for one case, one cutoff and a few calls."""

    async def look_up(
        tool_name: str, arguments: Mapping[str, object]
    ) -> InvestigationToolObservation:
        async with session_factory() as session:
            return await execute_investigation_tool(
                session,
                recovery_case_id=recovery_case_id,
                evidence_cutoff_at=cutoff_at,
                tool_name=tool_name,
                arguments=arguments,
            )

    return BoundedLookup(look_up)


async def add_reading(
    session_factory: SessionFactory,
    *,
    message_id: UUID,
    reader: MessageReader,
    read_at: datetime,
    shadow: bool = True,
    timeout: timedelta = DEFAULT_READER_TIMEOUT,
    pause_limit: timedelta = DEFAULT_PAUSE_LIMIT,
) -> bool:
    """Let another reader look at a stored message. It can only add caution.

    The rules have acted long before, so a slow, broken or missing provider changes nothing.
    No transaction is open while the reader works. A reader that finds a "stop" the rules
    missed pauses recovery for a person; it does not write a permission record itself.
    Returns False when there is nothing to read or this reader was here before.
    """
    _require_aware(read_at)
    async with session_factory() as session:
        stored = await session.get(CustomerMessage, message_id)
        if stored is None or stored.text is None or stored.text_expires_at <= read_at:
            return False
        if await session.scalar(
            select(CustomerMessageReading.id).where(
                CustomerMessageReading.message_id == message_id,
                CustomerMessageReading.reader == reader.name,
                CustomerMessageReading.reader_version == reader.version,
            ),
        ):
            return False
        text, sent_at, account_id = stored.text, stored.sent_at, stored.account_id
        purchase_id = stored.purchase_id
        purchase_ids = await _whole_purchase(session, purchase_id)
        facts = await load_payment_facts(session, purchase_ids=purchase_ids)
        case_id = await session.scalar(
            select(RecoveryCase.id)
            .where(RecoveryCase.purchase_id.in_(purchase_ids))
            .order_by(RecoveryCase.opened_at.desc())
            .limit(1),
        )

    look_up = (
        _case_lookup(session_factory, recovery_case_id=case_id, cutoff_at=read_at)
        if case_id is not None
        else None
    )
    attempt = await attempt_reading(
        reader,
        ReadingRequest(
            message_id=message_id,
            text=text,
            sent_at=sent_at,
            facts=facts,
            look_up=look_up,
            case_id=case_id,
        ),
        timeout=timeout,
    )
    reading = attempt.reading
    # A model is compared with what it was shown, not with what came in while it was thinking.
    findings = review_assessments(
        check_all(
            reading.claims if reading is not None else (),
            facts,
            account_id=account_id,
            purchase_ids=purchase_ids,
            sent_at=sent_at,
            checked_at=read_at,
        ),
        facts,
        looked_up=look_up.evidence_ids if look_up is not None else (),
    )

    async with session_factory.begin() as session:
        subject = await lock_subject(session, purchase_id)
        checked = check_all(
            reading.claims if reading is not None else (),
            await load_payment_facts(session, purchase_ids=subject.purchase_ids),
            account_id=account_id,
            purchase_ids=subject.purchase_ids,
            sent_at=sent_at,
            checked_at=read_at,
        )
        if not await save_reading(
            session,
            message_id=message_id,
            reader=reader.name,
            version=reader.version,
            reading=reading,
            checked=checked,
            failure=attempt.failure,
            shadow=shadow,
            read_at=read_at,
            findings=findings,
            receipt=attempt.receipt(),
        ):
            return False
        if reading is None:
            return True
        caution = caution_for(reading, checked)
        if not shadow:
            await add_caution(
                session,
                message_id=message_id,
                reader=f"{reader.name}/{reader.version}",
                subject=subject,
                caution=caution,
                at=read_at,
                pause_limit=pause_limit,
            )
        await keep_links(
            session,
            message_id=message_id,
            account_id=account_id,
            reader=reader.name,
            reader_version=reader.version,
            text=text,
            sent_at=sent_at,
            reading=reading,
            caution=caution,
            cases=subject.cases,
            at=read_at,
        )
        await ask_about(
            session, message_id=message_id, account_id=account_id, caution=caution, at=read_at
        )
    return True


async def add_caution(
    session: AsyncSession,
    *,
    message_id: UUID,
    reader: str,
    subject: Subject,
    caution: Caution,
    at: datetime,
    pause_limit: timedelta,
    actor: RecoveryAuditActor = RecoveryAuditActor.AGENT,
) -> tuple[str, ...]:
    """What another reader asks for beyond the rules. It returns what that changed, if anything.

    It can hold recovery for a person and ask for a look at the payment. There is no way from here
    to end contact, a pause or a check, and none to a payment, an approval or a message.
    """
    stored = await session.get(
        CustomerMessage, message_id, with_for_update=True, populate_existing=True
    )
    if stored is None or stored.resolved_at is not None:
        return ()  # A person has read the whole message already.
    before = Caution(
        stop_contact=stored.contact_stopped,
        check_payment=stored.payment_check_requested,
        review=tuple(ReviewReason(item) for item in stored.review_reasons),
    )
    after = with_added_caution(before, caution)
    added = [item.value for item in after.review if item not in before.review]
    asks = after.check_payment and not before.check_payment
    if asks:
        stored.payment_check_requested = True
        await request_payment_checks(session, purchase_ids=subject.purchase_ids, requested_at=at)
    changed = (*(["payment_check"] if asks else []), *(f"held:{item}" for item in added))
    if not changed:
        return ()
    by_reader = added
    if ReviewReason.MONEY_RETURNED.value in added and await _rules_saw_a_payment(
        session, message_id
    ):
        # Our records changed since the rules read it. No model found that.
        by_reader = [item for item in added if item != ReviewReason.MONEY_RETURNED.value]
    stored.review_reasons = [*stored.review_reasons, *added]
    stored.ai_review_reasons = [*stored.ai_review_reasons, *by_reader]
    if added and stored.pause_state == PauseState.NONE.value:
        stored.pause_state = PauseState.WAITING.value
        if has_a_deadline(after.review, map(ReviewReason, by_reader)):
            stored.pause_due_at = at + pause_limit
    await audit_message(
        session,
        cases=subject.cases,
        event_type="customer.message.caution_added",
        actor=actor,
        data={
            "message_id": str(message_id),
            "reader": reader,
            "review_reasons": added,
            "payment_check_requested": asks,
        },
        occurred_at=at,
    )
    return changed


async def _rules_saw_a_payment(session: AsyncSession, message_id: UUID) -> bool:
    readings = await session.scalars(
        select(CustomerMessageReading.claims).where(
            CustomerMessageReading.message_id == message_id,
            CustomerMessageReading.reader == RuleReader.name,
        )
    )
    return any(claim.get("kind") in PAID_KINDS for claims in readings for claim in claims)


NO_READER: Final = "no_model"


async def give_to_a_person(
    session: AsyncSession,
    *,
    message_id: UUID,
    reader: str,
    subject: Subject,
    at: datetime,
    pause_limit: timedelta,
    actor: RecoveryAuditActor = RecoveryAuditActor.SYSTEM,
) -> None:
    """Contact waited for an answer that did not come. Nothing new if it is held anyway."""
    message = await session.get_one(CustomerMessage, message_id, with_for_update=True)
    if message.contact_stopped or set(message.review_reasons) & set(MAY_BE_A_STOP):
        return
    await add_caution(
        session,
        message_id=message_id,
        reader=reader,
        subject=subject,
        caution=Caution(
            stop_contact=False,
            check_payment=False,
            review=(ReviewReason.MODEL_GAVE_NO_ANSWER,),
        ),
        at=at,
        pause_limit=pause_limit,
        actor=actor,
    )


# --- When a pause waits too long. ---------------------------------------------------------------


async def due_pauses(session: AsyncSession, *, now: datetime, batch_size: int = 50) -> list[UUID]:
    return list(
        await session.scalars(
            select(CustomerMessage.id)
            .where(
                CustomerMessage.pause_due_at <= now,
                CustomerMessage.pause_state.in_(
                    [PauseState.WAITING.value, PauseState.ESCALATED.value]
                ),
            )
            .order_by(CustomerMessage.pause_due_at, CustomerMessage.id)
            .limit(batch_size),
        ),
    )


async def move_pause_up(
    session_factory: SessionFactory,
    *,
    message_id: UUID,
    now: datetime,
    pause_limit: timedelta = DEFAULT_PAUSE_LIMIT,
) -> PauseState | None:
    """The time of a pause is over: look again by rules and evidence, then move it up.

    It never ends here. Nothing is sent, allowed or planned; the message waits for a person, more
    visibly than before. None: somebody else was faster, or a person answered.
    """
    _require_aware(now)
    async with session_factory.begin() as session:
        purchase_id = await session.scalar(
            select(CustomerMessage.purchase_id).where(CustomerMessage.id == message_id),
        )
        if purchase_id is None:
            return None
        subject = await lock_subject(session, purchase_id)
        stored = await session.get_one(CustomerMessage, message_id, with_for_update=True)
        state = PauseState(stored.pause_state)
        if (
            stored.pause_due_at is None
            or stored.pause_due_at > now
            or state not in {PauseState.WAITING, PauseState.ESCALATED}
        ):
            return None
        found: list[str] = []
        if state is PauseState.WAITING:
            found = await _look_again(session, stored, subject=subject, now=now)
            stored.pause_state, stored.pause_escalated_at = PauseState.ESCALATED.value, now
            stored.pause_due_at = now + pause_limit
        else:
            stored.pause_state, stored.pause_due_at = PauseState.OVERDUE.value, None
        await audit_message(
            session,
            cases=subject.cases,
            event_type=f"customer.message.pause_{stored.pause_state}",
            actor=RecoveryAuditActor.SYSTEM,
            data={
                "message_id": str(message_id),
                "waiting_since": stored.received_at.isoformat(),
                "review_reasons": list(stored.review_reasons),
                "ai_review_reasons": list(stored.ai_review_reasons),
                "found_again_by_rules": found,
                "contact_allowed_by_this": False,
            },
            occurred_at=now,
        )
        return PauseState(stored.pause_state)


async def _look_again(
    session: AsyncSession, stored: CustomerMessage, *, subject: Subject, now: datetime
) -> list[str]:
    """The rules once more, with the evidence of now. They may find more, never less."""
    await request_payment_checks(session, purchase_ids=subject.purchase_ids, requested_at=now)
    stored.payment_check_requested = True
    if stored.text is None or stored.text_expires_at <= now:
        return []
    reading = validate_reading(stored.text, read_by_rules(stored.text))
    again = caution_for(
        reading,
        check_all(
            reading.claims,
            await load_payment_facts(session, purchase_ids=subject.purchase_ids),
            account_id=stored.account_id,
            purchase_ids=subject.purchase_ids,
            sent_at=stored.sent_at,
            checked_at=now,
        ),
    )
    before = Caution(stored.contact_stopped, True, ())
    found = [item.value for item in with_added_caution(before, again).review]
    stored.review_reasons = list(dict.fromkeys([*stored.review_reasons, *found]))
    stored.ai_review_reasons = [item for item in stored.ai_review_reasons if item not in found]
    return found


# --- For people. -------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ClaimView:
    kind: str
    certainty: str
    # None after the text was deleted.
    quote: str | None
    amount_minor: int | None
    payment_reference: str | None
    # Compared with the evidence of this moment, not of the moment the message came in.
    verdict: str
    reason: str
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ReadingView:
    """Who read the message, what it saw, and whether that changed anything."""

    source: DecisionSource
    # Its name and version, as a gate or a review names it.
    reader: str
    outcome: str
    # Why there is no reading, or why it abstained. Never a word of the message or of a provider.
    reason: str | None
    understood: bool
    languages: tuple[str, ...]
    # Its quoted words as they stand in our text, and our verdict on them. It gives none itself.
    claims: tuple[ClaimView, ...]
    # Recorded for comparison only. False: the rules, or a model that could add care.
    shadow: bool
    # Conclusions about the payment that the evidence does not carry. They were not used.
    refused_conclusions: int
    read_at: datetime


@dataclass(frozen=True, slots=True)
class AIComparisonView:
    """How far the comparison with the AI came. ``changed`` in the receipt says what it added."""

    state: str
    reason: str | None
    attempts: int
    receipt: dict[str, object] | None


@dataclass(frozen=True, slots=True)
class OpenDecisionView:
    """Something about this message that only a person decides."""

    # "read_the_message", "is_it_a_stop" or "which_day".
    question: str
    because: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CustomerMessageView:
    message_id: UUID
    account_id: str
    purchase_id: UUID
    recovery_case_id: UUID | None
    channel: str
    text: str | None
    removed_details: dict[str, int]
    text_deleted_after: datetime
    sent_at: datetime
    received_at: datetime
    languages: tuple[str, ...]
    understood: bool
    claims: tuple[ClaimView, ...]
    readings: tuple[ReadingView, ...]
    contact_stopped: bool
    payment_check_requested: bool
    review_reasons: tuple[str, ...]
    # Why it waits, or waited: mandatory, contact ended, or only not understood.
    pause_kind: str | None
    pause_state: str
    # Only a pause caused by language or an AI has one. It then moves up; it does not end.
    pause_due_at: datetime | None
    pause_escalated_at: datetime | None
    ai_review_reasons: tuple[str, ...]
    ai_comparison: AIComparisonView | None
    # What came of asking an AI, in one word. The reasons stand in the comparison and the reading.
    # None: hidden until a person has decided.
    ai_outcome: str | None
    # The same line for every such message, also if no model read it.
    shown_after_the_decision: str | None
    needs_person: bool
    person_decides: tuple[OpenDecisionView, ...]
    # As far as this message goes: "ended", "waits" or "goes_on".
    contact: str
    # The same in plain words: what was said, confirmed, open and done, and what comes next.
    explanation: MessageExplanation
    resolved_at: datetime | None
    resolved_by: str | None
    resolution: str | None


class MessageOrder(StrEnum):
    # Those moved up first, then the longest waiting.
    URGENT_FIRST = "urgent_first"
    OLDEST_FIRST = "oldest_first"
    NEWEST_FIRST = "newest_first"


def _moved_up() -> ColumnElement[bool]:
    return CustomerMessage.pause_state.in_([PauseState.ESCALATED.value, PauseState.OVERDUE.value])


class AskedMessages(TypedDict, total=False):
    open_only: bool
    escalated_only: bool
    recovery_case_id: UUID | None
    message_id: UUID | None
    account_id: str | None


async def _asked_messages(
    session: AsyncSession,
    *,
    viewed_at: datetime,
    open_only: bool = True,
    escalated_only: bool = False,
    recovery_case_id: UUID | None = None,
    message_id: UUID | None = None,
    account_id: str | None = None,
) -> Select[tuple[CustomerMessage]] | None:
    """The messages that a list shows and a total counts, so both always mean the same ones.

    None: there is no such case. ``message_id`` names one message, whether it still waits or not.
    ``account_id`` leaves out every other shop.
    """
    _require_aware(viewed_at)
    query = select(CustomerMessage)
    if account_id is not None:
        query = query.where(CustomerMessage.account_id == account_id)
    if message_id is not None:
        query = query.where(CustomerMessage.id == message_id)
        open_only = escalated_only = False
    if escalated_only:
        query = query.where(_moved_up())
    if open_only:
        query = query.where(
            or_(
                func.cardinality(CustomerMessage.review_reasons) > 0,
                # No model answered in time, and no worker has handed it over yet.
                exists().where(
                    CustomerMessageAIJob.message_id == CustomerMessage.id,
                    reading_is_abandoned(viewed_at),
                ),
            ),
            CustomerMessage.resolved_at.is_(None),
        )
    if recovery_case_id is not None:
        purchase_id = await session.scalar(
            select(RecoveryCase.purchase_id).where(RecoveryCase.id == recovery_case_id),
        )
        if purchase_id is None:
            return None
        query = query.where(
            CustomerMessage.purchase_id.in_(await _whole_purchase(session, purchase_id)),
        )
    return query


async def list_customer_messages(
    session: AsyncSession,
    *,
    viewed_at: datetime,
    order: MessageOrder = MessageOrder.URGENT_FIRST,
    limit: int = 50,
    offset: int = 0,
    **asked: Unpack[AskedMessages],
) -> list[CustomerMessageView]:
    """Messages for a person, by default only those that wait for one."""
    query = await _asked_messages(session, viewed_at=viewed_at, **asked)
    if query is None:
        return []
    # The ID decides between equals, so that no message is on two pages or on none.
    waiting = (CustomerMessage.received_at, CustomerMessage.id)
    query = query.order_by(
        *{
            MessageOrder.URGENT_FIRST: (_moved_up().desc(), *waiting),
            MessageOrder.OLDEST_FIRST: waiting,
            MessageOrder.NEWEST_FIRST: tuple(column.desc() for column in waiting),
        }[order]
    )
    return [
        await view_customer_message(session, stored, viewed_at=viewed_at)
        for stored in (await session.scalars(query.limit(limit).offset(offset))).all()
    ]


async def count_customer_messages(
    session: AsyncSession, *, viewed_at: datetime, **asked: Unpack[AskedMessages]
) -> int:
    """How many messages the list has on all its pages together."""
    query = await _asked_messages(session, viewed_at=viewed_at, **asked)
    if query is None:
        return 0
    return await session.scalar(select(func.count()).select_from(query.subquery())) or 0


def _needs_person(stored: CustomerMessage) -> bool:
    return bool(stored.review_reasons) and stored.resolved_at is None


def _claim_views(
    reading: CustomerMessageReading,
    text: str | None,
    *,
    stored: CustomerMessage,
    facts: Sequence[PaymentFact],
    purchase_ids: frozenset[UUID],
    viewed_at: datetime,
) -> tuple[ClaimView, ...]:
    """The places a reader named, with the words that stand there and the verdict of now.

    The words always come from our text. They are shown only while it is the text that was read.
    """
    if text is not None and hashlib.sha256(text.encode()).hexdigest() != stored.text_sha256:
        text = None
    views = []
    for item in reading.claims:
        start, end = int(str(item["start"])), int(str(item["end"]))
        words = text[start:end] if text is not None and end <= len(text) else None
        claim = CustomerClaim.model_validate(
            {
                "kind": item["kind"],
                "certainty": item["certainty"],
                "start": start,
                "quote": words if words is not None else "·" * (end - start),
                "amount_minor": item["amount_minor"],
                "payment_reference": item["payment_reference"],
            },
        )
        (checked,) = check_all(
            (claim,),
            facts,
            account_id=stored.account_id,
            purchase_ids=purchase_ids,
            sent_at=stored.sent_at,
            checked_at=viewed_at,
        )
        views.append(
            ClaimView(
                kind=claim.kind.value,
                certainty=claim.certainty.value,
                quote=words,
                amount_minor=claim.amount_minor,
                payment_reference=claim.payment_reference,
                verdict=checked.verdict.value,
                reason=checked.reason,
                evidence_ids=checked.evidence_ids,
            ),
        )
    return tuple(views)


async def _left_for_a_person(
    session: AsyncSession,
    stored: CustomerMessage,
    others: Sequence[CustomerMessageReading],
    purchase_ids: Collection[UUID],
    *,
    awaited: bool,
    blind: bool,
) -> tuple[tuple[OpenDecisionView, ...], str, bool]:
    """What is still open about this message, whether contact goes on meanwhile, and whether a
    person has decided about a stop that only a model saw."""
    promise = await session.scalar(
        select(PaymentPromiseRecord).where(PaymentPromiseRecord.message_id == stored.id)
    )
    reviewed = await session.get(NoticedStopReview, stored.id)
    decisions = []
    if _needs_person(stored):
        decisions.append(OpenDecisionView("read_the_message", tuple(stored.review_reasons)))
    seen_by = [
        f"{item.reader}/{item.reader_version}"
        for item in others
        if any(claim.get("kind") == ClaimKind.STOP_CONTACT.value for claim in item.claims)
    ]
    if promise is not None and promise.noticed == PromiseReason.STOP_FIRST.value:
        seen_by = seen_by or ["promise"]
    if blind and not stored.contact_stopped:
        # Every such message gets this question. Otherwise the question would be the answer.
        decisions.append(OpenDecisionView("is_it_a_stop", ("asked_about_every_message",)))
    elif seen_by and reviewed is None and not stored.contact_stopped:
        decisions.append(OpenDecisionView("is_it_a_stop", tuple(seen_by)))
    if (
        promise is not None
        and promise.state in _DAY_IS_OPEN
        # Only a model read this day.
        and not (blind and promise.state == PromiseState.PROPOSED.value)
    ):
        decisions.append(
            OpenDecisionView("which_day", (HIDDEN_REASON if blind else promise.reason,))
        )
    if stored.contact_stopped and not await newer_yes(session, purchase_ids=purchase_ids):
        contact = "ended"
    elif (
        awaited
        or _needs_person(stored)
        or (promise is not None and PromiseState(promise.state) in HOLDING)
    ):
        contact = "waits"
    else:
        contact = "goes_on"
    return tuple(decisions), contact, reviewed is not None


async def view_customer_message(
    session: AsyncSession, stored: CustomerMessage, *, viewed_at: datetime
) -> CustomerMessageView:
    purchase_ids = await _whole_purchase(session, stored.purchase_id)
    found = await session.scalars(
        select(CustomerMessageReading)
        .where(CustomerMessageReading.message_id == stored.id)
        .order_by(CustomerMessageReading.read_at, CustomerMessageReading.id),
    )
    # The rules come first, also when both were stored in the same moment.
    readings = sorted(found, key=lambda item: item.reader != RuleReader.name)
    # The claims shown are always those of the rules.
    reading = next((item for item in readings if item.reader == RuleReader.name), None)
    job = await session.scalar(
        select(CustomerMessageAIJob).where(CustomerMessageAIJob.message_id == stored.id),
    )
    text = stored.text if stored.text_expires_at > viewed_at else None
    facts = await load_payment_facts(session, purchase_ids=purchase_ids)

    def claims_of(item: CustomerMessageReading) -> tuple[ClaimView, ...]:
        return _claim_views(
            item, text, stored=stored, facts=facts, purchase_ids=purchase_ids, viewed_at=viewed_at
        )

    blind = await is_blind(session, stored.id)
    if blind:
        readings = [item for item in readings if item.reader == RuleReader.name]
    others = [item for item in readings if item.reader != RuleReader.name]
    awaited = await is_held_for_its_reading(session, stored.id)
    decisions, contact, decided = await _left_for_a_person(
        session, stored, others, purchase_ids, awaited=awaited, blind=blind
    )
    compared = (job.receipt or {}) if job is not None and not blind else {}
    ai_outcome = outcome_of(
        reading=(others[-1].outcome, others[-1].reason) if others else None,
        job=(job.state, job.reason, job.attempt_count) if job is not None else None,
    )
    unread = (others[-1].receipt or {}).get("unread") if others else None
    explanation = explain(
        MessageState(
            contact=contact,
            stopped=stored.contact_stopped,
            resolved=stored.resolved_at is not None,
            replayed=bool(compared.get("recorded_answer")),
            payment_check_requested=stored.payment_check_requested,
            needs_person=_needs_person(stored),
            review_reasons=tuple(stored.review_reasons),
            ai_review_reasons=tuple(stored.ai_review_reasons),
            questions=tuple(item.question for item in decisions),
            ai_outcome=ai_outcome,
            assisted=bool(others) and not others[-1].shadow,
            added=compared.get("changed", "nothing") != "nothing",
            decided_about_stop=decided,
            waits_for_the_model=awaited,
            unread=tuple(str(item) for item in unread) if isinstance(unread, list) else (),
            shown_afterwards=blind,
        ),
        rules=claims_of(reading) if reading is not None else (),
        model=claims_of(others[-1]) if others else (),
    )
    return CustomerMessageView(
        message_id=stored.id,
        account_id=stored.account_id,
        purchase_id=stored.purchase_id,
        recovery_case_id=await session.scalar(
            select(RecoveryCase.id)
            .where(RecoveryCase.purchase_id.in_(purchase_ids))
            .order_by(RecoveryCase.opened_at.desc())
            .limit(1),
        ),
        channel=stored.channel,
        text=text,
        removed_details=stored.removed_details,
        text_deleted_after=stored.text_expires_at,
        sent_at=stored.sent_at,
        received_at=stored.received_at,
        languages=tuple(reading.languages) if reading is not None else (),
        understood=reading.complete if reading is not None else False,
        claims=claims_of(reading) if reading is not None else (),
        readings=tuple(
            ReadingView(
                source=reading_source(
                    rules=item.reader == RuleReader.name,
                    receipt=item.receipt,
                    failure=item.reason if item.outcome == "failed" else None,
                ),
                reader=f"{item.reader}/{item.reader_version}",
                outcome=item.outcome,
                reason=item.reason,
                understood=item.complete,
                languages=tuple(item.languages),
                claims=claims_of(item),
                shadow=item.shadow,
                refused_conclusions=sum(
                    claim.get("assessment_finding") in REFUSED_FINDINGS for claim in item.claims
                ),
                read_at=item.read_at,
            )
            for item in readings
        ),
        contact_stopped=stored.contact_stopped,
        payment_check_requested=stored.payment_check_requested,
        review_reasons=tuple(stored.review_reasons),
        pause_kind=pause_kind(
            contact_stopped=stored.contact_stopped,
            review=[ReviewReason(item) for item in stored.review_reasons],
        ),
        pause_state=stored.pause_state,
        pause_due_at=stored.pause_due_at,
        pause_escalated_at=stored.pause_escalated_at,
        ai_review_reasons=tuple(stored.ai_review_reasons),
        ai_comparison=(
            AIComparisonView(job.state, job.reason, job.attempt_count, job.receipt)
            if job is not None and not blind
            else None
        ),
        ai_outcome=None if blind else ai_outcome,
        shown_after_the_decision=SHOWN_AFTERWARDS if blind else None,
        needs_person=_needs_person(stored),
        person_decides=decisions,
        contact=contact,
        explanation=explanation,
        resolved_at=stored.resolved_at,
        resolved_by=stored.resolved_by,
        resolution=stored.resolution,
    )


async def _stop_seen_with_an_effect(session: AsyncSession, message_id: UUID) -> list[str]:
    """The models that saw a stop and may add care ("assist"). A compared reading asks nobody."""
    rows = await session.execute(
        select(CustomerMessageReading.reader, CustomerMessageReading.reader_version).where(
            CustomerMessageReading.message_id == message_id,
            CustomerMessageReading.reader != RuleReader.name,
            CustomerMessageReading.shadow.is_(False),
            CustomerMessageReading.claims.contains([{"kind": ClaimKind.STOP_CONTACT.value}]),
        )
    )
    return [f"{name}/{version}" for name, version in rows.tuples()]


async def _end_the_wait_for_a_model(
    session: AsyncSession, *, message_id: UUID, subject: Subject, at: datetime
) -> None:
    """A person does not have to wait for a model. Nothing if they were asked to read it anyway."""
    # ``lock_subject`` keeps everybody else away from this message.
    if (await session.get_one(CustomerMessage, message_id, populate_existing=True)).review_reasons:
        return
    job = await session.scalar(
        select(CustomerMessageAIJob)
        .where(CustomerMessageAIJob.message_id == message_id)
        .with_for_update()
    )
    if job is None or not job.holds_contact or job.finished_at is not None:
        return
    job.state, job.reason, job.finished_at = "fell_back", "a_person_was_faster", at
    job.lease_token = job.lease_expires_at = None
    # A stored decision of a person names what it was about.
    await give_to_a_person(
        session,
        message_id=message_id,
        reader=NO_READER,
        subject=subject,
        at=at,
        pause_limit=timedelta(0),
        actor=RecoveryAuditActor.OPERATOR,
    )


async def resolve_customer_message(
    session: AsyncSession,
    *,
    message_id: UUID,
    operator_id: str,
    reason: str,
    resolved_at: datetime,
    finding: MessageFinding | None = None,
) -> None:
    """A person has read the message. Only the pause ends: a stop and every other rule stay.

    ``finding`` is what they say about a message that may be a stop. Without it the message was
    read and nothing more, and a word about an address that waited for it does not leave.
    A stop that a model with an effect saw needs an answer here or before (``review_noticed_stop``):
    whether that model was right must not stay open while recovery goes on.
    """
    _require_aware(resolved_at)
    operator, explanation = " ".join(operator_id.split()), " ".join(reason.split())
    if not 1 <= len(operator) <= 128 or not 3 <= len(explanation) <= 1000:
        raise ValueError("An operator name and a reason are needed")
    purchase_id = await session.scalar(
        select(CustomerMessage.purchase_id).where(CustomerMessage.id == message_id),
    )
    if purchase_id is None:
        raise LookupError("There is no such customer message")
    subject = await lock_subject(session, purchase_id)
    # Before the message, as everywhere. A model that still reads it is too late from now on.
    await _end_the_wait_for_a_model(session, message_id=message_id, subject=subject, at=resolved_at)
    stored = await session.get_one(CustomerMessage, message_id, with_for_update=True)
    if not stored.review_reasons or stored.resolved_at is not None:
        raise MessageConflictError("This message is not waiting for a person")
    if finding is not None and not set(stored.review_reasons) & set(MAY_BE_A_STOP):
        raise ValueError("Only a message that may be a stop can be found harmless")
    seen_by = [] if stored.contact_stopped else await _stop_seen_with_an_effect(session, stored.id)
    if seen_by and finding is None:
        if await session.get(NoticedStopReview, stored.id) is None:
            raise MessageConflictError("A model saw a possible stop here. Say whether it is a stop")
    elif seen_by:
        await session.execute(
            insert(NoticedStopReview)
            .values(
                message_id=stored.id,
                account_id=stored.account_id,
                seen_by=seen_by,
                decision="no_stop",
                reviewed_by=operator,
                note=explanation,
                reviewed_at=resolved_at,
            )
            .on_conflict_do_nothing()
        )
    stored.resolved_at = resolved_at
    stored.resolved_by = operator
    stored.resolution = explanation
    stored.pause_state, stored.pause_due_at = PauseState.RESOLVED.value, None
    await audit_message(
        session,
        cases=subject.cases,
        event_type=MESSAGE_RESOLVED_EVENT,
        actor=RecoveryAuditActor.OPERATOR,
        data={
            "message_id": str(message_id),
            "operator_id": operator,
            "reason": explanation,
            "review_reasons": list(stored.review_reasons),
            "finding": finding.value if finding is not None else None,
        },
        occurred_at=resolved_at,
    )


async def forget_expired_message_texts(
    session_factory: SessionFactory, *, now: datetime, batch_size: int = 500
) -> int:
    """Delete texts whose time is over. What was understood and done stays."""
    _require_aware(now)
    expired = (
        select(CustomerMessage.id)
        .where(CustomerMessage.text.is_not(None), CustomerMessage.text_expires_at <= now)
        .order_by(CustomerMessage.text_expires_at)
        .limit(batch_size)
        .with_for_update(skip_locked=True)
    )
    async with session_factory.begin() as session:
        forgotten = await session.scalars(
            update(CustomerMessage)
            .where(CustomerMessage.id.in_(expired))
            .values(text=None, text_sha256=None)
            .returning(CustomerMessage.id),
        )
        return len(forgotten.all())
