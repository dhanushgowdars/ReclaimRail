# Traces of E5 to E7

One file for each scenario of `MASTER-ROADMAP.md`, "End-to-end delivery". The first three come from one play of the demo on
30 December 2026, the last one from saved files. They are different kinds of evidence and are never added together.

| File | What it shows | Kind |
| --- | --- | --- |
| `E5-paid-another-way.json` | E5: the customer has a letter with an open address and pays in the first payment window instead. The address ends, nobody writes again, the shop hears "paid without us", no credit of either kind, all totals as before | SIMULATED |
| `E5-late-success-link.json` | E5: the first payment itself succeeds late while a Payment Link is open. The link is withdrawn, no credit | SIMULATED |
| `E6-paid-link-and-refunds.json` | E6: one paid link, one credit. Then seven words of Razorpay about three refunds: started, done, failed, contradictory, clear again. Ledger, totals, receipt and second calculation after each | SIMULATED |
| `E7-commercial-evidence.json` | E7: what the saved simulations say about money, with source files and their hashes | SIMULATION, saved results. Nothing was run |

**What stands in for something else**

- In `E5-paid-another-way.json` a **second payment on the first order** stands in for a late success. The real late success is
  in the other file.
- In E6 the names that a link payment carries (T-137), and the moment when the returned total of a payment changes (T-135), are
  **made up by our simulation**. The trace lists them so that a real Test Mode run can be laid beside it. What the real Razorpay
  sends is unknown.
- The link of E6 belongs to the Payment Lab. The sample shop has no part in it, so no message to a shop about these refunds is shown here.

**A defect of the product that this play found** (T-173; it was there before). At first story 8 ended with the failed refund. The play passed from empty, and failed twice when
it was repeated: "all 23 purchases match" was not true for 1 of 24. When the made-up total of a payment has fallen because a
refund failed, and our own look at Razorpay names the lower total within five minutes, the second calculation says
`cannot_be_checked` (`newest_answer_may_be_old`). **It does not end by itself:** a later look with the same total is not stored again. No
amount was wrong: Rs 1,000 returned, Rs 2,499 recovered. The product was not changed, because this is a rule about money. The story now
ends with a new try of the refund, which puts the total back up. Should the same happen in the middle of the story, right after a failed
refund, the play says "it cannot tell, a known limit (T-173)" and the trace keeps those words; every amount must still be right.

**31 December 2026:** T-173 is corrected ([`../t-173/`](../t-173/README.md)). The play accepts that answer no longer and ends as "not as told".

**What E7 says**, in one line each. All of it is invented money, for older versions of the product:

- Ten known sets: Rs 12,436 a set **less** than simple reminders, range -27,404 to +2,532, worse in 8 of 10 sets; a second saved
  method gives -24,290 to -352, wholly below zero. Rs 24,020 a set more
  than doing nothing, range 17,789 to 30,251. 499 tasks for a person against 31. 2 messages after a payment against 136.
- Small run: three sets, too few to decide anything. Every range of ReclaimRail against another approach holds zero.
- Not measured: today's product, purchases nobody has seen, refunds after a recovery, real customers.

**How they are made.** `demo/play.py` writes the first three when `DEMO_TRACE_FOLDER` is set. Secrets of addresses, keys of order
pages and made-up numbers are replaced or left out. E7 is written by `uv run python -m studies.commercial_evidence.build --save`
in `apps/api`; its tests fail when a source or the sheet changes.
