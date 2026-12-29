"""Diagnosis and downtimes, joined to the product in the shadow (contracts, section 37).

``shadow_parts`` finds these functions by their names, and only while
``shadow_diagnosis_enabled`` is on. They hold no row of the product, so no payment waits for them.

Every look asks for the mode of ``failure_explanation`` at the shop (section 43): the one after a
failed payment, the frequent one, the one of each hour and the one right before a plan. Off, or no
choice: the rules explain the failure alone. ``explaining`` is the only way to a reader there. It
can only play saved answers.

``OpenQuestions`` is the other way, for the mode "shadow". It asks a provider, after the rules have
answered and stored their answer, with no transaction open, and only through a gate that nobody has
passed. What comes back is stored beside the answer of the rules. Nothing decides with it.
"""

import asyncio
import logging
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import datetime
from functools import partial
from typing import Final
from uuid import UUID

from sqlalchemy import String, cast, exists, func, literal, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from app.core.config import Settings, get_settings
from app.db.models.intelligence import FailureDiagnosis, FailureHypothesis
from app.db.models.payment import PaymentAttempt
from app.db.models.payment_promise import AIPartAnswerRecord
from app.db.models.purchase import Purchase
from app.domain.customer_messages.ai_modes import AIMode, AIPart, AnswerFate, PartMode
from app.domain.payments.sequence import RULES_VERSION, Answer
from app.integrations.razorpay.error_catalog import TABLE_VERSION, diagnose_attempt
from app.integrations.recorded_answers import RECORDED_PROVIDER
from app.integrations.sequence_diagnosis_task import (
    PROMPT_VERSION,
    ModelReading,
    ReadingOutcome,
    SequenceReader,
)
from app.services import payment_intelligence
from app.services.customer_message_ai_modes import AIModes, AnswerRecord
from app.services.payment_ai import part_version
from app.services.payment_diagnosis_service import PaymentDiagnosis, StoredSequence, diagnose_stored
from app.services.payment_promise_store import StoredModes
from app.services.provider_requests import Desk, OneQuestion

LOGGER = logging.getLogger("reclaimrail.shadow-diagnosis")
PART: Final = AIPart.FAILURE_EXPLANATION
CALL: Final = "failure-hypothesis:"
MODE_NOT_KNOWN: Final = "mode_at_that_time_not_known"
_FATES: Final = {
    ReadingOutcome.CITATIONS_EXIST.value: AnswerFate.USED,
    ReadingOutcome.DISCARDED.value: AnswerFate.REFUSED,
    ReadingOutcome.FAILED.value: AnswerFate.NO_ANSWER,
}


def explanation_version(provider: str, model: str) -> str:
    return part_version(provider, model, PROMPT_VERSION)


def version_of(reader: SequenceReader) -> str:
    transport = reader._transport
    return explanation_version(transport.provider_name, transport.model_name)


def explanation_ceiling(settings: Settings) -> AIMode:
    """How far the setting lets it go. Shadow also needs a gate, and none has passed."""
    return AIMode(settings.payment_diagnosis_model)


async def explanation_mode(
    session: AsyncSession, account_id: str, *, settings: Settings, reader_version: str
) -> PartMode:
    return await AIModes(StoredModes(session), ceiling=explanation_ceiling(settings)).current(
        account_id, PART, reader_version=reader_version
    )


def explaining(settings: Settings) -> payment_intelligence.ReaderForShop:
    """For every look: who may explain at a shop, asked again each time."""
    return partial(reader_for_shop, settings=settings)


async def reader_for_shop(
    session: AsyncSession, account_id: str, *, settings: Settings
) -> SequenceReader | None:
    """None: the rules alone speak. The mode is only read here, never locked."""
    if explanation_ceiling(settings) is not AIMode.RECORDED:
        return None
    reader = payment_intelligence.reader_of(settings)
    if reader is None:
        return None
    mode = await explanation_mode(
        session, account_id, settings=settings, reader_version=version_of(reader)
    )
    return reader if mode.mode is not AIMode.OFF else None


async def after_failed_payment(
    session: AsyncSession, attempt_id: UUID, happened_at: datetime
) -> None:
    purchase_id = await session.scalar(
        select(PaymentAttempt.purchase_id).where(PaymentAttempt.id == attempt_id)
    )
    # A payment that belongs to no purchase yet is found by the sweep as soon as it does.
    if purchase_id is None:
        return
    # A job can run much later. Its answer says what is known then, not at the time of the payment.
    await payment_intelligence.diagnose_and_store(
        session,
        purchase_id=purchase_id,
        as_of=happened_at,
        reader_for=explaining(get_settings()),
    )


async def after_downtime_event(
    session: AsyncSession, event_id: UUID, happened_at: datetime
) -> None:
    await payment_intelligence.store_event(session, event_id, handled_at=happened_at)


async def diagnosis_every_hour(session: AsyncSession, hour_id: UUID, happened_at: datetime) -> None:
    """A safety net for lost notes. The frequent look is in the incident detection worker."""
    now = max(happened_at, payment_intelligence.utc_now())
    await payment_intelligence.look_from(
        session, hour_id, now=now, reader_for=explaining(get_settings())
    )


# --- Asking a provider, beside the stored answer of the rules. ------------------------------------

QUESTIONS_IN_A_ROUND: Final = 20
# After this no other question begins in the same round. With the longest one it stays inside the
# time that a step of the worker has.
SECONDS_FOR_A_ROUND: Final = 60.0


class OpenQuestions:
    """Takes the newest diagnoses that leave more than one cause open, in turns.

    A cause that the rules call unknown is not sent. The rules named no cause for it, so a model
    could name none either: what it may pick from is what the rules left open.
    """

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        desk: Desk,
        *,
        clock: Callable[[], datetime],
    ) -> None:
        self._sessions, self._desk, self._clock = session_factory, desk, clock
        self._after: UUID | None = None

    async def run(self) -> Counter[str]:
        """What became of each question. ``asked`` counts requests that began to leave."""
        counts: Counter[str] = Counter(asked=0)
        if self._desk.missing():
            # Known without a look at any purchase.
            return counts + Counter(gate_missing=1)
        ends = asyncio.get_running_loop().time() + SECONDS_FOR_A_ROUND
        for diagnosis_id, purchase_id, account_id in await self._next_ones():
            if asyncio.get_running_loop().time() > ends:
                break
            # Before the question, so that a bad purchase never holds back the others.
            self._after = diagnosis_id
            try:
                counts[await self._explain(diagnosis_id, purchase_id, account_id, counts)] += 1
            except Exception as error:
                counts["failed"] += 1
                # Without its text, which may hold values of the purchase.
                LOGGER.warning("An open question was not asked: %s", type(error).__name__)
        return counts

    async def _next_ones(self) -> Sequence[tuple[UUID, UUID, str]]:
        row, newer = FailureDiagnosis, aliased(FailureDiagnosis)
        query = (
            select(row.id, row.purchase_id, Purchase.account_id)
            .join(Purchase, Purchase.id == row.purchase_id)
            .where(
                Purchase.account_id.is_not(None),
                row.answer == Answer.HYPOTHESIS.value,
                func.jsonb_array_length(row.causes) > 1,
                row.rules_version == RULES_VERSION,
                row.table_version == TABLE_VERSION,
                row.as_of > self._clock() - payment_intelligence.LOOK_AGAIN_FOR,
                ~exists().where(newer.purchase_id == row.purchase_id, newer.number > row.number),
                ~exists().where(FailureHypothesis.diagnosis_id == row.id),
            )
            .order_by(row.id)
            .limit(QUESTIONS_IN_A_ROUND)
        )
        async with self._sessions() as session:
            found = (
                (await session.execute(query.where(row.id > self._after))).all()
                if self._after is not None
                else ()
            )
            found = found or (await session.execute(query)).all()
        return [(one, purchase, str(account)) for one, purchase, account in found]

    async def _facts(
        self, diagnosis_id: UUID, purchase_id: UUID
    ) -> tuple[StoredSequence, PaymentDiagnosis] | None:
        """The facts that the stored answer is about. None: they are not the same any more."""
        async with (
            asyncio.timeout(payment_intelligence.SECONDS_FOR_A_PURCHASE),
            self._sessions.begin() as session,
        ):
            await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            row = await session.get_one(FailureDiagnosis, diagnosis_id)
            _, stored = await payment_intelligence.load_with_downtimes(
                session, purchase_id=purchase_id, as_of=self._clock()
            )
            if payment_intelligence.facts_sha256(stored) != row.facts_sha256:
                return None
        return stored, diagnose_stored(stored)

    async def _explain(
        self, diagnosis_id: UUID, purchase_id: UUID, account_id: str, counts: Counter[str]
    ) -> str:
        if (facts := await self._facts(diagnosis_id, purchase_id)) is None:
            return "facts_changed"
        stored, by_rules = facts
        question = self._desk.question(
            self._sessions,
            account_id=account_id,
            purchase_id=purchase_id,
            about=diagnosis_id,
            clock=self._clock,
        )
        # The question has the shorter limit, so that its own end is counted.
        reader = SequenceReader(question, time_limit_seconds=self._desk.seconds + 10)
        reading = await reader.read(stored.sequence, by_rules.diagnosis, diagnose_attempt)
        if not question.sent:
            # Nothing was asked, so there is nothing to keep. The rules stand alone.
            return (question.refused or reading.outcome.value).partition(":")[0]
        counts["asked"] += 1
        return await self._keep(diagnosis_id, account_id, question, reading)

    async def _keep(
        self, diagnosis_id: UUID, account_id: str, question: OneQuestion, reading: ModelReading
    ) -> str:
        """The answer and its fate together, or neither."""
        now = self._clock()
        async with self._sessions.begin() as session:
            added = await payment_intelligence.store_hypothesis(
                session,
                diagnosis_id,
                replace(reading, model=(reading.model or "unknown")[:128]),
                at=now,
            )
            if added is None:
                return "not_stored"
            await AIModes(StoredModes(session)).answered(
                AnswerRecord(
                    call_id=f"{CALL}{added}",
                    account_id=account_id,
                    part=PART,
                    mode=AIMode.SHADOW,
                    mode_version=question.mode_version,
                    fate=_FATES[reading.outcome.value],
                    reason=reading.problem[:200] if reading.problem else None,
                    answered_at=now,
                )
            )
        return reading.outcome.value


async def note_explanations(
    session_factory: async_sessionmaker[AsyncSession], *, settings: Settings, most: int = 200
) -> Counter[str]:
    """Keep the fate of each explanation that a look stored, once. The incident worker calls it. A
    shadow part cannot: those may not write into the tables of the modes.

    ``while_off`` counts answers that came although the part was off for the shop. Every look asks
    for the mode, so more than zero is a defect, or a mode that ended in between. When the mode
    changed after an answer we do not know which one held, and its reason says so. So this runs
    soon after the looks, not once a week.
    """
    counts: Counter[str] = Counter()
    async with session_factory() as session:
        rows = (
            await session.execute(
                select(FailureHypothesis, Purchase.account_id)
                .join(FailureDiagnosis, FailureDiagnosis.id == FailureHypothesis.diagnosis_id)
                .join(Purchase, Purchase.id == FailureDiagnosis.purchase_id)
                .where(
                    Purchase.account_id.is_not(None),
                    ~exists().where(
                        AIPartAnswerRecord.call_id
                        == literal(CALL) + cast(FailureHypothesis.id, String)
                    ),
                )
                .order_by(FailureHypothesis.answered_at, FailureHypothesis.id)
                .limit(most)
            )
        ).tuples()
        found = [(row, account_id) for row, account_id in rows if account_id is not None]
    for row, account_id in found:
        async with session_factory.begin() as session:
            mode = await explanation_mode(
                session,
                account_id,
                settings=settings,
                reader_version=explanation_version(row.provider, row.model),
            )
            not_known = mode.changed_at is not None and row.answered_at < mode.changed_at
            if not_known:
                mode = PartMode(account_id, PART)
            fate = _FATES[row.outcome]
            await AIModes(StoredModes(session)).answered(
                AnswerRecord(
                    call_id=f"{CALL}{row.id}",
                    account_id=account_id,
                    part=PART,
                    mode=AIMode.RECORDED
                    if mode.mode is not AIMode.OFF and row.provider == RECORDED_PROVIDER
                    else mode.mode,
                    mode_version=mode.version,
                    fate=fate,
                    reason=MODE_NOT_KNOWN if not_known else row.problem,
                    answered_at=row.answered_at,
                )
            )
        counts[fate.value] += 1
        counts["mode_not_known"] += not_known
        counts["while_off"] += mode.mode is AIMode.OFF and not not_known
    return counts
