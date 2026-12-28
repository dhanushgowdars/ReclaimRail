"""Diagnosis and downtimes, joined to the product in the shadow (contracts, section 37).

``shadow_parts`` finds these functions by their names, and only while
``shadow_diagnosis_enabled`` is on. They hold no row of the product, so no payment waits for them.

Every look asks for the mode of ``failure_explanation`` at the shop (section 43): the one after a
failed payment, the frequent one, the one of each hour and the one right before a plan. Off, or no
choice: the rules explain the failure alone. ``explaining`` is the only way to a reader. It can only
play saved answers; no setting leads to a provider.
"""

from collections import Counter
from datetime import datetime
from functools import partial
from typing import Final
from uuid import UUID

from sqlalchemy import String, cast, exists, literal, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings, get_settings
from app.db.models.intelligence import FailureDiagnosis, FailureHypothesis
from app.db.models.payment import PaymentAttempt
from app.db.models.payment_promise import AIPartAnswerRecord
from app.db.models.purchase import Purchase
from app.domain.customer_messages.ai_modes import AIMode, AIPart, AnswerFate, PartMode
from app.integrations.recorded_answers import RECORDED_PROVIDER
from app.integrations.sequence_diagnosis_task import (
    PROMPT_VERSION,
    ReadingOutcome,
    SequenceReader,
)
from app.services import payment_intelligence
from app.services.customer_message_ai_modes import AIModes, AnswerRecord
from app.services.payment_promise_store import StoredModes

PART: Final = AIPart.FAILURE_EXPLANATION
CALL: Final = "failure-hypothesis:"
MODE_NOT_KNOWN: Final = "mode_at_that_time_not_known"
_FATES: Final = {
    ReadingOutcome.CITATIONS_EXIST.value: AnswerFate.USED,
    ReadingOutcome.DISCARDED.value: AnswerFate.REFUSED,
    ReadingOutcome.FAILED.value: AnswerFate.NO_ANSWER,
}


def explanation_version(provider: str, model: str) -> str:
    """What a mode is given to. Another model or another instruction has to earn its own."""
    return f"{provider}/{model}/{PROMPT_VERSION}"[:200]


def version_of(reader: SequenceReader) -> str:
    transport = reader._transport
    return explanation_version(transport.provider_name, transport.model_name)


def explanation_ceiling(settings: Settings) -> AIMode:
    """Only saved answers can be played. There is no setting that leads to a provider."""
    return AIMode.RECORDED if settings.payment_diagnosis_model == "recorded" else AIMode.OFF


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
    if explanation_ceiling(settings) is AIMode.OFF:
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


async def note_explanations(
    session_factory: async_sessionmaker[AsyncSession], *, settings: Settings, most: int = 200
) -> Counter[str]:
    """Keep the fate of each explanation that a model gave, once. The incident worker calls it. A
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
