# Package 2: checklist for Razorpay Test Mode

**Question:** does Checkout really put another way to pay first, without losing one, and does everything else stay as it was?
**Prepared on 1 January 2027, not run, not approved.** Nobody has opened Checkout with these settings. No money moves in Test Mode, and no result here says anything about sales.

**Before it:** (1) the run of [`TEST-MODE-RUN.md`](../../../../docs/product/TEST-MODE-RUN.md) is finished and its evidence handed over; its clone is not used; (2) for part 2, 76 and packages 1 and 2 are merged; (3) the owner has said the sentence of
the part. Part 1 can come first and decides whether package 2 is built at all.

| Word | Meaning |
| --- | --- |
| **Documented** | Razorpay writes it ([settings](https://razorpay.com/docs/payments/payment-gateway/web-integration/standard/configure-payment-methods/understand-configuration.md), [how to pass them](https://razorpay.com/docs/payments/payment-gateway/web-integration/standard/configure-payment-methods/display-configuration.md)), read on 1 January 2027 |
| **Observe** | nobody knows. Write down what you see, also when it is something else |

## What is sent to Checkout

One more field in the options, for example after a failed card payment. `retry` stays `false`. **`hide` is not used.**

```json
{"config": {"display": {"sequence": ["upi", "netbanking", "wallet", "card"],
                        "preferences": {"show_default_blocks": true}}}}
```

The failed way goes last. The list holds only these four words. Documented: `sequence` orders the ways, and with `true` Razorpay's own list is shown as well. **Observe:** whether a way then appears twice, and where Razorpay's own suggestions stand.

## Part 1: look only. No payment is made

One order of Rs 100. Open Checkout, take the picture, close it. **Do not enter anything and do not press Pay.** A small local page is enough, like the one of `same_order_proof`; session A decides who writes it.

| # | Settings | Expected | Evidence | Passed when |
| --- | --- | --- | --- | --- |
| 1.1 | none, as today | the list of today | picture; **the ways in order, written down** | the list is complete: it is the measure for all others |
| 1.2 | card last | UPI first | the same, and the exact settings | card stands below every other of the four; **no way of 1.1 is missing** |
| 1.3 | UPI last | card or netbanking first | the same | as 1.2, for UPI |
| 1.4 | netbanking last | UPI or card first | the same | as 1.2, for netbanking |
| 1.5 | wallet last | UPI or card first | the same | as 1.2, for wallet |
| 1.6 | 1.2 on a screen 360 wide | the same order | picture | nothing cut off; the other ways are seen without searching |
| 1.7 | 1.2 with a way that the account does not have | that way is left out | picture, browser messages | Checkout opens, and all others are there |
| 1.8 | an unknown word in the list | it is ignored | picture, browser messages | Checkout opens with a complete list |
| 1.9 | 1.2 three times, each in a new private window | always the same | three lists | all three agree |

**Write down once:** date and time, commit, browser and version, and the ways that are switched on in the Dashboard. If the account has fewer than two ways, stop: nothing can be seen.

**At the end:** read the order once. It must say `created`, with 0 payments.

## Part 2: one way through the product

Only if part 1 passed. Our page, with the switches for hints and for package 2 on.

| # | Do | Expected | Evidence | Passed when |
| --- | --- | --- | --- | --- |
| 2.1 | Order X. Pay by card `4100 2800 0008 0001`, any date in the future, any CVV, then "Failure" | the payment fails. **Observe** the reason | event `payment.failed`, redacted | the reason is exactly `insufficient_funds`. **Else go to 2.7** |
| 2.2 | Open the address of X | `open`, "You can also pay in another way." | picture; stored hint and diagnosis | sentence and order fit: card is last |
| 2.3 | Press Pay | another way stands first | picture, exact settings | as 1.2 |
| 2.4 | Choose card all the same, and close the window before paying | card can be chosen | picture | the customer is free |
| 2.5 | Check again, Pay, netbanking, "Success" | paid on the **same** order | order and payments, read once; credit; receipt; delivery to the shop | 1 captured, 1 failed, same amount; one credit, one receipt, one delivery |
| 2.6 | Open the address again | "This order is paid" | picture | no Checkout |
| 2.7 | Order Y. UPI `failure@razorpay` | the payment fails. **Observe** the reason | event, redacted | if the reason is not one of our two clear ones: `wait`, no sentence, **no Checkout**. Then stop; nobody waits 24 hours for this |

**A likely trap:** Razorpay's page with test cards writes `insufficient_fund`, without "s"; our list and its page of reasons say `insufficient_funds`. If the event has the short word, the product rightly says `wait`. That is a finding to
report. **The list is not changed during the run.** If the first run has seen this card already, take its result and do not repeat 2.1 with another card.

Test Mode cannot show: cancelling UPI (Razorpay documents that it counts as success there), real apps, saved cards, or what Checkout suggests to a known customer.

## Result

| Seen | Decision |
| --- | --- |
| Part 1 passed in 1.2 to 1.9 | package 2 may be built, if the owner agrees |
| The order does not change, or not always | package 2 is dropped. The sentence of 76 stays |
| **A way is missing, or Checkout does not open** in any row | stop at once. Package 2 is not built in this form |
| A way appears twice | not passed. Show the picture to the owner |
| Checkout already puts another way first by itself after a failure | say so: package 2 adds little |
| Part 2: 2.2 to 2.6 passed | package 2 works in Test Mode. **Not** that it sells more |
| Part 2 ended at 2.7 | the way with advice was **not shown** |

One row that fails is a fail. It is written down and not repeated until it fits. A second look needs a new yes.

## Stop at once when

two payments are captured on one order; the key does not begin with `rzp_test_`; a picture would show a real card, number or name; a limit below is reached; or anything asks for a live account.

## Evidence

Folder `evidence/package-2/`, made by the run: `looks.json` (row, settings, ways in order, passed or not, what was seen), pictures, redacted events, order and payments with shortened IDs, and a short `README.md` with commit, date and every failed row.
No key, full ID, phone number, e-mail or address with a token. Look at each picture before it is committed. Label: **TEST MODE**.

## Limits, and the sentence of the owner

| | Part 1 | Part 2 |
| --- | --- | --- |
| orders | 1 | 2 |
| test payments | **0** | at most 3 |
| links, refunds, e-mail, SMS, model | 0 | 0 |
| requests of our programs | at most 5 | at most 500 (a limit, not a measurement) |

> Part 1: I approve one look at Razorpay Checkout in Test Mode as written in PACKAGE-2-TEST-MODE.md, part 1: one order, no payment, at most 5 requests.

> Part 2: I approve one run in Razorpay Test Mode as written in PACKAGE-2-TEST-MODE.md, part 2: at most 2 orders, 3 test payments and 500 requests. No live key, link, refund, e-mail, SMS or model.
