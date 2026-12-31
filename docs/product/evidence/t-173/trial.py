"""Invented refunds with a known truth: the second calculation before and after T-173.

SIMULATION. No database, no Razorpay. In apps/api:
    python ../../docs/product/evidence/t-173/trial.py COMMIT_BEFORE
It is harder than the stories of ``test_reconciliation_money.py``: our own questions come within
minutes of a refund event, up to four of them, and an answer may be up to 290 seconds old.
"""

import random
import subprocess
import sys
from pathlib import Path
from types import ModuleType

sys.path.insert(0, str(Path.cwd()))
from app.reconciliation import money  # noqa: E402
from tests.test_reconciliation_money import PAID, told  # noqa: E402

Words = tuple[list, int]


def before(commit: str) -> ModuleType:
    source = subprocess.run(
        ["git", "show", f"{commit}:./app/reconciliation/money.py"],
        capture_output=True, text=True, check=True,
    ).stdout
    module = ModuleType("money_before")
    sys.modules["money_before"] = module
    exec(compile(source, "money_before", "exec"), module.__dict__)
    return module


def story(rng: random.Random, slow: list[int], lost: float) -> Words | None:
    early, lowers = rng.random() < 0.5, rng.random() < 0.5
    refunds = []
    for number in range(rng.choice([1, 1, 2, 2, 3])):
        made = rng.randrange(5_000)
        ended = made + rng.choice([1, 5, 60, 600, 3_000])
        kind = rng.choice(["given", "failed", "given and failed", "given and failed", "open"])
        failed = {"failed": ended, "given and failed": ended + rng.choice([60, 900, 4_000])}
        refunds.append({
            "id": f"r{number}", "amount": rng.choice([PAID, 500, 300, 200]), "created": made,
            "processed": ended if kind.startswith("given") else None, "failed": failed.get(kind),
        })
    kinds = ("created", "processed", "failed")

    def total(second: int) -> int:
        inside = 0
        for refund in refunds:
            since = refund["created" if early else "processed"]
            gone = refund["failed"] is not None and refund["failed"] <= second and lowers
            if since is not None and since <= second and not gone:
                inside += refund["amount"]
        return inside

    times = sorted({refund[kind] for refund in refunds for kind in kinds} - {None})
    out = [
        sum(
            refund["amount"] for refund in refunds
            if refund["created"] <= second and not (refund["failed"] or 10**9) <= second
        )
        for second in times
    ]
    if max(out) > PAID or max(map(total, times)) > PAID:
        return None
    words = [
        told(
            refund[kind], total(refund[kind] + rng.choice([0, 0, 3])),
            refund=(refund["id"], kind, refund["amount"]), made=refund["created"],
        )
        for refund in refunds for kind in kinds
        if refund[kind] is not None and rng.random() >= lost
    ]
    for _ in range(rng.choice([1, 2, 4])):
        second = max(0, rng.choice(times) + rng.choice([2, 20, 60, 120, 200, 280, 400]))
        words.append(told(second + 0.5, total(second - rng.choice(slow)), asked=True))
    truth = sum(
        refund["amount"] for refund in refunds if refund["processed"] and not refund["failed"]
    )
    return words, truth


def main() -> None:
    versions = {"before": before(sys.argv[1]), "after": money}
    for name, slow, lost in (
        ("all events, answers at most 1 s old", [0, 1], 0),
        ("all events, answers up to 30 s old", [0, 1, 30], 0),
        ("all events, answers up to 290 s old", [0, 30, 120, 200, 290], 0),
        ("30% of the refund events lost, up to 30 s old", [0, 1, 30], 0.3),
    ):
        stories = [found for seed in range(20_000) if (found := story(random.Random(seed), slow, lost))]
        answers = {
            version: [module.returned_money(words, paid=PAID, currency="INR") for words, _ in stories]
            for version, module in versions.items()
        }
        print(f"SIMULATION | {name}: {len(stories)} stories")
        for version, found in answers.items():
            pairs = list(zip(found, (truth for _, truth in stories), strict=True))
            certain = [(answer, truth) for answer, truth in pairs if not answer.doubts]
            print(
                f"  {version:6} | certain {len(certain)}"
                f" | certain and wrong {sum(answer.low != truth for answer, truth in certain)}"
                f" | truth outside {sum(not a.low <= truth <= a.high for a, truth in pairs)}"
            )
        amounts = doubts = other = new_wrong = 0
        for old, new, (_, truth) in zip(*answers.values(), stories, strict=True):
            old_doubts, new_doubts = set(map(str, old.doubts)), set(map(str, new.doubts))
            wider = new.low <= old.low and old.high <= new.high
            amounts += (old.low, old.high) != (new.low, new.high)
            other += not wider or not new_doubts <= old_doubts
            doubts += old_doubts - new_doubts == {"newest_answer_may_be_old"}
            other += bool(old_doubts - new_doubts - {"newest_answer_may_be_old"})
            new_wrong += bool(old_doubts) and not new_doubts and new.low != truth
        print(
            f"  only this doubt is gone in {doubts}, of these certain and wrong now {new_wrong}"
            f" | wider range in {amounts} | anything else changed in {other}"
        )


main()
