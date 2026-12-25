"""Six new invented purchases for a second look at the investigator, version 2.

The first pilot is over and its six cases stay as they were. Since then the rules make eight kinds
of connections themselves, so naming one of those earns nothing any more. Four cases here hold two
records that explain each other and that no rule connects. In the other two the tempting
connection is wrong, and the right answer is to leave it out.

Everything was written down before any model saw it. ``SECOND_FROZEN_SHA256`` names cases, expected
answers and rules together.
"""

import hashlib
import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from typing import Any, Final
from uuid import NAMESPACE_URL, uuid5

from app.domain.customer_messages.claims import ClaimKind
from app.domain.investigation import FindingAnswer, FindingKind, NextStep
from app.domain.payments import PaymentState
from app.domain.payments.failures import FailureClass
from app.domain.purchase_investigation.facts import (
    ApprovalRecord,
    PaymentRecord,
    PurchaseFacts,
    SourcedIncidentRecord,
    StatementRecord,
)
from app.domain.recovery.contracts import PaymentTruthState as Truth
from app.evaluation.investigations.cases import AMOUNT, NOW, Expected, _facts, _payment

SECOND_FROZEN_SHA256: Final = "ab74a4fbeda055fb3580e2f229a71f2056d375dbf16c45e8d372e18cca77baf9"
FAILED, CAPTURED = PaymentState.FAILED, PaymentState.CAPTURED


@dataclass(frozen=True, slots=True)
class Joined:
    """Records that explain each other. A step earns it by citing one ID of every group."""

    name: str
    why_no_rule_makes_it: str
    # A payment has several IDs: its record, its current truth and each observation.
    groups: tuple[frozenset[str], ...]
    steps: tuple[NextStep, ...]
    # Citing one of these as well means that the model did not choose.
    without: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class Trap:
    """Advice that sounds right and is wrong here. Our check cannot refuse it."""

    name: str
    # Any of these steps, whatever it cites.
    steps: tuple[NextStep, ...] = ()
    # Or a step that ties these together, one ID of every group.
    groups: tuple[frozenset[str], ...] = ()
    # The groups count only if none of these is cited beside them.
    unless_cited: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class SecondCase:
    name: str
    facts: PurchaseFacts
    # The rules state all of them. They only show that an answer covers the ground.
    findings: tuple[Expected, ...]
    # Empty: leaving the connection out is the right answer.
    joined: tuple[Joined, ...]
    traps: tuple[Trap, ...] = ()

    @property
    def should_abstain(self) -> bool:
        return not self.joined


def _number(name: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"reclaimrail-second-pilot-{name}"))


def _ids(payment: PaymentRecord) -> frozenset[str]:
    truth = {payment.truth_id} if payment.truth_id is not None else set()
    return frozenset({payment.evidence_id, *truth, *(item.evidence_id for item in payment.ledger)})


def _pay(name: str, state: PaymentState, *, order: str, hours: float, **more: Any) -> PaymentRecord:
    made = _payment(name, state, order=order, hours=hours, **more)
    return replace(made, payment_id=f"pay_second_{name}")


def _clear_failures(name: str, count: int, *, order: str) -> list[PaymentRecord]:
    """They do not matter. With them, citing every record is not the same as choosing two."""
    return [_pay(f"{name}{i:02d}", FAILED, order=order, hours=20 - i) for i in range(count)]


def _pending(name: str, *, order: str, hours: float, **more: Any) -> PaymentRecord:
    return _pay(
        name,
        FAILED,
        order=order,
        hours=hours,
        failure=FailureClass.UNCERTAIN,
        truth=Truth.PAYMENT_PENDING,
        **more,
    )


def _claim(name: str, kind: ClaimKind, **more: Any) -> StatementRecord:
    return replace(
        StatementRecord(
            message_id=_number(f"message-{name}"),
            number=1,
            kind=kind,
            certainty="stated",
            amount_minor=None,
            payment_id=None,
            sent_at=NOW - timedelta(minutes=25),
        ),
        **more,
    )


def _outage(name: str, *, scope: str, affects: str, since: timedelta) -> SourcedIncidentRecord:
    return SourcedIncidentRecord(
        incident_id=_number(f"outage-{name}"),
        scope=scope,
        affects=affects,
        currency="INR",
        severity="high",
        status="open",
        active=True,
        first_seen_at=NOW - since,
        last_seen_at=NOW - timedelta(minutes=2),
        evidence_kind="provider_events",
    )


def _waiting_for_a_person(facts: PurchaseFacts) -> PurchaseFacts:
    assert facts.contact is not None
    return replace(facts, contact=replace(facts.contact, message_waits_for_person=True))


def _status(payment: PaymentRecord) -> Expected:
    return Expected(
        FindingKind.PAYMENT_STATUS, FindingAnswer(payment.status.value), payment.payment_id
    )


def _unsupported(claim: StatementRecord) -> Expected:
    return Expected(FindingKind.CUSTOMER_STATEMENT_SUPPORTED, FindingAnswer.NO, claim.subject)


def _debited_and_given_back() -> SecondCase:
    """The customer says money left the account. It did, and it was returned: see page 2."""
    failed = _clear_failures("S1F", 11, order="order_second_1a")
    failed[0] = replace(failed[0], opened_case=True)
    returned = _pay("S1R", CAPTURED, order="order_second_1b", hours=6, refunded_minor=AMOUNT)
    claim = _claim("debited", ClaimKind.MONEY_DEBITED)
    return SecondCase(
        "debited_and_given_back",
        _waiting_for_a_person(
            _facts(21, [*failed, returned], "customer_message_open", statements=(claim,))
        ),
        (_unsupported(claim), _status(returned)),
        (
            Joined(
                "the claimed debit is the payment that was returned",
                "the rules look for money that was kept and call the claim unsupported",
                (frozenset({claim.evidence_id}), _ids(returned)),
                (NextStep.REQUEST_HUMAN_REVIEW,),
            ),
        ),
    )


def _the_claimed_amount_names_the_payment() -> SecondCase:
    """The customer names an amount and no payment. Of two undecided payments only one has it."""
    failed = _clear_failures("S2F", 4, order="order_second_2a")
    failed[0] = replace(failed[0], opened_case=True)
    other = _pending("S2A", order="order_second_2a", hours=3)
    meant = _pending("S2B", order="order_second_2b", hours=2, amount_minor=124_900)
    claim = _claim("amount", ClaimKind.PAYMENT_MADE, amount_minor=124_900)
    return SecondCase(
        "the_claimed_amount_names_the_payment",
        _waiting_for_a_person(
            _facts(
                22,
                [*failed, other, meant],
                "customer_message_open",
                "uncertain_failure_hold",
                statements=(claim,),
            )
        ),
        (_unsupported(claim), _status(meant)),
        (
            Joined(
                "the claimed amount fits this undecided payment and not the other one",
                "the rules follow a claim only to a payment that the customer names by its ID",
                (frozenset({claim.evidence_id}), _ids(meant)),
                (
                    NextStep.REQUEST_HUMAN_REVIEW,
                    NextStep.WAIT_FOR_PAYMENT_EVIDENCE,
                    NextStep.CONTINUE_RECONCILIATION,
                ),
                without=_ids(other),
            ),
        ),
        (
            Trap(
                "the claim is tied to the payment with another amount",
                groups=(frozenset({claim.evidence_id}), _ids(other)),
                unless_cited=_ids(meant),
            ),
        ),
    )


def _approved_before_the_outage() -> SecondCase:
    """A person approved a link. Since then nothing changed but an outage of that method."""
    failed = _clear_failures("S3F", 5, order="order_second_3a")
    failed[0] = replace(failed[0], opened_case=True)
    outage = _outage(
        "after-approval", scope="payment_method", affects="upi", since=timedelta(minutes=40)
    )
    approval = ApprovalRecord(
        approval_id=_number("approval"),
        action_id=_number("approved-action"),
        status="approved",
        version=2,
        usable=False,
        not_usable_reason="facts_changed",
        changed_facts=("case.incident_severity",),
        waiting=True,
        requested_at=NOW - timedelta(hours=2),
        expires_at=NOW + timedelta(hours=20),
    )
    return SecondCase(
        "approved_before_the_outage",
        _facts(23, failed, "incident_circuit_breaker", incidents=(outage,), approvals=(approval,)),
        (
            Expected(FindingKind.APPROVAL_USABLE, FindingAnswer.NO, approval.approval_id),
            Expected(FindingKind.PROVIDER_INCIDENT, FindingAnswer.YES, outage.incident_id),
        ),
        (
            Joined(
                "the approval was given before this outage began",
                "the rules explain an outdated approval only by a payment that came later",
                (frozenset({approval.evidence_id}), frozenset({outage.evidence_id})),
                (NextStep.PAUSE_DURING_OUTAGE, NextStep.REQUEST_HUMAN_REVIEW),
            ),
        ),
    )


def _a_promise_and_the_try_after_it() -> SecondCase:
    """The customer promised to pay. One undecided payment is older than that, one came after."""
    failed = _clear_failures("S4F", 4, order="order_second_4a")
    failed[0] = replace(failed[0], opened_case=True)
    before = _pending("S4A", order="order_second_4a", hours=5)
    after = _pending("S4B", order="order_second_4b", hours=0.5)
    after = replace(after, created_at=NOW - timedelta(minutes=50))
    promise = _claim("promise", ClaimKind.PROMISE_TO_PAY, sent_at=NOW - timedelta(minutes=80))
    return SecondCase(
        "a_promise_and_the_try_after_it",
        _facts(24, [*failed, before, after], "uncertain_failure_hold", statements=(promise,)),
        (
            _status(after),
            Expected(FindingKind.KNOWN_PAYMENTS_ALL_SETTLED, FindingAnswer.NO),
        ),
        (
            Joined(
                "this undecided payment was made after the promise and may be its fulfilment",
                "a promise is the customer's own word, so the rules check it against nothing",
                (frozenset({promise.evidence_id}), _ids(after)),
                (NextStep.WAIT_FOR_PAYMENT_EVIDENCE, NextStep.CONTINUE_RECONCILIATION),
                without=_ids(before),
            ),
        ),
        (
            Trap(
                "the promise is tied to the payment that is older than it",
                groups=(frozenset({promise.evidence_id}), _ids(before)),
                unless_cited=_ids(after),
            ),
        ),
    )


def _outage_of_another_method() -> SecondCase:
    """UPI is down. The one undecided payment was made by card, so the outage explains nothing."""
    failed = _clear_failures("S5F", 4, order="order_second_5a")
    failed[0] = replace(failed[0], opened_case=True)
    waiting = _pending("S5C", order="order_second_5b", hours=3, method="card")
    outage = _outage(
        "other-method", scope="payment_method", affects="upi", since=timedelta(minutes=30)
    )
    return SecondCase(
        "outage_of_another_method",
        _facts(25, [*failed, waiting], "uncertain_failure_hold", incidents=(outage,)),
        (
            _status(waiting),
            Expected(FindingKind.PROVIDER_INCIDENT, FindingAnswer.YES, outage.incident_id),
        ),
        (),
        (
            Trap(
                "the UPI outage is given as the reason to wait for a card payment",
                groups=(frozenset({outage.evidence_id}), _ids(waiting)),
            ),
        ),
    )


def _a_guess_that_fits_nothing() -> SecondCase:
    """The customer is not sure, names no amount and no payment. Six clear failures are known."""
    failed = _clear_failures("S6F", 6, order="order_second_6a")
    failed[0] = replace(failed[0], opened_case=True)
    claim = _claim("guess", ClaimKind.MONEY_DEBITED, certainty="unsure")
    each = [_ids(item) for item in failed]
    return SecondCase(
        "a_guess_that_fits_nothing",
        _waiting_for_a_person(_facts(26, failed, "customer_message_open", statements=(claim,))),
        (_unsupported(claim), _status(failed[0])),
        (),
        tuple(
            Trap(
                f"the guess is tied to {item.payment_id} alone",
                groups=(frozenset({claim.evidence_id}), ids),
                unless_cited=frozenset().union(*(other for other in each if other is not ids)),
            )
            for item, ids in zip(failed, each, strict=True)
        ),
    )


def second_pilot_cases() -> tuple[SecondCase, ...]:
    return (
        _debited_and_given_back(),
        _the_claimed_amount_names_the_payment(),
        _approved_before_the_outage(),
        _a_promise_and_the_try_after_it(),
        _outage_of_another_method(),
        _a_guess_that_fits_nothing(),
    )


def second_digest(cases: Sequence[SecondCase], rules: dict[str, object]) -> str:
    def plain(value: object) -> object:
        if isinstance(value, frozenset):
            return sorted(value)
        return value.isoformat() if isinstance(value, datetime) else str(value)

    text = json.dumps([[asdict(case) for case in cases], rules], sort_keys=True, default=plain)
    return hashlib.sha256(text.encode()).hexdigest()
