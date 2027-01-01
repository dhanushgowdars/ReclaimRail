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
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Final
from uuid import UUID

import httpx2
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DBAPIError, IntegrityError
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
from app.domain.payments.diagnosis import AttemptDiagnosis, FailureCause, Gap
from app.domain.payments.sequence import (
    RULES_VERSION,
    Answer,
    AnswerReason,
    Fact,
    PaymentSequence,
    diagnose_sequence,
)
from app.integrations.razorpay.downtimes import (
    DowntimeUnreadableError,
    create_downtime_client,
    read_downtime_event,
)
from app.integrations.razorpay.error_catalog import TABLE_VERSION, diagnose_attempt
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
# PostgreSQL: this number of a diagnosis exists already.
UNIQUE_VIOLATION: Final = "23505"
# For the look of each hour, which has five seconds and one transaction for all.
PURCHASES_IN_AN_HOUR: Final = 100
SECONDS_FOR_AN_HOUR: Final = 2.5
# How long after its end a notice is still compared with our own detector.
RECENTLY: Final = timedelta(days=1)


# Who may explain for this shop. None: the rules alone speak. The caller brings the one that asks
# for the mode of the shop (``shadow_diagnosis.explaining``), so no path here can pass it by.
ReaderForShop = Callable[[AsyncSession, str], Awaitable[SequenceReader | None]]


def utc_now() -> datetime:
    return datetime.now(UTC)


class ChangedMeanwhileError(RuntimeError):
    """Somebody else diagnosed this purchase at the same moment. Look again later."""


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
    root = await _root(session, purchase_id)
    purchases = await load_purchase_group(session, purchase_id)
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
    """None: the rules alone speak. A broken recording is no reason to lose their answer.

    Only saved answers. A provider is never asked from here, where a transaction is open: that is
    `shadow_diagnosis.OpenQuestions`.
    """
    if settings.payment_diagnosis_model != "recorded":
        return None
    try:
        return _recorded_reader()
    except (OSError, ValueError, KeyError, TypeError) as error:
        LOGGER.error("The recorded answers cannot be read: %s", type(error).__name__)
        return None


async def diagnose_and_store(
    session: AsyncSession, *, purchase_id: UUID, as_of: datetime, reader_for: ReaderForShop | None
) -> bool:
    """True: the facts are not those of the newest row, and have a row now. The caller owns the
    transaction. A purchase without a shop is skipped.

    It locks no row of the product. A model is asked once for each new row, and only if the shop of
    the whole purchase allows it at that moment.
    """
    for _ in range(2):
        # A round can take a while, and a second try comes later. An old time would leave out what
        # was reported since.
        as_of = max(as_of, utc_now())
        root = await _root(session, purchase_id)
        if root.account_id is None:
            return False
        # Before the facts. If somebody stores a row after this, our number is taken, and older
        # facts can never become the newest row.
        newest = await _newest(session, root.id)
        root_id, stored = await load_with_downtimes(session, purchase_id=root.id, as_of=as_of)
        digest = facts_sha256(stored)
        if newest is not None and (newest.is_about(digest) or newest.as_of > as_of):
            # The second: a clock elsewhere is ahead of ours. The next look compares again.
            return False
        found = await diagnose_with_reader(
            stored, await reader_for(session, root.account_id) if reader_for else None
        )
        number = newest.number + 1 if newest is not None else 1
        try:
            async with session.begin_nested():
                added = await session.scalar(
                    insert(FailureDiagnosis)
                    .values(
                        purchase_id=root_id,
                        number=number,
                        as_of=as_of,
                        facts_sha256=digest,
                        **_columns(found),
                    )
                    .returning(FailureDiagnosis.id)
                )
        except IntegrityError as error:
            latest = await _newest(session, root_id)
            taken = getattr(error.orig, "sqlstate", None) == UNIQUE_VIOLATION
            if not taken and latest == newest:
                raise  # The row itself is wrong. That is no race and must stay visible.
            session.expire_all()
            continue
        assert added is not None
        if found.model is not None:
            await store_hypothesis(session, added, found.model, at=as_of)
        return True
    raise ChangedMeanwhileError("Another look at this purchase was faster")


async def _root(session: AsyncSession, purchase_id: UUID) -> Purchase:
    purchases = await load_purchase_group(session, purchase_id)
    if not purchases:
        raise LookupError("There is no such purchase")
    return next(item for item in purchases if item.joined_into_id is None)


@dataclass(frozen=True, slots=True)
class _Newest:
    diagnosis_id: UUID
    number: int
    rules_version: str
    table_version: str
    facts_sha256: str
    as_of: datetime

    def is_about(self, digest: str) -> bool:
        said = (self.rules_version, self.table_version, self.facts_sha256)
        return said == (RULES_VERSION, TABLE_VERSION, digest)


async def _newest(session: AsyncSession, root_id: UUID) -> _Newest | None:
    row = FailureDiagnosis
    found = await session.execute(
        select(
            row.id,
            row.number,
            row.rules_version,
            row.table_version,
            row.facts_sha256,
            row.as_of,
        )
        .where(row.purchase_id == root_id)
        .order_by(row.number.desc())
        .limit(1)
    )
    newest = found.one_or_none()
    return _Newest(*newest) if newest is not None else None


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


async def store_hypothesis(
    session: AsyncSession, diagnosis_id: UUID, reading: ModelReading, *, at: datetime
) -> UUID | None:
    """Beside the diagnosis. If it cannot be stored, the answer of the rules stays."""
    if reading.outcome in {ReadingOutcome.NOT_NEEDED, ReadingOutcome.NOT_SENT}:
        return None
    guess = reading.hypothesis
    try:
        async with session.begin_nested():
            return await session.scalar(
                insert(FailureHypothesis)
                .values(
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
                .returning(FailureHypothesis.id)
            )
    except DBAPIError as error:
        LOGGER.error("An answer of a model was not stored: %s", type(error.orig).__name__)
        return None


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
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        reader_for: ReaderForShop | None,
    ) -> None:
        self._sessions, self._reader_for = session_factory, reader_for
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
                        session, purchase_id=purchase_id, as_of=now, reader_for=self._reader_for
                    )
            except ChangedMeanwhileError:
                busy += 1
            except Exception as error:
                failed += 1
                # Without its text, which may hold values of the purchase.
                LOGGER.warning("One purchase was not diagnosed: %s", type(error).__name__)
        return SweepResult(looked, stored, failed, busy)

    async def _next_ones(self, now: datetime) -> Sequence[UUID]:
        async with self._sessions.begin() as session:
            await _limit(session)
            after = self._after
            found = (
                await _recently_failed(session, now, after=after, limit=PURCHASES_IN_A_ROUND)
                if after is not None
                else ()
            )
            return found or await _recently_failed(session, now, limit=PURCHASES_IN_A_ROUND)


async def _recently_failed(
    session: AsyncSession, now: datetime, *, limit: int, after: UUID | None = None
) -> Sequence[UUID]:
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
        .limit(limit)
    )
    if after is not None:
        query = query.where(column > after)
    return [item for item in await session.scalars(query) if item is not None]


async def look_from(
    session: AsyncSession, start: UUID, *, now: datetime, reader_for: ReaderForShop | None
) -> SweepResult:
    """One bounded look inside the transaction of a caller. ``start`` differs from hour to hour,
    so that a long list does not always end before the same purchases."""
    chosen = list(await _recently_failed(session, now, after=start, limit=PURCHASES_IN_AN_HOUR))
    if len(chosen) < PURCHASES_IN_AN_HOUR:
        chosen += await _recently_failed(session, now, limit=PURCHASES_IN_AN_HOUR - len(chosen))
    looked = stored = failed = busy = 0
    ends = asyncio.get_running_loop().time() + SECONDS_FOR_AN_HOUR
    # Each new row keeps a lock of its whole purchase until the end. Sorted by that purchase, two
    # such looks do not wait for each other in a circle. No payment ever takes this lock.
    roots = set[UUID]()
    for purchase_id in chosen:
        try:
            async with session.begin_nested():
                roots.add((await _root(session, purchase_id)).id)
        except Exception:
            # It fails again in its own turn below, and is counted there.
            roots.add(purchase_id)
    for purchase_id in sorted(roots):
        if asyncio.get_running_loop().time() > ends:
            break
        looked += 1
        try:
            async with session.begin_nested():
                stored += await diagnose_and_store(
                    session, purchase_id=purchase_id, as_of=now, reader_for=reader_for
                )
        except ChangedMeanwhileError:
            busy += 1
        except Exception as error:
            failed += 1
            LOGGER.warning("One purchase was not diagnosed: %s", type(error).__name__)
    if looked and failed == looked:
        raise RuntimeError("No purchase could be diagnosed in this hour")
    return SweepResult(looked, stored, failed, busy)


async def _limit(session: AsyncSession) -> None:
    for name in ("statement_timeout", "lock_timeout"):
        await session.execute(
            select(func.set_config(name, str(SECONDS_FOR_A_PURCHASE * 1000), True))
        )


# --- Downtimes. -----------------------------------------------------------------------------------


class UnknownOriginError(ValueError):
    """Without a key nobody can say whether an event is from Test Mode or real."""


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
    event = await session.get(WebhookEvent, event_id)
    if event is None:
        raise LookupError("There is no such event")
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
        # It can belong to no record, also not later. Skipped, as the contract asks.
        LOGGER.warning("A downtime event names no shop and was not stored")
        return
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


async def is_about_the_facts(
    session: AsyncSession, row: FailureDiagnosis, *, as_of: datetime
) -> bool:
    """Whether a stored diagnosis still fits what is known for that moment. A payment that changed
    later cannot be turned back, so then the answer is no."""
    try:
        _, stored = await load_with_downtimes(session, purchase_id=row.purchase_id, as_of=as_of)
    except (LookupError, ValueError):
        # No diagnosis can be about this purchase, for example with a record of another shop.
        return False
    said = (row.rules_version, row.table_version, row.facts_sha256)
    return said == (RULES_VERSION, TABLE_VERSION, facts_sha256(stored))


@dataclass(frozen=True, slots=True)
class KnownFailure:
    """The newest failed try, with its one documented cause and what Razorpay advises about it."""

    diagnosis_id: UUID
    failure: AttemptDiagnosis
    # The newest try is the one that was made last. An earlier one can still fail after it.
    failed_last: bool


async def load_known_failure(
    session: AsyncSession, *, purchase_id: UUID, as_of: datetime
) -> KnownFailure | None:
    """Only if the newest stored diagnosis is about the facts of now and names a known cause.

    The advice is not stored, so it is read again from the same facts and the same table."""
    root_id, stored = await load_with_downtimes(session, purchase_id=purchase_id, as_of=as_of)
    newest = await _newest(session, root_id)
    if newest is None or not newest.is_about(facts_sha256(stored)):
        return None
    found = diagnose_sequence(stored.sequence, diagnose_attempt)
    if found.answer is not Answer.KNOWN_CAUSE or found.purchase is None:
        return None
    about = [item for item in found.purchase.attempts if item.attempt.label == found.about]
    if len(about) != 1:
        return None
    return KnownFailure(
        newest.diagnosis_id, about[0], _surely_failed_last(stored.sequence, about[0].attempt.label)
    )


def _surely_failed_last(sequence: PaymentSequence, label: str) -> bool:
    """Whether every other failed try failed earlier. What we cannot tell counts as no.

    Only an event of Razorpay says when a try failed. A read of a payment carries the time at which
    it was made.
    """
    failed_at = {
        item.label: min(
            (report.reported_at for report in item.reports if report.source == "webhook"),
            default=None,
        )
        for item in sequence.attempts
        if item.failed
    }
    this = failed_at.pop(label, None)
    return not failed_at or (
        this is not None and all(other is not None and other < this for other in failed_at.values())
    )


async def load_diagnosis_evidence(
    session: AsyncSession, *, purchase_id: UUID, as_of: datetime
) -> DiagnosisEvidence | None:
    """The row for the facts of now, or the last one, marked as not current. ``as_of`` is now: a
    question about the past would be answered with later knowledge. See ``load_with_downtimes``.

    Facts that change back get a new row, so only the newest one can be current. A purchase with a
    record of another shop raises, like the diagnosis itself. The caller has checked for which shop
    it asks.
    """
    group = [item.id for item in await load_purchase_group(session, purchase_id)]
    root_id, stored = await load_with_downtimes(session, purchase_id=purchase_id, as_of=as_of)
    newest = await _newest(session, root_id)
    current = newest is not None and newest.is_about(facts_sha256(stored))
    row = await session.get(FailureDiagnosis, newest.diagnosis_id) if newest is not None else None
    if row is None:
        row = await session.scalar(
            select(FailureDiagnosis)
            # Also what was stored for an order before it was joined into this purchase.
            .where(FailureDiagnosis.purchase_id.in_(group))
            .order_by(FailureDiagnosis.diagnosed_at.desc(), FailureDiagnosis.number.desc())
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
