"""What only an outage holds back (AR-09). It measures, and nothing rests on it.

Where the outage rule refuses a step, the same policy is asked a second time with the same facts at
the same moment, only without the outage. That second answer is counted and used for nothing.
"""

from collections.abc import Collection
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum

from app.domain.recovery.models import (
    RecoveryActionProposal,
    RecoveryCaseSnapshot,
    RecoveryGuardrail,
    RecoveryPolicyOutcome,
)
from app.domain.recovery.policy import evaluate_recovery_proposal


class HoldPlace(StrEnum):
    PLAN = "plan"
    APPROVAL = "approval"
    # Making the address on the original order, or the link.
    OFFER = "offer"
    # A letter of the shop or a message of ours.
    MESSAGE = "message"
    REMINDER = "reminder"
    # The customer opened our page.
    PAGE = "page"


class HoldRule(StrEnum):
    OUTAGE = "outage"
    # The outage is over, and the purchase waits for its turn.
    TURN = "turn"


class HoldClass(StrEnum):
    # A: without the outage the step would have been allowed, and nobody would have been asked.
    ONLY_OUTAGE = "only_outage"
    # B: a person would have been asked.
    AND_PERSON = "outage_and_person"
    # C: something else refuses it as well.
    OTHER_REASON = "other_reason"


@dataclass(frozen=True, slots=True)
class SecondAnswer:
    rule: HoldRule
    result: HoldClass
    # What else spoke against the step.
    others: tuple[str, ...] = ()


def rule_that_held(guardrails: Collection[RecoveryGuardrail | str]) -> HoldRule | None:
    named = {str(item) for item in guardrails}
    if RecoveryGuardrail.INCIDENT_CIRCUIT_BREAKER.value in named:
        return HoldRule.OUTAGE
    if RecoveryGuardrail.OUTAGE_RESUMING.value in named:
        return HoldRule.TURN
    return None


def without_outage(snapshot: RecoveryCaseSnapshot) -> RecoveryCaseSnapshot:
    """The same facts, as if no outage concerned the purchase now or before."""
    return replace(snapshot, active_incident_severity=None, outage_resume_at=None)


def second_answer(
    snapshot: RecoveryCaseSnapshot,
    proposal: RecoveryActionProposal,
    *,
    rule: HoldRule,
    at: datetime,
    person_needed: bool = False,
    settled: frozenset[RecoveryGuardrail] = frozenset(),
) -> SecondAnswer:
    """``settled``: rules that this place does not ask again, such as the amount on our page."""
    answer = evaluate_recovery_proposal(without_outage(snapshot), proposal, evaluated_at=at)
    others = tuple(item.value for item in answer.guardrails if item not in settled)
    if answer.outcome is not RecoveryPolicyOutcome.ALLOW and others:
        # Only a person may go beyond the amount limit. Everything else refuses.
        asks = answer.outcome is RecoveryPolicyOutcome.ESCALATE
        return SecondAnswer(rule, HoldClass.AND_PERSON if asks else HoldClass.OTHER_REASON, others)
    return SecondAnswer(rule, HoldClass.AND_PERSON if person_needed else HoldClass.ONLY_OUTAGE)
