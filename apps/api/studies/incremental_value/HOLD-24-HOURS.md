# Can an unclear failure be resolved before 24 hours?

Session C, 1 January 2027. A feasibility check for AR-07 and EFF-06. It changes no rule, setting or product code. Nothing was simulated and Razorpay's API was not called; only its public pages were read.

## 1. Verdict

| Question | Verdict |
| --- | --- |
| Can we prove early that the first payment will **never** succeed? | **NO-GO**, for every unclear failure. No documented state, reason or field says so |
| Can a payment **link** or a **new order** go out earlier? | **NO-GO.** A late first payment would then be a second paid order, and we would have to return it |
| Can the **original order** be opened earlier, without that proof? | **NO-GO today. Possible later, in Test Mode only,** for two groups (A and B). It is no proof about the first payment. It relies on Razorpay keeping only one payment of an order |

**Recommendation: keep the 24 hours everywhere, and send Razorpay the letter in section 7.** Nothing we can do inside the project today answers the question: Test Mode cannot produce a real late success [7], and our own reads cannot see one coming.

**What it could bring is small at first.** In the saved simulation the two groups hold 9 of the 38 sales that the earlier rule wins over today's.

## 2. Why no evidence proves the end early

Razorpay's pages, read on 1 January 2027:

| Evidence we could use | What it proves | What it does not prove |
| --- | --- | --- |
| Payment reads `failed` | the attempt is not paid **now** | the end: "If the bank confirms late, it moves to `authorized`" [1] |
| Order reads `attempted`, nothing paid | nothing is captured **now** | the end: "It can still be paid" [1] |
| Ten minutes passed | Razorpay stopped waiting for the customer | the end: it then asks the bank "at various intervals for 3 days" [2] |
| We ask again after 15 minutes, 1, 6 or 24 hours | that nothing arrived until then | that nothing will arrive. **24 hours prove it no more than 1 hour does**; they only leave fewer late payments |
| Three days passed | Razorpay stops asking [2]; later payments are returned [3] | it is the only documented end, and it is **later**, not earlier. Another page says 5 days [4] |
| `payment_cancelled` by the customer | the customer left | that no money moved: closing the window or pressing back **after the one-time code** is a listed cause of late success [2]. For UPI the text says "You may have cancelled the payment **or there was a delay in response** from the UPI app" [5] |
| `authentication_failed` | the check did not finish | the same: it also covers a closed browser [6] |
| An exact refusal, such as `card_declined` | the bank answered, and late success is about banks that do **not** answer [2] | no page says that such a payment is final. **The best candidate, still unconfirmed** |
| The reason alone | little | the same reason appears at different steps. `payment_risk_check_failed` is a refusal at one step and "Any amount deducted will be refunded" at another [5] |
| A bank outage is over | the bank works again | anything about this payment |

Razorpay's advice fits this: keep the order open after a failure "and accept a later success on it" [7].

**Good news can come early, and already does.** When a read shows the first payment or another one as authorised or paid, the wait ends with "do not ask". That is built: every read at 10 minutes, 1, 6 and 24 hours, and before every message.

**An open point about today's two clear reasons.** No page calls `insufficient_funds` or `incorrect_pin` final either. Our rule 30 treats them as over by our own judgement, and never as "not debited". I propose no change; the letter asks.

## 3. What could make an earlier opening safe enough

Not proof about the first payment, but a limit on the damage. Three pages say the same about an order that is already paid:

- "No further payment requests are allowed once the order moves to the `paid` state." An earlier attempt that is authorised later "is auto-refunded" [8].
- The return of a duplicate payment on a paid order is triggered "Immediately" [9], at normal speed: 5 to 7 working days.
- "If one of the payments is successful and another attempt gets Late Authorised, the late authorised payment is refunded immediately" [10].

So on **one** order the shop should never keep two payments. This is stronger than what `SAME-ORDER-PROOF.md` had, and answers most of its question 1. What we saw ourselves is less (TEST MODE): a failed order was paid later (orders a and b), and a second payment was refused once while one was authorised (order c). **Nobody here has seen a real late success being returned.**

**It protects only the original order.** A link or a new order is another order, and captured payments are "never auto-refunded" [9].

## 4. Which cases could qualify

Counts are SIMULATION: saved logs, invented customers, 3,600 checkouts. 1,089 failures are unclear today; 882 of these customers need help. "Late" comes from **our own assumption** about late payments. It is no evidence about real banks.

| Group and unclear failure | Customers | Late | Need help | Bought: today | Bought: earlier rule | Bought: fast reminder |
| --- | --- | --- | --- | --- | --- | --- |
| A | 221 | 2 | 199 | 6 | 11 | 11 |
| B | 233 | 1 | 197 | 4 | 8 | 8 |
| C | 163 | 1 | 122 | 1 | 13 | 14 |
| D | 227 | 2 | 183 | 5 | 13 | 13 |
| E | 245 | 27 | 181 | 8 | 17 | 19 |
| **All** | **1,089** | **33** | **882** | **24** | **62** | **65** |

The "earlier rule" also asked a person less often, so its gain is not the work of the shorter wait alone. It opened the original order after 15 minutes for every group.

| Group | Reasons | Could it qualify? | What is missing |
| --- | --- | --- | --- |
| **A. An exact "no"** | `card_declined`, `card_expired`, `debit_instrument_blocked`, `incorrect_cvv`, `incorrect_otp`, `payment_risk_check_failed`, `transaction_daily_limit_exceeded`, `transaction_frequency_limit_exceeded`, `transaction_on_vpa_restricted`, `user_not_registered_for_netbanking` | **First candidate**, original order only. The only group, with B, that might even become "over" one day | Letter, questions 1 to 3. Source **and** step must be there and name a refusal. Not with the source `gateway` or `beneficiary_bank`, nor at a step after the debit request |
| **B. "Declined", and we know by whom** | `payment_declined` with source `customer` or `issuer_bank` | **Second candidate**, same limits | the same, and Test Mode must show how the source is filled: M1 returned `bank`, which the error index names only for `card_restricted` [5] |
| **C. The customer stopped** | `payment_cancelled`, `authentication_failed` | **Not now**, although it holds the most sales. Leaving after the code is a listed cause of late success | real numbers on how often such a payment succeeds late. An answer "it depends on the step" would allow only the named step |
| **D. Vague** | `payment_failed` or `payment_declined` without a useful source | **No.** We do not know what happened | nothing we can ask for; the error must carry its source |
| **E. No answer, or a technical error** | `payment_timed_out`, `bank_not_available`, `gateway_technical_error`, and vague ones with source `gateway` | **No, and it should stay so.** This is where late success comes from. Razorpay's own texts often say "Any amount deducted will be refunded" | – |
| **Not in the saved logs** | `collect_request_pending`, `payment_pending`, `payment_risk_check_pending`, `deemed_transaction`, `capture_failed`, `verification_failed`, and every new or missing reason | **Never by reason.** Something may still be running, or money may have moved | – |

The groups follow Razorpay's texts. I had seen counts by reason before I fixed them, so the sales per group are a description and not a test.

**Two surprises:**

- Cancelled and vague failures hold 20 of the 38 extra sales (C 12, D 8), and they are not candidates. A and B together add 9. **A safe exception would close about a quarter of this gap, not all of it.**
- In group E the earlier rule gains 9, where a second debit is most likely. That part should be given up knowingly.

## 5. What would have to be true at every opening

All of it, or the 24 hours stay. "Built" means the code checks it today, when a page opens or a message leaves.

| # | Condition | State |
| --- | --- | --- |
| 1 | The address is for the original order; no link and no new order was ever made for this purchase | partly built: refused while a link is active |
| 2 | **Every failed attempt lies on this one order.** A late success on an older order would be a second paid order | **missing.** Today it is enough that the newest order is used and all known payments are failed |
| 3 | A read at most 10 seconds old: order not paid, full amount open, every payment `failed`, none that we do not know | built (`pre_contact_check.py`) |
| 4 | At least 15 minutes since the **last** attempt: Razorpay needs about 10 to mark a silent payment failed [2] and advises to check open orders after 15 [7] | missing |
| 5 | Every failure of the purchase is in group A or B, with source and step. One other failure keeps the 24 hours | missing. The reason can only make us **stricter**; the opening rests on the read (`DEC-200`) |
| 6 | The account captures automatically, and does not use Direct Settlement, which captures "irrespective of the configuration" [3]. No bank transfer | missing; the shop must say so |
| 7 | The page tells the customer: if the first payment still goes through, one of the two comes back, usually in 5 to 7 working days | missing; words need approval |
| 8 | A late first payment and its return are noticed, and counted as "debited twice for a while" | partly built; depends on the refund events (T-135, T-190) |
| 9 | A person's yes, as rule 30 asks, until the owner changes that rule | built |

## 6. What stays unsafe even then

1. **The customer can be debited twice for days.** The limit protects the shop's books, not the customer's account.
2. **Two payments approved at nearly the same moment.** The pages describe a paid order. Nobody says what happens when both are approved before either is captured.
3. **Orders we do not know.** If the shop makes a new order and does not tell us, no read shows it.
4. **How often it would happen is unknown.** "Less than 0.5%" [2] is of **all** payments. Among failed ones the share is higher, and nobody publishes it by reason.
5. **Test Mode proves only the mechanics.** "Real late authorisations cannot be simulated" [7]. A good run is no permission for real money.

**Checked and rejected: shorter automatic capture on the original order.** It can be limited to 12 minutes [3], so a late payment would not be captured by itself, and a link could then be safer. But the shop must set it **before** the first payment, it gives up late payments that would have been good sales, Direct Settlement ignores it, and somebody must decide about each late payment. That is a new money action. Not worth it now.

## 7. The one action: a letter to Razorpay

**Ready to send by the owner. Not sent.** It replaces questions 1, 2, 3, 9 and 10 of `SAME-ORDER-PROOF.md` for this purpose.

> Subject: Late authorisation and retries on the same order (Standard Checkout, India)
>
> We let customers retry a failed payment on the **same** order. Your pages say that a failed payment can be authorised up to 3 days later, and that a payment authorised late on a paid order is refunded automatically. Please confirm for live payments:
>
> 1. Order paid by a second attempt, first attempt authorised later: is the first payment **always** refunded without being captured? For cards, UPI, netbanking and wallets, with automatic capture, and with Direct Settlement? How soon does the refund start?
> 2. Two attempts on one order are authorised at nearly the same time, before either is captured. Can both be captured? If not, what happens to the second?
> 3. Is there any combination of `error_reason`, `error_source` and `error_step` after which a payment can **never** be authorised later? For example `card_declined` from `issuer_bank` at `payment_authorization`, `insufficient_funds`, `incorrect_pin`, or `payment_cancelled` by the customer. If so, please name them.
> 4. Does the list of an order's payments always show an attempt that is still running? If not, how long can one be missing?
>
> If you can share it: how is late authorisation split by error reason?

**What each answer means, fixed before we ask:**

| Answer | Decision |
| --- | --- |
| No answer, or only links to the public pages | **No-go stays.** 24 hours everywhere. EFF-06 is reported as not reachable, as its own text asks |
| 1 or 2: "both can be captured", or "it depends", without a clear list | **No-go stays**, also for the original order |
| 1, 2 and 4 clearly good, 3 "no such combination" | The owner may decide about a **Test Mode only** opening for A and B under all of section 5. The first payment is still not "over", so **EFF-06 stays not reachable**; this would be a different gate |
| 3 names exact combinations | Only those become candidates for "over". Each needs its own decision and a change of rule 30. Links could then follow, for these combinations only |

Nothing is built before an answer is there and the owner has decided.

## 8. For session A

No change is asked for now. If the owner agrees, these entries would fit: this verdict beside AR-07 and EFF-06 (documented: `failed` and `attempted` are never final); the letter in `SAME-ORDER-PROOF.md`; condition 2 of section 5 as a requirement of any early opening.

## Sources

Razorpay's public pages under `https://razorpay.com/docs/`, read on 1 January 2027:

1. `payments/payment-gateway/s2s-integration/test-s2s/best-practices/order-payment-relationship`
2. `payments/payments/late-authorisation`
3. `payments/payments/capture-settings`
4. `payments/payments/capture-settings/api`
5. `payments/payment-gateway/s2s-integration/test-s2s/error-index`
6. `errors/payments/cards`
7. `payments/payment-gateway/s2s-integration/test-s2s/best-practices/payment-states-and-late-authorisation`
8. `payments/orders`
9. `payments/refunds/auto-refunds`
10. `payments/payments/late-authorisation/handle`

Pages 1, 5 and 7 are written for server-to-server payments. We use Standard Checkout; the letter names it for that reason.

Ours: `app/domain/payments/failures.py`, `app/services/pre_contact_check.py`, `app/services/original_order_service.py`, `docs/product/SAME-ORDER-PROOF.md` with its raw events, and the saved logs of `studies/commercial_effect`. Counts: `python -m studies.incremental_value.hold`.
