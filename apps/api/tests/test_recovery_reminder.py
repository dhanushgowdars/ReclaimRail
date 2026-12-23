from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.domain.payments import PaymentState
from app.domain.recovery import (
    RecoveryActionProposal,
    RecoveryActionType,
    RecoveryCaseSnapshot,
    RecoveryCaseStatus,
    RecoveryChannel,
    ReminderDecision,
    ReminderOutcome,
    ReminderPolicy,
    ReminderReason,
    decide_reminder,
    evaluate_recovery_proposal,
    first_reminder_time,
)

NOON = datetime(2026, 11, 17, 6, 30, tzinfo=UTC)  # 12:00 in India
HOUR = timedelta(hours=1)
SNAPSHOT = RecoveryCaseSnapshot(
    case_id=uuid4(),
    payment_attempt_id=uuid4(),
    provider_payment_id="pay_1",
    payment_state=PaymentState.FAILED,
    amount_minor=250_000,
    currency="INR",
    payment_method="upi",
    status=RecoveryCaseStatus.WAITING,
    recovery_attempt_count=1,
    customer_contact_allowed=True,
    active_payment_link_id="plink_1",
    customer_message_count=1,
)


def decide(
    snapshot: RecoveryCaseSnapshot = SNAPSHOT,
    *,
    now: datetime = NOON,
    waited: timedelta = 6 * HOUR,
    link_was_sent: bool = True,
    link_left: timedelta | None = 18 * HOUR,
    link_withdrawn: bool = False,
) -> ReminderDecision:
    rules = evaluate_recovery_proposal(
        snapshot,
        RecoveryActionProposal(
            action_type=RecoveryActionType.SEND_RECOVERY_MESSAGE,
            reason="One reminder",
            channel=RecoveryChannel.SMS,
        ),
        evaluated_at=now,
    )
    return decide_reminder(
        snapshot,
        rules,
        first_message_at=now - waited,
        link_was_sent=link_was_sent,
        link_expires_at=now + link_left if link_left is not None else None,
        link_withdrawn=link_withdrawn,
        now=now,
    )


def test_a_quiet_waiting_purchase_gets_its_reminder() -> None:
    assert decide() == ReminderDecision(ReminderOutcome.SEND)


def test_it_is_not_sent_early_or_at_night() -> None:
    early = decide(waited=6 * HOUR - timedelta(seconds=1))
    assert (early.reason, early.check_at) == (
        ReminderReason.NOT_DUE,
        NOON + timedelta(seconds=1),
    )
    night = decide(now=NOON + 9 * HOUR)
    assert (night.reason, night.check_at) == (ReminderReason.NIGHT, NOON + 21 * HOUR)
    assert decide(now=NOON + 9 * HOUR - timedelta(seconds=1)).outcome is ReminderOutcome.SEND
    assert decide(now=NOON - 3 * HOUR).outcome is ReminderOutcome.SEND
    assert decide(now=NOON - 3 * HOUR - timedelta(seconds=1)).reason is ReminderReason.NIGHT


@pytest.mark.parametrize(
    ("decision", "reason"),
    [
        (decide(link_was_sent=False), ReminderReason.LINK_NOT_ACTIVE),
        (decide(link_withdrawn=True), ReminderReason.LINK_NOT_ACTIVE),
        (
            decide(replace(SNAPSHOT, active_payment_link_id=None)),
            ReminderReason.LINK_NOT_ACTIVE,
        ),
        (decide(link_left=None), ReminderReason.LINK_ENDS_SOON),
        (decide(link_left=2 * HOUR - timedelta(seconds=1)), ReminderReason.LINK_ENDS_SOON),
        (decide(replace(SNAPSHOT, purchase_paid=True)), ReminderReason.PURCHASE_PAID),
        (decide(replace(SNAPSHOT, dispute_reported=True)), ReminderReason.DISPUTE),
        (decide(replace(SNAPSHOT, customer_message_count=2)), ReminderReason.CONTACT_LIMIT),
        (
            decide(replace(SNAPSHOT, customer_contact_allowed=False)),
            ReminderReason.PERMISSION_MISSING,
        ),
        (
            decide(replace(SNAPSHOT, status=RecoveryCaseStatus.CANCELLED)),
            ReminderReason.CASE_CLOSED,
        ),
    ],
)
def test_reasons_that_end_the_reminder(decision: ReminderDecision, reason: ReminderReason) -> None:
    assert (decision.outcome, decision.reason) == (ReminderOutcome.NEVER, reason)


@pytest.mark.parametrize(
    ("decision", "reason"),
    [
        (decide(replace(SNAPSHOT, emergency_stops=("global",))), ReminderReason.RULES_REFUSED),
        (
            decide(replace(SNAPSHOT, status=RecoveryCaseStatus.ESCALATED)),
            ReminderReason.WAITING_FOR_PERSON,
        ),
        (
            decide(replace(SNAPSHOT, status=RecoveryCaseStatus.EXECUTING)),
            ReminderReason.CASE_BUSY,
        ),
    ],
)
def test_reasons_that_only_postpone_it(decision: ReminderDecision, reason: ReminderReason) -> None:
    assert (decision.outcome, decision.reason) == (ReminderOutcome.LATER, reason)
    assert decision.check_at == NOON + timedelta(minutes=15)


def test_the_first_look_is_in_the_daytime() -> None:
    assert first_reminder_time(NOON) == NOON + 6 * HOUR
    assert first_reminder_time(NOON + 6 * HOUR) == NOON + 21 * HOUR
    assert first_reminder_time(NOON - 12 * HOUR) == NOON - 3 * HOUR


def test_hours_must_make_sense() -> None:
    with pytest.raises(ValueError, match="range"):
        ReminderPolicy(earliest_hour=21, latest_hour=9)
