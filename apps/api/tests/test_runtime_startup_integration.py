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
from dataclasses import dataclass, field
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


@dataclass
class Processes:
    """The processes of the product, as the start script starts them."""

    environment: dict[str, str]
    logs: Path
    # Put before each module, for a start in which nobody outside can be reached.
    starter: tuple[str, ...] = ()
    ports: dict[str, int] = field(default_factory=dict)
    started: dict[str, subprocess.Popen[bytes]] = field(default_factory=dict)

    def start(self, name: str) -> None:
        (item,) = [item for item in manifest() if item["name"] == name]
        arguments = list(item["arguments"])  # type: ignore[call-overload]
        assert arguments.pop(0) == "run"
        if arguments[0] == "python":
            assert arguments[:2] == ["python", "-m"]
            arguments = arguments[2:]
        else:
            self.ports.setdefault(name, free_port())
            arguments = [*arguments[:-1], str(self.ports[name])]
        self.run(name, "-m", *self.starter, *arguments)

    def run(self, name: str, *arguments: str) -> None:
        with (self.logs / name).open("ab") as log:
            self.started[name] = subprocess.Popen(  # noqa: S603
                [sys.executable, *arguments],
                cwd=Path(__file__).resolve().parents[1],
                env=self.environment,
                stdout=log,
                stderr=log,
            )

    def kill(self, name: str) -> None:
        """As when the power goes. The process can finish nothing."""
        self.started[name].kill()
        self.started.pop(name).wait(timeout=10)

    def check(self) -> None:
        for name, process in self.started.items():
            assert process.poll() is None, (name, (self.logs / name).read_text()[-2_000:])


@contextmanager
def running(
    environment: dict[str, str],
    logs: Path,
    starter: tuple[str, ...] = (),
    *,
    together: bool = False,
) -> Iterator[Processes]:
    processes = Processes(environment, logs, starter)
    try:
        for item in manifest():
            if item["executable"] == "uv" and not (together and item["kind"] == "worker"):
                processes.start(str(item["name"]))
        if together:
            processes.run("workers", "-m", *starter, "app.workers.all_workers")
        yield processes
        processes.check()
    finally:
        for process in processes.started.values():
            process.send_signal(signal.SIGTERM)
        for process in processes.started.values():
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()


@pytest.mark.parametrize("together", [False, True], ids=["separate", "one_process"])
def test_every_process_starts_and_reports_health(
    copy: Copy, tmp_path: Path, together: bool
) -> None:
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
            running(environment, tmp_path, together=together) as processes,
            httpx2.Client(
                base_url=f"http://127.0.0.1:{processes.ports['api']}", trust_env=False
            ) as api,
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
            webhook = None
            while webhook is None and time.monotonic() < deadline:
                # It starts beside the others and is no worker, so nothing above waits for it.
                try:
                    webhook = httpx2.post(
                        f"http://127.0.0.1:{processes.ports['webhook']}/webhooks/razorpay",
                        content=b"{}",
                        trust_env=False,
                    )
                except httpx2.TransportError:
                    time.sleep(0.5)
            assert webhook is not None, (tmp_path / "webhook").read_text()[-300:]
            # An unsigned message is refused, so the entry is there and closed.
            assert 400 <= webhook.status_code < 500
    finally:
        redis.flushdb()
        redis.close()
