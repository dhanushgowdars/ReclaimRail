"""The rules for gaps, findings, texts and next steps, without a database."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.domain.customer_messages.claims import ClaimKind
from app.domain.investigation import (
    InvestigationFinding,
    InvestigationTurnAction,
    InvestigatorTurn,
    NextStep,
    ProposedStep,
)
from app.domain.payments import PaymentState
from app.domain.payments.failures import FailureClass
from app.domain.purchase_investigation.advice import assess_steps, review_step
from app.domain.purchase_investigation.facts import (
    ContactRecord,
    LedgerItem,
    OrderRecord,
    PaymentRecord,
    PolicyAnswer,
    PurchaseFacts,
    StatementRecord,
)
from app.domain.purchase_investigation.findings import review_finding
from app.domain.purchase_investigation.gaps import find_gaps
from app.domain.purchase_investigation.review import review_answer, text_problems
from app.domain.recovery.contracts import PaymentTruthState as Truth
from app.integrations.purchase_investigation_task import ANSWER_SCHEMA
from app.services.purchase_investigation_tools import offered_tools

NOW = datetime(2026, 12, 1, 12, tzinfo=UTC)
TRUTH = {
    PaymentState.CAPTURED: Truth.PAYMENT_CONFIRMED,
    PaymentState.FAILED: Truth.PAYMENT_FAILED,
    PaymentState.AUTHORIZED: Truth.PAYMENT_PENDING,
}


def paid(name: str, state: PaymentState, **changes: Any) -> PaymentRecord:
    item = LedgerItem(
        evidence_id=f"ledger-{name}",
        source="verified_webhook",
        fact="payment_status",
        value=state.value,
        observed_at=NOW - timedelta(hours=1),
        event_at=None,
        fresh_until=None,
        verified=True,
        signature_verified=True,
        reliability="authoritative",
        unavailable_reason=None,
    )
    record = PaymentRecord(
        payment_id=f"pay_{name}",
        order_id="order_1",
        state=state,
        state_version=2,
        truth=TRUTH[state],
        truth_id=f"truth:{name}",
        truth_version=1,
        truth_evidence_ids=(item.evidence_id,),
        conflict_codes=(),
        amount_minor=349_900,
        currency="INR",
        refunded_minor=0,
        method="upi",
        failure=FailureClass.DEFINITE if state is PaymentState.FAILED else None,
        late_authorization=False,
        created_at=NOW - timedelta(hours=2),
        last_verified_at=NOW - timedelta(hours=1),
        checks="active",
        opened_case=name == "A1",
        made_on_recovery_link=False,
        ledger=(item,),
    )
    return replace(record, **changes)


FAILED = paid("A1", PaymentState.FAILED)
CAPTURED = paid("B2", PaymentState.CAPTURED)
SECOND = paid("C3", PaymentState.CAPTURED)


def facts(*payments: PaymentRecord, **changes: Any) -> PurchaseFacts:
    base = PurchaseFacts(
        purchase_id="a0000000-0000-0000-0000-000000000001",
        as_of=NOW,
        case_status="planning",
        amount_minor=349_900,
        currency="INR",
        marked_paid=False,
        double_payment_open=False,
        payments=payments,
        orders=(OrderRecord("order_1", ("payment_seen",), tuple(p.payment_id for p in payments)),),
        contact=ContactRecord(
            allowed=True,
            asked_to_stop=False,
            message_waits_for_person=False,
            dispute_reported=False,
            messages_sent=0,
            messages_allowed=2,
            last_contact_at=None,
        ),
        policy={"create_payment_link": PolicyAnswer("allow", ())},
    )
    return replace(base, **changes)


def everything(known: PurchaseFacts) -> set[str]:
    return (
        {p.evidence_id for p in known.payments}
        | {str(p.truth_id) for p in known.payments}
        | {i.evidence_id for p in known.payments for i in p.ledger}
        | {o.evidence_id for o in known.orders}
        | {s.evidence_id for s in known.statements}
        | {known.view_id("get_provider_incidents"), known.view_id("get_customer_statements")}
    )


def check(known: PurchaseFacts, kind: str, says: str, *evidence: str, **more: Any) -> list[str]:
    result = review_finding(
        InvestigationFinding.model_validate(
            {"kind": kind, "says": says, "evidence_ids": evidence, **more}
        ),
        known,
        shown=everything(known),
    )
    return [item.value for item in result.refusals]


A, B, C = FAILED.evidence_id, CAPTURED.evidence_id, SECOND.evidence_id


@pytest.mark.parametrize(
    ("known", "kind", "says", "evidence", "more", "refused"),
    [
        (facts(FAILED), "payment_status", "failed", [A], {"subject": "pay_A1"}, []),
        # Amount and currency.
        (
            facts(FAILED),
            "payment_status",
            "failed",
            [A],
            {"subject": "pay_A1", "amount_minor": 3_499, "currency": "INR"},
            ["amount_differs"],
        ),
        (
            facts(FAILED),
            "payment_status",
            "failed",
            [A],
            {"subject": "pay_A1", "amount_minor": 349_900, "currency": "USD"},
            ["currency_differs"],
        ),
        # Evidence: old version, invented, about another payment, none at all.
        (
            facts(FAILED),
            "payment_status",
            "failed",
            ["payment:pay_A1:v1"],
            {"subject": "pay_A1"},
            ["evidence_version_is_outdated"],
        ),
        (
            facts(FAILED),
            "payment_status",
            "failed",
            ["payment:pay_Z9:v1"],
            {"subject": "pay_A1"},
            ["evidence_unknown_for_this_purchase"],
        ),
        (
            facts(FAILED, CAPTURED),
            "payment_status",
            "failed",
            [B],
            {"subject": "pay_A1"},
            ["evidence_is_about_something_else"],
        ),
        (
            facts(FAILED),
            "payment_status",
            "failed",
            [],
            {"subject": "pay_A1"},
            ["no_evidence_cited"],
        ),
        (
            facts(FAILED),
            "payment_status",
            "failed",
            [A],
            {"subject": "pay_Z9"},
            ["subject_unknown_for_this_purchase"],
        ),
        # What cannot be known, because a shop may not have reported an order.
        (facts(FAILED), "purchase_paid", "no", [A], {}, ["unreported_orders_cannot_be_ruled_out"]),
        (facts(FAILED), "double_payment", "no", [A], {}, ["unreported_orders_cannot_be_ruled_out"]),
        (facts(FAILED), "known_payments_all_failed", "yes", [A], {}, []),
        # "All" needs evidence about all.
        (
            facts(FAILED, CAPTURED),
            "known_payments_all_settled",
            "yes",
            [B],
            {},
            ["evidence_is_about_something_else"],
        ),
        (facts(FAILED, CAPTURED), "known_payments_all_settled", "yes", [A, B], {}, []),
        (
            facts(CAPTURED, SECOND),
            "known_payments_all_settled",
            "yes",
            [B, C],
            {},
            ["stored_evidence_says_otherwise"],
        ),
        # Two payments must both have kept money.
        (
            facts(CAPTURED, SECOND),
            "double_payment",
            "yes",
            [B, C],
            {"subject": "pay_B2", "other_subject": "pay_C3"},
            [],
        ),
        (
            facts(CAPTURED, SECOND),
            "double_payment",
            "yes",
            [B],
            {"subject": "pay_B2", "other_subject": "pay_C3"},
            ["evidence_is_about_something_else"],
        ),
        (
            facts(FAILED, CAPTURED),
            "double_payment",
            "yes",
            [A, B],
            {"subject": "pay_A1", "other_subject": "pay_B2"},
            ["fewer_than_two_payments_kept_money"],
        ),
        (
            facts(CAPTURED),
            "double_payment",
            "yes",
            [B],
            {"subject": "pay_B2", "other_subject": "pay_B2"},
            ["subject_unknown_for_this_purchase"],
        ),
        (
            facts(CAPTURED, replace(SECOND, refunded_minor=349_900)),
            "double_payment",
            "yes",
            [B, C],
            {"subject": "pay_B2", "other_subject": "pay_C3"},
            ["fewer_than_two_payments_kept_money"],
        ),
    ],
)
def test_findings(
    known: PurchaseFacts,
    kind: str,
    says: str,
    evidence: list[str],
    more: dict[str, Any],
    refused: list[str],
) -> None:
    assert check(known, kind, says, *evidence, **more) == refused


def test_unverified_or_expired_evidence_alone_is_not_enough() -> None:
    (item,) = FAILED.ledger
    extra = replace(item, evidence_id="weak", verified=False)
    old = replace(item, evidence_id="old", fresh_until=NOW - timedelta(minutes=1))
    known = facts(replace(FAILED, ledger=(item, extra, old)))
    say = ("payment_status", "failed")
    assert check(known, *say, "weak", subject="pay_A1") == ["evidence_is_not_verified"]
    assert check(known, *say, "old", subject="pay_A1") == ["evidence_has_expired"]
    # Beside good evidence it does no harm.
    assert check(known, *say, "weak", A, subject="pay_A1") == []


def test_a_customers_word_never_supports_itself() -> None:
    word = StatementRecord("m1", 1, ClaimKind.PAYMENT_MADE, "stated", None, None, NOW)
    known = facts(FAILED, CAPTURED, statements=(word,))
    say = ("customer_statement_supported", "yes")
    assert check(known, *say, word.evidence_id, subject=word.subject) == [
        "customer_word_is_not_payment_evidence"
    ]
    assert check(known, *say, word.evidence_id, B, subject=word.subject) == []
    assert "customer_word_is_not_payment_evidence" in check(
        known, "purchase_paid", "yes", word.evidence_id
    )


def test_an_uncertain_failure_is_not_a_failure_for_good() -> None:
    known = facts(replace(FAILED, failure=FailureClass.UNCERTAIN))
    assert check(known, "known_payments_all_failed", "yes", A) == [
        "failed_payment_may_still_succeed"
    ]


@pytest.mark.parametrize(
    ("words", "problems"),
    [
        ("The order_id and pay_later option of pay_A1 were checked.", []),
        ("Payment PAY_a1 failed.", []),
        ("Payment pay_NtZ9qJ2k was captured.", ["text_names_unknown_id"]),
        ("See link plink_9xKq2.", ["text_names_unknown_id"]),
        ("Case b0000000-0000-0000-0000-000000000009.", ["text_names_unknown_id"]),
        ("₹3,499 failed.", []),
        ("₹34,990 was paid.", ["text_names_unknown_amount"]),
    ],
)
def test_words_may_not_name_unknown_things(words: str, problems: list[str]) -> None:
    known = facts(FAILED)
    assert [p.value for p in text_problems([words], known, shown=everything(known))] == problems


def conclude(**changes: Any) -> InvestigatorTurn:
    return InvestigatorTurn.model_validate(
        {
            "action": InvestigationTurnAction.COMPLETE,
            "summary": "Checked.",
            "evidence_ids": [A],
            "findings": [
                {
                    "kind": "payment_status",
                    "says": "failed",
                    "subject": "pay_A1",
                    "evidence_ids": [A],
                }
            ],
        }
        | changes
    )


def test_one_wrong_finding_refuses_the_answer_and_its_advice() -> None:
    known = facts(FAILED)
    gaps = find_gaps(known)
    assert gaps == ()
    steps = assess_steps(known, gaps)
    suggestion = {
        "step": "suggest_recovery_action",
        "reason": "Failed for good.",
        "evidence_ids": [A],
        "recovery_action": "create_payment_link",
    }
    good = conclude(next_steps=[suggestion])
    fine = review_answer(good, known, gaps, steps, shown=everything(known))
    assert (fine.refused, fine.steps[0].accepted) == (False, True)

    wrong = good.findings[0].model_dump() | {"says": "captured"}
    bad = review_answer(
        conclude(findings=[good.findings[0].model_dump(), wrong], next_steps=[suggestion]),
        known,
        gaps,
        steps,
        shown=everything(known),
    )
    assert bad.refused
    assert [item.accepted for item in bad.findings] == [True, False]
    assert bad.steps[0].refusals == ("conclusion_was_refused",)


@pytest.mark.parametrize(
    ("change", "refused"),
    [
        ({}, ()),
        ({"evidence_ids": ()}, ("no_evidence_cited",)),
        ({"evidence_ids": ("made-up",)}, ("evidence_not_read_in_this_investigation",)),
        ({"evidence_ids": ("order:order_1:1-payments",)}, ("evidence_does_not_support_this_step",)),
        ({"recovery_action": "send_recovery_message"}, ("not_a_known_recovery_action",)),
        ({"recovery_action": None}, ("not_a_known_recovery_action",)),
        (
            {"step": "investigate_double_payment", "recovery_action": None},
            ("no_second_successful_payment_is_known",),
        ),
    ],
)
def test_a_suggestion_must_fit_and_say_why(
    change: dict[str, Any], refused: tuple[str, ...]
) -> None:
    known = facts(FAILED)
    step = ProposedStep.model_validate(
        {
            "step": "suggest_recovery_action",
            "reason": "x",
            "evidence_ids": (A,),
            "recovery_action": "create_payment_link",
        }
        | change
    )
    assessed = assess_steps(known, find_gaps(known))
    assert review_step(step, assessed, shown=everything(known)).refusals == refused


def test_the_policy_alone_does_not_make_a_new_link_fit() -> None:
    """The policy answers per case. An open payment on any order is a doubt here too."""
    open_payment = paid("D4", PaymentState.AUTHORIZED)
    known = facts(FAILED, open_payment)
    assert not assess_steps(known, find_gaps(known))[NextStep.SUGGEST_RECOVERY_ACTION].fits


def test_tools_without_data_are_not_offered() -> None:
    names = {tool["name"] for tool in offered_tools(facts(FAILED))}
    assert "get_verified_webhooks" in names
    assert not {"get_similar_outcomes", "get_provider_order", "get_route_health"} & names


def test_the_answer_form_works_for_both_adapters() -> None:
    """Every part has one plain type, because one of the adapters accepts nothing else."""

    def walk(part: Any) -> None:
        assert isinstance(part["type"], str)
        for child in part.get("properties", {}).values():
            walk(child)
        if "items" in part:
            walk(part["items"])

    walk(ANSWER_SCHEMA)
