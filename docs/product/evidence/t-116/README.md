# T-116: the wider random stories

**TEST, with a simulated Razorpay.** Nobody asked Razorpay or a model, and nothing was sent. 31 December 2026, `DEC-288`.
Test: `apps/api/tests/test_wider_random_stories_integration.py`. The services, workers and the database are the real ones.

**The idea.** `Books` holds what is true at Razorpay: every order, payment and refund. The product hears of it only through
events, which can come late or twice, and through answers. After every step rules are checked. At the end everything arrives,
the workers catch up, and our records have to be equal to the books.

## Result

| Acceptance (`MASTER-ROADMAP.md`) | Result |
| --- | --- |
| The 27 old seeds pass unchanged | **yes.** Their file got one hook for the new class; their steps are the same |
| Each new step really happens at least 20 times, counted | **yes,** 24 to 219 times in the 60 stories (below). A test counts it and fails under 20 |
| No "allow" for another agent after a stop, an end or a payment | **yes:** 135 questions after an end in the 60 stories, 1,076 in the last search. None was allowed |
| At most one credit | **yes,** for each purchase, in the credits and in the ledger |
| Returned money of ledger and second calculation agree | **yes,** and both are equal to the books |
| A search over 300 to 500 more seeds | **800,** in two searches of 400. No story broke a rule (`counts.txt`) |
| Each fault found stays as a seed | seed 29 (T-177). The others were mistakes of the test, see below |

**More than was asked for:** no letter and no link leaves after an end that was known before the step; nothing can be paid on an ended
purchase once the workers are done; the amount in the ledger is the payment less what went back; the last word to the shop fits.

| New step | In the 60 stories |
| --- | --- |
| payment on the original order | 24 |
| end by the shop | 26 |
| new amount by the shop | 34 |
| a promise and its decision | 42 |
| a question of another agent | 219 |
| a part refund | 37 |
| a refund that is only started | 56 |
| a refund that fails | 41 |

## Can the checks fail?

Seven faults are planted one by one in a finished story, and each is found (`test_the_new_checks_can_fail`). And the product
itself was broken in five places, for the 60 stories each (`search.py`, not in CI):

| Broken on purpose | Of 60 stories, noticed in |
| --- | --- |
| the guard does not know that the customer said "stop" | 3 |
| the guard does not know that the shop ended the purchase | 2 |
| the guard does not know the successful payments | 6 |
| money that goes back stays in the ledger | 16 |
| the worker for endings of the shop does nothing | 1 |

In the first three, one rule of the guard was taken out. The guard still never said "allow", because another rule said "wait"; the
stories ask for a clear "no" and so notice it. "The worker for endings" was **not** noticed by the first version of the checks. That
showed a gap: links were looked at only on paid purchases. The check was added.

## What went wrong on the way

- **T-177, a finding in the product:** joining two orders and the ledger worker can block each other. PostgreSQL ends one of them, and the
  next round writes the row. No wrong amount. Seen once (seed 29), not repeatable. Open, nothing was changed.
- **Mistakes of the test, all corrected:** a payment on our page had a time from before the page was opened; a repeated failure had a time from
  before its payment; two people read one message at the same moment; an end was reported for an order the shop had never named; the
  worker that tells the shop was missing at the end. The second calculation noticed three of them, rightly.

## What it does not show

- **Lost refund events (T-135).** All refund events arrive in these stories, at the latest at the end.
- **The way of a payment (T-137).** For 51 of 542 purchases in the last search the events alone do not prove that a payment came through us.
  The second calculation says `cannot_be_checked`. The ledger is equal to the books there too.
- **The doubt after a failed refund (T-173):** 2 of 542. **Orders nobody tried to pay:** nothing to calculate, also `cannot_be_checked`.
- **Old answers of Razorpay (T-174).** The simulated Razorpay always answers with the newest state.
- **The real Razorpay.** When its returned total changes is not documented; half of the stories assume "when a refund starts", half "when it
  is processed".

## Again

```powershell
cd apps/api
uv run pytest tests/test_wider_random_stories_integration.py -rP
```

The search: copy `search.py` into `apps/api/tests` as `test_search.py`, set `SEEDS`, `OUT` and, if wanted, `FAULT`, and run it with pytest.
