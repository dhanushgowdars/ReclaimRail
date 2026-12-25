"""Starts everything that the start script starts, on an empty database, without real credentials.

The commands come from ``ops/local-processes.json``. Only the ports differ, so that a running
installation is not disturbed. The web app has its own browser tests.
"""

import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx2
import pytest
from redis import Redis
from sqlalchemy.engine import make_url

from app.core.config import get_settings
from app.services.worker_supervision_service import WorkerName
from tests.test_migration_upgrade_integration import Copy, copy
from tests.test_runtime_configuration import manifest

__all__ = ["copy"]

HOW_LONG = 60


def free_port() -> int:
    with socket.socket() as found:
        found.bind(("127.0.0.1", 0))
        return int(found.getsockname()[1])


@contextmanager
def running(environment: dict[str, str], logs: Path) -> Iterator[dict[str, int]]:
    ports: dict[str, int] = {}
    started: list[tuple[str, subprocess.Popen[bytes]]] = []
    try:
        for item in manifest():
            name, arguments = str(item["name"]), list(item["arguments"])  # type: ignore[call-overload]
            if item["executable"] != "uv":
                continue
            assert arguments.pop(0) == "run"
            if arguments[0] == "python":
                arguments.pop(0)
            else:
                ports[name] = free_port()
                arguments = ["-m", *arguments[:-1], str(ports[name])]
            with (logs / name).open("wb") as log:
                process = subprocess.Popen(  # noqa: S603
                    [sys.executable, *arguments],
                    cwd=Path(__file__).resolve().parents[1],
                    env=environment,
                    stdout=log,
                    stderr=log,
                )
            started.append((name, process))
        yield ports
        for name, process in started:
            assert process.poll() is None, (name, (logs / name).read_text()[-2_000:])
    finally:
        for _, process in started:
            process.send_signal(signal.SIGTERM)
        for _, process in started:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()


def test_every_process_starts_and_reports_health(copy: Copy, tmp_path: Path) -> None:
    configured = get_settings().redis_url
    if configured is None:
        pytest.skip("Redis URL is not configured")
    # A Redis database of its own, so that no worker of another run answers for these.
    redis_url = make_url(configured.get_secret_value())
    redis_url = redis_url.set(database=str(int(redis_url.database or 0) + 8))
    address = redis_url.render_as_string(hide_password=False)
    copy.alembic("upgrade", "head")
    environment = os.environ | {
        "RECLAIMRAIL_APP_ENV": "test",
        "RECLAIMRAIL_DATABASE_URL": copy.url,
        "RECLAIMRAIL_REDIS_URL": address,
        "RECLAIMRAIL_REVIEWER_ACCESS_TOKEN": "reviewer-secret",
        # Not credentials. The database is empty, so nobody has a reason to ask Razorpay, and
        # a request to anybody outside would end at a closed port.
        "RECLAIMRAIL_RAZORPAY_KEY_ID": "rzp_test_not_a_key",
        "RECLAIMRAIL_RAZORPAY_KEY_SECRET": "not-a-secret",
        "RECLAIMRAIL_RAZORPAY_WEBHOOK_SECRET": "not-a-secret",
        "RECLAIMRAIL_GROQ_API_KEY": "",
        "RECLAIMRAIL_GEMINI_API_KEY": "",
        "HTTP_PROXY": "http://127.0.0.1:9",
        "HTTPS_PROXY": "http://127.0.0.1:9",
        "NO_PROXY": "127.0.0.1,localhost",
    }
    redis = Redis.from_url(address)
    redis.flushdb()
    headers = {"X-ReclaimRail-Reviewer-Token": "reviewer-secret"}
    try:
        with (
            running(environment, tmp_path) as ports,
            httpx2.Client(base_url=f"http://127.0.0.1:{ports['api']}", trust_env=False) as api,
        ):
            workers: dict[str, object] = {}
            deadline = time.monotonic() + HOW_LONG
            while time.monotonic() < deadline:
                try:
                    workers = api.get("/health/workers", headers=headers).json()
                except httpx2.TransportError:
                    workers = {}
                if workers.get("healthy_count") == len(WorkerName):
                    break
                time.sleep(0.5)
            assert workers.get("healthy_count") == len(WorkerName), (
                workers,
                {path.name: path.read_text()[-300:] for path in tmp_path.iterdir()},
            )
            assert api.get("/health/live").status_code == 200
            assert api.get("/health/ready").status_code == 200
            assert api.get("/health/queues", headers=headers).status_code == 200
            assert api.get("/health/workers").status_code == 401
            assert api.get("/recovery/dashboard/outages", headers=headers).json() == []
            webhook = httpx2.post(
                f"http://127.0.0.1:{ports['webhook']}/webhooks/razorpay",
                content=b"{}",
                trust_env=False,
            )
            # An unsigned message is refused, so the entry is there and closed.
            assert 400 <= webhook.status_code < 500
    finally:
        redis.flushdb()
        redis.close()
