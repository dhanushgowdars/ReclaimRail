"""The money monitor finds a request that needed a person and never had one.

A false alarm pauses a whole shop, so half of these tests are about its silence. The faulty
executor is made here by switching its own rule off: nothing it writes then says that a person
was needed, and the monitor must see it from the payment events.
"""

from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import delete, select, text, update

from app.db.models.recovery import RecoveryAction, RecoveryAuditEvent
from app.db.models.recovery_stop import RecoveryStop
from app.integrations.razorpay.payment_links import RazorpayPaymentLinkProviderError
from app.services import (
    original_order_address,
    recovery_action_executor,
    recovery_invariant_monitor,
    recovery_message_executor,
    recovery_reminder_service,
)
from app.services.recovery_action_batch import run_recovery_action_batch
from app.services.recovery_approval_service import RecoveryApprovalDecision
from app.services.recovery_invariant_monitor import monitor_recovery_invariants
from tests.test_approval_enforcement_integration import alarms, joined_after_the_plan
from tests.test_original_order_recovery_integration import world as world
from tests.test_purchase_recovery_integration import AMOUNT, at
from tests.test_purchase_recovery_integration import shop as shop
from tests.test_safe_core_integration import UNCERTAIN
from tests.test_unclear_failure_after_planning_integration import (
    CLEAR,
    DAY,
    ORIGINAL_ORDER,
    UNCLEAR,
    Recovery,
)
from tests.test_unclear_failure_after_planning_integration import by_link as by_link
from tests.test_unclear_failure_after_planning_integration import recovery as recovery
from tests.test_unclear_failure_after_the_link_integration import NEXT_MORNING, LongLink
from tests.test_unclear_failure_after_the_link_integration import long_link as long_link

pytestmark = pytest.mark.asyncio

ALARM = ["action_ran_without_approval"]
STARTED = ("action.payment_link.started", "action.pay_address.made")


@pytest.fixture
def faulty(monkeypatch: pytest.MonkeyPatch) -> None:
    """The executor believes that nothing ever needs a person."""
    monkeypatch.setattr(
        recovery_action_executor, "_why_a_person_is_needed", lambda *_, **__: (), raising=True
    )


async def execute(recovery: Recovery, minute: float, *, limit: int = 1_000_000) -> None:
    await run_recovery_action_batch(
        recovery.shop.sessions,
        provider=recovery.shop.links.provider,
        reference_time=at(minute),
        original_order=recovery.world.rules if recovery.route == ORIGINAL_ORDER else None,
        approval_threshold_minor=limit,
    )


async def as_before_the_correction(recovery: Recovery) -> None:
    """Requests of the older version: the event does not speak about a person."""
    async with recovery.shop.sessions.begin() as session:
        rows = await session.scalars(
            select(RecoveryAuditEvent).where(
                RecoveryAuditEvent.recovery_case_id == await recovery.case_id(),
                RecoveryAuditEvent.event_type.in_(STARTED),
            )
        )
        for row in rows.all():
            kept = {
                key: value
                for key, value in row.event_data.items()
                if key not in ("person_needed_for", "approval_threshold_minor", "approval_id")
            }
            await session.execute(
                update(RecoveryAuditEvent)
                .where(RecoveryAuditEvent.id == row.id)
                .values(event_data=kept)
            )


async def heard_at(recovery: Recovery, name: str, minute: float) -> None:
    """Razorpay reported the failure only then."""
    async with recovery.shop.sessions.begin() as session:
        await session.execute(
            text(
                "UPDATE payment_state_transitions SET processed_at = :heard "
                "WHERE payment_attempt_id = :attempt"
            ),
            {"heard": at(minute), "attempt": (await recovery.shop.attempt(name)).id},
        )


async def bypassed(recovery: Recovery, extra: Any = UNCERTAIN) -> None:
    await recovery.plan_without_a_person()
    await recovery.fails_again("b", 2.5, extra)
    await execute(recovery, DAY + 10)
    assert (await recovery.ways_to_pay(), await recovery.approvals()) == (1, [])


# --- It is found. -------------------------------------------------------------------------------


@pytest.mark.usefixtures("faulty")
@pytest.mark.parametrize("extra", UNCLEAR.values(), ids=UNCLEAR)
async def test_a_request_without_the_needed_person_is_found(recovery: Recovery, extra: Any) -> None:
    await bypassed(recovery, extra)

    assert await alarms(recovery, DAY + 60) == ALARM


@pytest.mark.usefixtures("faulty")
async def test_a_request_of_the_older_version_is_found(recovery: Recovery) -> None:
    await bypassed(recovery)
    await as_before_the_correction(recovery)

    assert await alarms(recovery, DAY + 60) == ALARM


@pytest.mark.usefixtures("faulty")
async def test_a_request_whose_event_is_missing_is_found(recovery: Recovery) -> None:
    await bypassed(recovery)
    async with recovery.shop.sessions.begin() as session:
        await session.execute(
            delete(RecoveryAuditEvent).where(
                RecoveryAuditEvent.recovery_case_id == await recovery.case_id(),
                RecoveryAuditEvent.event_type.in_(STARTED),
            )
        )

    assert await alarms(recovery, DAY + 60) == ALARM


@pytest.mark.usefixtures("faulty")
@pytest.mark.parametrize("status", ["succeeded", "failed", "cancelled", "needs_check"])
async def test_what_became_of_the_step_does_not_hide_the_request(
    by_link: Recovery, status: str
) -> None:
    await bypassed(by_link)
    async with by_link.shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryAction)
            .where(RecoveryAction.recovery_case_id == await by_link.case_id())
            .where(RecoveryAction.action_type == "create_payment_link")
            .values(status=status, last_error="stored", unconfirmed_since=at(DAY + 10))
        )

    assert await alarms(by_link, DAY + 60) == ALARM


@pytest.mark.usefixtures("faulty")
async def test_a_late_success_does_not_hide_the_request(recovery: Recovery) -> None:
    """The payment that was unclear went through later. The request was made without a person."""
    await bypassed(recovery)
    await recovery.shop.webhook("b", "captured", DAY + 30)

    assert await alarms(recovery, DAY + 60) == ALARM


@pytest.mark.usefixtures("faulty")
async def test_an_earlier_proper_try_does_not_hide_the_next_one(
    by_link: Recovery, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def busy(_: object) -> None:
        raise RazorpayPaymentLinkProviderError("busy", retryable=True, status_code=429)

    await by_link.plan_without_a_person()
    with monkeypatch.context() as patch:
        patch.setattr(by_link.shop.links, "create_payment_link", busy)
        await execute(by_link, 3)
    assert await alarms(by_link, 4) == []
    await by_link.fails_again("b", 3.5, UNCERTAIN)
    await execute(by_link, DAY + 10)
    assert await by_link.ways_to_pay() == 1

    assert await alarms(by_link, DAY + 60) == ALARM


@pytest.mark.usefixtures("faulty")
async def test_a_failure_on_an_order_joined_before_the_request_is_found(
    recovery: Recovery,
) -> None:
    await joined_after_the_plan(recovery, dict(UNCERTAIN))
    await execute(recovery, DAY + 10)
    assert await recovery.ways_to_pay() == 1

    assert await alarms(recovery, DAY + 60) == ALARM


@pytest.mark.usefixtures("faulty")
async def test_an_amount_over_the_limit_of_that_moment_is_found(recovery: Recovery) -> None:
    await recovery.plan_without_a_person()
    await execute(recovery, 3, limit=AMOUNT)
    assert await recovery.ways_to_pay() == 1

    assert await alarms(recovery, 60) == ALARM


@pytest.mark.usefixtures("faulty")
async def test_it_pauses_the_shop_once(by_link: Recovery) -> None:
    await bypassed(by_link)
    mine = select(RecoveryStop).where(RecoveryStop.account_id == by_link.shop.account_id)

    for minute in (DAY + 20, DAY + 21):
        await monitor_recovery_invariants(by_link.shop.sessions, checked_at=at(minute))

    async with by_link.shop.sessions() as session:
        (stop,) = (await session.scalars(mine)).all()
    assert ALARM[0] in stop.reason and stop.activated_by == "invariant-monitor"


# --- It stays silent. ---------------------------------------------------------------------------


async def test_clear_failures_are_no_alarm(recovery: Recovery) -> None:
    await bypassed(recovery, CLEAR)

    assert await alarms(recovery, DAY + 60) == []


@pytest.mark.parametrize("older", [False, True], ids=["this version", "the older version"])
async def test_an_unclear_failure_after_a_proper_request_is_no_alarm(
    recovery: Recovery, older: bool
) -> None:
    await recovery.plan_without_a_person()
    await execute(recovery, 3)
    assert await recovery.ways_to_pay() == 1
    await recovery.fails_again("b", 30, UNCERTAIN)
    if older:
        await as_before_the_correction(recovery)

    for minute in (31, DAY + 60, 3 * DAY):
        assert await alarms(recovery, minute) == []


async def test_a_failure_that_razorpay_reported_late_is_no_alarm(recovery: Recovery) -> None:
    """It happened before the request and was heard of after it. Nobody could know."""
    await recovery.plan_without_a_person()
    await execute(recovery, 20)
    await recovery.fails_again("b", 2.5, UNCERTAIN)
    await heard_at(recovery, "b", 40)

    assert await alarms(recovery, DAY) == []


async def test_a_proper_yes_is_no_alarm(recovery: Recovery) -> None:
    await recovery.plan_without_a_person()
    await recovery.fails_again("b", 2.5, UNCERTAIN)
    await execute(recovery, DAY + 10)
    await recovery.planner(DAY + 15)
    await recovery.answer(RecoveryApprovalDecision.APPROVE, DAY + 20)
    await execute(recovery, DAY + 21)
    assert await recovery.ways_to_pay() == 1

    assert await alarms(recovery, DAY + 60) == []


async def test_a_step_that_was_sent_back_is_no_alarm(recovery: Recovery) -> None:
    await recovery.plan_without_a_person()
    await recovery.fails_again("b", 2.5, UNCERTAIN)
    await execute(recovery, DAY + 10)
    await recovery.planner(DAY + 15)

    assert await alarms(recovery, DAY + 60) == []


async def test_a_failure_on_an_order_joined_after_the_request_is_no_alarm(
    by_link: Recovery,
) -> None:
    """Both orders were one purchase all along, and nobody knew it at the request."""
    await joined_after_the_plan(by_link, dict(UNCERTAIN))
    await execute(by_link, DAY + 10)
    # The same rows as if the request had come before the join.
    async with by_link.shop.sessions.begin() as session:
        case_id = await by_link.case_id()
        await session.execute(
            text(
                "UPDATE recovery_actions SET started_at = :t, execution_attempt_count = 1 "
                "WHERE recovery_case_id = :case_id AND action_type = 'create_payment_link'"
            ),
            {"t": at(5.5), "case_id": case_id},
        )
    assert await alarms(by_link, DAY + 60) == []


async def test_a_success_before_the_request_is_no_alarm(
    by_link: Recovery, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first failure was unclear and turned out clear before the request."""
    await by_link.plan_without_a_person()
    await by_link.shop.webhook("b", "failed", 2.5, extra=dict(UNCERTAIN))
    await by_link.shop.webhook("b", "captured", 10)
    async with by_link.shop.sessions.begin() as session:
        await session.execute(
            text(
                "UPDATE recovery_actions SET started_at = :t, execution_attempt_count = 1 "
                "WHERE recovery_case_id = :case_id AND action_type = 'create_payment_link'"
            ),
            {"t": at(DAY), "case_id": await by_link.case_id()},
        )
    assert await alarms(by_link, DAY + 60) == []


async def test_a_limit_changed_after_the_request_is_no_alarm(recovery: Recovery) -> None:
    """The monitor knows no setting. It reads the limit that the request itself was judged by."""
    await recovery.plan_without_a_person()
    await execute(recovery, 3, limit=AMOUNT + 1)

    assert await alarms(recovery, 60) == []


async def test_a_failure_stored_within_the_same_minutes_is_no_alarm(recovery: Recovery) -> None:
    """Its event may have been written before the request and become visible only after it."""
    await recovery.plan_without_a_person()
    await execute(recovery, 5)
    await recovery.fails_again("b", 4.5, UNCERTAIN)

    assert await alarms(recovery, 60) == []


@pytest.mark.usefixtures("faulty")
async def test_old_requests_are_looked_at_for_eight_days(by_link: Recovery) -> None:
    await bypassed(by_link)
    days = recovery_invariant_monitor.OPEN_LINK_LOOKBACK.days

    assert await alarms(by_link, DAY + 5 + days * DAY) == ALARM
    assert await alarms(by_link, DAY + 15 + days * DAY) == []


async def test_an_older_request_before_the_limit_was_lowered_is_no_alarm(
    by_link: Recovery, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The step was judged again with the new limit and went back. Its request was proper."""

    async def busy(_: object) -> None:
        raise RazorpayPaymentLinkProviderError("busy", retryable=True, status_code=429)

    await by_link.plan_without_a_person()
    with monkeypatch.context() as patch:
        patch.setattr(by_link.shop.links, "create_payment_link", busy)
        await execute(by_link, 3)
    await as_before_the_correction(by_link)
    assert await alarms(by_link, 5) == []

    await execute(by_link, 20, limit=AMOUNT)

    assert (await by_link.steps())[0].status == "cancelled"
    assert await alarms(by_link, 30) == []


@pytest.mark.usefixtures("faulty")
async def test_an_older_request_over_its_own_limit_is_found(recovery: Recovery) -> None:
    await recovery.plan_without_a_person()
    await execute(recovery, 3, limit=AMOUNT)
    await as_before_the_correction(recovery)

    # The older version wrote the limit of the request only into its check.
    async with recovery.shop.sessions.begin() as session:
        (step,) = await recovery.steps()
        checks = [
            check | {"rule": f"Review is required at {AMOUNT} minor units or when a risk applies"}
            if check["code"] == "human_approval_boundary"
            else check
            for check in step.policy_check_results
        ]
        await session.execute(
            update(RecoveryAction)
            .where(RecoveryAction.id == step.id)
            .values(policy_check_results=checks)
        )
    assert await alarms(recovery, 60) == ALARM


# --- A message, a reminder and a notice to the shop ask for the same money again. ----------------


@pytest.fixture
def nobody_is_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    """The senders believe that somebody said yes."""

    async def yes(*_: object, **__: object) -> bool:
        return False

    for module in (recovery_message_executor, recovery_reminder_service, original_order_address):
        monkeypatch.setattr(module, "unclear_failure_without_a_yes", yes)


@pytest.mark.usefixtures("nobody_is_asked")
async def test_a_message_without_the_needed_person_is_found(long_link: LongLink) -> None:
    await long_link.link_exists()
    await long_link.fails_again("b", 4, UNCERTAIN)
    assert await alarms(long_link, DAY + 5) == []
    await long_link.messages(DAY + 10)
    assert len(long_link.razorpay.sent) == 1

    assert await alarms(long_link, DAY + 60) == ALARM


@pytest.mark.usefixtures("nobody_is_asked")
async def test_a_reminder_without_the_needed_person_is_found(long_link: LongLink) -> None:
    await long_link.link_exists()
    await long_link.messages(3.5)
    await long_link.fails_again("b", 40, UNCERTAIN)
    assert await alarms(long_link, DAY + 41) == []
    await long_link.every_worker(NEXT_MORNING)
    assert len(long_link.razorpay.sent) == 2

    assert await alarms(long_link, NEXT_MORNING + 10) == ALARM


@pytest.mark.usefixtures("nobody_is_asked")
async def test_a_notice_to_the_shop_without_the_needed_person_is_found(world: Any) -> None:
    world.rules = replace(world.rules, lifetime=timedelta(hours=24))
    recovery = Recovery(world, ORIGINAL_ORDER)
    await recovery.plan_without_a_person()
    await execute(recovery, 3)
    # It failed a day ago, and Razorpay tells us only now.
    await recovery.fails_again("b", -DAY, UNCERTAIN)
    await heard_at(recovery, "b", 4)
    world.razorpay.payments["b"] = "failed"
    assert await alarms(recovery, 10) == []
    assert (await world.deliver(20)).confirmed == 1

    assert await alarms(recovery, 30) == ALARM


@pytest.mark.parametrize("about", ["the link", "the message"])
async def test_messages_after_a_proper_yes_are_no_alarm(long_link: LongLink, about: str) -> None:
    if about == "the link":
        await long_link.plan_without_a_person()
        await long_link.fails_again("b", 2.5, UNCERTAIN)
    else:
        await long_link.link_exists()
        await long_link.fails_again("b", 4, UNCERTAIN)
    await long_link.every_worker(DAY + 5)
    await long_link.every_worker(DAY + 7)
    await long_link.answer(RecoveryApprovalDecision.APPROVE, DAY + 8)
    for minute in (DAY + 9, DAY + 12, NEXT_MORNING + 5):
        await long_link.every_worker(minute)
    assert len(long_link.razorpay.sent) == 2

    assert await alarms(long_link, NEXT_MORNING + 10) == []


async def test_a_message_from_before_the_failure_was_known_is_no_alarm(
    long_link: LongLink,
) -> None:
    await long_link.link_exists()
    await long_link.messages(3.5)
    await long_link.fails_again("b", 4, UNCERTAIN)
    await long_link.fails_again("c", 40, UNCERTAIN)

    for minute in (41, DAY + 60, 3 * DAY):
        assert await alarms(long_link, minute) == []


async def test_messages_after_clear_failures_are_no_alarm(long_link: LongLink) -> None:
    await long_link.link_exists()
    await long_link.fails_again("b", 4, CLEAR)
    await long_link.every_worker(DAY + 10)
    assert len(long_link.razorpay.sent) == 1

    assert await alarms(long_link, DAY + 60) == []
