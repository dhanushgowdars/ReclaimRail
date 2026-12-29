"""Keeps the days customers named for paying: when they count, when they end, and who decides.

This is the part without tables. ``PromiseStore`` says what has to be kept, ``PromisesInMemory`` is
for tests. ``StoredPayments`` reads our records and asks for a check through existing services.
No model is called here: the readings come in as plain values, with the call each came from.

**Open blocker, before this is switched on for real customers:** a stop that only a reading saw is
shown to a person (``Promise.noticed``) and ends no contact by itself. See
benchmarks/promises/README.md, "Acceptance blocker".
"""

import logging
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Final, Protocol
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.customer_message import CustomerMessage
from app.db.models.payment import PaymentAttempt
from app.db.models.payment_truth import PaymentTruthReconciliationState
from app.db.models.purchase import Purchase, PurchaseStatus
from app.domain.customer_messages.ai_modes import AIMode
from app.domain.customer_messages.claims import MessageReading, PaymentFact, ReviewReason
from app.domain.promises.promise import (
    FIRST_REASONS,
    LOOK_AGAIN_AFTER,
    Agreement,
    ContactHold,
    PaymentAnswer,
    Promise,
    PromiseLimits,
    PromiseReason,
    PromiseState,
    PurchaseSignals,
    ReadingAnswer,
    after_look,
    agreement,
    comes_first,
    day_problem,
    due_at,
    hold_of,
)
from app.domain.recovery.contact_hours import ContactHoursPolicy
from app.domain.recovery.contracts import PaymentTruthState
from app.services.customer_message_service import load_payment_facts
from app.services.payment_truth_reconciliation import request_payment_checks
from app.services.purchase_evidence import load_purchase_group
from app.services.recovery_limits import load_purchase_recovery_limits

LOGGER = logging.getLogger("reclaimrail.payment-promises")
SessionFactory = async_sessionmaker[AsyncSession]
Clock = Callable[[], datetime]

_PAID: Final = frozenset(
    {
        PaymentTruthState.PAYMENT_CONFIRMED,
        PaymentTruthState.LATE_AUTHORIZATION,
        PaymentTruthState.RECOVERY_CONFIRMED,
    }
)
ROUNDS: Final = 10
# A person is asked because the readings were missing or had no effect. Readings may still come.
_READINGS_MAY_COME: Final = frozenset(
    {
        PromiseReason.TOO_FEW_READINGS,
        PromiseReason.READING_FAILED,
        PromiseReason.AI_HAS_NO_EFFECT,
    }
)


class PromiseConflictError(RuntimeError):
    """Somebody else changed it in the meantime. Read it again."""


class UnknownPromiseError(LookupError):
    """No such promise at this shop. Another shop's promise looks exactly the same."""


@dataclass(frozen=True, slots=True)
class PromiseMessage:
    """The cleaned text of one stored message. It is read here and not kept with the promise."""

    message_id: UUID
    account_id: str
    # The purchase that all its orders are joined into.
    purchase_id: UUID
    text: str = field(repr=False)
    sent_at: datetime


class PromiseStore(Protocol):
    async def of_message(self, message_id: UUID) -> Promise | None: ...

    async def get(self, promise_id: UUID, *, account_id: str) -> Promise | None: ...

    async def of_purchase(self, purchase_id: UUID) -> tuple[Promise, ...]:
        """All of them, also those of an order that was joined into this purchase later.

        ``purchase_id`` may be such an old order, too: a promise keeps the one it was made with.
        """
        ...

    async def due(self, now: datetime, *, limit: int) -> tuple[Promise, ...]:
        """Those that wait or are looked at, with ``next_look_at`` reached, the oldest first."""
        ...

    async def save(
        self, *promises: Promise, purchase_id: UUID, seen: Mapping[UUID, int] | None = None
    ) -> bool:
        """All of them or none. False: a stored version is not the one before, a new promise is
        about a message that has one already, or the purchase has other promises than ``seen``.

        ``seen``: the version of every promise that ``of_purchase(purchase_id)`` gave when the
        change was worked out. With a table this needs a lock on the purchase that all its orders
        are joined into, from this comparison to the commit. Look again after locking whether it is
        still that one.
        """
        ...


class PromisesInMemory:
    """For tests and for the first part. A4 replaces it with a table."""

    def __init__(self) -> None:
        self.promises: dict[UUID, Promise] = {}
        # An order's purchase, and the one it was joined into.
        self.joined: dict[UUID, UUID] = {}

    async def of_message(self, message_id: UUID) -> Promise | None:
        return next((p for p in self.promises.values() if p.message_id == message_id), None)

    async def get(self, promise_id: UUID, *, account_id: str) -> Promise | None:
        found = self.promises.get(promise_id)
        return found if found is not None and found.account_id == account_id else None

    async def of_purchase(self, purchase_id: UUID) -> tuple[Promise, ...]:
        root = self.joined.get(purchase_id, purchase_id)
        return tuple(
            p
            for p in self.promises.values()
            if self.joined.get(p.purchase_id, p.purchase_id) == root
        )

    async def due(self, now: datetime, *, limit: int) -> tuple[Promise, ...]:
        waiting = [
            p
            for p in self.promises.values()
            if p.state in {PromiseState.WAITING, PromiseState.LOOKING}
            and p.next_look_at is not None
            and p.next_look_at <= now
        ]
        return tuple(sorted(waiting, key=lambda p: (p.next_look_at, p.promise_id))[:limit])

    async def save(
        self, *promises: Promise, purchase_id: UUID, seen: Mapping[UUID, int] | None = None
    ) -> bool:
        if seen is not None and _versions(await self.of_purchase(purchase_id)) != seen:
            return False
        for promise in promises:
            stored = self.promises.get(promise.promise_id)
            if (stored.version if stored is not None else 0) != promise.version - 1:
                return False
            if stored is None and any(
                other.message_id == promise.message_id for other in self.promises.values()
            ):
                return False
        self.promises |= {promise.promise_id: promise for promise in promises}
        return True


def _versions(promises: Sequence[Promise]) -> dict[UUID, int]:
    return {item.promise_id: item.version for item in promises}


class PurchasePayments(Protocol):
    """Our own records about one purchase, and the wish for a fresh answer of Razorpay."""

    async def signals(self, purchase_id: UUID) -> PurchaseSignals: ...

    async def ask(self, purchase_id: UUID, *, at: datetime) -> None:
        """Have the payments checked soon. The answer comes later, or never."""
        ...

    async def answer(self, purchase_id: UUID, *, since: datetime) -> PaymentAnswer: ...


def answer_from(
    facts: Sequence[PaymentFact], *, since: datetime, asked: Sequence[datetime | None]
) -> PaymentAnswer:
    """Only an answer of Razorpay from after the question can say "not paid".

    ``asked``: when Razorpay last answered about each payment. A notice alone is not enough: one
    about an old failure can arrive after the question.
    """
    if any(fact.evidence_ids and fact.truth in _PAID for fact in facts):
        return PaymentAnswer.PAID
    failed = facts and all(
        fact.evidence_ids
        and fact.truth is PaymentTruthState.PAYMENT_FAILED
        and fact.seen_at is not None
        and fact.seen_at >= since
        for fact in facts
    )
    fresh = len(asked) == len(facts) and all(at is not None and at >= since for at in asked)
    return PaymentAnswer.NOT_PAID if failed and fresh else PaymentAnswer.UNKNOWN


async def load_signals(session: AsyncSession, *, purchase_id: UUID) -> PurchaseSignals:
    """What a promise has to give way to, as the other rules see it. Read only."""
    group = await load_purchase_group(session, purchase_id)
    purchase = next(item for item in group if item.joined_into_id is None)
    ids = frozenset(item.id for item in group)
    limits = await load_purchase_recovery_limits(
        session, purchase_id=purchase.id, account_id=purchase.account_id
    )

    waiting = {
        reason
        for reasons in await session.scalars(
            select(CustomerMessage.review_reasons).where(
                CustomerMessage.purchase_id.in_(ids), CustomerMessage.resolved_at.is_(None)
            )
        )
        for reason in reasons
    }
    facts = await load_payment_facts(session, purchase_ids=ids)
    return PurchaseSignals(
        paid=purchase.status == PurchaseStatus.PAID.value
        or any(fact.evidence_ids and fact.truth in _PAID for fact in facts),
        asked_to_stop=limits.customer_asked_to_stop,
        disputed=limits.dispute_reported or ReviewReason.DISPUTE.value in waiting,
        says_paid=ReviewReason.SAYS_PAID.value in waiting,
        ended_by_shop=limits.standing.ended is not None,
    )


class StoredPayments:
    """The records of the product. It asks for checks like every other caller and never waits."""

    def __init__(self, session_factory: SessionFactory) -> None:
        self._sessions = session_factory

    async def _ids(self, session: AsyncSession, purchase_id: UUID) -> frozenset[UUID]:
        root = func.coalesce(Purchase.joined_into_id, Purchase.id)
        found = select(root).where(Purchase.id == purchase_id).scalar_subquery()
        return frozenset(await session.scalars(select(Purchase.id).where(root == found)))

    async def signals(self, purchase_id: UUID) -> PurchaseSignals:
        async with self._sessions() as session:
            return await load_signals(session, purchase_id=purchase_id)

    async def ask(self, purchase_id: UUID, *, at: datetime) -> None:
        async with self._sessions.begin() as session:
            await request_payment_checks(
                session, purchase_ids=await self._ids(session, purchase_id), requested_at=at
            )

    async def answer(self, purchase_id: UUID, *, since: datetime) -> PaymentAnswer:
        async with self._sessions() as session:
            ids = await self._ids(session, purchase_id)
            control = PaymentTruthReconciliationState
            # Before the facts: a check that ends in between may not make old facts look fresh.
            asked = await session.scalars(
                select(control.last_success_at)
                .select_from(PaymentAttempt)
                .outerjoin(control, control.payment_attempt_id == PaymentAttempt.id)
                .where(PaymentAttempt.purchase_id.in_(ids))
            )
            facts = await load_payment_facts(session, purchase_ids=ids)
            return answer_from(facts, since=since, asked=asked.all())


class PaymentPromises:
    def __init__(
        self,
        store: PromiseStore,
        payments: PurchasePayments,
        *,
        hours: ContactHoursPolicy | None = None,
        limits: PromiseLimits | None = None,
    ) -> None:
        self._store, self._payments = store, payments
        self._hours = hours or ContactHoursPolicy()
        self._limits = limits or PromiseLimits()

    # --- A message comes in, or its readings do. ---

    async def consider(
        self,
        message: PromiseMessage,
        *,
        by_rules: MessageReading,
        answers: Sequence[ReadingAnswer] = (),
        mode: AIMode = AIMode.OFF,
        now: datetime,
    ) -> Promise | None:
        """None: the message names no day for paying, so nothing changes.

        ``mode``: what ``AIModes.current`` says about the reader of the answers. "Off" ignores them.
        In "recorded" and "shadow" they are shown to a person, and contact is held back exactly as
        without them. Call it again when readings arrive. What a person decided stays.
        ``PromiseConflictError`` means that nothing was stored: call it again later.
        """
        if mode is AIMode.OFF:
            answers = ()
        hours = self._hours.of(message.account_id)
        # Once and not in each round: it can take a while, and nothing stored changes it.
        said = agreement(
            answers,
            by_rules=by_rules,
            text=message.text,
            sent_at=message.sent_at,
            timezone=hours.timezone,
        )
        # Of messages that are judged at the same time, one gets through in each round.
        for _ in range(ROUNDS):
            stored = await self._store.of_message(message.message_id)
            if stored is not None and not _still_open(stored, answers, mode):
                return stored
            everything = await self._store.of_purchase(message.purchase_id)
            changes = await self._judge(
                message,
                stored,
                [item for item in everything if item.message_id != message.message_id],
                said=said,
                by_rules=by_rules,
                answers=answers,
                mode=mode,
                now=now,
            )
            if not changes or (stored is not None and _says_the_same(stored, changes)):
                return stored
            if await self._store.save(
                *changes, purchase_id=message.purchase_id, seen=_versions(everything)
            ):
                return changes[0]
            # Somebody saved in between, so everything is read and judged again.
        raise PromiseConflictError("The promises of this purchase keep changing")

    async def _judge(
        self,
        message: PromiseMessage,
        stored: Promise | None,
        others: Sequence[Promise],
        *,
        said: Agreement,
        by_rules: MessageReading,
        answers: Sequence[ReadingAnswer],
        mode: AIMode,
        now: datetime,
    ) -> tuple[Promise, ...]:
        """The promise as it is now, and the older ones that it takes the place of."""
        hours = self._hours.of(message.account_id)
        if not said.promised:
            return ()
        state, reason = PromiseState.WAITING, said.reason or PromiseReason.READINGS_AGREE
        end = due_at(said.day, sent_at=message.sent_at, hours=hours) if said.day else None
        problem = (
            day_problem(said.day, now=now, timezone=hours.timezone, limits=self._limits)
            if said.day
            else None
        )
        signals = await self._payments.signals(message.purchase_id)
        noticed = _seen_by_model(answers)
        by_model = noticed if mode.answers_count else None
        first = signals.first or comes_first({claim.kind for claim in by_rules.claims})
        accepted = sum(item.accepted_at is not None for item in others)
        if first is not None:
            final = first is signals.ends_a_promise or first is PromiseReason.STOP_FIRST
            state = PromiseState.OVERRULED if final else PromiseState.NEEDS_PERSON
            reason = first
        elif by_model is not None:
            # Nothing else holds contact back for what only a model saw. So this has to.
            state, reason = PromiseState.NEEDS_PERSON, by_model
        elif any(
            item.accepted_at is not None and item.sent_at > message.sent_at for item in others
        ):
            state, reason = PromiseState.REPLACED, PromiseReason.NEWER_MESSAGE
        elif said.reason is not None:
            state = PromiseState.NEEDS_PERSON
        elif problem is not None:
            state, reason = PromiseState.NEEDS_PERSON, problem
        elif not mode.answers_count:
            state, reason = PromiseState.NEEDS_PERSON, PromiseReason.AI_HAS_NO_EFFECT
        elif accepted >= self._limits.promises_per_purchase:
            state, reason = PromiseState.NEEDS_PERSON, PromiseReason.TOO_MANY
        if state is PromiseState.NEEDS_PERSON and not (mode.answers_count or said.by_rules):
            if stored is not None and stored.holds:
                # It began to hold while the readings counted. Only a person ends that.
                return ()
            state, reason = PromiseState.PROPOSED, PromiseReason.AI_HAS_NO_EFFECT
        counts = state is PromiseState.WAITING
        promise = Promise(
            promise_id=stored.promise_id if stored is not None else uuid4(),
            account_id=message.account_id,
            purchase_id=message.purchase_id,
            message_id=message.message_id,
            state=state,
            reason=reason,
            sent_at=message.sent_at,
            created_at=stored.created_at if stored is not None else now,
            updated_at=now,
            day=said.day,
            due_at=end,
            next_look_at=end if counts else None,
            accepted_at=now if counts else None,
            noticed=None if mode.answers_count else noticed,
            call_ids=tuple(dict.fromkeys(item.call_id for item in answers)),
            version=stored.version + 1 if stored is not None else 1,
        )
        return (promise, *(self._replaced_by(promise, others, at=now) if counts else ()))

    @staticmethod
    def _replaced_by(
        promise: Promise, others: Sequence[Promise], *, at: datetime
    ) -> tuple[Promise, ...]:
        """A newer day takes the place of the older ones. Never the other way round."""
        return tuple(
            item.moved(
                at=at,
                state=PromiseState.REPLACED,
                reason=PromiseReason.NEWER_MESSAGE,
                next_look_at=None,
            )
            for item in others
            if item.holds and item.sent_at <= promise.sent_at and item.reason not in FIRST_REASONS
        )

    # --- A person decides. ---

    async def decide(
        self,
        promise_id: UUID,
        *,
        account_id: str,
        expected_version: int,
        day: date | None,
        operator_id: str,
        now: datetime,
    ) -> Promise:
        """``day``: contact waits until then. None: the person sees no promise to wait for."""
        if not operator_id.strip():
            raise ValueError("A decision names the person who made it")
        promise = await self._store.get(promise_id, account_id=account_id)
        if promise is None:
            raise UnknownPromiseError("This shop has no such promise")
        if promise.version != expected_version or promise.state not in {
            PromiseState.NEEDS_PERSON,
            PromiseState.PROPOSED,
        }:
            raise PromiseConflictError("The promise is not the one that the person saw")
        others: tuple[Promise, ...] = ()
        everything = await self._store.of_purchase(promise.purchase_id)
        first = (await self._payments.signals(promise.purchase_id)).ends_a_promise
        if first is not None:
            changed = promise.moved(
                at=now, state=PromiseState.OVERRULED, reason=first, decided_by=operator_id
            )
        elif day is None:
            changed = promise.moved(
                at=now,
                state=PromiseState.REFUSED,
                reason=PromiseReason.PERSON_REFUSED,
                decided_by=operator_id,
            )
        else:
            hours = self._hours.of(account_id)
            if (
                day_problem(day, now=now, timezone=hours.timezone, limits=self._limits)
                is PromiseReason.DAY_IS_OVER
            ):
                raise ValueError("The day is over")
            # From now on, not from the message: "today" may have ended while it waited.
            end = due_at(day, sent_at=now, hours=hours)
            changed = promise.moved(
                at=now,
                state=PromiseState.WAITING,
                reason=PromiseReason.PERSON_CONFIRMED,
                decided_by=operator_id,
                day=day,
                due_at=end,
                next_look_at=end,
                looks=0,
                asked_at=None,
                accepted_at=now,
            )
            others = self._replaced_by(
                changed,
                [item for item in everything if item.promise_id != promise_id],
                at=now,
            )
        if not await self._store.save(
            changed, *others, purchase_id=promise.purchase_id, seen=_versions(everything)
        ):
            raise PromiseConflictError("The promise is not the one that the person saw")
        return changed

    # --- Before every contact. ---

    async def contact_hold(self, purchase_id: UUID) -> ContactHold | None:
        """What a promise holds back now. None is no permission, and an error means: wait."""
        return hold_of(await self._store.of_purchase(purchase_id))

    async def give_way(self, purchase_id: UUID, *, now: datetime) -> int:
        """Call it when a stop, a dispute or a payment arrives. It needs no reading and no model."""
        ended = (await self._payments.signals(purchase_id)).ends_a_promise
        if ended is None:
            return 0
        done: set[UUID] = set()
        for left in range(ROUNDS, -1, -1):
            holding = [p for p in await self._store.of_purchase(purchase_id) if p.holds]
            if not holding:
                return len(done)
            for promise in holding if left else ():
                if await self._store.save(_ended(promise, ended, at=now), purchase_id=purchase_id):
                    done.add(promise.promise_id)
        raise PromiseConflictError("The promises of this purchase keep changing")

    # --- The day comes. ---

    async def run_due(self, *, clock: Clock, limit: int = 50) -> Mapping[str, int]:
        """One round for a worker. One broken promise does not hold up the others."""
        results: Counter[str] = Counter()
        for promise in await self._store.due(clock(), limit=limit):
            try:
                results[await self._look(promise, clock=clock)] += 1
            except Exception as error:
                results["failed"] += 1
                LOGGER.error("Promise %s failed: %s", promise.promise_id, type(error).__name__)
        return results

    async def _look(self, promise: Promise, *, clock: Clock) -> str:
        now = clock()
        ended, answer, unreadable = None, PaymentAnswer.UNKNOWN, False
        try:
            ended = (await self._payments.signals(promise.purchase_id)).ends_a_promise
            if ended is None and promise.asked_at is not None:
                answer = await self._payments.answer(promise.purchase_id, since=promise.asked_at)
        except Exception as error:
            # Silence. It uses up a look like every other missing answer, so it cannot go on for
            # ever, and it is counted for the health of the worker.
            unreadable = True
            LOGGER.warning("Promise %s: no answer, %s", promise.promise_id, type(error).__name__)
        if ended is not None:
            changed = _ended(promise, ended, at=now)
        elif promise.asked_at is None:
            changed = promise.moved(
                at=now,
                state=PromiseState.LOOKING,
                asked_at=now,
                looks=1,
                next_look_at=now + LOOK_AGAIN_AFTER[0],
            )
        else:
            changed = after_look(promise, answer, at=now)
        if not await self._store.save(changed, purchase_id=promise.purchase_id):
            return "changed_meanwhile"
        if changed.state is PromiseState.LOOKING:
            # Asked after it is stored: a crash here costs one look and never a question.
            try:
                await self._payments.ask(promise.purchase_id, at=now)
            except Exception as error:
                unreadable = True
                LOGGER.warning(
                    "Promise %s: not asked, %s", promise.promise_id, type(error).__name__
                )
        return "no_records" if unreadable else changed.state.value


def _still_open(stored: Promise, answers: Sequence[ReadingAnswer], mode: AIMode) -> bool:
    """May new readings change what is stored? What a person decided stays."""
    if stored.state is PromiseState.PROPOSED:
        return bool(answers)
    if stored.state is PromiseState.NEEDS_PERSON:
        return stored.reason in _READINGS_MAY_COME
    # A newer promise took its place. A stop in it still has to be seen.
    return (
        mode.answers_count
        and stored.state is PromiseState.REPLACED
        and stored.decided_by is None
        and (_seen_by_model(answers) is not None)
    )


def _says_the_same(stored: Promise, changes: Sequence[Promise]) -> bool:
    """Judged again with the same result. A new version would only look like a change."""
    judged, *others = changes
    return not others and stored == replace(
        judged, updated_at=stored.updated_at, version=stored.version
    )


def _seen_by_model(answers: Sequence[ReadingAnswer]) -> PromiseReason | None:
    return comes_first(
        {claim.kind for item in answers if item.reading for claim in item.reading.claims}
    )


def _ended(promise: Promise, reason: PromiseReason, *, at: datetime) -> Promise:
    paid = reason is PromiseReason.PURCHASE_PAID
    return promise.moved(
        at=at,
        state=PromiseState.PAID if paid else PromiseState.OVERRULED,
        reason=reason,
        next_look_at=None,
    )
