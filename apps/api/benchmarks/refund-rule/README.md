# The refund rule against invented stories, 29 December 2026

**Kind: simulation.** Each story is invented and has a known truth. It says how the rule of `docs/contracts.md`, section 45, behaves. It
says nothing about how often such a story happens or how Razorpay really changes the returned total.

Three numbers for each run, never added together: **too much** counted as returned, **careful** (some of it unclear, or less than the truth
and said to be unclear), and **too little** without a doubt. Before is `9d64019`, after is `b3e7d05`. **Every generator stands alone, with its own
number of stories. Do not add them up:** they play different worlds.

## The generators that existed, with their old seeds

| Generator and settings | Stories each | Too much, before → after | Careful, before → after |
| --- | --- | --- | --- |
| `sim`, seeds 1, 2, 3, 6: nothing late | 24,000 | 0, 0, 0, 0 → the same | 0 → 0 |
| `sim`, seed 4: signed totals up to 3 s old | 24,000 | 1,572 → 1,572 | 9 → 9 |
| `sim`, seed 5: the same, and 40% answers | 24,000 | 1,242 → 1,240 | 7 → 6 |
| `sim2`, seeds 11, 12, 13: signed totals up to 3 s late | 12,000 | 1, 0, 1 → 0, 0, 0 | 0, 2, 3 → 0, 1, 0 |
| `sim2`, seed 21: signed totals up to 3 s old | 12,000 | 752 → 752 | 4 → 4 |
| `sim2`, seed 22: up to 1 s old | 12,000 | 487 → 487 | 0 → 0 |
| `sim2`, seed 23: slow refunds, up to 3 s old | 12,000 | 0 → 0 | 0 → 0 |
| `sim2`, seeds 31, 32, 33: old answers of the API (3 s, 240 s, 240 s slow) | 12,000 | 2, 137, 1 → 0, 0, 0 | 0 → 0 |
| `sim3`, seeds 201 to 204: signed totals up to 3 s late | 24,000 | 1, 0, 0, 1 → 1, 0, 0, 0 | 7, 3, 4, 3 → 2, 0, 1, 1 |
| `sim3`, seeds 121, 122, 111, 112: old answers of the API | 24,000 | 8, 0, 5, 6 → 0, 0, 0, 0 | 0 → 0 |
| `sim3`, seeds 101 to 104: slow refunds, old answers | 24,000 | 0 → 0 | 0 → 0 |
| `repo_gen`, nothing late, seed 45 | 24,000 | 0 → 0 | 0 → 0 |
| `repo_gen`, totals late, seeds 45, 1, 2, 3, 4 | 24,000 | 0, 1, 1, 1, 2 → 0, 0, 1, 0, 0 | 4, 7, 3, 4, 3 → 0, 2, 0, 1, 0 |
| `repo_gen`, signed totals old, seed 45 | 24,000 | 1,266 → 1,266 | 9 → 9 |
| `repo_gen`, totals late, seeds 1, 45 | 12,000 | 0, 0 → 0, 0 | 4, 0 → 1, 0 |

The stories of the second calculation, 43,213 each:

| Refund events lost | Too much | Only unclear | Too little, with a doubt | Too little, without | Against the events that are left |
| --- | --- | --- | --- | --- | --- |
| none | 1 → 0 (seed 5,955) | 1 → 0 (seed 27,482) | 0 → 0 | 0 → 0 | 1 → 0 |
| 30% | 3,482 → 3,482 | 1,020 → 1,019 | 237 → 235 | 5,827 → 5,827 | 165 → 161 |

**No row is worse, and no single story is worse** in the 18 rows that were compared story by story (`story-by-story-against-9d64019.txt`).

## The generator of the independent reader

The reader wrote it to break the correction. Its rows have more kinds of trouble, and **in them single stories did become worse.**

| Row | Stories | Too much | Careful | Too little, without a doubt | Became worse, of these to too much |
| --- | --- | --- | --- | --- | --- |
| g1: nothing | 40,000 | 1,583 → 0 | 476 → 467 | 0 → 0 | 0 |
| g2: asked after every word, not only at the end | 161,168 moments | 9,666 → 8,192 | 53,576 → 53,437 | 12,120 → 12,231 | 141, 2 |
| h1: 30% of the refunds unnamed | 30,000 | 3,901 → 3,179 | 3,300 → 3,304 | 697 → 771 | 83, 0 |
| h2: 15% of the events lost | 30,000 | 2,372 → 1,446 | 3,442 → 3,429 | 2,059 → 2,117 | 71, 7 |
| h3: 20% signed totals old | 30,000 | 1,200 → 47 | 398 → 399 | 0 → 0 | 2, 2 |
| h4: 20% signed totals late | 30,000 | 1,179 → 1 | 402 → 404 | 0 → 0 | 0 |
| h5: a bit of all | 30,000 | 2,797 → 1,980 | 3,141 → 3,140 | 1,524 → 1,582 | 70, 3 |
| h6: quick, half of the totals late | 30,000 | 1,475 → 9 | 581 → 570 | 0 → 0 | 0 |
| h7: answers up to 15 minutes old, 12 in a row | 30,000 | 1,867 → 74 | 579 → 576 | 0 → 0 | 3, 0 |
| h8: seconds with parts | 30,000 | 1,520 → 0 | 39 → 8 | 0 → 0 | 0 |
| h9: no last answer | 30,000 | 600 → 1 | 5,255 → 5,203 | 0 → 0 | 0 |
| h10: the total falls late | 30,000 | 1,235 → 0 | 518 → 414 | 0 → 0 | 0 |

So "too little, without a doubt" rises a little in h1, h2, h5 and g2, while more stories than before are right in every row.

## Files

`recorded-seeds-before.txt`, `recorded-seeds-after.txt`, `invented-before.txt`, `invented-after.txt`, `story-by-story-against-9d64019.txt`,
`reader-generator.txt`. `invented-after.txt` was made at `18d7015`; the last form is in the comparison story by story.
`attempts-that-were-not-kept.txt` holds three earlier forms of the correction. `recorded-seeds-t135-proposal.txt` and
`invented-t135-proposal.txt` play **a proposal that is not built** (T-135).

The scripts are not here. `sim`, `sim2`, `sim3` and `repo_gen` came with the independent review that the owner handed over; the stories of the
second calculation are in `apps/api/tests/test_reconciliation_money.py`. The product's own tests are `test_refund_old_answers.py` and
`test_refund_finality.py`.
