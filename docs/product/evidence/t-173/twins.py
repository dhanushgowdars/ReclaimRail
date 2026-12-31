"""Can the stored words tell a right "certain" answer of T-173 from a wrong one? No.

SIMULATION. No database, no Razorpay. In apps/api, about 20 seconds:
    python ../../docs/product/evidence/t-173/twins.py c1176c0 60cd9bf
It plays the stories of ``trial.py`` and looks only at those in which the rule of 60cd9bf took the
doubt away. Then it compares the words without the names and times of the events.
"""

import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
sys.argv, commits = sys.argv[:1], sys.argv[1:]
source = (Path(__file__).parent / "trial.py").read_text(encoding="utf-8")
trial: dict = {"__name__": "trial"}
exec(compile(source.rsplit("\nmain()", 1)[0], "trial", "exec"), trial)


def seen(words: list) -> tuple:
    names: dict[str, int] = {}
    return tuple(
        (
            "asked" if word.asked else "signed",
            word.total,
            word.refund
            and (
                names.setdefault(word.refund.refund_id, len(names)),
                word.refund.kind,
                word.refund.amount,
            ),
        )
        for word in sorted(words, key=lambda word: (word.at, word.asked))
    )


def explained(words: list) -> bool:
    """The strictest condition we found: every known refund has ended, the last signed word is
    about the failure, and the processed refunds alone make up its total."""
    kinds, amounts = defaultdict(set), {}
    for word in words:
        if word.refund:
            kinds[word.refund.refund_id].add(word.refund.kind)
            amounts[word.refund.refund_id] = word.refund.amount
    last = max((word for word in words if not word.asked), key=lambda word: word.at)
    kept = sum(amounts[name] for name, told in kinds.items() if "processed" in told and "failed" not in told)
    ended = all(told & {"processed", "failed"} for told in kinds.values())
    return ended and last.refund.kind == "failed" and last.total == kept


def main() -> None:
    old, new = (trial["before"](commit).returned_money for commit in commits)
    counted, shapes = Counter(), defaultdict(Counter)
    for lost in (0, 0.3):
        for seed in range(20_000):
            found = trial["story"](random.Random(seed), [0, 1, 30], lost)
            if not found:
                continue
            words, truth = found
            before = old(words, paid=trial["PAID"], currency="INR")
            after = new(words, paid=trial["PAID"], currency="INR")
            if before.doubts and not after.doubts:
                result = "right" if after.low == truth else "WRONG"
                counted[f"{lost:.0%} lost", "strict" if explained(words) else "not strict", result] += 1
                shapes[seen(words)][result] += 1
    for (lost, strict, result), number in sorted(counted.items()):
        print(f"SIMULATION | {lost} | {strict:10} | {result} | {number}")
    both = {shape: found for shape, found in shapes.items() if len(found) == 2}
    print(f"SIMULATION | the same words, once right and once wrong: {len(both)} of {len(shapes)} shapes")
    for shape, found in sorted(both.items(), key=lambda item: len(item[0])):
        print(f"  {dict(found)}")
        for word in shape:
            print(f"    {word}")


main()
