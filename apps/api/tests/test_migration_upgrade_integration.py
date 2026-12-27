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
                # A later migration added this column. It is empty in every old row.
                f"SELECT id, to_jsonb(t) - 'outcome_checked_at' FROM {table} AS t"  # noqa: S608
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
    assert len(await guards()) == 10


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


@pytest.mark.asyncio
async def test_a_new_database_goes_up_down_and_up(copy: Copy) -> None:
    copy.alembic("upgrade", "head")
    copy.alembic("check")
    copy.alembic("downgrade", "7bdc34f4c31c")
    copy.alembic("upgrade", "head")
    copy.alembic("check")
