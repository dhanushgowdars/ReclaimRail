"""What is known right before a recovery is planned (A3).

The order of one look: the diagnosis of the facts of this moment, the outages at the time that the
plan is made for, the steps that the policy allows, and then the draw and the choice among them. All
of it is stored before the plan exists, so nothing here can rest on what came later. The time of the
diagnosis can be seconds after the time of the plan, which begins with the round; the plan reads the
same rows of payments after the look.

**The fixed rule makes the plan.** A look returns only the ID that the plan gets, so that both can
be compared. Outages reach the plan on their own, through `recovery_incident_context.py`.

It must never cost a payment or a plan:
- It holds no row of a payment, purchase or case. What a part tries to write elsewhere is refused.
- Each part has a transaction of its own. If it fails or is late, that is stored, and the next one
  goes on with less: without a fresh diagnosis the cause is "unclear", never an older guess.
- A look has three seconds, and all looks of one round have ten. After that plans go on without it.
- Recorded explanations are played only for a shop that has that mode.

**The strategist** (AR-03) is a model that may name one of the allowed steps. No request of it can
leave today: its gate has not passed (`provider_requests.py`), and no table can keep its mode for a
shop yet. While that is so, a look is exactly what it was. With both, a look goes like this:

1. work out the choice in a transaction, and find out what the strategist would be asked;
2. take that transaction back and ask, with nothing open and nothing held;
3. work out the choice again. The answer is played like a saved one, only for the very same
   question, and goes through the existing adjudicator.

It has its own time beside that of the looks. No answer in time means the choice of the rules.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import monotonic
from typing import Any, Final
from uuid import UUID, uuid4

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings, get_settings
from app.db.models.intelligence import DecisionLook, ExperimentAssignment
from app.db.models.payment import PaymentAttempt
from app.db.models.recovery import RecoveryCase
from app.domain.customer_messages.ai_modes import AIMode, AIPart
from app.domain.incidents.downtime import NOTICE_LABELS
from app.domain.incidents.lifecycle import EVIDENCE_LABELS
from app.domain.strategy.strategist import Evidence, Packet, RecordedStrategist
from app.integrations.strategist_task import AskingStrategist
from app.services.assigned_purchases import purchase_groups
from app.services.original_order_service import original_order_rules
from app.services.payment_ai import desk_of
from app.services.payment_intelligence import (
    ChangedMeanwhileError,
    diagnose_and_store,
    load_diagnosis_evidence,
)
from app.services.payment_outage_notices import load_payment_notices
from app.services.provider_requests import Desk
from app.services.recovery_incident_context import (
    load_active_recovery_incident_context,
    load_own_incident_context,
)
from app.services.recovery_options import PermittedOptions, options_of_case
from app.services.shadow_diagnosis import explaining
from app.services.shadow_learning import (
    KnownCause,
    ToChoose,
    cause_of,
    choose_before_the_plan,
    learning_is_ready,
)
from app.services.shadow_parts import watched

LOGGER = logging.getLogger("reclaimrail.decision-look")
SessionFactory = async_sessionmaker[AsyncSession]
SECONDS_FOR_A_LOOK: Final = 3.0
SECONDS_FOR_A_ROUND: Final = 10.0
SECONDS_TO_STORE: Final = 1.0
# Beside the time of the looks. Start values: a plan waits so much longer, at most once for each
# purchase, and all plans of one round together not longer than the second.
SECONDS_FOR_A_QUESTION: Final = 5.0
SECONDS_FOR_ALL_QUESTIONS: Final = 10.0
# To count the question and to correct the count.
SECONDS_AROUND_A_QUESTION: Final = 1.0
# What is left at least for the choice after a question.
SECONDS_TO_CHOOSE: Final = 1.0
_QUESTION: Final = "question"


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(slots=True)
class _Look:
    """What becomes one row of `decision_looks`."""

    plan_id: UUID
    recovery_case_id: UUID
    decided_for: datetime
    purchase_id: UUID | None = None
    account_id: str | None = None
    diagnosis: str = "off"
    diagnosis_id: UUID | None = None
    cause: KnownCause = field(default_factory=KnownCause)
    outage: str = "failed"
    outages: list[dict[str, Any]] = field(default_factory=list)
    outage_evidence: tuple[Evidence, ...] = ()
    outage_pauses: bool = False
    strategy: str = "off"
    permitted: PermittedOptions | None = None
    problems: list[str] = field(default_factory=list)
    # Spent on a question to the strategist. Not part of the time of the looks.
    asked_seconds: float = 0.0


class _QuestionFirstError(Exception):
    """The transaction is taken back before anybody is asked."""


class _Listening:
    """Hears what the strategist would be asked, and has no answer."""

    def __init__(self) -> None:
        self.packet: Packet | None = None

    async def propose(self, packet: Packet) -> str:
        self.packet = packet
        return ""


class DecisionIntelligence:
    """One for each round of a worker. It holds the time that is left for all looks together."""

    def __init__(
        self, session_factory: SessionFactory, settings: Settings, *, strategist: Desk | None = None
    ) -> None:
        self._sessions = session_factory
        self._settings = settings
        self._left = SECONDS_FOR_A_ROUND
        # Without the gate it is not there at all.
        self._desk = strategist if strategist is not None and not strategist.missing() else None
        self._left_to_ask = SECONDS_FOR_ALL_QUESTIONS

    async def look(self, recovery_case_id: UUID, *, planned_at: datetime) -> UUID:
        """The ID for the plan that comes next, also if this look could not be stored."""
        started, found = monotonic(), _Look(uuid4(), recovery_case_id, planned_at)
        try:
            await self._look(found, started)
        except Exception:
            LOGGER.exception("No look is stored for the plan of recovery case %s", recovery_case_id)
        finally:
            self._left -= monotonic() - started - found.asked_seconds
            self._left_to_ask -= found.asked_seconds
        return found.plan_id

    async def _look(self, found: _Look, started: float) -> None:
        case_id, planned_at = found.recovery_case_id, found.decided_for
        until = started + min(SECONDS_FOR_A_LOOK, max(self._left, 0.0))
        looked_at = utc_now()
        # None: nobody listens, as without a strategist.
        listening = _Listening() if self._desk is not None else None
        answered: RecordedStrategist | None = None

        async def run(part: Callable[[AsyncSession], Awaitable[str]], isolation: str) -> str:
            name = part.__name__.strip("_")
            try:
                async with asyncio.timeout(max(until - monotonic(), 0.0)):
                    try:
                        return await self._run(part, isolation, until - monotonic())
                    except ChangedMeanwhileError:
                        # The job beside us stored this purchase first. A new transaction sees it.
                        return await self._run(part, isolation, until - monotonic())
            except _QuestionFirstError:
                return _QUESTION
            except TimeoutError:
                found.problems.append(f"{name}: no time left")
                return "late"
            except Exception as error:
                LOGGER.exception("The part %s of a look failed. The plan goes on without it", name)
                found.problems.append(f"{name}: {type(error).__name__}")
                return "failed"

        async def _purchase(session: AsyncSession) -> str:
            case = await session.get_one(RecoveryCase, case_id)
            attempt = await session.get_one(PaymentAttempt, case.payment_attempt_id)
            account_id = attempt.account_id
            if case.purchase_id is not None:
                group = (await purchase_groups(session, [case.purchase_id]))[case.purchase_id]
                found.purchase_id = group.root.id
                account_id = group.root.account_id or account_id
            found.account_id = account_id
            return "read"

        async def _diagnosis(session: AsyncSession) -> str:
            if found.purchase_id is None:
                return "none"
            now = max(planned_at, utc_now())
            await diagnose_and_store(
                session,
                purchase_id=found.purchase_id,
                as_of=now,
                reader_for=explaining(self._settings),
            )
            known = await load_diagnosis_evidence(session, purchase_id=found.purchase_id, as_of=now)
            if known is None or not known.current:
                # Another look was faster with other facts, or the purchase cannot be judged.
                return "none"
            found.diagnosis_id = known.diagnosis_id
            found.cause = cause_of(
                known.diagnosis_id,
                known.answer.value,
                [cause.value for cause in known.causes],
                known.favoured.value if known.favoured is not None else None,
            )
            return "fresh"

        async def _outages(session: AsyncSession) -> str:
            case = await session.get_one(RecoveryCase, case_id)
            own = await load_own_incident_context(
                session,
                source_incident_id=case.source_incident_id,
                currency=case.currency,
                payment_method=case.payment_method,
                payment_attempt_id=case.payment_attempt_id,
                as_of=planned_at,
            )
            # The very question that the plan asks, for the same moment and with the same switch.
            counts = await load_active_recovery_incident_context(
                session,
                source_incident_id=case.source_incident_id,
                currency=case.currency,
                payment_method=case.payment_method,
                payment_attempt_id=case.payment_attempt_id,
                as_of=planned_at,
            )
            told = await load_payment_notices(
                session, payment_attempt_id=case.payment_attempt_id, as_of=planned_at
            )
            outages: list[dict[str, Any]] = [
                {
                    "evidence_id": f"incident:{item.record_id}",
                    "source": item.downtime.origin.value,
                    "label": NOTICE_LABELS[item.downtime.origin],
                    "affects": item.affects,
                    "severity": item.severity.value,
                    "match": item.match.value,
                    "missing": list(item.missing),
                    "confirmed_at": item.downtime.confirmed_at.isoformat(),
                }
                for item in told
            ]
            if own is not None:
                outages.append(
                    {
                        "evidence_id": f"incident:{own.incident_id}",
                        "source": own.evidence_kind.value,
                        "label": EVIDENCE_LABELS[own.evidence_kind],
                        "affects": own.dimension_value,
                        "severity": own.severity.value,
                        "match": "same_instrument",
                        "missing": [],
                    }
                )
            found.outages = outages
            found.outage_evidence = tuple(
                Evidence(str(item["evidence_id"]), "outage", str(item["severity"]))
                for item in outages
                if item["match"] == "same_instrument"
            )
            found.outage_pauses = counts is not None and counts.stops_recovery
            return "read"

        async def _strategy(session: AsyncSession) -> str:
            found.permitted = await options_of_case(
                session,
                recovery_case_id=case_id,
                now=planned_at,
                original_order=original_order_rules(self._settings),
            )
            if found.purchase_id is None or not learning_is_ready():
                return "not_eligible"
            asks = listening is not None and await self._may_be_asked(session, found.account_id)
            drawn = await choose_before_the_plan(
                session,
                ToChoose(
                    recovery_case_id=case_id,
                    purchase_id=found.purchase_id,
                    now=planned_at,
                    plan_id=found.plan_id,
                    cause=found.cause,
                    outages=found.outage_evidence,
                    claims=found.permitted.claims if found.permitted is not None else (),
                    permitted=found.permitted,
                ),
                strategist=answered or (listening if asks else None),
            )
            if drawn and asks and listening is not None and listening.packet is not None:
                raise _QuestionFirstError
            if drawn:
                return "drawn"
            before = await session.scalar(
                select(exists().where(ExperimentAssignment.purchase_id == found.purchase_id))
            )
            return "drawn_before" if before else "not_eligible"

        await run(_purchase, "READ COMMITTED")
        if self._settings.shadow_diagnosis_enabled:
            # One state of the database for the facts and for the answer about them.
            found.diagnosis = await run(_diagnosis, "REPEATABLE READ")
            if found.diagnosis != "fresh":
                found.diagnosis_id, found.cause = None, KnownCause()
        found.outage = await run(_outages, "REPEATABLE READ")
        if found.outage != "read":
            found.outages, found.outage_evidence, found.outage_pauses = [], (), False
        if self._settings.shadow_learning_enabled:
            found.strategy = await run(_strategy, "READ COMMITTED")
            if found.strategy == _QUESTION:
                assert listening is not None and listening.packet is not None
                left = until - monotonic()
                answered = await self._ask(found, listening.packet)
                listening = None
                until = monotonic() + max(left, SECONDS_TO_CHOOSE)
                found.strategy = await run(_strategy, "READ COMMITTED")
        await self._store(found, looked_at, started)

    async def _may_be_asked(self, session: AsyncSession, account_id: str | None) -> bool:
        """Only read. The mode is asked for again when the question is counted."""
        if self._desk is None or account_id is None:
            return False
        return (await self._desk.mode_at(session, account_id)).mode is AIMode.SHADOW

    async def _ask(self, found: _Look, packet: Packet) -> RecordedStrategist | None:
        """None: nobody was asked, so the choice is what it would be without a strategist."""
        desk = self._desk
        seconds = min(SECONDS_FOR_A_QUESTION, self._left_to_ask)
        if desk is None or found.account_id is None or found.purchase_id is None:
            return None
        if seconds <= SECONDS_AROUND_A_QUESTION:
            found.problems.append("strategist: no time left")
            return None
        began, answers = monotonic(), dict[Packet, str]()
        question = desk.question(
            self._sessions,
            account_id=found.account_id,
            purchase_id=found.purchase_id,
            about=found.purchase_id,
            clock=utc_now,
            seconds=seconds - SECONDS_AROUND_A_QUESTION,
        )
        try:
            async with asyncio.timeout(seconds):
                answers[packet] = await AskingStrategist(question).propose(packet)
        except Exception as error:  # noqa: BLE001 - the rules have their answer already
            why = question.refused or question.failure or type(error).__name__
            LOGGER.warning("The strategist gave no answer: %s", why)
            found.problems.append(f"strategist: {why}")
        finally:
            found.asked_seconds = monotonic() - began
        return RecordedStrategist(answers, desk.version) if question.sent else None

    async def _run(
        self, part: Callable[[AsyncSession], Awaitable[str]], isolation: str, seconds: float
    ) -> str:
        async with self._sessions.begin() as session:
            connection = (
                await session.connection(execution_options={"isolation_level": isolation})
            ).sync_connection
            assert connection is not None
            await _limit(session, seconds)
            with watched(connection, session.sync_session):
                return await part(session)

    async def _store(self, found: _Look, looked_at: datetime, started: float) -> None:
        permitted = found.permitted
        async with asyncio.timeout(SECONDS_TO_STORE), self._sessions.begin() as session:
            await _limit(session, SECONDS_TO_STORE)
            session.add(
                DecisionLook(
                    id=found.plan_id,
                    recovery_case_id=found.recovery_case_id,
                    purchase_id=found.purchase_id,
                    account_id=found.account_id,
                    decided_for=found.decided_for,
                    looked_at=looked_at,
                    diagnosis=found.diagnosis,
                    diagnosis_id=found.diagnosis_id,
                    cause=found.cause.word,
                    cause_is_certain=found.cause.certain,
                    outage=found.outage,
                    outages=found.outages,
                    outage_pauses=found.outage_pauses,
                    strategy=found.strategy,
                    options=[item.key for item in permitted.allowed] if permitted else [],
                    policy_answer=permitted.policy_answer if permitted else None,
                    problems=found.problems,
                    took_ms=round((monotonic() - started) * 1000),
                )
            )


async def _limit(session: AsyncSession, seconds: float) -> None:
    for name in ("statement_timeout", "lock_timeout"):
        # 0 would mean no limit at all.
        value = str(max(round(seconds * 1000), 1))
        await session.execute(select(func.set_config(name, value, True)))


def decision_intelligence(session_factory: SessionFactory) -> DecisionIntelligence | None:
    """None while every part of it is off. Then planning is exactly what it was."""
    settings = get_settings()
    if not (settings.shadow_diagnosis_enabled or settings.shadow_learning_enabled):
        return None
    return DecisionIntelligence(
        session_factory, settings, strategist=desk_of(settings, AIPart.RECOVERY_STRATEGIST)
    )
