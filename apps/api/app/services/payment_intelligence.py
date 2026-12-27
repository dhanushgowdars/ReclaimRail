"""Diagnoses and downtimes in the shadow: stored and readable, and nothing decides with them.

Two things lead to a diagnosis. The place after a failed payment gives the first answer. It is
called once for each payment, so a later answer of Razorpay, a downtime that is announced after the
failure or a new order would stay unseen. ``DiagnosisSweep`` looks at the failures of the last two
days again and again, a few at a time. The same facts never give a second row.

Nothing here writes to a payment, a case, a plan or an approval.
"""

import asyncio
import hashlib
import json
import logging
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Final
from uuid import UUID

import httpx2
from pydantic import ValidationError
from sqlalchemy import Select, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings, get_settings
from app.db.models.intelligence import (
    FailureDiagnosis,
    FailureHypothesis,
    ProviderDowntimeNotice,
)
from app.db.models.payment import PaymentAttempt, PaymentStateTransition
from app.db.models.purchase import Purchase
from app.db.models.webhook import WebhookEvent
from app.domain.incidents.downtime import NoticeOrigin
from app.domain.incidents.fusion import FusedOutage, OutageBasis, fuse
from app.domain.payments import PaymentState
from app.domain.payments.diagnosis import FailureCause, Gap
from app.domain.payments.sequence import RULES_VERSION, Answer, AnswerReason, Fact
from app.integrations.razorpay.downtimes import (
    DowntimeUnreadableError,
    create_downtime_client,
    read_downtime_event,
)
from app.integrations.razorpay.error_catalog import TABLE_VERSION
from app.integrations.razorpay.webhooks import RazorpayWebhookEnvelope
from app.integrations.sequence_diagnosis_task import (
    ModelReading,
    ReadingOutcome,
    RecordedSequenceAnswers,
    SequenceReader,
)
from app.services.payment_diagnosis_service import (
    PaymentDiagnosis,
    StoredSequence,
    diagnose_with_reader,
    load_payment_sequence,
)
from app.services.provider_downtime_service import (
    DowntimeReadReport,
    load_own_signals,
    read_downtimes,
)
from app.services.provider_downtime_store import (
    PROVIDER,
    SqlDowntimeStore,
    load_downtimes,
    store_notice,
)
from app.services.purchase_evidence import load_purchase_group
from app.services.recovery_incident_context import SIMULATED_SOURCES

LOGGER = logging.getLogger("reclaimrail.intelligence")
# Answers that we wrote by hand for invented purchases. No answer of a real model exists yet.
RECORDING: Final = Path(__file__).parents[2] / "benchmarks" / "diagnosis" / "stand-in-answers.jsonl"
# Inside the five seconds that a part has.
SECONDS_FOR_AN_ANSWER: Final = 2.0
LOOK_AGAIN_FOR: Final = timedelta(days=2)
PURCHASES_IN_A_ROUND: Final = 50
SECONDS_FOR_A_PURCHASE: Final = 5
SECONDS_FOR_A_ROUND: Final = 20
# PostgreSQL: another transaction changed what this one had read.
_CHANGED_MEANWHILE: Final = "40001"
# How long after its end a notice is still compared with our own detector.
RECENTLY: Final = timedelta(days=1)


def utc_now() -> datetime:
    return datetime.now(UTC)


class RowIsBusyError(RuntimeError):
    """A payment holds this row. The caller goes away and comes back later."""


# --- One diagnosis. -------------------------------------------------------------------------------


def facts_sha256(stored: StoredSequence) -> str:
    """The same facts give the same value, whenever somebody looks."""
    facts = {"sequence": asdict(stored.sequence), "simulated": stored.simulated}
    text = json.dumps(facts, sort_keys=True, separators=(",", ":"), default=_plain)
    return hashlib.sha256(text.encode()).hexdigest()


def _plain(value: object) -> str:
    if isinstance(value, datetime):
        return str(value.timestamp())
    raise TypeError(f"A fact cannot be a {type(value).__name__}")


async def load_with_downtimes(
    session: AsyncSession, *, purchase_id: UUID, as_of: datetime
) -> tuple[UUID, StoredSequence]:
    """The facts of the whole purchase and the downtimes that its shop was told about.

    A question about now. ``as_of`` leaves out later reports, but the state of a payment and the
    record of a downtime are always the current ones and cannot be turned back.
    """
    purchases = await load_purchase_group(session, purchase_id)
    if not purchases:
        raise LookupError("There is no such purchase")
    root = next(item for item in purchases if item.joined_into_id is None)
    first, last = (
        await session.execute(
            select(
                func.min(PaymentAttempt.payment_created_at),
                func.max(PaymentAttempt.payment_created_at),
            ).where(
                PaymentAttempt.purchase_id.in_([item.id for item in purchases]),
                PaymentAttempt.payment_created_at <= as_of,
            )
        )
    ).one()
    downtimes = (
        await load_downtimes(session, since=first, until=last, account_id=root.account_id)
        if first is not None and root.account_id is not None
        else ()
    )
    return root.id, await load_payment_sequence(
        session, purchase_id=root.id, as_of=as_of, downtimes=downtimes
    )


@lru_cache(maxsize=1)
def _recorded_reader() -> SequenceReader:
    return SequenceReader(
        RecordedSequenceAnswers(RECORDING), time_limit_seconds=SECONDS_FOR_AN_ANSWER
    )


def reader_of(settings: Settings) -> SequenceReader | None:
    """None: the rules alone speak. A broken recording is no reason to lose their answer."""
    if settings.payment_diagnosis_model == "off":
        return None
    try:
        return _recorded_reader()
    except (OSError, ValueError, KeyError, TypeError) as error:
        LOGGER.error("The recorded answers cannot be read: %s", type(error).__name__)
        return None


async def diagnose_and_store(
    session: AsyncSession, *, purchase_id: UUID, as_of: datetime, reader: SequenceReader | None
) -> bool:
    """True: the facts are new and have a row now. The caller owns the transaction.

    A model is asked once for each new state of the facts, never again for the same one.
    """
    root_id, stored = await load_with_downtimes(session, purchase_id=purchase_id, as_of=as_of)
    digest = facts_sha256(stored)
    known = await session.scalar(_row_of(root_id, digest))
    if known is not None:
        return False
    found = await diagnose_with_reader(stored, reader)
    # The new row points to the purchase and needs its lock. A payment may hold the purchase and
    # wait for the job that runs us, so waiting here could end the transaction of the payment.
    free = await session.scalar(
        select(Purchase.id)
        .where(Purchase.id == root_id)
        .with_for_update(read=True, key_share=True, skip_locked=True)
    )
    if free is None:
        raise RowIsBusyError("A payment of this purchase is being processed")
    added = await session.scalar(
        insert(FailureDiagnosis)
        .values(purchase_id=root_id, as_of=as_of, facts_sha256=digest, **_columns(found))
        .on_conflict_do_nothing(constraint="uq_failure_diagnoses_same_facts")
        .returning(FailureDiagnosis.id)
    )
    if added is None:
        return False
    if found.model is not None:
        await _store_hypothesis(session, added, found.model, at=as_of)
    return True


def _row_of(root_id: UUID, digest: str) -> Select[tuple[FailureDiagnosis]]:
    return select(FailureDiagnosis).where(
        FailureDiagnosis.purchase_id == root_id,
        FailureDiagnosis.rules_version == RULES_VERSION,
        FailureDiagnosis.table_version == TABLE_VERSION,
        FailureDiagnosis.facts_sha256 == digest,
    )


def _columns(found: PaymentDiagnosis) -> dict[str, object]:
    answer = found.diagnosis
    return {
        "rules_version": RULES_VERSION,
        "table_version": TABLE_VERSION,
        "answer": answer.answer.value,
        "reason": answer.reason.value,
        "causes": [cause.value for cause in answer.causes],
        "favoured_cause": answer.favoured.value if answer.favoured is not None else None,
        "about": answer.about,
        "cited_facts": [asdict(fact) for fact in answer.based_on],
        "gaps": [gap.value for gap in answer.gaps],
        "records": dict(found.records),
        "simulated": found.simulated,
        "diagnosed_at": func.now(),
    }


async def _store_hypothesis(
    session: AsyncSession, diagnosis_id: UUID, reading: ModelReading, *, at: datetime
) -> None:
    """Beside the diagnosis. If it cannot be stored, the answer of the rules stays."""
    if reading.outcome in {ReadingOutcome.NOT_NEEDED, ReadingOutcome.NOT_SENT}:
        return
    guess = reading.hypothesis
    try:
        async with session.begin_nested():
            await session.execute(
                insert(FailureHypothesis).values(
                    diagnosis_id=diagnosis_id,
                    outcome=reading.outcome.value,
                    cause=guess.cause.value if guess and guess.cause else None,
                    citations=[asdict(fact) for fact in guess.citations] if guess else [],
                    sentence=guess.sentence if guess else None,
                    problem=reading.problem[:64] if reading.problem else None,
                    provider=reading.provider,
                    model=reading.model,
                    prompt_sha256=reading.prompt_sha256,
                    input_tokens=reading.input_tokens,
                    output_tokens=reading.output_tokens,
                    answered_at=at,
                )
            )
    except DBAPIError as error:
        LOGGER.error("An answer of a model was not stored: %s", type(error.orig).__name__)


async def diagnose_attempt_of(session: AsyncSession, attempt_id: UUID, *, as_of: datetime) -> None:
    """The first look after a failed payment."""
    purchase_id = await session.scalar(
        select(PaymentAttempt.purchase_id).where(PaymentAttempt.id == attempt_id)
    )
    # A payment that belongs to no purchase yet is found by the sweep as soon as it does.
    if purchase_id is not None:
        await diagnose_and_store(
            session, purchase_id=purchase_id, as_of=as_of, reader=reader_of(get_settings())
        )


# --- Look again. ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SweepResult:
    looked: int = 0
    stored: int = 0
    failed: int = 0
    # Somebody else worked on them at that moment. They come again in their turn.
    busy: int = 0


class DiagnosisSweep:
    """Takes the purchases with a recent failure in turns. Only the turn is kept in memory: after
    a restart the first ones are looked at once more, which changes nothing."""

    def __init__(
        self, session_factory: async_sessionmaker[AsyncSession], *, reader: SequenceReader | None
    ) -> None:
        self._sessions, self._reader = session_factory, reader
        self._after: UUID | None = None

    async def run(self, *, now: datetime) -> SweepResult:
        looked = stored = failed = busy = 0
        ends = asyncio.get_running_loop().time() + SECONDS_FOR_A_ROUND
        for purchase_id in await self._next_ones(now):
            if asyncio.get_running_loop().time() > ends:
                break
            # Before the look, so that one bad purchase never holds back the others.
            self._after = purchase_id
            looked += 1
            try:
                async with (
                    asyncio.timeout(SECONDS_FOR_A_PURCHASE),
                    self._sessions.begin() as session,
                ):
                    # All facts of one purchase from the same moment.
                    await session.connection(
                        execution_options={"isolation_level": "REPEATABLE READ"}
                    )
                    await _limit(session)
                    stored += await diagnose_and_store(
                        session, purchase_id=purchase_id, as_of=now, reader=self._reader
                    )
            except RowIsBusyError:
                busy += 1
            except Exception as error:
                if getattr(getattr(error, "orig", None), "sqlstate", None) == _CHANGED_MEANWHILE:
                    busy += 1
                    continue
                failed += 1
                # Without its text, which may hold values of the purchase.
                LOGGER.warning("One purchase was not diagnosed: %s", type(error).__name__)
        return SweepResult(looked, stored, failed, busy)

    async def _next_ones(self, now: datetime) -> Sequence[UUID]:
        column = PaymentAttempt.purchase_id
        query = (
            select(column)
            .join(
                PaymentStateTransition,
                PaymentStateTransition.payment_attempt_id == PaymentAttempt.id,
            )
            .where(
                column.is_not(None),
                PaymentStateTransition.incoming_state == PaymentState.FAILED.value,
                PaymentStateTransition.processed_at > now - LOOK_AGAIN_FOR,
                PaymentStateTransition.processed_at <= now,
            )
            .distinct()
            .order_by(column)
            .limit(PURCHASES_IN_A_ROUND)
        )
        async with self._sessions.begin() as session:
            await _limit(session)
            found = (
                (await session.scalars(query.where(column > self._after))).all()
                if self._after is not None
                else ()
            )
            if not found:
                found = (await session.scalars(query)).all()
        return [item for item in found if item is not None]


async def _limit(session: AsyncSession) -> None:
    for name in ("statement_timeout", "lock_timeout"):
        await session.execute(
            select(func.set_config(name, str(SECONDS_FOR_A_PURCHASE * 1000), True))
        )


# --- Downtimes. -----------------------------------------------------------------------------------


class UnknownOriginError(ValueError):
    """Without a key nobody can say whether an event is from Test Mode or real."""


class DowntimeOfNoShopError(ValueError):
    pass


def _origin(settings: Settings) -> NoticeOrigin:
    key = settings.razorpay_key_id
    start = key.get_secret_value().strip()[:9] if key is not None else ""
    if start == "rzp_test_":
        return NoticeOrigin.PROVIDER_TEST_MODE
    if start == "rzp_live_":
        return NoticeOrigin.PROVIDER_LIVE
    raise UnknownOriginError("There is no Razorpay key, so the mode of this event is unknown")


async def store_event(session: AsyncSession, event_id: UUID, *, handled_at: datetime) -> None:
    """One signed event about a downtime. What cannot be read raises, and the job shows it."""
    # The note about it points to the event. Not waited for, for the same reason as a purchase.
    event = await session.scalar(
        select(WebhookEvent)
        .where(WebhookEvent.id == event_id)
        .with_for_update(read=True, key_share=True, skip_locked=True)
    )
    if event is None:
        raise RowIsBusyError("The event is not there or is being processed")
    notice = ProviderDowntimeNotice
    if await session.scalar(select(notice.id).where(notice.webhook_event_id == event_id)):
        return
    source = event.payload.get("reclaimrail_evidence_source")
    made_up = isinstance(source, str) and source.strip().casefold() in SIMULATED_SOURCES
    try:
        envelope = RazorpayWebhookEnvelope.model_validate(event.payload)
    except ValidationError:
        # Not with its own text: that repeats what was sent.
        raise DowntimeUnreadableError("Unreadable downtime: envelope") from None
    if event.provider != PROVIDER or envelope.account_id is None:
        raise DowntimeOfNoShopError("The event names no shop")
    heard = read_downtime_event(
        envelope,
        received_at=event.first_received_at,
        origin=NoticeOrigin.REPLAY if made_up else _origin(get_settings()),
    )
    if heard is None:
        raise DowntimeUnreadableError("Unreadable downtime: event")
    record_id, effect = await store_notice(session, heard)
    await session.execute(
        insert(notice)
        .values(
            webhook_event_id=event_id,
            provider_downtime_id=record_id,
            effect=effect.value,
            handled_at=handled_at,
        )
        .on_conflict_do_nothing(constraint="uq_provider_downtime_notices_event")
    )


async def reconcile_downtimes(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    *,
    now: datetime,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> DowntimeReadReport | None:
    """Razorpay's list, if the owner allows it. None: not allowed, or there is no Test Mode key."""
    account_id = settings.razorpay_account_id
    if not settings.downtime_reads_enabled or account_id is None:
        return None
    client = create_downtime_client(settings, account_id=account_id, transport=transport)
    if client is None:
        return None
    store = SqlDowntimeStore(
        session_factory,
        account_id=account_id,
        origin=NoticeOrigin.PROVIDER_TEST_MODE,
        now=now,
    )
    return await read_downtimes(client, store, now=now)


async def load_outages(
    session: AsyncSession, *, now: datetime, account_id: str | None = None
) -> tuple[FusedOutage, ...]:
    """What counts now, from the notices and from our own detector, each once. It pauses nothing."""
    notices = await load_downtimes(session, since=now - RECENTLY, until=now, account_id=account_id)
    return fuse(notices, await load_own_signals(session, now=now, account_id=account_id), now=now)


async def count_outages(
    session_factory: async_sessionmaker[AsyncSession], *, now: datetime
) -> dict[str, int]:
    """For the health of the worker: who knows about how many outages."""
    async with session_factory.begin() as session:
        await _limit(session)
        found = Counter(item.basis for item in await load_outages(session, now=now))
    return {f"outages_{basis.value}": found[basis] for basis in OutageBasis}


# --- To read what is stored. ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class HypothesisEvidence:
    """A model's assumption. ``citations_exist`` says that the fields exist, not that it is right.

    ``sentence`` is a model's own text. Show it only as an assumption, and decide nothing with it.
    """

    outcome: ReadingOutcome
    cause: FailureCause | None
    citations: tuple[Fact, ...]
    sentence: str | None
    problem: str | None
    provider: str
    model: str


@dataclass(frozen=True, slots=True)
class DiagnosisEvidence:
    diagnosis_id: UUID
    purchase_id: UUID
    as_of: datetime
    # False: something changed since, and the new facts are not diagnosed yet. A caller who needs
    # an answer now treats this one as missing.
    current: bool
    # `known_cause` and `hypothesis` are answers of the rules. Neither is about money.
    answer: Answer
    reason: AnswerReason
    causes: tuple[FailureCause, ...]
    favoured: FailureCause | None
    about: str | None
    facts: tuple[Fact, ...]
    gaps: tuple[Gap, ...]
    # Our label to the stored record. Not for a customer and not for a model.
    records: dict[str, str]
    simulated: bool
    rules_version: str
    table_version: str
    hypotheses: tuple[HypothesisEvidence, ...]


async def load_diagnosis_evidence(
    session: AsyncSession, *, purchase_id: UUID, as_of: datetime
) -> DiagnosisEvidence | None:
    """The row for the facts of now, or the last one, marked as not current. ``as_of`` is now: a
    question about the past would be answered with later knowledge. See ``load_with_downtimes``.

    The newest row is not always the right one: when facts change and change back, the older row
    counts again. A purchase with a record of another shop raises, like the diagnosis itself. The
    caller has checked for which shop it asks.
    """
    group = [item.id for item in await load_purchase_group(session, purchase_id)]
    root_id, stored = await load_with_downtimes(session, purchase_id=purchase_id, as_of=as_of)
    row = await session.scalar(_row_of(root_id, facts_sha256(stored)))
    current = row is not None
    if row is None:
        row = await session.scalar(
            select(FailureDiagnosis)
            # Also what was stored for an order before it was joined into this purchase.
            .where(FailureDiagnosis.purchase_id.in_(group), FailureDiagnosis.as_of <= as_of)
            .order_by(FailureDiagnosis.as_of.desc(), FailureDiagnosis.diagnosed_at.desc())
            .limit(1)
        )
    if row is None:
        return None
    guesses = await session.scalars(
        select(FailureHypothesis)
        .where(FailureHypothesis.diagnosis_id == row.id)
        .order_by(FailureHypothesis.answered_at, FailureHypothesis.id)
    )
    return DiagnosisEvidence(
        diagnosis_id=row.id,
        purchase_id=row.purchase_id,
        as_of=row.as_of,
        current=current,
        answer=Answer(row.answer),
        reason=AnswerReason(row.reason),
        causes=tuple(FailureCause(cause) for cause in row.causes),
        favoured=FailureCause(row.favoured_cause) if row.favoured_cause else None,
        about=row.about,
        facts=tuple(Fact(**fact) for fact in row.cited_facts),
        gaps=tuple(Gap(gap) for gap in row.gaps),
        records=dict(row.records),
        simulated=row.simulated,
        rules_version=row.rules_version,
        table_version=row.table_version,
        hypotheses=tuple(
            HypothesisEvidence(
                outcome=ReadingOutcome(item.outcome),
                cause=FailureCause(item.cause) if item.cause else None,
                citations=tuple(Fact(**fact) for fact in item.citations),
                sentence=item.sentence,
                problem=item.problem,
                provider=item.provider,
                model=item.model,
            )
            for item in guesses
        ),
    )
