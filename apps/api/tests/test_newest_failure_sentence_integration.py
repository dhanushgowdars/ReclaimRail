"""After another failure the page gives the sentence of that failure, or none (AR-02, AR-03).

The real services against PostgreSQL. Razorpay and the shop are stand-ins in memory, so this is a
simulation and no evidence about Razorpay, and none that a sentence sells anything.
"""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Any
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.intelligence import FailureDiagnosis
from app.db.models.original_order import ResumeSessionHint
from app.db.models.recovery import (
    RecoveryAction,
    RecoveryApproval,
    RecoveryAuditEvent,
    RecoveryCase,
)
from app.domain.payments.sequence import Attempt, PaymentSequence, ProviderRead, Report
from app.domain.recovery.original_order import AddressPage, PageAnswer
from app.domain.strategy.options import Hint
from app.services import page_sentences, payment_intelligence, recovery_hints
from app.services.contact_permission_service import record_customer_stop
from app.services.page_sentences import sentence_now
from app.services.recovery_approval_service import RecoveryApprovalDecision
from tests.test_exceptions_and_endings_integration import dispute
from tests.test_original_order_recovery_integration import World, failed_payment_of, reported
from tests.test_original_order_recovery_integration import world as world
from tests.test_purchase_recovery_integration import Shop, at
from tests.test_purchase_recovery_integration import shop as shop
from tests.test_recovery_hints_integration import diagnose, planned
from tests.test_unclear_failure_after_planning_integration import DAY, ORIGINAL_ORDER, Recovery

pytestmark = pytest.mark.asyncio

DETAILS, OTHER_WAY = "Please check the details you enter.", "You can also pay in another way."
PIN = {"error_code": "BAD_REQUEST_ERROR", "error_reason": "incorrect_pin"}
NO_MONEY = {"error_code": "BAD_REQUEST_ERROR", "error_reason": "insufficient_funds"}
DAY_LIMIT = {
    "error_code": "BAD_REQUEST_ERROR",
    "error_reason": "transaction_daily_limit_exceeded",
}


@pytest.fixture(autouse=True)
def diagnosing(monkeypatch: pytest.MonkeyPatch) -> None:
    """The diagnosis has its own clock, and these tests have another one."""
    monkeypatch.setattr(payment_intelligence, "utc_now", lambda: at(0))


@pytest_asyncio.fixture
async def page(world: World) -> AsyncIterator[World]:
    """An address made for a wrong PIN, with both switches on."""
    world.rules = replace(world.rules, newest_hint=True)
    yield await planned(world)


async def fails(world: World, name: str, minute: float, extra: dict[str, Any]) -> None:
    await world.shop.webhook(name, "failed", minute, extra=extra)
    world.razorpay.payments[name] = "failed"


async def given(world: World) -> list[tuple[str, str]]:
    """Each stored sentence, with what the diagnosis beside it is about."""
    async with world.shop.sessions() as session:
        rows = await session.execute(
            select(ResumeSessionHint.hint, FailureDiagnosis.about, FailureDiagnosis.records)
            .join(FailureDiagnosis, FailureDiagnosis.id == ResumeSessionHint.diagnosis_id)
            .where(ResumeSessionHint.resume_session_id == (await world.address()).id)
            .order_by(ResumeSessionHint.given_at)
        )
        names = {world.shop.payment_id(name): name for name in ("a", "b", "c")}
        return [(hint, names[records[about]]) for hint, about, records in rows.tuples()]


async def told(world: World) -> list[tuple[str, Any]]:
    async with world.shop.sessions() as session:
        found = await session.scalars(
            select(RecoveryAuditEvent)
            .where(
                RecoveryAuditEvent.recovery_case_id == await world.case_id(),
                RecoveryAuditEvent.event_type == page_sentences.GIVEN_EVENT,
            )
            .order_by(RecoveryAuditEvent.sequence_number)
        )
        return [(row.event_data["hint"], row.occurred_at) for row in found]


async def everything_else(world: World) -> list[object]:
    """Address, steps, approvals and messages. A sentence must not touch any of them."""
    address = await world.address()
    async with world.shop.sessions() as session:
        case = RecoveryAction.recovery_case_id == address.recovery_case_id
        steps = await session.execute(
            select(RecoveryAction.id, RecoveryAction.status, RecoveryAction.amount_minor)
            .where(case)
            .order_by(RecoveryAction.id)
        )
        asked = await session.scalars(
            select(RecoveryApproval.id).where(
                RecoveryApproval.recovery_case_id == address.recovery_case_id
            )
        )
        return [
            (address.id, address.provider_order_id, address.amount_minor, address.expires_at),
            (address.hint, address.hint_diagnosis_id, address.token_sha256),
            [tuple(row) for row in steps],
            list(asked),
            list(world.server.messages),
            world.shop.links.calls.copy(),
        ]


@pytest.mark.parametrize(
    ("first", "second", "sentence", "hint"),
    [
        (PIN, NO_MONEY, OTHER_WAY, "other_method"),
        (NO_MONEY, PIN, DETAILS, "correct_details"),
        (PIN, PIN, DETAILS, "correct_details"),
    ],
)
async def test_the_page_gives_the_sentence_of_the_newest_failure(
    shop: Shop, first: dict[str, Any], second: dict[str, Any], sentence: str, hint: str
) -> None:
    world = await _with(shop, first)
    world.rules = replace(world.rules, newest_hint=True)
    await planned(world)
    opened = await world.open(5)
    assert opened.hint == (DETAILS if first is PIN else OTHER_WAY)
    before, reads = await everything_else(world), world.razorpay.reads

    await fails(world, "b", 6, second)
    # Nobody diagnosed it: the worker looks once a minute and the customer is faster.
    again = await world.open(6.5)
    assert (again.answer, again.hint) == (PageAnswer.OPEN, sentence)
    assert world.razorpay.reads == reads + 1, "one question for each opening, as before"
    assert await everything_else(world) == before
    assert (await given(world))[-1] == (hint, "b") and len(await given(world)) == 2
    assert (await told(world))[-1] == (hint, at(6.5))

    # Open it again: the same sentence and no second row.
    assert (await world.open(8)).hint == sentence
    assert (len(await given(world)), len(await told(world))) == (2, 2)


async def _with(shop: Shop, first: dict[str, Any]) -> World:
    """The same start, but the first failure keeps its own reason."""
    world = await failed_payment_of(shop)
    async with shop.sessions.begin() as session:
        await session.execute(
            text(
                "UPDATE webhook_events SET payload = jsonb_set(payload, "
                "'{payload,payment,entity,error_reason}', to_jsonb(CAST(:reason AS text))) "
                "WHERE account_id = :account"
            ),
            {"reason": first["error_reason"], "account": shop.account_id},
        )
        await session.execute(
            text("UPDATE payment_attempts SET error_reason = :reason WHERE account_id = :account"),
            {"reason": first["error_reason"], "account": shop.account_id},
        )
    return world


@pytest.mark.parametrize(
    "second",
    [
        DAY_LIMIT,
        {"error_code": "GATEWAY_ERROR", "error_reason": "payment_timed_out"},
        {"error_code": "BAD_REQUEST_ERROR", "error_reason": "payment_risk_check_failed"},
        {"error_code": "BAD_REQUEST_ERROR", "error_reason": None},
    ],
    ids=["another way is advised", "vague", "risk check", "no reason"],
)
async def test_advice_never_shortens_the_wait(page: World, second: dict[str, Any]) -> None:
    assert (await page.open(5)).hint == DETAILS
    await fails(page, "b", 6, second)
    for minute in (7, 30, 59):
        closed = await page.open(minute)
        assert (closed.answer, closed.hint, closed.checkout) == (PageAnswer.WAIT, None, None)
    assert len(await given(page)) == 1


async def test_after_the_wait_and_a_yes_the_new_page_names_the_other_way(world: World) -> None:
    world.rules = replace(world.rules, hints=True, newest_hint=True)
    recovery = Recovery(world, ORIGINAL_ORDER)
    await recovery.plan_without_a_person()
    await fails(world, "b", 2.5, DAY_LIMIT)
    await recovery.worker(5)
    await recovery.only_the_planner_runs(20, 70, 370)
    await recovery.nothing_may_leave_before_a_person_answers(DAY + 5)
    await recovery.answer(RecoveryApprovalDecision.APPROVE, DAY + 7)
    await recovery.worker(DAY + 8)
    opened = await world.open(DAY + 10)
    assert (opened.answer, opened.hint) == (PageAnswer.OPEN, OTHER_WAY)
    assert await given(world) == [("other_method", "b")]


@pytest.mark.parametrize("what", ["paid", "disputed", "late", "silent"])
async def test_a_closed_page_gives_no_sentence(page: World, what: str) -> None:
    await page.open(5)
    await fails(page, "b", 6, NO_MONEY)
    minute = 7.0
    if what == "paid":
        await page.shop.webhook("c", "captured", 6.5)
        page.razorpay.payments["c"] = "captured"
    elif what == "disputed":
        await dispute(page.shop)
    elif what == "late":
        minute = 120
    else:
        page.razorpay.broken = True
    closed = await page.open(minute)
    assert closed.answer is not PageAnswer.OPEN
    assert (closed.hint, closed.checkout, len(await given(page))) == (None, None, 1)


async def test_with_the_switch_off_the_sentence_only_disappears(page: World) -> None:
    page.rules = replace(page.rules, newest_hint=False)
    first = await page.open(5)
    await fails(page, "b", 6, NO_MONEY)
    second = await page.open(7)
    assert (first.hint, second.hint) == (DETAILS, None)
    assert second.model_dump_json() == first.model_copy(update={"hint": None}).model_dump_json()
    assert (await given(page), await told(page)) == ([], [])


async def test_the_switch_for_all_hints_also_stops_this_one(page: World) -> None:
    page.rules = replace(page.rules, hints=False)
    await fails(page, "b", 5, NO_MONEY)
    assert ((await page.open(6)).hint, await given(page)) == (None, [])


async def test_a_page_made_without_a_hint_can_get_one(world: World) -> None:
    world.rules = replace(world.rules, newest_hint=True)
    await planned(world, known=False)
    assert (await world.address()).hint is None
    assert (await world.open(5)).hint == DETAILS
    assert (await world.address()).hint is None


async def test_an_older_try_that_fails_last_takes_the_sentence_away(page: World) -> None:
    """The rules explain the try that was made last. Here another one failed after it."""
    await page.open(5)
    await fails(page, "b", 6, NO_MONEY)
    made = int(at(5.5).timestamp())
    await fails(page, "c", 7, PIN | {"created_at": made})
    opened = await page.open(8)
    assert (opened.answer, opened.hint) == (PageAnswer.OPEN, None)
    assert len(await given(page)) == 1


@pytest.mark.parametrize("where", ["diagnosis", "reading", "storing", "too slow"])
async def test_an_error_costs_the_sentence_and_nothing_else(
    page: World, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    async def breaks(session: AsyncSession, *_: object, **__: object) -> None:
        # A broken statement ends a transaction.
        await session.execute(text("SELECT 1 / 0"))

    async def slow(session: AsyncSession, *_: object, **__: object) -> None:
        await session.execute(text("SELECT pg_sleep(5)"))

    if where == "diagnosis":
        monkeypatch.setattr(page_sentences, "diagnose_and_store", breaks)
    elif where == "reading":
        monkeypatch.setattr(recovery_hints, "load_known_failure", breaks)
    elif where == "storing":
        monkeypatch.setattr(page_sentences, "append_recovery_audit_event", breaks)
    else:
        monkeypatch.setattr(page_sentences, "SECONDS_FOR_A_SENTENCE", 0.2)
        monkeypatch.setattr(page_sentences, "diagnose_and_store", slow)
    opened = await page.open(5)
    assert (opened.answer, opened.hint) == (PageAnswer.OPEN, None)
    assert opened.checkout is not None and opened.checkout.order_id == page.shop.order_id
    assert ((await page.address()).state, await given(page)) == ("opened", [])
    monkeypatch.undo()
    monkeypatch.setattr(payment_intelligence, "utc_now", lambda: at(0))
    assert (await page.open(7)).hint == DETAILS


async def test_a_diagnosis_that_arrives_while_razorpay_is_asked_is_used(
    page: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    await page.open(5)
    await fails(page, "b", 6, NO_MONEY)
    real = page.razorpay.fetch_order

    async def meanwhile(order_id: str) -> Any:
        await diagnose(page.shop, 6.5)
        return await real(order_id)

    monkeypatch.setattr(page.razorpay, "fetch_order", meanwhile)
    assert (await page.open(7)).hint == OTHER_WAY
    async with page.shop.sessions() as session:
        rows = await session.scalars(
            select(FailureDiagnosis.number).where(
                FailureDiagnosis.purchase_id == (await page.shop.purchase()).id
            )
        )
        assert sorted(rows) == [1, 2], "the opening stored no second one"


async def test_many_at_once_make_one_row_and_one_entry(page: World) -> None:
    await page.open(5)
    await fails(page, "b", 6, NO_MONEY)
    address_id = (await page.address()).id
    found = await asyncio.gather(
        *(sentence_now(page.shop.sessions, address_id, now=at(7)) for _ in range(5)),
        diagnose(page.shop, 7),
        return_exceptions=True,
    )
    # Losing the race costs one page its sentence at most, never an error for the customer.
    assert set(found[:5]) <= {Hint.OTHER_METHOD, Hint.NONE} and Hint.OTHER_METHOD in found
    assert (await given(page))[1:] == [("other_method", "b")]
    assert len(await told(page)) == 2


async def test_a_reported_payment_gives_no_sentence(page: World) -> None:
    await page.open(5)
    await fails(page, "b", 6, NO_MONEY)
    answered = await page.report("c", 6.5)
    assert isinstance(answered, AddressPage) and answered.hint is None
    said = await sentence_now(page.shop.sessions, (await page.address()).id, now=at(7))
    assert (said, len(await given(page))) == (Hint.NONE, 1)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE resume_session_hints SET hint = 'other_method' WHERE resume_session_id = :address",
        "INSERT INTO resume_session_hints (resume_session_id, diagnosis_id, hint, given_at) "
        "SELECT resume_session_id, diagnosis_id, hint, given_at FROM resume_session_hints "
        "WHERE resume_session_id = :address",
        "INSERT INTO resume_session_hints (resume_session_id, diagnosis_id, hint, given_at) "
        "SELECT resume_session_id, :other, hint, given_at FROM resume_session_hints "
        "WHERE resume_session_id = :address",
        "UPDATE resume_session_hints SET given_at = now() WHERE resume_session_id = :address",
    ],
)
async def test_the_database_keeps_each_sentence_as_it_was(page: World, statement: str) -> None:
    await page.open(5)
    with pytest.raises(DBAPIError):
        async with page.shop.sessions.begin() as session:
            values = {"address": (await page.address()).id, "other": uuid4()}
            await session.execute(
                text(statement), {k: v for k, v in values.items() if f":{k}" in statement}
            )


# --- Found by the review. -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("other", "last"),
    [
        ([("webhook", 5)], True),
        ([("webhook", 7)], False),
        ([("webhook", 6)], False),
        # Razorpay's answer about a payment names the time it was made, not the time it failed.
        ([("provider_api", 5)], False),
        ([("webhook", 7), ("provider_api", 5)], False),
        ([("webhook", 5), ("provider_api", 4)], True),
        ([], False),
    ],
)
async def test_which_try_failed_last_is_known_only_from_events(
    other: list[tuple[str, int]], last: bool
) -> None:
    def tried(label: str, made: float, told: list[tuple[str, int]]) -> Attempt:
        reports = tuple(
            Report(f"{label}/report-{number}", source, at(minute), error_reason="incorrect_pin")  # type: ignore[arg-type]
            for number, (source, minute) in enumerate(told, start=1)
        )
        return Attempt(
            label=label,
            made_at=at(made),
            method="upi",
            state="failed",
            provider_read=ProviderRead.ANSWERED,
            reports=reports,
        )

    older, newest = tried("attempt-1", 4, other), tried("attempt-2", 5.5, [("webhook", 6)])
    surely = payment_intelligence._surely_failed_last
    assert surely(PaymentSequence((older, newest)), "attempt-2") is last
    assert surely(PaymentSequence((newest,)), "attempt-2") is True


@pytest.mark.parametrize("what", ["stop", "dispute", "new order"])
async def test_what_happens_after_the_opening_takes_the_sentence_away(
    page: World, what: str
) -> None:
    await page.open(5)
    await fails(page, "b", 6, NO_MONEY)
    address = await page.address()
    if what == "stop":
        async with page.shop.sessions.begin() as session:
            await record_customer_stop(
                session,
                purchase_id=address.purchase_id,
                account_id=page.shop.account_id,
                cases=[await session.get_one(RecoveryCase, address.recovery_case_id)],
                message_id=uuid4(),
                recorded_at=at(6.5),
            )
    elif what == "dispute":
        await dispute(page.shop)
    else:
        await reported(page.shop, order_id=f"{page.shop.order_id}n", minute=6.5)
    assert await sentence_now(page.shop.sessions, address.id, now=at(7)) is Hint.NONE
    assert (len(await given(page)), len(await told(page))) == (1, 1)


async def test_a_sentence_never_ends_another_change_in_a_deadlock(
    page: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A join takes the steps first and then the case. So does the sentence."""
    await page.open(5)
    await fails(page, "b", 6, NO_MONEY)
    address, inside = await page.address(), asyncio.Event()
    real = page_sentences.hint_now

    async def slowly(*args: Any, **values: Any) -> Any:
        inside.set()
        await asyncio.sleep(0.3)
        return await real(*args, **values)

    async def join() -> None:
        await inside.wait()
        async with page.shop.sessions.begin() as session:
            case = address.recovery_case_id
            for model, column in (
                (RecoveryAction, RecoveryAction.recovery_case_id),
                (RecoveryCase, RecoveryCase.id),
            ):
                await session.execute(select(model).where(column == case).with_for_update())

    monkeypatch.setattr(page_sentences, "hint_now", slowly)
    said, _ = await asyncio.gather(sentence_now(page.shop.sessions, address.id, now=at(7)), join())
    assert said is Hint.OTHER_METHOD
