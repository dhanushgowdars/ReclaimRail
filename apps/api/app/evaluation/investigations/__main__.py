"""Shows the pilot before anybody is asked: cases, digest and sizes.

uv run python -m app.evaluation.investigations

It reads no key, opens no connection and has no way to call a model. A run with a model needs the
approval of the owner for this exact digest. ``runner.play`` takes whatever model it is given.
"""

from app.evaluation.investigations.budget import measure
from app.evaluation.investigations.cases import FROZEN_SHA256, digest, pilot_cases
from app.evaluation.investigations.scoring import PILOT_RULE, connected_by_rules, told_by_rules

VARIANTS: dict[str, dict[str, bool]] = {
    "B single call": {"single_call": True, "compact_results": True},
    "C as built": {},
    "C, purchase tools only": {"only_purchase_tools": True},
    "C, and compact results": {"only_purchase_tools": True, "compact_results": True},
    "C, and gaps answered first": {
        "only_purchase_tools": True,
        "compact_results": True,
        "gaps_answered_first": True,
    },
}


def main() -> None:
    cases = pilot_cases()
    now = digest(cases, PILOT_RULE)
    print(f"digest {now} ({'as frozen' if now == FROZEN_SHA256 else 'NOT the frozen one'})")
    for case in cases:
        told = told_by_rules(case)
        print(
            f"{case.name}: {len(case.findings)} findings, "
            f"{sum(item in told for item in case.findings)} of them told by rules; "
            f"{len(case.connections)} connections, {len(connected_by_rules(case))} by rules"
        )
    for name, options in VARIANTS.items():
        sizes = [measure(case, **options) for case in cases]
        print(
            f"\n{name}: {sum(s.total for s in sizes)} tokens, "
            f"{sum(s.requests for s in sizes)} requests"
        )
        for size in sizes:
            print(
                f"  {size.case}: {size.total} in {size.requests} requests, {size.lookups} lookups; "
                f"declarations {size.declarations}, sent again {size.repeated}, "
                f"largest result {size.largest_result}"
            )


if __name__ == "__main__":
    main()
