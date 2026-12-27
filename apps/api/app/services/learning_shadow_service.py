"""Control group, choice and learning, stored beside what the product really does (M9, M5).

Two parts for `services/shadow_parts.py`: `after_decision` draws the group and the choice of a
purchase, `every_hour` reads finished outcomes and works out the beliefs again.

**Nothing here has an effect.** The step of today is carried out whatever is stored here, no
customer is left alone, and every row says `in_force = false`. Rows that are not in force teach
nothing and enter no estimate, so in the shadow every shop stays with the fixed rule. No provider
and no model is asked.
"""

import asyncio
import hashlib
import json
import logging
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import datetime
from time import monotonic
from typing import Any, Final
from uuid import UUID, uuid4

from sqlalchemy import exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models.intelligence import (
    ExperimentAssignment,
    FailureDiagnosis,
    LearningSetting,
    OptionBelief,
    StrategyChoice,
)
from app.db.models.payment import PaymentAttempt, PaymentStateTransition
from app.db.models.recovery import RecoveryAction, RecoveryCase
from app.db.models.recovery_decision import RecoveryDecisionRecord
from app.db.models.webhook import WebhookEvent
from app.domain.experiments.assignment import Assignment, ControlSettings, Group, assign
from app.domain.experiments.estimate import amount_band
from app.domain.experiments.outcomes import Result
from app.domain.recovery import RecoveryActionType
from app.domain.recovery.intervention import Intervention
from app.domain.strategy import value
from app.domain.strategy.beliefs import Belief, Observation, beliefs
from app.domain.strategy.options import (
    NO_CONTACT,
    Hint,
    RecoveryOption,
    Route,
    Timing,
)
from app.domain.strategy.selection import has_enough
from app.domain.strategy.states import Authorization, LearningSettings, LearningState
from app.domain.strategy.strategist import (
    DecidedBy,
    Evidence,
    Packet,
    Ruling,
    Strategist,
    StrategistMode,
    adjudicate,
    eligible,
)
from app.domain.strategy.table import learn
from app.services.assigned_purchases import (
    PurchaseGroup,
    draws_by_root,
    load_assigned,
    purchase_groups,
)
from app.services.contact_permission_service import belongs_to_payment_lab
from app.services.payment_truth_reconciliation import CONTROLLED_SYNTHETIC_EVIDENCE_SOURCES
from app.services.purchase_outcome_reader import read_outcomes
from app.services.recovery_strategy_service import (
    StrategyDecision,
    StrategyRequest,
    StrategySettings,
    decide_strategy,
    observed,
)

LOGGER = logging.getLogger("reclaimrail.learning")
UNCLEAR: Final = "unclear"
# A part in the shadow has five seconds for everything.
STATEMENT_LIMIT: Final = "500ms"
STRATEGIST_SECONDS: Final = 1.0
REFRESH_SECONDS: Final = 1.0
REFRESHED_AT_ONCE: Final = 500
# After one of these the customer was already treated. A draw would come too late.
_STARTED: Final = (
    RecoveryActionType.CREATE_PAYMENT_LINK.value,
    RecoveryActionType.RESUME_ORIGINAL_ORDER.value,
    RecoveryActionType.SEND_RECOVERY_MESSAGE.value,
    RecoveryActionType.OFFER_ALTERNATE_METHOD.value,
)


@dataclass(frozen=True, slots=True)
class Taught:
    """What finished purchases of one shop say. Only choices that were in force count."""

    observations: tuple[Observation, ...] = ()
    # Contacted purchases with a known result.
    finished: int = 0


@dataclass(frozen=True, slots=True)
class ShopSettings:
    control: ControlSettings
    learning: LearningSettings


async def shop_settings(session: AsyncSession, account_id: str, *, at: datetime) -> ShopSettings:
    """What held at that time, so that a repeat draws the same. No row: everything is off."""
    row = await session.scalar(
        select(LearningSetting)
        .where(LearningSetting.account_id == account_id, LearningSetting.changed_at <= at)
        .order_by(LearningSetting.version.desc())
        .limit(1)
    )
    if row is None:
        return ShopSettings(ControlSettings(account_id), LearningSettings(account_id))
    given = None
    if row.allowed_state and row.allowed_by and row.allowed_at:
        given = Authorization(
            account_id, LearningState(row.allowed_state), row.allowed_by, row.allowed_at
        )
    return ShopSettings(
        ControlSettings(account_id, row.control_ppm, row.generation),
        LearningSettings(account_id, LearningState(row.state), given, row.floor_ppm),
    )


async def load_taught(session: AsyncSession, account_id: str) -> Taught:
    """Worked out again from all rows each time, so a refund takes a success back."""
    usable = {
        UUID(stored.item.assignment.purchase_id): stored.item.outcome
        for stored in await load_assigned(session, account_id, only_in_force=True)
        if not stored.joined_unresolved
        and stored.item.assignment.group is Group.CONTACTED
        and stored.item.outcome is not None
    }
    if not usable:
        return Taught()
    observations = []
    for row in await session.scalars(
        select(StrategyChoice).where(
            StrategyChoice.account_id == account_id, StrategyChoice.in_force.is_(True)
        )
    ):
        outcome = usable.get(row.purchase_id)
        if outcome is not None and row.drawn is not None:
            observations.append(
                observed(
                    probabilities_ppm=row.options,
                    drawn=row.drawn,
                    half=DecidedBy(row.half) if row.half else None,
                    cause=row.cause,
                    amount_minor=row.amount_minor,
                    outcome=outcome,
                )
            )
    return Taught(
        tuple(observations),
        sum(outcome.result is not Result.UNKNOWN for outcome in usable.values()),
    )


# --- What a decision tells. ----------------------------------------------------------------------


async def _is_real_and_untouched(
    session: AsyncSession, group: PurchaseGroup, *, before: datetime
) -> bool:
    """No invented payment, no run of the Payment Lab, and no recovery that has begun already."""
    attempts = (
        await session.scalars(
            select(PaymentAttempt).where(PaymentAttempt.purchase_id.in_(group.ids))
        )
    ).all()
    for attempt in attempts:
        if await belongs_to_payment_lab(session, attempt):
            return False
    for payload in await session.scalars(
        select(WebhookEvent.payload)
        .join(PaymentStateTransition, PaymentStateTransition.webhook_event_id == WebhookEvent.id)
        .where(PaymentStateTransition.payment_attempt_id.in_([item.id for item in attempts]))
    ):
        source = payload.get("reclaimrail_evidence_source")
        if str(source).strip().casefold() in CONTROLLED_SYNTHETIC_EVIDENCE_SOURCES:
            return False
    begun = await session.scalar(
        select(
            exists().where(
                RecoveryAction.recovery_case_id == RecoveryCase.id,
                RecoveryCase.purchase_id.in_(group.ids),
                RecoveryAction.action_type.in_(_STARTED),
                or_(
                    RecoveryAction.completed_at < before,
                    RecoveryAction.delivery_started_at < before,
                ),
            )
        )
    )
    return not begun


@dataclass(frozen=True, slots=True)
class KnownCause:
    word: str = UNCLEAR
    certain: bool = False
    evidence: tuple[Evidence, ...] = ()


async def _cause(session: AsyncSession, group: PurchaseGroup, *, at: datetime) -> KnownCause:
    """The newest stored diagnosis of what was known at the decision. Without one: unclear."""
    row = await session.scalar(
        select(FailureDiagnosis)
        .where(FailureDiagnosis.purchase_id.in_(group.ids), FailureDiagnosis.as_of <= at)
        .order_by(FailureDiagnosis.as_of.desc(), FailureDiagnosis.diagnosed_at.desc())
        .limit(1)
    )
    if row is None:
        return KnownCause()
    certain = row.answer == "known_cause"
    word = row.causes[0] if certain else row.favoured_cause or UNCLEAR
    return KnownCause(word, certain, (Evidence(f"diagnosis:{row.id}", "cause", word),))


async def _fixed_step(session: AsyncSession, decision: RecoveryDecisionRecord) -> RecoveryOption:
    """The way that today's rules chose. Before a plan exists that is the link, which is the word
    of the decision itself. A plan that was refused is none."""
    newest = await session.scalar(
        select(RecoveryAction.action_type)
        .where(
            RecoveryAction.recovery_case_id == decision.recovery_case_id,
            RecoveryAction.action_type.in_(_STARTED[:2]),
            RecoveryAction.policy_outcome == "allow",
        )
        .order_by(RecoveryAction.created_at.desc(), RecoveryAction.id)
        .limit(1)
    )
    original = newest == RecoveryActionType.RESUME_ORIGINAL_ORDER.value
    return RecoveryOption(Route.ORIGINAL_ORDER if original else Route.PAYMENT_LINK)


def allowed_options(fixed: RecoveryOption) -> frozenset[RecoveryOption]:
    """What the policy's yes to today's step covers.

    Another hint asks for nothing new, a later time is judged again when it comes, and nobody has
    to be contacted. The other way to pay is not here: the policy was not asked about it. Neither
    is waiting for an event, because no event is known here.
    """
    return frozenset(
        {
            NO_CONTACT,
            RecoveryOption(fixed.route, timing=Timing.NEXT_WINDOW),
            *(RecoveryOption(fixed.route, hint=hint) for hint in Hint),
        }
    )


def _claims(decision: RecoveryDecisionRecord) -> tuple[Evidence, ...]:
    """Kinds of statements that our own rules found, never the customer's words."""
    return tuple(
        Evidence(str(item["evidence_id"]), "customer_claim", str(item["claim"]))
        for item in decision.customer_claims
    )


# --- The two parts. ------------------------------------------------------------------------------


async def after_decision(session: AsyncSession, decision_id: UUID, now: datetime) -> None:
    """Draw once for a purchase that qualifies: the rules of today suggest a way to pay.

    `now` is the time of the decision. A repeat, also after a crash, gives the same rows.
    """
    await record_choice(session, decision_id, now)


async def record_choice(
    session: AsyncSession,
    decision_id: UUID,
    now: datetime,
    *,
    strategist: Strategist | None = None,
) -> None:
    """`strategist` plays saved answers. The product passes none: there is no setting for one."""
    key = get_settings().learning_draw_key
    decision = await session.get(RecoveryDecisionRecord, decision_id)
    if (
        key is None
        or decision is None
        or decision.purchase_id is None
        or decision.intervention != Intervention.SUGGEST_LINK.value
    ):
        return
    group = (await purchase_groups(session, [decision.purchase_id]))[decision.purchase_id]
    purchase = group.root
    if purchase.account_id is None or purchase.amount_minor <= 0:
        return
    if (await draws_by_root(session, [group]))[purchase.id]:
        # Drawn already, for this order or for one that was joined to it. Never a second time.
        return
    if not await _is_real_and_untouched(session, group, before=now):
        return
    settings = await shop_settings(session, purchase.account_id, at=now)
    secret = key.get_secret_value()
    drawn = assign(settings.control, purchase_id=str(purchase.id), secret=secret, now=now)
    # Everything is read and worked out before the first row is written: a stored draw holds the
    # purchase, and a payment that arrives would have to wait for it.
    prepared = None
    try:
        async with _limited(session):
            prepared = await _prepare_choice(
                session,
                decision,
                group,
                drawn,
                settings.learning,
                secret=secret,
                now=now,
                strategist=strategist,
            )
    except Exception:
        LOGGER.exception("No choice for purchase %s. It is drawn all the same", purchase.id)
    stored = await session.scalar(
        insert(ExperimentAssignment)
        .values(
            id=uuid4(),
            purchase_id=purchase.id,
            account_id=drawn.shop_id,
            generation=drawn.generation,
            arm=drawn.group.value,
            control_ppm=drawn.control_ppm,
            draw=drawn.draw,
            price_minor=purchase.amount_minor,
            currency=purchase.currency,
            in_force=False,
            assigned_at=now,
        )
        .on_conflict_do_nothing(constraint="uq_experiment_assignments_purchase")
        .returning(ExperimentAssignment.id)
    )
    if stored is None or prepared is None:
        # Another worker was first, with the same draw. It stores the choice as well.
        return
    try:
        async with _limited(session):
            await _store_choice(session, prepared, drawn, purchase.amount_minor, now)
    except Exception:
        LOGGER.exception("The choice for purchase %s was not stored", purchase.id)


@asynccontextmanager
async def _limited(session: AsyncSession) -> AsyncIterator[None]:
    """What fails or takes too long in here is taken back alone.

    Only a contacted purchase has a table to work out. If its draw were lost with it, the groups
    would no longer be comparable. The database ends a slow question itself: an end from outside
    would break the connection and take the draw too.
    """
    limit = func.set_config
    async with session.begin_nested():
        before = await session.scalar(select(func.current_setting("statement_timeout")))
        await session.execute(select(limit("statement_timeout", STATEMENT_LIMIT, True)))
        yield
        await session.flush()
        await session.execute(select(limit("statement_timeout", before, True)))


async def _prepare_choice(
    session: AsyncSession,
    decision: RecoveryDecisionRecord,
    group: PurchaseGroup,
    assignment: Assignment,
    learning: LearningSettings,
    *,
    secret: str,
    now: datetime,
    strategist: Strategist | None,
) -> tuple[dict[str, Any], Mapping[str, Belief]]:
    """The row of the choice, and the table of beliefs it rests on."""
    purchase = group.root
    cause = await _cause(session, group, at=now)
    fixed = await _fixed_step(session, decision)
    claims = _claims(decision)
    request = StrategyRequest(
        assignment=assignment,
        amount_minor=purchase.amount_minor,
        cause=cause.word,
        cause_is_certain=cause.certain,
        fixed=fixed,
        allowed=allowed_options(fixed),
        evidence=(*cause.evidence, *claims),
        statement=bool(claims),
    )
    settings = StrategySettings(
        learning=learning,
        strategist=StrategistMode.OFF if strategist is None else StrategistMode.RECORDED,
        strategist_seconds=STRATEGIST_SECONDS,
    )
    taught = await load_taught(session, assignment.shop_id)
    chosen = await decide_strategy(
        request,
        settings,
        observations=taught.observations,
        finished_outcomes=taught.finished,
        secret=secret,
        now=now,
        strategist=strategist,
    )
    if chosen.choice is not None and chosen.effective.state is not LearningState.LEARNED:
        chosen = await _beside_the_rule(chosen, request, settings, taught, strategist)
    record = chosen.as_record()
    return {
        "id": uuid4(),
        "purchase_id": purchase.id,
        "recovery_decision_id": decision.id,
        "account_id": assignment.shop_id,
        "version": record["version"],
        "arm": record["group"],
        "state": record["state"],
        "why_fixed": record["why_fixed"],
        "cause": cause.word,
        "amount_minor": purchase.amount_minor,
        "options": record["options"],
        "fixed_option": fixed.key if chosen.choice else None,
        "drawn": record["drawn"],
        "drawn_ppm": record["drawn_ppm"],
        "draw": record["draw"],
        "beliefs": _table(chosen.beliefs, purchase.amount_minor, settings.costs, chosen),
        "wins": record["wins"],
        "basis": record["basis"],
        "value_status": record["value_status"],
        "eligible": record["eligible"],
        "half": record["half"],
        "ruling": record["ruling"],
        "strategist_option": record["strategist_option"],
        "failed": record["failed"],
        "in_force": False,
        "chosen_at": now,
    }, chosen.beliefs


async def _store_choice(
    session: AsyncSession,
    prepared: tuple[dict[str, Any], Mapping[str, Belief]],
    assignment: Assignment,
    amount_minor: int,
    now: datetime,
) -> None:
    values, found = prepared
    await session.execute(
        insert(StrategyChoice)
        .values(**values)
        .on_conflict_do_nothing(constraint="uq_strategy_choices_purchase")
    )
    if found:
        await _store_beliefs(
            session, assignment.shop_id, values["cause"], amount_band(amount_minor), found, now
        )


async def _beside_the_rule(
    chosen: StrategyDecision,
    request: StrategyRequest,
    settings: StrategySettings,
    taught: Taught,
    strategist: Strategist | None,
) -> StrategyDecision:
    """What table and strategist would have said while they decide nothing.

    The stored probabilities and the drawn option stay those of the rule. No coin is thrown,
    because nothing was given to the strategist to decide.
    """
    assert chosen.choice is not None
    options = chosen.choice.options
    try:
        table = learn(
            taught.observations,
            options,
            cause=request.cause,
            amount_minor=request.amount_minor,
            costs=settings.costs,
            floor_ppm=settings.learning.floor_ppm,
        )
    except Exception as error:  # noqa: BLE001 - a comparison that fails changes nothing
        LOGGER.exception("The value table could not be worked out")
        return replace(chosen, failed=type(error).__name__)
    said = replace(chosen, beliefs=table.beliefs, wins=table.wins)
    if strategist is None:
        return said
    why = eligible(
        table.wins,
        statement=request.statement,
        cause_is_certain=request.cause_is_certain,
        large_amount=False,
    )
    if why is None:
        return said
    packet = Packet(
        cause=request.cause,
        amount_band=amount_band(request.amount_minor),
        options=tuple(option.key for option in options),
        evidence=request.evidence,
    )
    try:
        async with asyncio.timeout(settings.strategist_seconds):
            text = await strategist.propose(packet)
    except Exception as error:  # noqa: BLE001 - no answer is an answer that is stored
        LOGGER.warning("strategist gave no answer: %s", type(error).__name__)
        return replace(said, eligible=why, ruling=Ruling.NO_ANSWER)
    ruled = adjudicate(
        text,
        packet,
        by_table_ppm=table.probabilities_ppm,
        enough=has_enough(options, table.beliefs),
        floor_ppm=settings.learning.floor_ppm,
    )
    return replace(
        said,
        eligible=why,
        ruling=ruled.ruling,
        strategist_option=ruled.answer.option if ruled.answer else None,
    )


# --- What is believed. ---------------------------------------------------------------------------


def _belief(item: Belief) -> dict[str, float | int]:
    return {
        "alpha": item.alpha,
        "beta": item.beta,
        "outcomes": item.outcomes,
        "outcomes_in_group": item.outcomes_in_group,
        "unknown": item.unknown,
    }


def _table(
    found: Mapping[str, Belief], amount_minor: int, costs: value.Costs, chosen: StrategyDecision
) -> dict[str, dict[str, float | int]]:
    """With the expected value of each option, NOT CALIBRATED: no real customer confirmed it."""
    options = {option.key: option for option in chosen.choice.options} if chosen.choice else {}
    return {
        key: {
            **_belief(item),
            "value_minor": round(value.value_minor(item.mean, options[key], amount_minor, costs)),
        }
        for key, item in found.items()
    }


def _as_stored(found: Mapping[str, Belief]) -> tuple[dict[str, Any], str]:
    table = {key: _belief(item) for key, item in found.items()}
    return table, hashlib.sha256(json.dumps(table, sort_keys=True).encode()).hexdigest()


async def _store_beliefs(
    session: AsyncSession,
    account_id: str,
    cause: str,
    band: str,
    found: Mapping[str, Belief],
    now: datetime,
) -> None:
    table, basis = _as_stored(found)
    fresh: dict[str, Any] = {"beliefs": table, "basis": basis, "computed_at": now}
    await session.execute(
        insert(OptionBelief)
        .values(id=uuid4(), account_id=account_id, cause=cause, band=band, **fresh)
        .on_conflict_do_update(
            constraint="uq_option_beliefs_group",
            set_=fresh,
            # An hour that comes late does not bring an older table back.
            where=OptionBelief.computed_at <= now,
        )
    )


async def refresh_beliefs(session: AsyncSession, *, now: datetime) -> None:
    """Work out again the tables that were not looked at for the longest time.

    A choice never reads them: it works out its own from all rows. They are for people.
    """
    until = monotonic() + REFRESH_SECONDS
    rows = (
        await session.scalars(
            select(OptionBelief)
            .where(OptionBelief.computed_at < now)
            .order_by(OptionBelief.computed_at, OptionBelief.id)
            .limit(REFRESHED_AT_ONCE)
        )
    ).all()
    taught: dict[str, Taught] = {}
    same: list[UUID] = []
    for row in rows:
        if monotonic() > until:
            break
        if row.account_id not in taught:
            taught[row.account_id] = await load_taught(session, row.account_id)
        found = beliefs(
            taught[row.account_id].observations,
            options=tuple(row.beliefs),
            cause=row.cause,
            band=row.band,
        )
        if _as_stored(found)[1] == row.basis:
            same.append(row.id)
        else:
            await _store_beliefs(session, row.account_id, row.cause, row.band, found, now)
    if same:
        await session.execute(
            update(OptionBelief)
            .where(OptionBelief.id.in_(same), OptionBelief.computed_at < now)
            .values(computed_at=now)
            .execution_options(synchronize_session=False)
        )


async def every_hour(session: AsyncSession, hour_id: UUID, now: datetime) -> None:
    """Read what is due. If the tables of beliefs fail, the outcomes stay."""
    stored = await read_outcomes(session, now=now)
    if stored:
        LOGGER.info("Outcomes of assigned purchases stored: %d", stored)
    try:
        async with _limited(session):
            await refresh_beliefs(session, now=now)
    except Exception:
        LOGGER.exception("The tables of beliefs stay as they were")
