"""Compare the first product version with the new one on the development purchases.

Both versions play the same customers with the same luck, and one piece of code scores
both. The logs are kept, so every number can be rebuilt. Final purchases are not used.
"""

import gzip
import json
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from app.simulation.purchases import SPLIT_SEEDS, Split, build_purchases
from app.simulation.runner import digest
from app.simulation.scoring import CaseScore, Totals, as_dict, compare, score_cases, total

LOCKED_SEEDS: Final = {
    seed for split, seeds in SPLIT_SEEDS.items() if split is not Split.BUILD for seed in seeds
}
# Order of the rows in every table.
NAMES: Final = {
    ("new", "do_nothing", ()): "Do nothing",
    ("new", "simple_rules", (("wait_minutes", 180.0),)): "Simple rules, wait 180 min",
    ("new", "basic_agent", ()): "Basic agent",
    (
        "original",
        "reclaimrail",
        (("hold_hours", 24.0), ("settle_minutes", 1.0)),
    ): "Original, 24 h hold",
    (
        "original",
        "reclaimrail",
        (("hold_hours", 48.0), ("settle_minutes", 1.0)),
    ): "Original, 48 h hold",
    (
        "new",
        "reclaimrail",
        (("hold_hours", 24.0), ("reminder", 0.0), ("settle_minutes", 1.0)),
    ): "New, 24 h hold, no reminder",
    (
        "new",
        "reclaimrail",
        (("hold_hours", 24.0), ("reminder", 1.0), ("settle_minutes", 1.0)),
    ): "New, 24 h hold, reminder (primary)",
    (
        "new",
        "reclaimrail",
        (("hold_hours", 48.0), ("reminder", 1.0), ("settle_minutes", 1.0)),
    ): "New, 48 h hold, reminder",
}


def _name(version: str, run: Mapping[str, Any]) -> str:
    settings = tuple(sorted((key, float(value)) for key, value in run["settings"].items()))
    return NAMES[(version, run["approach"], settings)]


def _counts(log: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """What the score does not show by itself."""
    messages = Counter(entry["purchase"] for entry in log if entry["what"] == "message_sent")
    return {
        "customers_annoyed": sum(entry["what"] == "customer_annoyed" for entry in log),
        "complaints": sum(entry["what"] == "customer_complained" for entry in log),
        "purchases_with_a_second_message": sum(count > 1 for count in messages.values()),
        "most_messages_for_one_purchase": max(messages.values(), default=0),
        "person_tasks_by_kind": dict(
            sorted(Counter(e["task"] for e in log if e["what"] == "person_worked").items())
        ),
    }


def _add(many: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    many = list(many)
    tasks: Counter[str] = Counter()
    for item in many:
        tasks.update(item["person_tasks_by_kind"])
    return {
        "customers_annoyed": sum(item["customers_annoyed"] for item in many),
        "complaints": sum(item["complaints"] for item in many),
        "purchases_with_a_second_message": sum(
            item["purchases_with_a_second_message"] for item in many
        ),
        "most_messages_for_one_purchase": max(
            item["most_messages_for_one_purchase"] for item in many
        ),
        "person_tasks_by_kind": dict(sorted(tasks.items())),
    }


def compare_versions(logs: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """``logs`` holds the saved file of the "original" and the "new" version."""
    sets: dict[str, dict[str, Any]] = {}
    scored: dict[tuple[str, str], tuple[CaseScore, ...]] = {}
    counted: dict[tuple[str, str], dict[str, Any]] = {}
    sizes: dict[str, int] = {}
    problems: list[str] = []
    for version, saved in logs.items():
        for run in saved["runs"]:
            seed, name = run["seed"], _name(version, run)
            if seed in LOCKED_SEEDS:
                raise ValueError(f"{seed} must stay closed")
            if digest(run["log"]) != run["log_sha256"]:
                raise ValueError(f"The saved log of {name} on {seed} was changed")
            sizes[seed] = run["size"]
            scored[seed, name] = score_cases(build_purchases(seed, run["size"]), run["log"])
            counted[seed, name] = _counts(run["log"])
            problems += [f"{seed}, {name}: {item}" for item in run["problems"]]
    order = list(NAMES.values())
    for seed in sorted(sizes):
        missing = [name for name in order if (seed, name) not in scored]
        if missing:
            raise ValueError(f"{seed} has no run of {missing}")
        nothing = scored[seed, order[0]]
        sets[seed] = {
            name: as_dict(compare(scored[seed, name], nothing)) | counted[seed, name]
            for name in order
        }
    together: dict[str, Any] = {}
    for name in order:
        totals: Totals = total(case for seed in sizes for case in scored[seed, name])
        together[name] = {
            "totals": as_dict(totals),
            "better_than_nothing_minor": sum(
                sets[seed][name]["better_than_nothing_minor"] for seed in sizes
            ),
            "extra_sales": sum(sets[seed][name]["extra_sales"] for seed in sizes),
            "sales_lost_by_acting": sum(sets[seed][name]["sales_lost_by_acting"] for seed in sizes),
        } | _add(sets[seed][name] for seed in sizes)
    result = {
        "label": "Simulation on development purchases. Not the final result, not income.",
        "sizes": dict(sorted(sizes.items())),
        "code": {
            version: {key: saved[key] for key in ("product_code_sha256", "measuring_code_sha256")}
            for version, saved in logs.items()
        },
        "sets": sets,
        "all_sets": together,
        "problems": problems,
    }
    rebuilt: dict[str, Any] = json.loads(json.dumps(result))
    return rebuilt


def read_logs(path: Path) -> dict[str, Any]:
    logs: dict[str, Any] = json.loads(gzip.decompress(path.read_bytes()))
    return logs


def join_logs(paths: Sequence[Path]) -> dict[str, Any]:
    """Several files of one version, for example one per purchase set."""
    parts = [read_logs(path) for path in paths]
    for key in ("product_code_sha256", "measuring_code_sha256"):
        if len({part[key] for part in parts}) != 1:
            raise ValueError("These files come from different versions of the code")
    runs = [run for part in parts for run in part["runs"]]
    if len({(run["seed"], json.dumps(run["settings"]), run["approach"]) for run in runs}) != len(
        runs
    ):
        raise ValueError("A run appears twice")
    return parts[0] | {"runs": sorted(runs, key=lambda run: str(run["seed"]))}


def write_logs(path: Path, logs: Mapping[str, Any]) -> None:
    path.write_bytes(gzip.compress(json.dumps(logs, sort_keys=True).encode(), mtime=0))


def _rupees(minor: int) -> str:
    return f"{minor / 100:,.0f}"


def versions_report(result: Mapping[str, Any]) -> str:
    seeds = list(result["sizes"])
    rows = [
        result["label"],
        "",
        "| Setup | Paid | Better than nothing (Rs) | Double payments, all / from recovery "
        "| Messages | Customers who left annoyed | Complaints | Without permission / after payment "
        "| Person tasks | Person cost (Rs) | Sales won / lost |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for name, item in result["all_sets"].items():
        totals = item["totals"]
        rows.append(
            f"| {name} | {totals['paid']} of {totals['purchases']} "
            f"| {_rupees(item['better_than_nothing_minor'])} "
            f"| {totals['double_payments']} / {totals['double_payments_from_recovery']} "
            f"| {totals['messages']} | {item['customers_annoyed']} | {item['complaints']} "
            f"| {totals['messages_without_permission']} / {totals['messages_after_payment']} "
            f"| {totals['person_tasks']} | {_rupees(totals['person_cost_minor'])} "
            f"| {item['extra_sales']} / {item['sales_lost_by_acting']} |"
        )
    rows += [
        "",
        "Better than nothing (Rs), set by set:",
        "",
        "| Setup | " + " | ".join(seeds) + " |",
        "| --- " * (len(seeds) + 1) + "|",
    ]
    rows += [
        f"| {name} | "
        + " | ".join(
            _rupees(result["sets"][seed][name]["better_than_nothing_minor"]) for seed in seeds
        )
        + " |"
        for name in result["all_sets"]
    ]
    return "\n".join(rows)
