"""Counts what the outage rule holds back (AR-09). Off by default, and nothing depends on it.

A place that is refused only leaves a note. After its own work is stored, and with no lock of it
held, the notes are written in transactions of their own. Whatever goes wrong there costs the note
and nothing else: no answer, plan, message, approval or time changes.
"""

import asyncio
import logging
import random
from collections.abc import AsyncIterator, Awaitable, Callable, Collection
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import wraps
from typing import Any, Final, TypeVar, cast
from uuid import UUID

from sqlalchemy import and_, case, desc, func, literal, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.db.models.incident import RecoveryResumption, RevenueIncident
from app.db.models.outage_hold import OutageHold
from app.db.models.purchase import Purchase
from app.db.models.recovery import RecoveryCase
from app.domain.incidents.downtime import DowntimeState
from app.domain.incidents.lifecycle import EvidenceKind
from app.domain.recovery.contact_hours import ContactHoursPolicy
from app.domain.recovery.models import (
    RecoveryActionProposal,
    RecoveryActionType,
    RecoveryCaseSnapshot,
    RecoveryGuardrail,
    RecoveryPolicyDecision,
)
from app.domain.recovery.outage_holds import (
    HoldClass,
    HoldPlace,
    HoldRule,
    SecondAnswer,
    rule_that_held,
    second_answer,
)
from app.services.recovery_incident_context import (
    ACTIVE_INCIDENT_STATUSES,
    Rail,
    incident_concerns,
    incident_counts_at,
    load_active_recovery_incident_context,
    load_rail,
)

LOGGER = logging.getLogger(__name__)
# A customer may be waiting, so a note gives up early.
LOCK_WAIT, STATEMENT_WAIT = timedelta(milliseconds=200), timedelta(milliseconds=800)
SECONDS_FOR_THE_NOTES: Final = 1.0
# For all plans of one round together, because the next round waits for it.
SECONDS_FOR_THE_PLANS: Final = 2.0
OUTSIDE_HOURS: Final = "outside_contact_hours"
STOPPING: Final = ("high", "critical")
WAYS: Final = ("card", "netbanking", "upi", "wallet")
SessionFactory = async_sessionmaker[AsyncSession]
# Another reason against the step that the place would only have asked for later. None: nothing.
LaterCheck = Callable[[AsyncSession], Awaitable[str | None]]


@dataclass(frozen=True, slots=True)
class HoldNote:
    place: HoldPlace
    recovery_case_id: UUID
    at: datetime
    answer: SecondAnswer
    # Our page asks once more whether somebody agreed after an unclear failure.
    needs_a_yes: bool = False
    # Set if the place also looks at the hours in which customers may be written to.
    hours: ContactHoursPolicy | None = None
    later: LaterCheck | None = None


@dataclass(slots=True)
class _Notes:
    hours: ContactHoursPolicy | None
    notes: list[HoldNote] = field(default_factory=list)


_NOTES: ContextVar[_Notes | None] = ContextVar("outage_hold_notes", default=None)


def note_refusal(
    place: HoldPlace,
    *,
    recovery_case_id: UUID,
    snapshot: RecoveryCaseSnapshot,
    proposal: RecoveryActionProposal,
    decision: RecoveryPolicyDecision,
    at: datetime,
    person_needed: bool = False,
    needs_a_yes: bool = False,
    settled: frozenset[RecoveryGuardrail] = frozenset(),
    also: Callable[[SecondAnswer], SecondAnswer] | None = None,
    later: LaterCheck | None = None,
) -> None:
    """Remember a refusal of the outage rule. It reads nothing and never raises."""
    notes = _NOTES.get()
    if notes is None:
        return
    try:
        rule = rule_that_held(decision.guardrails)
        if rule is None:
            return
        answer = second_answer(
            snapshot, proposal, rule=rule, at=at, person_needed=person_needed, settled=settled
        )
        if also is not None:
            answer = also(answer)
        # A link alone reaches nobody. The address does: the shop writes as soon as it has it.
        reaches = place is HoldPlace.MESSAGE or (
            place is HoldPlace.OFFER
            and proposal.action_type is RecoveryActionType.RESUME_ORIGINAL_ORDER
        )
        notes.notes.append(
            HoldNote(
                place,
                recovery_case_id,
                at,
                answer,
                needs_a_yes,
                hours=notes.hours if reaches else None,
                later=later,
            )
        )
    except Exception:
        LOGGER.warning("An outage hold was not counted", exc_info=True)


@asynccontextmanager
async def counting_holds(
    sessions: SessionFactory | AsyncSession, *, hours: ContactHoursPolicy | None = None
) -> AsyncIterator[None]:
    """Collect the notes of everything inside, and write them when it is over, also if it failed."""
    if not get_settings().outage_hold_count_enabled or _NOTES.get() is not None:
        yield
        return
    collected = _Notes(hours)
    notes, token = collected.notes, _NOTES.set(collected)
    try:
        yield
    except Exception:
        _NOTES.reset(token)
        await _write(sessions, notes)
        raise
    except BaseException:
        _NOTES.reset(token)
        raise
    _NOTES.reset(token)
    await _write(sessions, notes)


Work = TypeVar("Work", bound=Callable[..., Awaitable[Any]])


def counts_holds(work: Work) -> Work:
    """For a function whose first argument is a session factory, or an object that holds one."""

    @wraps(work)
    async def counted(first: Any, *args: Any, **kwargs: Any) -> Any:
        hours = kwargs.get("contact_hours") or getattr(kwargs.get("tools"), "contact_hours", None)
        async with counting_holds(getattr(first, "session_factory", first), hours=hours):
            return await work(first, *args, **kwargs)

    return cast(Work, counted)


async def _write(sessions: SessionFactory | AsyncSession, notes: Collection[HoldNote]) -> None:
    if not notes:
        return
    try:
        factory = (
            async_sessionmaker(sessions.bind, expire_on_commit=False)
            if isinstance(sessions, AsyncSession)
            else sessions
        )
        async with asyncio.timeout(SECONDS_FOR_THE_NOTES):
            for note in notes:
                async with factory.begin() as session:
                    await _short_waits(session)
                    await store_hold(session, note)
    except Exception as error:
        LOGGER.warning("%s outage holds were not all counted: %s", len(notes), type(error).__name__)


async def _short_waits(session: AsyncSession) -> None:
    for name, wait in (("lock_timeout", LOCK_WAIT), ("statement_timeout", STATEMENT_WAIT)):
        await session.execute(
            text("SELECT set_config(:name, :wait, true)"),
            {"name": name, "wait": f"{wait // timedelta(milliseconds=1)}ms"},
        )


@dataclass(frozen=True, slots=True)
class _Outage:
    outage_id: UUID
    source: str
    severity: str
    scope: str
    notice: bool = False


async def _outage_now(
    session: AsyncSession, recovery_case: RecoveryCase, *, at: datetime
) -> _Outage | None:
    found = await load_active_recovery_incident_context(
        session,
        source_incident_id=recovery_case.source_incident_id,
        currency=recovery_case.currency,
        payment_method=recovery_case.payment_method,
        payment_attempt_id=recovery_case.payment_attempt_id,
        as_of=at,
    )
    if found is None or not found.stops_recovery:
        return None
    origin = found.notice_origin
    return _Outage(
        found.incident_id,
        origin.value if origin is not None else found.evidence_kind.value,
        found.severity.value,
        found.scope,
        origin is not None,
    )


async def _outage_just_over(
    session: AsyncSession, recovery_case: RecoveryCase, rail: Rail, *, at: datetime
) -> _Outage | None:
    """It held the purchase at that moment, and its end was recorded before this note was."""
    row = RevenueIncident
    incident = await session.scalar(
        select(row)
        .where(
            row.resolved_at >= at,
            row.first_detected_at <= at,
            row.severity.in_(STOPPING),
            row.currency == recovery_case.currency,
            or_(
                row.id == recovery_case.source_incident_id,
                incident_concerns(rail, method=recovery_case.payment_method),
            ),
        )
        .order_by(desc(row.last_detected_at), row.id)
        .limit(1)
    )
    if incident is None:
        return None
    return _Outage(incident.id, incident.evidence_kind, incident.severity, incident.scope)


async def _outage_before(
    session: AsyncSession, recovery_case: RecoveryCase, rail: Rail, *, at: datetime
) -> _Outage | None:
    """The outage whose end still makes this purchase wait."""
    row = RevenueIncident
    incident = await session.scalar(
        select(row)
        .join(RecoveryResumption, RecoveryResumption.incident_id == row.id)
        .join(RecoveryCase, RecoveryCase.id == RecoveryResumption.recovery_case_id)
        .where(
            RecoveryCase.purchase_id == recovery_case.purchase_id,
            RecoveryResumption.release_at > at,
        )
        .order_by(desc(RecoveryResumption.release_at))
        .limit(1)
    )
    if incident is None:
        # Its evidence ran out, and nobody has recorded the end yet.
        incident = await session.scalar(
            select(row)
            .where(
                row.status.in_(ACTIVE_INCIDENT_STATUSES),
                row.severity.in_(STOPPING),
                row.currency == recovery_case.currency,
                or_(
                    row.id == recovery_case.source_incident_id,
                    incident_concerns(rail, method=recovery_case.payment_method),
                ),
            )
            .order_by(desc(row.last_detected_at), row.id)
            .limit(1)
        )
    if incident is None:
        return None
    return _Outage(incident.id, incident.evidence_kind, incident.severity, incident.scope)


def _how_sure(outage: _Outage, rail: Rail) -> str:
    if outage.notice:
        return "same_instrument"
    if outage.scope == "bank":
        return "same_bank" if rail.bank is not None else "bank_not_known"
    return "same_method" if outage.scope == "payment_method" else "every_payment"


async def _other_ways(
    session: AsyncSession, recovery_case: RecoveryCase, rail: Rail, *, at: datetime
) -> dict[str, str]:
    """Of each other way we only know whether an outage is known. None known is no good news."""
    own = (recovery_case.payment_method or "").strip().casefold()
    ways = [way for way in WAYS if way != own]
    found = (
        await session.execute(
            select(
                *(
                    func.count().filter(
                        incident_concerns(Rail(rail.shop, None, rail.simulated), method=way)
                    )
                    for way in ways
                )
            )
            .select_from(RevenueIncident)
            .where(
                incident_counts_at(at),
                RevenueIncident.severity.in_(STOPPING),
                RevenueIncident.currency == recovery_case.currency,
            )
        )
    ).one()
    known = {way for way, number in zip(ways, found, strict=True) if number}
    if rail.shop is not None:
        # Here and not above: that file needs the one above.
        from app.services.provider_downtime_store import load_downtime_records

        known |= {
            downtime.method
            for _, downtime in await load_downtime_records(
                session, since=at, until=at, account_id=rail.shop
            )
            if downtime.state_at(at) is DowntimeState.ACTIVE
        }
    return {way: "outage_known" if way in known else "no_outage_known" for way in ways}


async def store_hold(session: AsyncSession, note: HoldNote) -> None:
    """One row for each purchase, outage, rule and place, however often it is refused."""
    recovery_case = await session.get(RecoveryCase, note.recovery_case_id)
    if recovery_case is None or recovery_case.purchase_id is None:
        return
    rail = await load_rail(session, payment_attempt_id=recovery_case.payment_attempt_id)
    rule, result, others = note.answer.rule, note.answer.result, list(note.answer.others)
    outage = (
        await _outage_now(session, recovery_case, at=note.at)
        or await _outage_just_over(session, recovery_case, rail, at=note.at)
        if rule is HoldRule.OUTAGE
        else await _outage_before(session, recovery_case, rail, at=note.at)
    )
    if outage is None:
        LOGGER.warning("The outage behind a hold is not known any more. It was not counted")
        return
    if note.needs_a_yes and result is HoldClass.ONLY_OUTAGE:
        from app.services.recovery_approval_service import unclear_failure_without_a_yes

        if await unclear_failure_without_a_yes(
            session,
            recovery_case_id=recovery_case.id,
            purchase_id=recovery_case.purchase_id,
            at=note.at,
        ):
            result = HoldClass.AND_PERSON
    shop = rail.shop or await session.scalar(
        select(Purchase.account_id).where(Purchase.id == recovery_case.purchase_id)
    )
    if result is not HoldClass.OTHER_REASON:
        # What the place would have asked next. Otherwise the outage gets the blame for a night.
        closed = note.hours is not None and not note.hours.of(shop).is_open(note.at)
        said = await note.later(session) if note.later is not None else None
        against = [*([OUTSIDE_HOURS] if closed else []), *([said] if said is not None else [])]
        if against:
            result, others = HoldClass.OTHER_REASON, [*others, *against]
    alone = result is HoldClass.ONLY_OUTAGE
    row = OutageHold
    new = insert(row).values(
        purchase_id=recovery_case.purchase_id,
        account_id=shop,
        outage_id=outage.outage_id,
        # A made-up payment stays made up, also in a real outage.
        source=EvidenceKind.SIMULATED_EVENTS.value if rail.simulated else outage.source,
        severity=outage.severity,
        match=_how_sure(outage, rail),
        method=recovery_case.payment_method,
        rule=rule.value,
        place=note.place.value,
        first_at=note.at,
        last_at=note.at,
        refusals=1,
        first_class=result.value,
        last_class=result.value,
        only_outage_refusals=int(alone),
        first_only_outage_at=note.at if alone else None,
        last_only_outage_at=note.at if alone else None,
        other_reasons=others,
        other_ways=await _other_ways(session, recovery_case, rail, at=note.at),
    )
    told = new.excluded
    # Two workers can arrive in the other order. Then the older one only adds to the numbers.
    newer = told.last_at >= row.last_at
    await session.execute(
        new.on_conflict_do_update(
            constraint="uq_outage_holds_place",
            set_={
                "refusals": row.refusals + 1,
                "only_outage_refusals": row.only_outage_refusals + told.only_outage_refusals,
                "first_at": func.least(row.first_at, told.first_at),
                "last_at": func.greatest(row.last_at, told.last_at),
                "first_class": case(
                    (told.first_at < row.first_at, told.first_class), else_=row.first_class
                ),
                "last_class": case((newer, told.last_class), else_=row.last_class),
                "severity": case((newer, told.severity), else_=row.severity),
                "other_reasons": case((newer, told.other_reasons), else_=row.other_reasons),
                "other_ways": case((newer, told.other_ways), else_=row.other_ways),
                "first_only_outage_at": func.least(
                    row.first_only_outage_at, told.first_only_outage_at
                ),
                "last_only_outage_at": func.greatest(
                    row.last_only_outage_at, told.last_only_outage_at
                ),
                "left_only_outage_at": case(
                    (and_(newer, literal(alone)), None),
                    (
                        and_(newer, row.first_only_outage_at.is_not(None)),
                        func.coalesce(row.left_only_outage_at, told.last_at),
                    ),
                    else_=row.left_only_outage_at,
                ),
            },
        )
    )


async def count_planning(
    sessions: SessionFactory,
    recovery_case_ids: Collection[UUID],
    *,
    at: datetime,
    approval_threshold_minor: int,
    contact_hours: ContactHoursPolicy | None = None,
) -> None:
    """Ask for each case that was due in this round whether only an outage keeps it from a plan.

    A plan waits for more than the policy knows, such as a permission. So the whole decision of the
    product is asked, with and without the outage. What does not fit into the time is left out, in
    no fixed order, so that no case is always the one that is missing.
    """
    if not get_settings().outage_hold_count_enabled:
        return
    # Here and not above: that file needs the rules for approvals, which leave notes here.
    from app.services.recovery_decision_service import decide_without_outage

    due = list(dict.fromkeys(recovery_case_ids))
    random.shuffle(due)
    done = 0
    try:
        async with asyncio.timeout(SECONDS_FOR_THE_PLANS):
            for recovery_case_id in due:
                async with sessions.begin() as session:
                    await _short_waits(session)
                    answer = await decide_without_outage(
                        session,
                        recovery_case_id=recovery_case_id,
                        as_of=at,
                        approval_threshold_minor=approval_threshold_minor,
                        contact_hours=contact_hours,
                    )
                    if answer is None:
                        await _no_longer_held(session, recovery_case_id, at=at)
                    else:
                        await store_hold(
                            session, HoldNote(HoldPlace.PLAN, recovery_case_id, at, answer)
                        )
                done += 1
    except Exception as error:
        # A slow or locked database would be the same for the next one.
        LOGGER.warning(
            "%s of %s plans were not looked at for outage holds: %s",
            len(due) - done,
            len(due),
            type(error).__name__,
        )


async def _no_longer_held(session: AsyncSession, recovery_case_id: UUID, *, at: datetime) -> None:
    row = OutageHold
    await session.execute(
        update(row)
        .where(
            row.purchase_id
            == select(RecoveryCase.purchase_id)
            .where(RecoveryCase.id == recovery_case_id)
            .scalar_subquery(),
            row.first_only_outage_at.is_not(None),
            row.left_only_outage_at.is_(None),
            row.last_at <= at,
        )
        .values(left_only_outage_at=at)
    )


__all__ = [
    "HoldNote",
    "HoldPlace",
    "count_planning",
    "counting_holds",
    "counts_holds",
    "note_refusal",
    "store_hold",
]
