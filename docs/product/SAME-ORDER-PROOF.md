# Same-order proof (M1)

Can a customer whose payment failed finish it on the **original** Razorpay order, and is that order paid only once? `AR-01`, RR-11, F-25, EFF-06; `DEC-187`.
This file holds the plan and, later, the result. The tool: `apps/api/studies/same_order_proof/`.

## Result

**Initial result: a failed purchase can be finished on its original order in Test Mode. M1 is NOT fully accepted:** the delayed test is pending and the Payment Link test is inconclusive. Accepted by the owner as an initial result (`DEC-191`).

Run on 25 December 2026, 15:49 to 16:38 UTC, on the owner's computer from `main` at `c02611f`. Every state below was read from Razorpay's API. Evidence: `apps/api/studies/same_order_proof/evidence/events.jsonl` (IDs masked).

| Question | Seen | Order |
| --- | --- | --- |
| Can a failed order be paid later? | **Yes.** `attempted`, then `paid`; one failed and one captured payment | a, b |
| From another browser session? | **Yes.** a: Chrome, then the browser pane of the Claude desktop app (the owner's statement). b: that pane, then Chrome Incognito. Always the same computer | a, b |
| With another method? | **Yes.** Netbanking failed, card captured | b |
| Does a paid order take a second payment? | **No, in one try.** Checkout showed only "Something went wrong" and no payment method. It did not name the reason. Another order opened normally in the same pane two minutes later | a |
| Authorised, not captured? | **Yes**, with manual capture for this order only. The order stayed `attempted` with the full amount due, while Checkout said "Payment Successful" | c |
| Second payment while one is authorised? | **Refused, in one try**, at `payment_initiation`, reason `input_validation_failed`, no new payment. But Checkout first offered every method, without a warning | c |
| Does a payment link have its own order? | **INCONCLUSIVE.** The one request was rejected with HTTP 429 (too many requests). It is not retried (`DEC-191`, T-32) | none |
| Reopening after 2 and 24 hours? | **PENDING.** Order d failed at 16:37:31 UTC on 25 December 2026 and is unpaid. Not before 18:37:31 UTC the same day, and 16:37:31 UTC on 26 December | d |

Never more than one captured payment on an order. Budget: 5 of 5 places used, 4 orders made; the rejected link counts, because a creation is counted before it is sent. No account setting was changed.

**What this means for the product**

- Read the order from Razorpay before reopening it. Checkout neither explains a paid order nor warns that a payment is already authorised (T-33, `DEC-192`).
- Checkout's success is not proof of payment. Only a captured payment is. The Payment Lab page already treats it that way; keep it so.
- A resumed order must be credited once. Today it is credited with nothing (T-28).
- The error fields tell a customer's cancellation (`payment_cancelled`, `customer`) from a bank failure (`payment_failed`, `bank`). Seen once and twice, with test banks. The refusals gave only general reasons, so code must not depend on them.

**Limits.** Few tries, one computer, one evening, test banks and one test card. This is no proof of safety in production, and shows nothing about real late authorisation or money taken twice for a while.

**Different from the plan:** step 2 used the browser pane of the desktop app instead of a private window. When Checkout reopened held order c, against our expectation, the run paused; the owner approved one attempt to pay, which was refused. Screenshots are not kept here, because several show a phone number.

**Defects of the tool, open:** the masking also changes its own event name `order_created` to `order_***reated` (T-30). The session code is kept per browser tab, so a new code alone does not prove another browser (T-31). The saved lines stay as they were written.

The first attempt, in the cloud on the same day, stopped before any call because no keys were there.

## What the code does today

| Question | Answer, read from the code |
| --- | --- |
| Checkout | Razorpay Standard Checkout (`checkout.js`) in `payment-lab-launcher.tsx`, with the order ID from our server and `retry` off |
| Can the Payment Lab reopen an order? | No. Each run makes a new order. The proof tool adds this and uses the same order adapter |
| Capture | We send no capture option, so the **account setting** decides. It is unknown to us and is not changed |
| Live keys | refused: the adapter works only with `rzp_test_` |

## Limits

- At most **5** new orders. Each creation is counted **before** it is sent. A payment link counts as one, because it makes its own order.
- Test Mode keys only, ₹100 each, official test instruments only. No webhook, database, worker, message or model is used.
- Saved: masked IDs, states, amounts, methods, error fields, times. Dropped: contact, e-mail, card, UPI address, notes. Full order IDs stay in `.local/`, which Git ignores.
- The proof **stops** on missing or non-Test-Mode keys, an order that cannot be reopened, a second captured payment, an answer against the safety assumptions, or a used-up budget.

## Steps for the owner

Windows PowerShell, on the computer whose `apps\api\\.env` holds the keys. Do not paste keys anywhere.

```powershell
git fetch origin claude/dazzling-noether-t0z5ze
```

```powershell
git switch claude/dazzling-noether-t0z5ze
```

```powershell
cd apps\api
```

```powershell
uv sync --locked --group dev
```

Check the keys. Nothing is called and no value is shown. **Go on only if it says "Test Mode".**

```powershell
uv run python -m studies.same_order_proof check
```

Make the first order, then start the page. The page keeps this window busy; use a second one in the same folder for all other commands.

```powershell
uv run python -m studies.same_order_proof create a
```

```powershell
uv run python -m studies.same_order_proof page
```

Reload the page after each new order. "Read" means the command `uv run python -m studies.same_order_proof read` with the order's letter.

| # | Order | Do this | Then | Expected from the documents |
| --- | --- | --- | --- | --- |
| 1 | a | Open <http://127.0.0.1:8765>, "Open order a", choose Netbanking, press **Failure** on the test bank page, close Checkout | read a | order `attempted`, one failed payment |
| 2 | a | Close the window. Open the address in a **private window**, "Open order a", choose Netbanking, press **Success** | read a | order `paid`, one failed and one captured |
| 3 | a | Press "Open order a" again and try to pay | screenshot, read a, and a note (below) | refused or returned; still one captured |
| 4 | b | `create b`. Fail with Netbanking, then pay with a [test card](https://razorpay.com/docs/payments/payments/test-card-details.md) in a private window | read b | method switched |
| 5 | c | `create c --held` (capture by hand, this order only). Pay with a test card. Read. Press "Open order c" again | read c, note | `authorized`, not captured, and no second attempt allowed. Razorpay says "coming soon (cards)", so "not supported" is a valid answer |
| 6 | link | `link a` | nothing else | the link names another order, or none until it is opened |
| 7 | d | `create d`. Fail with Netbanking and leave it | read d | for the delayed test below |

Save what Checkout said, without personal data:

```powershell
uv run python -m studies.same_order_proof note a "Checkout said: ..."
```

At the end:

```powershell
uv run python -m studies.same_order_proof verdict
```

**Trap:** in Test Mode, cancelling a UPI payment counts as *success* ([Razorpay](https://razorpay.com/docs/payments/payments/test-upi-details.md)). Use Netbanking for failures. Put screenshots into `apps/api/studies/same_order_proof/evidence/` and check that they show no e-mail address or phone number.

**Works in Test Mode** needs all four: a failed order was paid later; from another browser session; never two captured payments; a paid order took no second payment. Everything else is reported beside it.

## Delayed reopening: PENDING

Uses order `d`, no new order. It failed at 16:37:31 UTC on 25 December 2026 (22:07:31 IST) and is unpaid. **Until the second look nobody pays it.**

| Look | Not before | Do this | Result |
| --- | --- | --- | --- |
| 1, after at least 2 hours | 18:37:31 UTC on 25 December (00:07:31 IST on 26 December) | `read d`, open order d, look whether methods are offered, close **without paying**, `read d`, note | pending |
| 2, after at least 24 hours | 16:37:31 UTC on 26 December (22:07:31 IST) | the same. Then, as the last step, pay it once and `read d` | pending |

**State on 27 December 2026: both times have passed and the repository holds no result of a look.** Whether one was made is not known here. If look 1 was not made before the time of look 2, it cannot be made up for: only look 2 is done, with its real time, and the row of look 1 says "missed".

Only on the owner's computer, in the folder `ReclaimRail-M1`: the full order IDs lie in `.local/`, which Git ignores. Do not delete that folder before look 2. The tool stores the real times. No time is ever filled in by hand.

## What this can never show

- **A real late success.** Razorpay: "Not simulated: replay the events". Only live payments have it.
- A customer's bank taking money twice for a while, or how long a return takes.
- Two payments approved at the same moment. One good try is no proof.
- Checkout on a real shop's website in live mode.

## Our own ledger (LOCAL REPLAY, no Razorpay)

`apps/api/tests/test_same_order_payment_integration.py` plays the documented events against the real services and PostgreSQL.

| Events on one order | Ledger |
| --- | --- |
| failed, then captured by a second attempt, reported twice | one purchase, paid once, no double payment |
| the same, then the first payment is authorised late | shown as a possible double payment, nothing claimed |
| the same, then that late payment is returned | one sale |

**Gap found (T-28):** in all of these the amount recovered is **0**. The ledger credits only a payment link. A resumed order needs its own proof that we brought the customer back.

## Questions for Razorpay

Written answers wanted. Nothing was sent. The run answers none of them for live payments; what it saw stands in brackets.

1. An order is `paid`. An earlier attempt on it succeeds late. Is that payment **always** returned without being captured, also with automatic capture and for every method? How fast?
2. Two payments on one order are authorised at nearly the same moment. Can both be captured? [Not tried. The [Orders page](https://razorpay.com/docs/payments/orders.md) says a new payment is "not allowed" while one is authorised; one try was refused.] Does this hold for every method, and when the second payment had already started?
3. Does `payment_failed` or `payment_declined` ever rule out a later success? Does any other field?
4. Should a failed payment be tried again on the same order in Standard Checkout, also hours or days later and from another device? One page says one order per purchase, another says one order per payment.
5. Does a payment link always have its own order? Can one be made for an existing order? [Not seen: HTTP 429.] What is the limit for link requests in Test Mode, and when is it free again?
6. Are submissions to the Buildathon still open, and until when?
7. Which stable code tells us that an order is already paid, or already has an authorised payment? [Seen: only "Something went wrong", and `input_validation_failed`.]
8. How long can an unpaid order be opened again? [Pending: order d.]

Added on 27 December 2026 with the final specification. Still nothing was sent.

9. How long can a payment stay `created`, does it always appear in the list of an order's payments, and can a second payment start beside it? [Not seen.]
10. Does a cancellation by the customer (`payment_cancelled`, source `customer`) ever rule out that the bank took the money, and does it depend on the step? [We assume **no**, `DEC-200`.]
11. Are downtime events sent in Test Mode, and can one be started from the Dashboard? [Answered by the public pages, found by B1: five events, and a simulator under Developers, Webhooks. Not tried; it needs the owner's account.]
12. Which of the error pages is right where they disagree (T-34)?

**Documented by Razorpay, NOT VERIFIED by us.** Handed over by the owner on 29 December 2026; nothing was tried.

- The test card `4100 2800 0008 0001` gives the reason `insufficient_funds`. It stands on the page about server-to-server payments; **whether Standard Checkout accepts it is not confirmed.** It would give a clear failure on purpose.
- A refund of Rs 24.68 at normal speed fails in Test Mode. That would show `refund.failed`. **It does not show how the returned total on the payment behaves** (`docs/contracts.md`, section 45), as long as nobody has read the payment before, during and after it.

| Questions | Needed before |
| --- | --- |
| 1, 2, 3, 9, 10 | production, and any change of the 24 hours outside Test Mode |
| 4, 7, 8 | a longer life of an address; until then it is short, and we read the order ourselves |
| 5 | the 20 purchases of `AR-01`, and T-32 |
| 6 | M0 |
| 11, 12 | M11 in Test Mode; M4 |

None of them stops building M3.

**A shorter letter, 1 January 2027: written, NOT sent.** Section 7 of `apps/api/studies/incremental_value/HOLD-24-HOURS.md` ([82](https://github.com/dhanushgowdars/ReclaimRail/pull/82)) holds one letter that replaces questions 1, 2, 3, 9 and 10 for the 24 hours, with the meaning of each answer fixed before asking. The owner decided on 2 January 2027 that it is not sent now (`DEC-309`). Its pages of Razorpay say that a payment authorised late on a **paid order** is returned. That answers most of question 1 on paper; **nobody here has seen it happen.**
