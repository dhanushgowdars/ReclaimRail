"""The person who refuses, and the hours for messages, for the declared study EFF-05.

**Nothing was measured with it.** `play` takes only made-up practice sets whose name begins with
"scratch". The ten declared sets wait for the owner's approval of the 150 runs, and `study run`
refuses as before. The declaration is unchanged; this file only builds what it asks for.

The product runs as it is, on its own services. Three things are different from earlier studies:

* Messages leave from 9 to 21 h only, in every arm. The simulation has no such setting, so the four
  batches get the product's own policy from outside, for the time of one run.
* The person refuses the requests on a list that was made before the run.
* In the exceptions arm a question without a reason of the exception rule is answered at once and
  without a person. The product's own check of facts and policy still decides whether it may.

Today's rule still makes every question. So a step that only the exception rule would ask about
goes on unasked here as in the product. These steps are counted (``Extra``), not hidden.
"""

from collections.abc import Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import partial
from typing import Any, Final
from uuid import UUID

from sqlalchemy import or_, select

from app.db.models.recovery import RecoveryAction, RecoveryActionStatus, RecoveryApproval
from app.domain.exceptions.rules import ExceptionReason, exception_reasons
from app.domain.recovery import MONEY_REQUEST_ACTIONS
from app.domain.recovery.contact_hours import ContactHoursPolicy
from app.services.approval_notice_service import load_question
from app.services.exception_queue_service import load_current_step
from app.services.recovery_approval_service import (
    DEFAULT_APPROVAL_THRESHOLD_MINOR,
    RecoveryApprovalConflictError,
    RecoveryApprovalDecision,
    RecoveryApprovalDecisionDisposition,
    RecoveryApprovalStateError,
    decide_recovery_approval,
)
from app.simulation import reclaimrail
from app.simulation.approaches import DoNothing
from app.simulation.assumptions import DEFAULT_ASSUMPTIONS
from app.simulation.breakdown import person_tasks
from app.simulation.database import SimulationDatabases
from app.simulation.experiments import CAUTION, CLASSIFICATION, LOCKED_SEEDS
from app.simulation.luck import Luck
from app.simulation.purchases import PurchaseSet
from app.simulation.reclaimrail import ReclaimRail
from app.simulation.runner import no_network
from app.simulation.scoring import score_cases
from app.simulation.world import World, moment
from studies.exception_approvals.study import (
    BY_CHANCE,
    EXCEPTIONS,
    NOTHING,
    RIGHTLY,
    SEEDS,
    TODAY,
    Person,
    Totals,
    persons,
)

HOURS: Final = ContactHoursPolicy()
BATCHES: Final = (
    "run_failed_payment_recovery_batch",
    "run_recovery_action_batch",
    "run_recovery_message_batch",
    "run_recovery_reminder_batch",
)
# Razorpay was asked for a link. It exists, or nobody knows yet whether it does.
WENT_OUT: Final = frozenset(
    {
        RecoveryActionStatus.EXECUTING.value,
        RecoveryActionStatus.NEEDS_CHECK.value,
        RecoveryActionStatus.SUCCEEDED.value,
    }
)
READY: Final = (RecoveryActionStatus.ALLOWED.value, RecoveryActionStatus.SCHEDULED.value)
# One request: the set and the failed payment it is about.
Request = tuple[str, str]
Log = list[dict[str, Any]]


@contextmanager
def message_hours() -> Iterator[None]:
    """The simulated product keeps to the hours for messages. Afterwards all is as before."""
    before = {name: getattr(reclaimrail, name) for name in BATCHES}
    try:
        for name, batch in before.items():
            setattr(reclaimrail, name, partial(batch, contact_hours=HOURS))
        yield
    finally:
        for name, batch in before.items():
            setattr(reclaimrail, name, batch)


class WithPerson(ReclaimRail):
    """The product as it is. Only which question reaches the person, and the answer, differ."""

    def __init__(self, *args: Any, arm: str, refused: Collection[str], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if arm not in (TODAY, EXCEPTIONS):
            raise ValueError(f"Not a declared arm: {arm}")
        self.arm, self.refused = arm, frozenset(refused)
        self.limit_minor = DEFAULT_APPROVAL_THRESHOLD_MINOR
        self.events: list[dict[str, Any]] = []
        self._by_person: set[UUID] = set()
        # What was known about a step just before Razorpay was asked for its link.
        self._about_to_go: dict[UUID, dict[str, Any]] = {}

    def _note(self, now: float, what: str, payment_id: str, **more: Any) -> None:
        self.events.append({"at": round(now, 2), "what": what, "payment": payment_id, **more})

    async def tick(self, now: float) -> None:
        await super().tick(now)
        await self._see_what_went_out(now)

    async def _person_answers(self, now: float) -> None:
        if self.arm == EXCEPTIONS:
            await self._answer_without_a_person(now)
        await super()._person_answers(now)
        await self._look_at_ready_steps(now)

    async def _answer_without_a_person(self, now: float) -> None:
        async with self._sessions() as session:
            pending = (
                await session.scalars(
                    select(RecoveryApproval).where(RecoveryApproval.status == "pending")
                )
            ).all()
            free = []
            for item in pending:
                question = await load_question(
                    session, approval_id=item.id, now=moment(now), limit_minor=self.limit_minor
                )
                if question is not None and not question.exception_reasons:
                    payment_id = await self._payment(session, item.recovery_case_id)
                    free.append((item.id, item.version, payment_id))
        for approval_id, version, payment_id in free:
            if await self._decide(approval_id, version, RecoveryApprovalDecision.APPROVE, now):
                self._note(now, "went_on_without_a_person", payment_id)

    async def _approve(self, approval_id: UUID, version: int, payment_id: str, now: float) -> None:
        """The person takes the same time for a no as for a yes."""
        self._shop().person_works(payment_id, "approval", self.assumptions.approval_minutes)
        refuses = payment_id in self.refused
        answer = RecoveryApprovalDecision.REJECT if refuses else RecoveryApprovalDecision.APPROVE
        counted = await self._decide(approval_id, version, answer, now)
        if counted:
            self._by_person.add(approval_id)
        self._note(now, "refused" if refuses else "approved", payment_id, counted=counted)

    async def _decide(
        self, approval_id: UUID, version: int, answer: RecoveryApprovalDecision, now: float
    ) -> bool:
        """True only when exactly this answer stands. The product may refuse or end it."""
        try:
            async with self._sessions.begin() as session:
                done = await decide_recovery_approval(
                    session,
                    approval_id=approval_id,
                    decision=answer,
                    reviewer_id="simulated-person",
                    reason="Simulated answer",
                    expected_version=version,
                    decided_at=moment(now),
                )
        except (RecoveryApprovalConflictError, RecoveryApprovalStateError):
            return False  # The facts changed while somebody was deciding.
        return done.disposition is RecoveryApprovalDecisionDisposition.DECIDED

    async def _look_at_ready_steps(self, now: float) -> None:
        async with self._sessions() as session:
            ready = await session.execute(
                select(RecoveryAction.id, RecoveryAction.recovery_case_id).where(
                    RecoveryAction.action_type.in_([item.value for item in MONEY_REQUEST_ACTIONS]),
                    RecoveryAction.status.in_(READY),
                    or_(
                        RecoveryAction.execute_after.is_(None),
                        RecoveryAction.execute_after <= moment(now),
                    ),
                )
            )
            for action_id, case_id in ready.all():
                step = await load_current_step(session, action_id=action_id, as_of=moment(now))
                if step is None:
                    continue
                approval = step.approval
                self._about_to_go[action_id] = {
                    "payment_id": await self._payment(session, case_id),
                    "by_person": approval is not None and approval.id in self._by_person,
                    "reasons": [
                        str(reason)
                        for reason in exception_reasons(step.facts, limit_minor=self.limit_minor)
                    ],
                }

    async def _see_what_went_out(self, now: float) -> None:
        if not self._about_to_go:
            return
        async with self._sessions() as session:
            states = await session.execute(
                select(RecoveryAction.id, RecoveryAction.status).where(
                    RecoveryAction.id.in_(self._about_to_go)
                )
            )
            for action_id, status in states.all():
                if status in READY:
                    continue
                known = self._about_to_go.pop(action_id)
                if status in WENT_OUT:
                    self._note(now, "link", **known)


@dataclass(frozen=True, slots=True)
class Run:
    arm: str
    seed: str
    log: Log
    events: list[dict[str, Any]] = field(default_factory=list)
    problems: tuple[str, ...] = ()


def only_practice(purchases: PurchaseSet) -> None:
    """The lock before the owner's approval. It does not depend on a command or a setting."""
    seed = purchases.seed
    if seed in SEEDS or seed in LOCKED_SEEDS or not seed.startswith("scratch"):
        raise SystemExit(f"Not run: {seed} needs the owner's approval. See 'before_a_run'.")


async def play(arm: str, purchases: PurchaseSet, server: str, refused: Collection[str] = ()) -> Run:
    only_practice(purchases)
    with no_network():
        if arm == NOTHING:
            return Run(arm, purchases.seed, await World(purchases).run(DoNothing()))
        rule = CLASSIFICATION.candidate(CAUTION)
        async with SimulationDatabases(server).ready() as databases, databases.engine() as db:
            product = WithPerson(
                db,
                purchases.seed,
                arm=arm,
                refused=refused,
                hold_hours=rule.settings["hold_hours"],
                settle_minutes=rule.settings["settle_minutes"],
                reminder=bool(rule.settings["reminder"]),
                failure_policy=rule.failure_policy,
            )
            with message_hours():
                log = await World(purchases).run(product)
    errors = [entry["error"] for entry in log if entry["what"] == "approach_error"]
    return Run(arm, purchases.seed, log, product.events, (*product.problems, *errors))


# ---- which requests a person refuses -----------------------------------------------------------


def requests(runs: Sequence[Run]) -> list[Request]:
    """Every request that reached the person when nothing was refused, once."""
    return sorted(
        {(run.seed, e["payment"]) for run in runs for e in run.events if e["what"] == "approved"}
    )


def wrong_requests(
    sets: Sequence[PurchaseSet], runs: Sequence[Run], nothing: Sequence[Run]
) -> set[Request]:
    """The customer would have paid without us, or paid twice because of us."""
    wrong: set[Request] = set()
    for purchases, mine, alone in zip(sets, runs, nothing, strict=True):
        if not purchases.seed == mine.seed == alone.seed:
            raise ValueError("The runs belong to different purchases")
        numbers = {case.purchase for case in score_cases(purchases, alone.log) if case.paid} | {
            case.purchase
            for case in score_cases(purchases, mine.log)
            if case.double_payments_from_recovery
        }
        wrong |= {
            (mine.seed, entry["payment"])
            for entry in mine.log
            if entry["what"] == "payment_failed" and entry["purchase"] in numbers
        }
    return wrong


def refusals(asked: Sequence[Request], wrong: Collection[Request], person: Person) -> set[Request]:
    """The list of one person. A larger share holds the whole list of a smaller one."""
    kind, share = person
    luck = Luck("exception-approvals/refusals")
    line = sorted(
        set(asked),
        key=lambda item: (kind == RIGHTLY and item not in wrong, luck.number(*item), item),
    )
    # To the nearest whole request, and half a one is rounded up.
    return set(line[: (len(line) * share + 50) // 100])


# ---- from runs to the numbers of the gate --------------------------------------------------------


def _at_night(entry: Mapping[str, Any]) -> bool:
    opens, closes = HOURS.default.earliest_hour, HOURS.default.latest_hour
    # Simulated time starts at midnight in India.
    return not opens * 60 <= entry["at"] % 1440 < closes * 60


@dataclass(frozen=True, slots=True)
class Extra:
    """What the gate does not ask for and a reader should still see."""

    requests: int
    refused: int
    # Refusals that the product did not take, because the question had ended by then.
    refusals_without_effect: int
    links: int
    links_without_a_person: int
    # The exception rule had a reason, but today's rule never asked. Declared as "same steps".
    reasons_nobody_was_asked_about: Mapping[str, int]


def add_up(
    sets: Sequence[PurchaseSet], runs: Sequence[Run], refused_today: Collection[Request]
) -> tuple[Totals, Extra]:
    """One arm with one person. ``refused_today``: what the person who refuses rightly would
    refuse at this share if asked everything, as today."""
    cases = [score_cases(item, run.log) for item, run in zip(sets, runs, strict=True)]
    every = [case for part in cases for case in part]
    events = [(run.seed, event) for run in runs for event in run.events]
    links = [(seed, event) for seed, event in events if event["what"] == "link"]
    alone = [(seed, event) for seed, event in links if not event["by_person"]]

    def without(reason: ExceptionReason) -> int:
        return sum(reason.value in event["reasons"] for _, event in alone)

    answered = [event for _, event in events if event["what"] in ("approved", "refused")]
    cost = DEFAULT_ASSUMPTIONS.person_cost_minor_per_minute
    totals = Totals(
        net_minor=tuple(sum(case.net_minor for case in part) for part in cases),
        person_minutes=round(sum(case.person_cost_minor for case in every) / cost),
        person_tasks=sum(case.person_tasks for case in every),
        late_answers=sum(
            task["task"] == "approval" and task["result"] == "customer had left"
            for item, run in zip(sets, runs, strict=True)
            for task in person_tasks(item, run.log)
        ),
        double_payments_from_recovery=sum(case.double_payments_from_recovery for case in every),
        wrong_links_a_person_would_have_stopped=len(
            {(seed, event["payment"]) for seed, event in alone} & set(refused_today)
            if runs[0].arm == EXCEPTIONS
            else ()
        ),
        large_without_a_person=without(ExceptionReason.AMOUNT_ABOVE_LIMIT),
        possible_double_without_a_person=without(ExceptionReason.POSSIBLE_DOUBLE_PAYMENT),
        messages_without_permission=sum(case.messages_without_permission for case in every),
        messages_at_night=sum(
            entry["what"] == "message_sent" and _at_night(entry)
            for run in runs
            for entry in run.log
        ),
        broken_rules=sum(len(run.problems) for run in runs),
    )
    return totals, Extra(
        requests=len(answered),
        refused=sum(event["what"] == "refused" for event in answered),
        refusals_without_effect=sum(
            event["what"] == "refused" and not event["counted"] for event in answered
        ),
        links=len(links),
        links_without_a_person=len(alone),
        reasons_nobody_was_asked_about={
            reason.value: found for reason in ExceptionReason if (found := without(reason))
        },
    )


async def play_all(
    sets: Sequence[PurchaseSet], server: str
) -> dict[Person, tuple[tuple[Totals, Extra], tuple[Totals, Extra]]]:
    """Every arm with every person, as declared. `study.judge` reads the totals of the result."""
    for item in sets:
        only_practice(item)
    nothing = [await play(NOTHING, item, server) for item in sets]
    unrefused: Person = (BY_CHANCE, 0)
    first = {arm: [await play(arm, item, server) for item in sets] for arm in (EXCEPTIONS, TODAY)}
    asked = {arm: requests(runs) for arm, runs in first.items()}
    wrong = {arm: wrong_requests(sets, runs, nothing) for arm, runs in first.items()}
    found = {}
    for person in persons():
        refused_today = refusals(asked[TODAY], wrong[TODAY], (RIGHTLY, person[1]))
        pair = []
        for arm in (EXCEPTIONS, TODAY):
            mine = refusals(asked[arm], wrong[arm], person)
            runs = (
                first[arm]
                if person == unrefused
                else [
                    await play(arm, item, server, {p for seed, p in mine if seed == item.seed})
                    for item in sets
                ]
            )
            pair.append(add_up(sets, runs, refused_today))
        found[person] = (pair[0], pair[1])
    return found
