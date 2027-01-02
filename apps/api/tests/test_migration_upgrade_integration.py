"""The newest migration on a database that already holds data, forwards and back again.

A new database is created for this and dropped afterwards. No other database is touched.
"""

import os
import subprocess
import sys
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import MetaData, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.core.config import get_settings

BEFORE = "0cfdc6963c81"
NOW = datetime(2026, 8, 24, 12, tzinfo=UTC)


class Copy:
    def __init__(self, engine: AsyncEngine, url: str) -> None:
        self.engine, self.url = engine, url

    def alembic(self, *command: str, refused_with: str | None = None) -> None:
        done = subprocess.run(  # noqa: S603
            [sys.executable, "-m", "alembic", *command],
            cwd=Path(__file__).resolve().parents[1],
            env=os.environ | {"RECLAIMRAIL_DATABASE_URL": self.url},
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if refused_with is not None:
            assert done.returncode != 0
            assert refused_with in done.stderr
            return
        assert done.returncode == 0, done.stderr[-2_000:]

    async def add(self, table_name: str, **values: Any) -> UUID:
        """One row. Required columns that the test does not care about get a harmless value."""
        async with self.engine.begin() as connection:
            metadata = MetaData()
            await connection.run_sync(lambda sync: metadata.reflect(sync, only=[table_name]))
            table = metadata.tables[table_name]
            row: dict[str, Any] = {"id": uuid4()}
            for column in table.columns:
                if column.name in values:
                    row[column.name] = values[column.name]
                elif column.name != "id" and not column.nullable and column.server_default is None:
                    kind = str(column.type)
                    row[column.name] = (
                        []
                        if "JSON" in kind
                        else NOW
                        if "TIMESTAMP" in kind
                        else uuid4().hex[: getattr(column.type, "length", None) or 32]
                        if "CHAR" in kind or "TEXT" in kind
                        else 1
                    )
            await connection.execute(table.insert().values(**row))
        return UUID(str(row["id"]))

    async def read(self, query: str) -> dict[object, object]:
        async with self.engine.connect() as connection:
            return {row[0]: row[1] for row in await connection.execute(text(query))}


@pytest_asyncio.fixture
async def copy() -> AsyncIterator[Copy]:
    configured = get_settings().database_url
    if configured is None or not configured.get_secret_value():
        pytest.skip("Database URL is not configured")
    url = make_url(configured.get_secret_value())
    name = f"migration_{uuid4().hex}"
    admin = create_async_engine(url, isolation_level="AUTOCOMMIT")
    async with admin.connect() as connection:
        await connection.execute(text(f'CREATE DATABASE "{name}"'))
    target = url.set(database=name)
    engine = create_async_engine(target)
    try:
        yield Copy(engine, target.render_as_string(hide_password=False))
    finally:
        await engine.dispose()
        async with admin.connect() as connection:
            await connection.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        await admin.dispose()


@pytest.mark.asyncio
async def test_old_outages_survive_and_are_never_called_provider_evidence(copy: Copy) -> None:
    copy.alembic("upgrade", BEFORE)
    common = {
        "scope": "payment_method",
        "dimension_value": "upi",
        "currency": "INR",
        "status": "open",
        "severity": "high",
        "current_window_start": NOW - timedelta(minutes=5),
        "current_window_end": NOW,
        "evidence": {},
    }
    drill = await copy.add("revenue_incidents", fingerprint="test-mode-drill:1", **common)
    old = await copy.add("revenue_incidents", fingerprint="payment_degradation:upi", **common)

    copy.alembic("upgrade", "head")

    kinds = "SELECT id, evidence_kind FROM revenue_incidents"
    assert await copy.read(kinds) == {drill: "drill", old: "unverified"}

    bank = await copy.add(
        "revenue_incidents",
        fingerprint="payment_degradation:bank",
        evidence_kind="provider_events",
        **common | {"scope": "bank", "dimension_value": "netbanking:hdfc"},
    )
    await copy.add(
        "incident_events",
        incident_id=bank,
        kind="opened",
        effect="pauses_recovery",
        details={},
    )
    copy.alembic("downgrade", BEFORE)
    # The older code cannot read "one bank" and would treat it as everybody.
    kept = await copy.read("SELECT id, fingerprint FROM revenue_incidents")
    assert set(kept) == {drill, old}

    copy.alembic("upgrade", "head")
    assert await copy.read(kinds) == {drill: "drill", old: "unverified"}


@pytest.mark.asyncio
async def test_old_investigations_survive_and_belong_to_planning(copy: Copy) -> None:
    before_requests = "42229615d32f"
    copy.alembic("upgrade", before_requests)
    event = await copy.add("webhook_events", processing_status="received")
    attempt = await copy.add("payment_attempts", state_webhook_event_id=event, currency="INR")
    case = await copy.add("recovery_cases", payment_attempt_id=attempt, currency="INR")
    snapshot = await copy.add(
        "payment_truth_snapshots",
        payment_attempt_id=attempt,
        state="payment_failed",
        evidence_digest="a" * 64,
    )
    same = {
        "payment_attempt_id": attempt,
        "truth_snapshot_id": snapshot,
        "recovery_case_id": case,
        "case_version": 1,
        "evidence_version": "a" * 64,
        "status": "fallback",
        "max_duration_ms": 30_000,
        "max_total_tokens": 12_000,
    }
    old = await copy.add("recovery_investigation_sessions", **same)
    step = await copy.add(
        "recovery_investigation_steps", session_id=old, sequence_number=1, outcome="succeeded"
    )

    copy.alembic("upgrade", "head")
    started = "SELECT id, started_by FROM recovery_investigation_sessions"
    assert await copy.read(started) == {old: "planning"}
    assert await copy.read("SELECT id, read_by FROM recovery_investigation_steps") == {
        step: "model"
    }
    connections = "SELECT id, evidence_connections FROM recovery_investigation_sessions"
    assert await copy.read(connections) == {old: []}

    # An operator asked about the same evidence. The older schema has room for one of the two.
    asked = await copy.add(
        "recovery_investigation_sessions",
        started_by="operator",
        requested_by="operator-1",
        request_reason="Please look",
        **same,
    )
    assert set(await copy.read(started)) == {old, asked}
    copy.alembic("downgrade", before_requests)
    left = await copy.read("SELECT id, status FROM recovery_investigation_sessions")
    assert left == {old: "fallback"}
    copy.alembic("upgrade", "head")
    assert await copy.read(started) == {old: "planning"}


@pytest.mark.asyncio
async def test_receipts_start_empty_and_leave_the_cases_alone(copy: Copy) -> None:
    before_receipts = "8f3b6a1d4c72"
    copy.alembic("upgrade", before_receipts)
    event = await copy.add("webhook_events", processing_status="received")
    attempt = await copy.add("payment_attempts", state_webhook_event_id=event, currency="INR")
    case = await copy.add("recovery_cases", payment_attempt_id=attempt, currency="INR")

    copy.alembic("upgrade", "head")
    # Nothing is written afterwards for a case from before.
    assert await copy.read("SELECT id, kind FROM recovery_receipts") == {}
    copy.alembic("downgrade", before_receipts)
    copy.alembic("upgrade", "head")
    assert set(await copy.read("SELECT id, currency FROM recovery_cases")) == {case}


@pytest.mark.asyncio
async def test_original_order_tables_change_no_old_row_and_never_lose_a_new_one(
    copy: Copy,
) -> None:
    before = "7bdc34f4c31c"
    copy.alembic("upgrade", before)
    event = await copy.add("webhook_events", processing_status="received")
    money = {"currency": "INR", "amount_minor": 500}
    purchase = {"status": "paid", "reference_type": "order", "paid_at": NOW, **money}
    direct = await copy.add("purchases", paid_source="customer_payment", **purchase)
    attempt = await copy.add(
        "payment_attempts", state_webhook_event_id=event, purchase_id=direct, **money
    )
    case = await copy.add("recovery_cases", payment_attempt_id=attempt, **money)
    await copy.add("purchases", paid_source="recovery_link", paid_recovery_case_id=case, **purchase)
    run = await copy.add(
        "recovery_agent_runs",
        recovery_case_id=case,
        status="succeeded",
        planner_provider="deterministic",
        completed_at=NOW,
    )
    allowed = {
        "recovery_case_id": case,
        "agent_run_id": run,
        "status": "allowed",
        "policy_outcome": "allow",
    }
    link = await copy.add("recovery_actions", action_type="create_payment_link", **allowed, **money)
    await copy.add(
        "recovery_actions", action_type="stop_recovery", **allowed | {"sequence_number": 2}
    )
    outcome = await copy.add(
        "recovery_outcomes",
        recovery_case_id=case,
        payment_attempt_id=attempt,
        recovery_action_id=link,
        payment_link_id="plink_1",
        status="recovered",
        attribution="direct_payment_link",
        original_amount_minor=500,
        gross_recovered_minor=500,
        outcome_fingerprint="a" * 64,
        currency="INR",
    )
    await copy.add(
        "recovery_outcome_observations",
        recovery_outcome_id=outcome,
        status="recovered",
        attribution="direct_payment_link",
        gross_recovered_minor=500,
        observation_fingerprint="b" * 64,
    )

    async def rows() -> list[dict[object, object]]:
        return [
            await copy.read(
                # Later migrations added these columns. They say nothing in every old row.
                "SELECT id, to_jsonb(t) - ARRAY['outcome_checked_at', 'refund_started_minor', "
                "'refund_unclear_minor', 'refund_unclear_reason', 'refund_said_minor', "
                f"'refund_said_at', 'refund_changed_at'] FROM {table} AS t"  # noqa: S608
            )
            for table in (
                "purchases",
                "payment_attempts",
                "recovery_cases",
                "recovery_actions",
                "recovery_outcomes",
                "recovery_outcome_observations",
            )
        ]

    async def guards() -> dict[object, object]:
        return await copy.read("SELECT proname, 1 FROM pg_proc WHERE proname LIKE 'guard_%'")

    old = await rows()
    assert [len(table) for table in old] == [2, 1, 1, 2, 1, 1]
    copy.alembic("upgrade", "head")
    assert await rows() == old
    assert set(await guards()) == {
        "guard_resume_sessions",
        "guard_recovery_credits",
        "guard_merchant_deliveries",
        "guard_decision_looks",
        "guard_failure_diagnoses",
        "guard_failure_hypotheses",
        "guard_learning_settings",
        "guard_provider_downtimes",
        "guard_purchase_outcomes",
        "guard_strategy_choices",
        # Since c3f81a6d2e47.
        "guard_abandoned_checkouts",
        "guard_ai_part_answers",
        "guard_ai_part_modes",
        "guard_approval_notices",
        "guard_exception_shadow_answers",
        "guard_guard_queries",
        "guard_late_payments",
        "guard_noticed_stop_reviews",
        "guard_payment_promises",
        # Since e6a4c1d95b70.
        "guard_payment_refund_notices",
        "guard_purchase_status_reports",
        # Since a7d3e95b14c6.
        "guard_resume_session_hints",
        # Since d9e2a47b60c3.
        "guard_message_decisions",
        "guard_message_review_requests",
    }
    # Nothing is guessed afterwards for recoveries from before.
    for table in ("resume_sessions", "recovery_credits", "merchant_deliveries"):
        assert await copy.read(f"SELECT id, 1 FROM {table}") == {}  # noqa: S608

    copy.alembic("downgrade", before)
    assert (await rows(), await guards()) == (old, {})
    copy.alembic("upgrade", "head")
    assert await rows() == old

    # The older version has no word for this sale. Going back would lose where the money came from.
    resumed = await copy.add("purchases", paid_source="resumed_order", **purchase)
    copy.alembic("downgrade", before, refused_with="purchases paid on a resumed order")
    sources = await copy.read("SELECT id, paid_source FROM purchases")
    assert sources[resumed] == "resumed_order"
    assert len(await guards()) == 24


@pytest.mark.asyncio
async def test_going_back_never_locks_out_an_allowed_action_on_an_original_order(
    copy: Copy,
) -> None:
    locked = "5b2e7c9a4d13"
    copy.alembic("upgrade", locked)
    event = await copy.add("webhook_events", processing_status="received")
    money = {"currency": "INR", "amount_minor": 500}
    attempt = await copy.add("payment_attempts", state_webhook_event_id=event, **money)
    case = await copy.add("recovery_cases", payment_attempt_id=attempt, **money)
    run = await copy.add(
        "recovery_agent_runs",
        recovery_case_id=case,
        status="succeeded",
        planner_provider="deterministic",
        completed_at=NOW,
    )
    action = {
        "recovery_case_id": case,
        "agent_run_id": run,
        "action_type": "resume_original_order",
        **money,
    }
    refused = await copy.add(
        "recovery_actions",
        status="blocked",
        policy_outcome="block",
        policy_guardrails=["not_built_yet"],
        **action,
    )
    copy.alembic("upgrade", "head")
    copy.alembic("downgrade", locked)
    copy.alembic("upgrade", "head")

    allowed = await copy.add(
        "recovery_actions",
        status="allowed",
        policy_outcome="allow",
        **action | {"sequence_number": 2},
    )
    copy.alembic("downgrade", locked, refused_with="allowed actions on an original order")
    assert set(await copy.read("SELECT id, status FROM recovery_actions")) == {refused, allowed}


@pytest.mark.asyncio
async def test_shadow_tables_change_no_old_row_and_never_lose_a_new_one(copy: Copy) -> None:
    before = "8e41d0b7c2f6"
    copy.alembic("upgrade", before)
    event = await copy.add("webhook_events", processing_status="received")
    money = {"currency": "INR", "amount_minor": 500}
    purchase = await copy.add("purchases", status="unpaid", reference_type="order", **money)
    attempt = await copy.add(
        "payment_attempts", state_webhook_event_id=event, purchase_id=purchase, **money
    )
    case = await copy.add("recovery_cases", payment_attempt_id=attempt, **money)
    run = await copy.add(
        "recovery_agent_runs",
        recovery_case_id=case,
        status="succeeded",
        planner_provider="deterministic",
        completed_at=NOW,
    )
    await copy.add(
        "recovery_actions",
        recovery_case_id=case,
        agent_run_id=run,
        action_type="create_payment_link",
        status="allowed",
        policy_outcome="allow",
        **money,
    )
    rows = "SELECT id, to_jsonb(t) - 'outcome_checked_at' FROM recovery_actions AS t"
    old = await copy.read(rows)
    copy.alembic("upgrade", "head")
    assert await copy.read(rows) == old
    # No earlier purchase is put into a group afterwards.
    assert await copy.read("SELECT id, arm FROM experiment_assignments") == {}
    copy.alembic("downgrade", before)
    copy.alembic("upgrade", "head")
    assert await copy.read(rows) == old

    drawn = await copy.add(
        "experiment_assignments",
        purchase_id=purchase,
        arm="control",
        control_ppm=100_000,
        draw=1,
        price_minor=500,
        currency="INR",
    )
    copy.alembic("downgrade", before, refused_with="experiment_assignments")
    assert await copy.read("SELECT id, arm FROM experiment_assignments") == {drawn: "control"}


@pytest.mark.asyncio
@pytest.mark.parametrize("new", ["decision_looks", "missing_payment_checks", "strategy_choices"])
async def test_a_look_before_a_plan_is_never_lost(copy: Copy, new: str) -> None:
    before = "9c4e17d2b6a0"
    copy.alembic("upgrade", before)
    downtime = await copy.add(
        "provider_downtimes",
        account_id="acc",
        origin="provider_test_mode",
        downtime_id="down_1",
        method="upi",
        status="started",
        severity="high",
        severities=["high"],
        instrument={},
        scheduled=False,
    )
    group = {"purchase_id": uuid4(), "account_id": "acc", "arm": "contacted"}
    await copy.add(
        "experiment_assignments",
        control_ppm=0,
        draw=1,
        price_minor=500,
        currency="INR",
        **group,
    )
    copy.alembic("upgrade", "head")
    copy.alembic("downgrade", before)
    copy.alembic("upgrade", "head")
    assert set(await copy.read("SELECT id, changed_at FROM provider_downtimes")) == {downtime}

    count = f"SELECT 1, count(*) FROM {new}"  # noqa: S608
    if new == "decision_looks":
        await copy.add(
            new,
            recovery_case_id=uuid4(),
            diagnosis="failed",
            cause="unclear",
            cause_is_certain=False,
            outage="late",
            outage_pauses=False,
            strategy="off",
            took_ms=1,
        )
    elif new == "missing_payment_checks":
        async with copy.engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO missing_payment_checks (provider, provider_payment_id, "
                    "purchase_id, noted_at, next_try_at) "
                    "VALUES ('razorpay', 'pay_1', gen_random_uuid(), now(), now())"
                )
            )
    else:
        await copy.add(
            new,
            agent_run_id=uuid4(),
            recovery_decision_id=None,
            state="fixed",
            why_fixed="set_by_shop",
            cause="unclear",
            amount_minor=500,
            basis="0" * 64,
            beliefs={},
            settings_used={},
            **group,
        )
    copy.alembic("downgrade", before, refused_with=new)
    assert await copy.read(count) == {1: 1}


WORDS = {
    "purchase_status_reports": (
        "(account_id, purchase_number, event_id, sequence, status, occurred_at, received_at, "
        "contradicts) VALUES ('acc', 'n1', gen_random_uuid(), 1, 'cancelled', now(), now(), false)"
    ),
    "ai_part_modes": (
        "(account_id, part, mode, reader_version, changed_at, changed_by, reason, version) "
        "VALUES ('acc', 'message_reader', 'off', 'r', now(), 'asha', 'why', 1)"
    ),
    "ai_part_answers": (
        "(call_id, account_id, part, mode, mode_version, fate, answered_at) "
        "VALUES ('c1', 'acc', 'message_reader', 'recorded', 0, 'refused', now())"
    ),
    "abandoned_checkouts": (
        "(account_id, purchase_number, order_id, amount_minor, currency, order_registered_at, "
        "waited_seconds, noticed_at) VALUES ('acc', 'n1', 'order_1', 500, 'INR', now(), 3600, "
        "now())"
    ),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("new", list(WORDS))
async def test_what_a_shop_or_a_person_said_is_never_lost(copy: Copy, new: str) -> None:
    before = "b7d20c5e9a31"
    copy.alembic("upgrade", before)
    # A message, a counter and a closed address from before.
    purchase = await copy.add(
        "purchases", status="unpaid", reference_type="order", currency="INR", amount_minor=500
    )
    old = await copy.add(
        "customer_messages",
        purchase_id=purchase,
        channel="sms",
        text="I will pay on Friday",
        text_sha256="a" * 64,
        text_expires_at=NOW + timedelta(days=30),
    )
    event = await copy.add("webhook_events", processing_status="received")
    money = {"currency": "INR", "amount_minor": 500}
    attempt = await copy.add(
        "payment_attempts", state_webhook_event_id=event, purchase_id=purchase, **money
    )
    case = await copy.add(
        "recovery_cases", payment_attempt_id=attempt, purchase_id=purchase, **money
    )
    run = await copy.add(
        "recovery_agent_runs",
        recovery_case_id=case,
        status="succeeded",
        planner_provider="deterministic",
        completed_at=NOW,
    )
    action = await copy.add(
        "recovery_actions",
        recovery_case_id=case,
        agent_run_id=run,
        action_type="resume_original_order",
        status="allowed",
        policy_outcome="allow",
        **money,
    )
    order = {"provider": "razorpay", "account_id": "acc", "provider_order_id": "order_1"}
    await copy.add(
        "merchant_order_registrations",
        status="verified",
        purchase_id=purchase,
        verified_at=NOW,
        payments_checked_at=NOW,
        **order,
        **money,
    )
    address = await copy.add(
        "resume_sessions",
        purchase_id=purchase,
        recovery_case_id=case,
        recovery_action_id=action,
        **order,
        token_sha256="b" * 64,
        currency="INR",
        amount_minor=500,
        state="ready",
        expires_at=NOW + timedelta(hours=1),
    )
    async with copy.engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE resume_sessions SET state = 'closed', close_reason = 'dispute', "
                "ended_at = created_at + INTERVAL '1 minute'"
            )
        )
    copy.alembic("upgrade", "head")
    # Nobody looks at old messages again to find days that are long over.
    assert await copy.read("SELECT id, text FROM customer_messages") == {
        old: "I will pay on Friday"
    }
    waits = "SELECT id, 1 FROM customer_messages WHERE promise_looked_at IS NULL"
    assert await copy.read(waits) == {}
    copy.alembic("downgrade", before)
    copy.alembic("upgrade", "head")
    reasons = "SELECT id, close_reason FROM resume_sessions"
    assert await copy.read(reasons) == {address: "dispute"}

    async with copy.engine.begin() as connection:
        await connection.execute(text(f"INSERT INTO {new} {WORDS[new]}"))  # noqa: S608
    copy.alembic("downgrade", before, refused_with=new)
    assert await copy.read(f"SELECT 1, count(*) FROM {new}") == {1: 1}  # noqa: S608
    assert await copy.read(reasons) == {address: "dispute"}


@pytest.mark.asyncio
async def test_what_a_shop_said_about_its_letter_is_never_lost(copy: Copy) -> None:
    before = "e6a4c1d95b70"
    copy.alembic("upgrade", before)
    # A purchase with an address, and a message that the shop had confirmed before.
    money = {"currency": "INR", "amount_minor": 500}
    order = {"provider": "razorpay", "account_id": "acc", "provider_order_id": "order_1"}
    purchase = await copy.add("purchases", status="unpaid", reference_type="order", **money)
    event = await copy.add("webhook_events", processing_status="received")
    attempt = await copy.add(
        "payment_attempts", state_webhook_event_id=event, purchase_id=purchase, **money
    )
    case = await copy.add(
        "recovery_cases", payment_attempt_id=attempt, purchase_id=purchase, **money
    )
    run = await copy.add(
        "recovery_agent_runs",
        recovery_case_id=case,
        status="succeeded",
        planner_provider="deterministic",
        completed_at=NOW,
    )
    action = await copy.add(
        "recovery_actions",
        recovery_case_id=case,
        agent_run_id=run,
        action_type="resume_original_order",
        status="allowed",
        policy_outcome="allow",
        **money,
    )
    await copy.add(
        "merchant_order_registrations",
        status="verified",
        purchase_id=purchase,
        verified_at=NOW,
        payments_checked_at=NOW,
        **order,
        **money,
    )
    address = await copy.add(
        "resume_sessions",
        purchase_id=purchase,
        recovery_case_id=case,
        recovery_action_id=action,
        **order,
        token_sha256="b" * 64,
        **money,
        state="ready",
        expires_at=NOW + timedelta(hours=1),
    )
    told = uuid4()
    kind = "recovery.intent"
    await copy.add(
        "merchant_deliveries",
        id=told,
        kind=kind,
        account_id="acc",
        purchase_id=purchase,
        resume_session_id=address,
        sequence=1,
        message={"type": kind, "event_id": str(told), "sequence": 1, "order_id": "order_1"},
        body_sha256="c" * 64,
        status="waiting",
        next_attempt_at=NOW,
    )
    async with copy.engine.begin() as connection:
        for change in (
            "status = 'sending', attempt_count = 1, last_attempt_at = now(), "
            "next_attempt_at = NULL, claim_token = gen_random_uuid(), "
            "claim_expires_at = now() + INTERVAL '1 minute'",
            "status = 'confirmed', confirmed_at = now(), claim_token = NULL, "
            "claim_expires_at = NULL",
        ):
            await connection.execute(text(f"UPDATE merchant_deliveries SET {change}"))  # noqa: S608

    # Up, down and up again: an older message says nothing about its letter, and nothing is guessed.
    kept = "SELECT id, status FROM merchant_deliveries WHERE attempt_count = 1"
    for command in (("upgrade", "head"), ("downgrade", before), ("upgrade", "head")):
        copy.alembic(*command)
        assert await copy.read(kept) == {told: "confirmed"}
    nothing = "SELECT id, coalesce(outcome, 'unknown') FROM merchant_deliveries"
    assert await copy.read(nothing) == {told: "unknown"}

    async def change(what: str) -> None:
        async with copy.engine.begin() as connection:
            await connection.execute(text(what))

    # An address that ended for a new reason cannot go back to the older form.
    await change(
        "UPDATE resume_sessions SET state = 'closed', close_reason = 'not_written', "
        "ended_at = created_at + INTERVAL '1 minute'"
    )
    copy.alembic("downgrade", before, refused_with="resume_sessions WHERE close_reason")
    # Neither can the word of the shop. It is still there, and it is not rewritten.
    await change(
        "UPDATE merchant_deliveries SET outcome = 'not_written', outcome_reason = 'paid', "
        "outcome_at = now(), returned_contact_at = now()"
    )
    copy.alembic("downgrade", before, refused_with="merchant_deliveries WHERE outcome")
    assert await copy.read("SELECT id, outcome FROM merchant_deliveries") == {told: "not_written"}
    for wrong in ("outcome = 'written', outcome_reason = NULL", "outcome_reason = 'too_old'"):
        with pytest.raises(IntegrityError):
            await change(f"UPDATE merchant_deliveries SET {wrong}")  # noqa: S608
    # A contradiction takes the contact back, and it never returns.
    await change(
        "UPDATE merchant_deliveries SET outcome_conflict_at = now(), returned_contact_at = NULL"
    )
    with pytest.raises(IntegrityError):
        await change("UPDATE merchant_deliveries SET returned_contact_at = now()")


@pytest.mark.asyncio
async def test_a_new_database_goes_up_down_and_up(copy: Copy) -> None:
    copy.alembic("upgrade", "head")
    copy.alembic("check")
    copy.alembic("downgrade", "7bdc34f4c31c")
    copy.alembic("upgrade", "head")
    copy.alembic("check")


@pytest.mark.asyncio
async def test_refunds_from_before_keep_their_amount_and_new_ones_are_never_lost(
    copy: Copy,
) -> None:
    before = "c3f81a6d2e47"
    copy.alembic("upgrade", before)
    event = await copy.add("webhook_events", processing_status="processed")
    money = {"currency": "INR", "amount_minor": 500}
    paid = {
        "account_id": "acc",
        "current_state": "refunded",
        "state_webhook_event_id": event,
        "recovery_eligible": False,
    }
    old = await copy.add(
        "payment_attempts",
        provider_payment_id="pay_old",
        amount_refunded_minor=500,
        **paid,
        **money,
    )
    copy.alembic("upgrade", "head")
    amounts = "SELECT id, amount_refunded_minor FROM payment_attempts"
    unknown = "SELECT id, 1 FROM payment_attempts WHERE refund_said_minor IS NOT NULL"
    assert await copy.read(amounts) == {old: 500}
    assert await copy.read(unknown) == {}, "old payments are not worked out again"
    copy.alembic("downgrade", before)
    copy.alembic("upgrade", "head")
    assert await copy.read(amounts) == {old: 500}

    # From here on something stands there that the older form cannot keep.
    unclear = "UPDATE payment_attempts SET amount_refunded_minor = {}, refund_unclear_minor = {}, "
    for values, reason in ((("0", "500"), "'total_too_low'"), (("500", "0"), "NULL")):
        async with copy.engine.begin() as connection:
            await connection.execute(
                text(unclear.format(*values) + f"refund_unclear_reason = {reason}")
            )
        if reason != "NULL":
            copy.alembic("downgrade", before, refused_with="payments with a refund that is unclear")
    refund = {
        "payment_attempt_id": old,
        "webhook_event_id": event,
        "kind": "failed",
        "currency": "INR",
        "amount_minor": 500,
    }
    notice = await copy.add("payment_refund_notices", **refund)
    copy.alembic("downgrade", before, refused_with="refunds that Razorpay told us about")
    assert await copy.read("SELECT id, kind FROM payment_refund_notices") == {notice: "failed"}
    for change in (
        "UPDATE payment_refund_notices SET kind = 'created'",
        "DELETE FROM payment_refund_notices",
    ):
        with pytest.raises(IntegrityError, match="payment_refund_notices"):
            async with copy.engine.begin() as connection:
                await connection.execute(text(change))


async def _add_readings(copy: Copy) -> None:
    """One message, read by the rules and by a model that could add care."""
    purchase = await copy.add(
        "purchases", status="unpaid", reference_type="order", currency="INR", amount_minor=500
    )
    message = await copy.add(
        "customer_messages",
        purchase_id=purchase,
        channel="sms",
        text_expires_at=NOW + timedelta(days=30),
    )
    for reader in ("rules", "single_call"):
        await copy.add(
            "customer_message_readings",
            message_id=message,
            reader=reader,
            outcome="read",
            shadow=False,
            languages=[],
        )


@pytest.mark.asyncio
async def test_a_part_that_assists_goes_back_to_shadow_and_its_history_stays(copy: Copy) -> None:
    before = "f7c2b9e4a815"
    add_mode = (
        "INSERT INTO ai_part_modes (account_id, part, mode, reader_version, changed_at, "
        "changed_by, reason, version) VALUES ('{}', '{}', '{}', 'v2', now(), 'asha', 'a test', 1)"
    )
    add_answer = (
        "INSERT INTO ai_part_answers "
        "(call_id, account_id, part, mode, mode_version, fate, answered_at) "
        "VALUES ('{}', 'acc', 'message_reader', '{}', 1, 'used', now())"
    )

    async def change(what: str) -> None:
        async with copy.engine.begin() as connection:
            await connection.execute(text(what))

    copy.alembic("upgrade", before)
    await change(add_mode.format("old", "message_reader", "shadow"))
    with pytest.raises(IntegrityError, match="ck_ai_part_modes_not_live"):
        await change(add_mode.format("acc", "message_reader", "assist"))
    copy.alembic("upgrade", "head")
    await change(add_mode.format("acc", "message_reader", "assist"))
    await change(add_answer.format("one", "assist"))
    await _add_readings(copy)
    for part, mode in (("promise_reader", "assist"), ("message_reader", "live")):
        with pytest.raises(IntegrityError, match="ck_ai_part_modes_not_live"):
            await change(add_mode.format("wrong", part, mode))

    modes = "SELECT account_id, mode || ' ' || version FROM ai_part_modes"
    answers = "SELECT call_id, mode FROM ai_part_answers"
    copy.alembic("downgrade", before)
    assert await copy.read(modes) == {"old": "shadow 1", "acc": "shadow 2"}
    assert await copy.read(answers) == {"one": "assist"}
    # The older code tells a model from the rules by this word alone.
    by_reader = "SELECT reader, shadow FROM customer_message_readings"
    assert await copy.read(by_reader) == {"rules": False, "single_call": True}
    with pytest.raises(IntegrityError, match="ck_ai_part_answers_values"):
        await change(add_answer.format("two", "assist"))
    copy.alembic("upgrade", "head")
    copy.alembic("check")
    # Nobody is moved up again by an upgrade.
    assert await copy.read(modes) == {"old": "shadow 1", "acc": "shadow 2"}
    assert await copy.read(answers) == {"one": "assist"}


@pytest.mark.asyncio
async def test_no_change_of_the_version_ends_a_wait_for_a_model(copy: Copy) -> None:
    before = "a4d7e1c95b38"
    copy.alembic("upgrade", before)
    async with copy.engine.begin() as connection:
        for account, mode, notice in (
            ("assists", "assist", None),
            ("sent_back", "shadow", "too_many_answers_refused"),
            ("compares", "shadow", None),
        ):
            await connection.execute(
                text(
                    "INSERT INTO ai_part_modes (account_id, part, mode, reader_version, "
                    "changed_at, changed_by, reason, version, open_notice) VALUES "
                    "(:account, 'message_reader', :mode, 'v2', now(), 'asha', 'a test', 1, :notice)"
                ),
                {"account": account, "mode": mode, "notice": notice},
            )

    async def job(account: str, state: str = "queued", **message: Any) -> UUID:
        purchase = await copy.add(
            "purchases", status="unpaid", reference_type="order", currency="INR", amount_minor=500
        )
        written = await copy.add(
            "customer_messages",
            purchase_id=purchase,
            account_id=account,
            channel="sms",
            text_expires_at=NOW + timedelta(days=30),
            **message,
        )
        over = {"reason": "a test", "finished_at": NOW} if state == "fell_back" else {}
        return await copy.add("customer_message_ai_jobs", message_id=written, state=state, **over)

    waits = {await job("assists"), await job("sent_back")}
    paid = {"review_reasons": ["says_paid"], "pause_state": "waiting"}
    waits.add(await job("assists", **paid))
    free = {await job("compares"), await job("assists", "fell_back"), await job("nobody_chose")}
    copy.alembic("upgrade", "head")
    held = await copy.read("SELECT id, holds_contact FROM customer_message_ai_jobs")
    assert held == dict.fromkeys(waits, True) | dict.fromkeys(free, False)

    # The older code would forget the wait together with "assist".
    copy.alembic("downgrade", before)
    reasons = {
        (account, tuple(why), state, due is not None)
        for account, why, state, due in (
            await _rows(
                copy,
                "SELECT account_id, review_reasons, pause_state, pause_due_at "
                "FROM customer_messages",
            )
        )
    }
    assert reasons == {
        ("assists", ("not_understood",), "waiting", True),
        ("sent_back", ("not_understood",), "waiting", True),
        # It had no clock: a claim of a payment waits for a person anyway.
        ("assists", ("says_paid", "not_understood"), "waiting", False),
        ("assists", (), "none", False),
        ("compares", (), "none", False),
        ("nobody_chose", (), "none", False),
    }
    copy.alembic("upgrade", "head")
    copy.alembic("check")


@pytest.mark.asyncio
async def test_an_answer_that_cannot_be_stored_gets_a_name(copy: Copy) -> None:
    before = "c3f8a2d61e07"
    copy.alembic("upgrade", before)

    async def checks(reason: str | None) -> UUID:
        event = await copy.add("webhook_events", provider="razorpay", payload_sha256="a" * 64)
        payment = await copy.add(
            "payment_attempts",
            provider="razorpay",
            currency="INR",
            current_state="failed",
            state_webhook_event_id=event,
        )
        async with copy.engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO payment_truth_reconciliation_state "
                    "(payment_attempt_id, payment_state_version, blocked_reason) "
                    "VALUES (:payment, 1, :reason)"
                ),
                {"payment": payment, "reason": reason},
            )
        return payment

    old = {
        await checks(reason): reason
        for reason in (None, "retry_budget_exhausted", "checks_complete")
    }
    with pytest.raises(IntegrityError):
        await checks("answer_not_stored")

    copy.alembic("upgrade", "head")
    new = await checks("answer_not_stored")
    with pytest.raises(IntegrityError):
        await checks("something_else")
    reasons = "SELECT payment_attempt_id, blocked_reason FROM payment_truth_reconciliation_state"
    assert await copy.read(reasons) == old | {new: "answer_not_stored"}

    # The older code knows only that the tries are used up.
    copy.alembic("downgrade", before)
    assert await copy.read(reasons) == old | {new: "retry_budget_exhausted"}
    copy.alembic("upgrade", "head")
    assert await copy.read(reasons) == old | {new: "retry_budget_exhausted"}
    copy.alembic("check")


async def _rows(copy: Copy, query: str) -> list[tuple[Any, ...]]:
    async with copy.engine.connect() as connection:
        return [tuple(row) for row in await connection.execute(text(query))]


@pytest.mark.asyncio
async def test_old_addresses_have_no_hint_and_what_is_new_stops_the_way_back(copy: Copy) -> None:
    before = "b6e1d84f27a9"
    copy.alembic("upgrade", before)
    money = {"currency": "INR", "amount_minor": 500}

    async def address(number: str, **more: object) -> UUID:
        """A failed payment of a reported order, with the address that was made for it."""
        order = {"provider": "razorpay", "account_id": "acc_1", "provider_order_id": number}
        purchase = await copy.add(
            "purchases",
            status="unpaid",
            reference_type="order",
            provider="razorpay",
            account_id="acc_1",
            **money,
        )
        event = await copy.add("webhook_events", processing_status="received")
        attempt = await copy.add(
            "payment_attempts", state_webhook_event_id=event, purchase_id=purchase, **money
        )
        case = await copy.add(
            "recovery_cases", payment_attempt_id=attempt, purchase_id=purchase, **money
        )
        run = await copy.add(
            "recovery_agent_runs",
            recovery_case_id=case,
            status="succeeded",
            planner_provider="deterministic",
            completed_at=NOW,
        )
        action = await copy.add(
            "recovery_actions",
            recovery_case_id=case,
            agent_run_id=run,
            action_type="resume_original_order",
            status="allowed",
            policy_outcome="allow",
            **money,
        )
        await copy.add(
            "merchant_order_registrations",
            purchase_id=purchase,
            status="verified",
            verified_at=NOW,
            payments_checked_at=NOW,
            **order,
            **money,
        )
        if more:
            more["hint_diagnosis_id"] = await copy.add(
                "failure_diagnoses",
                purchase_id=purchase,
                number=1,
                facts_sha256="a" * 64,
                answer="known_cause",
                causes=["limit_reached"],
                cited_facts=[{}],
                records={},
                simulated=True,
            )
        return await copy.add(
            "resume_sessions",
            token_sha256=number * 64,
            purchase_id=purchase,
            recovery_case_id=case,
            recovery_action_id=action,
            created_at=NOW,
            expires_at=NOW + timedelta(hours=1),
            **order,
            **money,
            **more,
        )

    async def mode() -> None:
        async with copy.engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO ai_part_modes (account_id, part, mode, reader_version, "
                    "changed_at, changed_by, reason, version) VALUES ('acc_1', "
                    "'recovery_strategist', 'shadow', 'v', now(), 'asha', 'to look', 1)"
                )
            )

    guard = "SELECT proname, prosrc FROM pg_proc WHERE proname = 'guard_resume_sessions'"
    old_rule = await copy.read(guard)
    old = await address("1")
    rows = "SELECT id, to_jsonb(t) - 'hint' - 'hint_diagnosis_id' FROM resume_sessions AS t"
    stored = await copy.read(rows)
    with pytest.raises(IntegrityError):
        await mode()

    copy.alembic("upgrade", "head")
    assert await copy.read(rows) == stored
    assert await copy.read("SELECT id, hint FROM resume_sessions") == {old: None}
    copy.alembic("downgrade", before)
    assert (await copy.read(rows), await copy.read(guard)) == (stored, old_rule)
    copy.alembic("upgrade", "head")
    copy.alembic("check")

    # From here on there is something that the older version has no place for.
    await mode()
    copy.alembic("downgrade", before, refused_with="a mode of the strategist")
    hinted = await address("2", hint="other_method")
    copy.alembic("downgrade", before, refused_with="addresses with a hint")
    hints = "SELECT id, hint FROM resume_sessions"
    assert await copy.read(hints) == {old: None, hinted: "other_method"}

    # The sentences of a page stand in a table of their own. One of them stops the way back too.
    async with copy.engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE resume_sessions SET state = 'opened', opened_at = created_at WHERE id = :id"
            ),
            {"id": hinted},
        )
    diagnosis = (await _rows(copy, "SELECT id FROM failure_diagnoses"))[0][0]
    given = {"resume_session_id": hinted, "diagnosis_id": diagnosis, "given_at": NOW}
    copy.alembic("downgrade", "e4a91c7d52b8")
    copy.alembic("upgrade", "head")
    with pytest.raises(IntegrityError):
        # Another purchase's address, which nobody opened.
        await copy.add(
            "resume_session_hints", **given | {"resume_session_id": old}, hint="other_method"
        )
    sentence = await copy.add("resume_session_hints", hint="other_method", **given)
    copy.alembic("downgrade", "e4a91c7d52b8", refused_with="sentences that a page gave")
    assert await copy.read("SELECT id, hint FROM resume_session_hints") == {
        sentence: "other_method"
    }
    assert await copy.read(hints) == {old: None, hinted: "other_method"}


@pytest.mark.asyncio
async def test_the_counts_of_outages_come_and_go_without_touching_a_purchase(copy: Copy) -> None:
    before, rows = "a7d3e95b14c6", "SELECT id, to_jsonb(t) FROM purchases AS t"
    copy.alembic("upgrade", before)
    purchase = await copy.add("purchases", reference_type="order", currency="INR")
    stored = await copy.read(rows)
    copy.alembic("upgrade", "head")
    assert (await copy.read(rows), await copy.read("SELECT id, place FROM outage_holds")) == (
        stored,
        {},
    )
    hold: dict[str, Any] = {
        "purchase_id": purchase,
        "outage_id": uuid4(),
        "refusals": 1,
        "first_at": NOW,
        "last_at": NOW,
    }
    hold |= {"only_outage_refusals": 0, "rule": "outage", "place": "page"}
    hold |= {"source": "provider_events", "severity": "high", "match": "same_method"}
    hold |= {"other_reasons": "[]", "other_ways": "{}"}
    hold |= {"first_class": "other_reason", "last_class": "other_reason"}
    with pytest.raises(IntegrityError):
        await copy.add("outage_holds", **hold | {"only_outage_refusals": 2})
    await copy.add("outage_holds", **hold)
    # They are counts that decide nothing, so they stop no way back.
    copy.alembic("downgrade", before)
    assert await copy.read(rows) == stored
    copy.alembic("upgrade", "head")
    copy.alembic("check")


@pytest.mark.asyncio
async def test_what_messages_mean_comes_and_goes_only_while_nobody_wrote_it(copy: Copy) -> None:
    before = "c5b8f20d61ae"
    copy.alembic("upgrade", before)
    purchase = await copy.add("purchases", reference_type="order", currency="INR")
    message = await copy.add(
        "customer_messages",
        purchase_id=purchase,
        account_id="acc_test",
        removed_details="{}",
        sent_at=NOW,
        received_at=NOW,
        text_expires_at=NOW + timedelta(days=1),
    )
    reading = {"message_id": message, "reader": "rules", "reader_version": "v1"}
    await copy.add(
        "customer_message_readings", **reading, outcome="read", languages=[], claims="[]"
    )
    rows = "SELECT id, to_jsonb(t) FROM customer_message_readings AS t"
    stored = await copy.read(rows)
    for step in (("upgrade", "head"), ("downgrade", before), ("upgrade", "head"), ("check",)):
        copy.alembic(*step)
        assert await copy.read(rows) == stored

    link = reading | {"links_version": "v1", "claim_number": 0, "fits": "none"}
    link |= {"why": "about_no_payment", "doubts": [], "payment_ids": [], "step": "go_on"}
    with pytest.raises(IntegrityError):
        await copy.add("message_payment_links", **link | {"reader": "nobody"})
    await copy.add("message_payment_links", **link)
    copy.alembic("downgrade", before, refused_with="message_payment_links")
    assert len(await copy.read("SELECT id, step FROM message_payment_links")) == 1
