"""What surrounds the links: the frozen pilot, the two answers about a refund, and no effect.

Counterexamples for the comparisons themselves stand in ``test_claim_links_independent.py``. They
were written by somebody who saw the contract and not the code.
"""

import re
from pathlib import Path
from uuid import UUID

from app.domain.customer_messages.baseline import read_by_rules
from app.domain.customer_messages.claims import (
    ClaimKind,
    ClaimVerdict,
    PaymentFact,
    caution_for,
    check_claim,
)
from app.domain.payments import PaymentState
from app.domain.payments.truth import PaymentTruthEvidenceFact, resolve_payment_truth
from app.domain.purchase_investigation.claim_links import (
    Money,
    link_outages,
    link_payments,
    said_in,
)
from app.domain.purchase_investigation.connections import find_connections
from app.domain.purchase_investigation.facts import PaymentRecord
from app.domain.recovery.contracts import PaymentEvidenceSource
from app.evaluation.investigations.second_cases import second_pilot_cases
from app.evaluation.investigations.second_scoring import _joins
from tests.connection_cases import AMOUNT, CAPTURED, NOW, claim, facts, payment

APP = Path(__file__).resolve().parents[1] / "app"


def test_the_six_known_cases_are_answered_and_stay_as_they_were() -> None:
    """A check and no result: these cases were known when the links were written."""
    right = wrong = 0
    for case in second_pilot_cases():
        links = link_payments(case.facts, map(said_in, case.facts.statements))
        pairs = [
            (link.said.evidence_id, link.payment.evidence_id) for link in links if link.payment
        ]
        pairs += [
            (o.approval.evidence_id, o.incident.evidence_id) for o in link_outages(case.facts)
        ]
        for pair in pairs:
            hit = any(_joins(joined, pair) for joined in case.joined)
            right, wrong = right + hit, wrong + (not hit)
        # The old connections still find nothing here. The pilot was scored against that.
        assert find_connections(case.facts) == ()
    assert (right, wrong) == (4, 0)


def _users_of(modules: str) -> set[str]:
    return {
        path.relative_to(APP).as_posix()
        for path in APP.rglob("*.py")
        if re.search(
            rf"^\s*(?:from|import)\s.*(?:{modules})\b", path.read_text("utf-8"), re.MULTILINE
        )
    }


def test_only_the_record_uses_the_links() -> None:
    """They are kept for comparing readers. No decision, API or worker reads them."""
    assert _users_of("claim_links") == {
        "domain/purchase_investigation/link_records.py",
        "domain/purchase_investigation/message_step.py",
        "services/shadow_report_service.py",
    }
    assert _users_of("link_records") == {
        "services/message_link_store.py",
        "services/message_payment_links.py",
        "services/shadow_report_service.py",
        "evaluation/messages/shadow_records.py",
    }
    assert _users_of("message_shadow") == {
        "db/models/__init__.py",
        "services/blind_messages.py",
        "services/message_decision_service.py",
        "services/message_link_store.py",
        "services/message_question.py",
        "services/shadow_report_service.py",
    }
    # The report is read by people. Nothing in the product asks for it.
    assert _users_of("shadow_report_service") == set()
    assert _users_of("message_link_store") == {
        "services/customer_message_ai_service.py",
        "services/customer_message_service.py",
    }
    assert _users_of("message_payment_links") == {"services/message_link_store.py"}
    assert _users_of("shadow_records") == {"services/shadow_report_service.py"}


def _message_check(text: str, paid: PaymentRecord) -> tuple[list[ClaimVerdict], bool]:
    """The way of a message in the product. Is a person asked?"""
    purchase = UUID(int=1)
    decision = resolve_payment_truth(
        (
            PaymentTruthEvidenceFact(
                evidence_id="e-1",
                source=PaymentEvidenceSource.PROVIDER_PAYMENT_API,
                fact_name="payment.status",
                fact_value=paid.state.value,
                content_sha256="0" * 64,
                observed_at=NOW,
                verified=True,
            ),
        ),
        resolved_at=NOW,
    )
    reading = read_by_rules(text)
    checked = [
        check_claim(
            item,
            [
                PaymentFact(
                    ("e-1",),
                    "acc",
                    purchase,
                    paid.payment_id,
                    decision.state,
                    AMOUNT,
                    NOW,
                    returned_minor=paid.refunded_minor,
                )
            ],
            account_id="acc",
            purchase_ids=frozenset({purchase}),
            sent_at=NOW,
            checked_at=NOW,
        )
        for item in reading.claims
    ]
    return [item.verdict for item in checked], bool(caution_for(reading, checked).review)


def test_two_parts_of_the_product_answer_differently_about_a_refunded_payment() -> None:
    """T-190. The check of messages says "confirmed" and, since 1 January 2027, asks a person. The
    investigation, which is off, still says "not backed", because the frozen pilot rests on it.

    The link says what happened: the money left, and it went back. If this test fails because one
    of them was corrected, correct REFUND-LABEL.md too.
    """
    returned = payment("RF", PaymentState.CAPTURED, refunded_minor=AMOUNT, hours=5)
    returned = PaymentRecord(**{**returned.__dict__, "state": PaymentState.REFUNDED})
    purchase = facts(60, [returned], statements=(claim(kind=ClaimKind.MONEY_DEBITED),))
    statement = purchase.statements[0]

    verdicts, a_person_is_asked = _message_check("Money was debited from my account.", returned)
    assert (verdicts, a_person_is_asked) == ([ClaimVerdict.SUPPORTED], True)
    assert purchase.supports(statement) is False
    assert link_payments(purchase, [said_in(statement)])[0].money is Money.RETURNED


def test_a_kept_payment_gets_one_answer_everywhere() -> None:
    kept = payment("KP", CAPTURED, hours=5)
    purchase = facts(61, [kept], statements=(claim(kind=ClaimKind.MONEY_DEBITED),))
    verdicts, _ = _message_check("Money was debited from my account.", kept)
    assert verdicts == [ClaimVerdict.SUPPORTED]
    assert purchase.supports(purchase.statements[0]) is True
    assert link_payments(purchase, [said_in(purchase.statements[0])])[0].money is Money.KEPT
