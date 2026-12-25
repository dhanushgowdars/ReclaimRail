"""Read-only tools over a whole purchase, and which tools an investigation is offered.

Every answer comes from ``load_purchase_facts``, so a tool can only ever show one purchase of one
shop. A lookup that finds nothing says why and what else can be tried.
"""

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Final

from app.domain.investigation import InvestigationToolObservation, InvestigationToolOutcome
from app.domain.purchase_investigation.facts import (
    ORDER_VISIBILITY,
    LedgerItem,
    PaymentRecord,
    PurchaseFacts,
)
from app.domain.purchase_investigation.gaps import (
    APPROVALS,
    EVIDENCE,
    INCIDENTS,
    ORDERS,
    PAYMENTS,
    STATEMENTS,
)
from app.services.recovery_investigation_tools import (
    PURCHASE_TOOL_SPECS,
    TOOL_SPECS,
    PagedCaseArguments,
    PaymentEvidenceArguments,
    all_tool_declarations,
)

ACTIONS: Final = "get_action_history"
PAGE_SIZE: Final = 10
# One observation is short, so a page holds more of them.
EVIDENCE_PAGE_SIZE: Final = 20
LONGEST_VALUE: Final = 120
PURCHASE_TOOL_NAMES: Final = frozenset(spec.name for spec in PURCHASE_TOOL_SPECS)

# What the older tools read, all of it about the payment that opened the case.
_SOURCES_OF_OLDER_TOOLS: Final = {
    "get_provider_payment": {"provider_payment_api"},
    "get_provider_order": {"provider_order_api"},
    "get_verified_webhooks": {"verified_webhook"},
    "get_internal_payment": {"merchant_database", "payment_lab"},
    "get_recovery_history": {"recovery_state", "reconciliation", "recovery_link"},
    "get_payment_link_status": {"recovery_link"},
}

Item = tuple[dict[str, object], tuple[str, ...]]


def offered_tools(facts: PurchaseFacts) -> tuple[dict[str, object], ...]:
    """Only tools that have something to say about this purchase.

    ``get_similar_outcomes`` has no data source yet, so it is never offered. A list that is empty
    is still offered where "there is none" is an answer: outages and customer statements.
    """
    opener = next((payment for payment in facts.payments if payment.opened_case), None)
    sources = Counter(item.source for item in opener.ledger) if opener is not None else Counter()
    useless = {"get_similar_outcomes"}
    useless |= {
        name for name, wanted in _SOURCES_OF_OLDER_TOOLS.items() if not wanted & set(sources)
    }
    if opener is None or opener.truth_id is None:
        useless.add("get_truth_snapshot")
    if not facts.opened_by_incident:
        useless.add("get_route_health")
    if not facts.actions:
        useless.add(ACTIONS)
    if not facts.approvals:
        useless.add(APPROVALS)
    declared = all_tool_declarations()
    return tuple(
        declared[spec.name]
        for spec in (*PURCHASE_TOOL_SPECS, *TOOL_SPECS)
        if spec.name not in useless
    )


def _time(value: datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat(timespec="seconds") if value is not None else None


def _payment(payment: PaymentRecord, facts: PurchaseFacts) -> Item:
    ids = tuple(item for item in (payment.evidence_id, payment.truth_id) if item is not None)
    return {
        "payment_id": payment.payment_id,
        "order_id": payment.order_id,
        "status": payment.status.value,
        "own_state": payment.state.value,
        "truth": payment.truth.value if payment.truth is not None else None,
        "truth_version": payment.truth_version,
        "conflicts": payment.conflict_codes,
        "amount_minor": payment.amount_minor,
        "currency": payment.currency,
        "refunded_minor": payment.refunded_minor,
        "method": payment.method,
        "failure": payment.failure.value if payment.failure is not None else None,
        "settled": payment.settled,
        "succeeded_late": payment.late_authorization,
        "created_at": _time(payment.created_at),
        "last_verified_at": _time(payment.last_verified_at),
        "evidence_is_old": payment.stale_at(facts.as_of),
        "provider_checks": payment.checks,
        "opened_the_case": payment.opened_case,
        "made_on_recovery_link": payment.made_on_recovery_link,
        "observations": len(payment.ledger),
        "evidence_ids": ids,
    }, ids


def _observation(item: LedgerItem, facts: PurchaseFacts) -> Item:
    # Values are states and numbers. A longer one is cut, so it cannot carry a text.
    return {
        "evidence_id": item.evidence_id,
        "source": item.source,
        "fact": item.fact,
        "value": item.value[:LONGEST_VALUE],
        "observed_at": _time(item.observed_at),
        "event_at": _time(item.event_at),
        "expired": item.fresh_until is not None and item.fresh_until < facts.as_of,
        "verified": item.verified,
        "signature_verified": item.signature_verified,
        "reliability": item.reliability,
        "provider_unavailable": item.unavailable_reason,
    }, (item.evidence_id,)


def _orders(facts: PurchaseFacts) -> tuple[list[Item], dict[str, object]]:
    return [
        (
            {
                "order_id": order.order_id,
                "known_from": order.known_from,
                "payment_ids": order.payment_ids,
                "registration": order.registration,
                "registration_open": order.open,
                "needs_person": order.needs_person,
                "review_reason": order.review_reason,
                "check_problem": order.check_problem,
                "amount_minor": order.amount_minor,
                "currency": order.currency,
                "registered_at": _time(order.registered_at),
                "verified_at": _time(order.verified_at),
                "payments_checked_at": _time(order.payments_checked_at),
                "evidence_ids": (order.evidence_id,),
            },
            (order.evidence_id,),
        )
        for order in facts.orders
    ], {"order_visibility": ORDER_VISIBILITY, "join_pending": facts.join_pending}


def _payments(facts: PurchaseFacts) -> tuple[list[Item], dict[str, object]]:
    return [_payment(payment, facts) for payment in facts.payments], {
        "order_visibility": ORDER_VISIBILITY,
        "purchase_marked_paid": facts.marked_paid,
        "possible_double_payment_open": facts.double_payment_open,
    }


def _actions(facts: PurchaseFacts) -> tuple[list[Item], dict[str, object]]:
    return [
        (
            {
                "action_id": action.action_id,
                "type": action.type,
                "status": action.status,
                "policy_outcome": action.policy_outcome,
                "policy_guardrails": action.guardrails,
                "link_id": action.link_id,
                "link_status": action.link_status,
                "link_order_id": action.link_order_id,
                "amount_minor": action.amount_minor,
                "currency": action.currency,
                "may_have_reached_customer": action.may_have_reached_customer,
                "created_at": _time(action.created_at),
                "completed_at": _time(action.completed_at),
                "evidence_ids": (action.evidence_id,),
            },
            (action.evidence_id,),
        )
        for action in facts.actions
    ], {}


def _approvals(facts: PurchaseFacts) -> tuple[list[Item], dict[str, object]]:
    return [
        (
            {
                "approval_id": approval.approval_id,
                "action_id": approval.action_id,
                "status": approval.status,
                "version": approval.version,
                "usable_now": approval.usable,
                "not_usable_reason": approval.not_usable_reason,
                "changed_facts": approval.changed_facts[:PAGE_SIZE],
                "requested_at": _time(approval.requested_at),
                "expires_at": _time(approval.expires_at),
                "evidence_ids": (approval.evidence_id,),
            },
            (approval.evidence_id,),
        )
        for approval in facts.approvals
    ], {}


def _statements(facts: PurchaseFacts) -> tuple[list[Item], dict[str, object]]:
    contact = facts.contact
    return [
        (
            {
                "statement": statement.subject,
                "customer_claims": statement.kind.value,
                "certainty": statement.certainty,
                "claimed_amount_minor": statement.amount_minor,
                "claimed_payment_id": (
                    # A made-up or foreign ID is not repeated as if it were one of ours.
                    statement.payment_id
                    if facts.payment(statement.payment_id) is not None
                    else "unknown_for_this_purchase"
                    if statement.payment_id is not None
                    else None
                ),
                "backed_by_payment_evidence": facts.supports(statement),
                "sent_at": _time(statement.sent_at),
                "evidence_ids": (statement.evidence_id,),
            },
            (statement.evidence_id,),
        )
        for statement in facts.statements
    ], {
        "contact": {
            "possible": contact.possible,
            "permission": contact.allowed,
            "asked_to_stop": contact.asked_to_stop,
            "message_waits_for_person": contact.message_waits_for_person,
            "dispute_reported": contact.dispute_reported,
            "messages_sent": contact.messages_sent,
            "messages_allowed": contact.messages_allowed,
            "last_contact_at": _time(contact.last_contact_at),
        }
        if contact is not None
        else None,
    }


def _incidents(facts: PurchaseFacts) -> tuple[list[Item], dict[str, object]]:
    return [
        (
            {
                "incident_id": incident.incident_id,
                "scope": incident.scope,
                "affects": incident.affects,
                "currency": incident.currency,
                "severity": incident.severity,
                "status": incident.status,
                **({"source": incident.source} if incident.source is not None else {}),
                "active": incident.active,
                "first_seen_at": _time(incident.first_seen_at),
                "last_seen_at": _time(incident.last_seen_at),
                "evidence_ids": (incident.evidence_id,),
            },
            (incident.evidence_id,),
        )
        for incident in facts.incidents
    ], {"active_now": len(facts.active_incidents)}


_LISTS: Final[Mapping[str, Callable[[PurchaseFacts], tuple[list[Item], dict[str, object]]]]] = {
    ORDERS: _orders,
    PAYMENTS: _payments,
    ACTIONS: _actions,
    APPROVALS: _approvals,
    STATEMENTS: _statements,
    INCIDENTS: _incidents,
}


def refused_lookup(
    tool_name: str, reason: str, *, try_instead: Sequence[str], started_at: datetime
) -> InvestigationToolObservation:
    """A lookup that cannot be answered. It counts, it is recorded, and it helps to go on."""
    return InvestigationToolObservation(
        tool_name=tool_name,
        outcome=InvestigationToolOutcome.REJECTED,
        evidence_ids=(),
        payload={"available": False, "reason": reason, "try_instead": list(try_instead)},
        started_at=started_at,
        completed_at=max(started_at, datetime.now(UTC)),
        error_code=reason,
    )


def run_purchase_tool(
    facts: PurchaseFacts,
    *,
    tool_name: str,
    arguments: PagedCaseArguments,
    started_at: datetime,
) -> InvestigationToolObservation:
    """One page of one list. ``facts`` already belongs to the case that was asked about."""
    size = PAGE_SIZE
    # Cited to say that a list was looked at, also when it is empty.
    view: tuple[str, ...] = (facts.view_id(tool_name),)
    if isinstance(arguments, PaymentEvidenceArguments):
        payment = facts.payment(arguments.payment_id)
        if payment is None:
            # Whether it exists at another shop or purchase is not said.
            return refused_lookup(
                tool_name,
                "payment_unknown_for_this_purchase",
                try_instead=(PAYMENTS,),
                started_at=started_at,
            )
        described, view = _payment(payment, facts)
        size = EVIDENCE_PAGE_SIZE
        extra: dict[str, object] = {"payment": described}
        deciding = set(payment.truth_evidence_ids)
        # What the current decision rests on comes first, then the newest.
        items = [
            _observation(item, facts)
            for item in sorted(payment.ledger, key=lambda item: item.evidence_id not in deciding)
        ]
    else:
        items, extra = _LISTS[tool_name](facts)
    pages = max(1, -(-len(items) // size))
    if arguments.page > pages:
        return refused_lookup(
            tool_name, "no_such_page", try_instead=(f"page 1 to {pages}",), started_at=started_at
        )
    chosen = items[(arguments.page - 1) * size : arguments.page * size]
    payload: dict[str, object] = {
        **extra,
        # A field without a value is left out. The reader is told so.
        "items": [{k: v for k, v in item.items() if v is not None} for item, _ in chosen],
        "page": arguments.page,
        "pages": pages,
        "total": len(items),
        "view_id": view[0],
    }
    if not items and tool_name == EVIDENCE:
        payload["nothing_found"] = "No observation about this payment is stored."
    return InvestigationToolObservation(
        tool_name=tool_name,
        outcome=InvestigationToolOutcome.SUCCEEDED,
        evidence_ids=tuple(dict.fromkeys([*view, *(ref for _, refs in chosen for ref in refs)])),
        payload=payload,
        started_at=started_at,
        completed_at=max(started_at, datetime.now(UTC)),
    )
