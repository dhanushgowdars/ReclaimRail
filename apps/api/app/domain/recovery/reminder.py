"""Rules for the one reminder a customer may get.

The answer is always one of three: send it now, look again later, or never send it.
Nothing here creates a link. A reminder only points at the link the customer has.
"""

from collections.abc import Collection
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final

from app.domain.recovery.contact_hours import DEFAULT_TIMEZONE, ContactHours
from app.domain.recovery.models import (
    TEMPORARY_GUARDRAILS,
    RecoveryCaseSnapshot,
    RecoveryCaseStatus,
    RecoveryGuardrail,
    RecoveryPolicyDecision,
    RecoveryPolicyOutcome,
)

REMINDER_RECHECK: Final = timedelta(minutes=15)


@dataclass(frozen=True, slots=True)
class ReminderPolicy:
    """Chosen before any reminder was measured. See MEASUREMENT-PLAN.md."""

    after_first_message: timedelta = timedelta(hours=6)
    # Local hours in which a reminder may be sent: from, up to.
    earliest_hour: int = 9
    latest_hour: int = 21
    # The customer must have this long to use the link.
    minimum_link_time_left: timedelta = timedelta(hours=2)
    timezone: str = DEFAULT_TIMEZONE

    def __post_init__(self) -> None:
        if self.after_first_message <= timedelta(0) or self.minimum_link_time_left <= timedelta(0):
            raise ValueError("Reminder times must be positive")
        _ = self.hours  # Refuses hours and time zones that do not exist.

    @property
    def hours(self) -> ContactHours:
        return ContactHours(self.timezone, self.earliest_hour, self.latest_hour)

    def within(self, hours: ContactHours) -> "ReminderPolicy":
        """The same policy at the hours of one shop."""
        return replace(
            self,
            timezone=hours.timezone,
            earliest_hour=hours.earliest_hour,
            latest_hour=hours.latest_hour,
        )


DEFAULT_REMINDER_POLICY: Final = ReminderPolicy()


class ReminderOutcome(StrEnum):
    SEND = "send"
    LATER = "later"
    NEVER = "never"


class ReminderReason(StrEnum):
    NOT_DUE = "not_due"
    NIGHT = "outside_contact_hours"
    CASE_BUSY = "case_busy"
    WAITING_FOR_PERSON = "waiting_for_person"
    PAYMENT_BEING_CHECKED = "payment_being_checked"
    RAZORPAY_UNAVAILABLE = "razorpay_unavailable"
    PURCHASE_PAID = "purchase_paid"
    CASE_CLOSED = "case_closed"
    PURCHASE_ENDED = "purchase_ended"
    LINK_NOT_ACTIVE = "link_not_active"
    LINK_ENDS_SOON = "link_ends_soon"
    NO_CONTACT_DETAILS = "no_contact_details"
    PERMISSION_MISSING = "permission_missing"
    PERMISSION_WITHDRAWN = "permission_withdrawn"
    PERMISSION_CANNOT_BE_CHECKED = "permission_cannot_be_checked"
    CONTACT_LIMIT = "contact_limit_reached"
    DISPUTE = "dispute_reported"
    # A payment failed after the link was made, nobody knows why, and nobody decided about it.
    UNCLEAR_FAILURE = "unclear_payment_failure"
    RULES_REFUSED = "rules_refused"
    NOT_ACCEPTED = "message_not_accepted"
    DELIVERY_UNKNOWN = "delivery_unknown"


@dataclass(frozen=True, slots=True)
class ReminderDecision:
    outcome: ReminderOutcome
    reason: ReminderReason | None = None
    check_at: datetime | None = None
    guardrails: tuple[RecoveryGuardrail, ...] = ()

    def __post_init__(self) -> None:
        if (self.outcome is ReminderOutcome.SEND) != (self.reason is None):
            raise ValueError("Only a reminder that is not sent needs a reason")
        if (self.outcome is ReminderOutcome.LATER) != (self.check_at is not None):
            raise ValueError("Only a postponed reminder needs a time")


def within_contact_hours(moment: datetime, policy: ReminderPolicy) -> bool:
    return policy.hours.is_open(moment)


def next_contact_time(moment: datetime, policy: ReminderPolicy) -> datetime:
    """The same moment when it is daytime for the customer, otherwise the next morning."""
    return policy.hours.next_open(moment)


def first_reminder_time(
    first_message_at: datetime, policy: ReminderPolicy = DEFAULT_REMINDER_POLICY
) -> datetime:
    return next_contact_time(first_message_at + policy.after_first_message, policy)


_STOPPED: Final = {
    RecoveryGuardrail.PURCHASE_ALREADY_PAID: ReminderReason.PURCHASE_PAID,
    RecoveryGuardrail.PAYMENT_ALREADY_COMPLETED: ReminderReason.PURCHASE_PAID,
    RecoveryGuardrail.LATE_AUTHORIZATION_DETECTED: ReminderReason.PURCHASE_PAID,
    RecoveryGuardrail.PURCHASE_ENDED: ReminderReason.PURCHASE_ENDED,
    RecoveryGuardrail.DISPUTE_REPORTED: ReminderReason.DISPUTE,
    RecoveryGuardrail.CASE_TERMINAL: ReminderReason.CASE_CLOSED,
    RecoveryGuardrail.CONTACT_CONSENT_MISSING: ReminderReason.PERMISSION_MISSING,
    RecoveryGuardrail.CONTACT_LIMIT_REACHED: ReminderReason.CONTACT_LIMIT,
}


def _never(
    reason: ReminderReason, guardrails: Collection[RecoveryGuardrail] = ()
) -> ReminderDecision:
    return ReminderDecision(ReminderOutcome.NEVER, reason, guardrails=tuple(guardrails))


def later(
    reason: ReminderReason,
    at: datetime,
    guardrails: Collection[RecoveryGuardrail] = (),
) -> ReminderDecision:
    return ReminderDecision(ReminderOutcome.LATER, reason, at, tuple(guardrails))


def decide_reminder(
    snapshot: RecoveryCaseSnapshot,
    rules: RecoveryPolicyDecision,
    *,
    first_message_at: datetime,
    link_was_sent: bool,
    link_expires_at: datetime | None,
    link_withdrawn: bool,
    now: datetime,
    policy: ReminderPolicy = DEFAULT_REMINDER_POLICY,
) -> ReminderDecision:
    """``rules`` is the normal policy answer for sending this customer a message now.

    ``link_was_sent`` is false when the open link is newer than the first message.
    """
    for guardrail, reason in _STOPPED.items():
        if guardrail in rules.guardrails:
            return _never(reason, rules.guardrails)
    # A link we may not name for certain is not reminded of, and none is created.
    if snapshot.active_payment_link_id is None or not link_was_sent or link_withdrawn:
        return _never(ReminderReason.LINK_NOT_ACTIVE)
    if link_expires_at is None or now + policy.minimum_link_time_left > link_expires_at:
        return _never(ReminderReason.LINK_ENDS_SOON)

    check_at = now + REMINDER_RECHECK
    if snapshot.status is RecoveryCaseStatus.ESCALATED or (
        snapshot.status is RecoveryCaseStatus.AWAITING_APPROVAL
    ):
        return later(ReminderReason.WAITING_FOR_PERSON, check_at, rules.guardrails)
    if rules.outcome is not RecoveryPolicyOutcome.ALLOW:
        if set(rules.guardrails) <= TEMPORARY_GUARDRAILS:
            return later(ReminderReason.RULES_REFUSED, check_at, rules.guardrails)
        return _never(ReminderReason.RULES_REFUSED, rules.guardrails)
    if snapshot.status is not RecoveryCaseStatus.WAITING:
        return later(ReminderReason.CASE_BUSY, check_at)

    due = first_message_at + policy.after_first_message
    if now < due:
        return later(ReminderReason.NOT_DUE, next_contact_time(due, policy))
    if not within_contact_hours(now, policy):
        return later(ReminderReason.NIGHT, next_contact_time(now, policy))
    return ReminderDecision(ReminderOutcome.SEND)
