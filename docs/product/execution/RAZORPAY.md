# What was seen at Razorpay, and what was not

Three things are never mixed: **M1** (proof of the original order, 25 December 2026, `../SAME-ORDER-PROOF.md`), the **frozen campaign** on the owner's computer at `7d96f44`, and **today's `main`**, which Razorpay has never seen. Runbook: [`../TEST-MODE-RUN.md`](../TEST-MODE-RUN.md). Results come into `../ENGINEERING-EVIDENCE.md`, not here.

**The clone at `7d96f44` is not touched, updated or asked about.** This plan called neither it nor Razorpay.

| Scenario | Class | Where it is shown | Note |
| --- | --- | --- | --- |
| An ordinary failure becomes a case | Needs a new Test Mode campaign | W5.1, W5.3 | also DEMO-01, G1-07, G1-09 |
| A failed order can be paid later with another way | Verified with Razorpay | done (M1) | two orders, 25 December 2026, redacted files kept. Small |
| The whole recovery on the original order, through the product | Needs a new Test Mode campaign | W5.1, W5.3 | **The owner reports one successful recovery of Rs 499 in the frozen campaign.** Reported, not checked here: it counts when the local evidence is handed over |
| Payment by a recovery link | Needs a new Test Mode campaign | W5.1, W5.3 | two older runs, raw files not kept; one request met HTTP 429 |
| A safely blocked case, a link taken back | Needs a new Test Mode campaign | W5.1, W5.3 | simulated today |
| Full refund, part refund, two refunds side by side | Needs a new Test Mode campaign | W5.1, W5.3 | the run is planned to show the totals for T-135 and T-137 |
| A refund that fails | Cannot be reproduced in Test Mode | replay, W5.6 | no documented way to cause it |
| Late success of a failed payment | Cannot be reproduced in Test Mode | replay, W5.6 | Razorpay asks the bank for up to three days; not simulated in Test Mode. Needs a real shop |
| Two captures for one purchase | Verified with simulation only | W5.4 | a second payment on the first order stands in for it |
| Dispute opened or won after our recovery | Cannot be reproduced in Test Mode | replay, W1.1 | only prepared disputes, `under_review` and `lost`, and not on our payments |
| Prepared dispute, lost | Needs a new Test Mode campaign | W5.3 | shows the event, not the tie to a recovery |
| Notice about an outage | Needs a new Test Mode campaign | W5.3 | simulator in the Dashboard; needs a public address |
| Order of the ways to pay in Checkout | Needs a new Test Mode campaign | W5.3 | package 2; the visible order must be seen once |
| The hint on the page, and after another failure | Needs a new Test Mode campaign | W5.3 | packages 1 and T-159, later than `7d96f44` |
| What a link sends by SMS or e-mail | Needs provider confirmation | W5.3, W2.3 | not documented for Test Mode; observe and write down either way |
| Is a failure ever final? | Needs provider confirmation | W5.5 | only a written answer can say it |
| End of an authorised payment | Needs provider confirmation | W5.2 | the return at the end of the window was not seen |
| Word for "not enough money" (T-164) | Needs a new Test Mode campaign | W5.1 | the documents spell it in two ways |
| An answer that cannot be stored (T-184) | Verified with simulation only | W5.3 | later than `7d96f44`; watch for it |
| Upgrade of a database with real campaign data | Needs a new Test Mode campaign | W5.3 | five migrations since `7d96f44`, and those of phase 1 |
| Twenty purchases, no second capture | Needs a new Test Mode campaign | W5.4 | at most 30 links; most on the original order |
| More sales, real response rates, effect of AI on money | Needs actual merchant evidence | after a pilot shop | testers are no customers |

## What must be seen again on `main` (W5.3)

The frozen campaign proves `7d96f44`. Since then pull requests 71 to 86 came in, with the migrations `b6e1d84f27a9`, `e4a91c7d52b8`, `a7d3e95b14c6`, `c5b8f20d61ae` and `d9e2a47b60c3`; phase 1 adds more.

1. Upgrade of a **copy** of the campaign's database, with row counts and money before and after.
2. Clear failure, unclear failure, one link, one blocked case, one link taken back.
3. Original order: pay with another way; result to the shop; receipt checked from outside.
4. Full and part refund, two side by side; fields and totals written down.
5. Hint on the page, and after another failure; the order of ways in Checkout.
6. One notice about an outage from the simulator; the prepared disputes.
7. Result to the shop after a link (T-202), and everything of W1.1 and W1.2 that Test Mode allows.
8. Whether a link sends SMS or e-mail.
9. Counts: cases, payments, credits, results, receipts, second calculation.

**Handoff of W5.1:** redacted files with their hashes, the list of scenarios with result or reason, what went wrong, and the exact version. A checks it before anything is called verified. The reported recovery of Rs 499 on the original order is part of it.
