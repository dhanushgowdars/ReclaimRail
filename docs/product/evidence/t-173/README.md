# T-173: a failed refund and our own look right after it

**SIMULATION with invented refunds whose truth is known, and TEST with the real services.** Nobody asked Razorpay.

> **Taken back on 31 December 2026, before it was merged** (`DEC-287`). `app/reconciliation/money.py` is again exactly the
> file of `c1176c0`. The rule below stood in `60cd9bf` only. This page and its results stay.
>
> **Why:** the rule also made 22 answers certain that are wrong. Before, they had the right warning. The owner asked whether
> the evidence can tell them apart. **It cannot** (`twins.py`, `twins.txt`):
>
> - Of 458 patterns of stored words, 4 occur once with a right and once with a wrong amount. One of them is the plain story of T-173 itself.
> - The strictest condition we found (every known refund has ended, and the processed ones alone make up the signed total) still
>   leaves 6 of the 22, beside 273 right ones.
> - The reason is general: a refund whose events were all lost, or that failed after the last stored word, leaves no trace.
>
> So the whole class keeps its warning: `cannot_be_checked`, with every amount shown. **What could tell them apart** is a list of
> the refunds of the payment, asked from Razorpay. The product does not ask for it; the tool `look` of the Test Mode run does.

**The defect.** A refund counts as returned, then it fails, and Razorpay's signed word names the lower total. Within five
minutes we ask by ourselves and hear the same lower total. The second calculation said "cannot be checked", for good,
although every amount was right.

**The correction that was tried** (`app/reconciliation/money.py` at `60cd9bf`). The doubt is left out only if both are true:

1. Razorpay's own **signed** word named this very total just before our answer;
2. the calculation gives the same amounts and the same other doubts without our answer.

Several answers in a row that may all be old are judged together; before, only the last one was.

| What the events say | Result |
| --- | --- |
| the refund failed, and signed word and our answer name the same total | `matches`, nothing returned |
| the total is lower, and no word about a failure came | `cannot_be_checked`, as before |
| the refund failed, but the signed total still holds it | `cannot_be_checked`, as before |
| our answer is lower than the signed word | `cannot_be_checked`, as before |
| a refund that failed and was processed afterwards | `cannot_be_checked`, as before |
| a refund that failed and is still taken back in the ledger | `difference`, a new planted fault |

**The trial** (`trial.py`, output in `result.txt`): four times 14,852 stories with questions close to the refund events.

- With all events 712, 623 and 557 more answers are certain, and none of them is wrong. Nothing but this doubt changed.
- With 30% of the refund events lost, 342 more are certain and 22 of them are wrong. In these the words before
  our last answer lead to the same wrong amount. A lost event stays unseen.
- **Against us, before and after alike:** 20, 145 and 564 answers are certain and wrong although no event was lost. An old
  answer that still names the higher total after a failed refund is taken for a new return. That is T-174. It is
  not corrected.

**Read once by somebody who did not write it,** at `60cd9bf`: safe to propose. In 400,000 random lists of words no range
became narrower and no other doubt disappeared; in 999 the range is wider, because several old answers in a row are judged
together. It showed that no test noticed when condition 2 is taken out; two tests were added.

`trial.py` compares a commit with the code that is checked out, so it shows the rule only at `60cd9bf`:
`python ../../docs/product/evidence/t-173/trial.py c1176c0`. `twins.py` reads both commits itself.
