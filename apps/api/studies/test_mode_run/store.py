"""Where the redacted copies of a run are kept: a folder that Git ignores.

`evidence.jsonl` holds redacted copies only and can be handed over. `names.jsonl` holds the full
names of Razorpay's objects, because a later question needs them. It stays on this computer.
"""

import json
import os
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core.config import Settings
from studies.test_mode_run.redaction import short

FOLDER = ".runtime/test-mode-run"
TEST_MODE, SIMULATED = "RAZORPAY TEST MODE", "SIMULATED"
LETTERS = {"pay_": "P", "order_": "O", "plink_": "L", "rfnd_": "R"}
_NAME = re.compile(r"(pay_|order_|plink_|rfnd_)[A-Za-z0-9]{8,40}")


def kind_of(settings: Settings) -> str:
    """The keys of the simulation have "Simulated" in them, so its evidence cannot look real."""
    key = settings.razorpay_key_id
    simulated = "SIMULATED_HOSTS" in os.environ or (
        key is not None and key.get_secret_value().startswith("rzp_test_Simulated")
    )
    return SIMULATED if simulated else TEST_MODE


class Store:
    def __init__(self, folder: Path, kind: str) -> None:
        self.folder, self.kind = folder, kind
        self.evidence, self.names = folder / "evidence.jsonl", folder / "names.jsonl"

    @contextmanager
    def _alone(self) -> Iterator[None]:
        """Two windows write here: the door, and the questions to Razorpay."""
        self.folder.mkdir(parents=True, exist_ok=True)
        lock, until = self.folder / "lock", time.monotonic() + 5
        while True:
            try:
                os.close(os.open(lock, os.O_CREAT | os.O_EXCL))
                break
            except (FileExistsError, PermissionError):
                if time.monotonic() > until:
                    # Whoever held it has died. Nobody writes for five seconds.
                    lock.unlink(missing_ok=True)
                time.sleep(0.02)
        try:
            yield
        finally:
            lock.unlink(missing_ok=True)

    @staticmethod
    def _lines(path: Path) -> list[dict[str, Any]]:
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line]

    @staticmethod
    def _append(path: Path, line: dict[str, Any]) -> None:
        with path.open("a", encoding="utf-8", newline="\n") as file:
            file.write(json.dumps(line, ensure_ascii=False, sort_keys=True) + "\n")

    def add(self, what: str, **facts: Any) -> dict[str, Any]:
        line = {
            "at": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "kind": self.kind,
            "what": what,
            **facts,
        }
        with self._alone():
            self._append(self.evidence, line)
        return line

    def lines(self) -> list[dict[str, Any]]:
        return self._lines(self.evidence)

    def known(self) -> dict[str, str]:
        return {line["label"]: line["name"] for line in self._lines(self.names)}

    def label(self, name: Any) -> str | None:
        """P1, O1, L1, R1 in the order in which this tool first saw them."""
        found = _NAME.fullmatch(name) if isinstance(name, str) else None
        if found is None:
            return None
        letter = LETTERS[found[1]]
        with self._alone():
            known = self.known()
            for label, each in known.items():
                if each == name:
                    return label
            label = f"{letter}{1 + sum(each.startswith(letter) for each in known)}"
            self._append(self.names, {"label": label, "name": name, "short": short(name)})
        return label
