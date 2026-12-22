"""Choose waiting times on the 40 build purchases, then lock everything with a hash.

The choice rule was written down before the first run (MEASUREMENT-PLAN.md).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256
from itertools import product
from pathlib import Path
from typing import Any, Final

from app.simulation.assumptions import assumptions_as_dict
from app.simulation.purchases import SPLIT_SEEDS, SPLIT_SIZES
from app.simulation.runner import RunResult, Setup, digest
from app.simulation.scoring import Comparison, compare

RULES_WAIT_MINUTES: Final = (5, 15, 30, 60, 180, 360, 720, 1440)
HOLD_HOURS: Final = (1, 3, 6, 12, 24, 48)
SETTLE_MINUTES: Final = (1, 15, 60)
# What the product does today.
PRODUCT_SETTINGS: Final = {"hold_hours": 24.0, "settle_minutes": 1.0}
CLOSE_ENOUGH: Final = 0.02

# Changing any of these files changes what is measured, so it breaks the lock.
MEASURING_FILES: Final = (
    "approaches.py",
    "assumptions.py",
    "luck.py",
    "purchases.py",
    "reclaimrail.py",
    "runner.py",
    "scoring.py",
    "tools.py",
    "tuning.py",
    "world.py",
)
SIMULATION_FOLDER: Final = Path(__file__).parent
PRODUCT_FOLDERS: Final = ("domain/payments", "domain/recovery", "services")


class SettingsChangedError(RuntimeError):
    pass


def candidates() -> tuple[Setup, ...]:
    return (
        Setup("do_nothing"),
        Setup("basic_agent"),
        *(Setup("simple_rules", {"wait_minutes": float(wait)}) for wait in RULES_WAIT_MINUTES),
        *(
            Setup("reclaimrail", {"hold_hours": float(hold), "settle_minutes": float(settle)})
            for hold, settle in product(HOLD_HOURS, SETTLE_MINUTES)
        ),
    )


@dataclass(frozen=True, slots=True)
class Candidate:
    setup: Setup
    comparison: Comparison


def compare_all(results: Sequence[RunResult]) -> tuple[Candidate, ...]:
    nothing = next(result for result in results if result.setup.approach == "do_nothing")
    return tuple(
        Candidate(result.setup, compare(result.cases, nothing.cases)) for result in results
    )


def choose_rules(results: Sequence[Candidate]) -> Candidate:
    """The wait that earns the simple shop the most. Close results go to fewer messages."""
    options = [item for item in results if item.setup.approach == "simple_rules"]
    best = max(item.comparison.better_than_nothing_minor for item in options)
    close = [item for item in options if _close(item, best)]
    return min(
        close,
        key=lambda item: (item.comparison.totals.messages, item.setup.settings["wait_minutes"]),
    )


def choose_reclaimrail(results: Sequence[Candidate]) -> Candidate:
    """The most money among waits that are at least as safe as the product is today.

    Close results go to fewer double payments, then to the longer hold.
    """
    options = [item for item in results if item.setup.approach == "reclaimrail"]
    today = next(item for item in options if item.setup.settings == PRODUCT_SETTINGS)
    limit = today.comparison.totals.double_payments_from_recovery
    safe = [
        item for item in options if item.comparison.totals.double_payments_from_recovery <= limit
    ]
    best = max(item.comparison.better_than_nothing_minor for item in safe)
    return min(
        (item for item in safe if _close(item, best)),
        key=lambda item: (
            item.comparison.totals.double_payments_from_recovery,
            -item.setup.settings["hold_hours"],
            item.setup.settings["settle_minutes"],
        ),
    )


def _close(item: Candidate, best: int) -> bool:
    return item.comparison.better_than_nothing_minor >= best - abs(best) * CLOSE_ENOUGH


def _hash_files(files: Sequence[Path]) -> str:
    content = sha256()
    for path in files:
        content.update(path.name.encode())
        content.update(path.read_bytes().replace(b"\r\n", b"\n"))
    return content.hexdigest()


def product_hash() -> str:
    """The recovery code that was measured. Shown next to every result."""
    app = SIMULATION_FOLDER.parent
    return _hash_files(sorted(p for folder in PRODUCT_FOLDERS for p in (app / folder).glob("*.py")))


def frozen_content(chosen: Mapping[str, Mapping[str, float]]) -> dict[str, Any]:
    return {
        "settings": {name: dict(values) for name, values in chosen.items()},
        # Measured next to the chosen settings, so the product as it is gets a result too.
        "also_measured": {"reclaimrail": dict(PRODUCT_SETTINGS)},
        "assumptions": assumptions_as_dict(),
        "purchase_sets": {
            split.value: {"seeds": list(seeds), "purchases_per_seed": SPLIT_SIZES[split]}
            for split, seeds in SPLIT_SEEDS.items()
        },
        "measuring_code_sha256": _hash_files(
            [SIMULATION_FOLDER / name for name in MEASURING_FILES]
        ),
        "product_code_sha256": product_hash(),
        "ai": "off",
    }


def lock(chosen: Mapping[str, Mapping[str, float]]) -> dict[str, Any]:
    content = frozen_content(chosen)
    return content | {"lock_sha256": digest(content)}


def check_lock(saved: Mapping[str, Any]) -> bool:
    """Fail when anything that affects the measurement changed after the lock.

    Returns whether the recovery code is also still the one that was measured. The
    product keeps developing, so a newer version is reported and not refused here.
    """
    current = frozen_content(saved["settings"])
    changed = {key for key, value in current.items() if digest(value) != digest(saved.get(key))}
    stored = {key: value for key, value in saved.items() if key != "lock_sha256"}
    same_product = "product_code_sha256" not in changed
    changed.discard("product_code_sha256")
    if digest(stored) != saved.get("lock_sha256"):
        changed.add("lock_sha256")
    if changed:
        raise SettingsChangedError(f"Changed after the lock: {', '.join(sorted(changed))}")
    return same_product
