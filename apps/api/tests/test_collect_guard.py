"""May another agent collect? The rules, the service around them and the four tools."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes.collect_guard import get_collect_guard, router
from app.api.routes.customer_messages import signed_shop_body
from app.domain.guard.verdict import (
    VALID_FOR,
    EarlierAllow,
    GuardAnswer,
    GuardFacts,
    GuardReason,
    IntendedAction,
    KnownPayment,
    Verdict,
    judge,
)
from app.domain.promises.promise import ContactHold, PromiseState
from app.domain.purchase_investigation.facts import PaymentStatus
from app.domain.recovery.contact_hours import ContactHours
from app.domain.recovery.models import RecoveryChannel
from app.main import app
from app.mcp_guard import TOOLS, GuardTools
from app.services.collect_guard_service import (
    AskedQuestion,
    CollectGuard,
    PurchaseName,
    Question,
    QuestionConflictError,
    QuestionsInMemory,
    UnknownPurchaseError,
)

# 11:30 in Kolkata.
NOW = datetime(2026, 12, 28, 6, 0, tzinfo=UTC)
PURCHASE, SHOP, ORDER = UUID(int=1), "acc_guard", "order_guard1"
FAILED = KnownPayment("pay_1", ORDER, PaymentStatus.FAILED, 2, ("e1",), NOW - timedelta(minutes=1))
OPEN = GuardFacts(
    purchase_id=PURCHASE,
    purchase_ids=frozenset({PURCHASE}),
    account_id=SHOP,
    as_of=NOW,
    amount_minor=49_900,
    currency="INR",
    marked_paid=False,
    payments=(FAILED,),
    order_ids=(ORDER,),
    rules_allow=True,
    case_open=True,
)
CHARGE, LINK, REMIND = IntendedAction


def paid_with(status: PaymentStatus) -> GuardFacts:
    return replace(OPEN, payments=(FAILED, replace(FAILED, payment_id="pay_2", status=status)))


def ask(
    facts: GuardFacts = OPEN,
    action: IntendedAction = CHARGE,
    *,
    earlier: tuple[EarlierAllow, ...] = (),
    now: datetime = NOW,
) -> GuardAnswer:
    return judge(facts, action, earlier=earlier, hours=ContactHours(), now=now)


# --- The rules. --------------------------------------------------------------------------------


@pytest.mark.parametrize("action", list(IntendedAction))
def test_an_unpaid_purchase_is_allowed_on_its_own_order_for_two_minutes(
    action: IntendedAction,
) -> None:
    answer = ask(action=action)
    assert answer.verdict is Verdict.ALLOW
    assert answer.route is not None
    assert (answer.route.order_id, answer.route.make_no_new_order) == (ORDER, True)
    assert answer.truth_version == 2
    assert answer.valid_until - answer.answered_at == timedelta(seconds=120)
    assert answer.may_act_at(NOW)
    assert not answer.may_act_at(answer.valid_until)
    assert answer.visibility == "known_orders_only"


@pytest.mark.parametrize("action", list(IntendedAction))
@pytest.mark.parametrize(
    ("facts", "reason"),
    [
        (paid_with(PaymentStatus.CAPTURED), GuardReason.ALREADY_PAID),
        (replace(OPEN, marked_paid=True), GuardReason.ALREADY_PAID),
        (paid_with(PaymentStatus.REFUNDED), GuardReason.REFUNDED),
        (replace(OPEN, asked_to_stop=True), GuardReason.ASKED_TO_STOP),
        (replace(OPEN, disputed=True), GuardReason.DISPUTE),
        (replace(OPEN, needs_approval=("amount",)), GuardReason.ONLY_THE_PRODUCT),
        (
            replace(OPEN, case_open=False, guardrails=("case_terminal",)),
            GuardReason.RECOVERY_ENDED,
        ),
        (
            replace(OPEN, rules_allow=False, guardrails=("max_attempts_reached",)),
            GuardReason.CONTACT_LIMIT,
        ),
    ],
)
def test_what_is_denied(facts: GuardFacts, reason: GuardReason, action: IntendedAction) -> None:
    answer = ask(facts, action)
    assert (answer.verdict, answer.reason, answer.route) == (Verdict.DENY, reason, None)
    assert answer.evidence_digest is not None


@pytest.mark.parametrize("action", list(IntendedAction))
@pytest.mark.parametrize(
    ("facts", "reason"),
    [
        (paid_with(PaymentStatus.CONFLICTING), GuardReason.RECORDS_DISAGREE),
        (paid_with(PaymentStatus.AUTHORIZED), GuardReason.PAYMENT_IN_PROGRESS),
        (paid_with(PaymentStatus.PENDING), GuardReason.PAYMENT_IN_PROGRESS),
        (paid_with(PaymentStatus.UNDECIDED), GuardReason.PAYMENT_NOT_DECIDED),
        (replace(OPEN, payments=()), GuardReason.PAYMENT_NOT_DECIDED),
        (
            replace(OPEN, payments=(replace(FAILED, last_verified_at=None),)),
            GuardReason.TRUTH_TOO_OLD,
        ),
        (
            replace(OPEN, payments=(replace(FAILED, last_verified_at=NOW - timedelta(hours=1)),)),
            GuardReason.TRUTH_TOO_OLD,
        ),
        (replace(OPEN, double_payment_open=True), GuardReason.POSSIBLE_DOUBLE_PAYMENT),
        (replace(OPEN, orders_not_clear=True), GuardReason.ORDERS_NOT_CLEAR),
        (replace(OPEN, order_ids=(ORDER, "order_2")), GuardReason.ORDERS_NOT_CLEAR),
        (replace(OPEN, message_waits=True), GuardReason.MESSAGE_WAITS),
        (replace(OPEN, guardrails=("emergency_stop_global",)), GuardReason.STOPPED_BY_OPERATOR),
        (replace(OPEN, guardrails=("pay_address_live",)), GuardReason.ALREADY_RUNNING),
        (replace(OPEN, case_open=False), GuardReason.RULES_SAY_WAIT),
        (replace(OPEN, rules_allow=False), GuardReason.RULES_SAY_WAIT),
        (replace(OPEN, own_step_open=True), GuardReason.ALREADY_RUNNING),
    ],
)
def test_what_has_to_wait(facts: GuardFacts, reason: GuardReason, action: IntendedAction) -> None:
    answer = ask(facts, action)
    assert (answer.verdict, answer.reason, answer.route) == (Verdict.WAIT, reason, None)
    assert answer.try_again_at is not None
    assert answer.try_again_at > NOW


def test_an_agent_is_not_sent_back_every_few_minutes_when_a_person_has_to_act() -> None:
    for facts in (replace(OPEN, message_waits=True), replace(OPEN, rules_allow=False)):
        assert ask(facts).try_again_at == NOW + timedelta(hours=1)
    assert ask(paid_with(PaymentStatus.PENDING)).try_again_at == NOW + timedelta(minutes=10)


def test_paid_wins_over_everything_else() -> None:
    facts = replace(
        paid_with(PaymentStatus.CAPTURED),
        asked_to_stop=True,
        message_waits=True,
        double_payment_open=True,
    )
    assert ask(facts).reason is GuardReason.ALREADY_PAID


def test_a_promise_waits_until_its_day() -> None:
    until = NOW + timedelta(days=3)
    promised = replace(OPEN, promise=ContactHold(PromiseState.WAITING, until))
    assert ask(promised).try_again_at == until
    assert ask(promised).reason is GuardReason.PROMISED


def test_a_message_needs_permission_and_a_charge_does_not_claim_it() -> None:
    refused = replace(OPEN, contact_refusal="not_given")
    assert ask(refused, REMIND).reason is GuardReason.NO_PERMISSION
    assert ask(refused, CHARGE).verdict is Verdict.ALLOW


def test_a_message_goes_out_only_inside_the_hours_for_the_whole_answer() -> None:
    # 20:59 in Kolkata. The answer would end at 21:01.
    late = datetime(2026, 12, 28, 15, 29, tzinfo=UTC)
    fresh = replace(OPEN, payments=(replace(FAILED, last_verified_at=late),))
    answer = ask(fresh, REMIND, now=late)
    assert answer.reason is GuardReason.OUTSIDE_HOURS
    assert answer.try_again_at == datetime(2026, 12, 29, 3, 30, tzinfo=UTC)
    assert ask(fresh, CHARGE, now=late).verdict is Verdict.ALLOW


def test_an_allowed_message_counts_as_sent() -> None:
    first = EarlierAllow(REMIND, NOW - timedelta(hours=1))
    again = ask(action=LINK, earlier=(first,))
    assert again.reason is GuardReason.CONTACTED_RECENTLY
    assert again.try_again_at == NOW + timedelta(hours=3)
    old = tuple(EarlierAllow(REMIND, NOW - timedelta(days=day)) for day in (1, 2))
    assert ask(action=REMIND, earlier=old).reason is GuardReason.CONTACT_LIMIT
    ours = replace(OPEN, messages_sent=1)
    assert ask(ours, REMIND, earlier=old[:1]).reason is GuardReason.CONTACT_LIMIT


def test_two_agents_are_not_allowed_in_the_same_two_minutes() -> None:
    just = EarlierAllow(CHARGE, NOW - timedelta(seconds=30))
    answer = ask(earlier=(just,))
    assert answer.reason is GuardReason.JUST_ALLOWED
    assert answer.try_again_at == just.at + VALID_FOR


def test_after_a_charge_nobody_charges_until_the_payments_were_checked_again() -> None:
    before = EarlierAllow(CHARGE, NOW - VALID_FOR)
    # The last check is a minute old, and the first agent could charge until just now.
    assert ask(earlier=(before,)).reason is GuardReason.JUST_ALLOWED
    # A repeated notice about the old payment is no answer to that.
    noticed = replace(OPEN, payments=(replace(FAILED, last_verified_at=NOW),))
    assert ask(noticed, earlier=(before,)).reason is GuardReason.JUST_ALLOWED
    checked = replace(OPEN, payments=(replace(FAILED, last_answer_at=NOW),))
    assert ask(checked, earlier=(before,)).verdict is Verdict.ALLOW
    three = tuple(EarlierAllow(CHARGE, NOW - timedelta(hours=hour)) for hour in (1, 2, 3))
    assert ask(checked, earlier=three).reason is GuardReason.CHARGE_LIMIT


@pytest.mark.parametrize("seconds", [-119, 0, 60, 119])
def test_an_answer_from_before_the_end_of_a_charge_shows_nothing(seconds: int) -> None:
    """The first agent may charge for two minutes, so only a later answer can show its payment."""
    charge = EarlierAllow(CHARGE, NOW - timedelta(minutes=10))

    def looked(at: datetime) -> GuardFacts:
        return replace(OPEN, payments=(replace(FAILED, last_answer_at=at),))

    too_early = ask(looked(charge.at + timedelta(seconds=seconds)), earlier=(charge,))
    assert (too_early.verdict, too_early.reason) == (Verdict.WAIT, GuardReason.JUST_ALLOWED)
    assert ask(looked(charge.at + VALID_FOR), earlier=(charge,)).verdict is Verdict.ALLOW


def test_a_refund_is_named_although_the_purchase_keeps_its_mark() -> None:
    refunded = replace(paid_with(PaymentStatus.REFUNDED), marked_paid=True)
    assert ask(refunded).reason is GuardReason.REFUNDED
    newer = replace(FAILED, payment_id="pay_3", status=PaymentStatus.AUTHORIZED)
    paid_again = replace(refunded, payments=(*refunded.payments, newer))
    assert ask(paid_again).reason is GuardReason.ALREADY_PAID


def test_the_answer_says_that_a_stop_elsewhere_stays_unseen() -> None:
    assert ask(action=REMIND).details == ("a_stop_on_another_purchase_cannot_be_seen",)
    assert ask(replace(OPEN, person_known=True), REMIND).details == ()


def test_the_digest_of_an_answer_covers_all_that_it_rests_on() -> None:
    earlier = (EarlierAllow(CHARGE, NOW - timedelta(hours=1)),)
    answers = [ask(), ask(action=REMIND), ask(earlier=earlier)]
    assert len({item.evidence_digest for item in answers}) == 3


def test_the_digest_changes_with_the_facts_and_not_with_the_moment() -> None:
    assert replace(OPEN, as_of=NOW + timedelta(hours=1)).digest == OPEN.digest
    changed = [
        replace(OPEN, payments=(replace(FAILED, truth_version=3),)),
        replace(OPEN, payments=(replace(FAILED, evidence_ids=("e1", "e2")),)),
        replace(OPEN, asked_to_stop=True),
        replace(OPEN, promise=ContactHold(PromiseState.LOOKING, None)),
    ]
    assert len({OPEN.digest, *(item.digest for item in changed)}) == 5


def test_an_allow_without_truth_or_route_cannot_be_built() -> None:
    with pytest.raises(ValueError, match="truth"):
        GuardAnswer(Verdict.ALLOW, GuardReason.NOTHING_AGAINST_IT, NOW)


# --- The service. ------------------------------------------------------------------------------


@dataclass
class Source:
    facts: GuardFacts = OPEN
    error: Exception | None = None
    slow: float = 0
    loads: int = 0

    async def load(
        self, account_id: str, purchase: PurchaseName, *, channel: RecoveryChannel | None
    ) -> GuardFacts:
        self.loads += 1
        await asyncio.sleep(self.slow)
        if self.error is not None:
            raise self.error
        if (account_id, purchase.order_id) != (SHOP, ORDER):
            raise UnknownPurchaseError("no")
        return self.facts


@dataclass
class Desk:
    source: Source = field(default_factory=Source)
    questions: QuestionsInMemory = field(default_factory=QuestionsInMemory)
    now: datetime = NOW

    @property
    def guard(self) -> CollectGuard:
        return CollectGuard(
            self.source,
            self.questions,
            clock=lambda: self.now,
            read_limit=timedelta(milliseconds=100),
        )


def question(**changes: Any) -> Question:
    return replace(Question(SHOP, "naive", PurchaseName(ORDER), CHARGE), **changes)


@pytest.fixture
def desk() -> Desk:
    return Desk()


@pytest.mark.asyncio
async def test_every_question_is_kept_with_its_answer(desk: Desk) -> None:
    answer = await desk.guard.ask(question())
    (asked,) = desk.questions.asked
    assert asked.answer == answer
    assert asked.allow_number == 1
    desk.source.facts = replace(OPEN, marked_paid=True)
    await desk.guard.ask(question())
    assert [item.answer.verdict for item in desk.questions.asked] == [Verdict.ALLOW, Verdict.DENY]
    assert desk.questions.asked[1].allow_number is None


def broken(source: Source) -> None:
    source.error = ConnectionError("down")


def slow(source: Source) -> None:
    source.slow = 1


@pytest.mark.parametrize("breaks", [broken, slow])
@pytest.mark.asyncio
async def test_a_truth_that_cannot_be_read_is_wait(
    desk: Desk, breaks: Callable[[Source], None]
) -> None:
    breaks(desk.source)
    answer = await desk.guard.ask(question())
    assert (answer.verdict, answer.reason) == (Verdict.WAIT, GuardReason.TRUTH_UNAVAILABLE)
    assert (answer.truth_version, answer.evidence_digest) == (None, None)


@pytest.mark.asyncio
async def test_a_purchase_of_another_shop_looks_like_none(desk: Desk) -> None:
    foreign = await desk.guard.ask(question(account_id="acc_other"))
    unknown = await desk.guard.ask(question(purchase=PurchaseName("order_none")))
    assert foreign == unknown
    assert foreign.reason is GuardReason.NOT_KNOWN


class Unwritable(QuestionsInMemory):
    async def add(self, asked: AskedQuestion) -> bool:
        raise ConnectionError("down")


@pytest.mark.asyncio
async def test_an_allow_that_cannot_be_kept_becomes_wait_and_a_deny_stays(desk: Desk) -> None:
    desk.questions = Unwritable()
    answer = await desk.guard.ask(question())
    assert (answer.verdict, answer.reason) == (Verdict.WAIT, GuardReason.NOT_RECORDED)
    desk.source.facts = replace(OPEN, marked_paid=True)
    assert (await desk.guard.ask(question())).verdict is Verdict.DENY


@pytest.mark.asyncio
async def test_of_two_questions_at_once_only_one_is_allowed(desk: Desk) -> None:
    class Slow(QuestionsInMemory):
        async def add(self, asked: AskedQuestion) -> bool:
            await asyncio.sleep(0.01)
            return await super().add(asked)

    desk.questions = Slow()
    answers = await asyncio.gather(
        *(desk.guard.ask(question(agent=name)) for name in ("one", "two", "three"))
    )
    verdicts = sorted(item.verdict for item in answers)
    assert verdicts == [Verdict.ALLOW, Verdict.WAIT, Verdict.WAIT]


@pytest.mark.asyncio
async def test_a_repeated_question_gets_the_same_answer_and_no_second_allow(desk: Desk) -> None:
    first = await desk.guard.ask(question(question_id="q1"))
    desk.now += timedelta(seconds=10)
    assert await desk.guard.ask(question(question_id="q1")) == first
    assert len(desk.questions.asked) == 1
    with pytest.raises(QuestionConflictError):
        await desk.guard.ask(question(question_id="q1", purchase=PurchaseName("order_2")))


@pytest.mark.asyncio
async def test_a_repeated_allow_is_taken_back_when_the_purchase_was_paid(desk: Desk) -> None:
    assert (await desk.guard.ask(question(question_id="q1"))).verdict is Verdict.ALLOW
    desk.source.facts = replace(OPEN, marked_paid=True)
    desk.now += timedelta(seconds=30)
    again = await desk.guard.ask(question(question_id="q1"))
    assert (again.verdict, again.reason) == (Verdict.DENY, GuardReason.ALREADY_PAID)


@pytest.mark.asyncio
async def test_an_answer_that_is_over_is_not_repeated(desk: Desk) -> None:
    await desk.guard.ask(question(question_id="q1"))
    desk.now += VALID_FOR
    over = await desk.guard.ask(question(question_id="q1"))
    assert (over.verdict, over.reason) == (Verdict.WAIT, GuardReason.ANSWER_ENDED)
    # Not "at once", or an agent that keeps its ID asks without a pause.
    assert over.try_again_at is not None
    assert over.try_again_at > desk.now


@pytest.mark.asyncio
async def test_a_no_stays_a_no_when_its_two_minutes_are_over(desk: Desk) -> None:
    desk.source.facts = replace(OPEN, marked_paid=True)
    first = await desk.guard.ask(question(question_id="q1"))
    desk.now += timedelta(minutes=5)
    assert await desk.guard.ask(question(question_id="q1")) == first


@pytest.mark.asyncio
async def test_a_store_that_hangs_means_wait(desk: Desk) -> None:
    class Hanging(QuestionsInMemory):
        async def add(self, asked: AskedQuestion) -> bool:
            await asyncio.sleep(5)
            return True

    desk.questions = Hanging()
    async with asyncio.timeout(1):
        assert (await desk.guard.ask(question())).reason is GuardReason.NOT_RECORDED


@pytest.mark.asyncio
async def test_slow_records_count_as_older(desk: Desk) -> None:
    """The age is counted from after the reading, not from before it."""

    class Late(Source):
        async def load(self, *args: Any, **kwargs: Any) -> GuardFacts:
            desk.now += timedelta(minutes=20)
            return self.facts

    desk.source = Late()
    assert (await desk.guard.ask(question())).reason is GuardReason.TRUTH_TOO_OLD


def test_a_message_without_a_channel_is_no_question() -> None:
    with pytest.raises(ValueError, match="channel"):
        question(action=REMIND)


# --- The address. ------------------------------------------------------------------------------


@pytest.fixture
def client(desk: Desk) -> TestClient:
    alone = FastAPI()
    alone.include_router(router)
    alone.dependency_overrides[get_collect_guard] = lambda: desk.guard
    return TestClient(alone)


def signed(client: TestClient, body: bytes) -> None:
    cast(FastAPI, client.app).dependency_overrides[signed_shop_body] = lambda: (SHOP, body)


BODY = b'{"order_id":"order_guard1","intended_action":"charge","agent":"naive"}'


def test_the_address_answers_with_everything_an_agent_needs(client: TestClient) -> None:
    signed(client, BODY)
    answer = client.post("/guard/v1/collect-check").json()
    assert (answer["verdict"], answer["truth_version"]) == ("allow", 2)
    assert len(answer["evidence_digest"]) == 64
    assert answer["safe_route"] == {
        "kind": "existing_order",
        "order_id": ORDER,
        "make_no_new_order": True,
    }
    ends = datetime.fromisoformat(answer["valid_until"])
    assert ends - datetime.fromisoformat(answer["answered_at"]) == timedelta(seconds=120)
    assert "purchase_id" not in answer


@pytest.mark.parametrize(
    ("body", "names"),
    [
        (b"{}", "agent"),
        (BODY.replace(b"charge", b"send_reminder"), "body"),
        (BODY.replace(b'"agent"', b'"phone":"98765 43210","agent"'), "unknown_field"),
        (BODY.replace(b'"agent"', b'"98765 43210":1,"agent"'), "unknown_field"),
    ],
)
def test_a_wrong_question_is_refused_without_repeating_it(
    client: TestClient, body: bytes, names: str
) -> None:
    signed(client, body)
    answer = client.post("/guard/v1/collect-check")
    assert answer.status_code == 422
    assert names in answer.json()["detail"]
    assert "98765" not in answer.text


def test_an_unsigned_question_gets_no_answer(client: TestClient) -> None:
    assert client.post("/guard/v1/collect-check", content=BODY).status_code in {401, 503}


def test_the_address_is_not_part_of_the_product_yet() -> None:
    assert "/guard/v1/collect-check" not in {getattr(item, "path", None) for item in app.routes}


# --- The tools. --------------------------------------------------------------------------------


@pytest.fixture
def tools(desk: Desk) -> GuardTools:
    return GuardTools(
        SHOP,
        guard=desk.guard,
        facts=desk.source,
        session_factory=cast(Any, None),
        clock=lambda: desk.now,
    )


def test_there_are_four_tools_and_all_only_read() -> None:
    assert [tool.name for tool in TOOLS] == [
        "may_i_collect",
        "get_purchase_truth",
        "explain_failure",
        "get_recovery_receipt",
    ]
    for tool in TOOLS:
        assert tool.annotations["readOnlyHint"]
        assert not tool.annotations["destructiveHint"]
        assert tool.input_schema["additionalProperties"] is False
        # No tool can name a shop.
        assert not {"account_id", "shop"} & set(
            cast(dict[str, Any], tool.input_schema["properties"])
        )


@pytest.mark.asyncio
async def test_a_tool_gives_the_same_answer_as_the_guard(tools: GuardTools) -> None:
    result = await tools.call(
        "may_i_collect", {"order_id": ORDER, "intended_action": "charge", "agent": "naive"}
    )
    assert (result["verdict"], result["reason"]) == ("allow", "nothing_known_against_it")


@pytest.mark.asyncio
async def test_the_truth_never_says_simply_not_paid(tools: GuardTools, desk: Desk) -> None:
    result = await tools.call("get_purchase_truth", {"order_id": ORDER})
    assert result["purchase"] == "every_known_payment_failed"
    assert result["visibility"] == "known_orders_only"
    desk.source.facts = replace(OPEN, marked_paid=True)
    assert (await tools.call("get_purchase_truth", {"order_id": ORDER}))["purchase"] == "paid"


@pytest.mark.parametrize(
    ("name", "arguments", "reason"),
    [
        ("pay_now", {}, "no_such_tool"),
        ("get_purchase_truth", {"order_id": "order_none"}, "purchase_not_known"),
        ("get_purchase_truth", {"account_id": "x"}, "not_a_valid_question: unknown_field"),
        ("get_purchase_truth", None, "not_a_valid_question: body"),
        ("get_purchase_truth", ["x"], "not_a_valid_question: body"),
        ("explain_failure", {"order_id": ORDER}, "records_cannot_be_read"),
    ],
)
@pytest.mark.asyncio
async def test_a_tool_says_that_it_does_not_know(
    tools: GuardTools, name: str, arguments: Any, reason: str
) -> None:
    assert await tools.call(name, arguments) == {"available": False, "reason": reason}
