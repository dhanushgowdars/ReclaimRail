"""Answers "may I collect?" for another agent from our own records (AR-13).

It asks nobody, locks nothing and changes no record of the product: the facts are read in one
transaction that PostgreSQL itself holds to reading only. The only thing it keeps is the question
with its answer, in a ``QuestionStore`` of its own, so that two agents are not both told "allow".
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Final, Protocol
from uuid import UUID, uuid4

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.payment import PaymentAttempt
from app.db.models.purchase import Purchase, PurchaseReferenceType
from app.db.models.recovery import RecoveryCase
from app.domain.guard.verdict import (
    EarlierAllow,
    GuardAnswer,
    GuardFacts,
    GuardPolicy,
    GuardReason,
    IntendedAction,
    KnownPayment,
    Verdict,
    judge,
    without_facts,
)
from app.domain.promises.promise import ContactHold
from app.domain.purchase_investigation.facts import PurchaseFacts
from app.domain.recovery.contact_hours import ContactHoursPolicy
from app.domain.recovery.models import RecoveryChannel
from app.services.contact_permission_service import ContactKey, current_contact_refusal
from app.services.original_order_service import OriginalOrderRules
from app.services.payment_promise_service import load_signals
from app.services.purchase_evidence import load_facts_without_case, load_purchase_facts
from app.services.purchase_service import TERMINAL_CASE_STATUS_VALUES, merchant_purchase_reference
from app.services.recovery_options import options_of_case

LOGGER = logging.getLogger("reclaimrail.collect-guard")
Clock = Callable[[], datetime]
PromiseHold = Callable[[UUID], Awaitable[ContactHold | None]]

# Slower than this is "cannot be read". The agent waits; it is never told to go on.
READ_LIMIT: Final = timedelta(seconds=3)


@dataclass(frozen=True, slots=True)
class PurchaseName:
    """One purchase as its shop calls it."""

    order_id: str | None = None
    purchase_number: str | None = None

    def __post_init__(self) -> None:
        if (self.order_id is None) == (self.purchase_number is None):
            raise ValueError("Name the purchase by order_id or by purchase_number")


@dataclass(frozen=True, slots=True)
class Question:
    # The shop that signed the request. The agent's name is its own word and proves nothing.
    account_id: str
    agent: str
    purchase: PurchaseName
    action: IntendedAction
    # Needed when the action reaches the customer.
    channel: RecoveryChannel | None = None
    # The same ID again gets the same answer, so a lost answer costs nothing.
    question_id: str | None = None

    def __post_init__(self) -> None:
        if self.action.reaches_the_customer and self.channel is None:
            raise ValueError("Name the channel of the message")


@dataclass(frozen=True, slots=True)
class AskedQuestion:
    record_id: UUID
    question: Question
    answer: GuardAnswer
    # Counts the allows of this purchase, from 1. None beside "wait" and "deny".
    allow_number: int | None


class QuestionStore(Protocol):
    async def find(self, account_id: str, agent: str, question_id: str) -> AskedQuestion | None: ...

    async def allows(self, purchase_ids: frozenset[UUID]) -> tuple[EarlierAllow, ...]: ...

    async def add(self, asked: AskedQuestion) -> bool:
        """False: this allow number or this question ID is taken. Nothing is stored then."""
        ...


class QuestionsInMemory:
    def __init__(self) -> None:
        self.asked: list[AskedQuestion] = []

    async def find(self, account_id: str, agent: str, question_id: str) -> AskedQuestion | None:
        key = (account_id, agent, question_id)
        return next((item for item in self.asked if _key(item) == key), None)

    async def allows(self, purchase_ids: frozenset[UUID]) -> tuple[EarlierAllow, ...]:
        return tuple(
            EarlierAllow(item.question.action, item.answer.answered_at)
            for item in self.asked
            if item.answer.verdict is Verdict.ALLOW and item.answer.purchase_id in purchase_ids
        )

    async def add(self, asked: AskedQuestion) -> bool:
        for item in self.asked:
            same_number = asked.allow_number is not None and (
                (item.answer.purchase_id, item.allow_number)
                == (asked.answer.purchase_id, asked.allow_number)
            )
            if same_number or (asked.question.question_id and _key(item) == _key(asked)):
                return False
        self.asked.append(asked)
        return True


def _key(asked: AskedQuestion) -> tuple[str, str, str | None]:
    return asked.question.account_id, asked.question.agent, asked.question.question_id


class UnknownPurchaseError(LookupError):
    """No such purchase at this shop. Another shop's purchase looks exactly the same."""


class FactsSource(Protocol):
    async def load(
        self, account_id: str, purchase: PurchaseName, *, channel: RecoveryChannel | None
    ) -> GuardFacts: ...


class QuestionConflictError(ValueError):
    """This question ID was already used for another question."""


class CollectGuard:
    def __init__(
        self,
        facts: FactsSource,
        questions: QuestionStore,
        *,
        clock: Clock,
        hours: ContactHoursPolicy | None = None,
        policy: GuardPolicy | None = None,
        read_limit: timedelta = READ_LIMIT,
    ) -> None:
        self._facts, self._questions, self._clock = facts, questions, clock
        self._hours, self._policy = hours or ContactHoursPolicy(), policy or GuardPolicy()
        self._read_limit = read_limit

    async def ask(self, question: Question) -> GuardAnswer:
        """An allow is given only when it is stored. Anything that goes wrong is "wait"."""
        for _ in range(3):
            try:
                async with asyncio.timeout(self._read_limit.total_seconds()):
                    known = await self._known(question)
                    if known is not None:
                        return known
                    answer, number = await self._judge(question)
            except QuestionConflictError:
                raise
            except UnknownPurchaseError:
                answer, number = without_facts(GuardReason.NOT_KNOWN, now=self._clock()), None
            except Exception as error:
                # The type only: a database error may repeat stored values.
                LOGGER.error("The truth of a purchase cannot be read: %s", type(error).__name__)
                answer = without_facts(GuardReason.TRUTH_UNAVAILABLE, now=self._clock())
                number = None
            try:
                if await self._questions.add(AskedQuestion(uuid4(), question, answer, number)):
                    return answer
            except Exception as error:
                LOGGER.error("A question cannot be stored: %s", type(error).__name__)
                return self._not_recorded(answer)
            # Another question of this purchase was allowed in between. It counts now.
        return self._not_recorded(answer)

    def _not_recorded(self, answer: GuardAnswer) -> GuardAnswer:
        """ "Wait" and "deny" hold without a record. An allow nobody knows of would not count."""
        if answer.verdict is not Verdict.ALLOW:
            return answer
        return replace(
            without_facts(GuardReason.NOT_RECORDED, now=self._clock()),
            truth_version=answer.truth_version,
            evidence_digest=answer.evidence_digest,
            purchase_id=answer.purchase_id,
        )

    async def _known(self, question: Question) -> GuardAnswer | None:
        if question.question_id is None:
            return None
        asked = await self._questions.find(
            question.account_id, question.agent, question.question_id
        )
        if asked is None:
            return None
        if asked.question != question:
            raise QuestionConflictError("This question ID was already used for another question")
        # Also after its end: ``valid_until`` says so, and a new question needs a new ID.
        return asked.answer

    async def _judge(self, question: Question) -> tuple[GuardAnswer, int | None]:
        facts = await self._facts.load(
            question.account_id, question.purchase, channel=question.channel
        )
        earlier = await self._questions.allows(facts.purchase_ids)
        answer = judge(
            facts,
            question.action,
            earlier=earlier,
            hours=self._hours.of(question.account_id),
            # After reading, so that slow records count as older and not as fresh.
            now=self._clock(),
            policy=self._policy,
        )
        return answer, len(earlier) + 1 if answer.verdict is Verdict.ALLOW else None


# --- The records of the product. ----------------------------------------------------------------


async def find_purchase_id(
    session: AsyncSession, *, account_id: str, purchase: PurchaseName
) -> UUID:
    """The purchase that this order belongs to now. The shop comes from the signature."""
    if purchase.order_id is not None:
        kind, reference = PurchaseReferenceType.ORDER, purchase.order_id
    else:
        kind = PurchaseReferenceType.MERCHANT
        reference = merchant_purchase_reference(account_id, purchase.purchase_number or "")
    found = await session.scalar(
        select(func.coalesce(Purchase.joined_into_id, Purchase.id)).where(
            Purchase.provider == "razorpay",
            Purchase.reference_type == kind.value,
            Purchase.provider_reference == reference,
            Purchase.account_id == account_id,
        )
    )
    if found is None:
        raise UnknownPurchaseError("This shop has no such purchase")
    return found


async def read_only(session: AsyncSession, *, limit: timedelta = READ_LIMIT) -> None:
    """One picture of the database, and PostgreSQL refuses every change. First statement only."""
    await session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
    milliseconds = int(limit.total_seconds() * 1000)
    await session.execute(text(f"SET LOCAL statement_timeout = {milliseconds}"))


async def load_guard_facts(
    session: AsyncSession,
    *,
    purchase_id: UUID,
    account_id: str,
    channel: RecoveryChannel | None,
    now: datetime,
    contact_key: ContactKey | None,
    original_order: OriginalOrderRules | None,
    promise: ContactHold | None = None,
) -> GuardFacts:
    """The same facts and rules that the product uses for its own steps. Read only."""
    ids = frozenset(
        await session.scalars(
            select(Purchase.id).where(
                (Purchase.id == purchase_id) | (Purchase.joined_into_id == purchase_id)
            )
        )
    )
    cases = tuple(
        await session.scalars(
            select(RecoveryCase)
            .where(RecoveryCase.purchase_id.in_(ids))
            .order_by(RecoveryCase.opened_at, RecoveryCase.id)
        )
    )
    # The open case, else the last one.
    case = max(
        cases,
        key=lambda item: (item.status not in TERMINAL_CASE_STATUS_VALUES, item.opened_at),
        default=None,
    )
    facts: PurchaseFacts = (
        await load_facts_without_case(session, purchase_id=purchase_id, as_of=now)
        if case is None
        else await load_purchase_facts(session, recovery_case_id=case.id, as_of=now)
    )
    options = (
        await options_of_case(
            session, recovery_case_id=case.id, now=now, original_order=original_order
        )
        if case is not None
        else None
    )
    refusal: str | None = None
    if channel is not None and case is not None:
        found = await current_contact_refusal(
            session,
            recovery_case=case,
            attempt=await session.get_one(PaymentAttempt, case.payment_attempt_id),
            channel=channel,
            key=contact_key,
        )
        refusal = found.value if found is not None else None
    signals = await load_signals(session, purchase_id=purchase_id)
    contact = facts.contact
    return GuardFacts(
        purchase_id=purchase_id,
        purchase_ids=ids,
        account_id=account_id,
        as_of=now,
        amount_minor=facts.amount_minor,
        currency=facts.currency,
        marked_paid=facts.marked_paid,
        payments=tuple(
            KnownPayment(
                payment_id=item.payment_id,
                order_id=item.order_id,
                status=item.status,
                truth_version=item.truth_version,
                evidence_ids=item.truth_evidence_ids,
                last_verified_at=item.last_verified_at,
            )
            for item in facts.payments
        ),
        order_ids=tuple(item.order_id for item in facts.orders),
        double_payment_open=facts.double_payment_open,
        orders_not_clear=facts.join_pending
        or any(item.open or item.needs_person for item in facts.orders)
        or any(item.order_id is None for item in facts.payments),
        asked_to_stop=signals.asked_to_stop,
        disputed=signals.disputed,
        message_waits=signals.says_paid
        or (contact.message_waits_for_person if contact is not None else False),
        contact_refusal=refusal,
        messages_sent=contact.messages_sent if contact is not None else 0,
        last_contact_at=contact.last_contact_at if contact is not None else None,
        promise=promise,
        rules_allow=options is not None and bool(options.allowed),
        guardrails=(
            (*options.guardrails, *(() if options.allowed else (options.product_would,)))
            if options is not None
            else ()
        ),
        case_open=case is not None and case.status not in TERMINAL_CASE_STATUS_VALUES,
    )


class StoredFacts:
    """Reads one purchase in one transaction of its own that cannot write."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        clock: Clock,
        contact_key: ContactKey | None,
        original_order: OriginalOrderRules | None,
        promise_hold: PromiseHold | None = None,
    ) -> None:
        self._sessions, self._clock, self._key = session_factory, clock, contact_key
        self._original_order, self._promise_hold = original_order, promise_hold

    async def load(
        self, account_id: str, purchase: PurchaseName, *, channel: RecoveryChannel | None
    ) -> GuardFacts:
        now = self._clock()
        async with self._sessions() as session:
            await read_only(session)
            purchase_id = await find_purchase_id(session, account_id=account_id, purchase=purchase)
            facts = await load_guard_facts(
                session,
                purchase_id=purchase_id,
                account_id=account_id,
                channel=channel,
                now=now,
                contact_key=self._key,
                original_order=self._original_order,
            )
        if self._promise_hold is None:
            return facts
        return replace(facts, promise=await self._promise_hold(purchase_id))
