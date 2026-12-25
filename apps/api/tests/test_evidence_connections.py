"""Connections between records: each is found in new cases, and none is invented."""

from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest

from app.domain.customer_messages.claims import ClaimKind
from app.domain.purchase_investigation.connections import (
    Authority,
    ConnectionKind,
    EvidenceConnection,
    Uncertainty,
    find_connections,
    suggested_connections,
)
from app.domain.purchase_investigation.facts import PurchaseFacts
from app.evaluation.investigations.cases import AMOUNT, NOW, pilot_cases
from tests.connection_cases import (
    AUTHORIZED,
    CAPTURED,
    FAILED,
    NEW_CASES,
    approval,
    approval_before_a_payment,
    claim,
    claim_about_a_failed_payment,
    claim_and_an_unchecked_order,
    disagreeing_sources,
    facts,
    kept_twice_with_a_refund,
    outage,
    outage_on_an_open_payment,
    paid_elsewhere,
    payment,
    registered,
    uncertain,
    with_order,
)


def only(purchase: PurchaseFacts) -> EvidenceConnection:
    (found,) = find_connections(purchase)
    return found


def roles(found: EvidenceConnection) -> dict[str, list[str]]:
    told: dict[str, list[str]] = {}
    for part in found.parts:
        told.setdefault(part.role, []).append(part.subject.removeprefix("pay_pilot_"))
    return told


def kinds(purchase: PurchaseFacts) -> list[ConnectionKind]:
    return [item.kind for item in find_connections(purchase)]


# --- The five that were missing, and three more. -------------------------------------------------


def test_the_opened_payment_failed_and_another_order_was_paid() -> None:
    found = only(paid_elsewhere())
    assert found.kind is ConnectionKind.PAID_BY_ANOTHER_PAYMENT
    assert roles(found) == {"opened_the_case": ["N1A"], "kept_money": ["N1B"]}
    assert "another order" in found.statement
    assert found.uncertainty == (Uncertainty.OTHER_ORDERS_MAY_EXIST,)
    # The orders say how we know that both payments belong to one purchase.
    assert [part.role for part in found.context] == ["order_of_payment"] * 2
    assert {part.authority for part in found.parts} == {Authority.PROVIDER_RECORD}
    assert found.parts[1].sources == ("verified_webhook",)


def test_the_two_payments_that_kept_money_without_the_returned_one() -> None:
    twice, elsewhere = find_connections(kept_twice_with_a_refund())
    assert twice.kind is ConnectionKind.SEVERAL_PAYMENTS_KEPT_MONEY
    assert roles(twice) == {"kept_money": ["N2B", "N2D"]}
    assert [part.amount_minor for part in twice.parts] == [AMOUNT, AMOUNT - 10_000]
    assert [p.subject for p in twice.context if p.role == "returned"] == ["pay_pilot_N2C"]
    assert Uncertainty.PARTLY_REFUNDED in twice.uncertainty
    assert elsewhere.kind is ConnectionKind.PAID_BY_ANOTHER_PAYMENT


def test_a_full_refund_leaves_one_payment() -> None:
    found = only(
        facts(
            1,
            [
                payment("R1", CAPTURED, opened_case=True),
                payment("R2", CAPTURED, order="order_2", refunded_minor=AMOUNT),
            ],
        )
    )
    assert found.kind is ConnectionKind.SECOND_PAYMENT_WAS_RETURNED
    assert roles(found) == {"kept_money": ["R1"], "returned": ["R2"]}


def test_an_outage_and_the_undecided_payment_that_it_covers() -> None:
    found = only(outage_on_an_open_payment())
    assert found.kind is ConnectionKind.OUTAGE_AND_OPEN_PAYMENT
    assert roles(found)["undecided_payment"] == ["N3A"]
    assert set(found.uncertainty) == {
        Uncertainty.PAYMENT_MAY_STILL_SUCCEED,
        Uncertainty.LAST_ANSWER_IS_OLD,
        Uncertainty.PAYMENT_OLDER_THAN_OUTAGE,
        Uncertainty.OTHER_ORDERS_MAY_EXIST,
    }


def test_an_approval_from_before_the_payment() -> None:
    found = only(approval_before_a_payment())
    assert found.kind is ConnectionKind.APPROVAL_OLDER_THAN_PAYMENT
    assert roles(found)["later_payment"] == ["N4B"]
    assert found.parts[0].authority is Authority.PERSON_DECISION


def test_an_approval_and_a_payment_that_changed_after_it() -> None:
    purchase = facts(
        2,
        [payment("A1", CAPTURED, hours=6), payment("A2", FAILED, hours=6)],
        approvals=(approval(changed_facts=("payment.pay_pilot_A1.state", "purchase.status")),),
    )
    assert roles(only(purchase))["changed_payment"] == ["A1"]


def test_a_claim_about_a_payment_that_is_recorded_as_failed() -> None:
    found = only(claim_about_a_failed_payment())
    assert found.kind is ConnectionKind.CLAIM_AGAINST_NAMED_PAYMENT
    assert [part.authority for part in found.parts] == [
        Authority.CUSTOMER_CLAIM,
        Authority.PROVIDER_RECORD,
    ]
    assert Uncertainty.CUSTOMER_MAY_MEAN_ANOTHER_PAYMENT in found.uncertainty


def test_a_claim_and_an_order_that_nobody_checked() -> None:
    found = only(claim_and_an_unchecked_order())
    assert found.kind is ConnectionKind.CLAIM_AND_UNCHECKED_ORDER
    assert found.parts[1].authority is Authority.SHOP_STATEMENT
    assert Uncertainty.CUSTOMER_WAS_NOT_SURE in found.uncertainty


def test_which_sources_disagree_uses_the_newest_verified_answer_of_each() -> None:
    found = only(disagreeing_sources())
    assert found.kind is ConnectionKind.SOURCES_DISAGREE
    assert found.evidence_ids == ("evidence:N7-notice", "evidence:N7-new")


# --- Nothing is invented. ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "purchase",
    [
        facts(20, [payment("a", FAILED, opened_case=True), payment("b", FAILED)]),
        # Authorized is not captured.
        facts(21, [payment("a", FAILED, opened_case=True), payment("b", AUTHORIZED)]),
        # The money went back, so the purchase is not paid by it.
        facts(
            22,
            [payment("a", FAILED, opened_case=True), payment("b", CAPTURED, refunded_minor=AMOUNT)],
        ),
        facts(23, [payment("a", CAPTURED, opened_case=True)]),
        # Another payment method, an outage that ended, and a payment that is decided.
        facts(24, [uncertain("a", method="card")], incidents=(outage(),)),
        facts(25, [uncertain("a")], incidents=(outage(active=False),)),
        facts(26, [payment("a", FAILED)], incidents=(outage(),)),
        facts(27, [uncertain("a", method=None)], incidents=(outage(),)),
        facts(28, [uncertain("a")], incidents=(outage(currency="USD"),)),
        # An approval that holds, one that was used, one that only expired, and a pending one.
        facts(29, [payment("a", FAILED)], approvals=(approval(usable=True),)),
        facts(30, [payment("a", FAILED, hours=0.1)], approvals=(approval(waiting=False),)),
        facts(31, [payment("a", FAILED, hours=6)], approvals=(approval(),)),
        # Backed by evidence, a claim about nothing that we know, and no claim of a payment.
        facts(32, [payment("a", CAPTURED)], statements=(claim("pay_pilot_a"),)),
        facts(33, [payment("a", FAILED)], statements=(claim("pay_somebody_else"),)),
        facts(34, [payment("a", FAILED)], statements=(claim(kind=ClaimKind.PROMISE_TO_PAY),)),
        # Checked orders and refused ones explain no claim.
        with_order(
            facts(35, [payment("a", FAILED)], statements=(claim(),)),
            registered("order_x", "verified", open=False),
        ),
        with_order(
            facts(36, [payment("a", FAILED)], statements=(claim(),)),
            registered("order_x", "refused"),
        ),
    ],
    ids=lambda purchase: purchase.purchase_id[-2:],
)
def test_no_connection_without_the_records_for_it(purchase: PurchaseFacts) -> None:
    assert find_connections(purchase) == ()


@pytest.mark.parametrize("name", NEW_CASES)
def test_no_statement_concludes_what_nobody_can_know(name: str) -> None:
    purchase = NEW_CASES[name]()
    known = {
        *(ref for p in purchase.payments for ref in (p.evidence_id, *p.truth_evidence_ids)),
        *(order.evidence_id for order in purchase.orders),
        *(item.evidence_id for item in purchase.approvals),
        *(item.evidence_id for item in purchase.statements),
        *(item.evidence_id for item in purchase.incidents),
    }
    for found in find_connections(purchase):
        said = found.statement.casefold()
        assert not any(word in said for word in ("unpaid", "not paid", "no double", "never paid"))
        assert Uncertainty.OTHER_ORDERS_MAY_EXIST in found.uncertainty
        assert found.as_dict()["order_visibility"] == "known_orders_only"
        assert found.steps and set(found.evidence_ids) <= known
        assert not found.suggested_by_ai


def test_the_same_facts_give_the_same_connections_and_time_changes_no_key() -> None:
    purchase = outage_on_an_open_payment()
    later = replace(purchase, as_of=NOW + timedelta(hours=1))
    assert find_connections(purchase) == find_connections(purchase)
    assert [x.key for x in find_connections(purchase)] == [x.key for x in find_connections(later)]


def test_a_drill_is_not_presented_as_an_outage_at_razorpay() -> None:
    purchase = facts(40, [uncertain("a")], incidents=(outage(evidence_kind="drill"),))
    assert Uncertainty.OUTAGE_NOT_FROM_PROVIDER in only(purchase).uncertainty


def test_a_bank_outage_covers_payments_of_its_method_only() -> None:
    bank: Any = {"scope": "bank"}
    hit = facts(
        41, [uncertain("a", method="netbanking")], incidents=(outage("netbanking:hdfc", **bank),)
    )
    miss = facts(42, [uncertain("a")], incidents=(outage("netbanking:hdfc", **bank),))
    assert (len(kinds(hit)), kinds(miss)) == (1, [])


def test_the_old_cases_show_the_five_connections_too() -> None:
    """A check of the rules only. These cases are used up and prove nothing new."""
    found = {case.name: kinds(case.facts) for case in pilot_cases()}
    assert found == {
        "paid_on_the_other_order": [ConnectionKind.PAID_BY_ANOTHER_PAYMENT],
        "sources_disagree": [ConnectionKind.SOURCES_DISAGREE],
        "two_payments_and_a_refund": [ConnectionKind.SEVERAL_PAYMENTS_KEPT_MONEY],
        "outage_with_old_evidence": [ConnectionKind.OUTAGE_AND_OPEN_PAYMENT],
        "approval_before_a_new_payment": [ConnectionKind.APPROVAL_OLDER_THAN_PAYMENT],
        "claim_against_the_records": [ConnectionKind.CLAIM_AGAINST_NAMED_PAYMENT],
    }


# --- What only a model read. ---------------------------------------------------------------------


def test_what_a_model_read_stays_a_suggestion() -> None:
    purchase = replace(claim_about_a_failed_payment(), statements=())
    read = claim("pay_pilot_N5B")
    (found,) = suggested_connections(purchase, [read])
    assert found.suggested_by_ai
    assert found.parts[0].authority is Authority.AI_SUGGESTION
    assert Uncertainty.READ_BY_A_MODEL_ONLY in found.uncertainty
    assert find_connections(purchase) == ()


def test_a_model_that_repeats_the_rules_suggests_nothing() -> None:
    purchase = claim_about_a_failed_payment()
    assert suggested_connections(purchase, [claim("pay_pilot_N5B", number=4)]) == ()
    # A claim about another payment is new.
    other = suggested_connections(purchase, [claim("pay_pilot_N5A", number=4)])
    assert [roles(item)["named_payment"] for item in other] == [["N5A"]]
