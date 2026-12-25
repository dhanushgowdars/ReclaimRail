"""What several records of one purchase mean together, found by rules.

``gaps`` says what is missing and ``advice`` says which step fits. This module connects records
that say little alone: a failed payment here and a captured one there, an approval and the payment
that came after it. Every connection names its records, who vouches for each of them, what stays
uncertain and why it matters for recovery.

A connection is an explanation. It never says that a purchase is unpaid or that nobody paid twice,
because an order that nobody reported stays invisible. It allows nothing: policy, approval and
execution do not read it.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Final

from app.domain.customer_messages.claims import PAID_KINDS
from app.domain.investigation import NextStep
from app.domain.purchase_investigation.facts import (
    ORDER_VISIBILITY,
    ApprovalRecord,
    IncidentRecord,
    LedgerItem,
    OrderRecord,
    PaymentRecord,
    PaymentStatus,
    PurchaseFacts,
    StatementRecord,
)

CONNECTIONS_VERSION: Final = "evidence-connections-v1"


class ConnectionKind(StrEnum):
    PAID_BY_ANOTHER_PAYMENT = "paid_by_another_payment"
    SEVERAL_PAYMENTS_KEPT_MONEY = "several_payments_kept_money"
    SECOND_PAYMENT_WAS_RETURNED = "second_payment_was_returned"
    SOURCES_DISAGREE = "sources_disagree"
    OUTAGE_AND_OPEN_PAYMENT = "outage_and_open_payment"
    APPROVAL_OLDER_THAN_PAYMENT = "approval_older_than_payment"
    CLAIM_AGAINST_NAMED_PAYMENT = "claim_against_named_payment"
    CLAIM_AND_UNCHECKED_ORDER = "claim_and_unchecked_order"


class Authority(StrEnum):
    """Who vouches for one record. They are never mixed."""

    # Razorpay said it: a signed notice or an answer to our question.
    PROVIDER_RECORD = "provider_record"
    # Nobody at Razorpay has confirmed this record yet.
    UNCONFIRMED_RECORD = "unconfirmed_record"
    SHOP_STATEMENT = "shop_statement"
    # Our own detector, from payments that Razorpay reported.
    OUTAGE_DETECTION = "outage_detection"
    PERSON_DECISION = "person_decision"
    CUSTOMER_CLAIM = "customer_claim"
    # A model read this out of a message. Nobody acted on it.
    AI_SUGGESTION = "ai_suggestion"


class Uncertainty(StrEnum):
    # True for every connection: see ORDER_VISIBILITY.
    OTHER_ORDERS_MAY_EXIST = "other_orders_may_exist"
    PAYMENT_MAY_STILL_SUCCEED = "payment_may_still_succeed"
    LAST_ANSWER_IS_OLD = "last_answer_is_old"
    PROVIDER_IS_SILENT = "provider_is_silent"
    AMOUNTS_DIFFER = "amounts_differ"
    PARTLY_REFUNDED = "partly_refunded"
    WHICH_SOURCE_IS_RIGHT = "which_source_is_right"
    OUTAGE_NOT_FROM_PROVIDER = "outage_not_from_provider"
    PAYMENT_OLDER_THAN_OUTAGE = "payment_older_than_outage"
    CUSTOMER_WAS_NOT_SURE = "customer_was_not_sure"
    CUSTOMER_MAY_MEAN_ANOTHER_PAYMENT = "customer_may_mean_another_payment"
    READ_BY_A_MODEL_ONLY = "read_by_a_model_only"


class Relevance(StrEnum):
    """Why it matters for recovering the money."""

    DO_NOT_ASK_FOR_MONEY_AGAIN = "do_not_ask_for_money_again"
    CHECK_WHETHER_MONEY_GOES_BACK = "check_whether_money_goes_back"
    CLEAR_UP_BEFORE_ANY_STEP = "clear_up_before_any_step"
    WAIT_FOR_THE_PAYMENT_AND_THE_OUTAGE = "wait_for_the_payment_and_the_outage"
    ASK_FOR_A_NEW_APPROVAL = "ask_for_a_new_approval"
    ANSWER_THE_CUSTOMER_FIRST = "answer_the_customer_first"
    CHECK_THE_ORDER_FIRST = "check_the_order_first"


@dataclass(frozen=True, slots=True)
class Part:
    """One record inside a connection."""

    role: str
    subject: str
    evidence_id: str
    says: str
    authority: Authority
    # Where Razorpay's word comes from, for example ``verified_webhook``.
    sources: tuple[str, ...] = ()
    amount_minor: int | None = None
    currency: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "role": self.role,
            "subject": self.subject,
            "evidence_id": self.evidence_id,
            "says": self.says,
            "authority": self.authority.value,
            "sources": list(self.sources),
            "amount_minor": self.amount_minor,
            "currency": self.currency,
        }


@dataclass(frozen=True, slots=True)
class EvidenceConnection:
    kind: ConnectionKind
    # Without any one of these the connection would not exist.
    parts: tuple[Part, ...]
    statement: str
    relevance: Relevance
    # Steps that this connection speaks for. The rules still decide whether one fits.
    steps: tuple[NextStep, ...]
    uncertainty: tuple[Uncertainty, ...]
    # Records that explain it further, for example the order that a payment belongs to.
    context: tuple[Part, ...] = ()
    # It rests on what a model read in a message. Never used by a decision.
    suggested_by_ai: bool = False

    @property
    def key(self) -> str:
        """The same records in the same role give the same key, whatever the time."""
        return ":".join([self.kind.value, *(part.subject for part in self.parts)])

    @property
    def evidence_ids(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(part.evidence_id for part in self.parts))

    def as_dict(self) -> dict[str, object]:
        return {
            "key": self.key,
            "kind": self.kind.value,
            "statement": self.statement,
            "parts": [part.as_dict() for part in self.parts],
            "context": [part.as_dict() for part in self.context],
            "evidence_ids": list(self.evidence_ids),
            "relevance": self.relevance.value,
            "speaks_for": [step.value for step in self.steps],
            "uncertainty": [item.value for item in self.uncertainty],
            "order_visibility": ORDER_VISIBILITY,
            "suggested_by_ai": self.suggested_by_ai,
            "version": CONNECTIONS_VERSION,
        }


def _deciding(payment: PaymentRecord) -> tuple[LedgerItem, ...]:
    """The verified observations that the current state of the payment rests on."""
    refs = set(payment.truth_evidence_ids)
    return tuple(item for item in payment.ledger if item.verified and item.evidence_id in refs)


def _payment(role: str, payment: PaymentRecord) -> Part:
    sources = tuple(sorted({item.source for item in _deciding(payment)}))
    returned = payment.status is PaymentStatus.REFUNDED
    return Part(
        role,
        payment.payment_id,
        payment.evidence_id,
        payment.status.value,
        Authority.PROVIDER_RECORD if sources else Authority.UNCONFIRMED_RECORD,
        sources,
        # What the shop holds now, except for money that went back.
        payment.amount_minor if returned else payment.amount_minor - payment.refunded_minor,
        payment.currency,
    )


def _order(role: str, order: OrderRecord) -> Part:
    says = order.registration or "+".join(order.known_from)
    if order.registration == "verified" and order.open:
        says = "verified_payments_not_checked"
    seen = {"payment_seen", "recovery_link"} & set(order.known_from)
    confirmed = order.registration == "verified" or bool(seen)
    return Part(
        role,
        order.order_id,
        order.evidence_id,
        says,
        Authority.PROVIDER_RECORD if confirmed else Authority.SHOP_STATEMENT,
        order.known_from,
        order.amount_minor,
        order.currency,
    )


def _claim(statement: StatementRecord, *, by_ai: bool) -> Part:
    return Part(
        "claim",
        statement.subject,
        statement.evidence_id,
        statement.kind.value,
        Authority.AI_SUGGESTION if by_ai else Authority.CUSTOMER_CLAIM,
        amount_minor=statement.amount_minor,
    )


def _orders_of(facts: PurchaseFacts, payments: Iterable[PaymentRecord]) -> tuple[Part, ...]:
    """The orders behind the payments, with how we know that each belongs to the purchase."""
    names = dict.fromkeys(payment.order_id for payment in payments)
    orders = (facts.order(name) for name in names)
    return tuple(_order("order_of_payment", order) for order in orders if order is not None)


def _open(facts: PurchaseFacts, *payments: PaymentRecord) -> list[Uncertainty]:
    found = []
    if any(not payment.settled for payment in payments):
        found.append(Uncertainty.PAYMENT_MAY_STILL_SUCCEED)
    if any(payment.stale_at(facts.as_of) for payment in payments):
        found.append(Uncertainty.LAST_ANSWER_IS_OLD)
    if any(payment.provider_silent for payment in payments):
        found.append(Uncertainty.PROVIDER_IS_SILENT)
    return found


def _money(facts: PurchaseFacts, *payments: PaymentRecord) -> list[Uncertainty]:
    found = []
    if any(
        (payment.amount_minor, payment.currency) != (facts.amount_minor, facts.currency)
        for payment in payments
    ):
        found.append(Uncertainty.AMOUNTS_DIFFER)
    if any(0 < payment.refunded_minor < payment.amount_minor for payment in payments):
        found.append(Uncertainty.PARTLY_REFUNDED)
    return found


def _certain(*items: Uncertainty) -> tuple[Uncertainty, ...]:
    return tuple(dict.fromkeys([*items, Uncertainty.OTHER_ORDERS_MAY_EXIST]))


def _names(items: Sequence[PaymentRecord]) -> str:
    return " and ".join(item.payment_id for item in items)


def _paid_by_another(facts: PurchaseFacts) -> Iterable[EvidenceConnection]:
    """The payment that started recovery did not succeed, but another one of the purchase did."""
    kept = facts.money_kept
    opener = next((payment for payment in facts.payments if payment.opened_case), None)
    if (
        opener is None
        or not kept
        or opener.status in {PaymentStatus.CAPTURED, PaymentStatus.REFUNDED}
    ):
        return
    where = (
        "the same order"
        if all(item.order_id == opener.order_id for item in kept)
        else "another order"
    )
    yield EvidenceConnection(
        ConnectionKind.PAID_BY_ANOTHER_PAYMENT,
        (_payment("opened_the_case", opener), *(_payment("kept_money", item) for item in kept)),
        f"Payment {opener.payment_id}, which opened the case, is {opener.status.value}. "
        f"{_names(kept)} on {where} of this purchase was captured and kept.",
        Relevance.DO_NOT_ASK_FOR_MONEY_AGAIN,
        (NextStep.SUPPRESS_CONTACT, NextStep.NO_ACTION),
        _certain(*_open(facts, opener), *_money(facts, *kept)),
        _orders_of(facts, [opener, *kept]),
    )


def _kept_twice(facts: PurchaseFacts) -> Iterable[EvidenceConnection]:
    kept = facts.money_kept
    returned = [item for item in facts.payments if item.status is PaymentStatus.REFUNDED]
    others = (*(_payment("returned", item) for item in returned), *_orders_of(facts, kept))
    if len(kept) > 1:
        yield EvidenceConnection(
            ConnectionKind.SEVERAL_PAYMENTS_KEPT_MONEY,
            tuple(_payment("kept_money", item) for item in kept),
            f"{len(kept)} payments kept money: {_names(kept)}."
            + (f" {_names(returned)} was returned in full and is not one." if returned else ""),
            Relevance.CHECK_WHETHER_MONEY_GOES_BACK,
            (NextStep.INVESTIGATE_DOUBLE_PAYMENT, NextStep.REQUEST_HUMAN_REVIEW),
            _certain(*_money(facts, *kept)),
            others,
        )
    elif kept and returned:
        yield EvidenceConnection(
            ConnectionKind.SECOND_PAYMENT_WAS_RETURNED,
            (
                *(_payment("kept_money", item) for item in kept),
                *(_payment("returned", item) for item in returned),
            ),
            f"{_names(kept)} kept the money. {_names(returned)} was returned in full.",
            Relevance.DO_NOT_ASK_FOR_MONEY_AGAIN,
            (NextStep.SUPPRESS_CONTACT, NextStep.NO_ACTION),
            _certain(*_money(facts, *kept)),
            _orders_of(facts, kept),
        )


def _disagreeing(facts: PurchaseFacts) -> Iterable[EvidenceConnection]:
    """Which observations contradict each other: the newest of each source about one thing."""
    for payment in facts.payments:
        if payment.status is not PaymentStatus.CONFLICTING:
            continue
        newest: dict[tuple[str, str], LedgerItem] = {}
        for item in sorted(_deciding(payment), key=lambda item: item.observed_at):
            if item.unavailable_reason is None:
                newest[item.fact, item.source] = item
        by_fact: dict[str, list[LedgerItem]] = {}
        for (fact, _), item in newest.items():
            by_fact.setdefault(fact, []).append(item)
        for fact, items in by_fact.items():
            if len({item.value for item in items}) < 2:
                continue
            said = ", ".join(f"{item.source} says {item.value[:40]}" for item in items)
            yield EvidenceConnection(
                ConnectionKind.SOURCES_DISAGREE,
                tuple(
                    Part(
                        "source",
                        payment.payment_id,
                        item.evidence_id,
                        item.value[:40],
                        Authority.PROVIDER_RECORD,
                        (item.source,),
                    )
                    for item in items
                ),
                f"About {fact.replace('_', ' ')} of {payment.payment_id}: {said}.",
                Relevance.CLEAR_UP_BEFORE_ANY_STEP,
                (NextStep.REQUEST_HUMAN_REVIEW, NextStep.CONTINUE_RECONCILIATION),
                _certain(Uncertainty.WHICH_SOURCE_IS_RIGHT, *_open(facts, payment)),
                (_payment("payment", payment),),
            )


def _concerns(incident: IncidentRecord, payment: PaymentRecord) -> bool:
    """Whether the outage covers how this payment was made. A bank is not known for a payment."""
    if incident.currency != payment.currency:
        return False
    affects, method = incident.affects.casefold(), (payment.method or "").casefold()
    if incident.scope == "global":
        return True
    if incident.scope == "payment_method":
        return bool(method) and affects == method
    return incident.scope == "bank" and bool(method) and affects.partition(":")[0] == method


def _in_outage(facts: PurchaseFacts) -> Iterable[EvidenceConnection]:
    for incident in facts.active_incidents:
        for payment in facts.open_payments:
            if payment.status is PaymentStatus.CONFLICTING or not _concerns(incident, payment):
                continue
            unsure = _open(facts, payment)
            if incident.source not in {None, "provider_events"}:
                unsure.append(Uncertainty.OUTAGE_NOT_FROM_PROVIDER)
            if payment.created_at < incident.first_seen_at:
                unsure.append(Uncertainty.PAYMENT_OLDER_THAN_OUTAGE)
            yield EvidenceConnection(
                ConnectionKind.OUTAGE_AND_OPEN_PAYMENT,
                (
                    Part(
                        "outage",
                        incident.incident_id,
                        incident.evidence_id,
                        incident.severity,
                        Authority.OUTAGE_DETECTION,
                        (incident.source,) if incident.source is not None else (),
                    ),
                    _payment("undecided_payment", payment),
                ),
                f"The outage of {incident.affects} covers {payment.payment_id}, which is "
                f"{payment.status.value} and not decided for good.",
                Relevance.WAIT_FOR_THE_PAYMENT_AND_THE_OUTAGE,
                (NextStep.PAUSE_DURING_OUTAGE, NextStep.WAIT_FOR_PAYMENT_EVIDENCE),
                _certain(*unsure),
            )


def _changed_payment(fact: str) -> str | None:
    """``payment.pay_X.state`` names a payment whose record moved after the approval."""
    parts = fact.split(".")
    return parts[1] if len(parts) == 3 and parts[0] == "payment" else None


def _overtaken(facts: PurchaseFacts, approval: ApprovalRecord) -> Iterable[EvidenceConnection]:
    if not approval.waiting or approval.usable:
        return
    moved = {_changed_payment(fact) for fact in approval.changed_facts}
    later = [item for item in facts.payments if item.created_at > approval.requested_at]
    changed = [item for item in facts.payments if item.payment_id in moved and item not in later]
    if not later and not changed:
        return
    said = [f"{_names(later)} was made after the request"] if later else []
    said += [f"{_names(changed)} changed after it"] if changed else []
    yield EvidenceConnection(
        ConnectionKind.APPROVAL_OLDER_THAN_PAYMENT,
        (
            Part(
                "approval",
                approval.approval_id,
                approval.evidence_id,
                approval.not_usable_reason or "not_usable",
                Authority.PERSON_DECISION,
            ),
            *(_payment("later_payment", item) for item in later),
            *(_payment("changed_payment", item) for item in changed),
        ),
        f"Approval {approval.approval_id} does not cover what happened since: "
        f"{', and '.join(said)}.",
        Relevance.ASK_FOR_A_NEW_APPROVAL,
        (NextStep.REQUEST_HUMAN_REVIEW, NextStep.WAIT_FOR_PAYMENT_EVIDENCE),
        _certain(*_open(facts, *later, *changed)),
    )


def _claimed(
    facts: PurchaseFacts, statement: StatementRecord, *, by_ai: bool = False
) -> Iterable[EvidenceConnection]:
    """A customer says they paid and our records do not show it. That never makes it false."""
    if statement.kind not in PAID_KINDS or facts.supports(statement):
        return
    unsure = [Uncertainty.CUSTOMER_WAS_NOT_SURE] if statement.certainty != "stated" else []
    if by_ai:
        unsure.append(Uncertainty.READ_BY_A_MODEL_ONLY)
    claim, named = _claim(statement, by_ai=by_ai), facts.payment(statement.payment_id)
    if named is not None:
        if statement.amount_minor not in {None, named.amount_minor}:
            unsure.append(Uncertainty.AMOUNTS_DIFFER)
        yield EvidenceConnection(
            ConnectionKind.CLAIM_AGAINST_NAMED_PAYMENT,
            (claim, _payment("named_payment", named)),
            f"The customer says they paid with {named.payment_id}. The record of that payment "
            f"says {named.status.value}.",
            Relevance.ANSWER_THE_CUSTOMER_FIRST,
            (NextStep.REQUEST_HUMAN_REVIEW, NextStep.CONTINUE_RECONCILIATION),
            _certain(
                *unsure,
                *_open(facts, named),
                Uncertainty.CUSTOMER_MAY_MEAN_ANOTHER_PAYMENT,
            ),
            _orders_of(facts, [named]),
        )
        return
    unchecked = [
        order
        for order in facts.orders
        if order.registration not in {None, "refused"} and (order.open or order.needs_person)
    ]
    if unchecked:
        names = " and ".join(order.order_id for order in unchecked)
        yield EvidenceConnection(
            ConnectionKind.CLAIM_AND_UNCHECKED_ORDER,
            (claim, *(_order("unchecked_order", order) for order in unchecked)),
            f"The customer says they paid. No known payment shows it, and {names}, which the "
            "shop reported, is not checked yet.",
            Relevance.CHECK_THE_ORDER_FIRST,
            (NextStep.CONTINUE_RECONCILIATION, NextStep.REQUEST_HUMAN_REVIEW),
            _certain(*unsure),
        )


def find_connections(facts: PurchaseFacts) -> tuple[EvidenceConnection, ...]:
    """Every connection of the purchase, in a fixed order. The same facts give the same ones."""
    found = [
        *_kept_twice(facts),
        *_disagreeing(facts),
        *_paid_by_another(facts),
        *_in_outage(facts),
    ]
    for approval in facts.approvals:
        found.extend(_overtaken(facts, approval))
    for statement in facts.statements:
        found.extend(_claimed(facts, statement))
    return tuple(found)


def suggested_connections(
    facts: PurchaseFacts, read_by_ai: Sequence[StatementRecord]
) -> tuple[EvidenceConnection, ...]:
    """What would follow if a model read the customer's messages correctly.

    Only connections that the rules' own reading does not give already. Each is marked as a
    suggestion, in the connection and in the part that rests on the model.
    """
    known = {_about(item) for item in find_connections(facts)}
    found = [item for statement in read_by_ai for item in _claimed(facts, statement, by_ai=True)]
    return tuple(
        replace(item, suggested_by_ai=True)
        for item in {_about(item): item for item in found}.values()
        if _about(item) not in known
    )


def _about(item: EvidenceConnection) -> tuple[str, ...]:
    """The message as a whole and the other records, however many claims a reader counted."""
    subjects = [part.subject.partition("#")[0] for part in item.parts]
    return (item.kind.value, *subjects)
