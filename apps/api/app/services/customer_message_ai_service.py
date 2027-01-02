"""Let an AI read a stored message next to the rules, and write down how the two differ.

In "recorded" and "shadow" it has no effect: only its own queue, receipts and counters change. In
"assist" an answer can also add care: hold recovery of this purchase until a person has read the
message, and ask for a look at the payment (``add_caution``). It never ends a pause or contact, and
no payment, approval, amount or message is touched in any mode. What the rules did stays. In
"assist" contact with this customer also waits until the answer is there (``awaited_readings``). If
no usable one comes, a person gets the message: silence of a provider is no "nothing found".

**A reader that asks a provider needs a passed gate for exactly this reader**, and none has passed.
``gates`` is a parameter of the code. No setting, variable, table or request reaches it. It is asked
twice: with the mode of the shop when a job is claimed, and again directly before each request.

One request goes like this:

1. claim: lease the job, prepare the text, count the request against every limit, write the attempt;
2. ask, with no transaction open;
3. finish: only the holder of the lease may; anybody later is counted and not used.

A worker that dies between 1 and 3 leaves an attempt that nobody can judge. It is marked "unknown",
stays counted in full, and the job is tried again. That is safe: before 3 nothing has an effect, and
3 happens once.
"""

import hashlib
import json
import logging
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final
from uuid import UUID, uuid4

import httpx2
from sqlalchemy import ColumnElement, and_, func, or_, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.db.models.customer_message import (
    CustomerMessage,
    CustomerMessageAIAttempt,
    CustomerMessageAIJob,
)
from app.db.models.purchase import Purchase
from app.db.models.recovery import RecoveryAuditActor
from app.domain.customer_messages.ai_modes import AIMode, AIPart, Gate, fate_of, missing_gates
from app.domain.customer_messages.baseline import RuleReader, read_by_rules
from app.domain.customer_messages.claims import (
    Caution,
    CheckedClaim,
    MessageReader,
    MessageReading,
    ReadingRequest,
    caution_for,
    pause_kind,
    with_added_caution,
)
from app.domain.customer_messages.model_output import (
    ANSWER_SCHEMA,
    INSTRUCTION,
    prompt_fingerprint,
)
from app.domain.customer_messages.privacy import (
    NotSafeToSendError,
    PreparedText,
    PrivateReader,
    prepare_for_model,
)
from app.domain.customer_messages.shadow import ShadowAnswer, shadow_answer
from app.integrations.recorded_answers import RecordedTransport
from app.integrations.structured_output import StructuredTransport
from app.services.awaited_readings import reading_is_abandoned
from app.services.customer_message_ai_modes import (
    AIModes,
    AnswerRecord,
    Gates,
    ReaderMode,
    no_gate_has_passed,
)
from app.services.customer_message_limits import (
    MessageLimits,
    ai_uses,
    correct_tokens,
    limits_from,
    take,
)
from app.services.customer_message_readers import (
    ReadingAttempt,
    SingleCallReader,
    attempt_reading,
)
from app.services.customer_message_service import (
    DEFAULT_PAUSE_LIMIT,
    NO_READER,
    add_caution,
    audit_message,
    check_all,
    give_to_a_person,
    load_payment_facts,
    lock_subject,
    save_reading,
)
from app.services.message_link_store import keep_links
from app.services.message_question import ask_about
from app.services.payment_promise_store import StoredModes, without_long_waits
from app.services.provider_requests import (
    FailureClass,
    PausePolicy,
    classify_failure,
    connection_to,
    provider_answered,
    provider_failed,
    refuse_without_gate,
    resting,
)

LOGGER = logging.getLogger("reclaimrail.customer-message-ai")
SessionFactory = async_sessionmaker[AsyncSession]
Clock = Callable[[], datetime]

RECEIPT_VERSION: Final = "customer-message-comparison-v1"
# Time to store an answer after the reader's own timeout is over.
LEASE_MARGIN: Final = timedelta(seconds=60)


@dataclass(frozen=True, slots=True)
class AIReadingPolicy(PausePolicy):
    limits: MessageLimits = field(default_factory=MessageLimits)
    max_attempts: int = 3
    timeout: timedelta = timedelta(seconds=20)
    max_output_tokens: int = 2_048
    # For a pause that only an AI asked for, like for one that only language caused.
    pause_limit: timedelta = DEFAULT_PAUSE_LIMIT


def policy_from(settings: Settings) -> AIReadingPolicy:
    return AIReadingPolicy(
        limits=limits_from(settings),
        max_attempts=settings.customer_message_ai_max_attempts,
        timeout=timedelta(seconds=settings.customer_message_ai_timeout_seconds),
        max_output_tokens=settings.customer_message_ai_max_output_tokens,
        pause_limit=timedelta(hours=settings.customer_message_pause_hours),
    )


@dataclass(frozen=True, slots=True)
class OutsideReader:
    """A reader that sees only prepared text, and the provider and model it stands for."""

    reader: MessageReader
    provider: str
    model: str
    # The most that this reader may do here: play saved answers, compare, or add care.
    mode: AIMode = AIMode.SHADOW
    gates: Gates = no_gate_has_passed

    @property
    def version(self) -> str:
        """Names provider, model, prompt and privacy step. A gate is passed for one of these."""
        return f"{self.reader.name}/{self.reader.version}"

    def missing(self) -> tuple[Gate, ...]:
        return missing_gates(
            self.mode,
            part=AIPart.MESSAGE_READER,
            reader_version=self.version,
            passed=self.gates(AIPart.MESSAGE_READER),
        )


class GatedReader:
    """The last look before a request, whoever calls the reader and however old the job is."""

    def __init__(self, inner: MessageReader, gates: Gates) -> None:
        self.name, self.version = inner.name, inner.version
        self._inner, self._gates = inner, gates

    async def read(self, request: ReadingRequest) -> MessageReading:
        refuse_without_gate(AIPart.MESSAGE_READER, f"{self.name}/{self.version}", self._gates)
        return await self._inner.read(request)


# As wide as ``customer_message_readings.reader_version``.
MOST_OF_A_VERSION: Final = 64


def outside_reader(
    transport: StructuredTransport,
    *,
    gates: Gates = no_gate_has_passed,
    mode: AIMode = AIMode.SHADOW,
) -> OutsideReader:
    """The only way to build one, so no reader can skip the privacy step or repeat by itself.

    Only saved answers go without a gate, and they never have an effect. Every other transport
    counts as a provider, also one that nobody here knows.
    """
    if mode not in {AIMode.SHADOW, AIMode.ASSIST}:
        raise ValueError("A reader of messages compares or assists")
    reader = PrivateReader(SingleCallReader(transport, retries=0))
    if len(reader.version) > MOST_OF_A_VERSION:
        # It is found out here and not after a paid request whose answer cannot be stored.
        raise ValueError("The name of the model is too long to be stored with a reading")
    saved = isinstance(transport, RecordedTransport)
    return OutsideReader(
        reader if saved else GatedReader(reader, gates),
        transport.provider_name,
        transport.model_name,
        AIMode.RECORDED if saved else mode,
        gates,
    )


def shadow_transport(
    settings: Settings, *, http: httpx2.AsyncBaseTransport | None = None
) -> StructuredTransport:
    """The connection to the chosen provider. Building it asks nobody. ``http`` is for tests."""
    if problems := settings.message_shadow_problems():
        raise ValueError("; ".join(problems))
    return connection_to(
        settings.customer_message_ai_provider,
        settings.customer_message_ai_model,
        settings.ai_provider_keys(),
        max_output_tokens=settings.customer_message_ai_max_output_tokens,
        timeout_seconds=settings.customer_message_ai_timeout_seconds,
        http=http,
    )


def reader_from(settings: Settings, *, gates: Gates = no_gate_has_passed) -> OutsideReader | None:
    """None: switched off, or the settings do not fit together. Then the rules work alone.

    A reader is no permission: with the gates of today every request of the shadow reader is
    refused before it leaves.
    """
    if settings.customer_message_ai_mode == "off":
        return None
    if settings.customer_message_ai_mode == "recorded":
        return outside_reader(RecordedTransport())
    try:
        return outside_reader(
            shadow_transport(settings), gates=gates, mode=AIMode(settings.customer_message_ai_mode)
        )
    except ValueError as error:
        LOGGER.error("The reader of messages stays off: %s", error)
        return None


class JobResult(StrEnum):
    COMPARED = "compared"
    FELL_BACK = "fell_back"
    # Asked and failed for a reason that may pass.
    RETRY_LATER = "retry_later"
    # Not asked, because the provider is resting.
    POSTPONED = "postponed"
    # Somebody else took the job over. This answer was counted and not used.
    TOO_LATE = "too_late"


def wait_before_retry(policy: AIReadingPolicy, attempt: int, *, jitter: float) -> timedelta:
    """30 seconds, a minute, two minutes, …, and up to a fifth more so that workers spread out."""
    wait = min(policy.retry_max, policy.retry_base * 2.0 ** (attempt - 1))
    return wait * (1 + 0.2 * jitter)


# --- 1. Claim. ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Claim:
    job_id: UUID
    message_id: UUID
    token: UUID
    attempt_id: UUID
    attempt: int
    account_id: str
    purchase_id: UUID
    request: ReadingRequest
    prepared: PreparedText
    reserved_tokens: int
    started_at: datetime
    give_up_at: datetime
    # The mode of the shop when the request began.
    began: ReaderMode


@dataclass(frozen=True, slots=True)
class _NoAnswer:
    """The job is over, and contact waited for it. So the message goes to a person."""

    job_id: UUID
    message_id: UUID
    purchase_id: UUID
    reason: str
    # Also before its next try is due: nobody will make one.
    anyway: bool = False


def expected_tokens(text: str, policy: AIReadingPolicy) -> int:
    """On the careful side: the second run used about 1,000 tokens for the fixed part."""
    fixed = len(INSTRUCTION) + len(json.dumps(ANSWER_SCHEMA))
    return fixed // 3 + len(text) + 100 + policy.max_output_tokens


def _end(job: CustomerMessageAIJob, *, state: str, reason: str | None, at: datetime) -> None:
    job.state, job.reason, job.finished_at = state, reason, at
    job.lease_token = job.lease_expires_at = None


async def _worker_disappeared(
    session: AsyncSession, job: CustomerMessageAIJob, *, at: datetime
) -> None:
    """A request that nobody finished. Whether the provider answered is not known."""
    await session.execute(
        update(CustomerMessageAIAttempt)
        .where(
            CustomerMessageAIAttempt.job_id == job.id,
            CustomerMessageAIAttempt.outcome == "started",
        )
        .values(outcome="unknown", failure="worker_disappeared", finished_at=at),
    )


async def _claim(
    session_factory: SessionFactory,
    *,
    outside: OutsideReader,
    policy: AIReadingPolicy,
    now: datetime,
) -> _Claim | _NoAnswer | JobResult | None:
    async with session_factory.begin() as session:
        job = await session.scalar(
            select(CustomerMessageAIJob)
            .where(
                CustomerMessageAIJob.state.in_(["queued", "running"]),
                CustomerMessageAIJob.next_attempt_at <= now,
            )
            .order_by(CustomerMessageAIJob.next_attempt_at, CustomerMessageAIJob.id)
            .limit(1)
            .with_for_update(skip_locked=True),
        )
        if job is None:
            return None
        if job.state == "running":
            # Its lease is over: the next attempt of a running job is due when the lease ends.
            await _worker_disappeared(session, job, at=now)
            job.state, job.reason = "queued", "worker_disappeared"
            job.lease_token = job.lease_expires_at = None
        message = await session.get_one(CustomerMessage, job.message_id)

        async def fall_back(reason: str) -> _NoAnswer | JobResult:
            if job.holds_contact:
                # The purchase is locked before the job, everywhere. So this needs a new start.
                return _NoAnswer(job.id, message.id, message.purchase_id, reason)
            _end(job, state="fell_back", reason=reason[:200], at=now)
            return JobResult.FELL_BACK

        modes = AIModes(StoredModes(session), ceiling=outside.mode, gates=outside.gates)
        async with without_long_waits(session):
            in_force = await modes.message_reader(
                message.account_id, reader_version=outside.version
            )
        # Chosen after the message came in: from now on contact waits for this answer, too.
        job.holds_contact = job.holds_contact or in_force.mode.adds_care
        if in_force.mode is AIMode.OFF:
            return await fall_back(in_force.why_off or "switched_off")
        if now >= job.give_up_at:
            return await fall_back(f"gave_up_after:{job.reason or 'waiting'}")
        if job.attempt_count >= policy.max_attempts:
            return await fall_back(job.reason or "no_attempts_left")
        if message.text is None or message.text_expires_at <= now:
            return await fall_back("text_deleted")
        if (rest := await resting(session, outside.provider, at=now)) is not None:
            until, job.reason = rest
            job.next_attempt_at = min(until, job.give_up_at)
            return JobResult.POSTPONED
        try:
            prepared = prepare_for_model(message.text)
        except NotSafeToSendError as error:
            return await fall_back(f"not_sent:{error.reason}")
        root_id = await session.scalar(
            select(func.coalesce(Purchase.joined_into_id, Purchase.id)).where(
                Purchase.id == message.purchase_id
            ),
        )
        assert root_id is not None
        tokens = expected_tokens(prepared.text, policy)
        over = await take(
            session,
            ai_uses(
                policy.limits,
                purchase_id=root_id,
                account_id=message.account_id,
                provider=outside.provider,
                tokens=tokens,
            ),
            at=now,
        )
        if over is not None:
            return await fall_back(f"limit_reached:{over.name}")
        job.attempt_count += 1
        job.state, job.reason, job.lease_token = "running", None, uuid4()
        job.lease_expires_at = job.next_attempt_at = now + policy.timeout + LEASE_MARGIN
        attempt = CustomerMessageAIAttempt(
            job_id=job.id,
            number=job.attempt_count,
            provider=outside.provider,
            requested_model=outside.model,
            outcome="started",
            reserved_tokens=tokens,
            started_at=now,
        )
        session.add(attempt)
        await session.flush()
        return _Claim(
            job_id=job.id,
            message_id=message.id,
            token=job.lease_token,
            attempt_id=attempt.id,
            attempt=job.attempt_count,
            account_id=message.account_id,
            purchase_id=message.purchase_id,
            request=ReadingRequest(
                message_id=message.id, text=message.text, sent_at=message.sent_at
            ),
            prepared=prepared,
            reserved_tokens=tokens,
            started_at=now,
            give_up_at=job.give_up_at,
            began=in_force,
        )


# --- 3. Finish. --------------------------------------------------------------------------------


async def _end_without_answer(
    session_factory: SessionFactory,
    *,
    over: _NoAnswer,
    reader: str,
    pause_limit: timedelta,
    now: datetime,
) -> JobResult:
    """The wait ends, and in the same transaction the message waits for a person instead."""
    async with session_factory.begin() as session:
        subject = await lock_subject(session, over.purchase_id)
        job = await session.get_one(CustomerMessageAIJob, over.job_id, with_for_update=True)
        if job.finished_at is not None or not (over.anyway or job.next_attempt_at <= now):
            return JobResult.TOO_LATE
        if job.lease_expires_at is not None and job.lease_expires_at > now:
            return JobResult.TOO_LATE  # Somebody works on it.
        await _worker_disappeared(session, job, at=now)
        _end(job, state="fell_back", reason=over.reason[:200], at=now)
        await give_to_a_person(
            session,
            message_id=over.message_id,
            reader=reader,
            subject=subject,
            at=now,
            pause_limit=pause_limit,
        )
        return JobResult.FELL_BACK


def _side(
    reading: MessageReading, checked: Sequence[CheckedClaim], caution: Caution
) -> dict[str, object]:
    """One reader's half of the receipt. Kinds and verdicts, never words."""
    return {
        "understood": reading.complete,
        "claims": [
            {
                "kind": item.claim.kind.value,
                "certainty": item.claim.certainty.value,
                "verdict": item.verdict.value,
                "reason": item.reason,
                "evidence_ids": list(item.evidence_ids),
            }
            for item in checked
        ],
        "recommends": {
            "stop_contact": caution.stop_contact,
            "check_payment": caution.check_payment,
            "review_reasons": [item.value for item in caution.review],
        },
    }


def compare(
    *,
    rules: MessageReading,
    rules_checked: Sequence[CheckedClaim],
    ai: MessageReading,
    ai_checked: Sequence[CheckedClaim],
) -> dict[str, object]:
    """Rules and AI on the same text and the same evidence."""
    by_rules, by_ai = caution_for(rules, rules_checked), caution_for(ai, ai_checked)
    together = with_added_caution(by_rules, by_ai)
    added = [item.value for item in together.review if item not in by_rules.review]
    says = {claim.kind: claim.certainty for claim in rules.claims}
    heard = {claim.kind: claim.certainty for claim in ai.claims}
    kind = pause_kind(contact_stopped=by_rules.stop_contact, review=by_rules.review)
    shadow = shadow_answer(rules=by_rules, seen_by_rules=rules, reading=ai, checked=ai_checked)
    if shadow is ShadowAnswer.COULD_SETTLE:
        proposal = "could_settle_the_language_pause"
    elif added or (together.check_payment and not by_rules.check_payment):
        proposal = "ask_for_more_care"
    else:
        proposal = "no_change"
    return {
        "rules": _side(rules, rules_checked, by_rules),
        "ai": _side(ai, ai_checked, by_ai),
        "differences": {
            "only_rules": sorted(item.value for item in says.keys() - heard.keys()),
            "only_ai": sorted(item.value for item in heard.keys() - says.keys()),
            "other_certainty": sorted(
                item.value for item in says.keys() & heard.keys() if says[item] is not heard[item]
            ),
            "care_only_the_ai_asks_for": added,
        },
        "pause_kind": kind.value if kind is not None else None,
        "language_only": shadow is not None and shadow is not ShadowAnswer.NOT_ALLOWED,
        "shadow_answer": shadow.value if shadow is not None else None,
        "proposal": proposal,
    }


async def _note_the_answer(
    session: AsyncSession,
    *,
    claim: _Claim,
    outside: OutsideReader,
    attempt: ReadingAttempt,
    now: datetime,
) -> None:
    """Keep whether the answer could be used. Many refused ones in live send the part back.

    When that cannot be kept, the reading is stored without it: asking a second time would only
    cost another request.
    """
    store = StoredModes(session)
    try:
        async with without_long_waits(session):
            stored = await store.get(claim.account_id, AIPart.MESSAGE_READER)
            await AIModes(store).answered(
                AnswerRecord(
                    call_id=f"customer-message-attempt:{claim.attempt_id}",
                    account_id=claim.account_id,
                    part=AIPart.MESSAGE_READER,
                    mode=claim.began.mode,
                    mode_version=stored.version if stored is not None else 0,
                    fate=fate_of(attempt.failure),
                    reason=attempt.failure[:200] if attempt.failure is not None else None,
                    answered_at=now,
                )
            )
    except SQLAlchemyError as error:
        LOGGER.error("What became of an answer was not kept: %s", type(error).__name__)


async def _may_add_care(session: AsyncSession, *, claim: _Claim, outside: OutsideReader) -> bool:
    """The gates and the mode of the shop once more, right before the effect. In doubt: no."""
    if not claim.began.mode.adds_care:
        return False
    modes = AIModes(StoredModes(session), ceiling=outside.mode, gates=outside.gates)
    try:
        async with without_long_waits(session):
            return await modes.may_count(
                claim.account_id,
                AIPart.MESSAGE_READER,
                reader_version=outside.version,
                began=claim.began,
            )
    except SQLAlchemyError as error:
        LOGGER.error("The mode cannot be read before an effect: %s", type(error).__name__)
        return False


async def _finish(
    session_factory: SessionFactory,
    *,
    claim: _Claim,
    outside: OutsideReader,
    attempt: ReadingAttempt,
    policy: AIReadingPolicy,
    now: datetime,
    jitter: float,
) -> JobResult:
    meter, reading = attempt.meter, attempt.reading
    async with session_factory.begin() as session:
        subject = await lock_subject(session, claim.purchase_id)
        job = await session.get_one(CustomerMessageAIJob, claim.job_id, with_for_update=True)
        tried = await session.get_one(CustomerMessageAIAttempt, claim.attempt_id)
        tried.outcome = "failed" if reading is None else "answered"
        tried.failure, tried.finished_at = attempt.failure, now
        tried.latency_ms, tried.served_model = attempt.latency_ms, meter.served_model
        if meter.calls and meter.usage_complete:
            tried.input_tokens, tried.output_tokens = meter.input_tokens, meter.output_tokens
            await correct_tokens(
                session,
                account_id=claim.account_id,
                provider=outside.provider,
                reserved=claim.reserved_tokens,
                used=meter.input_tokens + meter.output_tokens,
                taken_at=claim.started_at,
            )
        kind = classify_failure(attempt.failure) if attempt.failure is not None else None
        if not meter.calls:
            pass  # Nothing left, so nobody knows more about the provider than before.
        elif kind in {None, FailureClass.ANSWER}:
            await provider_answered(session, outside.provider, at=now)
        else:
            assert attempt.failure is not None
            await provider_failed(
                session,
                outside.provider,
                failure=attempt.failure,
                retry_after=attempt.retry_after,
                policy=policy,
                at=now,
            )
        if job.state != "running" or job.lease_token != claim.token:
            return JobResult.TOO_LATE

        await _note_the_answer(session, claim=claim, outside=outside, attempt=attempt, now=now)
        if kind in {FailureClass.PASSING, FailureClass.QUOTA}:
            wait = wait_before_retry(policy, claim.attempt, jitter=jitter)
            if attempt.retry_after is not None:
                wait = max(wait, timedelta(seconds=attempt.retry_after))
            if claim.attempt < policy.max_attempts and now + wait < claim.give_up_at:
                job.state, job.reason = "queued", attempt.failure
                job.lease_token = job.lease_expires_at = None
                job.next_attempt_at = now + wait
                return JobResult.RETRY_LATER

        facts = await load_payment_facts(session, purchase_ids=subject.purchase_ids)

        def checked(claims: MessageReading | None) -> tuple[CheckedClaim, ...]:
            return check_all(
                claims.claims if claims is not None else (),
                facts,
                account_id=claim.account_id,
                purchase_ids=subject.purchase_ids,
                sent_at=claim.request.sent_at,
                checked_at=now,
            )

        ai_checked = checked(reading)
        assists = reading is not None and await _may_add_care(session, claim=claim, outside=outside)
        # The answer is missing or may not count, and contact waited for it.
        unanswered = not assists and job.holds_contact
        await save_reading(
            session,
            message_id=claim.message_id,
            reader=outside.reader.name,
            version=outside.reader.version,
            reading=reading,
            checked=ai_checked,
            failure=attempt.failure,
            shadow=not assists,
            read_at=now,
            receipt=attempt.receipt(),
        )
        # The part for promises may use this reading, too. It has its own mode.
        await session.execute(
            update(CustomerMessage)
            .where(CustomerMessage.id == claim.message_id)
            .values(promise_looked_at=None),
        )
        changed: tuple[str, ...] = ()
        if unanswered:
            await give_to_a_person(
                session,
                message_id=claim.message_id,
                reader=outside.version,
                subject=subject,
                at=now,
                pause_limit=policy.pause_limit,
            )
        elif reading is not None and assists:
            changed = await add_caution(
                session,
                message_id=claim.message_id,
                reader=outside.version,
                subject=subject,
                caution=caution_for(reading, ai_checked),
                at=now,
                pause_limit=policy.pause_limit,
            )
        if reading is None:
            _end(job, state="fell_back", reason=attempt.failure, at=now)
            return JobResult.FELL_BACK
        mode = AIMode.ASSIST if assists else AIMode.SHADOW
        rules = read_by_rules(claim.request.text)
        receipt: dict[str, object] = {
            "version": RECEIPT_VERSION,
            "mode": mode.value,
            "changed": list(changed) or "nothing",
            "recorded_answer": outside.mode is AIMode.RECORDED,
            "compared_at": now.isoformat(),
            "readers": {
                "rules": f"{RuleReader.name}/{RuleReader.version}",
                "ai": outside.version,
            },
            "provider": outside.provider,
            "requested_model": outside.model,
            "served_model": meter.served_model,
            "prompt_fingerprint": prompt_fingerprint(),
            "hidden_before_sending": claim.prepared.removed,
            "attempts": claim.attempt,
            "latency_ms": attempt.latency_ms,
            "input_tokens": tried.input_tokens,
            "output_tokens": tried.output_tokens,
            **compare(rules=rules, rules_checked=checked(rules), ai=reading, ai_checked=ai_checked),
        }
        job.receipt = receipt
        _end(job, state="compared", reason=None, at=now)
        await audit_message(
            session,
            cases=subject.cases,
            event_type="customer.message.ai_compared",
            actor=RecoveryAuditActor.AGENT,
            data={
                "message_id": str(claim.message_id),
                "mode": mode.value,
                "changed": list(changed) or "nothing",
                "proposal": receipt["proposal"],
                "provider": outside.provider,
                "served_model": meter.served_model,
                "receipt_sha256": hashlib.sha256(
                    json.dumps(receipt, sort_keys=True).encode()
                ).hexdigest(),
            },
            occurred_at=now,
        )
        await keep_links(
            session,
            message_id=claim.message_id,
            account_id=claim.account_id,
            reader=outside.reader.name,
            reader_version=outside.reader.version,
            text=claim.request.text,
            sent_at=claim.request.sent_at,
            reading=reading,
            caution=caution_for(reading, ai_checked),
            cases=subject.cases,
            at=now,
        )
        await ask_about(
            session,
            message_id=claim.message_id,
            account_id=claim.account_id,
            caution=caution_for(reading, ai_checked),
            at=now,
        )
        return JobResult.COMPARED


async def run_next_reading(
    session_factory: SessionFactory,
    *,
    outside: OutsideReader,
    policy: AIReadingPolicy,
    clock: Clock,
    jitter: Callable[[], float] = random.random,
) -> JobResult | None:
    """Work on the job that waits longest. None: nothing is due."""
    claim = await _claim(session_factory, outside=outside, policy=policy, now=clock())
    if isinstance(claim, _NoAnswer):
        return await _end_without_answer(
            session_factory,
            over=claim,
            reader=outside.version,
            pause_limit=policy.pause_limit,
            now=clock(),
        )
    if not isinstance(claim, _Claim):
        return claim
    attempt = await attempt_reading(outside.reader, claim.request, timeout=policy.timeout)
    return await _finish(
        session_factory,
        claim=claim,
        outside=outside,
        attempt=attempt,
        policy=policy,
        now=clock(),
        jitter=jitter(),
    )


async def _hand_over(
    session_factory: SessionFactory,
    *,
    which: ColumnElement[bool],
    why: str | None,
    now: datetime,
    pause_limit: timedelta,
    batch_size: int,
) -> int:
    """Each one in its own transaction, so one that fails holds up no other."""
    async with session_factory() as session:
        found = (
            await session.execute(
                select(
                    CustomerMessageAIJob.id,
                    CustomerMessage.id,
                    CustomerMessage.purchase_id,
                    CustomerMessageAIJob.reason,
                )
                .join(CustomerMessage, CustomerMessage.id == CustomerMessageAIJob.message_id)
                .where(which)
                .order_by(CustomerMessageAIJob.give_up_at, CustomerMessageAIJob.id)
                .limit(batch_size)
            )
        ).tuples()
    handed_over = 0
    for job_id, message_id, purchase_id, reason in found:
        over = _NoAnswer(
            job_id,
            message_id,
            purchase_id,
            why or f"gave_up_after:{reason or 'waiting'}",
            anyway=True,
        )
        try:
            result = await _end_without_answer(
                session_factory, over=over, reader=NO_READER, pause_limit=pause_limit, now=now
            )
        except Exception as error:
            # Contact goes on waiting, and the next round tries again.
            LOGGER.error("Message %s was not handed over: %s", message_id, type(error).__name__)
            continue
        handed_over += result is JobResult.FELL_BACK
    return handed_over


async def hand_over_abandoned_readings(
    session_factory: SessionFactory,
    *,
    now: datetime,
    pause_limit: timedelta = DEFAULT_PAUSE_LIMIT,
    batch_size: int = 50,
) -> int:
    """Messages that nobody read in time go to a person. It never lets contact go on.

    Called by the worker that writes to customers. The worker of the readings does the same when it
    comes to such a job, but it may be the one that stands still.
    """
    return await _hand_over(
        session_factory,
        which=reading_is_abandoned(now),
        why=None,
        now=now,
        pause_limit=pause_limit,
        batch_size=batch_size,
    )


async def close_waiting_jobs(
    session_factory: SessionFactory,
    *,
    now: datetime,
    pause_limit: timedelta = DEFAULT_PAUSE_LIMIT,
    batch_size: int = 50,
) -> int:
    """The reader was switched off: nothing keeps waiting for an AI that nobody asks.

    Where contact waited for it, a person gets the message. Switching off is no answer.
    """
    is_open = CustomerMessageAIJob.state.in_(["queued", "running"])
    async with session_factory.begin() as session:
        closed = await session.scalars(
            update(CustomerMessageAIJob)
            .where(
                is_open,
                CustomerMessageAIJob.holds_contact.is_(False),
                CustomerMessageAIJob.next_attempt_at <= now,
            )
            .values(
                state="fell_back",
                reason="switched_off",
                finished_at=now,
                lease_token=None,
                lease_expires_at=None,
            )
            .returning(CustomerMessageAIJob.id),
        )
        count = len(closed.all())
    return count + await _hand_over(
        session_factory,
        which=and_(
            is_open,
            CustomerMessageAIJob.holds_contact.is_(True),
            or_(
                CustomerMessageAIJob.lease_expires_at.is_(None),
                CustomerMessageAIJob.lease_expires_at <= now,
            ),
        ),
        why="switched_off",
        now=now,
        pause_limit=pause_limit,
        batch_size=batch_size,
    )
