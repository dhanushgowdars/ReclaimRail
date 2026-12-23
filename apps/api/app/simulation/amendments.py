"""Changes to the measuring code after the first lock, made in the open.

The first lock and its results stay as they were. A changed product needs two more things
from the simulated shop: the yes a shop writes in its order, and a run of the reminder
service. This file proves that nothing else changed, and it freezes the plan for the final
purchases before anyone has seen them.
"""

from collections.abc import Iterable, Mapping
from hashlib import sha256
from pathlib import Path
from typing import Any, Final

from app.domain.payments import DEFAULT_FAILURE_POLICY
from app.simulation.fingerprints import fingerprint
from app.simulation.runner import digest
from app.simulation.tuning import MEASURING_FILES, SIMULATION_FOLDER, frozen_content

ORIGINAL_COMMIT: Final = "93d5136ded4e735744260318b33f85a35d80292b"
# The two changed files as they were, so the first lock can still be proven.
ORIGINAL_CODE: Final = SIMULATION_FOLDER / "results" / "original-measuring-code"
CHANGED_FILES: Final = ("reclaimrail.py", "runner.py")
AMENDMENT: Final = {
    "number": 1,
    "date": "2026-12-22",
    "approved_by": "the owner, before the change",
    "original_commit": ORIGINAL_COMMIT,
    "why": (
        "The product now reads the customer's permission from the shop's order and can send "
        "one reminder. The simulated shop has to write that permission and run the reminder."
    ),
    "changed": {
        "reclaimrail.py": (
            "writes the same permission every approach reads into the simulated order, passes a "
            "made-up fingerprint key, and runs the reminder service when the setting is on"
        ),
        "runner.py": "passes the reminder setting on. It is off unless a setup asks for it",
    },
    "not_changed": sorted(set(MEASURING_FILES) - set(CHANGED_FILES)),
}

# Written down before any of the versions below had been run on new purchases.
PRIMARY: Final = {"hold_hours": 24.0, "settle_minutes": 1.0, "reminder": 1.0}
CANDIDATES: Final = {
    "longer hold": {"hold_hours": 48.0, "settle_minutes": 1.0, "reminder": 1.0},
    "no reminder": {"hold_hours": 24.0, "settle_minutes": 1.0, "reminder": 0.0},
}
SIMPLE_RULES: Final = {"wait_minutes": 180.0}
RULES: Final = (
    "The primary setup is the product default: 24 hour hold, 1 minute, reminder on. It stays "
    "the primary setup whatever the results are.",
    "Every setup runs on all three final sets with the same customers and the same luck.",
    "Every set is shown by itself, with the total. No set, purchase or failed run is left out.",
    "'Better' is claimed only when the direction is the same in all three sets. Otherwise the "
    "result is called mixed.",
    "A lower main score than simple rules or the basic agent on any set counts as a loss and "
    "is named first.",
    "Double payments caused by a recovery link, messages without permission and messages after "
    "a payment are shown for every setup, also when they are zero.",
    "The candidates are shown next to the primary setup and are never reported in its place.",
    "The final sets are run once. A defect found there is fixed and reported with both results.",
)
# New seeds for development. None of them is a final or after-AI seed.
DEVELOPMENT_SEEDS: Final = tuple(f"development-2026-12-{number}" for number in range(1, 6))
DEVELOPMENT_SIZE: Final = 120


# All ten measuring files as they were from Amendment 1 to the end of Stage 2.5c.
AMENDED_CODE: Final = SIMULATION_FOLDER / "results" / "amended-measuring-code"
SECOND_AMENDMENT: Final[dict[str, Any]] = {
    "number": 2,
    "date": "2026-12-23",
    "approved_by": "the owner, before the change",
    "why": (
        "The product treats unknown and vague failures with caution and asks Razorpay before the "
        "first message too. The simulation no longer changes product rules for the whole process."
    ),
    "changed": {
        "reclaimrail.py": (
            "gives the failure policy to its own database sessions instead of replacing it in the "
            "process, hands the order and link readers to the first message, and can add the "
            "name of the refusing side to a card failure when a declared candidate asks for it"
        )
    },
    "not_changed": sorted(set(MEASURING_FILES) - {"reclaimrail.py"}),
}


class AmendmentError(RuntimeError):
    pass


def _combined(contents: Mapping[str, bytes]) -> str:
    """The same calculation as the first lock used."""
    content = sha256()
    for name in MEASURING_FILES:
        content.update(name.encode())
        content.update(contents[name].replace(b"\r\n", b"\n"))
    return content.hexdigest()


def _read(folder: Path = SIMULATION_FOLDER) -> dict[str, bytes]:
    return {name: (folder / name).read_bytes() for name in MEASURING_FILES}


def _archived(folder: Path, names: Iterable[str]) -> dict[str, bytes]:
    return {name: (folder / f"{name}.txt").read_bytes() for name in names}


def original_measuring_hash() -> str:
    """The original two files together with today's other eight."""
    return _combined(_read() | _archived(ORIGINAL_CODE, CHANGED_FILES))


def amended_measuring_hash() -> str:
    """The code of Amendment 1: the archived file that changed since, with today's other nine.

    Today's files are used on purpose. If one of the nine changed, no old result counts.
    """
    return _combined(_read() | _archived(AMENDED_CODE, SECOND_AMENDMENT["changed"]))


def known_measuring_hashes() -> frozenset[str]:
    """Code whose saved runs can still be scored: only the player of ReclaimRail differs."""
    return frozenset({_combined(_read()), amended_measuring_hash()})


def check_original_lock(saved: Mapping[str, Any]) -> bool:
    """The first lock still holds for everything the amendment does not name.

    Returns whether the recovery code is also the one that was measured then.
    """
    current = frozen_content(saved["settings"]) | {
        "measuring_code_sha256": original_measuring_hash()
    }
    return _compare(current, saved)


def _compare(current: Mapping[str, Any], saved: Mapping[str, Any]) -> bool:
    stored = {key: value for key, value in saved.items() if key != "lock_sha256"}
    changed = {
        key
        for key in current.keys() | stored.keys()
        if digest(current.get(key)) != digest(stored.get(key))
    }
    same_product = "product_code_sha256" not in changed
    changed.discard("product_code_sha256")
    if digest(stored) != saved.get("lock_sha256"):
        changed.add("lock_sha256")
    if changed:
        raise AmendmentError(f"Changed after the lock: {', '.join(sorted(changed))}")
    return same_product


def _amended_content(original_lock_sha256: str) -> dict[str, Any]:
    content = frozen_content({"reclaimrail": PRIMARY, "simple_rules": SIMPLE_RULES})
    return content | {
        "also_measured": {name: dict(values) for name, values in CANDIDATES.items()},
        "amendment": AMENDMENT,
        "amends_lock_sha256": original_lock_sha256,
        "comparison_rules": list(RULES),
        "development_sets": {
            "seeds": list(DEVELOPMENT_SEEDS),
            "purchases_per_seed": DEVELOPMENT_SIZE,
        },
    }


def amended_lock(original_lock_sha256: str) -> dict[str, Any]:
    content = _amended_content(original_lock_sha256)
    return content | {"lock_sha256": digest(content)}


def check_amended_lock(saved: Mapping[str, Any], original_lock_sha256: str) -> bool:
    current = _amended_content(original_lock_sha256) | {
        "measuring_code_sha256": amended_measuring_hash()
    }
    return _compare(current, saved)


# ---- the renewal, proposed only ----------------------------------------------------------------

FINAL_SETS: Final = 20
FINAL_SET_SIZE: Final = 120
# The rules of Amendment 1 speak of three sets. These would replace them, if the owner agrees.
PROPOSED_RULES: Final = (
    RULES[0],
    "Every setup runs on all 20 final sets with the same customers and the same luck.",
    RULES[2],
    "The primary measure is unchanged: better than doing nothing, per set, minus each rival.",
    "'Better' or 'worse' is claimed only when the paired 95% bootstrap range over the 20 sets "
    "does not contain zero. Otherwise the result is called 'no clear difference in money'.",
    "The number of sets won, the median and the result without high amounts are shown next to it "
    "and never replace it.",
    RULES[5],
    "Messages after a payment are counted as before. The three groups are shown next to the "
    "count and never lower it.",
    RULES[6],
    "No set is added after the results are seen. " + RULES[7],
)


def proposed_lock(amended_lock_sha256: str) -> dict[str, Any]:
    """What a renewed lock would hold. Nothing saves it, and nothing can be played from it.

    The seeds are missing on purpose. They come from a public random number that does not
    exist yet, in a separate step that the owner has not approved.
    """
    content = frozen_content({"reclaimrail": PRIMARY, "simple_rules": SIMPLE_RULES}) | {
        "also_measured": {name: dict(values) for name, values in CANDIDATES.items()},
        "failure_policy": {
            "hold_hours": DEFAULT_FAILURE_POLICY.hold.total_seconds() / 3600,
            "vague_failures": DEFAULT_FAILURE_POLICY.vague.value,
        },
        "fingerprint": fingerprint(),
        "amendment": SECOND_AMENDMENT,
        "amends_lock_sha256": amended_lock_sha256,
        "final_sets": {
            "sets": FINAL_SETS,
            "purchases_per_set": FINAL_SET_SIZE,
            "seeds": "NOT CHOSEN",
            "public_random_round": "NOT CHOSEN",
        },
        "after_ai_sets": "NOT CHOSEN. They get a random round of their own when the AI is locked",
        "comparison_rules": list(PROPOSED_RULES),
        "retired": "every final and after-AI label that was ever written in this repository",
    }
    # The old labels are not repeated. ``final_sets`` and ``retired`` replace them.
    del content["purchase_sets"]
    return content | {"status": "PROPOSAL, NOT A LOCK"}
