"""What do the saved simulations say about money? One sheet, read from their files.

    uv run python -m studies.commercial_evidence.build            prints it
    uv run python -m studies.commercial_evidence.build --save     writes the evidence file of E7

Nothing is played: no simulation, no benchmark, no model. Only finished results are opened, and only
to read them. Every number below comes from such a file, and every file is named with its SHA-256.
Two simulations with other customers and another version of the product stand side by side. They are
never added, and neither says anything about a real shop.
"""

import argparse
import json
from collections.abc import Mapping, Sequence
from hashlib import sha256
from pathlib import Path
from typing import Any, Final

from app.simulation.commercial.scoring import paired_range

API: Final = Path(__file__).resolve().parents[2]
REPOSITORY: Final = API.parents[1]
EVIDENCE: Final = REPOSITORY / "docs/product/evidence/package-e5-e7/E7-commercial-evidence.json"

SMALL: Final = "app/simulation/commercial/results"
SMALL_SOURCES: Final = tuple(
    f"{SMALL}/{name}" for name in ("results.json", "declared.json", "sensitivity.json")
)
LEARNED: Final = "app/simulation/commercial/learning/results/eff-03-04.json"
KNOWN: Final = "app/simulation/results/classification"
RIVALS: Final = "app/simulation/results/timing/results.json"
KNOWN_SOURCES: Final = (f"{KNOWN}/results.json", f"{KNOWN}/declared.json", RIVALS)

NOT_MEASURED: Final = "not measured"
# The number that EFF-03 asks for. A run with fewer sets decides nothing, whatever its range says.
SETS_THAT_CAN_DECIDE: Final = 10
NOBODY: Final = "no_outreach"
PRODUCT: Final = "historical_reclaimrail"
SIMPLE: Final = "rules_links_basic"
SAME_WAITING: Final = "rules_order_today"
CAUTION: Final = "B. Caution: 24 h, then a person"
NOTHING: Final = "Do nothing"
REMINDERS: Final = "Simple rules, 180 min"

SHORT: Final = ("average_per_set_minor", "range_95_percent_minor")

Found = dict[str, Any]


def content_sha256(path: Path) -> str:
    """The same on Windows, where Git may write other line ends."""
    return sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _source(root: Path, path: str) -> dict[str, str]:
    return {"file": f"apps/api/{path}", "sha256": content_sha256(root / path)}


def _read(root: Path, path: str) -> Any:
    return json.loads((root / path).read_text(encoding="utf-8"))


def difference(per_set: Sequence[int]) -> Found:
    """The average of a set with its 95% range, and what may be said about it."""
    found = paired_range(per_set)
    if found is None:
        raise ValueError(f"There is no table value for {len(per_set)} sets")
    said = "no clear difference shown"
    if len(per_set) < SETS_THAT_CAN_DECIDE:
        said = "too few sets to decide anything"
    elif found["low"] > 0:
        said = "more simulated money in this simulation"
    elif found["high"] < 0:
        said = "less simulated money in this simulation"
    return {
        "per_set_minor": list(per_set),
        "average_per_set_minor": found["average_per_set"],
        "range_95_percent_minor": [found["low"], found["high"]],
        "sets": len(per_set),
        "sets_better": sum(value > 0 for value in per_set),
        "sets_worse": sum(value < 0 for value in per_set),
        "said": said,
    }


# ---- the small run of the commercial simulation ------------------------------------------------


def _small_row(item: Mapping[str, Any]) -> Found:
    of = item["totals"]
    return {
        "sales": of["sales"],
        "gross_recovery_minor": item["extra_revenue_minor"],
        "sales_won": item["sales_won"],
        "sales_lost": item["sales_lost"],
        "costs_minor": {
            name: of[f"{name}_minor"]
            for name in ("fees", "message_cost", "person_cost", "complaint_cost")
        },
        "money_after_costs_minor": of["net_minor"],
        "customers": {
            "messages": of["messages"],
            "messages_without_permission": of["messages_without_permission"],
            "messages_after_a_payment": sum(
                of[f"messages_after_payment_{known}"] for known in ("known", "readable", "unknown")
            ),
            "messages_after_the_end_of_the_purchase": of["messages_after_end"],
            "customers_annoyed": of["customers_annoyed"],
            "complaints": of["complaints"],
            "double_payments_by_recovery": of["duplicate_captures_by_recovery"],
            "refunds": NOT_MEASURED,
        },
        "people": {
            "tasks": of["person_tasks"],
            "minutes": of["person_minutes"],
            "approvals_asked": of["approvals_asked"],
            "answered_after_the_customer_had_left": of["approvals_too_late"],
        },
    }


def small_run(root: Path = API) -> Found:
    results, declared, worlds = (_read(root, path) for path in SMALL_SOURCES)
    of, cases = results["comparisons"], results["cases"]
    net = {arm: [sum(case["net_minor"] for case in one) for one in cases[arm]] for arm in of}

    def against(ours: str, theirs: str) -> Found:
        return difference([a - b for a, b in zip(net[ours], net[theirs], strict=True)])

    ours = of[PRODUCT]["totals"]
    differences = {
        "doing_nothing": against(PRODUCT, NOBODY),
        "simple_reminders": against(PRODUCT, SIMPLE),
        "same_waiting_and_approvals_with_fixed_rules": against(PRODUCT, SAME_WAITING),
    }
    first = worlds["worlds"]["default"]["leads"]
    return {
        "kind": "SIMULATION, invented customers, small run",
        "its_own_label": declared["label"],
        "sources": [_source(root, path) for path in SMALL_SOURCES],
        "version": {
            "product_sha256": declared["whole_product_sha256"],
            "assumptions_sha256": declared["assumptions_sha256"],
            "is_todays_product": False,
        },
        "purchases": ours["checkouts"],
        "sets": len(declared["seeds"]),
        "approaches": {
            "doing nothing": NOBODY,
            "simple reminders": SIMPLE,
            "same waiting and approvals, fixed rules": SAME_WAITING,
            "ReclaimRail of that day": PRODUCT,
        },
        "results": {arm: _small_row(of[arm]) for arm in (NOBODY, SIMPLE, SAME_WAITING, PRODUCT)},
        "difference_of_reclaimrail_against": differences,
        "every_saved_approach_against_doing_nothing": {
            arm: {name: value for name, value in against(arm, NOBODY).items() if name in SHORT}
            for arm in sorted(of)
            if arm != NOBODY
        },
        "assumptions": {
            "where": "docs/product/MEASUREMENT-PLAN.md, 'Every assumption'",
            "changed_one_by_one_in_saved_worlds": len(worlds["worlds"]) - 1,
            "worlds_where_another_approach_led": sum(
                world["leads"] != first for world in worlds["worlds"].values()
            ),
            "reclaimrail_was_played_in_these_worlds": PRODUCT
            in worlds["worlds"]["default"]["extra_net_minor"],
        },
        "against_us": {
            "comparisons_whose_range_holds_zero": sum(
                item["range_95_percent_minor"][0] <= 0 <= item["range_95_percent_minor"][1]
                for item in differences.values()
            ),
            "comparisons": len(differences),
            "messages_after_the_end_of_the_purchase": ours["messages_after_end"],
            "approvals_answered_after_the_customer_had_left": ours["approvals_too_late"],
            "approvals_asked": ours["approvals_asked"],
            "tasks_for_a_person": ours["person_tasks"],
            "tasks_for_a_person_with_simple_reminders": of[SIMPLE]["totals"]["person_tasks"],
        },
        "not_played": results["not_run"],
        "limits": [
            "Three sets are too few to decide anything.",
            "Customers, chances and prices are invented.",
            "Money after costs is no profit: the margin of a shop is unknown.",
        ],
    }


# ---- the ten known sets ------------------------------------------------------------------------


def _known_row(
    item: Mapping[str, Any], customers: Mapping[str, Any], gross: int | None = None
) -> Found:
    return {
        "sales": item["paid"],
        "gross_recovery_minor": NOT_MEASURED if gross is None else gross,
        "money_after_costs_minor": item["net_minor"],
        "customers": {
            "messages": item["messages"],
            "messages_without_permission": item["messages_without_permission"],
            "messages_after_a_payment": item["messages_after_payment"],
            "of_these_when_the_payment_was_known": item["messages_after_payment_by_group"][
                "known paid before communication"
            ],
            **customers,
            "double_payments_by_recovery": item["double_payments_from_recovery"],
            "refunds": NOT_MEASURED,
        },
        "people": {
            "tasks": item["person"]["tasks"],
            "cost_minor": item["person"]["cost_minor"],
        },
    }


def _price(name: str) -> int:
    return int(name.rsplit(" ", 1)[1])


def known_sets(root: Path = API) -> Found:
    results, declared, rivals = (_read(root, path) for path in KNOWN_SOURCES)
    of = results["secondary"]["approaches"]
    minus = results["secondary"]["ours_minus_theirs"][CAUTION]
    differences = {
        "doing_nothing": difference(list(minus[NOTHING]["by_set_minor"].values())),
        "simple_reminders": difference(list(minus[REMINDERS]["by_set_minor"].values())),
    }
    kept = {}
    for name in (NOTHING, REMINDERS):
        played = rivals["candidates"][name]["all_sets"]
        if played["net_minor"] != of[name]["net_minor"]:
            raise ValueError(f"The two files do not hold the same run of: {name}")
        kept[name] = played["kept_minor"]
    ours, theirs = of[CAUTION], of[REMINDERS]
    double = max(ours["net_at_other_prices_minor"], key=_price)
    message = max(ours["net_at_other_prices_minor"][double], key=_price)
    return {
        "kind": "SIMULATION, invented customers, sets that were known before",
        "its_own_label": results["label"],
        "sources": [_source(root, path) for path in KNOWN_SOURCES],
        "version": {
            "product_sha256": results["version"]["whole_product_sha256"],
            "declaration_sha256": results["version"]["declaration_sha256"],
            "is_todays_product": False,
        },
        "purchases": ours["purchases"],
        "sets": len(declared["seeds"]),
        "approaches": {
            "doing nothing": NOTHING,
            "simple reminders": REMINDERS,
            "ReclaimRail of that day": CAUTION,
        },
        "results": {
            NOTHING: _known_row(of[NOTHING], rivals["customers"][NOTHING], 0),
            REMINDERS: _known_row(
                theirs, rivals["customers"][REMINDERS], kept[REMINDERS] - kept[NOTHING]
            ),
            # The saved result holds only the money after costs.
            CAUTION: _known_row(ours, results["customers"][CAUTION]),
        },
        "difference_of_reclaimrail_against": differences,
        "assumptions": {
            "where": "apps/api/app/simulation/assumptions.py; docs/product/MEASUREMENT-PLAN.md",
            "money_after_costs_at_the_highest_saved_prices_of_harm_minor": {
                name: of[name]["net_at_other_prices_minor"][double][message]
                for name in (REMINDERS, CAUTION)
            },
            "these_prices": [double, f"{message} after a payment"],
        },
        "against_us": {
            "less_than_simple_reminders_in_all_sets_minor": minus[REMINDERS]["total_minor"],
            "sets_worse_than_simple_reminders": minus[REMINDERS]["sets_worse"],
            "second_method_drawing_sets_again_minor": minus[REMINDERS]["average_95_percent_minor"],
            "messages_after_a_payment": ours["messages_after_payment"],
            "tasks_for_a_person": ours["person"]["tasks"],
            "tasks_for_a_person_with_simple_reminders": theirs["person"]["tasks"],
        },
        "limits": [
            "The sets were known before. They prove nothing about new customers.",
            "This product sent Payment Links. The way back to the original order was not played.",
            "Customers, chances and prices are invented.",
        ],
    }


# ---- the sheet ---------------------------------------------------------------------------------


def choice_of_the_step(root: Path = API) -> Found:
    """The saved answers to EFF-03 and EFF-04. They read the small run again, so they are no
    further proof beside it."""
    saved = _read(root, LEARNED)
    return {
        "kind": "SIMULATION, the same small run read again. Not a further proof",
        "sources": [_source(root, LEARNED)],
        "EFF-03": saved["EFF-03"],
        "EFF-04": saved["EFF-04"],
        "choice_by_value_against_reclaimrail": difference(
            saved["value_against_todays_product_minor"]
        ),
        "choice_by_value_against_fixed_rules": difference(saved["value_against_fixed_rules_minor"]),
    }


def build(root: Path = API) -> Found:
    small, known = small_run(root), known_sets(root)
    return {
        "label": "SIMULATION, saved results of "
        f"{known['version']['product_sha256'][:12]} (ten known sets) and "
        f"{small['version']['product_sha256'][:12]} (small run), nothing was run",
        "scenario": "E7-commercial-evidence",
        "how_to_read_it": [
            "The parts below come from different simulations. They must not be added or averaged.",
            "All money is invented, in paise. None of it is income of a shop.",
            "A difference is the approach named first minus the other one, for the same purchases "
            "and the same luck, set by set; its range is a paired Student t range of 95%.",
            "'gross_recovery_minor' is the value of the sales beyond doing nothing, before costs. "
            "It is not the money that ReclaimRail would call recovered.",
        ],
        "ten_known_sets": known,
        "small_run": small,
        "choice_of_the_step": choice_of_the_step(root),
        "left_out": {
            "apps/api/app/simulation/results/final/": "a locked plan. It was never played, so it "
            "holds no result",
            "apps/api/app/simulation/results/v2/": "an older version, before vague failures waited",
            "apps/api/app/simulation/results/timing/": "used for the rivals above only. Its "
            "ReclaimRail is older",
            "apps/api/app/simulation/results/diagnosis/": "asks why the older version lost sales, "
            "with settings that were never offered as a product",
            "apps/api/studies/ai_headroom/": "upper limits of a chooser who knows the future. "
            "No approach that exists",
        },
        "unproven": {
            "more money for a shop than simple reminders": "not shown; the ten known sets say less "
            "or no clear difference",
            "today's product, also with the way back to the original order": NOT_MEASURED,
            "purchases nobody has seen": NOT_MEASURED,
            "refunds after a recovered payment": NOT_MEASURED,
            "an AI that chooses the step": NOT_MEASURED,
            "real customers, real money": NOT_MEASURED,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save", action="store_true")
    text = json.dumps(build(), indent=1) + "\n"
    if parser.parse_args().save:
        EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
        EVIDENCE.write_text(text, encoding="utf-8", newline="\n")
    else:
        print(text)


if __name__ == "__main__":
    main()
