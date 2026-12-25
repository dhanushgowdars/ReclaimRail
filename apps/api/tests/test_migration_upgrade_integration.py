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

    def alembic(self, *command: str) -> None:
        done = subprocess.run(  # noqa: S603
            [sys.executable, "-m", "alembic", *command],
            cwd=Path(__file__).resolve().parents[1],
            env=os.environ | {"RECLAIMRAIL_DATABASE_URL": self.url},
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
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
