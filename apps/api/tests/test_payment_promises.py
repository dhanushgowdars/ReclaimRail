"""A day a customer named for paying: which day it is, when it counts, what it holds back.

The readings are written by hand. No model is called, and nothing here says how good one is.
"""

import asyncio
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from app.domain.customer_messages.ai_modes import AIMode, AIPart, PartMode
from app.domain.customer_messages.baseline import read_by_rules
from app.domain.customer_messages.claims import (
    Certainty,
    ClaimKind,
    CustomerClaim,
    MessageReading,
    PaymentFact,
    ReadingOutcome,
)
from app.domain.promises.dates import DateProblem, named_day
from app.domain.promises.promise import (
    LOOK_AGAIN_AFTER,
    PaymentAnswer,
    Promise,
    PromiseReason,
    PromiseState,
    PurchaseSignals,
    ReadingAnswer,
    agreement,
)
from app.domain.recovery.contracts import PaymentTruthState
from app.services.customer_message_ai_modes import AIModes, ModesInMemory
from app.services.payment_promise_service import (
    ROUNDS,
    PaymentPromises,
    PromiseConflictError,
    PromiseMessage,
    PromisesInMemory,
    UnknownPromiseError,
    answer_from,
)

KOLKATA = "Asia/Kolkata"
# A Monday, 11:30 in Kolkata.
SENT = datetime(2026, 12, 28, 6, 0, tzinfo=UTC)
PURCHASE = UUID(int=7)
SHOP = "acc_promise"


def day_of(text: str, *, promise: str | None = None, sent_at: datetime = SENT) -> object:
    words = promise or text
    start = text.index(words)
    found = named_day(text, start=start, end=start + len(words), sent_at=sent_at, timezone=KOLKATA)
    return found.day or found.problem


# --- Which day. --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "day"),
    [
        ("I will pay tomorrow", date(2026, 12, 29)),
        ("kal kar dunga", date(2026, 12, 29)),
        ("कल भुगतान कर दूंगा", date(2026, 12, 29)),
        ("parso pakka", date(2026, 12, 30)),
        ("will pay on Friday", date(2027, 1, 1)),
        ("shaniwar ko karunga", date(2027, 1, 2)),
        ("5 tarikh ko dunga", date(2027, 1, 5)),
        ("१ तारीख को दूंगा", date(2027, 1, 1)),
        ("I'll pay on 31st", date(2026, 12, 31)),
        ("15 jan ko", date(2027, 1, 15)),
        ("January 5th", date(2027, 1, 5)),
        ("13/01/2027", date(2027, 1, 13)),
        ("2027-01-05", date(2027, 1, 5)),
        ("in 3 days", date(2026, 12, 31)),
        ("teen din baad", date(2026, 12, 31)),
        ("in two weeks", date(2027, 1, 11)),
        ("exactly a week from today", date(2027, 1, 4)),
        ("aaj se 5 din baad", date(2027, 1, 2)),
        ("aath din baad", date(2027, 1, 5)),
        ("jumme ko", date(2027, 1, 1)),
        ("kal badhiya", date(2026, 12, 29)),
        ("last day of the month", date(2026, 12, 31)),
        ("agle mahine ki 7 ko", date(2027, 1, 7)),
        ("पंद्रह तारीख तक", date(2027, 1, 15)),
        ("today evening", date(2026, 12, 28)),
        ("Rs 500 by 6 pm tomorrow", date(2026, 12, 29)),
    ],
)
def test_one_certain_day_is_found(text: str, day: date) -> None:
    assert day_of(text) == day


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("I'll pay next week", DateProblem.NOT_CERTAIN),
        ("after the 5th", DateProblem.NOT_CERTAIN),
        ("5 ke baad", DateProblem.NOT_CERTAIN),
        ("2-3 din me", DateProblem.NOT_CERTAIN),
        ("month end tak", DateProblem.NOT_CERTAIN),
        # The 5th of January here, the 1st of May elsewhere.
        ("on 5/1", DateProblem.NOT_CERTAIN),
        # It is Monday the 28th: today, or a week or a month from now.
        ("on monday", DateProblem.NOT_CERTAIN),
        ("on 28th", DateProblem.NOT_CERTAIN),
        ("tomorrow or on friday", DateProblem.SEVERAL_DAYS),
        ("on 30 feb", DateProblem.IMPOSSIBLE),
        ("I will pay soon", DateProblem.NO_DAY),
        ("I will pay", DateProblem.NO_DAY),
        ("If salary comes on 1st I will pay", DateProblem.NOT_CERTAIN),
        ("agar 1 tarikh ko salary aa gayi to kar dunga", DateProblem.NOT_CERTAIN),
        ("sometime between wed and fri", DateProblem.NOT_CERTAIN),
        ("friday or saturday", DateProblem.NOT_CERTAIN),
        ("clearing all dues in jan", DateProblem.NOT_CERTAIN),
        ("holi se pehle kar dunga", DateProblem.NOT_CERTAIN),
        ("aadha somvar ko de dunga baki baad me", DateProblem.NOT_CERTAIN),
        # A person may not mean the day by "sun".
        ("the sun is hot, will pay", DateProblem.NO_DAY),
    ],
)
def test_words_that_name_no_certain_day_give_none(text: str, problem: DateProblem) -> None:
    assert day_of(text) is problem


def test_the_day_may_stand_outside_the_copied_words() -> None:
    assert day_of("Salary comes on 1st. Will pay then", promise="Will pay then") == date(2027, 1, 1)


def test_a_day_that_is_ruled_out_or_over_does_not_disturb() -> None:
    text = "Can't pay today, will pay on 5th"
    assert day_of(text, promise="will pay on 5th") == date(2027, 1, 5)
    text = "It failed on 25 December, will pay on 5th"
    assert day_of(text, promise="will pay on 5th") == date(2027, 1, 5)


@pytest.mark.parametrize(
    ("text", "promise"),
    [
        ("It failed on Friday. Will pay again", "Will pay again"),
        ("kal fail ho gya tha, dobara kar dunga", "dobara kar dunga"),
    ],
)
def test_the_day_of_the_failure_is_not_the_day_for_paying(text: str, promise: str) -> None:
    assert day_of(text, promise=promise) is DateProblem.NO_DAY


def test_a_day_that_belongs_to_something_else_is_not_taken_for_the_promise() -> None:
    text = "Bank is closed on Friday. Will pay again"
    assert day_of(text, promise="Will pay again") is DateProblem.NOT_CERTAIN


@pytest.mark.parametrize(
    "text",
    [
        "after 5 jan",
        "15 january ke baad",
        "15 जनवरी के बाद",
        "after 15/01",
        "5 tareek ke baad",
        "friday ke baad",
        "kal ke baad",
        "after tomorrow",
        "from 5th onwards",
        "friday or later",
        "5 or 6 jan",
        "5-7 jan",
        "5 ya 7 tarikh",
        "around the 5th",
        "10 tarikh se 15 ke beech",
        "20 aur 25 ke beech",
        "20 se pehle",
        "1 january se kabhi bhi",
        # The 5th, or five o'clock.
        "will pay by 5",
        # Letters that only look like ours.
        "fıve days later",
    ],
)
def test_a_day_with_an_open_end_is_not_that_day(text: str) -> None:
    assert day_of(text) is DateProblem.NOT_CERTAIN


@pytest.mark.parametrize(
    "text", ["will pay by 5.30pm", "by 5 o'clock", "5 baje kar dunga", "by 5 in the evening"]
)
def test_a_time_without_a_day_goes_to_a_person(text: str) -> None:
    assert day_of(text) is DateProblem.NOT_CERTAIN


@pytest.mark.parametrize(
    ("text", "promise"),
    [
        ("I cannot pay on 5th", "pay on 5th"),
        ("will pay on 5th but only half", "will pay on 5th"),
        ("Only half of it. I will pay on 5th", "I will pay on 5th"),
        ("I will pay on 5th. Not sure though", "I will pay on 5th"),
        ("paisa mila to hi, kal kar dunga", "kal kar dunga"),
    ],
)
def test_copied_words_cannot_leave_out_the_not_beside_them(text: str, promise: str) -> None:
    assert day_of(text, promise=promise) is DateProblem.NOT_CERTAIN


@pytest.mark.parametrize("filler", ["\n", " ", "\n \t", "5 ", "5th ", "a ", "ko ", "kal ", "5-"])
def test_no_message_can_keep_a_worker_busy(filler: str) -> None:
    text = f"I will pay 5{(filler * 2000)[:1980]}x"
    begins = time.perf_counter()
    day_of(text)
    assert time.perf_counter() - begins < 1.5


@pytest.mark.parametrize("words", ["fri dunga ", "5th dunga, ", "fri ", "kal "])
def test_many_promises_in_many_readings_do_not_keep_a_worker_busy(words: str) -> None:
    text = (words * 2000)[:2000]
    claims = [(ClaimKind.PROMISE_TO_PAY, text[: 40 + number]) for number in range(20)]
    crowded = reading(text, None, *claims)
    begins = time.perf_counter()
    said = agreement(
        three(crowded), by_rules=crowded, text=text, sent_at=SENT, timezone="Asia/Kolkata"
    )
    assert time.perf_counter() - begins < 1
    assert said.reason is PromiseReason.NO_CERTAIN_DAY


def test_positions_stay_right_when_gaps_are_closed() -> None:
    text = "ok  \n\n   fine.\n\n I  will   pay \n on   Friday   thanks"
    words = "I  will   pay \n on   Friday"
    assert day_of(text, promise=words) == date(2027, 1, 1)


def test_a_correction_in_the_next_words_is_seen() -> None:
    text = "will pay on 1st. No wait, on 5th"
    assert day_of(text, promise="will pay on 1st") is DateProblem.SEVERAL_DAYS


def test_late_in_the_evening_tomorrow_is_counted_in_the_shops_time_zone() -> None:
    # 19:00 UTC on the 28th is already the 29th in Kolkata.
    late = datetime(2026, 12, 28, 19, 0, tzinfo=UTC)
    assert day_of("will pay tomorrow", sent_at=late) == date(2026, 12, 30)


# --- When it counts. ---------------------------------------------------------------------------


def reading(
    text: str,
    words: str | None = None,
    *others: tuple[ClaimKind, str],
    certainty: Certainty = Certainty.STATED,
    complete: bool = True,
) -> MessageReading:
    claims = [(ClaimKind.PROMISE_TO_PAY, words, certainty)] if words else []
    return MessageReading(
        outcome=ReadingOutcome.READ,
        complete=complete,
        claims=tuple(
            CustomerClaim(kind=kind, quote=quote, start=text.index(quote), certainty=sure)
            for kind, quote, sure in (
                *claims,
                *((kind, quote, Certainty.STATED) for kind, quote in others),
            )
        ),
    )


def three(item: MessageReading | None, *rest: MessageReading | None) -> list[ReadingAnswer]:
    readings = [item, *rest] if rest else [item] * 3
    return [
        ReadingAnswer(f"call-{number}", "stand_in", "v1", value)
        for number, value in enumerate(readings)
    ]


@dataclass
class Payments:
    """What the records say, set by the test."""

    now: PurchaseSignals = field(default_factory=PurchaseSignals)
    says: PaymentAnswer = PaymentAnswer.UNKNOWN
    asked: list[datetime] = field(default_factory=list)
    broken: bool = False
    # So that others get their turn in between, as with a real database.
    pause: float = 0
    since: list[datetime] = field(default_factory=list)

    async def signals(self, purchase_id: UUID) -> PurchaseSignals:
        if self.broken:
            raise ConnectionError("down")
        if self.pause:
            await asyncio.sleep(self.pause)
        return self.now

    async def ask(self, purchase_id: UUID, *, at: datetime) -> None:
        self.asked.append(at)

    async def answer(self, purchase_id: UUID, *, since: datetime) -> PaymentAnswer:
        self.since.append(since)
        return self.says


@dataclass
class Desk:
    payments: Payments = field(default_factory=Payments)
    store: PromisesInMemory = field(default_factory=PromisesInMemory)

    @property
    def service(self) -> PaymentPromises:
        return PaymentPromises(self.store, self.payments)

    async def say(
        self,
        text: str,
        answers: Sequence[ReadingAnswer] = (),
        *,
        # Live cannot be switched on. The tests of what it would do say so here.
        mode: AIMode = AIMode.LIVE,
        sent_at: datetime = SENT,
        message_id: UUID | None = None,
    ) -> Promise | None:
        return await self.service.consider(
            PromiseMessage(message_id or uuid4(), SHOP, PURCHASE, text, sent_at),
            by_rules=read_by_rules(text),
            answers=answers,
            mode=mode,
            now=sent_at + timedelta(minutes=1),
        )

    async def run(self, moment: datetime) -> dict[str, int]:
        return dict(await self.service.run_due(clock=lambda: moment))


@pytest.fixture
def desk() -> Desk:
    return Desk()


FIRST = "Salary comes on 1st, I will pay on 1st"
FIRST_WORDS = "I will pay on 1st"
# 1 January 2027, 09:00 in Kolkata.
OPENING = datetime(2027, 1, 1, 3, 30, tzinfo=UTC)


async def accepted(desk: Desk, **changes: datetime) -> Promise:
    promise = await desk.say(FIRST, three(reading(FIRST, FIRST_WORDS)), **changes)  # type: ignore[arg-type]
    assert promise is not None
    assert promise.state is PromiseState.WAITING
    return promise


async def confirm(desk: Desk, promise: Promise, *, day: date = date(2027, 1, 1)) -> Promise:
    return await desk.service.decide(
        promise.promise_id,
        account_id=SHOP,
        expected_version=promise.version,
        day=day,
        operator_id="asha",
        now=promise.sent_at + timedelta(minutes=2),
    )


@pytest.mark.asyncio
async def test_in_live_three_readings_that_agree_pause_contact_until_the_day(desk: Desk) -> None:
    promise = await accepted(desk)
    assert promise.reason is PromiseReason.READINGS_AGREE
    assert promise.day == date(2027, 1, 1)
    assert promise.due_at == OPENING
    assert promise.call_ids == ("call-0", "call-1", "call-2")
    hold = await desk.service.contact_hold(PURCHASE)
    assert hold is not None
    assert hold.until == OPENING


@pytest.mark.asyncio
async def test_the_same_day_in_other_words_is_agreement(desk: Desk) -> None:
    text = "I will pay on Friday"
    whole, part = reading(text, text), reading(text, "pay on Friday")
    promise = await desk.say(text, three(whole, part, whole))
    assert promise is not None
    assert promise.state is PromiseState.WAITING


UNSURE = reading(FIRST, FIRST_WORDS, certainty=Certainty.UNSURE)
SURE = reading(FIRST, FIRST_WORDS)


@pytest.mark.parametrize(
    ("answers", "reason"),
    [
        ([], PromiseReason.TOO_FEW_READINGS),
        (three(SURE, SURE), PromiseReason.TOO_FEW_READINGS),
        # One saved answer that is played three times is one answer.
        ([three(SURE)[0]] * 3, PromiseReason.TOO_FEW_READINGS),
        (three(SURE, SURE, None), PromiseReason.READING_FAILED),
        (three(SURE, SURE, reading(FIRST)), PromiseReason.READINGS_DIFFER),
        # Three readers that leave out what the rules see.
        (three(reading(FIRST)), PromiseReason.READINGS_DIFFER),
        (three(SURE, SURE, UNSURE), PromiseReason.READINGS_DIFFER),
        (three(UNSURE), PromiseReason.UNSURE),
        (three(reading(FIRST, FIRST_WORDS, complete=False)), PromiseReason.NOT_ALL_UNDERSTOOD),
        (
            [*three(SURE, SURE), ReadingAnswer("call-9", "another", "v1", SURE)],
            PromiseReason.READINGS_DIFFER,
        ),
    ],
)
@pytest.mark.asyncio
async def test_anything_less_than_agreement_waits_for_a_person(
    desk: Desk, answers: list[ReadingAnswer], reason: PromiseReason
) -> None:
    promise = await desk.say(FIRST, answers)
    assert promise is not None
    assert (promise.state, promise.reason) == (PromiseState.NEEDS_PERSON, reason)
    # The person sees the day that the readings name, and contact waits with them.
    assert promise.day == date(2027, 1, 1)
    hold = await desk.service.contact_hold(PURCHASE)
    assert hold is not None
    assert hold.until is None


@pytest.mark.asyncio
async def test_readings_that_name_two_days_wait_for_a_person(desk: Desk) -> None:
    text = "pay on 1st, pay on 5th"
    first, second = reading(text, "pay on 1st"), reading(text, "pay on 5th")
    promise = await desk.say(text, three(first, first, second))
    assert promise is not None
    assert promise.state is PromiseState.NEEDS_PERSON
    assert promise.day is None


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("I will pay next week", PromiseReason.NO_CERTAIN_DAY),
        ("I will pay on 15 March 2027", PromiseReason.TOO_FAR),
        ("I will pay on 20 December 2026", PromiseReason.DAY_IS_OVER),
    ],
)
@pytest.mark.asyncio
async def test_a_day_that_cannot_be_waited_for_goes_to_a_person(
    desk: Desk, text: str, reason: PromiseReason
) -> None:
    promise = await desk.say(text, three(reading(text, text)))
    assert promise is not None
    assert (promise.state, promise.reason) == (PromiseState.NEEDS_PERSON, reason)


@pytest.mark.asyncio
async def test_a_promise_without_a_day_changes_nothing(desk: Desk) -> None:
    text = "I will pay soon"
    assert await desk.say(text, three(reading(text, text))) is None
    assert await desk.service.contact_hold(PURCHASE) is None


@pytest.mark.asyncio
async def test_with_the_ai_off_a_person_confirms_the_day(desk: Desk) -> None:
    promise = await desk.say(FIRST)
    assert promise is not None
    assert promise.state is PromiseState.NEEDS_PERSON
    confirmed = await desk.service.decide(
        promise.promise_id,
        account_id=SHOP,
        expected_version=promise.version,
        day=promise.day,
        operator_id="asha",
        now=SENT + timedelta(hours=1),
    )
    assert (confirmed.state, confirmed.due_at) == (PromiseState.WAITING, OPENING)
    assert confirmed.decided_by == "asha"


NO_EFFECT = (AIMode.RECORDED, AIMode.SHADOW)
# The rules see no promise in the first one, and no stop in the second.
ONLY_MODEL = "you get it on 1st"
MODEL_STOP = "enough of this now, I will pay on 1st"


@pytest.mark.parametrize("mode", NO_EFFECT)
@pytest.mark.asyncio
async def test_three_recorded_or_shadow_readings_only_propose_the_day(
    desk: Desk, mode: AIMode
) -> None:
    promise = await desk.say(FIRST, three(SURE), mode=mode)
    assert promise is not None
    assert promise.reason is PromiseReason.AI_HAS_NO_EFFECT
    assert (promise.state, promise.day) == (PromiseState.NEEDS_PERSON, date(2027, 1, 1))
    assert (promise.accepted_at, promise.next_look_at) == (None, None)
    # Nothing happens on the day without a person.
    assert await desk.run(OPENING + timedelta(days=1)) == {}
    assert desk.payments.asked == []
    confirmed = await confirm(desk, promise)
    assert (confirmed.state, confirmed.due_at) == (PromiseState.WAITING, OPENING)


@pytest.mark.parametrize("mode", [AIMode.OFF, *NO_EFFECT])
@pytest.mark.parametrize(
    "answers",
    [
        three(reading(FIRST, FIRST_WORDS)),
        three(reading(FIRST)),
        three(reading(FIRST, FIRST_WORDS), None, reading(FIRST)),
        three(reading(FIRST, FIRST_WORDS, (ClaimKind.STOP_CONTACT, "Salary comes"))),
        three(reading(FIRST, FIRST_WORDS, (ClaimKind.DISPUTE, "Salary comes"))),
        three(reading(FIRST, FIRST_WORDS, (ClaimKind.PAYMENT_MADE, "Salary comes"))),
    ],
)
@pytest.mark.asyncio
async def test_outside_live_contact_waits_exactly_as_with_the_ai_off(
    answers: list[ReadingAnswer], mode: AIMode
) -> None:
    """Also with a newer day that a person confirmed, before or after this message."""
    for confirmed_at in (None, SENT - timedelta(hours=1), SENT + timedelta(hours=1)):
        holds = []
        for given, in_mode in ((answers, mode), ((), AIMode.OFF)):
            desk = Desk()
            message_id = uuid4()
            await desk.say(FIRST, given, mode=in_mode, message_id=message_id)
            if confirmed_at is not None:
                other = await desk.say("I will pay on 5th", sent_at=confirmed_at)
                assert other is not None
                await confirm(desk, other, day=date(2027, 1, 5))
            # The readings arrive again, after all that.
            await desk.say(FIRST, given, mode=in_mode, message_id=message_id)
            states = sorted(item.state for item in desk.store.promises.values())
            holds.append((await desk.service.contact_hold(PURCHASE), states))
        assert holds[0] == holds[1]


@pytest.mark.parametrize("mode", NO_EFFECT)
@pytest.mark.asyncio
async def test_what_only_a_reading_sees_is_proposed_and_holds_nothing_back(
    desk: Desk, mode: AIMode
) -> None:
    assert await desk.say(ONLY_MODEL, mode=mode) is None
    promise = await desk.say(ONLY_MODEL, three(reading(ONLY_MODEL, ONLY_MODEL)), mode=mode)
    assert promise is not None
    assert (promise.state, promise.day) == (PromiseState.PROPOSED, date(2027, 1, 1))
    assert await desk.service.contact_hold(PURCHASE) is None
    assert await desk.run(OPENING + timedelta(days=1)) == {}
    # A person can make it count.
    await confirm(desk, promise)
    hold = await desk.service.contact_hold(PURCHASE)
    assert hold is not None
    assert hold.until == OPENING


@pytest.mark.parametrize("mode", NO_EFFECT)
@pytest.mark.asyncio
async def test_a_stop_that_only_a_reading_saw_is_shown_to_the_person(
    desk: Desk, mode: AIMode
) -> None:
    seen = reading(MODEL_STOP, FIRST_WORDS, (ClaimKind.STOP_CONTACT, "enough of this"))
    promise = await desk.say(MODEL_STOP, three(seen), mode=mode)
    assert promise is not None
    assert promise.noticed is PromiseReason.STOP_FIRST
    assert (promise.state, promise.reason) == (
        PromiseState.NEEDS_PERSON,
        PromiseReason.AI_HAS_NO_EFFECT,
    )


@pytest.mark.parametrize("mode", NO_EFFECT)
@pytest.mark.asyncio
async def test_a_stop_that_the_rules_see_comes_first_in_every_mode(
    desk: Desk, mode: AIMode
) -> None:
    text = "Stop messaging me. I will pay on 1st"
    promise = await desk.say(text, three(reading(text, "I will pay on 1st")), mode=mode)
    assert promise is not None
    assert (promise.state, promise.reason) == (PromiseState.OVERRULED, PromiseReason.STOP_FIRST)


@pytest.mark.asyncio
async def test_with_the_ai_off_readings_are_not_looked_at(desk: Desk) -> None:
    read = three(reading(ONLY_MODEL, ONLY_MODEL))
    assert await desk.say(ONLY_MODEL, read, mode=AIMode.OFF) is None
    promise = await desk.say(FIRST, three(SURE), mode=AIMode.OFF)
    assert promise is not None
    assert (promise.reason, promise.call_ids) == (PromiseReason.TOO_FEW_READINGS, ())


@pytest.mark.asyncio
async def test_leaving_live_does_not_end_a_hold_that_began_there(desk: Desk) -> None:
    message_id = uuid4()
    one = three(reading(ONLY_MODEL, ONLY_MODEL))[:1]
    await desk.say(ONLY_MODEL, one, message_id=message_id)
    assert await desk.service.contact_hold(PURCHASE) is not None
    await desk.say(ONLY_MODEL, one, mode=AIMode.SHADOW, message_id=message_id)
    assert await desk.service.contact_hold(PURCHASE) is not None


@pytest.mark.asyncio
async def test_today_no_stored_mode_lets_readings_accept_a_day(desk: Desk) -> None:
    """The whole way: the real gates, and even a row that says "live"."""
    modes = ModesInMemory()
    part = AIPart.PROMISE_READER
    service = AIModes(modes, ceiling=AIMode.LIVE)
    for stored in AIMode:
        modes.modes[SHOP, part] = PartMode(SHOP, part, stored, "v1", version=1)
        now = await service.current(SHOP, part, reader_version="v1")
        promise = await desk.say(FIRST, three(SURE), mode=now.mode)
        assert promise is not None
        assert promise.state is PromiseState.NEEDS_PERSON


@pytest.mark.asyncio
async def test_readings_that_come_later_can_still_count(desk: Desk) -> None:
    message_id = uuid4()
    first = await desk.say(FIRST, message_id=message_id)
    later = await desk.say(FIRST, three(SURE), message_id=message_id)
    again = await desk.say(FIRST, three(SURE), message_id=message_id)
    assert first is not None
    assert later is not None
    assert (first.state, later.state) == (PromiseState.NEEDS_PERSON, PromiseState.WAITING)
    assert again == later
    assert len(desk.store.promises) == 1


@pytest.mark.asyncio
async def test_what_a_person_decided_is_not_judged_again(desk: Desk) -> None:
    message_id = uuid4()
    promise = await desk.say(FIRST, message_id=message_id)
    assert promise is not None
    refused = await desk.service.decide(
        promise.promise_id,
        account_id=SHOP,
        expected_version=1,
        day=None,
        operator_id="asha",
        now=SENT + timedelta(hours=1),
    )
    assert await desk.say(FIRST, three(SURE), message_id=message_id) == refused
    assert await desk.service.contact_hold(PURCHASE) is None


@pytest.mark.asyncio
async def test_a_decision_needs_the_state_that_the_person_saw(desk: Desk) -> None:
    promise = await desk.say(FIRST)
    assert promise is not None
    decide = desk.service.decide
    now = SENT + timedelta(hours=1)
    with pytest.raises(PromiseConflictError):
        await decide(promise.promise_id, account_id=SHOP, expected_version=2, day=None,
                     operator_id="asha", now=now)  # fmt: skip
    with pytest.raises(UnknownPromiseError):
        await decide(promise.promise_id, account_id="acc_other", expected_version=1, day=None,
                     operator_id="asha", now=now)  # fmt: skip
    with pytest.raises(ValueError, match="over"):
        await decide(promise.promise_id, account_id=SHOP, expected_version=1,
                     day=date(2026, 12, 27), operator_id="asha", now=now)  # fmt: skip


# --- What comes first. -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("Stop messaging me. I will pay on 1st", PromiseReason.STOP_FIRST),
        ("I want a refund. I will pay on 1st", PromiseReason.DISPUTE_FIRST),
        ("I already paid. I will pay on 1st", PromiseReason.SAYS_PAID_FIRST),
    ],
)
@pytest.mark.asyncio
async def test_a_stop_a_dispute_and_already_paid_come_before_the_promise(
    desk: Desk, text: str, reason: PromiseReason
) -> None:
    # The readers see only the promise. The rules see the other sentence, and that is enough.
    promise = await desk.say(text, three(reading(text, "I will pay on 1st")))
    assert promise is not None
    # A stop is final. The two others hold contact back here too, until a person has settled them.
    final = reason is PromiseReason.STOP_FIRST
    state = PromiseState.OVERRULED if final else PromiseState.NEEDS_PERSON
    assert (promise.state, promise.reason) == (state, reason)


@pytest.mark.asyncio
async def test_in_live_a_stop_that_only_a_model_sees_keeps_contact_waiting(desk: Desk) -> None:
    text = "enough of this na, I will pay on 1st"
    seen = reading(text, "I will pay on 1st", (ClaimKind.STOP_CONTACT, "enough of this"))
    plain = reading(text, "I will pay on 1st")
    promise = await desk.say(text, three(plain, seen, plain))
    assert promise is not None
    # Nothing else would hold contact back, so the promise may not just end.
    assert (promise.state, promise.reason) == (PromiseState.NEEDS_PERSON, PromiseReason.STOP_FIRST)
    assert await desk.service.contact_hold(PURCHASE) is not None


@pytest.mark.parametrize(
    ("signals", "state", "reason"),
    [
        (PurchaseSignals(asked_to_stop=True), PromiseState.OVERRULED, PromiseReason.STOP_FIRST),
        (PurchaseSignals(paid=True), PromiseState.PAID, PromiseReason.PURCHASE_PAID),
    ],
)
@pytest.mark.asyncio
async def test_what_comes_later_ends_the_promise_at_once(
    desk: Desk, signals: PurchaseSignals, state: PromiseState, reason: PromiseReason
) -> None:
    promise = await accepted(desk)
    desk.payments.now = signals
    assert await desk.service.give_way(PURCHASE, now=SENT + timedelta(hours=2)) == 1
    ended = desk.store.promises[promise.promise_id]
    assert (ended.state, ended.reason) == (state, reason)


@pytest.mark.parametrize(
    "signals", [PurchaseSignals(says_paid=True), PurchaseSignals(disputed=True)]
)
@pytest.mark.asyncio
async def test_what_a_person_can_settle_later_does_not_end_the_pause(
    desk: Desk, signals: PurchaseSignals
) -> None:
    """The dispute stops contact by itself. If it was a mistake, the promised day still counts."""
    await accepted(desk)
    desk.payments.now = signals
    assert await desk.service.give_way(PURCHASE, now=SENT + timedelta(hours=2)) == 0
    assert await desk.service.contact_hold(PURCHASE) is not None


# --- More than one. ----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_newer_day_replaces_the_older_one(desk: Desk) -> None:
    old = await accepted(desk)
    text = "I will pay on 5th"
    new = await desk.say(text, three(reading(text, text)), sent_at=SENT + timedelta(hours=3))
    assert new is not None
    assert desk.store.promises[old.promise_id].state is PromiseState.REPLACED
    hold = await desk.service.contact_hold(PURCHASE)
    assert hold is not None
    assert hold.until == new.due_at


@pytest.mark.asyncio
async def test_an_older_message_that_arrives_late_does_not_replace_a_newer_day(desk: Desk) -> None:
    newer = await accepted(desk, sent_at=SENT + timedelta(hours=3))
    late = await desk.say(FIRST, three(SURE), sent_at=SENT)
    assert late is not None
    assert late.state is PromiseState.REPLACED
    assert desk.store.promises[newer.promise_id].state is PromiseState.WAITING


@pytest.mark.asyncio
async def test_an_unclear_new_day_keeps_the_old_one_until_a_person_decides(desk: Desk) -> None:
    old = await accepted(desk)
    text = "I will pay next week"
    unclear = await desk.say(text, three(reading(text, text)), sent_at=SENT + timedelta(hours=1))
    assert unclear is not None
    assert desk.store.promises[old.promise_id].state is PromiseState.WAITING
    hold = await desk.service.contact_hold(PURCHASE)
    assert hold is not None
    assert hold.until is None


@pytest.mark.asyncio
async def test_a_third_promise_goes_to_a_person(desk: Desk) -> None:
    for hours in (0, 1):
        await accepted(desk, sent_at=SENT + timedelta(hours=hours))
    third = await desk.say(FIRST, three(SURE), sent_at=SENT + timedelta(hours=2))
    assert third is not None
    assert (third.state, third.reason) == (PromiseState.NEEDS_PERSON, PromiseReason.TOO_MANY)


# --- The day comes. ----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_nothing_is_asked_before_the_day(desk: Desk) -> None:
    await accepted(desk)
    assert await desk.run(OPENING - timedelta(minutes=1)) == {}
    assert desk.payments.asked == []


@pytest.mark.asyncio
async def test_on_the_day_the_payment_is_asked_about_before_contact_can_go_on(desk: Desk) -> None:
    promise = await accepted(desk)
    assert await desk.run(OPENING) == {"looking": 1}
    assert desk.payments.asked == [OPENING]
    # The day has come, and contact still waits for the answer.
    assert await desk.service.contact_hold(PURCHASE) is not None
    desk.payments.says = PaymentAnswer.NOT_PAID
    assert await desk.run(OPENING + LOOK_AGAIN_AFTER[0]) == {"not_paid": 1}
    assert desk.payments.since == [OPENING]
    assert desk.store.promises[promise.promise_id].state is PromiseState.NOT_PAID
    assert await desk.service.contact_hold(PURCHASE) is None


@pytest.mark.asyncio
async def test_today_ends_with_the_opening_of_the_next_day(desk: Desk) -> None:
    text = "I will pay today"
    promise = await desk.say(text, three(reading(text, text)))
    assert promise is not None
    assert promise.due_at == datetime(2026, 12, 29, 3, 30, tzinfo=UTC)


@pytest.mark.parametrize("broken", [False, True])
@pytest.mark.asyncio
async def test_without_an_answer_the_looks_end_with_a_person(desk: Desk, broken: bool) -> None:
    promise = await accepted(desk)
    desk.payments.broken = broken
    moment, rounds = OPENING, 0
    while desk.store.promises[promise.promise_id].next_look_at is not None:
        await desk.run(moment)
        rounds += 1
        moment = desk.store.promises[promise.promise_id].next_look_at or moment
        assert rounds < 20
    ended = desk.store.promises[promise.promise_id]
    assert (ended.state, ended.reason) == (
        PromiseState.NEEDS_PERSON,
        PromiseReason.NO_ANSWER_ON_THE_DAY,
    )
    assert rounds == len(LOOK_AGAIN_AFTER) + 1
    assert await desk.service.contact_hold(PURCHASE) is not None


@pytest.mark.asyncio
async def test_two_workers_look_once(desk: Desk) -> None:
    await accepted(desk)
    desk.payments.pause = 0.01
    rounds = await asyncio.gather(desk.run(OPENING), desk.run(OPENING))
    assert sorted(key for item in rounds for key in item) == ["changed_meanwhile", "looking"]
    assert len(desk.payments.asked) == 1


@pytest.mark.asyncio
async def test_a_save_is_all_or_nothing_and_never_over_a_newer_version(desk: Desk) -> None:
    store = desk.store
    old = await accepted(desk)
    newer = old.moved(at=OPENING, looks=1)
    assert await store.save(newer, purchase_id=PURCHASE)
    # Worked out from the version before.
    assert not await store.save(old.moved(at=OPENING, looks=2), purchase_id=PURCHASE)
    # One of two does not fit, so neither is stored.
    other = replace(old, promise_id=uuid4(), message_id=uuid4(), version=1)
    assert not await store.save(other, old.moved(at=OPENING, looks=2), purchase_id=PURCHASE)
    assert store.promises == {old.promise_id: newer}
    # A second promise for one message, and one that did not know of the first.
    assert not await store.save(replace(other, message_id=old.message_id), purchase_id=PURCHASE)
    assert not await store.save(other, seen={}, purchase_id=PURCHASE)
    assert await store.save(other, seen={old.promise_id: 2}, purchase_id=PURCHASE)


@pytest.mark.asyncio
async def test_messages_that_are_judged_at_the_same_time_see_each_other(desk: Desk) -> None:
    desk.payments.pause = 0.01
    older, newer = "I will pay on 5th", "I will pay on 30th"
    await asyncio.gather(
        desk.say(older, three(reading(older, older))),
        desk.say(newer, three(reading(newer, newer)), sent_at=SENT + timedelta(seconds=5)),
    )
    assert sorted(item.state for item in desk.store.promises.values()) == [
        PromiseState.REPLACED,
        PromiseState.WAITING,
    ]
    hold = await desk.service.contact_hold(PURCHASE)
    assert hold is not None
    assert hold.until == datetime(2026, 12, 30, 3, 30, tzinfo=UTC)


@pytest.mark.asyncio
async def test_six_messages_at_once_are_all_stored(desk: Desk) -> None:
    desk.payments.pause = 0.005
    await asyncio.gather(
        *(
            desk.say(
                FIRST, three(reading(FIRST, FIRST_WORDS)), sent_at=SENT + timedelta(seconds=second)
            )
            for second in range(6)
        )
    )
    assert len(desk.store.promises) == 6
    assert await desk.service.contact_hold(PURCHASE) is not None


@pytest.mark.parametrize("by_a_person", [False, True])
@pytest.mark.asyncio
async def test_a_promise_of_an_order_that_was_joined_later_is_replaced(
    desk: Desk, by_a_person: bool
) -> None:
    """The old promise keeps the ID of its order. Both are promises of one purchase."""
    old = await accepted(desk)
    order = UUID(int=77)
    desk.store.promises[old.promise_id] = replace(old, purchase_id=order)
    desk.store.joined[order] = PURCHASE
    words = "I will pay on 5th"
    newer = await desk.say(
        words,
        () if by_a_person else three(reading(words, words)),
        sent_at=SENT + timedelta(hours=1),
    )
    assert newer is not None
    if by_a_person:
        newer = await desk.service.decide(
            newer.promise_id,
            account_id=newer.account_id,
            expected_version=newer.version,
            day=date(2027, 1, 5),
            operator_id="asha",
            now=SENT + timedelta(hours=2),
        )
    assert newer.state is PromiseState.WAITING
    assert desk.store.promises[old.promise_id].state is PromiseState.REPLACED
    hold = await desk.service.contact_hold(order)
    assert hold is not None
    assert hold.until == datetime(2027, 1, 5, 3, 30, tzinfo=UTC)


@pytest.mark.asyncio
async def test_a_stop_ends_a_promise_that_a_worker_is_moving(desk: Desk) -> None:
    promise = await accepted(desk)

    class Racing(PromisesInMemory):
        raced = 0

        async def save(
            self, *promises: Promise, purchase_id: UUID, seen: Mapping[UUID, int] | None = None
        ) -> bool:
            if self.raced < ROUNDS - 1:
                self.raced += 1
                stored = self.promises[promise.promise_id]
                self.promises[promise.promise_id] = stored.moved(at=SENT)
            return await super().save(*promises, purchase_id=purchase_id, seen=seen)

    racing = Racing()
    racing.promises = desk.store.promises
    desk.store = racing
    desk.payments.now = PurchaseSignals(asked_to_stop=True)
    assert await desk.service.give_way(PURCHASE, now=SENT) == 1
    assert racing.promises[promise.promise_id].state is PromiseState.OVERRULED


STOPPING = "enough of this now, I will pay on 1st"
STOP_SEEN = reading(STOPPING, FIRST_WORDS, (ClaimKind.STOP_CONTACT, "enough of this"))


@pytest.mark.parametrize("stop_is_older", [True, False])
@pytest.mark.asyncio
async def test_a_stop_that_only_a_model_saw_survives_other_promises(
    desk: Desk, stop_is_older: bool
) -> None:
    async def stop(sent_at: datetime = SENT) -> Promise | None:
        return await desk.say(STOPPING, three(STOP_SEEN), sent_at=sent_at)

    if stop_is_older:
        await stop()
        await accepted(desk, sent_at=SENT + timedelta(hours=1))
    else:
        await accepted(desk, sent_at=SENT + timedelta(hours=1))
        await stop()
    hold = await desk.service.contact_hold(PURCHASE)
    assert hold is not None
    assert (hold.reason, hold.until) == (PromiseState.NEEDS_PERSON, None)


@pytest.mark.asyncio
async def test_late_readings_of_a_replaced_promise_can_still_show_a_stop(desk: Desk) -> None:
    message_id = uuid4()
    await desk.say(STOPPING, message_id=message_id)
    await accepted(desk, sent_at=SENT + timedelta(hours=1))
    late = await desk.say(STOPPING, three(STOP_SEEN), message_id=message_id)
    assert late is not None
    assert (late.state, late.reason) == (PromiseState.NEEDS_PERSON, PromiseReason.STOP_FIRST)


FACT = PaymentFact(("e1",), SHOP, PURCHASE, "pay_1", PaymentTruthState.PAYMENT_FAILED, 100, OPENING)


@pytest.mark.parametrize(
    ("facts", "answer"),
    [
        ((), PaymentAnswer.UNKNOWN),
        ((FACT,), PaymentAnswer.NOT_PAID),
        # An answer from before the question, and none at all.
        ((replace(FACT, seen_at=OPENING - timedelta(seconds=1)),), PaymentAnswer.UNKNOWN),
        ((replace(FACT, seen_at=None),), PaymentAnswer.UNKNOWN),
        ((replace(FACT, evidence_ids=()),), PaymentAnswer.UNKNOWN),
        ((FACT, replace(FACT, truth=None)), PaymentAnswer.UNKNOWN),
        ((FACT, replace(FACT, truth=PaymentTruthState.SOURCE_CONFLICT)), PaymentAnswer.UNKNOWN),
        ((FACT, replace(FACT, truth=PaymentTruthState.PAYMENT_CONFIRMED)), PaymentAnswer.PAID),
    ],
)
def test_only_new_evidence_of_every_payment_says_not_paid(
    facts: tuple[PaymentFact, ...], answer: PaymentAnswer
) -> None:
    assert answer_from(facts, since=OPENING, asked=[OPENING] * len(facts)) is answer


@pytest.mark.parametrize("asked", [[], [None], [OPENING - timedelta(seconds=1)]])
def test_a_late_notice_about_an_old_failure_is_no_answer(asked: list[datetime | None]) -> None:
    assert answer_from((FACT,), since=OPENING, asked=asked) is PaymentAnswer.UNKNOWN
