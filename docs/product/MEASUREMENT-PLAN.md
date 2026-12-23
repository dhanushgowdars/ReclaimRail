# Measurement plan (Stage 2)

Written on 22 December 2026, before the first measured run. It says how the four approaches are
compared. Results are in `apps/api/app/simulation/results/`, status is in `PROGRESS.md`.

**This is a simulation.** It uses no real customers and no Razorpay data, and it does not promise
income. It answers one question: with the same customers and the same luck, which way of handling
failed payments leaves the shop better off, and where does it go wrong?

## The four approaches

| Approach | What it does |
| --- | --- |
| Do nothing | sends nothing. Customers who come back by themselves still pay |
| Simple rules | a careful shop with a timer: waits, asks Razorpay whether the order is paid, sends one link per order, checks again and sends one reminder. Its waiting time is tuned too |
| Basic agent | a scripted stand-in for an agent that reacts to every failed payment: a link at once and up to two reminders, until that payment or its link is paid. No AI runs |
| ReclaimRail | the real Stage 1 services on PostgreSQL, with a simulated Razorpay behind them. AI is off |

Kept equal for all four: the purchases, the customers and their luck, the clock, what they can
see, and respect for customers who did not agree to be contacted. All three active approaches use
links that last 24 hours, and look links up after a lost answer instead of blindly making another.

## What each approach can see

Webhooks as they arrive, Razorpay's API, the shop's own consent record and an outage notice that
comes 15 minutes late. They cannot see whether a payment will succeed later, whether the customer
will come back, or how patient the customer is. A test proves it: changing only the hidden future
does not change any action taken before that future shows itself.

## Score

Main score: **money better than doing nothing**, purchase by purchase.

    money = price of a purchase that was paid and not returned
          - fee on every payment, including payments that are refunded
          - messages - person time - cost of complaints

A second payment for the same purchase is never income. It is refunded, and it costs money.
Payments that customers make without help are in the "do nothing" line, so nobody gets credit for
them.

Always shown next to it: double payments (all, and those caused by a recovery link), messages,
messages without permission, person tasks, customers who left before the first message, purchases
that did worse than with no action, and the main score re-weighted to rare unclear failures.

**What counts as a loss for ReclaimRail:** a lower main score than simple rules or the basic agent
on any purchase set, or any double payment caused by its own link. Both are reported as they are.

Every purchase stays in the totals, including those where an approach crashed or failed. Every
total is the sum of the saved cases, and `python -m app.simulation check` rebuilds them from the
saved logs.

## Purchases

| Set | Size | Use |
| --- | --- | --- |
| Build | 40, one seed | choosing waiting times. Open |
| Final | 120 for each of 3 seeds | task 2.6, once, after owner review. **Locked** |
| After AI | 120 for each of 3 seeds | after Stage 3. **Locked** |

Shares are dealt out exactly, so 40 purchases always contain rare situations. The final seeds are
written in the code but the code refuses to build those purchases.

## Tuning rule

1. Simple rules: waits of 5, 15, 30, 60, 180, 360, 720 and 1,440 minutes. The most money wins.
   Within 2% of the best, fewer messages win.
2. ReclaimRail: hold after an unclear failure of 1, 3, 6, 12, 24 or 48 hours, and a pause before
   opening a case of 1, 15 or 60 minutes. A setting that causes more double payments than today's
   product (24 hours, 1 minute) cannot win. Then the most money wins. Within 2% of the best, fewer
   double payments win, then the longer hold.
3. Nothing else is tuned. Then the settings, assumptions, seeds and measuring code are locked with
   one hash. A later change breaks the lock.

Forty purchases are few. The choice is a reasonable setting, not proof of the best one.

## Changes after the first run

No assumption, score, tuning rule or purchase changed after a result was seen. These did:

- The first run on the build purchases showed a ReclaimRail defect: a link existed, but its
  message had been cancelled, so the customer never heard of it. The product was fixed (DEC-061)
  and all 28 setups were run again. This helped ReclaimRail by one sale on that set.
- The network block now also holds when several runs overlap. All 28 setups were run again.
- Today's product settings (24 hours, 1 minute) are measured in task 2.6 next to the chosen ones.
  This was added before the lock, so the product as it is gets a result too (DEC-062).

## Amendment 1: consent and one reminder

Written on 22 December 2026, after the first lock and before any version below was run on new
purchases. The owner approved it. The first lock (`cc9b67555896`), its settings and its results
stay as they are and can still be checked.

**Why.** The product changed in two ways the simulated shop has to take part in: it reads the
customer's permission from the shop's order, and it can send one reminder.

**What changed in the measuring code.** Two files. `reclaimrail.py` writes the permission every
approach already reads into the simulated order, and runs the reminder service when asked to.
`runner.py` passes that setting on. The originals are kept in
`results/original-measuring-code/`. `python -m app.simulation check` proves that the originals
and the eight other files still give the first lock.

**What did not change.** Assumptions, scoring, purchases, luck, the simulated Razorpay, the other
approaches and the tuning rule. No waiting time was tuned again.

**Setups for the final purchases.**

| Setup | Hold | Pause | Reminder | Role |
| --- | --- | --- | --- | --- |
| Primary | 24 h | 1 min | on | the product default |
| Longer hold | 48 h | 1 min | on | separate candidate, chosen by the first tuning |
| No reminder | 24 h | 1 min | off | shows what the reminder adds |

Next to them: do nothing, simple rules (180 minutes) and the basic agent, unchanged.

**Rules for comparing.**

1. The primary setup stays the primary setup whatever the results are.
2. Every setup runs on all three final sets with the same customers and the same luck.
3. Every set is shown by itself, with the total. No set, purchase or failed run is left out.
4. "Better" is claimed only when the direction is the same in all three sets. Otherwise the result
   is called mixed.
5. A lower main score than simple rules or the basic agent on any set is a loss and is named first.
6. Double payments from a recovery link, messages without permission and messages after a payment
   are shown for every setup, also when they are zero.
7. Candidates are shown next to the primary setup, never in its place.
8. The final sets are run once. A defect found there is fixed and reported with both results.

**Development comparison.** The original product (commit `93d5136`) and the new one play the build
set and five new sets of 120 purchases (`development-2026-12-1` to `-5`). These seeds are not final
or after-AI seeds. One script runs both versions and one piece of code scores both.

**Development results.** Run on 23 December 2026, 640 purchases, 0 failed runs. Data:
`results/v2/development-results.json`. Simulation, not the final result and not income.

| Setup | Paid | Better than doing nothing | Double payments (from recovery) | Messages | Left annoyed | Complaints | Messages without permission / after payment | Person tasks | Person cost |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Do nothing | 208 | Rs 0 | 8 (0) | 0 | 0 | 8 | 0 / 0 | 8 | Rs 400 |
| Simple rules | 280 | Rs 206,790 | 12 (5) | 627 | 31 | 12 | 0 / 50 | 12 | Rs 600 |
| Basic agent | 314 | Rs 280,287 | 25 (18) | 1,186 | 81 | 25 | 0 / 225 | 25 | Rs 1,250 |
| Original, 24 h | 278 | Rs 154,124 | 9 (2) | 378 | 0 | 0 | 0 / 0 | 183 | Rs 2,460 |
| Original, 48 h | 273 | Rs 148,790 | 9 (2) | 378 | 0 | 0 | 0 / 0 | 183 | Rs 2,460 |
| New, 24 h, no reminder | 278 | Rs 154,695 | 9 (2) | 376 | 0 | 0 | 0 / 0 | 132 | Rs 1,890 |
| **New, 24 h, reminder (primary)** | 286 | Rs 181,432 | 9 (2) | 606 | 25 | 0 | 0 / 0 | 132 | Rs 1,890 |
| New, 48 h, reminder | 281 | Rs 176,096 | 9 (2) | 611 | 25 | 0 | 0 / 0 | 132 | Rs 1,890 |

Better than doing nothing, in Rs, set by set:

| Setup | Build | Dev 1 | Dev 2 | Dev 3 | Dev 4 | Dev 5 |
| --- | --- | --- | --- | --- | --- | --- |
| Simple rules | 15,851 | 23,347 | 26,974 | 37,075 | 58,736 | 44,807 |
| Basic agent | 15,795 | 35,488 | 28,506 | 49,324 | 95,044 | 56,130 |
| Original, 24 h | 15,706 | 36,137 | 17,018 | 7,953 | 57,698 | 19,612 |
| New, 24 h, reminder | 15,747 | 36,252 | 29,124 | 13,296 | 66,782 | 20,230 |

What this says, losses first:

- **The new version still loses to simple rules overall, by Rs 25,358**, and on three of six sets.
  It loses to the basic agent by Rs 98,855, and on four of six sets.
- Against simple rules the cause is the 24-hour hold after an unclear bank answer. Purchases with
  a clear failure went Rs 38,034 in our favour. Purchases with an unclear answer or an outage went
  Rs 63,396 against us: 17 sales there were made by simple rules and not by us, mostly because the
  customer had left before our first message. One of them was worth Rs 24,203.
- Simple rules paid for that with 50 messages to people who had already paid and 5 double payments
  caused by recovery. We caused 2, both after a clear failure that turned out paid hours later,
  when our link had already been used. The basic agent caused 18.
- The reminder added Rs 26,737 and 8 sales over the same version without it. Almost all of it
  comes from three sets; on two sets it cost Rs 4 and Rs 10. It sent 230 more messages and 25
  customers left annoyed.
- 48 hours was worse than or equal to 24 on every set.
- Not making links for customers we may not contact removed 52 pointless person tasks (48 approvals
  and 4 link checks) and 150 links, and cost no sale. Of the 109 approvals left, 91 are ordinary
  amounts after an unclear bank answer or an outage. They stay, because they protect money.
- Unclear failures are 35% of these purchases on purpose. Re-weighted to 4%, the figure planned
  before any run, the new version beats simple rules on five of six sets and the basic agent on
  three of six.

Nothing was tuned on these results.

## Experiment "timing" (Stage 2.5c): how long to wait after an uncertain failure

Approved by the owner as a study on new development purchases. Written and locked on
2026-12-23, before any of these purchases had been played
(`results/timing/declared.json`, `experiments.py`). It changes neither lock, no assumption
and not the product, which keeps 24 hours.

Purchases: ten new sets of 120, `timing-2026-12-01` to `-10`. No final, after-AI or earlier
development purchase is used.

| Policy | After a timeout or bank error | After "bank not available" | Highest chance that the payment still succeeds after the hold |
| --- | --- | --- | --- |
| Current: 24 h | 24 h | 24 h | 2.6% |
| Longer: 48 h | 48 h | 48 h | 1.0% |
| Shorter for all: 6 h | 6 h | 6 h | 9.7% |
| By reason | 24 h | 10 h | 2.6% |
| Current without reminder | 24 h | 24 h | 2.6% |

The idea behind "by reason": wait until the remaining risk is the same, not until the same
hour. With "bank not available" the request usually never reached the bank, so fewer payments
succeed late (15% against 35%, both assumptions). After 10 hours the remaining chance is 2.5%,
no higher than the 2.6% accepted today after 24 hours. "Shorter for all" is played to show what
the hold costs and protects. It breaks the risk limit by calculation and cannot be chosen.
Consent, approval after an uncertain failure, the message limit and link withdrawal are the same in
every policy. Nothing else visible in a failed payment tells the two apart: repeated reads of
Razorpay say "failed" until the moment they do not.

Rules, fixed before the first run:

1. All policies and the three rivals play the same sets with the same customers and luck, once.
2. Out for safety: more recovery-caused double payments than the current policy, one message
   without permission or after a payment, a broken product rule, or a remaining late-success
   chance above 2.7% for any reason. Money cannot make up for this.
3. Better only when above the current policy in total, in at least 7 of 10 sets with at most 2
   below, and still in total without its three largest gains.
4. Anything else is "no proven gain", and 24 hours stay. A winner is only a proposal until real
   Razorpay evidence supports the assumed chances.

### A question about reminders, written before any result was read

On the old development sets 81 reminders after uncertain failures brought no sale and annoyed 9
customers. All 8 extra sales came from the 149 reminders after clear failures. That is a pattern
found by looking, so it proves nothing yet. The new sets test it: "current" against "current
without reminder", split by clear and uncertain failure. If reminders after uncertain failures earn
nothing there either, leaving them out becomes a proposal. It is not a policy in this experiment.

### Result, 23 December 2026

All 80 runs were played once, with no broken product rule. **24 hours stay.** 48 hours: Rs 40,154
less. 6 hours: Rs 48,472 more, but above the risk limit. By reason: Rs 16,598 more in only 4 of 10
sets, not proven. By the letter of rule 2 every policy is out, the current one too, because each
sent 3 messages just after a payment on an order the shop had not reported yet. The rule was too
strict; it was not changed after the result (DEC-076). The reminder question: 4 sales after
uncertain failures, so the idea was wrong and the reminder stays. Details:
[`RECOVERY-INVESTIGATION-2.5C.md`](RECOVERY-INVESTIGATION-2.5C.md).

## Experiment "diagnosis" (Stage 2.5c)

Plays the known development purchases again with one delay removed at a time: no hold, a person who
answers at once, and both. It explains the gap to the rivals. No setting is ever taken from it.

Result: no hold Rs +61,980, a person who answers at once +22,146, both +93,924. The links then cause
3, 2 and 6 double payments, against 2.

## Assumptions

Behaviour numbers are judgements unless a source is named. Sources, read on 22 December 2026:
Razorpay on [late authorization](https://razorpay.com/docs/payments/payments/late-authorisation),
[webhooks](https://razorpay.com/docs/webhooks/best-practices),
[pricing](https://razorpay.com/pricing) and
[refunds](https://razorpay.com/docs/payments/refunds/normal/); its blog on
[retries](https://razorpay.com/blog/payment-success-rate-optimization-india/); reported NPCI
[decline rates for October 2026](https://techenclave.com/news/items/upi-technical-failure-rate-at-the-20-biggest-payer-banks-nearly-doubled-in-october).

| Name | Value | Meaning | Source |
| --- | --- | --- | --- |
| `clear_failure_share` | 65% | failures where no money moved (wrong PIN, low balance, declined) | assumption |
| `uncertain_failure_share` | 25% | failures with no clear answer from the bank | assumption, set high on purpose: NPCI figures reported for October 2026 put technical declines near 4% of all UPI declines, too few to study. Results are also shown re-weighted to 4% |
| `outage_failure_share` | 10% | failures during one bank or UPI outage | assumption |
| `outage_minutes` | 120 to 240 | length of the outage | assumption |
| `outage_noticed_after_minutes` | 15 | time until the outage is noticed or cleared | assumption |
| `clear_late_success` | 1% | clear failures that turn out paid after all | assumption |
| `uncertain_late_success` | 35% | uncertain failures that succeed later | assumption |
| `outage_late_success` | 15% | outage failures that succeed later | assumption |
| `late_success_delay` | 50%: 2 to 30; 30%: 30 to 360; 15%: 360 to 1440; 5%: 1440 to 4320 | minutes until a late success | Razorpay docs: it keeps asking the bank for up to 3 days. The shares are an assumption |
| `pays_again_unasked` | 35% | customers who come back and try again without any message | assumption; Razorpay's blog says automated retries recover 15-20% of failures |
| `own_retry_delay` | 60%: 1 to 10; 25%: 10 to 120; 15%: 120 to 1440 | minutes until that own retry | assumption |
| `own_retry_succeeds` | 80% | own retries that go through | assumption |
| `own_retry_new_order` | 30% | own retries that start a new Razorpay order | assumption |
| `patience` | 25%: 15 to 60; 30%: 60 to 360; 25%: 360 to 1440; 20%: 1440 to 7200 | minutes until the customer no longer wants the purchase | assumption |
| `contact_allowed` | 75% | customers who agreed to be contacted | assumption |
| `responds_to_message` | 35%, 15%, 8% | chance to open the link after the 1st, 2nd and 3rd message | assumption |
| `response_delay` | 50%: 1 to 15; 30%: 15 to 120; 20%: 120 to 720 | minutes from message to opening it | assumption |
| `extra_message_annoys` | 10% | chance that each message after the first makes the customer leave | assumption |
| `link_payment_fails` | 10% | link payments that fail | assumption |
| `link_payment_fails_in_outage` | 40% | the same during an outage of the customer's method (other methods still work) | assumption |
| `link_payment_retried` | 50% | failed link payments tried once more | assumption |
| `pays_twice_after_own_payment` | 10% | customers who paid themselves, open the link anyway and pay again | assumption |
| `pays_twice_unaware` | 60% | the same when the first payment succeeded late, less than 2 hours ago | assumption |
| `pays_twice_informed` | 25% | the same when it succeeded late, more than 2 hours ago | assumption |
| `returns_purchase` | 5% | paid purchases later returned and refunded | assumption |
| `return_delay` | 1440 to 5760 | minutes until that refund | assumption |
| `webhook_delay` | 90%: 0.02 to 0.5; 8%: 1 to 30; 2%: 60 to 360 | minutes until a webhook arrives, so some arrive in the wrong order | Razorpay docs: delivery is repeated for 24 hours and order is not promised. The shares are an assumption |
| `webhook_repeated` | 10% | webhooks delivered twice | Razorpay docs say it happens; the share is an assumption |
| `create_answer_lost` | 5% | new links whose confirmation never arrives | assumption |
| `create_request_lost` | 3% | link requests that never reach Razorpay | assumption |
| `search_blind_minutes` | 5 | time a link with a lost answer cannot be found | assumption |
| `crash_after_create` | 3% | new links after which our own process dies | assumption |
| `crash_minutes` | 10 | time until the process runs again | assumption |
| `message_fails` | 2% | messages Razorpay refuses to send | assumption |
| `payment_fee` | 2.36% | fee on every payment, also on one that is refunded | Razorpay pricing: 2% plus 18% GST; docs: fee and GST are not returned on a refund |
| `message_cost_minor` | 25 | one SMS, in paise | assumption |
| `person_cost_minor_per_minute` | 500 | a support person's time (Rs 300 an hour) | assumption |
| `approval_minutes` | 2 | person time for one approval | assumption |
| `check_minutes` | 5 | person time for one unclear link or stuck case | assumption |
| `double_payment_minutes` | 10 | person time to refund a reported double payment | assumption |
| `complaint_cost_minor` | 15,000 | extra cost when the customer has to complain about a double payment | assumption |
| `complaint_delay` | 1440 to 4320 | minutes until that complaint | assumption |
| `working_hours` | 9 to 21 | hours when a person answers (India time) | assumption |
| `person_answers` | 5 to 40 | minutes until a person acts | assumption |

Price groups (assumption): 45% Rs 200 to 999, 35% Rs 1,000 to 2,999, 14% Rs 3,000 to 9,999 and
6% Rs 10,000 to 25,000. Methods (assumption): UPI 70%, card 20%, netbanking 10%.

## Known simplifications

- One shop that writes its purchase number on every order, so orders can be grouped (DEC-052).
- The original ReclaimRail sends one message and never a reminder. Since Amendment 1 it may send one
  reminder. Simple rules send one reminder, the basic agent up to two.
- One outage, one currency, messages by SMS only, no quiet hours at night for first messages. The
  reminder keeps to 9:00 to 21:00.
- Razorpay copies a link's notes to the payment made on it. Test Mode has not confirmed this.
- A second late payment on an already paid order counts as a double payment in every approach.
- The original product could not store consent outside the Payment Lab, so the simulation handed it
  the record the other approaches read (DEC-060). Since Amendment 1 it reads the shop's order note.
  A customer never says "stop" in the simulation; stops are covered by tests only.
- All failures happen on the first day and are followed for five more. Every approach acts after
  each webhook and every 5 minutes, and from hour 30 every 15 minutes.
