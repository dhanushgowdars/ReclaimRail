# Same-order proof (M1)

Can a customer whose payment failed finish it on the **original** Razorpay order, and is that order paid only once? `AR-01`, RR-11, F-25, EFF-06; `DEC-187`.
This file holds the plan and, later, the result. The tool: `apps/api/studies/same_order_proof/`.

## Result

**NOT RUN. Stopped at step 0 on 25 December 2026: no Razorpay keys are available to the cloud session.** No order was created and Razorpay's API was not called: 0 of 5 orders used.

| Checked | Found |
| --- | --- |
| Settings `RECLAIMRAIL_RAZORPAY_KEY_ID` and `_KEY_SECRET` in the session | not set |
| Cloud environments "ReclaimRail" and "Default" | no saved Razorpay secret. The tools do not show the names of variables; none reached this session |
| Network of "ReclaimRail" | does not allow `api.razorpay.com` or `checkout.razorpay.com` |
| Shared folders of the owner's computer | none connected |

Feasibility verdict: **open**. Nothing below is an observation yet.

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

## Delayed reopening, prepared and not run

Uses order `d`, no new order. After at least 2 hours, and again after at least 24 hours: `read d`, open it, close Checkout without paying, note whether it opened. After the last look, pay it and read again. The tool stores the real times. No time is ever filled in by hand.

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

Written answers wanted. Nothing was sent.

1. An order is `paid`. An earlier attempt on it succeeds late. Is that payment **always** returned without being captured, also with automatic capture and for every method? How fast?
2. Two payments on one order are authorised at nearly the same moment. Can both be captured?
3. Does `payment_failed` or `payment_declined` ever rule out a later success? Does any other field?
4. Should a failed payment be tried again on the same order in Standard Checkout, also hours or days later and from another device? One page says one order per purchase, another says one order per payment.
5. Does a payment link always have its own order? Can one be made for an existing order?
6. Are submissions to the Buildathon still open, and until when?
