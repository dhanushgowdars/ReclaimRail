"""One notice for one waiting approval, bound to its facts (AR-16, T-39). Nothing is sent."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from app.domain.exceptions.rules import ExceptionReason
from app.services.approval_notice_service import (
    HOLD,
    PAUSES,
    ApprovalNotice,
    Delivered,
    LinkAnswer,
    NoticeRules,
    NoticesInMemory,
    NoticeState,
    OpenedLink,
    Question,
    SimulatedTransport,
    open_link,
    prepare_notice,
    send_due_notices,
    take_link,
    write_message,
)
from app.services.recovery_approval_service import (
    RecoveryApprovalConflictError,
    RecoveryApprovalDecision,
)
from app.services.recovery_approval_service import (
    RecoveryApprovalDecisionDisposition as Disposition,
)

NOW = datetime(2026, 12, 28, 10, tzinfo=UTC)
RULES = NoticeRules(key="n" * 40, page_url="https://ops.example/approvals")
APPROVE, REJECT = RecoveryApprovalDecision.APPROVE, RecoveryApprovalDecision.REJECT


@dataclass
class Desk:
    question: Question | None
    store: NoticesInMemory = field(default_factory=NoticesInMemory)
    transport: SimulatedTransport = field(default_factory=SimulatedTransport)
    now: datetime = NOW
    # The approval as ``decide_recovery_approval`` treats it: one decision for one version.
    fails: Exception | None = None
    ends_as: Disposition = Disposition.DECIDED

    async def decide(self, question: Question) -> Disposition:
        await asyncio.sleep(0)
        if self.fails is not None:
            raise self.fails
        current = self.question
        if current is None or not current.waiting or current.version != question.version:
            raise RecoveryApprovalConflictError("decided before")
        self.question = replace(current, waiting=False, version=current.version + 1)
        return self.ends_as

    async def ask(self, approval_id: UUID) -> Question | None:
        found = self.question
        return found if found is not None and found.approval_id == approval_id else None

    async def prepare(self) -> ApprovalNotice | None:
        assert self.question is not None
        return await prepare_notice(
            self.store, self.question.approval_id, ask=self.ask, rules=RULES, now=self.now
        )

    async def send(self, rules: NoticeRules = RULES) -> dict[NoticeState, int]:
        return await send_due_notices(
            self.store,
            transport=self.transport,
            ask=self.ask,
            rules=rules,
            clock=lambda: self.now,
        )

    async def open(self, token: str) -> OpenedLink:
        return await open_link(self.store, token, ask=self.ask, now=self.now)

    async def take(
        self, token: str, decision: RecoveryApprovalDecision = APPROVE, who: str = "asha"
    ) -> OpenedLink:
        return await take_link(
            self.store,
            token,
            decision=decision,
            reviewer_id=who,
            ask=self.ask,
            decide=self.decide,
            now=self.now,
        )

    def only(self) -> ApprovalNotice:
        (notice,) = self.store.notices.values()
        return notice


def a_question(**changes: object) -> Question:
    values: dict[str, object] = {
        "approval_id": uuid4(),
        "version": 0,
        "waiting": True,
        "approved_facts_sha256": "a" * 64,
        "current_facts_sha256": "a" * 64,
        "evidence_sha256": "e" * 64,
        "amount_minor": 1_250_000,
        "currency": "INR",
        "today_reasons": ("amount_threshold",),
        "exception_reasons": (ExceptionReason.AMOUNT_ABOVE_LIMIT,),
        "expires_at": NOW + timedelta(hours=24),
    }
    return Question(**(values | changes))  # type: ignore[arg-type]


@pytest.fixture
def desk() -> Desk:
    return Desk(a_question())


async def sent(desk: Desk) -> str:
    notice = await desk.prepare()
    assert notice is not None
    await desk.send()
    return RULES.token(notice.notice_id)


@pytest.mark.asyncio
async def test_the_same_question_makes_one_notice_and_it_is_sent_once(desk: Desk) -> None:
    notices = [await desk.prepare() for _ in range(4)]
    assert len({notice.notice_id for notice in notices if notice is not None}) == 1
    rounds = await asyncio.gather(*(desk.send() for _ in range(6)))
    assert sum(each.get(NoticeState.SENT, 0) for each in rounds) == 1
    desk.now += timedelta(hours=2)
    assert await desk.send() == {}
    assert len(desk.transport.messages) == 1
    assert await desk.prepare() == desk.only()


@pytest.mark.asyncio
async def test_the_notice_holds_no_id_no_contact_and_no_key(desk: Desk) -> None:
    assert desk.question is not None
    # A reason that is not one of our own words is never repeated.
    desk.question = replace(desk.question, today_reasons=("call +919999999999", "amount_threshold"))
    token = await sent(desk)
    (message,) = desk.transport.messages
    assert "INR 12,500.00" in message.text and "the amount is large" in message.text
    assert f"https://ops.example/approvals#{token}" in message.text
    for secret in (str(desk.question.approval_id), RULES.key, "9999", "e" * 64, "a" * 64):
        assert secret not in message.text + message.subject
    assert token not in repr(message) and token not in repr(desk.only())
    assert RULES.key not in repr(RULES)
    assert set(ApprovalNotice.__dataclass_fields__).isdisjoint({"token", "contact", "address"})


@pytest.mark.asyncio
async def test_looking_uses_nothing_up_and_a_decision_uses_the_link(desk: Desk) -> None:
    token = await sent(desk)
    for _ in range(3):
        opened = await desk.open(token)
        assert (opened.answer, opened.question) == (LinkAnswer.OPEN, desk.question)
    taken = await desk.take(token)
    assert taken.answer is LinkAnswer.TAKEN
    # The page asked twice. The same answer of the same person is no second decision.
    assert (await desk.take(token)).answer is LinkAnswer.TAKEN_BEFORE
    assert (await desk.take(token, REJECT)).answer is LinkAnswer.ALREADY_USED
    assert (await desk.take(token, who="ravi")).answer is LinkAnswer.ALREADY_USED
    assert (await desk.open(token)).answer is LinkAnswer.ALREADY_USED


@pytest.mark.asyncio
async def test_two_people_at_the_same_moment_make_one_decision(desk: Desk) -> None:
    token = await sent(desk)
    answers = await asyncio.gather(
        *(desk.take(token, who=f"person-{n}") for n in range(8)), return_exceptions=True
    )
    taken = [item for item in answers if isinstance(item, OpenedLink)]
    assert [item.answer for item in taken] == [LinkAnswer.TAKEN]
    assert sum(isinstance(item, RecoveryApprovalConflictError) for item in answers) == 7


CHANGES: dict[str, Callable[[Question], Question | None]] = {
    "a fact of the approval": lambda q: replace(q, current_facts_sha256="b" * 64),
    "a fact beside it": lambda q: replace(q, evidence_sha256="f" * 64),
    "decided elsewhere": lambda q: replace(q, waiting=False, version=1),
    "another version": lambda q: replace(q, version=1),
    "no facts recorded": lambda q: replace(q, approved_facts_sha256=None),
    "gone": lambda _: None,
}


@pytest.mark.asyncio
@pytest.mark.parametrize("what", CHANGES)
async def test_the_link_is_dead_for_good_once_anything_changed(desk: Desk, what: str) -> None:
    token, before = await sent(desk), desk.question
    assert before is not None
    desk.question = CHANGES[what](before)
    assert (await desk.take(token)).answer is LinkAnswer.NOT_VALID
    # Also when the facts are the old ones again: the person has seen something else meanwhile.
    desk.question = before
    assert (await desk.open(token)).answer is LinkAnswer.NOT_VALID
    assert (await desk.take(token)).answer is LinkAnswer.NOT_VALID
    assert desk.only().state is NoticeState.ENDED and desk.only().use is None


@pytest.mark.asyncio
async def test_opening_alone_finds_the_change_too(desk: Desk) -> None:
    token = await sent(desk)
    assert desk.question is not None
    desk.question = replace(desk.question, evidence_sha256="f" * 64)
    assert (await desk.open(token)).answer is LinkAnswer.NOT_VALID
    assert desk.only().state is NoticeState.ENDED


@pytest.mark.asyncio
async def test_the_end_of_the_approval_is_the_end_of_the_link(desk: Desk) -> None:
    token = await sent(desk)
    desk.now = NOW + timedelta(hours=24)
    assert (await desk.take(token)).answer is LinkAnswer.NOT_VALID
    assert await desk.prepare() is None


@pytest.mark.asyncio
async def test_changed_facts_stop_a_notice_that_did_not_leave_yet(desk: Desk) -> None:
    await desk.prepare()
    assert desk.question is not None
    desk.question = replace(desk.question, current_facts_sha256="b" * 64)
    assert await desk.send() == {NoticeState.ENDED: 1}
    assert desk.transport.messages == []


@pytest.mark.asyncio
async def test_new_evidence_for_a_waiting_approval_makes_a_new_notice(desk: Desk) -> None:
    first = await sent(desk)
    assert desk.question is not None
    desk.question = replace(desk.question, evidence_sha256="f" * 64)
    second = await sent(desk)
    assert second != first and len(desk.transport.messages) == 2
    assert (await desk.open(first)).answer is LinkAnswer.NOT_VALID
    assert (await desk.take(second)).answer is LinkAnswer.TAKEN


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [Delivered.UNCLEAR, TimeoutError("no answer")])
async def test_a_notice_that_may_have_arrived_is_never_sent_again(
    desk: Desk, answer: Delivered | Exception
) -> None:
    desk.transport.answers = [answer]
    token = await sent(desk)
    assert desk.only().state is NoticeState.UNCLEAR
    desk.now += timedelta(hours=3)
    await desk.send()
    assert len(desk.transport.messages) == 1
    assert (await desk.take(token)).answer is LinkAnswer.TAKEN, "it may be in the mailbox"


@pytest.mark.asyncio
async def test_a_clear_no_is_repeated_a_few_times_only(desk: Desk) -> None:
    desk.transport.answers = [Delivered.REFUSED] * 9
    await desk.prepare()
    for pause in (*PAUSES, timedelta(hours=1)):
        assert len(await desk.send()) == 1
        desk.now += pause - timedelta(seconds=1)
        assert await desk.send() == {}
        desk.now += timedelta(seconds=1)
    assert (desk.only().state, desk.only().tries) == (NoticeState.FAILED, len(PAUSES) + 1)
    assert desk.transport.messages == []


@pytest.mark.asyncio
async def test_a_crash_in_the_middle_leaves_it_unclear(desk: Desk) -> None:
    await desk.prepare()

    class Dies(SimulatedTransport):
        async def send(self, message: object) -> Delivered:
            raise asyncio.CancelledError

    whole, desk.transport = desk.transport, Dies()
    with pytest.raises(asyncio.CancelledError):
        await desk.send()
    desk.transport = whole
    assert await desk.send() == {}
    desk.now += HOLD
    assert await desk.send() == {NoticeState.UNCLEAR: 1}
    assert whole.messages == []


@pytest.mark.asyncio
async def test_a_decision_while_it_is_being_sent_stays(desk: Desk) -> None:
    notice = await desk.prepare()
    assert notice is not None
    take: Callable[[], Awaitable[OpenedLink]] = lambda: desk.take(RULES.token(notice.notice_id))  # noqa: E731

    class Slow(SimulatedTransport):
        async def send(self, message: object) -> Delivered:
            assert (await take()).answer is LinkAnswer.TAKEN
            return Delivered.ACCEPTED

    desk.transport = Slow()
    await desk.send()
    assert desk.only().state is NoticeState.USED


@pytest.mark.asyncio
async def test_a_changed_key_sends_no_link_that_opens_nothing(desk: Desk) -> None:
    await desk.prepare()
    other = replace(RULES, key="o" * 40)
    assert await desk.send(other) == {NoticeState.ENDED: 1}
    assert desk.transport.messages == []
    # The question is not lost: a new notice follows.
    again = await desk.prepare()
    assert again is not None and again.state is NoticeState.WAITING


@pytest.mark.asyncio
async def test_a_failed_decision_does_not_use_the_link_up(desk: Desk) -> None:
    token = await sent(desk)
    desk.fails = RecoveryApprovalConflictError("not possible right now")
    with pytest.raises(RecoveryApprovalConflictError):
        await desk.take(token)
    assert (await desk.open(token)).answer is LinkAnswer.OPEN
    desk.fails = None
    assert (await desk.take(token)).answer is LinkAnswer.TAKEN


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", [Disposition.EXPIRED, Disposition.INVALIDATED])
async def test_a_refused_approval_is_never_noted_as_approved(
    desk: Desk, outcome: Disposition
) -> None:
    token = await sent(desk)
    desk.ends_as = outcome
    assert (await desk.take(token)).answer is LinkAnswer.NOT_VALID
    assert desk.only().use is None and desk.only().state is NoticeState.ENDED


@pytest.mark.asyncio
async def test_a_lost_note_of_the_use_opens_nothing(desk: Desk) -> None:
    token = await sent(desk)
    assert desk.question is not None
    await desk.decide(desk.question)  # Decided, and then the process died.
    assert (await desk.take(token)).answer is LinkAnswer.NOT_VALID


@pytest.mark.asyncio
async def test_facts_that_come_back_get_a_new_notice(desk: Desk) -> None:
    first, before = await sent(desk), desk.question
    assert before is not None
    desk.question = replace(before, evidence_sha256="f" * 64)
    second = await sent(desk)
    desk.question = before
    third = await sent(desk)
    assert len({first, second, third}) == 3
    answers = [(await desk.open(token)).answer for token in (first, second, third)]
    assert answers == [LinkAnswer.NOT_VALID, LinkAnswer.NOT_VALID, LinkAnswer.OPEN]


@pytest.mark.asyncio
async def test_a_slow_worker_does_not_end_the_newer_notice(desk: Desk) -> None:
    assert desk.question is not None
    old, new = desk.question, replace(desk.question, evidence_sha256="f" * 64)
    newer: list[str] = []

    async def slow(_: UUID) -> Question | None:
        desk.question = new
        newer.append(await sent(desk))
        return old

    await prepare_notice(desk.store, old.approval_id, ask=slow, rules=RULES, now=NOW)
    assert (await desk.open(newer[0])).answer is LinkAnswer.OPEN
    assert await desk.send() == {NoticeState.ENDED: 1}, "the old one never leaves"
    assert len(desk.transport.messages) == 1


@pytest.mark.asyncio
async def test_an_unknown_link_says_nothing_and_a_decision_needs_a_person(desk: Desk) -> None:
    token = await sent(desk)
    assert await desk.open("x" * 43) == OpenedLink(LinkAnswer.NOT_VALID)
    assert await desk.take("x" * 43) == OpenedLink(LinkAnswer.NOT_VALID)
    with pytest.raises(ValueError, match="person"):
        await desk.take(token, who="  ")


@pytest.mark.parametrize(
    "changes",
    [
        {"key": "short"},
        {"page_url": "http://ops.example/approvals"},
        {"page_url": "https://ops.example/approvals?token="},
        {"page_url": "https://user@ops.example"},
        {"page_url": "http://localhost.evil.example/approvals"},
        {"page_url": "http://127.0.0.1.evil.example"},
        {"page_url": "https://"},
        {"page_url": "https://ops.example/#x"},
    ],
)
def test_an_unsafe_page_or_key_is_refused(changes: dict[str, str]) -> None:
    with pytest.raises(ValueError) as problem:
        replace(RULES, **changes)
    assert "short" not in str(problem.value)


def test_a_notice_without_known_words_still_says_why() -> None:
    notice = ApprovalNotice(uuid4(), uuid4(), 0, "e" * 64, "t" * 64, 100, "INR", ("x",), NOW, NOW)
    assert "the rules ask for a person" in write_message(notice, RULES).text
    yen = write_message(replace(notice, currency="JPY", amount_minor=12_500), RULES).text
    assert "in JPY" in yen and "125" not in yen
