"""One choice of a recovery step for one purchase, in the order of `MEASUREMENT-PLAN.md`.

The caller has found that the purchase qualifies, and passes what the policy allows. The answer
is a proposal with its probability. The caller stores it, asks the policy again and acts. Nothing
here reads or writes the database, contacts a customer or calls a provider or a model.

If learning or the strategist fails, the fixed rule decides, as today. A failure never makes an
option possible that the policy refused.
"""

import asyncio
import hashlib
import json
import logging
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final

from app.domain.experiments.assignment import Assignment, Group
from app.domain.experiments.draws import ONE
from app.domain.experiments.estimate import amount_band
from app.domain.experiments.outcomes import Outcome, Result
from app.domain.strategy import value
from app.domain.strategy.beliefs import Belief, Observation
from app.domain.strategy.options import RecoveryOption, short_list
from app.domain.strategy.selection import Choice, choose, exploring
from app.domain.strategy.states import (
    Effective,
    LearningSettings,
    LearningState,
    effective_state,
)
from app.domain.strategy.strategist import (
    Adjudication,
    DecidedBy,
    Evidence,
    Packet,
    Ruling,
    Strategist,
    StrategistMode,
    Why,
    adjudicate,
    eligible,
    half_of,
)
from app.domain.strategy.table import learn

LOGGER = logging.getLogger(__name__)
CHOICE_VERSION: Final = "recovery-strategy-v1"


@dataclass(frozen=True, slots=True)
class StrategyRequest:
    assignment: Assignment
    amount_minor: int
    # A plain word from the diagnosis. Unknown words count as an unclear cause.
    cause: str
    cause_is_certain: bool
    fixed: RecoveryOption
    # What the policy allows for this purchase now.
    allowed: Collection[RecoveryOption]
    evidence: tuple[Evidence, ...] = ()
    # A checked statement of the customer or a note of the shop is among the evidence.
    statement: bool = False


@dataclass(frozen=True, slots=True)
class StrategySettings:
    learning: LearningSettings
    costs: value.Costs = field(default_factory=value.Costs)
    strategist: StrategistMode = StrategistMode.OFF
    # From this amount on, close options may go to the strategist. None: never for the amount.
    large_from_minor: int | None = None
    strategist_seconds: float = 20.0


@dataclass(frozen=True, slots=True)
class StrategyDecision:
    """`choice` is None in the control group and when the policy refuses the fixed rule."""

    purchase_id: str
    group: Group
    effective: Effective
    choice: Choice | None = None
    beliefs: dict[str, Belief] = field(default_factory=dict)
    wins: tuple[int, ...] = ()
    eligible: Why | None = None
    half: DecidedBy | None = None
    ruling: Ruling = Ruling.NOT_ELIGIBLE
    strategist_option: str | None = None
    # The name of an error that sent this purchase back to the fixed rule.
    failed: str | None = None

    def as_record(self) -> dict[str, Any]:
        """Plain values to store. `basis` is the same for the same inputs of the table."""
        table = {
            key: [item.alpha, item.beta, item.outcomes, item.outcomes_in_group, item.unknown]
            for key, item in self.beliefs.items()
        }
        choice = self.choice
        return {
            "version": CHOICE_VERSION,
            "purchase_id": self.purchase_id,
            "group": self.group.value,
            "state": self.effective.state.value,
            "why_fixed": self.effective.why_fixed.value if self.effective.why_fixed else None,
            "options": choice.by_key() if choice else {},
            "drawn": choice.drawn.key if choice else None,
            "drawn_ppm": choice.drawn_ppm if choice else None,
            "draw": choice.draw if choice else None,
            "chosen_at": choice.chosen_at.isoformat() if choice else None,
            "beliefs": table,
            "wins": list(self.wins),
            "basis": hashlib.sha256(json.dumps(table, sort_keys=True).encode()).hexdigest(),
            "value_status": value.STATUS,
            "eligible": self.eligible.value if self.eligible else None,
            "half": self.half.value if self.half else None,
            "ruling": self.ruling.value,
            "strategist_option": self.strategist_option,
            "failed": self.failed,
        }


def observation_of(
    decision: StrategyDecision, *, cause: str, amount_minor: int, outcome: Outcome
) -> Observation | None:
    """What one finished purchase teaches. None for a customer who was left alone.

    Only for a choice that was really in force. A choice that was stored in shadow, while something
    else was done, says nothing about its option.
    """
    if decision.choice is None:
        return None
    if outcome.purchase_id != decision.purchase_id:
        raise ValueError("The outcome belongs to another purchase")
    return observed(
        probabilities_ppm=decision.choice.by_key(),
        drawn=decision.choice.drawn.key,
        half=decision.half,
        cause=cause,
        amount_minor=amount_minor,
        outcome=outcome,
    )


def observed(
    *,
    probabilities_ppm: Mapping[str, int],
    drawn: str,
    half: DecidedBy | None,
    cause: str,
    amount_minor: int,
    outcome: Outcome,
) -> Observation:
    """The same from stored plain values. The caller answers for the choice having been in force."""
    return Observation(
        purchase_id=outcome.purchase_id,
        cause=cause,
        band=amount_band(amount_minor),
        probabilities_ppm=probabilities_ppm,
        drawn=drawn,
        success=None if outcome.result is Result.UNKNOWN else outcome.success,
        table_ppm=ONE if half is None else ONE // 2,
        by_strategist=half is DecidedBy.STRATEGIST,
    )


async def _ask(strategist: Strategist, packet: Packet, seconds: float) -> str | None:
    try:
        async with asyncio.timeout(seconds):
            answer: object = await strategist.propose(packet)
    except Exception as error:  # noqa: BLE001 - without an answer the table decides
        LOGGER.warning("strategist gave no answer: %s", type(error).__name__)
        return None
    return answer if isinstance(answer, str) else None


async def decide_strategy(
    request: StrategyRequest,
    settings: StrategySettings,
    *,
    observations: Sequence[Observation],
    finished_outcomes: int,
    secret: str,
    now: datetime,
    strategist: Strategist | None = None,
) -> StrategyDecision:
    assignment = request.assignment
    if assignment.shop_id != settings.learning.shop_id:
        raise ValueError("The purchase belongs to another shop")
    effective = effective_state(settings.learning, finished_outcomes=finished_outcomes, now=now)
    if assignment.group is Group.CONTROL:
        return StrategyDecision(assignment.purchase_id, assignment.group, effective)
    options = short_list(fixed=request.fixed, allowed=request.allowed, cause=request.cause)
    if not options:
        return StrategyDecision(assignment.purchase_id, assignment.group, effective)

    def drawn(ppm: Sequence[int], state: LearningState) -> Choice:
        return choose(
            options,
            ppm,
            shop_id=assignment.shop_id,
            purchase_id=assignment.purchase_id,
            state=state,
            secret=secret,
            now=now,
        )

    only_fixed = (ONE, *(0 for _ in options[1:]))
    floor = settings.learning.floor_ppm
    if effective.state is LearningState.FIXED:
        ppm = only_fixed
    elif effective.state is LearningState.EXPLORING:
        ppm = exploring(len(options), floor_ppm=floor)
    else:
        try:
            return await _by_what_was_learned(
                request, settings, options, observations, effective, drawn, secret, strategist
            )
        except Exception as error:  # noqa: BLE001 - a broken table means today's behaviour
            LOGGER.exception("learned choice failed, the fixed rule decides")
            return StrategyDecision(
                assignment.purchase_id,
                assignment.group,
                Effective(LearningState.FIXED),
                drawn(only_fixed, LearningState.FIXED),
                failed=type(error).__name__,
            )
    return StrategyDecision(
        assignment.purchase_id, assignment.group, effective, drawn(ppm, effective.state)
    )


async def _by_what_was_learned(
    request: StrategyRequest,
    settings: StrategySettings,
    options: tuple[RecoveryOption, ...],
    observations: Sequence[Observation],
    effective: Effective,
    drawn: Callable[[Sequence[int], LearningState], Choice],
    secret: str,
    strategist: Strategist | None,
) -> StrategyDecision:
    assignment, floor = request.assignment, settings.learning.floor_ppm
    # It never waits, so a time limit could not end it in the loop of the worker.
    table = await asyncio.to_thread(
        learn,
        observations,
        options,
        cause=request.cause,
        amount_minor=request.amount_minor,
        costs=settings.costs,
        floor_ppm=floor,
    )
    ruled = Adjudication(Ruling.NOT_ELIGIBLE, table.probabilities_ppm)
    why = half = None
    if settings.strategist is StrategistMode.RECORDED and strategist is not None:
        large = settings.large_from_minor
        why = eligible(
            table.wins,
            statement=request.statement,
            cause_is_certain=request.cause_is_certain,
            large_amount=large is not None and request.amount_minor >= large,
        )
    if why is not None and strategist is not None:
        half = half_of(
            shop_id=assignment.shop_id, purchase_id=assignment.purchase_id, secret=secret
        )
        if half is DecidedBy.TABLE:
            ruled = Adjudication(Ruling.TABLE_HALF, ruled.probabilities_ppm)
        else:
            packet = Packet(
                cause=request.cause,
                amount_band=amount_band(request.amount_minor),
                options=tuple(option.key for option in options),
                evidence=request.evidence,
            )
            ruled = adjudicate(
                await _ask(strategist, packet, settings.strategist_seconds),
                packet,
                by_table_ppm=ruled.probabilities_ppm,
                enough=table.enough,
                floor_ppm=floor,
            )
    return StrategyDecision(
        assignment.purchase_id,
        assignment.group,
        effective,
        drawn(ruled.probabilities_ppm, effective.state),
        beliefs=table.beliefs,
        wins=table.wins,
        eligible=why,
        half=half,
        ruling=ruled.ruling,
        strategist_option=ruled.answer.option if ruled.answer else None,
    )
