"""The guard and the promises on the real records in PostgreSQL. Every payment here is made up."""

import json
from contextlib import suppress
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import Base
from app.db.models.contact_permission import ContactPermission
from app.db.models.payment import PaymentAttempt
from app.db.models.payment_truth import PaymentTruthReconciliationState
from app.db.models.purchase import Purchase
from app.db.models.recovery import RecoveryCase
from app.domain.customer_messages.baseline import read_by_rules
from app.domain.guard.verdict import GuardAnswer, GuardReason, IntendedAction, Verdict
from app.domain.promises.promise import PaymentAnswer, PromiseReason, PromiseState
from app.domain.recovery.contact_hours import ContactHours, ContactHoursPolicy
from app.domain.recovery.models import RecoveryChannel
from app.mcp_guard import GuardTools
from app.services.collect_guard_service import (
    CollectGuard,
    PurchaseName,
    Question,
    QuestionsInMemory,
    StoredFacts,
    find_purchase_id,
    read_only,
)
from app.services.payment_intelligence import diagnose_and_store
from app.services.payment_promise_service import (
    PaymentPromises,
    PromiseMessage,
    PromisesInMemory,
    StoredPayments,
)
from app.services.payment_truth_reconciliation import FINISHED_REASON
from app.services.recovery_action_executor import RecoveryActionProviderFailure
from tests.test_customer_message_integration import say
from tests.test_purchase_recovery_integration import KEY, Shop, at
from tests.test_purchase_recovery_integration import shop as shop

ALWAYS = ContactHoursPolicy(ContactHours(earliest_hour=0, latest_hour=24))
CHARGE, REMIND = IntendedAction.CHARGE, IntendedAction.SEND_REMINDER


class Clock:
    minute: float = 3

    def __call__(self) -> Any:
        return at(self.minute)


def facts_of(shop: Shop, clock: Clock, *, threshold: int = 1_000_000, **more: Any) -> StoredFacts:
    return StoredFacts(
        shop.sessions,
        clock=clock,
        contact_key=KEY,
        original_order=None,
        approval_threshold_minor=threshold,
        **more,
    )


def guard_of(shop: Shop, clock: Clock, **more: Any) -> CollectGuard:
    return CollectGuard(
        facts_of(shop, clock, **more), QuestionsInMemory(), clock=clock, hours=ALWAYS
    )


async def ask(
    shop: Shop, minute: float = 3, action: IntendedAction = CHARGE, *, account: str | None = None
) -> GuardAnswer:
    clock = Clock()
    clock.minute = minute
    return await guard_of(shop, clock).ask(
        Question(
            account or shop.account_id,
            "naive",
            PurchaseName(shop.order_id),
            action,
            RecoveryChannel.SMS if action.reaches_the_customer else None,
        )
    )


async def ready(shop: Shop, *, extra: dict[str, Any] | None = None) -> UUID:
    """One failed payment, an open case, and a customer who agreed to be written to."""
    await shop.webhook("a", "failed", 0, extra=extra)
    case = (await shop.open_case("a", 1)).recovery_case
    assert case is not None
    await shop.allow_contact()
    async with shop.sessions.begin() as session:
        # As the intake does once it has read the permission in the shop's order.
        (await session.get_one(RecoveryCase, case.id)).customer_contact_allowed = True
    return case.id


async def everything(shop: Shop) -> dict[str, tuple[int, str | None]]:
    """How many rows each table has, and a digest of all of them."""
    async with shop.sessions() as session:
        found = {}
        for table in Base.metadata.sorted_tables:
            row = (
                await session.execute(
                    text(
                        f"SELECT count(*), md5(string_agg(t::text, chr(10) ORDER BY t::text)) "
                        f'FROM "{table.name}" t'
                    )
                )
            ).one()
            found[table.name] = (row[0], row[1])
        return found


@pytest.mark.asyncio
async def test_an_unpaid_purchase_is_allowed_on_its_order_and_paid_is_denied(shop: Shop) -> None:
    await ready(shop)
    allowed = await ask(shop)
    assert (allowed.verdict, allowed.reason) == (Verdict.ALLOW, GuardReason.NOTHING_AGAINST_IT)
    assert allowed.route is not None
    assert allowed.route.order_id == shop.order_id
    assert (await ask(shop, action=REMIND)).verdict is Verdict.ALLOW

    await shop.webhook("b", "captured", 4)
    denied = await ask(shop, 5)
    assert (denied.verdict, denied.reason) == (Verdict.DENY, GuardReason.ALREADY_PAID)
    assert denied.truth_version is not None
    assert allowed.truth_version is not None
    assert denied.truth_version > allowed.truth_version
    assert denied.evidence_digest != allowed.evidence_digest


@pytest.mark.asyncio
async def test_asking_changes_no_row_of_any_table(shop: Shop) -> None:
    await ready(shop)
    before = await everything(shop)
    clock = Clock()
    tools = GuardTools(
        shop.account_id,
        guard=guard_of(shop, clock),
        facts=facts_of(shop, clock),
        session_factory=shop.sessions,
        clock=clock,
    )
    named = {"order_id": shop.order_id}
    for action in IntendedAction:
        await ask(shop, action=action)
    await tools.call("may_i_collect", {**named, "intended_action": "charge", "agent": "x"})
    await tools.call("get_purchase_truth", named)
    await tools.call("explain_failure", named)
    await tools.call("get_recovery_receipt", {"receipt_id": str(uuid4())})
    assert await everything(shop) == before


@pytest.mark.asyncio
async def test_postgres_itself_refuses_a_change_while_the_guard_reads(shop: Shop) -> None:
    await ready(shop)
    async with shop.sessions() as session:
        await read_only(session)
        with pytest.raises(DBAPIError, match="read-only transaction"):
            await session.execute(
                update(Purchase).where(Purchase.account_id == shop.account_id).values(status="paid")
            )
    async with shop.sessions() as session:
        await read_only(session)
        with pytest.raises(DBAPIError, match="read-only transaction"):
            await session.execute(select(Purchase.id).limit(1).with_for_update())


@pytest.mark.asyncio
async def test_the_guard_waits_for_no_lock_of_the_product(shop: Shop) -> None:
    case_id = await ready(shop)
    async with shop.sessions.begin() as worker:
        await worker.get_one(RecoveryCase, case_id, with_for_update=True)
        await worker.execute(
            select(Purchase).where(Purchase.account_id == shop.account_id).with_for_update()
        )
        await worker.execute(
            select(PaymentAttempt)
            .where(PaymentAttempt.account_id == shop.account_id)
            .with_for_update()
        )
        assert (await ask(shop)).verdict is Verdict.ALLOW


@pytest.mark.asyncio
async def test_a_purchase_of_another_shop_is_not_known(shop: Shop) -> None:
    await ready(shop)
    answer = await ask(shop, account="acc_somebody_else")
    assert (answer.verdict, answer.reason) == (Verdict.WAIT, GuardReason.NOT_KNOWN)
    assert (answer.truth_version, answer.evidence_digest) == (None, None)


@pytest.mark.parametrize(
    ("words", "verdict", "reason"),
    [
        ("Stop messaging me", Verdict.DENY, GuardReason.ASKED_TO_STOP),
        ("This is fraud, I want a refund", Verdict.DENY, GuardReason.DISPUTE),
        ("I already paid", Verdict.WAIT, GuardReason.MESSAGE_WAITS),
        ("qwerty zxcv", Verdict.WAIT, GuardReason.MESSAGE_WAITS),
    ],
)
@pytest.mark.asyncio
async def test_what_the_customer_wrote_holds_other_agents_back_too(
    shop: Shop, words: str, verdict: Verdict, reason: GuardReason
) -> None:
    await ready(shop)
    await say(shop, words, 2)
    for action in (CHARGE, REMIND):
        answer = await ask(shop, action=action)
        assert (answer.verdict, answer.reason) == (verdict, reason)


@pytest.mark.asyncio
async def test_an_authorised_payment_counts_as_paid(shop: Shop) -> None:
    await ready(shop)
    await shop.webhook("b", "authorized", 2.5)
    # The bank has said yes. For the product that is paid.
    answer = await ask(shop)
    assert (answer.verdict, answer.reason) == (Verdict.DENY, GuardReason.ALREADY_PAID)


@pytest.mark.asyncio
async def test_our_own_open_link_makes_other_agents_wait(shop: Shop) -> None:
    await shop.case_with_link()
    await shop.allow_contact()
    answer = await ask(shop, 4)
    assert (answer.verdict, answer.reason) == (Verdict.WAIT, GuardReason.ALREADY_RUNNING)


@pytest.mark.asyncio
async def test_a_payment_nobody_has_checked_lately_waits(shop: Shop) -> None:
    await ready(shop)
    answer = await ask(shop, 60)
    assert (answer.verdict, answer.reason) == (Verdict.WAIT, GuardReason.TRUTH_TOO_OLD)


@pytest.mark.asyncio
async def test_without_permission_no_agent_may_write(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0)
    await shop.open_case("a", 1)
    answer = await ask(shop, action=REMIND)
    assert (answer.verdict, answer.reason) == (Verdict.DENY, GuardReason.NO_PERMISSION)


@pytest.mark.asyncio
async def test_without_a_case_nothing_is_allowed(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0)
    assert (await ask(shop, 1)).verdict is Verdict.WAIT


@pytest.mark.asyncio
async def test_the_tools_answer_in_plain_json_and_do_not_give_an_old_reason(shop: Shop) -> None:
    await ready(shop)
    clock = Clock()
    tools = GuardTools(
        shop.account_id,
        guard=guard_of(shop, clock),
        facts=facts_of(shop, clock),
        session_factory=shop.sessions,
        clock=clock,
    )
    named = {"order_id": shop.order_id}
    assert await tools.call("explain_failure", named) == {
        "available": False,
        "reason": "not_diagnosed_yet",
    }
    truth = await tools.call("get_purchase_truth", named)
    assert json.loads(json.dumps(truth)) == truth
    assert truth["purchase"] == "every_known_payment_failed"


@pytest.mark.asyncio
async def test_a_diagnosis_is_told_only_while_its_facts_hold(shop: Shop) -> None:
    await ready(shop)
    clock = Clock()
    tools = GuardTools(
        shop.account_id,
        guard=guard_of(shop, clock),
        facts=facts_of(shop, clock),
        session_factory=shop.sessions,
        clock=clock,
    )
    named = {"order_id": shop.order_id}
    async with shop.sessions.begin() as session:
        purchase_id = (await shop.purchase()).id
        await diagnose_and_store(session, purchase_id=purchase_id, as_of=at(3), reader_for=None)
    told = await tools.call("explain_failure", named)
    assert told["available"] is True
    assert json.loads(json.dumps(told)) == told
    await shop.webhook("b", "captured", 4)
    clock.minute = 5
    assert await tools.call("explain_failure", named) == {
        "available": False,
        "reason": "facts_changed_since_the_last_diagnosis",
    }


# --- What the product itself is doing. ----------------------------------------------------------


@pytest.mark.asyncio
async def test_a_link_of_ours_that_is_planned_or_perhaps_made_holds_others_back(
    shop: Shop,
) -> None:
    case_id = await ready(shop)
    action_id = await shop.plan(case_id)
    assert (await ask(shop)).reason is GuardReason.ALREADY_RUNNING
    # Razorpay makes the link and its answer is lost. The case does not name the link then.
    shop.links.lose_next_create_answer = True
    with suppress(RecoveryActionProviderFailure):
        await shop.send_link(action_id)
    assert (await shop.action(action_id)).status == "needs_check"
    assert (await shop.case(case_id)).active_payment_link_id is None
    assert len(shop.links.links) == 1
    for minute in (3.5, 14):
        assert (await ask(shop, minute)).reason is GuardReason.ALREADY_RUNNING


@pytest.mark.asyncio
async def test_what_needs_an_approval_here_is_not_allowed_there(shop: Shop) -> None:
    uncertain = {"error_code": "GATEWAY_ERROR", "error_reason": "payment_timed_out"}
    await ready(shop, extra=uncertain)
    later = 25 * 60.0
    attempt = await shop.attempt("a")
    async with shop.sessions.begin() as session:
        session.add(
            PaymentTruthReconciliationState(
                payment_attempt_id=attempt.id,
                payment_state_version=attempt.state_version,
                last_attempt_at=at(later - 1),
                last_success_at=at(later - 1),
            )
        )
    for action in (CHARGE, REMIND):
        answer = await ask(shop, later, action)
        assert (answer.verdict, answer.reason) == (Verdict.DENY, GuardReason.ONLY_THE_PRODUCT)


@pytest.mark.asyncio
async def test_the_amount_that_needs_an_approval_comes_from_the_settings(shop: Shop) -> None:
    await ready(shop)
    amount = (await shop.purchase()).amount_minor
    asked = Question(shop.account_id, "agent", PurchaseName(shop.order_id), CHARGE, None)
    for threshold, verdict in ((amount, Verdict.DENY), (amount + 1, Verdict.ALLOW)):
        answer = await guard_of(shop, Clock(), threshold=threshold).ask(asked)
        assert answer.verdict is verdict


@pytest.mark.asyncio
async def test_a_repeated_notice_is_no_check_after_a_charge(shop: Shop) -> None:
    await ready(shop)
    clock = Clock()
    guard = guard_of(shop, clock)
    asked = Question(shop.account_id, "agent", PurchaseName(shop.order_id), CHARGE, None)
    assert (await guard.ask(asked)).verdict is Verdict.ALLOW
    await shop.webhook("a", "failed", 5.6)
    clock.minute = 5.7
    assert (await guard.ask(asked)).reason is GuardReason.JUST_ALLOWED
    attempt = await shop.attempt("a")
    async with shop.sessions.begin() as session:
        session.add(
            PaymentTruthReconciliationState(
                payment_attempt_id=attempt.id,
                payment_state_version=attempt.state_version,
                last_attempt_at=at(5.8),
                last_success_at=at(5.8),
            )
        )
    clock.minute = 5.9
    assert (await guard.ask(asked)).verdict is Verdict.ALLOW


@pytest.mark.asyncio
async def test_a_stop_of_the_same_person_or_under_an_old_key_holds_messages_back(
    shop: Shop,
) -> None:
    await ready(shop)
    assert (await ask(shop, action=REMIND)).verdict is Verdict.ALLOW
    async with shop.sessions.begin() as session:
        session.add(
            ContactPermission(
                account_id=shop.account_id,
                contact_fingerprint="f" * 64,
                fingerprint_key_id="an-older-key",
                channel=None,
                decision="withdrawn",
                source="operator",
                evidence="a test",
                recorded_by="a test",
                recorded_at=at(2),
            )
        )
    answer = await ask(shop, action=REMIND)
    assert (answer.verdict, answer.reason) == (Verdict.DENY, GuardReason.NO_PERMISSION)


# --- Promises on the same records. --------------------------------------------------------------


def hold_from(service: PaymentPromises) -> Any:
    async def hold(_: AsyncSession, purchase_id: UUID) -> Any:
        return await service.contact_hold(purchase_id)

    return hold


@pytest.mark.asyncio
async def test_the_promise_is_read_in_the_same_picture_as_the_payments(shop: Shop) -> None:
    """The customer pays while the guard reads. Facts and promise come from one moment."""
    await ready(shop)
    seen: list[object] = []

    async def hold(session: AsyncSession, purchase_id: UUID) -> None:
        await shop.webhook("b", "captured", 2.9)
        seen.append(await session.scalar(text("SHOW transaction_isolation")))
        seen.append(await session.scalar(select(Purchase.status).where(Purchase.id == purchase_id)))

    await guard_of(shop, Clock(), promise_hold=hold).ask(
        Question(shop.account_id, "naive", PurchaseName(shop.order_id), CHARGE)
    )
    assert seen[0] == "repeatable read"
    assert seen[1] != "paid"


async def promised(shop: Shop, words: str, minute: float = 2) -> tuple[PaymentPromises, Any]:
    async with shop.sessions() as session:
        purchase_id = await find_purchase_id(
            session, account_id=shop.account_id, purchase=PurchaseName(shop.order_id)
        )
    service = PaymentPromises(PromisesInMemory(), StoredPayments(shop.sessions), hours=ALWAYS)
    promise = await service.consider(
        PromiseMessage(uuid4(), shop.account_id, purchase_id, words, at(minute)),
        by_rules=read_by_rules(words),
        now=at(minute),
    )
    return service, promise


@pytest.mark.asyncio
async def test_a_promise_holds_another_agent_back_and_ends_after_a_fresh_answer(
    shop: Shop,
) -> None:
    await ready(shop)
    words = "I will pay tomorrow"
    await say(shop, words, 2)
    service, promise = await promised(shop, words)
    assert (promise.state, promise.reason) == (
        PromiseState.NEEDS_PERSON,
        PromiseReason.TOO_FEW_READINGS,
    )
    promise = await service.decide(
        promise.promise_id,
        account_id=shop.account_id,
        expected_version=1,
        day=promise.day,
        operator_id="asha",
        now=at(3),
    )
    clock = Clock()
    guard = guard_of(shop, clock, promise_hold=hold_from(service))
    question = Question(shop.account_id, "naive", PurchaseName(shop.order_id), CHARGE)
    answer = await guard.ask(question)
    assert (answer.reason, answer.try_again_at) == (GuardReason.PROMISED, promise.due_at)

    due = promise.due_at
    attempt = await shop.attempt("a")
    async with shop.sessions.begin() as session:
        # The product has stopped asking about this payment by then.
        session.add(
            PaymentTruthReconciliationState(
                payment_attempt_id=attempt.id,
                payment_state_version=attempt.state_version,
                attempt_count=3,
                last_attempt_at=at(10),
                exhausted_at=at(10),
                blocked_reason=FINISHED_REASON,
                updated_at=at(10),
            )
        )
    assert dict(await service.run_due(clock=lambda: due)) == {"looking": 1}
    # The checks start again, through the same door that every other caller uses.
    async with shop.sessions() as session:
        control = await session.get_one(PaymentTruthReconciliationState, attempt.id)
        assert control.next_retry_at == due
    # The failure from yesterday is no answer from today.
    assert dict(await service.run_due(clock=lambda: due + timedelta(minutes=5))) == {"looking": 1}

    await shop.webhook("b", "captured", (due - at(0)).total_seconds() / 60 + 6)
    assert dict(await service.run_due(clock=lambda: due + timedelta(minutes=15))) == {"paid": 1}
    assert await service.contact_hold(promise.purchase_id) is None


@pytest.mark.asyncio
async def test_a_stop_in_our_records_comes_before_a_promise(shop: Shop) -> None:
    await ready(shop)
    service, promise = await promised(shop, "I will pay tomorrow")
    await say(shop, "Stop messaging me", 3)
    assert await service.give_way(promise.purchase_id, now=at(4)) == 1
    _, late = await promised(shop, "I will pay tomorrow", 5)
    assert (late.state, late.reason) == (PromiseState.OVERRULED, PromiseReason.STOP_FIRST)


@pytest.mark.asyncio
async def test_a_stored_failure_counts_only_when_it_is_newer_than_the_question(shop: Shop) -> None:
    await ready(shop)
    payments = StoredPayments(shop.sessions)
    purchase, attempt = await shop.purchase(), await shop.attempt("a")
    # Only a notice so far. It could be about an old failure and arrive after the question.
    assert await payments.answer(purchase.id, since=at(0)) is PaymentAnswer.UNKNOWN
    async with shop.sessions.begin() as session:
        session.add(
            PaymentTruthReconciliationState(
                payment_attempt_id=attempt.id,
                payment_state_version=attempt.state_version,
                last_attempt_at=at(5),
                last_success_at=at(5),
            )
        )
    assert await payments.answer(purchase.id, since=at(5)) is PaymentAnswer.NOT_PAID
    assert await payments.answer(purchase.id, since=at(6)) is PaymentAnswer.UNKNOWN
