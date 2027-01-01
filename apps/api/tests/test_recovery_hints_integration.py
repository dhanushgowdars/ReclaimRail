"""A hint from the failed payment to the page, and that it changes nothing else (T-159).

The real services against PostgreSQL. Razorpay and the shop are stand-ins in memory, so this is a
simulation and no evidence about Razorpay, and none that a hint sells anything.
"""

import json
from dataclasses import replace
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.order_registration import OrderRegistration
from app.db.models.original_order import RecoveryCredit, ResumeSession
from app.db.models.recovery import (
    RecoveryAction,
    RecoveryApproval,
    RecoveryAuditEvent,
    RecoveryCase,
)
from app.db.models.recovery_decision import RecoveryDecisionRecord
from app.domain.recovery.original_order import PageAnswer
from app.services import payment_intelligence, recovery_hints
from app.services.contact_permission_service import record_customer_stop
from app.services.payment_intelligence import diagnose_and_store
from app.services.recovery_hints import hint_now
from app.services.recovery_options import permitted_options
from tests.test_exceptions_and_endings_integration import dispute
from tests.test_original_order_recovery_integration import World, failed_payment_of
from tests.test_original_order_recovery_integration import world as world
from tests.test_purchase_recovery_integration import AMOUNT, Shop, at
from tests.test_purchase_recovery_integration import shop as shop
from tests.test_safe_core_integration import ledger

DETAILS = "Please check the details you enter."


@pytest.fixture(autouse=True)
def diagnosing(monkeypatch: pytest.MonkeyPatch) -> None:
    """The diagnosis has its own clock, and these tests have another one."""
    monkeypatch.setattr(payment_intelligence, "utc_now", lambda: at(0))


async def diagnose(shop: Shop, minute: float) -> None:
    purchase = await shop.purchase()
    async with shop.sessions.begin() as session:
        await diagnose_and_store(
            session, purchase_id=purchase.id, as_of=at(minute), reader_for=None
        )


async def decided(world: World, *, hints: bool = True, known: bool = True) -> None:
    world.rules = replace(world.rules, hints=hints)
    if known:
        await diagnose(world.shop, 1)
    await world.intake(2)


async def planned(world: World, *, hints: bool = True, known: bool = True) -> World:
    await decided(world, hints=hints, known=known)
    await world.execute(3)
    assert (await world.deliver(4)).confirmed == 1
    return world


async def options(world: World, minute: float = 2) -> list[str]:
    async with world.shop.sessions() as session:
        decision_id = await session.scalar(
            select(RecoveryDecisionRecord.id)
            .where(RecoveryDecisionRecord.purchase_id == (await world.shop.purchase()).id)
            .order_by(RecoveryDecisionRecord.decided_at.desc())
            .limit(1)
        )
        assert decision_id is not None
        found = await permitted_options(
            session, decision_id=decision_id, now=at(minute), original_order=world.rules
        )
    assert found is not None
    assert not found.allowed or found.allowed[0] == found.fixed
    return [option.key for option in found.allowed]


async def said(world: World) -> tuple[str | None, bool]:
    address = await world.address()
    return address.hint, address.hint_diagnosis_id is not None


async def made(world: World) -> dict[str, object]:
    """What the audit trail says about making the address."""
    async with world.shop.sessions() as session:
        found = await session.scalars(
            select(RecoveryAuditEvent).where(
                RecoveryAuditEvent.recovery_case_id == await world.case_id(),
                RecoveryAuditEvent.event_type == "action.pay_address.made",
            )
        )
        return dict(found.one().event_data)


@pytest.mark.asyncio
async def test_the_whole_way_with_a_hint_ends_in_one_sale_one_receipt_one_delivery(
    world: World,
) -> None:
    shop = world.shop
    await planned(world)
    assert await said(world) == ("correct_details", True)
    assert (await made(world))["hint"] == "correct_details"
    # The shop hears nothing of it, and neither does a customer through the shop.
    (intent,) = world.server.messages
    assert "hint" not in json.dumps(intent) and DETAILS not in json.dumps(intent)

    page = await world.open(5)
    assert (page.answer, page.hint) == (PageAnswer.OPEN, DETAILS)
    assert page.checkout is not None and page.checkout.order_id == shop.order_id
    for reason in ("pin", "bank", "wrong", "declin"):
        assert reason not in page.model_dump_json().replace(shop.order_id, "").lower()

    reported = await world.report("b", 6)
    assert reported is not None
    assert (reported.answer, reported.hint) == (PageAnswer.BEING_CONFIRMED, None)
    await shop.webhook("b", "captured", 6)
    paid = await world.open(7)
    assert (paid.answer, paid.hint) == (PageAnswer.ALREADY_PAID, None)
    await world.settle(8)
    await world.settle(8.5)
    assert await ledger(shop) == {"recovered": AMOUNT}
    assert len(await world.rows(RecoveryCredit)) == 1
    await world.result(9)
    await world.result(20)
    assert [message["type"] for message in world.server.messages] == [
        "recovery.intent",
        "purchase.result",
    ]
    assert shop.links.calls == []


@pytest.mark.asyncio
async def test_off_is_the_behaviour_from_before(world: World) -> None:
    await decided(world, hints=False)
    assert await options(world) == ["original_order/none/first_allowed", "no_contact"]
    await world.execute(3)
    assert await said(world) == (None, False)
    assert set(await made(world)).isdisjoint({"hint", "diagnosis_id"})
    page = await world.open(5)
    assert page.answer is PageAnswer.OPEN and "hint" not in page.model_dump_json()


@pytest.mark.asyncio
async def test_a_hint_changes_no_order_amount_time_approval_or_message(shop: Shop) -> None:
    async def all_of_it(hints: bool) -> list[object]:
        world = await planned(await failed_payment_of(shop), hints=hints)
        address, page = await world.address(), await world.open(5)
        async with shop.sessions() as session:
            actions = await session.execute(
                select(
                    RecoveryAction.action_type,
                    RecoveryAction.status,
                    RecoveryAction.policy_outcome,
                    RecoveryAction.amount_minor,
                ).where(RecoveryAction.recovery_case_id == address.recovery_case_id)
            )
            asked = await session.scalar(
                select(func.count())
                .select_from(RecoveryApproval)
                .join(RecoveryAction, RecoveryAction.id == RecoveryApproval.recovery_action_id)
                .where(RecoveryAction.recovery_case_id == address.recovery_case_id)
            )
            steps = [tuple(row) for row in actions]
        assert (page.hint is not None) is hints
        message = {
            key: value
            for key, value in world.server.messages[0].items()
            if key not in {"event_id", "pay_url", "created_at"}
        }
        same = [
            (address.provider_order_id, address.amount_minor, address.currency),
            (address.created_at, address.expires_at, address.state),
            steps,
            asked,
            message,
            len(world.server.got),
            page.model_dump(mode="json", exclude={"hint"}) | {"hint": None},
        ]
        await shop.cleanup()
        return same

    assert await all_of_it(True) == await all_of_it(False)


@pytest.mark.asyncio
async def test_the_list_has_the_hint_the_same_step_without_it_and_no_contact(world: World) -> None:
    await decided(world)
    hinted = ["original_order/correct_details/first_allowed"]
    assert await options(world) == [*hinted, "original_order/none/first_allowed", "no_contact"]
    world.rules = replace(world.rules, link_fallback=False)
    async with world.shop.sessions.begin() as session:
        await session.execute(
            update(OrderRegistration)
            .where(OrderRegistration.account_id == world.shop.account_id)
            .values(amount_minor=AMOUNT + 100)
        )
    assert await options(world) == [], "a step that nobody can take is not offered with a hint"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "extra",
    [
        {"error_reason": "otp_attempts_exceeded"},
        {"error_reason": "pin_attempts_exceeded"},
        {"error_reason": "bank_cutoff_in_progress"},
        {"error_reason": "bank_not_available"},
        {"error_reason": "never_heard_of"},
        {"error_reason": None},
    ],
    ids=lambda extra: str(extra["error_reason"]),
)
async def test_a_cause_without_its_advice_gives_no_hint_anywhere(
    shop: Shop, extra: dict[str, object]
) -> None:
    await shop.webhook("a", "failed", 0, extra=extra)
    await diagnose(shop, 1)
    async with shop.sessions() as session:
        assert (
            await hint_now(
                session, purchase_id=(await shop.purchase()).id, as_of=at(2), enabled=True
            )
            is None
        )


@pytest.mark.asyncio
async def test_without_a_diagnosis_or_when_reading_it_breaks_there_is_an_address_without_a_hint(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    await planned(world, known=False)
    assert await said(world) == (None, False)
    assert (await world.open(5)).hint is None
    # It is known later. What was made without a hint stays without one.
    await diagnose(world.shop, 6)
    assert (await world.open(7)).hint is None

    async def breaks(session: AsyncSession, **_: object) -> None:
        # A broken statement ends a transaction. The address must still be made in it.
        await session.execute(text("SELECT 1 / 0"))

    monkeypatch.setattr(recovery_hints, "load_known_failure", breaks)
    assert (await world.open(8)).answer is PageAnswer.OPEN


@pytest.mark.asyncio
async def test_a_broken_diagnosis_costs_no_address(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def breaks(session: AsyncSession, **_: object) -> None:
        await session.execute(text("SELECT 1 / 0"))

    monkeypatch.setattr(recovery_hints, "load_known_failure", breaks)
    await decided(world)
    assert await options(world) == ["original_order/none/first_allowed", "no_contact"]
    await world.execute(3)
    assert await said(world) == (None, False)
    assert (await world.open(5)).answer is PageAnswer.OPEN


@pytest.mark.asyncio
@pytest.mark.parametrize("again", [False, True])
async def test_a_newer_failure_takes_the_sentence_away(world: World, again: bool) -> None:
    """Also if the newest diagnosis would give a hint of its own: the page was made for another."""
    await planned(world)
    assert (await world.open(5)).hint == DETAILS
    reason = "incorrect_pin" if again else "transaction_daily_limit_exceeded"
    await world.shop.webhook("b", "failed", 6, extra={"error_reason": reason})
    world.razorpay.payments["b"] = "failed"
    # The facts are new already, and no diagnosis is about them yet.
    assert (await world.open(7)).hint is None
    await diagnose(world.shop, 8)
    page = await world.open(9)
    assert page.hint is None and await said(world) == ("correct_details", True)


@pytest.mark.asyncio
async def test_switching_off_takes_the_sentence_away_at_once(world: World) -> None:
    await planned(world)
    world.rules = replace(world.rules, hints=False)
    page = await world.open(5)
    assert (page.answer, page.hint) == (PageAnswer.OPEN, None)


@pytest.mark.asyncio
@pytest.mark.parametrize("what", ["paid", "stopped", "disputed", "late", "silent"])
async def test_a_closed_page_never_has_a_hint(world: World, what: str) -> None:
    await planned(world)
    minute = 5.0
    if what == "paid":
        await world.shop.webhook("b", "captured", 4.5)
        world.razorpay.payments["b"] = "captured"
    elif what == "stopped":
        async with world.shop.sessions.begin() as session:
            await record_customer_stop(
                session,
                purchase_id=(await world.shop.purchase()).id,
                account_id=world.shop.account_id,
                cases=[await session.get_one(RecoveryCase, await world.case_id())],
                message_id=uuid4(),
                recorded_at=at(4.5),
            )
    elif what == "disputed":
        await dispute(world.shop)
    elif what == "late":
        minute = 120
    else:
        world.razorpay.broken = True
    page = await world.open(minute)
    assert page.answer is not PageAnswer.OPEN
    assert (page.hint, page.checkout) == (None, None)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        "hint = 'other_method'",
        "hint = NULL, hint_diagnosis_id = NULL",
        "hint_diagnosis_id = gen_random_uuid()",
    ],
)
async def test_a_stored_hint_never_changes(world: World, change: str) -> None:
    await planned(world)
    address = await world.address()
    with pytest.raises(DBAPIError):
        async with world.shop.sessions.begin() as session:
            await session.execute(
                text(f"UPDATE resume_sessions SET {change} WHERE id = :id"),  # noqa: S608
                {"id": address.id},
            )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "wrong",
    [
        {"hint": "other_method", "hint_diagnosis_id": None},
        {"hint": "try_later", "hint_diagnosis_id": "known"},
        {"hint": "other_method", "hint_diagnosis_id": uuid4()},
    ],
    ids=["no diagnosis", "no such hint", "unknown diagnosis"],
)
async def test_the_database_takes_no_hint_without_a_known_cause(
    world: World, wrong: dict[str, object]
) -> None:
    await planned(world)
    old = await world.address()
    if wrong.get("hint_diagnosis_id") == "known":
        wrong = wrong | {"hint_diagnosis_id": old.hint_diagnosis_id}
    values = {
        column.name: getattr(old, column.name)
        for column in ResumeSession.__table__.columns
        if column.name not in {"id", "token_sha256", "opened_at", "state"}
    }
    with pytest.raises(DBAPIError, match="known cause|ck_resume_sessions_hint"):
        async with world.shop.sessions.begin() as session:
            session.add(ResumeSession(**values | {"id": uuid4(), "token_sha256": "f" * 64} | wrong))
