"""Control group, choice and learning, stored beside what the product really does (M9, M5).

`choose_before_the_plan` draws the group and the choice of a purchase before anything is planned
for it (`services/decision_intelligence.py`). Two parts for `services/shadow_parts.py`:
`after_decision` makes up a draw that is missing, `learning_every_hour` reads finished outcomes and
works out the beliefs again.

**Nothing here has an effect.** The step of today is carried out whatever is stored here, no
customer is left alone, and every row says `in_force = false`. Rows that are not in force teach
nothing and enter no estimate, so in the shadow every shop stays with the fixed rule. No provider
and no model is asked.
"""

import asyncio
import hashlib
import json
import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from functools import lru_cache
from time import monotonic
from typing import Any, Final
from uuid import UUID, uuid4

from sqlalchemy import exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models.customer_message import CustomerMessage
from app.db.models.intelligence import (
    ExperimentAssignment,
    FailureDiagnosis,
    LearningSetting,
    OptionBelief,
    ShadowJob,
    StrategyChoice,
)
from app.db.models.payment import PaymentAttempt, PaymentStateTransition
from app.db.models.recovery import RecoveryAction, RecoveryCase
from app.db.models.recovery_decision import RecoveryDecisionRecord
from app.db.models.webhook import WebhookEvent
from app.domain.customer_messages.named_words import named_words
from app.domain.experiments.assignment import Assignment, ControlSettings, Group, assign
from app.domain.experiments.estimate import amount_band
from app.domain.experiments.outcomes import Result
from app.domain.recovery import RecoveryActionType
from app.domain.recovery.intervention import Intervention
from app.domain.strategy import value
from app.domain.strategy.beliefs import Belief, Observation, beliefs
from app.domain.strategy.selection import has_enough
from app.domain.strategy.states import Authorization, LearningSettings, LearningState
from app.domain.strategy.strategist import (
    NAMED_METHOD,
    NAMED_TIME,
    DecidedBy,
    Evidence,
    Packet,
    Ruling,
    Strategist,
    StrategistMode,
    Why,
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
from app.services.original_order_service import original_order_rules
from app.services.payment_intelligence import is_about_the_facts
from app.services.payment_truth_reconciliation import CONTROLLED_SYNTHETIC_EVIDENCE_SOURCES
from app.services.purchase_outcome_reader import read_outcomes, turn
from app.services.recovery_options import PermittedOptions, case_still_allows, options_of_case
from app.services.recovery_strategy_service import (
    StrategyDecision,
    StrategyRequest,
    StrategySettings,
    decide_strategy,
    observed,
)

LOGGER = logging.getLogger("reclaimrail.learning")
UNCLEAR: Final = "unclear"
# The product was faster than this part. Its step is done, so there is nothing left to choose.
DONE_ALREADY: Final = frozenset({"duplicate_payment_link", "pay_address_live"})
# A part in the shadow has five seconds for everything.
STRATEGIST_SECONDS: Final = 1.0
REFRESH_SECONDS: Final = 1.0
REFRESHED_AT_ONCE: Final = 500
MISSED_AFTER: Final = timedelta(hours=2)
MISSED_UNTIL: Final = timedelta(days=2)
MISSED_AT_ONCE: Final = 50
# Of one purchase, for the words that a strategist may see.
MESSAGES_READ: Final = 20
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
    # 0: the shop has no row.
    version: int = 0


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
        row.version,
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
                    probabilities_ppm=dict(row.options),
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


def cause_of(
    diagnosis_id: UUID, answer: str, causes: Sequence[str], favoured: str | None
) -> KnownCause:
    certain = answer == "known_cause"
    word = causes[0] if certain else favoured or UNCLEAR
    return KnownCause(word, certain, (Evidence(f"diagnosis:{diagnosis_id}", "cause", word),))


async def _cause(session: AsyncSession, group: PurchaseGroup, *, at: datetime) -> KnownCause:
    """The newest diagnosis from before the decision, if it is about the very facts of that moment.
    A payment, a joined order, an answer or a notice since then makes the cause unclear."""
    row = await session.scalar(
        select(FailureDiagnosis)
        .where(FailureDiagnosis.purchase_id.in_(group.ids), FailureDiagnosis.as_of <= at)
        .order_by(FailureDiagnosis.as_of.desc(), FailureDiagnosis.diagnosed_at.desc())
        .limit(1)
    )
    if row is None or not await is_about_the_facts(session, row, as_of=at):
        return KnownCause()
    return cause_of(row.id, row.answer, row.causes, row.favoured_cause)


def _claims(claims: Iterable[tuple[str, str]]) -> tuple[Evidence, ...]:
    """Kinds of statements that our own rules found, never the customer's words."""
    return tuple(Evidence(evidence_id, "customer_claim", kind) for evidence_id, kind in claims)


async def _named(
    session: AsyncSession, group: PurchaseGroup, *, account_id: str, at: datetime
) -> tuple[Evidence, ...]:
    """The way and the time to pay that the customer named since the newest try, as closed words.
    The newest message that names one of the two counts for it. No text leaves this function."""
    newest_try = (
        select(func.max(PaymentAttempt.payment_created_at))
        .where(PaymentAttempt.purchase_id.in_(group.ids), PaymentAttempt.payment_created_at <= at)
        .scalar_subquery()
    )
    messages = await session.scalars(
        select(CustomerMessage)
        .where(
            CustomerMessage.purchase_id.in_(group.ids),
            CustomerMessage.account_id == account_id,
            CustomerMessage.text.is_not(None),
            CustomerMessage.contact_stopped.is_(False),
            CustomerMessage.received_at <= at,
            CustomerMessage.sent_at > newest_try,
        )
        .order_by(CustomerMessage.sent_at.desc(), CustomerMessage.id)
        .limit(MESSAGES_READ)
    )
    timezone = get_settings().contact_hours.of(account_id).timezone
    found: dict[str, Evidence] = {}
    for message in messages:
        said = named_words(message.text or "", sent_at=message.sent_at, timezone=timezone)
        for kind, word in ((NAMED_METHOD, said.method), (NAMED_TIME, said.time)):
            if word is not None:
                found.setdefault(kind, Evidence(f"message:{message.id}", kind, word.value))
    return tuple(found.values())


# --- The two parts. ------------------------------------------------------------------------------


async def after_decision(session: AsyncSession, decision_id: UUID, now: datetime) -> None:
    """Draw once for a purchase that qualifies: the rules of today suggest a way to pay.

    `now` is the time of the decision. A repeat, also after a crash, gives the same rows.
    """
    await record_choice(session, decision_id, now)


@lru_cache
def _say_once_that_there_is_no_key() -> None:
    LOGGER.warning("RECLAIMRAIL_LEARNING_DRAW_KEY is not set. No purchase is drawn")


@dataclass(frozen=True, slots=True)
class ToChoose:
    """The moment for which a step is chosen: a decision that exists, or a plan that comes next."""

    recovery_case_id: UUID
    purchase_id: UUID
    # When the draw counts. A repeat gives the same rows.
    now: datetime
    decision_id: UUID | None = None
    plan_id: UUID | None = None
    # What was found right before a plan. None: read what is stored.
    cause: KnownCause | None = None
    outages: tuple[Evidence, ...] = ()
    claims: tuple[tuple[str, str], ...] = ()
    permitted: PermittedOptions | None = None


@dataclass(frozen=True, slots=True)
class OpenQuestion:
    """What a strategist may be asked, and what its answer is judged by."""

    packet: Packet
    why: Why
    by_table_ppm: tuple[int, ...]
    enough: tuple[bool, ...]
    floor_ppm: int


@dataclass(frozen=True, slots=True)
class Opinion:
    """What came back from a strategist that was asked. None: nothing usable."""

    text: str | None
    # Provider, model and instructions.
    version: str


@dataclass(frozen=True, slots=True)
class WaitingChoice:
    """The finished choice of the rules. The purchase is drawn, and only this row is missing."""

    question: OpenQuestion
    _prepared: "tuple[dict[str, Any], Mapping[str, Belief]]"
    _assignment: Assignment
    _now: datetime


async def choose_before_the_plan(
    session: AsyncSession, about: ToChoose, *, waiting: list[WaitingChoice] | None = None
) -> bool:
    """True: it was drawn now. Only for a purchase to which today's rules would send a way to pay.

    Whoever is drawn here stays drawn, also if the plan fails or a payment arrives in between. Both
    groups are treated alike in this.

    With `waiting`, a choice that a strategist may be asked about is put there instead of being
    stored, because a stored one never changes. Whoever passes it must call `store_waiting`.
    """
    if (
        about.permitted is None
        or about.permitted.product_would != Intervention.SUGGEST_LINK.value
        or not learning_is_ready()
    ):
        return False
    return await _draw_and_choose(session, about, waiting=waiting)


async def store_waiting(
    session: AsyncSession, choice: WaitingChoice, opinion: Opinion | None
) -> None:
    """The choice of the rules, as it was. An opinion adds what was said and what became of it."""
    values, found = choice._prepared
    if opinion is not None:
        asked = choice.question
        ruled = adjudicate(
            opinion.text,
            asked.packet,
            by_table_ppm=asked.by_table_ppm,
            enough=asked.enough,
            floor_ppm=asked.floor_ppm,
        )
        option = ruled.answer.option if ruled.answer else None
        values = values | {
            "eligible": asked.why.value,
            "ruling": ruled.ruling.value,
            # Never free text of a model: only a step that it was shown.
            "strategist_option": option if option in asked.packet.options else None,
            "settings_used": values["settings_used"] | {"strategist": opinion.version},
        }
    await _store_choice(session, (values, found), choice._assignment, choice._now)


def learning_is_ready() -> bool:
    if get_settings().learning_draw_key is None:
        _say_once_that_there_is_no_key()
        return False
    return True


async def record_choice(
    session: AsyncSession,
    decision_id: UUID,
    now: datetime,
    *,
    strategist: Strategist | None = None,
    choose: bool = True,
) -> bool:
    """True: it was drawn now. `strategist` plays saved answers; the product passes none, and
    there is no setting for one. Usually the draw stands already since before the plan."""
    decision = await session.get(RecoveryDecisionRecord, decision_id)
    if (
        not learning_is_ready()
        or decision is None
        or decision.purchase_id is None
        or decision.intervention != Intervention.SUGGEST_LINK.value
    ):
        return False
    about = ToChoose(
        recovery_case_id=decision.recovery_case_id,
        purchase_id=decision.purchase_id,
        now=now,
        decision_id=decision.id,
        claims=tuple(
            (str(item["evidence_id"]), str(item["claim"])) for item in decision.customer_claims
        ),
    )
    return await _draw_and_choose(session, about, strategist=strategist, choose=choose)


async def _draw_and_choose(
    session: AsyncSession,
    about: ToChoose,
    *,
    strategist: Strategist | None = None,
    choose: bool = True,
    waiting: list[WaitingChoice] | None = None,
) -> bool:
    key, now = get_settings().learning_draw_key, about.now
    assert key is not None
    group = (await purchase_groups(session, [about.purchase_id])).get(about.purchase_id)
    if group is None:
        return False
    purchase = group.root
    if purchase.account_id is None or purchase.amount_minor <= 0:
        return False
    if (await draws_by_root(session, [group]))[purchase.id]:
        # Drawn already, for this order or for one that was joined to it. Never a second time.
        return False
    if not await _is_real_and_untouched(session, group, before=now):
        return False
    settings = await shop_settings(session, purchase.account_id, at=now)
    secret = key.get_secret_value()
    drawn = assign(settings.control, purchase_id=str(purchase.id), secret=secret, now=now)
    # Everything is read and worked out before the first row is written, so that nothing is held.
    # The draw does not ask what is allowed by now: that may have changed since the decision.
    prepared = None
    questions: list[OpenQuestion] | None = None if waiting is None else []
    try:
        async with session.begin_nested():
            if choose:
                prepared = await _prepare_choice(
                    session,
                    about,
                    group,
                    drawn,
                    settings.learning,
                    settings.version,
                    secret=secret,
                    strategist=strategist,
                    questions=questions,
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
    if stored is None:
        # Another worker was first, with the same draw. It stores the choice as well.
        return False
    if prepared is None:
        return True
    if waiting is not None and questions:
        waiting.append(WaitingChoice(questions[0], prepared, drawn, now))
        return True
    try:
        async with session.begin_nested():
            await _store_choice(session, prepared, drawn, now)
    except Exception:
        LOGGER.exception("The choice for purchase %s was not stored", purchase.id)
    return True


async def _prepare_choice(
    session: AsyncSession,
    about: ToChoose,
    group: PurchaseGroup,
    assignment: Assignment,
    learning: LearningSettings,
    settings_version: int,
    *,
    secret: str,
    strategist: Strategist | None,
    questions: list[OpenQuestion] | None = None,
) -> tuple[dict[str, Any], Mapping[str, Belief]] | None:
    """The row of the choice, and the table of beliefs it rests on. None: nothing to choose."""
    purchase, now = group.root, about.now
    if any(item.joined_into_id and item.joined_at is None for item in group.members):
        # Whether these orders are one purchase is still open.
        return None
    rules = original_order_rules(get_settings())

    permitted = about.permitted or await options_of_case(
        session,
        recovery_case_id=about.recovery_case_id,
        purchase_id=about.purchase_id,
        now=now,
        original_order=rules,
    )
    if permitted is None or DONE_ALREADY & set(permitted.guardrails):
        return None
    cause = about.cause or await _cause(session, group, at=now)
    fixed = permitted.fixed
    claims = _claims(about.claims)
    if strategist is not None or questions is not None:
        # Only a strategist has a use for it, so without one nothing more is read or stored.
        try:
            async with session.begin_nested():
                claims += await _named(session, group, account_id=assignment.shop_id, at=now)
        except Exception as error:  # noqa: BLE001 - the choice of the rules needs none of it
            LOGGER.warning("No named way or time was read: %s", type(error).__name__)
    request = StrategyRequest(
        assignment=assignment,
        amount_minor=permitted.amount_minor,
        cause=cause.word,
        cause_is_certain=cause.certain,
        fixed=fixed,
        allowed=permitted.allowed,
        evidence=(*cause.evidence, *about.outages, *claims),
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
        chosen = await _beside_the_rule(chosen, request, settings, taught, strategist, questions)
    record, choice = chosen.as_record(), chosen.choice
    still = None
    if choice is not None:
        still = await case_still_allows(
            session,
            choice.drawn,
            recovery_case_id=about.recovery_case_id,
            purchase_id=about.purchase_id,
            now=now,
            original_order=rules,
        )
    return {
        "id": uuid4(),
        "purchase_id": purchase.id,
        "recovery_decision_id": about.decision_id,
        "agent_run_id": about.plan_id,
        "account_id": assignment.shop_id,
        "version": record["version"],
        "arm": record["group"],
        "state": record["state"],
        "why_fixed": record["why_fixed"],
        "cause": cause.word,
        "amount_minor": permitted.amount_minor,
        # In the order of the draw. An object would lose it.
        "options": [list(item) for item in choice.by_key().items()] if choice else [],
        "settings_used": {
            "version": settings_version,
            "floor_ppm": learning.floor_ppm,
            "costs": asdict(settings.costs),
        },
        "fixed_option": fixed.key if choice else None,
        "drawn": record["drawn"],
        "drawn_ppm": record["drawn_ppm"],
        "draw": record["draw"],
        "beliefs": _table(chosen.beliefs, permitted.amount_minor, settings.costs, chosen),
        "wins": record["wins"],
        "basis": record["basis"],
        "value_status": record["value_status"],
        "eligible": record["eligible"],
        "half": record["half"],
        "ruling": record["ruling"],
        "strategist_option": record["strategist_option"],
        "failed": record["failed"],
        "policy_answer": None if still is None else "allow" if still else "refused",
        "in_force": False,
        "chosen_at": now,
    }, chosen.beliefs


async def _store_choice(
    session: AsyncSession,
    prepared: tuple[dict[str, Any], Mapping[str, Belief]],
    assignment: Assignment,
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
            session,
            assignment.shop_id,
            values["cause"],
            amount_band(values["amount_minor"]),
            found,
            now,
        )


async def _beside_the_rule(
    chosen: StrategyDecision,
    request: StrategyRequest,
    settings: StrategySettings,
    taught: Taught,
    strategist: Strategist | None,
    questions: list[OpenQuestion] | None,
) -> StrategyDecision:
    """What table and strategist would have said while they decide nothing.

    The stored probabilities and the drawn option stay those of the rule. No coin is thrown,
    because nothing was given to the strategist to decide. With `questions` nobody is asked here:
    the question is put there, and the choice stays that of the rules.
    """
    assert chosen.choice is not None
    options = chosen.choice.options
    try:
        table = await asyncio.to_thread(
            learn,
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
    if strategist is None and questions is None:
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
    enough = tuple(has_enough(options, table.beliefs))
    if questions is not None:
        floor = settings.learning.floor_ppm
        questions.append(OpenQuestion(packet, why, table.probabilities_ppm, enough, floor))
        return said
    assert strategist is not None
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
        enough=enough,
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
        found = await asyncio.to_thread(
            beliefs,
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


async def draw_missed(session: AsyncSession, *, now: datetime) -> int:
    """Draw for decisions whose own job was lost or gave up.

    Only a contacted purchase has a choice that can fail or take too long, and its draw goes with
    it. Without this the control group would keep more of its purchases. The draw is the same as
    it would have been then. The choice is not made up afterwards; the report counts it as missing.
    """
    decision, job = RecoveryDecisionRecord, ShadowJob
    missed = (
        await session.scalars(
            select(decision.id).where(
                decision.intervention == Intervention.SUGGEST_LINK.value,
                decision.purchase_id.is_not(None),
                # The tries of a job end after about an hour and a half.
                decision.decided_at < now - MISSED_AFTER,
                decision.decided_at > now - MISSED_UNTIL,
                ~exists().where(
                    job.part == "after_decision",
                    job.subject_id == decision.id,
                    job.done_at.is_not(None),
                ),
                ~exists().where(ExperimentAssignment.purchase_id == decision.purchase_id),
            )
        )
    ).all()
    drawn = 0
    for decision_id in turn(sorted(missed), now, MISSED_AT_ONCE):
        row = await session.get_one(decision, decision_id)
        drawn += await record_choice(session, decision_id, row.decided_at, choose=False)
    return drawn


async def learning_every_hour(session: AsyncSession, hour_id: UUID, now: datetime) -> None:
    """Read what is due. If something else here fails, the outcomes stay."""
    stored = await read_outcomes(session, now=now)
    if stored:
        LOGGER.info("Outcomes of assigned purchases stored: %d", stored)
    for work in (draw_missed, refresh_beliefs):
        try:
            async with session.begin_nested():
                await work(session, now=now)
        except Exception:
            LOGGER.exception("%s failed. The outcomes stay", work.__name__)
