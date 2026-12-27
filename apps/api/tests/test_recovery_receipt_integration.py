"""Receipts of whole recoveries, with real services and PostgreSQL.

Razorpay and the models are stand-ins here. The tests show what a receipt binds and what its
check can and cannot find. They say nothing about how much money comes back.
"""

import json
import re
from collections.abc import AsyncIterator
from copy import deepcopy
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, or_, select, text, update

from app.api.routes.customer_messages import message_signature
from app.core.config import Settings, get_settings
from app.core.database import get_database_session
from app.db.models.payment import PaymentAttempt
from app.db.models.payment_truth import PaymentEvidenceRecord
from app.db.models.recovery import RecoveryAuditEvent
from app.db.models.recovery_decision import RecoveryDecisionRecord
from app.db.models.recovery_receipt import RecoveryReceipt
from app.main import app
from app.services.recovery_approval_service import (
    RecoveryApprovalDecision,
    decide_recovery_approval,
)
from app.services.recovery_audit_store import verify_persisted_recovery_audit_chain
from app.services.recovery_receipt_document import (
    RECEIPT_EVENT,
    canonical_hash,
    check_document,
    section_hashes,
)
from app.services.recovery_receipt_service import (
    ReceiptVerification,
    issue_due_receipts,
    list_receipts,
    load_receipt,
    verify_receipt,
)
from tests.test_customer_message_integration import say
from tests.test_purchase_investigation_integration import (
    UNCERTAIN,
    StandIn,
    finding,
    investigate,
    status_of,
    two_orders,
)
from tests.test_purchase_recovery_integration import AMOUNT, Shop, at
from tests.test_purchase_recovery_integration import shop as shop
from tests.test_recovery_decision_integration import failed_case, sweep
from tests.test_safe_core_integration import approval_of, approve

VALID, MODIFIED, INCOMPLETE = "valid", "modified_or_inconsistent", "incomplete_or_unavailable"
SECRET = "a signing secret that only these tests use"


@pytest_asyncio.fixture(autouse=True)
async def _only_our_receipts(shop: Shop) -> AsyncIterator[None]:
    yield
    async with shop.sessions.begin() as session:
        await session.execute(
            delete(RecoveryReceipt).where(
                or_(
                    RecoveryReceipt.account_id == shop.account_id,
                    RecoveryReceipt.account_id.is_(None),
                )
            )
        )


async def issue(shop: Shop, minute: float) -> None:
    """What the worker does at the end of a pass: explain, then write receipts."""
    await sweep(shop, minute)
    result = await issue_due_receipts(shop.sessions, reference_time=at(minute), batch_size=1_000)
    assert result.failed == 0


async def receipts(
    shop: Shop, case_id: UUID | None = None, purchase_id: UUID | None = None
) -> list[RecoveryReceipt]:
    """Oldest first."""
    async with shop.sessions() as session:
        found = await list_receipts(session, recovery_case_id=case_id, purchase_id=purchase_id)
    return list(reversed(found))


async def check(shop: Shop, receipt_id: UUID, **options: Any) -> ReceiptVerification:
    async with shop.sessions() as session:
        receipt = await load_receipt(session, receipt_id=receipt_id)
        assert receipt is not None
        return await verify_receipt(session, receipt, **options)


def failed(result: ReceiptVerification) -> dict[str, tuple[str, ...]]:
    return {item.name: item.details for item in result.checks if item.result == "failed"}


def unavailable(result: ReceiptVerification) -> dict[str, tuple[str, ...]]:
    return {item.name: item.details for item in result.checks if item.result == "unavailable"}


def part(receipt: RecoveryReceipt, name: str) -> Any:
    return receipt.document["sections"][name]  # type: ignore[index]


async def recovered(shop: Shop) -> UUID:
    case_id = await failed_case(shop)
    action_id = await shop.plan(case_id, approval_threshold_minor=1)
    await approve(shop, action_id, 2.5)
    await issue(shop, 2.6)
    await shop.send_link(action_id)
    await issue(shop, 3.5)
    shop.links.pay(shop.payment_id("link"))
    assert await shop.reconcile(case_id, action_id, 5) == "recovered"
    await issue(shop, 5.5)
    return case_id


# --- What a receipt binds. ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_recovery_is_bound_from_the_failure_to_the_ledger(shop: Shop) -> None:
    case_id = await recovered(shop)
    *_, last = await receipts(shop, case_id)

    assert (last.kind, last.stage, last.missing) == ("recovered", "closed", [])
    assert last.account_id == shop.account_id
    header = last.document["header"]
    assert header["recovery_case_id"] == str(case_id)  # type: ignore[index]
    assert header["purchase_id"] == str((await shop.purchase()).id)  # type: ignore[index]

    money = part(last, "money")
    assert money["order_visibility"] == "known_orders_only"
    payment = next(p for p in money["payments"] if p["payment_id"] == shop.payment_id("a"))
    assert payment["truth"]["version"] >= 1 and payment["truth"]["evidence"]

    decision = part(last, "decision")
    assert decision["earlier"] and decision["selected"]["rejected_alternatives"]
    (checked,) = part(last, "safety_checks")["actions"]
    # Asked again right before the link was made, with the approval at hand.
    assert (checked["outcome"], checked["guardrails"]) == ("allow", [])
    assert checked["checks"] and checked["policy_version"]

    (approval,) = part(last, "approvals")["approvals"]
    assert (approval["status"], approval["decided_by"]) == ("approved", "reviewer-1")
    assert approval["facts_sha256"] and approval["evidence_versions"]

    (action,) = part(last, "execution")["actions"]
    (link_id,) = shop.links.links
    assert (action["provider_id"], action["status"], action["attempts"]) == (
        link_id,
        "succeeded",
        1,
    )
    assert "action.payment_link.succeeded" in [
        event["event"] for event in part(last, "execution")["events"]
    ]
    ledger = part(last, "outcome")["ledger"]
    assert (ledger["status"], ledger["recovered_minor"]) == ("recovered", AMOUNT)
    assert part(last, "ai")["a_model_took_part"] is False
    assert part(last, "ai")["planner"]["recorded"]["fallback_reason"] == "not_configured"
    assert part(last, "uncertainty")["always"]

    kinds = {item["kind"] for item in part(last, "sources")["records"]}
    assert {
        "payment_evidence",
        "payment_truth",
        "decision",
        "proposed_action",
        "approval_request",
        "approval_decision",
        "outcome_observation",
    } <= kinds
    result = await check(shop, last.id)
    assert (result.status, failed(result), unavailable(result)) == (VALID, {}, {})


@pytest.mark.asyncio
async def test_a_link_that_was_sent_is_not_shown_as_a_recovery(shop: Shop) -> None:
    case_id = await failed_case(shop)
    await shop.send_link(await shop.plan(case_id))
    await issue(shop, 4)
    (receipt,) = await receipts(shop, case_id)
    assert receipt.kind != "recovered"
    assert receipt.stage == "in_progress"
    assert part(receipt, "outcome")["ledger"] is None
    assert (await check(shop, receipt.id)).status == VALID


@pytest.mark.asyncio
async def test_an_older_version_stays_valid_when_the_recovery_goes_on(shop: Shop) -> None:
    case_id = await recovered(shop)
    versions = await receipts(shop, case_id)
    assert [item.receipt_number for item in versions] == list(range(1, len(versions) + 1))
    assert len(versions) == 3
    assert [item.superseded_at is None for item in versions] == [False, False, True]
    for before, after in zip(versions, versions[1:], strict=False):
        assert after.previous_receipt_sha256 == before.document_sha256
    for item in versions:
        result = await check(shop, item.id)
        assert result.status == VALID, failed(result)
    # The receipts are part of the case's own chain, not of a second one.
    async with shop.sessions() as session:
        assert (
            await verify_persisted_recovery_audit_chain(session, recovery_case_id=case_id)
        ).valid
        written = await session.scalars(
            select(RecoveryAuditEvent.event_data)
            .where(
                RecoveryAuditEvent.recovery_case_id == case_id,
                RecoveryAuditEvent.event_type == RECEIPT_EVENT,
            )
            .order_by(RecoveryAuditEvent.sequence_number)
        )
        assert [item["document_sha256"] for item in written] == [
            item.document_sha256 for item in versions
        ]


@pytest.mark.asyncio
async def test_looking_again_without_news_writes_nothing(shop: Shop) -> None:
    case_id = await failed_case(shop)
    await shop.plan(case_id)
    for minute in (3, 3.5, 4, 30, 60):
        await issue(shop, minute)
    assert len(await receipts(shop, case_id)) == 1


# --- Every kind of ending. ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_waiting_for_an_uncertain_payment_has_a_receipt(shop: Shop) -> None:
    case_id = await failed_case(shop, **UNCERTAIN)
    await issue(shop, 3)
    (receipt,) = await receipts(shop, case_id)
    assert (receipt.kind, receipt.stage) == ("waiting", "in_progress")
    assert part(receipt, "decision")["selected"]["holds"] == ["money_safety"]
    questions = [item["question"] for item in part(receipt, "uncertainty")["open_questions"]]
    assert f"payment_undecided:{shop.payment_id('a')}" in questions


@pytest.mark.asyncio
async def test_a_paid_purchase_a_double_payment_and_a_refusal_have_their_own_kind(
    shop: Shop,
) -> None:
    case_id = await failed_case(shop)
    action_id = await shop.plan(case_id, approval_threshold_minor=1)
    approval = await approval_of(shop, action_id)
    async with shop.sessions.begin() as session:
        await decide_recovery_approval(
            session,
            approval_id=approval.id,
            decision=RecoveryApprovalDecision.REJECT,
            reviewer_id="reviewer-2",
            reason="The customer called us: please do not write",
            expected_version=approval.version,
            decided_at=at(3),
        )
    await issue(shop, 4)
    await shop.webhook("b", "captured", 5)
    await issue(shop, 6)
    await shop.webhook("c", "captured", 7)
    await issue(shop, 8)

    refused, paid, twice = await receipts(shop, case_id)
    assert (refused.kind, paid.kind, twice.kind) == (
        "action_rejected",
        "already_paid",
        "escalated",
    )
    (decided,) = part(refused, "approvals")["approvals"]
    assert (decided["status"], decided["decided_by"]) == ("rejected", "reviewer-2")
    # What the person wrote is bound by its hash and not repeated.
    assert "please do not write" not in json.dumps(refused.document)
    assert part(paid, "outcome")["paid_by_payment"] == shop.payment_id("b")
    assert part(twice, "outcome")["possible_double_payment"] is True
    for item in (refused, paid, twice):
        assert (await check(shop, item.id)).status == VALID


@pytest.mark.asyncio
async def test_doing_nothing_was_right_when_the_customer_paid_alone(shop: Shop) -> None:
    await shop.webhook("a", "failed", 0)
    await shop.webhook("b", "captured", 2)
    await issue(shop, 3)
    await issue(shop, 4)
    purchase = await shop.purchase()

    (receipt,) = await receipts(shop, purchase_id=purchase.id)
    assert (receipt.kind, receipt.stage) == ("no_action_needed", "closed")
    assert receipt.recovery_case_id is None
    # No decision was stored, and none is invented.
    assert part(receipt, "decision")["selected"] is None
    assert part(receipt, "execution")["actions"] == []
    result = await check(shop, receipt.id)
    assert result.status == VALID
    assert "audit_chain" in [i.name for i in result.checks if i.result == "not_applicable"]

    # A later refund is news, and the first receipt stays what it was.
    await shop.webhook("b", "refunded", 6, extra={"amount_refunded": AMOUNT})
    await issue(shop, 7)
    first, second = await receipts(shop, purchase_id=purchase.id)
    assert first.id == receipt.id
    assert (await check(shop, first.id)).status == VALID
    assert second.previous_receipt_sha256 == first.document_sha256


@pytest.mark.asyncio
async def test_a_payment_that_worked_at_once_needs_no_receipt(shop: Shop) -> None:
    await shop.webhook("b", "captured", 2)
    await issue(shop, 3)
    assert await receipts(shop, purchase_id=(await shop.purchase()).id) == []


@pytest.mark.asyncio
async def test_an_approval_that_no_longer_fits_is_shown_with_what_changed(shop: Shop) -> None:
    case_id = await failed_case(shop)
    action_id = await shop.plan(case_id, approval_threshold_minor=1)
    await approve(shop, action_id, 2.5)
    await issue(shop, 2.7)
    await shop.webhook("b", "failed", 3)
    await issue(shop, 3.5)

    before, after = await receipts(shop, case_id)
    (then,), (now,) = (part(item, "approvals")["approvals"] for item in (before, after))
    assert (then["usable_now"], now["usable_now"]) == (True, False)
    assert now["not_usable_because"] == "facts_changed"
    assert any(name.startswith("payment.") for name in now["facts_that_changed"])
    # Both name the evidence that the person saw, which did not change.
    assert then["facts_sha256"] == now["facts_sha256"]
    assert (await check(shop, before.id)).status == VALID


@pytest.mark.asyncio
async def test_a_model_is_named_and_its_refused_finding_is_kept_apart(shop: Shop) -> None:
    case_id, _ = await two_orders(shop, "failed", **UNCERTAIN)
    await say(shop, "I already paid, the money left my account", 3)
    a, b = shop.payment_id("a"), shop.payment_id("b")
    await investigate(
        shop,
        case_id,
        StandIn(
            lambda s: {
                "findings": [
                    status_of(s, a),
                    # Wrong: nobody knows yet how the second payment ends.
                    finding(
                        "payment_status", "captured", s.payment(b)["evidence_ids"][0], subject=b
                    ),
                ]
            },
            lookups=[("get_purchase_payments", {})],
        ),
    )
    await issue(shop, 6)
    *_, receipt = await receipts(shop, case_id)

    ai = part(receipt, "ai")
    assert (ai["a_model_took_part"], ai["allowed_to_act"], ai["changed_the_decision"]) == (
        True,
        False,
        False,
    )
    (asked,) = [item for item in ai["investigations"] if item["model_took_part"]]
    assert (asked["provider"], asked["model"]) == ("stand-in", "written-by-hand")
    refused = asked["rejected_findings"]
    assert [item["subject"] for item in refused] == [b]
    assert refused[0]["refused_because"]
    claims = part(receipt, "customer_claims")["messages"][0]
    assert claims["read_by"].startswith("rules")
    assert claims["claims"] and "money left" not in json.dumps(receipt.document)
    # What the model and the customer said is nowhere among the payments.
    assert all(item["status"] != "captured" for item in part(receipt, "money")["payments"])
    assert (await check(shop, receipt.id)).status == VALID


# --- What the check finds. ----------------------------------------------------------------------


async def rewrite(shop: Shop, receipt: RecoveryReceipt, document: Any, *, rehash: bool) -> None:
    values: dict[str, Any] = {"document": document}
    if rehash:
        document["section_sha256"] = section_hashes(document["sections"])
        document["header"]["content_sha256"] = canonical_hash(
            {
                "schema": document["schema"],
                "kind": document["header"]["kind"],
                "stage": document["header"]["stage"],
                "missing": document["header"]["missing"],
                "section_sha256": document["section_sha256"],
            }
        )
        values |= {
            "document_sha256": canonical_hash(document),
            "content_sha256": document["header"]["content_sha256"],
        }
    async with shop.sessions.begin() as session:
        await session.execute(
            update(RecoveryReceipt).where(RecoveryReceipt.id == receipt.id).values(**values)
        )


@pytest.mark.asyncio
async def test_a_changed_amount_names_the_section(shop: Shop) -> None:
    case_id = await recovered(shop)
    *_, receipt = await receipts(shop, case_id)
    document = deepcopy(receipt.document)
    document["sections"]["outcome"]["ledger"]["recovered_minor"] += 1  # type: ignore[index]
    await rewrite(shop, receipt, document, rehash=False)

    result = await check(shop, receipt.id)
    assert result.status == MODIFIED
    assert failed(result)["sections"] == ("outcome",)
    assert "document" in failed(result)


@pytest.mark.asyncio
async def test_new_hashes_do_not_hide_a_change_from_the_audit_chain(shop: Shop) -> None:
    case_id = await recovered(shop)
    *_, receipt = await receipts(shop, case_id)
    known = receipt.document_sha256
    document = deepcopy(receipt.document)
    document["sections"]["outcome"]["ledger"]["recovered_minor"] += 1  # type: ignore[index]
    await rewrite(shop, receipt, document, rehash=True)

    result = await check(shop, receipt.id)
    assert result.status == MODIFIED
    assert failed(result) == {"recorded_in_audit_chain": ("another_hash",)}
    assert "outside_hash" in failed(await check(shop, receipt.id, expected_sha256=known))


@pytest.mark.asyncio
async def test_without_a_case_only_an_outside_hash_finds_a_perfect_forgery(shop: Shop) -> None:
    """The limit of the guarantee, kept as a test so that nobody claims more."""
    await shop.webhook("a", "failed", 0)
    await shop.webhook("b", "captured", 2)
    await issue(shop, 3)
    (receipt,) = await receipts(shop, purchase_id=(await shop.purchase()).id)
    known = receipt.document_sha256
    document = deepcopy(receipt.document)
    document["sections"]["subject"]["amount_minor"] = 1  # type: ignore[index]
    await rewrite(shop, receipt, document, rehash=True)

    assert (await check(shop, receipt.id)).status == VALID
    outside = await check(shop, receipt.id, expected_sha256=known.upper())
    assert (outside.status, outside.compared_with_outside_hash) == (MODIFIED, True)


@pytest.mark.asyncio
async def test_changed_and_deleted_evidence_are_told_apart(shop: Shop) -> None:
    case_id = await failed_case(shop)
    await shop.plan(case_id)
    await issue(shop, 3)
    (receipt,) = await receipts(shop, case_id)
    evidence = next(
        UUID(item["id"])
        for item in part(receipt, "sources")["records"]
        if item["kind"] == "payment_evidence"
    )
    async with shop.sessions.begin() as session:
        await session.execute(
            update(PaymentEvidenceRecord)
            .where(PaymentEvidenceRecord.id == evidence)
            .values(fact_value="captured")
        )
    result = await check(shop, receipt.id)
    assert (result.status, failed(result)) == (
        MODIFIED,
        {"evidence_unchanged": (f"payment_evidence:{evidence}",)},
    )
    async with shop.sessions.begin() as session:
        await session.execute(
            delete(PaymentEvidenceRecord).where(PaymentEvidenceRecord.id == evidence)
        )
    result = await check(shop, receipt.id)
    assert (result.status, failed(result)) == (INCOMPLETE, {})
    assert unavailable(result) == {"evidence_available": (f"payment_evidence:{evidence}",)}


@pytest.mark.asyncio
async def test_a_changed_decision_or_audit_event_is_found(shop: Shop) -> None:
    case_id = await failed_case(shop)
    await shop.plan(case_id)
    await issue(shop, 3)
    (receipt,) = await receipts(shop, case_id)
    decision = RecoveryDecisionRecord
    async with shop.sessions.begin() as session:
        await session.execute(
            update(decision)
            .where(decision.recovery_case_id == case_id)
            .values(reasons=["a_better_reason"])
        )
        await session.execute(
            update(RecoveryAuditEvent)
            .where(
                RecoveryAuditEvent.recovery_case_id == case_id,
                RecoveryAuditEvent.sequence_number == 1,
            )
            .values(event_data={"nothing": "happened"})
        )
    result = await check(shop, receipt.id)
    assert result.status == MODIFIED
    assert failed(result)["audit_chain"] == ("event_hash_mismatch", "event:1")
    assert failed(result)["evidence_unchanged"][0].startswith("decision:")


@pytest.mark.asyncio
async def test_an_older_receipt_cannot_be_changed_or_removed_quietly(shop: Shop) -> None:
    case_id = await recovered(shop)
    first, second, _ = await receipts(shop, case_id)
    document = deepcopy(first.document)
    document["header"]["kind"] = "waiting"  # type: ignore[index]
    await rewrite(shop, first, document, rehash=False)
    assert failed(await check(shop, first.id)).keys() >= {"content", "document", "identity"}
    assert failed(await check(shop, second.id)) == {"previous_receipt": (str(first.id),)}

    async with shop.sessions.begin() as session:
        await session.execute(delete(RecoveryReceipt).where(RecoveryReceipt.id == first.id))
    result = await check(shop, second.id)
    assert (result.status, unavailable(result)) == (
        INCOMPLETE,
        {"previous_receipt": ("not_stored",)},
    )


# --- Honest about gaps. -------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_missing_parts_are_listed_and_not_filled_in(shop: Shop) -> None:
    case_id = await failed_case(shop)
    action_id = await shop.plan(case_id, approval_threshold_minor=1)
    async with shop.sessions.begin() as session:
        # As it looked before decisions and approved facts were stored.
        await session.execute(
            text("DELETE FROM recovery_decisions WHERE recovery_case_id = :c"), {"c": case_id}
        )
        await session.execute(
            text(
                "UPDATE recovery_approvals SET approved_facts = NULL, facts_sha256 = NULL "
                "WHERE recovery_action_id = :a"
            ),
            {"a": action_id},
        )
    result = await issue_due_receipts(shop.sessions, reference_time=at(3), batch_size=1_000)
    assert result.failed == 0
    (receipt,) = await receipts(shop, case_id)
    approval = await approval_of(shop, action_id)
    assert receipt.missing == sorted(
        [f"approval_facts_not_recorded:{approval.id}", "decision_not_recorded"]
    )
    assert receipt.kind == "undecided"
    assert part(receipt, "decision")["selected"] is None
    checked = await check(shop, receipt.id)
    # Nothing was changed, and it still is not the whole story.
    assert (checked.status, checked.integrity) == (INCOMPLETE, VALID)


@pytest.mark.asyncio
async def test_old_cases_get_no_receipt_afterwards(shop: Shop) -> None:
    case_id = await failed_case(shop)
    await shop.plan(case_id)
    async with shop.sessions.begin() as session:
        await session.execute(
            text("UPDATE recovery_cases SET updated_at = :then WHERE id = :c"),
            {"then": at(-60 * 24 * 30), "c": case_id},
        )
    await issue_due_receipts(shop.sessions, reference_time=at(3), batch_size=1_000)
    assert await receipts(shop, case_id) == []


@pytest.mark.asyncio
async def test_records_of_another_shop_are_never_shown(shop: Shop) -> None:
    case_id = await failed_case(shop)
    await shop.webhook("b", "failed", 2)
    async with shop.sessions.begin() as session:
        await session.execute(
            update(PaymentAttempt)
            .where(PaymentAttempt.provider_payment_id == shop.payment_id("b"))
            .values(account_id="acc_other"),
        )
    await issue(shop, 3)
    (receipt,) = await receipts(shop, case_id)
    assert receipt.missing == ["records_of_another_shop_are_attached"]
    # Neither shop finds it, and it holds no payment of either.
    assert receipt.account_id is None
    assert "pay_" not in json.dumps(receipt.document)
    assert (await check(shop, receipt.id)).status == INCOMPLETE


def test_a_schema_that_nobody_knows_is_unavailable_and_not_broken() -> None:
    (only,) = check_document({"schema": "reclaimrail.recovery.receipt.v9"}, stored_sha256="0" * 64)
    assert (only.name, only.result) == ("schema", "unavailable")


# --- The entries. -------------------------------------------------------------------------------


def signed(account_id: str, secret: str, question: dict[str, object]) -> dict[str, Any]:
    body = json.dumps({"question": "recovery_receipts"} | question).encode()
    stamp = str(int(datetime.now(UTC).timestamp()))
    return {
        "content": body,
        "headers": {
            "X-ReclaimRail-Account": account_id,
            "X-ReclaimRail-Timestamp": stamp,
            "X-ReclaimRail-Signature": message_signature(
                secret, account_id=account_id, timestamp=stamp, body=body
            ),
        },
    }


@pytest_asyncio.fixture
async def client(shop: Shop) -> AsyncIterator[AsyncClient]:
    async def session_of_shop() -> Any:
        async with shop.sessions() as session:
            yield session

    guarded = Settings.model_validate(
        get_settings().model_dump()
        | {
            "reviewer_access_token": "only-for-this-test",
            "merchant_message_keys": {shop.account_id: SECRET, "acc_other": SECRET[::-1]},
        }
    )
    app.dependency_overrides[get_database_session] = session_of_shop
    app.dependency_overrides[get_settings] = lambda: guarded
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as entry:
            yield entry
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_a_reviewer_reads_and_checks_and_nobody_else_does(
    shop: Shop, client: AsyncClient
) -> None:
    case_id = await recovered(shop)
    root, token = (
        "/recovery/dashboard/receipts",
        {"X-ReclaimRail-Reviewer-Token": "only-for-this-test"},
    )
    listed = await client.get(root, params={"recovery_case_id": str(case_id)}, headers=token)
    newest = listed.json()["receipts"][0]
    url = f"{root}/{newest['id']}"
    for path in (root, url, f"{url}/verification"):
        assert (await client.get(path)).status_code == 401
        for method in ("post", "put", "patch", "delete"):
            answer = await getattr(client, method)(path, headers=token)
            assert answer.status_code == 405

    assert [item["receipt_number"] for item in listed.json()["receipts"]] == [3, 2, 1]
    document = (await client.get(url, headers=token)).json()["document"]
    # Anyone who has the document can work out its hash without us.
    assert canonical_hash(document) == newest["document_sha256"]
    checked = (await client.get(f"{url}/verification", headers=token)).json()
    assert (checked["status"], checked["newest_version"]) == (VALID, True)
    assert "expected_sha256" in checked["trust_boundary"]
    wrong = await client.get(
        f"{url}/verification", params={"expected_sha256": "0" * 64}, headers=token
    )
    assert wrong.json()["status"] == MODIFIED

    none = await client.get(root, params={"recovery_case_id": str(uuid4())}, headers=token)
    assert (none.json()["status"], none.json()["reason"]) == (INCOMPLETE, "no_receipt_was_issued")
    assert (await client.get(f"{root}/{uuid4()}", headers=token)).status_code == 404
    assert (await client.get(root, headers=token)).status_code == 422


@pytest.mark.asyncio
async def test_a_shop_finds_only_its_own_receipts(shop: Shop, client: AsyncClient) -> None:
    case_id = await recovered(shop)
    *_, newest = await receipts(shop, case_id)
    url = "/merchant/recovery-receipts/query"
    by_order, by_id = {"order_id": shop.order_id}, {"receipt_id": str(newest.id)}

    mine = await client.post(url, **signed(shop.account_id, SECRET, by_order))
    assert [item["receipt_number"] for item in mine.json()["receipts"]] == [3, 2, 1]
    one = (await client.post(url, **signed(shop.account_id, SECRET, by_id))).json()
    assert one["verification"]["status"] == VALID
    assert one["receipt"]["document_sha256"] == newest.document_sha256

    other = await client.post(url, **signed("acc_other", SECRET[::-1], by_order))
    assert other.json()["receipts"] == []
    refused = await client.post(url, **signed("acc_other", SECRET[::-1], by_id))
    unknown = await client.post(
        url, **signed("acc_other", SECRET[::-1], {"receipt_id": str(uuid4())})
    )
    # Whether it exists at another shop cannot be told.
    assert (refused.status_code, refused.json()) == (unknown.status_code, unknown.json())
    assert refused.status_code == 404
    forged = await client.post(url, **signed(shop.account_id, SECRET[::-1], by_id))
    assert forged.status_code == 401
    odd = await client.post(url, **signed(shop.account_id, SECRET, {**by_order, "sql": "1"}))
    assert (odd.status_code, "sql" in odd.json()["detail"]) == (422, True)


@pytest.mark.asyncio
async def test_personal_details_and_link_addresses_stay_out(shop: Shop) -> None:
    contact = {"email": "asha@example.com", "contact": "+919800000001"}
    await shop.webhook("a", "failed", 0, extra={**contact, "notes": {"name": "Asha Rao"}})
    opened = await shop.open_case("a", 1)
    assert opened.recovery_case is not None
    await say(shop, "This is Asha Rao, 9800000001. I already paid", 1.5)
    await issue(shop, 3)
    for receipt in await receipts(shop, opened.recovery_case.id):
        # A random ID or hash can hold any five digits by chance.
        written = re.sub(
            r"[0-9a-f]{32,}|[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}",
            "",
            json.dumps(receipt.document),
        )
        assert "account_id" in written
        for secret in ("asha", "Asha", "98000", "rzp.io", "http"):
            assert secret not in written
