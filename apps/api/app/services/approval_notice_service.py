"""Tells a person once that an approval waits, with a link that works once and only for these facts.

* One notice for one approval with one state of its evidence. The same question again finds it.
* The link opens the question. It decides nothing: the entry that uses it still asks for the login
  of the operator, so a forwarded or stolen notice approves nothing.
* As soon as the approval or any fact about it is another one, the link is dead for good.
* The text names an amount and a reason. No customer, no contact, no number of the shop (a shop may
  use an address as its number), no ID of Razorpay and no key.
* It goes out at most once. If nobody knows whether it arrived, it is not sent again: the question
  stands in the list of approvals anyway, and there a person sees that the notice is unclear.

There is no e-mail here. ``NoticeTransport`` is an interface, and the only one that exists keeps the
notices in memory. The table comes with the shared schema.
"""

import asyncio
import base64
import hashlib
import hmac
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final, Protocol
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import is_web_address
from app.db.models.recovery import RecoveryApproval, RecoveryApprovalStatus
from app.domain.exceptions.rules import ExceptionReason, exception_reasons
from app.services.exception_queue_service import load_current_step, today_reasons
from app.services.recovery_approval_service import (
    DEFAULT_APPROVAL_THRESHOLD_MINOR,
    ApprovalSubject,
    RecoveryApprovalDecision,
    RecoveryApprovalDecisionDisposition,
    approval_subject,
)

_PURPOSE: Final = b"reclaimrail.approval-notice.v1."
SHORTEST_KEY: Final = 32
# Longer than one call of a transport may take.
HOLD: Final = timedelta(minutes=2)
# After a clear "no" of the transport. Start values, not measured.
PAUSES: Final = (timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=30))


class NoticeState(StrEnum):
    WAITING = "waiting"
    SENDING = "sending"
    SENT = "sent"
    # It may have arrived. It is never sent a second time.
    UNCLEAR = "unclear"
    FAILED = "failed"
    # The question was decided through the link.
    USED = "used"
    # The approval or its facts are other ones now.
    ENDED = "ended"


# A link can still be opened in these. An unclear notice may be in the mailbox of the person.
OPEN_STATES: Final = frozenset(
    {NoticeState.WAITING, NoticeState.SENDING, NoticeState.SENT, NoticeState.UNCLEAR}
)


@dataclass(frozen=True, slots=True)
class Question:
    """One approval as it is now."""

    approval_id: UUID
    version: int
    waiting: bool
    # What the approval is bound to, and the same facts as they are now.
    approved_facts_sha256: str | None
    current_facts_sha256: str | None
    evidence_sha256: str
    amount_minor: int
    currency: str
    today_reasons: tuple[str, ...]
    exception_reasons: tuple[ExceptionReason, ...]
    expires_at: datetime
    subject: ApprovalSubject = ApprovalSubject()

    def can_be_answered(self, now: datetime) -> bool:
        return (
            self.waiting
            and now < self.expires_at
            and self.approved_facts_sha256 is not None
            and self.approved_facts_sha256 == self.current_facts_sha256
        )


async def load_question(
    session: AsyncSession,
    *,
    approval_id: UUID,
    now: datetime,
    limit_minor: int = DEFAULT_APPROVAL_THRESHOLD_MINOR,
) -> Question | None:
    """Read only. The decision itself checks everything again under its locks."""
    approval = await session.get(RecoveryApproval, approval_id, populate_existing=True)
    if approval is None:
        return None
    step = await load_current_step(session, action_id=approval.recovery_action_id, as_of=now)
    if step is None:
        return None
    return Question(
        approval_id=approval.id,
        version=approval.version,
        waiting=approval.status == RecoveryApprovalStatus.PENDING.value,
        approved_facts_sha256=approval.facts_sha256,
        current_facts_sha256=step.facts_sha256,
        evidence_sha256=step.evidence_sha256,
        amount_minor=approval.amount_minor,
        currency=approval.currency,
        today_reasons=today_reasons(approval),
        exception_reasons=exception_reasons(step.facts, limit_minor=limit_minor),
        expires_at=approval.expires_at,
        subject=approval_subject(approval),
    )


@dataclass(frozen=True, slots=True)
class Use:
    """What was decided through the link. The same answer again is no second use."""

    decision: RecoveryApprovalDecision
    reviewer_id: str
    used_at: datetime


@dataclass(frozen=True, slots=True)
class ApprovalNotice:
    notice_id: UUID
    approval_id: UUID
    approval_version: int
    evidence_sha256: str
    # Only the hash of the secret part of the link.
    token_sha256: str
    amount_minor: int
    currency: str
    reasons: tuple[str, ...]
    expires_at: datetime
    created_at: datetime
    state: NoticeState = NoticeState.WAITING
    tries: int = 0
    next_try_at: datetime | None = None
    claimed_until: datetime | None = None
    sent_at: datetime | None = None
    use: Use | None = None

    @property
    def key(self) -> tuple[UUID, int, str]:
        return self.approval_id, self.approval_version, self.evidence_sha256

    def asks(self, question: Question | None, now: datetime) -> bool:
        """The notice still belongs to exactly this question."""
        return (
            question is not None
            and self.key == (question.approval_id, question.version, question.evidence_sha256)
            and question.can_be_answered(now)
        )

    def due(self, now: datetime) -> bool:
        if self.state is NoticeState.WAITING:
            return self.next_try_at is None or now >= self.next_try_at
        return (
            self.state is NoticeState.SENDING
            and self.claimed_until is not None
            and now >= self.claimed_until
        )


class NoticeStore(Protocol):
    async def add(self, notice: ApprovalNotice) -> ApprovalNotice:
        """Keep it, or give back the one with the same ``key`` that did not end. At most one of
        them exists: a unique index over the key, without the ended ones."""
        ...

    async def of_approval(self, approval_id: UUID) -> Sequence[ApprovalNotice]: ...

    async def find(self, token_sha256: str) -> ApprovalNotice | None: ...

    async def due(self, now: datetime, *, at_most: int) -> Sequence[ApprovalNotice]: ...

    def locked(self, notice_id: UUID) -> AbstractAsyncContextManager["LockedNotice"]:
        """One worker at a time, in a short transaction of its own.

        The notice is read fresh under the lock. When the block ends without an error, what was
        saved is committed. Nothing else is read, decided or sent inside, so no other lock and no
        second connection is ever waited for.
        """
        ...


class LockedNotice(Protocol):
    @property
    def notice(self) -> ApprovalNotice: ...

    def save(self, notice: ApprovalNotice) -> None: ...


@dataclass
class _Held:
    notice: ApprovalNotice

    def save(self, notice: ApprovalNotice) -> None:
        self.notice = notice


@dataclass
class NoticesInMemory:
    notices: dict[UUID, ApprovalNotice] = field(default_factory=dict)
    locks: dict[UUID, asyncio.Lock] = field(default_factory=dict)

    async def add(self, notice: ApprovalNotice) -> ApprovalNotice:
        for known in self.notices.values():
            if known.key == notice.key and known.state is not NoticeState.ENDED:
                return known
        self.notices[notice.notice_id] = notice
        return notice

    async def of_approval(self, approval_id: UUID) -> Sequence[ApprovalNotice]:
        return [item for item in self.notices.values() if item.approval_id == approval_id]

    async def find(self, token_sha256: str) -> ApprovalNotice | None:
        found = (item for item in self.notices.values() if item.token_sha256 == token_sha256)
        return next(found, None)

    async def due(self, now: datetime, *, at_most: int) -> Sequence[ApprovalNotice]:
        return [item for item in self.notices.values() if item.due(now)][:at_most]

    @asynccontextmanager
    async def locked(self, notice_id: UUID) -> AsyncIterator[LockedNotice]:
        async with self.locks.setdefault(notice_id, asyncio.Lock()):
            held = _Held(self.notices[notice_id])
            yield held
            self.notices[notice_id] = held.notice


# --- The link and the text. --------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class NoticeRules:
    # Not the key of anything else: another purpose, another key.
    key: str = field(repr=False)
    # The page of the operator, without a query or a fragment.
    page_url: str

    def __post_init__(self) -> None:
        if len(self.key) < SHORTEST_KEY:
            raise ValueError(f"The key for notices needs at least {SHORTEST_KEY} characters")
        # The rule of the settings itself, so that what they accept is never refused here.
        if not is_web_address(self.page_url, path_allowed=True):
            raise ValueError("The page for approvals needs a plain https address")

    def token(self, notice_id: UUID) -> str:
        """The same notice always has the same secret, so only its hash is stored."""
        digest = hmac.new(self.key.encode(), _PURPOSE + notice_id.bytes, hashlib.sha256).digest()
        return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()

    def link(self, notice_id: UUID) -> str:
        """The secret stands behind "#", so a browser sends it to no server and into no log."""
        return f"{self.page_url}#{self.token(notice_id)}"


def token_sha256(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class NoticeMessage:
    """Everything a transport gets. The address of the person is the transport's own setting."""

    notice_id: UUID
    subject: str
    text: str = field(repr=False)


_WORDS: Final = {
    "amount_threshold": "the amount is large",
    "uncertain_failure": "the first payment may still arrive",
    ExceptionReason.POSSIBLE_DOUBLE_PAYMENT.value: "money may have arrived already",
    ExceptionReason.CONFLICTING_EVIDENCE.value: "the records of a payment do not agree",
    ExceptionReason.DISPUTE.value: "a payment is disputed",
    ExceptionReason.CUSTOMER_MESSAGE_OPEN.value: "a message of the customer is not read yet",
    ExceptionReason.EVIDENCE_INCOMPLETE.value: "something is not known yet",
}


def write_message(notice: ApprovalNotice, rules: NoticeRules) -> NoticeMessage:
    # A reason without words of ours is not repeated: nobody checked what it says.
    reasons = list(dict.fromkeys(_WORDS[item] for item in notice.reasons if item in _WORDS))
    # Only the rupee is written with two decimals here. Another currency is named without a number.
    rupees = f"over INR {notice.amount_minor / 100:,.2f}"
    amount = rupees if notice.currency == "INR" else f"in {notice.currency}"
    return NoticeMessage(
        notice_id=notice.notice_id,
        subject="ReclaimRail: one approval waits for you",
        text=(
            f"A recovery step {amount} waits.\n"
            f"Why you are asked: {'; '.join(reasons) or 'the rules ask for a person'}.\n"
            f"Until: {notice.expires_at:%d %B %Y, %H:%M} {notice.expires_at.tzname()}.\n"
            f"Look at the facts and decide: {rules.link(notice.notice_id)}\n"
            "The link works once, and only while the facts are the same. You need your login."
        ),
    )


# --- Making and sending. -----------------------------------------------------------------------


async def prepare_notice(
    store: NoticeStore,
    approval_id: UUID,
    *,
    ask: "QuestionReader",
    rules: NoticeRules,
    now: datetime,
) -> ApprovalNotice | None:
    """One notice for this question. Older ones about the same approval end. None: nothing asks.

    The older ones are listed before the question is read. So a slow worker never ends a notice
    that is newer than what it knows. If it adds an old one, that one ends before it is sent.
    """
    others = await store.of_approval(approval_id)
    question = await ask(approval_id)
    for other in others:
        if other.state in OPEN_STATES and not other.asks(question, now):
            await _end(store, other.notice_id)
    if question is None or not question.can_be_answered(now):
        return None
    notice_id = uuid4()
    return await store.add(
        ApprovalNotice(
            notice_id=notice_id,
            approval_id=question.approval_id,
            approval_version=question.version,
            evidence_sha256=question.evidence_sha256,
            token_sha256=token_sha256(rules.token(notice_id)),
            amount_minor=question.amount_minor,
            currency=question.currency,
            reasons=(*question.today_reasons, *(r.value for r in question.exception_reasons)),
            expires_at=question.expires_at,
            created_at=now,
        )
    )


async def _end(store: NoticeStore, notice_id: UUID) -> None:
    """Its approval, version and evidence never change, so once it is wrong it stays wrong."""
    async with store.locked(notice_id) as held:
        if held.notice.state in OPEN_STATES:
            held.save(_over(held.notice))


def _over(notice: ApprovalNotice) -> ApprovalNotice:
    return replace(notice, state=NoticeState.ENDED, next_try_at=None, claimed_until=None)


class Delivered(StrEnum):
    ACCEPTED = "accepted"
    # Certainly not taken. It may be tried again.
    REFUSED = "refused"
    # No answer, or one that says nothing.
    UNCLEAR = "unclear"


class NoticeTransport(Protocol):
    async def send(self, message: NoticeMessage) -> Delivered: ...


@dataclass
class SimulatedTransport:
    """Keeps the notices in memory. Nothing leaves this computer."""

    answers: list[Delivered | Exception] = field(default_factory=list)
    messages: list[NoticeMessage] = field(default_factory=list)

    async def send(self, message: NoticeMessage) -> Delivered:
        answer = self.answers.pop(0) if self.answers else Delivered.ACCEPTED
        if answer is not Delivered.REFUSED:
            self.messages.append(message)
        if isinstance(answer, Exception):
            raise answer
        return answer


class QuestionReader(Protocol):
    async def __call__(self, approval_id: UUID) -> Question | None:
        """The approval as it is now: ``load_question`` in a session of its own."""
        ...


async def send_due_notices(
    store: NoticeStore,
    *,
    transport: NoticeTransport,
    ask: QuestionReader,
    rules: NoticeRules,
    clock: Callable[[], datetime],
    at_most: int = 20,
) -> dict[NoticeState, int]:
    """One try for each notice that is due. Says how many ended this round in which state."""
    seen: dict[NoticeState, int] = {}
    for notice in await store.due(clock(), at_most=at_most):
        state = await _send_one(
            store,
            notice.notice_id,
            notice.approval_id,
            transport=transport,
            ask=ask,
            rules=rules,
            clock=clock,
        )
        if state is not None:
            seen[state] = seen.get(state, 0) + 1
    return seen


async def _send_one(
    store: NoticeStore,
    notice_id: UUID,
    approval_id: UUID,
    *,
    transport: NoticeTransport,
    ask: QuestionReader,
    rules: NoticeRules,
    clock: Callable[[], datetime],
) -> NoticeState | None:
    # Read before the lock. A change after this line is found when somebody opens the link.
    question = await ask(approval_id)
    async with store.locked(notice_id) as held:
        notice, now = held.notice, clock()
        if not notice.due(now):
            return None
        if notice.state is NoticeState.SENDING:
            # The worker before us stopped in the middle. Nobody knows whether it was sent.
            held.save(replace(notice, state=NoticeState.UNCLEAR, claimed_until=None))
            return NoticeState.UNCLEAR
        # With a key that was changed since, this link would open nothing. A new notice follows.
        same_key = token_sha256(rules.token(notice_id)) == notice.token_sha256
        if not same_key or not notice.asks(question, now):
            held.save(_over(notice))
            return NoticeState.ENDED
        claimed_until = now + HOLD
        notice = replace(
            notice,
            state=NoticeState.SENDING,
            tries=notice.tries + 1,
            next_try_at=None,
            claimed_until=claimed_until,
        )
        held.save(notice)
    # The claim is stored before the notice leaves, and no lock is held while it does.
    try:
        answer = await transport.send(write_message(notice, rules))
    except Exception:
        # A connection can break after the notice was taken.
        answer = Delivered.UNCLEAR
    async with store.locked(notice_id) as held:
        notice, now = held.notice, clock()
        if notice.state is not NoticeState.SENDING or notice.claimed_until != claimed_until:
            # It was used, it ended, or its time ran out while we waited for the transport.
            return notice.state
        if answer is Delivered.ACCEPTED:
            notice = replace(notice, state=NoticeState.SENT, sent_at=now)
        elif answer is Delivered.UNCLEAR:
            notice = replace(notice, state=NoticeState.UNCLEAR)
        elif notice.tries > len(PAUSES):
            notice = replace(notice, state=NoticeState.FAILED)
        else:
            notice = replace(
                notice, state=NoticeState.WAITING, next_try_at=now + PAUSES[notice.tries - 1]
            )
        held.save(replace(notice, claimed_until=None))
        return notice.state


# --- The link. ---------------------------------------------------------------------------------


class LinkAnswer(StrEnum):
    OPEN = "open"
    # Decided now, and the link is used up.
    TAKEN = "taken"
    # The same person gave the same answer before.
    TAKEN_BEFORE = "taken_before"
    ALREADY_USED = "already_used"
    # Unknown, or the facts changed. The page points to the list of approvals.
    NOT_VALID = "not_valid"


@dataclass(frozen=True, slots=True)
class OpenedLink:
    answer: LinkAnswer
    # The facts to show, and the version the decision has to name.
    question: Question | None = None


async def open_link(
    store: NoticeStore, token: str, *, ask: QuestionReader, now: datetime
) -> OpenedLink:
    """Show the question. Looking uses nothing up: programs open links before people do."""
    notice = await store.find(token_sha256(token))
    if notice is None:
        return OpenedLink(LinkAnswer.NOT_VALID)
    if notice.state is NoticeState.USED:
        return OpenedLink(LinkAnswer.ALREADY_USED)
    question = await ask(notice.approval_id)
    if notice.state not in OPEN_STATES or not notice.asks(question, now):
        await _end(store, notice.notice_id)
        return OpenedLink(LinkAnswer.NOT_VALID)
    return OpenedLink(LinkAnswer.OPEN, question)


class Decide(Protocol):
    async def __call__(self, question: Question) -> RecoveryApprovalDecisionDisposition:
        """Call ``decide_recovery_approval`` with ``question.version`` and commit."""
        ...


async def take_link(
    store: NoticeStore,
    token: str,
    *,
    decision: RecoveryApprovalDecision,
    reviewer_id: str,
    ask: QuestionReader,
    decide: Decide,
    now: datetime,
) -> OpenedLink:
    """Decide once through the link. It gives no permission: the caller checked the login before.

    The approval itself makes the link single-use. It is decided first, under its own locks and only
    for the version of this notice, so of two people at once one gets a conflict. The use is noted
    afterwards. If that is lost, the link is dead all the same, because the approval has another
    version. If ``decide`` raises, nothing was decided and the link is not used up.
    """
    if not reviewer_id.strip():
        raise ValueError("A decision needs the person who made it")
    notice = await store.find(token_sha256(token))
    if notice is None:
        return OpenedLink(LinkAnswer.NOT_VALID)
    if notice.use is not None:
        same = (notice.use.decision, notice.use.reviewer_id) == (decision, reviewer_id)
        return OpenedLink(LinkAnswer.TAKEN_BEFORE if same else LinkAnswer.ALREADY_USED)
    question = await ask(notice.approval_id)
    if question is None or notice.state not in OPEN_STATES or not notice.asks(question, now):
        await _end(store, notice.notice_id)
        return OpenedLink(LinkAnswer.NOT_VALID)
    outcome = await decide(question)
    if outcome is RecoveryApprovalDecisionDisposition.ALREADY_DECIDED:
        return OpenedLink(LinkAnswer.TAKEN_BEFORE)
    if outcome is not RecoveryApprovalDecisionDisposition.DECIDED:
        # It expired, or its last check found other facts. Nobody approved anything.
        await _end(store, notice.notice_id)
        return OpenedLink(LinkAnswer.NOT_VALID)
    async with store.locked(notice.notice_id) as held:
        held.save(
            replace(
                held.notice,
                state=NoticeState.USED,
                use=Use(decision, reviewer_id, now),
                next_try_at=None,
                claimed_until=None,
            )
        )
    return OpenedLink(LinkAnswer.TAKEN, question)
