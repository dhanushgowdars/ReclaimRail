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

## Amendment 2: more caution, one fresh check, no shared settings (Stage 2.5d)

Written on 23 December 2026, **before** any of the code below was changed and before any new run.
Approved by the owner (`DEC-080`). The locks `cc9b67555896` and `613d6b60ad74`, the declarations
`7c4095e9efa6` and `13dee371460d`, and every saved result stay as they are and can still be checked.
This amendment does **not** renew the final lock and opens no protected purchase.

**Why.**

1. An unrecognised or missing failure reason counts as clear today. It must mean caution.
2. `payment_declined` and `payment_failed` do not say whether money moved.
3. Before the first message only stored facts are read. Razorpay is asked only before a reminder.
4. The simulation changes product rules for the whole process while it plays.

**What does not change.** Purchases, luck, assumptions, the simulated Razorpay, scoring, the other
approaches, the tuning rule, and the primary setup: 24 hours, 1 minute, one reminder. The primary score
stays the primary score.

| File | In the lock? | Change | Expected difference in a run |
| --- | --- | --- | --- |
| `domain/payments/failures.py` | product | three classes and an unchangeable `FailurePolicy` | per option A, B or C below; none for the other seven reasons the simulator uses |
| `services/pre_contact_check.py` (new) | product | one fresh check of the link and all known orders | as in the next row |
| `services/recovery_message_executor.py`, `recovery_message_batch.py`, `recovery_reminder_service.py`, `workers/recovery_message_worker.py` | product | both messages use it, with a real clock | a payment on a known order whose notice is late stops the first message |
| `services/recovery_limits.py`, `recovery_purchase_view.py`, `domain/recovery/models.py`, `planner.py` | product | read the policy of their own session; show the class | none |
| `services/payment_lab_live_run_service.py` and the API and web labels | product | wording and `decision_source` | none |
| `simulation/reclaimrail.py` | **yes** | passes the policy explicitly, gives the check its providers, can add `error_source` to a notice | as above |
| the nine other measuring files | **yes** | none | none |
| `simulation/amendments.py`, `experiments.py`, `resumable.py`, `breakdown.py`; new `fingerprints.py`, `secondary.py` | no | archive, explicit policy, folder lock, wider fingerprint, extra reports | none |

All ten measuring files as they were are kept in `results/amended-measuring-code/`.

**Tests.** Every known and unknown reason with each code and method; no failure may be treated less
carefully than before; overlapping runs with different policies equal separate runs; timeouts, incomplete
or old answers, a payment or a stop during the check, two workers, a crash at each step; the old locks
still check; each new rule is broken on purpose in a separate copy and must be noticed.

### Experiment "classification", declared before its first run

**Question.** What should happen after `payment_declined` and `payment_failed` (with `BAD_REQUEST_ERROR`)?

| Option | Treatment |
| --- | --- |
| A. As before | no wait |
| B. Caution | like an unknown failure: 24 hours, then a person decides |
| C. Evidence | no wait only when a **card** payment came with `BAD_REQUEST_ERROR` and Razorpay names who refused: `customer`, or `issuer_bank` for `payment_declined`. Anything missing, new or contradictory is treated as in B |

The simulator does not say who refused, and we have no real payload to learn it from. Without that field C is
exactly B, which a test proves. So C is played once under its most favourable assumption: every card failure
names the issuing bank. Its real value lies between B and that run.

**Purchases.** The ten known development sets `timing-2026-12-01` to `-10`. The rivals and the product before
this amendment are not played again: their saved runs are used, because nothing that affects them changes.
Known sets explain a change well. They do not prove that it is better on new customers.

**Safety criteria, in this order. Money cannot make up for any of them.**

1. A generic reason or code alone never allows an immediate link. (This rules A out as the product default,
   whatever it earns. A is played to show the price of the choice.)
2. An option that relies on a Razorpay field may become the default only after real Test Mode payloads have shown
   how that field is filled.
3. No more double payments caused by recovery than the product before (1 on these sets).
4. No message without permission, no broken product rule, and no message after a payment that was already known,
   or that a fresh read of a known order would have shown.
5. The strict count of messages after a payment is reported as before. It may not rise above 3, and it is not
   called satisfied while it is above 0.

Among the options that pass, the more careful one is the default. The result in money is reported, not used to choose.

**Primary measure:** better than doing nothing, unchanged. **Next to it:** the five safety counts above.

**Secondary reports**, computed from saved logs and never used to rank: money against harm; the result for other
prices of a double payment (Rs 0 to 10,000) and of a message after payment (Rs 0 to 500); break-even prices; every
set, its median and a paired bootstrap; without amounts of Rs 10,000 or more; the person's work.

**Messages after a payment** get one of three groups. The group never changes the strict count.

| Group | Meaning |
| --- | --- |
| Known paid before communication | the notice of the payment had reached us |
| Discoverable before communication | not yet reported, but the paid order was already known to us, so a fresh read shows it |
| Unobservable at communication time | the paid order itself had not been reported to us |

### Result of the experiment "classification"

30 runs, 1,200 known development purchases, simulation. Saved in `results/classification/`. A broken product
rule: 0 in every run. Money is the primary measure of this plan.

| Approach | Paid | Better than doing nothing | Double payments caused | Messages | After payment: known / discoverable / unobservable | Person tasks |
| --- | --- | --- | --- | --- | --- | --- |
| Do nothing | 396 | Rs 0 | 0 | 0 | 0 / 0 / 0 | 26 |
| Simple rules, 180 minutes | 517 | Rs 364,559 | 5 | 1,285 | 134 / 1 / 1 | 31 |
| Basic agent | 599 | Rs 612,032 | 31 | 2,427 | 499 / 2 / 0 | 56 |
| ReclaimRail before this amendment | 534 | Rs 401,848 | 1 | 1,208 | 0 / 0 / 3 | 302 |
| A. As before | 534 | Rs 401,848 | 1 | 1,208 | 0 / 0 / 3 | 302 |
| **B. Caution (the product now)** | 477 | **Rs 240,199** | 1 | 1,171 | 0 / 0 / 2 | 499 |
| C. Evidence, best case | 482 | Rs 268,997 | 1 | 1,173 | 0 / 0 / 2 | 480 |

**Losses first.**

- **B earns Rs 161,649 less than before** (Rs 401,848 to Rs 240,199, paid purchases 534 to 477), Rs 16,165 per set (95% range -21,794 to -10,155), worse in 10 of 10 sets.
- **B is now behind the simple rules** by Rs 12,436 per set (95% range -24,290 to -352; its upper end depends on the random start, see "Final evaluation"), better in 2 of 10 sets. Before,
  ReclaimRail was ahead by Rs 3,729 per set, with no clear difference (-6,686 to 15,040).
- B is Rs 37,183 per set behind the basic agent, worse in 10 of 10 sets.
- Work for a person grows from 302 to 499 tasks. 360 of the 434 approvals come after the customer has left.
- **B did not avoid a single double payment on these purchases.** It had 1 before and 1 now. The benefit of
  caution here is a rule we can defend, not a measured saving.
- 53 customers were annoyed by a message, before 44. The likely reason is that later messages find more people who no longer want one.

**What is gained.** Against simple rules: 4 fewer double payments and 134 fewer messages after a payment. For B to break
even with them, one avoided double payment must be worth Rs 31,090, or one avoided message Rs 928. We do not claim such a price.
Against the basic agent the two prices are Rs 12,394 and Rs 745.

**Where the money went.** Every purchase was compared with its own old run.

| First failure | Purchases that went differently | Sales | Change in money |
| --- | --- | --- | --- |
| `payment_declined` | 146 | -31 | Rs -120,699 |
| `payment_failed` | 143 | -24 | Rs -40,345 |
| Another reason, then a vague failure on the next try | 34 | -2 | Rs -605 |
| Another simulated time for a worker restart or round | 64 | 0 | Rs 0.50 |
| Unchanged | 813 | 0 | Rs 0 |

**The other safety changes cost nothing here.** A has the fresh check and everything else, but the old treatment of vague
failures. 1,199 of 1,200 purchases went exactly as before; the last one differs only by the time of a restart.

**C** recovers Rs 28,798 of the loss, all from cards, and only if every card failure names the bank. It stays behind the
simple rules too (Rs 9,556 per set; range -20,573 to 1,614). It is not the default, because no real payload has shown the field.

**By the rules written before the run, B is the default.** A fails rule 1, C fails rule 2. Money did not decide. The
owner keeps B as a **provisional** safety baseline (`DEC-087`). This sample does not show that B is commercially better,
and it does not prove that B is safer. C stays an experimental candidate that needs actual provider evidence.

**The three messages after a payment are not solved.** The strict count is now 2 of 1,171. The third case (set 02, purchase 86)
is gone only because it failed with `payment_failed` and now waits. The other two follow clear reasons
(`insufficient_funds`, `incorrect_pin`): the customer paid on a new order that nobody had reported to us. The fresh
check cannot see it and would have stopped none of the three. The rule "no message after a payment" is **not fully met**.

**High amounts.** Without purchases of Rs 10,000 or more, B is Rs 100,093 below the product before and Rs 92,655 below the simple rules.

| One double payment costs (extra) | Simple rules | Basic agent | Before | B now |
| --- | --- | --- | --- | --- |
| Rs 0 | 1,359,823 | 1,607,295 | 1,397,112 | 1,235,463 |
| Rs 500 | 1,357,323 | 1,591,795 | 1,396,612 | 1,234,963 |
| Rs 1,000 | 1,354,823 | 1,576,295 | 1,396,112 | 1,234,463 |
| Rs 2,500 | 1,347,323 | 1,529,795 | 1,394,612 | 1,232,963 |
| Rs 5,000 | 1,334,823 | 1,452,295 | 1,392,112 | 1,230,463 |
| Rs 10,000 | 1,309,823 | 1,297,295 | 1,387,112 | 1,225,463 |

Total money in rupees, with no price for a message. No price up to Rs 10,000 puts B ahead of the simple rules.

**What this does not show.** These sets were known, so they explain the change and prove nothing about new customers.
The rate of late success (1% after a vague failure) is our assumption. If it is higher in reality, caution is worth more.
Every setting besides the failure rule is unchanged, and no setting was tuned afterwards.

**More files changed than the table above announced:** `recovery_action_executor.py` (a new failure during a claim
postpones instead of stopping), `recovery_case_detail_service.py`, new `decision_source.py`, `core/config.py`,
`integrations/razorpay/references.py` (wording), three API routes. `recovery_message_batch.py` also got a small
correction: two workers at the same case no longer stop a whole round. Option A shows that none changed a sale.

### Final evaluation: the exact plan

**Status: locked on 24 December 2026, approved by the owner.** Lock `388d31049982`, saved in `app/simulation/results/final/lock.json`. The
round is 35,161,012, published on 26 December 2026 at 12:00 UTC (17:30 IST). The lock must be public on GitHub before 25 December,
12:00 UTC. No random number was drawn, no final seed exists, no final or after-AI purchase was built. The rules are code: `simulation/final.py` and `simulation/randomness.py`. The lock stores them word for word.

**Three approvals, one after another:** (1) save, commit and push the lock, (2) draw the random number after its round
is published, (3) open the purchases and run 2.6. The program refuses each step until the one before it is saved.

#### What is compared

20 new sets of 120 purchases, 2,400 in all. Six setups play each set, so 120 runs:

| Setup | Role |
| --- | --- |
| ReclaimRail, option B (24 h, 1 minute, one reminder, vague reasons wait) | **primary** |
| Simple rules, 180 minutes | **primary rival** |
| Basic agent; do nothing | secondary claims |
| Option B with 48 h; option B without a reminder | shown only, never in place of the primary |

Options A and C are not played. All setups meet the same customers and events, and none can read a hidden fact.

#### The primary result

- **Endpoint:** simulated money kept after returns, fees, messages, person time and complaints (`net_minor`), summed over
  a set. For each set: option B minus simple rules.
- **Unit:** the set. Purchases of one set share an outage and a person on duty, so there are 20 values, not 2,400.
- **Range:** average ± 2.093024 × standard deviation ÷ √20 (paired Student t, two-sided 95%, 19 degrees of freedom).

| Range | What we say |
| --- | --- |
| all above zero | better in simulated money |
| all below zero | worse in simulated money |
| contains zero | no clear difference shown. This does **not** mean equal |

None of these says that ReclaimRail is the better product, or that real shops would see the same. The range covers the luck of the
draw inside this simulator, not whether its assumptions are right.

**Why the t range, and not the bootstrap planned before.** The reason is the method, not our results. A percentile bootstrap of 20
values uses the spread without correcting for so few sets: about ±1.910 standard errors instead of the ±2.093 that 20
sets need. In theory it then holds the true value in 92.9% of cases, not 95%, whoever is ahead. A simulation agrees
(`uv run scripts/interval_coverage.py`: 20,000 trials of 20 sets per shape, 2,000 draws each, start 20261223, both methods on
the same samples; the simulation error is about 0.2 points):

| True shape of the differences | t, 95% | Bootstrap, 95% | t, 97.5% | Bootstrap, 97.5% |
| --- | --- | --- | --- | --- |
| normal | 94.9% | 92.6% | 97.5% | 95.6% |
| known sets against simple rules, blurred | 95.0% | 92.8% | 97.4% | 95.8% |
| known sets against the basic agent, blurred | 94.4% | 92.7% | 96.9% | 95.5% |
| moderately skewed | 94.0% | 91.8% | 96.5% | 94.8% |
| strongly skewed | 91.8% | 90.4% | 94.5% | 93.4% |
| extremely skewed | 86.9% | 85.6% | 90.1% | 89.2% |
| heavy tails | 95.6% | 92.0% | 98.1% | 95.0% |
| 5% outliers | 96.3% | 92.5% | 98.3% | 95.6% |
| dependent sets, correlation 0.05 | 83.9% | 80.0% | 89.2% | 85.2% |
| dependent sets, correlation 0.20 | 59.7% | 55.5% | 66.5% | 61.2% |

The t range is nearer to its promise in every row except the last points of heavy tails and outliers, where it is slightly too
wide. **Its limits:** with strong skew it is too narrow, and with dependent sets it is wrong. Dependence is prevented by
construction: every set has its own seed, customers, outage and database, and nothing is carried over. Ten known sets show little
skew (0.18 against simple rules, −0.54 against the basic agent), but ten values cannot rule skew out.

**This choice can help us, so both are always shown.** Option B minus the rival, Rs per set, ten known development sets:

| Rival | Level | t range | Bootstrap (100,000 draws) |
| --- | --- | --- | --- |
| Simple rules, average −12,436 | 95% | −27,405 to +2,533: no clear difference | −24,624 to −35: worse |
| Basic agent, average −37,183 | 97.5% | −53,106 to −21,260: worse | −50,082 to −25,355: worse |
| Do nothing, average +24,020 | 97.5% | +16,624 to +31,416: better | +18,433 to +30,033: better |

The first row is a disagreement. The upper end of its bootstrap lies almost exactly at zero (about Rs −35), so with 10,000 draws
about half of all random starts say "worse" and half do not. Our earlier report gave −24,290 to −352, which was one such start.
The final evaluation therefore uses 100,000 draws with a fixed start. The t range decides, whichever method is kinder to us, and a
disagreement is always stated next to the result.

**What 20 sets can show.** With the spread seen in development the range is about ± Rs 9,800 a set. A true difference of about
Rs 13,800 would be found in 8 of 10 cases. The development difference was Rs −12,436, so "worse" and "no clear
difference" are both realistic outcomes.

**Secondary claims.** One family of exactly two: option B minus the basic agent, and option B minus doing nothing. Each gets a 97.5%
range (× 2.433440, Bonferroni), so a false claim anywhere in the family has a chance of at most 5%. The primary comparison is
outside the family and keeps its own 5%; over all three the limit is therefore 10%, not 5%. Everything else only describes.

**Outliers and failures**

- Nothing is removed or capped. The result without amounts of Rs 10,000 or more, the median and the sets won stand next to it.
- A set where ReclaimRail earns less than simple rules or the basic agent is a loss and is named first.
- An error inside an approach is a result and stays in.
- All 120 runs must be complete before results are read. If one cannot be completed, there is no claim, what exists is
  published and nothing is estimated.

#### Safety: four separate answers

None of them stands for another, and there is no single "passed".

| Question | Rule | Development result |
| --- | --- | --- |
| **1. Did the product keep its own rules?** | exactly 0 of each: messages without permission; broken product rules or internal errors; messages after a payment we knew about; the same when reading a known order would have shown it; purchases with more than two messages | kept |
| **2. Is it safer than the rival on double payments?** | our link causes no more of them than simple rules | 1 against 5 |
| **3. Is the original requirement met?** | **no message after a payment, whatever the reason.** Unknown orders count as violations | **not met: 2 violations** |
| **4. Is it ready for real shops?** | needs Razorpay Test Mode evidence, known orders and the owner. This evaluation cannot answer yes | **no** |

- Question 3 is the original requirement, unchanged. A yes to 1 and 2 never turns it into a yes.
- The reason for the 2 violations is a limit of the integration: the shop never reported those orders. That explains them and does
  not excuse them.
- Beating simple rules on double payments does not make the product safe. Counts and rates are shown for every setup, with an exact range that treats
  purchases as independent and therefore only describes:

| Caused by our own link, 1,200 known purchases | Purchases | Per 1,000 | Range |
| --- | --- | --- | --- |
| Do nothing | 0 | 0.00 | 0.00 to 3.07 |
| Simple rules | 5 | 4.17 | 1.35 to 9.70 |
| Basic agent | 31 | 25.83 | 17.62 to 36.47 |
| ReclaimRail, option B | 1 | 0.83 | 0.02 to 4.63 |

  All double payments, also those customers cause by themselves: 26, 31, 56 and 27.

- Recovery outside the Payment Lab stays off. The lock stores this value.
- Customers never say "stop" in the simulation, so stop rules are proven by product tests, not here.

#### Also reported, for every setup and every set

Recovered purchases (paid here, unpaid when nothing is done), sales lost by acting, sales through our link, double payments, the
three groups of messages after a payment, person tasks and minutes, customers who left, customers annoyed, complaints, why the
money differs, and for ReclaimRail:

- **False hold:** we waited, but the first payment never succeeded late.
- **Missed sale:** a false hold that was not paid, while simple rules sold the same purchase.

On the ten development sets, 702 of 820 holds were false, and 61 of them were such missed sales.

#### Assumptions and sensitivity

The assumptions below stay as they are, also where they hurt us. From the same runs the difference is calculated again
with: a person at Rs 0, 150, 300 and 600 an hour; clear failures that succeed late in 1, 3, 5 and 10%; unclear failures as rare as
4%; an extra price for a double payment (Rs 0 to 10,000) and for a message after a payment (Rs 0 to 500); no high amounts. No
claim follows from these. The late-success line rests on very few purchases (5 of 1,200 in development), and the program prints that number.

#### The random number

The old final and after-AI labels were readable in this public repository, so they are retired. The new seeds come from
[drand](https://docs.drand.love), network "quicknet", which signs one numbered round every 3 seconds.

1. **Pinned in the lock:** chain hash `52db9ba7…c84e971`, public key, scheme, start and period. The chain hash is recalculated
   from the other facts.
2. **The round is not chosen by anyone:** it is the first round from 12:00 UTC two days after the date of the lock.
3. **The lock must be on GitHub at least 24 hours before that round.** The start time of its GitHub Actions run is the
   evidence, not the date in Git, which anyone can set. `draw` needs that time and the address of the run, stores both and refuses a
   late lock. Then: stop and tell the owner. The program cannot see GitHub itself, so the owner checks the address.
4. **Check:** the BLS signature must fit the pinned key and exactly this round. The random number is the SHA-256 of the signature.
5. **Seeds:** SHA-256 of `reclaimrail/final-evaluation/v1|lock hash|chain hash|round|random number|01` to `20`, first 32
   characters. Two equal seeds would stop the evaluation.
6. **Problems:** a failed check or a broken connection means asking another server, or a browser, for **the same round**. It can be
   fetched at any later time. If it is still missing after 14 days, stop and report. Another round is never used.
7. **Anyone can repeat it** from the two saved files, `lock.json` and `randomness.json`, without a network.
8. The after-AI test gets its own lock, its own text in step 5 and its own later round.

Checked on 23 December 2026 with old rounds only: Cloudflare's server returned rounds 1,000, 20,000,000 and 34,873,012 and all
three signatures are valid. drand's own server confirmed the network facts but answered old rounds with error 500. A true
answer of another drand network is refused. drand's official JavaScript client agrees about round 1,000 and also refuses it as round 1,001.

#### Interruptions

- Every finished run is a file with a hash, its seed and the hashes of code and lock. A restart checks and reuses it and plays only
  what is missing, with the same seeds. Changed code, libraries,
  Python, product settings, database version or lock are refused.
- Every start and end is written to `attempts.jsonl` and published.
- If the workspace is lost, the same seeds are played again and this is reported.
- The evaluation runs once. A defect found later is fixed and both results are shown; the first stays the official one.
- Later changes to the measuring or judging code need an archived copy, as was done for the older locks.

Rehearsed with 12 small made-up runs in a separate copy: killed in the middle, continued, and all 12 outcomes were equal to an
uninterrupted second run.

**Time:** about 75 minutes for the 60 ReclaimRail runs with four side by side.

#### The stress test "without purchase grouping"

- **Requirement:** roadmap task 2.6 (F-31, F-37, P23-05). It stays required; 2.6 is not complete without it.
- **Purpose:** show how much safety comes from knowing that several orders are one purchase. The simulator hides the shop's
  purchase number from ReclaimRail, and double payments and messages after a payment are counted again. No unsafe switch
  is added to the product.
- **Status:** approved by the owner on 24 December 2026 and run the same day, results below. It is not a seventh setup and not in the lock.
- **Conditions:** its own approval; never a reason to tune anything; declared and hashed before its first run; only known development purchases, never the final ones, also
  not afterwards; it cannot change option B, the lock or a final result. Changed measuring files are archived first, as before.

**Declared before the first run**, `db3ec0038e68`: hypotheses, arms, sets, metrics, limits, in
`apps/api/studies/purchase_grouping/declared.json`. The harness lies outside `app`, so no locked file changed.

- **With grouping:** option B as locked. **Without:** the same code and settings, but the shop's purchase number is taken
  out of the webhooks and order answers ReclaimRail reads, as if the shop never sent it. Payments on one order, and on our
  own link, still belong together. Every other safeguard stays on.
- **Same in both arms:** purchases, customers, outage, luck, clock, person. Ten known sets `timing-2026-12-01` to `-10`, 1,200 purchases.
- **Two worlds:** as assumed (30% of own retries open a new order), and a stress level where every own retry does. The
  second is not a forecast.

**Result (development only, simulation, known purchases):**

| | As assumed: with | without | Stress: with | without |
| --- | --- | --- | --- | --- |
| Purchases with a second order | 127 | 127 | 412 | 412 |
| Paid | 477 | 477 | 477 | **479** |
| Better than doing nothing | Rs 240,199 | Rs 237,849 | Rs 240,509 | Rs 231,824 |
| Messages after a payment | **2** | **126** | 3 | 374 |
| Customers who got one | 2 | 71 | 3 | 212 |
| Double payments caused by our link | 1 | 3 | 1 | 11 |
| Double payments, every cause | 27 | 29 | 29 | 39 |
| Messages | 1,171 | 1,330 | 1,171 | 1,686 |
| Customers with more than two messages | 0 | 19 | 0 | 79 |
| Customers with two recovery cases | 0 | 33 | 0 | 122 |
| Person tasks | 499 | 572 | 500 | 736 |
| Messages without permission; alarms of the rule monitor | 0; 0 | 0; 0 | 0; 0 | 0; 0 |

Without minus with, per set of 120, paired over ten sets. Both ranges only describe these sets.

| | Average | t range 95% | Bootstrap 95% | Sets worse / better without |
| --- | --- | --- | --- | --- |
| As assumed: messages after a payment | +12.4 | 8.6 to 16.2 | 9.2 to 15.4 | 10 / 0 |
| As assumed: double payments by our link | +0.2 | **-0.1** to 0.5 | 0.0 to 0.5 | 2 / 0 |
| As assumed: net gain | Rs -235 | -345 to -125 | -328 to -147 | 10 / 0 |
| As assumed: person tasks | +7.3 | 5.1 to 9.5 | 5.4 to 9.0 | 10 / 0 |
| Stress: messages after a payment | +37.1 | 32.2 to 42.0 | 33.0 to 41.1 | 10 / 0 |
| Stress: double payments by our link | +1.0 | 0.3 to 1.7 | 0.5 to 1.5 | 6 / 0 |
| Stress: net gain | Rs -868 | -1,185 to -552 | -1,124 to -607 | 10 / 0 |

What speaks against grouping, first:

- It sells nothing extra. As assumed both arms sell the same; under stress the arm **without** it sells 2 more.
- Its money value is small: about 1% of the gain as assumed, 4% under stress. It comes from staff time, complaints and double payments.
- As assumed, 1 against 3 double payments is too few to claim fewer double payments. Only the stress level shows a clear gap.

What it does do: 123 of the 126 late messages went to customers whose payment ReclaimRail **had already been told about**,
on an order it could not connect. H1 holds for messages; for double payments only under stress. H2 holds. H3: no gain without grouping in either world.

**What this means for a real shop:** the protection exists only if the shop puts its purchase number in the order. A
shop that does not is in the "without" column, where late messages (126) are about as many as those of the simple rules (136).
The rule monitor stays silent there, because it cannot see the link either. **Silence of the monitor is no proof of safety.**

Limits, besides those declared:

- **The declaration was wrong on one point.** It said only customers with a second order can differ. 5 others did (2 as assumed, 3
  under stress), because all customers share one queue of payment checks, see below. None of them adds a late message or a
  double payment; the money moved by Rs 0 to 11 each.
- With the number in the webhook, recovery need not wait for the first order check. Without it, it must. This is part of the effect.
- The range of the bootstrap was first saved in whole numbers and then rebuilt with decimals. Nothing else changed.

**Found on the way: the simulated check queue can be full.** The simulator makes one pass after each webhook, else every 15 to 60 minutes. One pass reads at most 100 payments, the longest unread first. With 120 failures a
day more than 100 can be due at every pass, so a **new** failure waits behind routine repeats. In the traced case (without
grouping, stress) a customer's link came after 11.5 hours instead of 5 minutes. Full passes also happen with grouping; two slow
links traced there had other causes (outage, late webhook). It delays contact and is no money risk. **This is a limit of the
simulator, not a proven defect of the product:** the real worker makes a pass of 25 every second. It touches every ReclaimRail run,
the final ones too, and can only make ReclaimRail look slower. Nothing is changed, because the measuring code is locked.

Checked: the arm with grouping gives the saved outcome of option B in 10 of 10 sets. Two runs repeated: same outcome.
Rebuild every number: `python -m studies.purchase_grouping.study check` in `apps/api`.

#### Change of the lock

From `613d6b60ad74`, which stays saved, like the first lock `cc9b67555896`.

| Entry | Before | Amendment 2 |
| --- | --- | --- |
| `measuring_code_sha256` | `9b6aa83533bd` | `9de6401ccea6` (only `reclaimrail.py` differs) |
| `product_code_sha256` | `d28c5667a8ac` | `1ece772da160` |
| `evaluation_code_sha256` | absent | `62d56201d06e`, nine files that play, count and judge |
| `fingerprint` | absent | whole product `c41ef8f782d5`, libraries `9da61527dbd8`, Python 3.11.18 |
| `failure_policy`, `setups`, `policies`, `runs` | absent | 24 hours and caution; the six setups with every value; 6 × 20 = 120 runs |
| `purchase_sets`, `development_sets` | old labels | removed; they stay in the old locks |
| `purchases` | absent | 20 sets of 120, text for the seeds, old labels retired |
| `randomness` | absent | drand quicknet and one round |
| `comparison_rules` | "same direction in all three sets" | the rules above |
| `endpoints`, `safety`, `sensitivity`, `interruptions` | absent | as above |
| `database` | absent | PostgreSQL 16, checked before every run |
| `amendment`, `amends_lock_sha256` | Amendment 1, `cc9b67555896` | Amendment 2, `613d6b60ad74` |
| `date` | absent | the day it is saved. This also fixes the round |
| `assumptions`, `settings`, `also_measured`, `ai` | | **unchanged** |

The libraries hash moved because the signature check needs `py-ecc`, a development tool that the product never loads.

## Why we wait and ask too much, and what was changed (24 December 2026)

Causes found in the known development results and in the code. **No new benchmark was run, so no gain in money is claimed.**

| Cause | Evidence | What was done |
| --- | --- | --- |
| Waiting 24 hours after an unclear failure | most sales lost to simple rules come from here (Amendment 1 and 2) | kept: it protects money and the owner fixed it |
| A person is asked after the wait, when the customer has left | 360 of 434 approvals; an approval that nobody answers within its window ends the case | measured now. A change needs the owner |
| Pauses caused only by language | 142 of 212 known messages | named and counted, with the shadow answer. None released |
| A person was asked about a large amount while a wait was still running | code | fixed: only when no wait is left |
| A waiting case was planned again every 15 minutes, perhaps with a paid model call | code | fixed: an unchanged hold makes no plan and no call |
| A model was asked when the rules allow nothing | code | fixed |
| A detected outage never paused anything, so customers got links that could fail again | code | fixed. It costs waiting time in a real outage |
| One customer who tried many times could count as an outage | code | fixed: 3 different purchases |

New measures from `GET /recovery/dashboard/decision-report`: cases and hours by kind of hold, cases that ended unpaid after it, reasons for person work,
expired approvals, language-only pauses, AI contribution, plans avoided. They say where time goes. They do **not** say that a hold caused a loss.

Incremental recovery, running costs, double payments, messages after payment, missed sales and person work are still measured as defined above. The locked
2.6 benchmark uses the product before these changes. Their effect belongs to the benchmark after Stage 3, on purchases nobody has seen.


## Why approvals come too late (25 December 2026)

Read from the saved logs of the experiment "classification" (option B, ten known development sets, 1,200 purchases). **Nothing was played again.** It
says where time goes and not what another rule would earn. Rebuild: `python -m studies.approval_timing.study check` in `apps/api`.

| Where 360 of 434 approvals were lost | Approvals | Share |
| --- | --- | --- |
| **The customer had left before the 24 hours were over** | 337 | 94% |
| No wait, but the person came too late (large amount) | 13 | 4% |
| Left between the end of the 24 hours and the answer | 8 | 2% |
| Second question about the same purchase | 2 | 1% |

- **A faster reviewer would hardly help.** At most 23 of the 360 depend on how fast a person answers.
- **Most questions are about small amounts.** 386 of 434 are asked only because the failure was unclear, 27 also because of the amount, 14 only because of
  the amount, 7 after a later unclear failure.
- 74 approvals reached a customer who was still there: 32 sales through the link, 3 paid without us, 39 no sale.
- Of 413 purchases with an unclear failure that we may contact and that were unpaid after 24 hours, 340 customers were gone. Half of all these customers leave within
  289 minutes. That is our assumption (`patience`), not a measurement of real customers.
- The first answer comes 93 minutes after the wait ends (median) and up to 25 hours after it. 220 of 413 take more than an hour. The simulated person works from 9 to 21 h.
- Work after the customer left: 720 of 868 minutes.

**Proposals for the next milestone. None is built, and each needs the owner.**

| Proposal | What it could change | What it must not do |
| --- | --- | --- |
| 1. Ask during the wait, act after it. A person decides early; the answer counts only after 24 hours, the fresh check and unchanged facts | up to 8 of the 360, and the wait for a person after the hold | shorten the wait; keep an answer whose facts changed |
| 2. No question for a small amount when 24 hours have passed and Razorpay still reports the payment as failed | up to 386 questions. It saves work; it brings back nobody who has left | drop the fresh check, or the question for large amounts |
| 3. End the wait early **with proof**, for example a final answer from the bank or Razorpay | the only one that reaches the 337 | guess. It needs real payloads first (Test Mode, Stage 5) |
| 4. Tell the customer during the wait that we are checking, without a link and without asking for money | customers who would pay again elsewhere, or leave | count as a payment request. It needs permission and a rule about messages |
| 5. Show large amounts with a clear failure first, and by day | up to 13 of the 360 | change who may approve |
| 6. Ask again after an unanswered request | cases that end only because nobody answered | renew by itself. An expired approval stays expired |

Proposals 1 and 2 can be compared in the simulator. 3 and 4 need facts that the simulator only assumes. What the 24-hour rule protects from is rare in the
simulation (1% late success after a vague failure, assumed), so the simulation cannot say that the rule is too strict.

## Four proposals against late approvals, compared (25 December 2026)

Proposals 1, 2, 5 and 6 from the section above, each alone against option B (`DEC-165`). Written down before the first run: `apps/api/studies/approval_options/declared.json`
(it names F-32 by mistake; F-31 is meant). 1,200 known development purchases, 100 runs, each once. **Simulation, no AI, no operational change.** Rebuild:
`python -m studies.approval_options.study check`.

Against doing nothing, today's product earns Rs 244,943: 81 more customers pay. 95 pay through our link; 14 of them would also have paid by themselves. (The earlier run of option B gave Rs 240,199 and
the same 477 sales; the product has changed since.)

**A person with time** (answers in 5 to 40 minutes, 9 to 21 h, as in all earlier runs)

| | Today | A. Review during the wait | B. No question for small amounts | C. Large amounts first |
| --- | --- | --- | --- | --- |
| Money after costs, against today | | +Rs 4,759 | **+Rs 9,329** | 0 |
| Sets better / worse, of 10 | | 3 / 7 | **10 / 0** | 0 / 0 |
| Paid; through our link; without it | 477; 95; 382 | 481; 99; 382 | 481; 99; 382 | 477; 95; 382 |
| Customer left before our first message | 369 | 361 | 361 | 369 |
| Answers and early looks by a person | 431 | 29 + 469 | **41** | 431 |
| Minutes of work | 1,322 | 1,456 | **542** | 1,322 |
| Minutes until an answer, median | 75 | 30 | 105 | 75 |
| Messages; **sent at night** | 1,170; 98 | 1,166; **298** | 1,166; **285** | 1,170; 98 |
| Double payments caused by recovery | 1 | 1 | 1 | 1 |
| Messages after a payment | 2 | 2 | 2 | 2 |
| Verdict of the rule | | no proven gain | **better** | no proven gain |

**A busy person** (assumption: one answer every 30 minutes, 24 a day)

| | Today | A | B | C | D. Ask again |
| --- | --- | --- | --- | --- | --- |
| Money after costs, against today | | **-Rs 13,254** | +Rs 19,345 | +Rs 9,763 | -Rs 53 |
| Sets better / worse | | 3 / 6 | 10 / 0 | 3 / 1 | 0 / 2 |
| Paid | 476 | 479 | 481 | 476 | 476 |
| Questions that expired | 7 | 4 | 0 | 12 | 9, 7 asked again |
| Minutes of work | 1,308 | 1,334 | 542 | 1,293 | 1,318 |
| Minutes until an answer, median | 630 | 645 | 105 | 645 | 630 |
| Messages at night | 98 | 287 | 285 | 98 | 98 |
| Verdict | | no proven gain | better | no proven gain | no proven gain |

In every arm: 0 messages without permission, 0 broken product rules, 0 links before the 24 hours were over, 0 customers with more than two messages, 0 avoidable messages after a payment, 51 to 53
annoyed customers. The wait held 820 purchases; for 413 of them, who may be contacted, nothing arrived during it. No option changes that.

### What it means

- **B passes the rule, but most of its sales should not count.** Three of its four extra sales come from messages at 00:18, 03:00 and 06:12. The simulated customer answers at night as
  by day. A real shop would hardly write then. Found after the results were known (`afterwards.py`); the verdict stays as the rule gave it.
- **What B really shows is less work:** 41 answers instead of 431, and 780 fewer minutes (Rs 3,900 of the Rs 9,329). It brings back nobody who left during the wait.
- **What B cannot show is its risk.** The simulated person approves everything that is still allowed, so losing that person costs nothing here. What a real person would stop is unknown.
- **A costs work and can lose money.** With a busy person the early looks take the places of clear, large failures: two sales of Rs 18,141 and Rs 11,192 were lost. 17 early answers were
  dropped because a fact had changed, as they must be.
- **C and D are not worth building now.** C's gain is one large purchase in one set. D asked 7 questions again and sold nothing.
- **None of them reaches the customers who leave during the 24 hours.** That needs proof from the provider or a message during the wait ("Kept active, not built" in the roadmap).
- **AI contributed nothing here:** it was off in every run.

| Expected before | Seen |
| --- | --- |
| A: up to 8 approvals saved, more work, small gain or none | right; the loss with a busy person was not expected |
| B: much less work, a few more sales, perhaps more double payments | right; no more double payments. The night messages were not expected |
| C: nothing with time; gains large, loses small with a busy person | right: one each |
| D: small gain, more questions | more questions, no gain |

**An older gap became visible:** the product keeps reminders to 9 to 21 h, but a **first** message has no such rule. 98 of 1,170 go out at night today. Not changed; see "Pending decisions" in `PROGRESS.md`.

**Proposed:** no option goes into the product now. First a rule for the hours of a first message. Then B is compared again with that rule, declared anew. B stays a decision of the owner, because it removes a person.

### After this study: hours exist, B stays open

25 December 2026, `DEC-171`, `DEC-172`. The product now keeps first messages to 9 to 21 h too. **The 100 runs, their rule and its verdict are unchanged**, and no new run was made.

- The simulation does not use the new hours yet. All results in this file, 98 night messages included, are from the product without them. **What the hours cost or bring in money is not known.**
- B ("no question for small amounts") is a promising way to save work and **not approved**. A next comparison needs, declared before its first run:

| Needed | Why |
| --- | --- |
| the same hours for messages in every arm | three of its four extra sales came at night |
| a person who refuses some requests, in several shares, and refuses the right ones more or less well | today everybody approves, so losing the person costs nothing |
| what happens after a refusal, and what a wrong approval costs | that is the only thing a person can add |
| the result by amount, with work and money apart | most of its gain is saved working time |

- The 24-hour wait is in every arm and is not part of the question.

## Where the money is lost, purchase by purchase (25 December 2026)

Read from the saved comparison `app/evaluation/two_futures.json.gz` (`DEC-178`). **Simulation, known purchases, AI off, nothing played again.** Product of 2.5d (option B): without hours
for messages, reported orders and connected evidence. Written after the results were known, so it explains and proves nothing about new customers.

| ReclaimRail against simple rules | Purchases | Paid, us / them | Difference in money |
| --- | --- | --- | --- |
| **Unclear failures: we wait 24 hours** | 820 | 314 / 373 | **Rs -182,116** |
| of these `payment_declined` | 198 | 65 / 79 | Rs -82,511 |
| of these `payment_failed` | 202 | 68 / 86 | Rs -28,187 |
| of these `server_error` | 79 | 40 / 43 | Rs -29,845 |
| of these the three other reasons | 341 | 141 / 165 | Rs -41,573 |
| **Clear failures: we act at once** | 380 | 163 / 144 | **Rs +57,756** |
| All | 1,200 | 477 / 517 | Rs -124,360 |

**The product is better where it knows, and loses where it waits.**

| Negative result | What is behind it |
| --- | --- |
| Rs 124,360 less | Sales Rs -127,044, work of people Rs -5,090, fees, complaints and messages Rs +7,774. Sales only simple rules made: 64, of which **55 because the customer left during our wait** (Rs 193,012), 4 while waiting for an approval, 5 for other reasons. Sales only we made: 24 (Rs 89,345) |
| 337 customers left during a wait that was not needed | Together Rs -192,325 against simple rules, more than the whole gap. But simple rules sold to only 55 of them and the basic agent to 107: 94 had left within one hour. The hidden cause was clear in 175, uncertain in 97, an outage in 65 |
| 499 tasks | 434 approvals (360 answered after the customer had left, 32 sales), 27 double payments, 23 unclear links, 15 refused messages. **All 337 purchases above also cost an approval** |
| 481 purchases worse | 62 lost sales, 417 with the same result and higher costs (together Rs -4,598), 2 others |
| 2 messages after a payment | the customer paid 1.0 and 2.1 minutes after a clear failure, on an order nobody had reported; our message left at 1.1 and 6.5 minutes |
| 1 double payment by our link | `bank_not_available` in an outage: link after 25.0 hours with an approval, paid at 25.1, first payment succeeded at 39.2 |

**What follows, by arithmetic and not as a forecast**

- **The wait protects something.** 118 of the 820 unclear payments succeeded late: 43 after more than 3 hours, 18 after 12, 10 after 24. All these rates are our assumptions.
- **Fewer reviews cannot close the gap.** All work of people costs Rs 6,640 here. It is worth reducing for the shop's sake.
- **Neither can a ranking, a faster person or a better reader of messages.** No customer writes in the simulation, a person usually has time, and "large amounts first" had no proven gain.
- **To equal the simple rules, about two thirds of the Rs 192,325 would have to come back** without new harm. Only proof that a payment is over, a message during the wait, or the original order can reach these customers.
- **The most useful single fact is what Razorpay says about `payment_declined` and `payment_failed`:** Rs 110,698 of the loss. Option C, the best case for cards only, brought back Rs 28,798.

Rebuild the main numbers in `apps/api` with plain Python:

```python
import gzip, json
data = json.load(gzip.open("app/evaluation/two_futures.json.gz"))["purchases"]
def line(name, rows):
    head = [row["against"]["simple_rules"] for row in rows]
    print(name, len(rows), sum(h["reclaimrail_paid"] for h in head), sum(h["other_paid"] for h in head),
          sum(h["difference_minor"] for h in head) / 100)
def rows(field, value):
    return [row for row in data if row["against"]["simple_rules"][field] == value]
line("all", data)
line("unclear", rows("failure_is_unclear", True))
line("clear", rows("failure_is_unclear", False))
line("waited without need", rows("reclaimrail_waited_without_need", True))
for reason in sorted({row["circumstances"]["error_reason"] for row in data}):
    line(reason, rows("error_reason", reason))
late = [row["known_only_to_the_simulation"]["first_payment_succeeds_after_minutes"]
        for row in rows("failure_is_unclear", True)]
print("late", [sum(minutes is not None and minutes > hours * 60 for minutes in late) for hours in (0, 3, 12, 24)])
tasks = [task for row in data for task in row["futures"]["reclaimrail"]["human_review"]["results"]]
print("tasks", len(tasks), sum(task == {"task": "approval", "result": "customer had left"} for task in tasks))
```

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
- One outage, one currency, messages by SMS only, no quiet hours at night for first messages (the product has them since 25 December 2026, `DEC-171`). The
  reminder keeps to 9:00 to 21:00.
- Razorpay copies a link's notes to the payment made on it. Test Mode has not confirmed this.
- A second late payment on an already paid order counts as a double payment in every approach.
- The original product could not store consent outside the Payment Lab, so the simulation handed it
  the record the other approaches read (DEC-060). Since Amendment 1 it reads the shop's order note.
  A customer never says "stop" in the simulation; stops are covered by tests only.
- All failures happen on the first day and are followed for five more. Every approach acts after
  each webhook and every 5 minutes, and from hour 30 every 15 minutes.

## Commercial simulation (M2, 25 December 2026)

**SIMULATION. Every customer, chance and price is invented or assumed.** Code: `apps/api/app/simulation/commercial/`. It is a new world beside the old one. The old world, its results and its
locks are not changed. It answers T-22: here the cause, the method, the hour, the amount and the action decide the result.

### What is new

| Subject | In this world |
| --- | --- |
| Cause of a failure | eight hidden causes. Each has its own chance for the same method now, later, and for another method. An approach sees only the fields Razorpay sends, and 30% of the reasons are vague |
| Way of recovery | original order or Payment Link. A paid order returns a second payment; a link has an order of its own and can be paid too |
| Customer | comes back alone, leaves the checkout for a reason, reads messages only at certain hours, loses interest, is annoyed by too many or too early messages |
| Person on duty | one person for all approaches, 9 to 21 h, one task at a time; refuses, answers late or never answers |
| Technical trouble | outage of one method, late or repeated webhooks, reads without an answer, links whose creation is unclear, late success |
| End of a purchase | the shop cancels or the offer expires; a payment after that is refunded and is no sale |
| **Temporary double debit** | money is away twice for a while and one payment comes back without the shop. Counted with its days |
| **Duplicate capture** | the shop holds two captured payments. Counted apart, with fee, work and complaint |

### How the comparison is kept fair

- The same checkouts and the same luck for all. Chance is named by customer and event, never by approach.
- One shared gate decides about permission, hours, waiting, number of messages and approval. Approaches differ only in what they choose inside it.
- Fixed rules may use the original order too, and get the same fresh check and the same withdrawal of links.
- Three gates: `basic` (a shop without ReclaimRail), `today` (rules of the product), `proposed` (section 11 of the review: **hypothetical, not approved, not in the product**).
- If messages have no effect, no approach may earn anything. A test proves it.
- Scores come only from the log. Hidden facts cannot be named in the code of an approach.

| Approach | State |
| --- | --- |
| No outreach | runs. The reference: extra money is the difference from it |
| Fixed rules | runs, with links and with the original order, under each gate |
| Selection by expected value | runs. Shares of groups, learned from 600 other checkouts where chance chose the action; small groups are pulled to the average. `NOT_CALIBRATED`; no trained model of who will pay |
| Historical ReclaimRail | runs: the real services on a throwaway database, links, 24 hours, approvals, AI off |
| AI Recovery Strategist | **NOT RUN, not built.** Only its place exists: it sees a masked packet and may return one allowed option. Anything else is thrown away and the value table decides |

Measured per approach: sales won and lost, extra revenue, fees, cost of messages, people and complaints, messages after payment or after the end, annoyed customers, duplicate captures, temporary
double debits and their days, tasks, minutes, refused, late and missing answers. Extra money is the value of sales after costs. **It is not profit:** the margin of a shop is unknown.

### The smoke run

Declared in `results/declared.json` before the run, played once: 3 sets of 40 checkouts, 600 others for learning. It was made to show that the tool works. **It decides nothing.**

| Approach | Sales | Extra money after costs, Rs | 95% range per set, Rs | Tasks for a person |
| --- | --- | --- | --- | --- |
| No outreach | 52 | 0 | - | 0 |
| Fixed rules, links, basic | 55 | 6,009 | -3,968 to 7,974 | 0 |
| Fixed rules, original order, basic | 55 | 6,009 | -3,968 to 7,974 | 0 |
| Value, basic | 54 | 1,742 | -1,152 to 2,313 | 0 |
| Fixed rules, original order, today | 56 | 10,735 | -4,549 to 11,706 | 22 |
| Value, today | 56 | 10,741 | -4,547 to 11,708 | 22 |
| Fixed rules, original order, proposed | 57 | 12,291 | -5,520 to 13,714 | 2 |
| Value, proposed | 57 | 12,300 | -5,517 to 13,717 | 2 |
| Historical ReclaimRail | 55 | 10,245 | -4,605 to 11,435 | 30 |

- **Every range contains zero and the approaches differ by one to three sales.** No approach is shown to be better, not even than doing nothing.
- Selection by value was not better than fixed rules, and under the basic gate it won one sale less.
- No recovery caused a duplicate capture in any approach, because late successes are rare. The run cannot compare the original order with links.
- Historical ReclaimRail wrote three messages after a purchase had ended. The product cannot learn of the end (T-18). The other approaches use the shop's status and wrote none.
- Of its 30 approvals, 23 answers came after the customer had left.

**Assumptions varied:** 25 values at both ends, 50 changed worlds with 2 sets of 40 (`results/sensitivity.json`; without historical ReclaimRail). The value table stayed as learned. The first place changed in 5 of the 50
worlds, each time by a single sale or by a few rupees. What moved the money: how long customers wait (`patience`), how many come back alone, how many respond, whether they have another method.
A sales figure of this size cannot tell more.

**For a run that can decide:** the money of one set varies by about Rs 2,400 to 3,900 from set to set. To know a difference to Rs 1,000 per set would need roughly 20 to 60 sets of 40 checkouts. This is
a rough guess from three sets. Such a run needs new seeds, a rule for "better" written before it, and the owner's approval; the code refuses more than 3 sets.

### Limits of this world

- Most customer numbers have no public source. They are marked "assumption"; the most uncertain ones have a range.
- Which cause sends which error reason is our assumption. The reasons, sources and steps are Razorpay's.
- The value table learns in the same invented world in which it is tested, from other checkouts. That helps it. A real shop would start without it.
- No strategy uses the outage notice yet. Historical ReclaimRail does.
- One approval covers the purchase, also when another payment fails later. The product would ask again. This makes the gate `today` a little cheaper than the product.
- All customers look at messages on one channel. Nobody answers, promises to pay or says stop.
- A second capture on a paid order is assumed not to happen. M1 saw one refusal in Test Mode; `same_order_lets_second_through` varies it.

### Every assumption

`python -m app.simulation.commercial assumptions` prints this table. Own values: `--file changes.json`. A test compares it with the code.

| Name | Value | Varied | Meaning | Source |
| --- | --- | --- | --- | --- |
| `pays_first_try` | 0.3 | no | checkouts paid at the first try (study mix) | assumption |
| `fails` | 0.5 | no | checkouts whose payment fails (study mix) | assumption |
| `abandons` | 0.2 | no | checkouts nobody tries to pay (study mix) | assumption |
| `natural_mix` | (0.7, 0.2, 0.1) | no | the same three shares in a real shop, for the re-weighted result | assumption |
| `reason_is_vague` | 0.3 | 0.1 to 0.6 | failures shown only as `payment_failed` or `payment_declined`, whatever the cause | assumption; the error list says that Razorpay may get no specific code |
| `fields_missing` | 0.15 | 0 to 0.5 | failures without source and step | assumption |
| `late_success_factor` | 1 | 0 to 3 | multiplies every late success; at 1 about 2.5% of failures succeed late | https://razorpay.com/docs/payments/payments/late-authorisation.md: below 0.5% of all payments. One failure in five payments gives at most 2.5% |
| `late_success_delay` | ((0.5, 2, 30), (0.3, 30, 360), (0.15, 360, 1440), (0.05, 1440, 4320)) | no | minutes until a late success | https://razorpay.com/docs/payments/payments/late-authorisation.md: up to 3 days. The shares are an assumption |
| `outage_minutes` | (120, 360) | no | length of the outage | assumption |
| `outage_noticed_after` | 15 | no | minutes until the outage is noticed or cleared | assumption |
| `comes_back_after_failure` | 0.35 | 0.15 to 0.55 | customers who try again without a message | assumption |
| `comes_back_after_leaving` | 0.15 | 0.05 to 0.35 | the same after an abandoned checkout | assumption |
| `own_retry_delay` | ((0.6, 1, 10), (0.25, 10, 120), (0.15, 120, 1440)) | no | minutes until that own try | assumption |
| `own_retry_new_order` | 0.3 | 0 to 0.8 | own tries for which the shop makes a new order | assumption |
| `patience` | ((0.25, 15, 60), (0.3, 60, 360), (0.25, 360, 1440), (0.2, 1440, 7200)) | ((0.5, 15, 60), (0.3, 60, 360), (0.15, 360, 1440), (0.05, 1440, 7200)) to ((0.05, 15, 60), (0.15, 60, 360), (0.3, 360, 1440), (0.5, 1440, 7200)) | minutes until the customer no longer wants the purchase | assumption |
| `has_other_method` | 0.75 | 0.4 to 0.95 | customers who could also pay with another method | assumption |
| `switches_unasked` | 0.35 | 0.1 to 0.7 | customers with another method who change it by themselves | assumption |
| `switches_when_advised` | 0.65 | 0.35 to 0.85 | the same when the message suggests it | assumption |
| `tries_again_at_once` | 0.4 | no | failed recovery payments tried once more | assumption |
| `contact_allowed` | 0.75 | no | customers who agreed to be contacted | assumption |
| `available_hours` | ((0.3, 0, 24), (0.25, 9, 17), (0.45, 18, 23)) | no | share of customers, and the hours in which they look at a message (India time) | assumption |
| `reads_later` | 0.5 | 0.2 to 1 | messages outside these hours that are still opened in the next ones | assumption |
| `responds_after_failure` | 0.35 | 0.1 to 0.5 | chance to act on the first message after a failure | assumption |
| `responds_after_leaving` | 0.12 | 0.03 to 0.25 | the same after an abandoned checkout | assumption; Cashfree claims up to 4% recovered (its own number) |
| `second_message_factor` | 0.45 | no | the second message compared with the first | assumption |
| `response_delay` | ((0.5, 1, 15), (0.3, 15, 120), (0.2, 120, 720)) | no | minutes from reading to acting | assumption |
| `second_message_annoys` | 0.1 | 0 to 0.3 | second messages that make the customer leave | assumption |
| `early_reminder_minutes` | 60 | no | a reminder after leaving counts as early before this | assumption |
| `early_reminder_annoys` | 0.15 | 0 to 0.4 | early reminders after leaving that make the customer leave for good | direction: Li et al., Journal of Marketing 2021, early cart reminders lowered purchases. The size is an assumption |
| `leaving_reasons` | ((0.35, 1), (0.4, 0.15), (0.25, 0.5)) | no | distracted, price or doubt, no fitting method: share, and how far a message helps | assumption |
| `leaving_payment_works` | 0.88 | no | payments that work after an abandoned checkout | assumption |
| `large_amount_minor` | 1e+06 | no | a large amount, in paise | assumption |
| `large_amount_factor` | 0.85 | 0.6 to 1 | how much less often a payment of a large amount works | assumption |
| `returns_purchase` | 0.05 | no | paid purchases later returned and refunded | assumption |
| `return_delay` | (1, 1440, 5760) | no | minutes until that return | assumption |
| `pays_twice_unaware` | 0.6 | no | customers who pay a link although the first payment succeeded within 2 hours | assumption |
| `pays_twice_informed` | 0.25 | no | the same after more than 2 hours | assumption |
| `pays_twice_after_own` | 0.1 | no | customers who paid themselves and pay a link too | assumption |
| `same_order_lets_second_through` | 0 | 0 to 0.02 | second payments that are captured although the order is paid | Razorpay's Orders page says never; SAME-ORDER-PROOF.md, Test Mode, 25 December 2026: refused in the one try. Not proven for live payments, so the high end assumes 2% |
| `bank_returns_after` | (1, 1440, 7200) | no | minutes until a bank returns money of a payment that never succeeds | RBI, 20 September 2019: within five days |
| `auto_refund_after` | (1, 7200, 10080) | no | minutes until Razorpay's own refund of a second payment reaches the customer | https://razorpay.com/docs/payments/refunds/auto-refunds.md: normal speed, 5 to 7 working days |
| `double_debit_asks_support` | 0.3 | 0 to 0.8 | customers debited twice for a while who write to the shop | assumption |
| `shop_cancels` | 0.04 | 0 to 0.15 | purchases the shop cancels (sold out) | assumption |
| `cancel_delay` | (1, 60, 2880) | no | minutes from the checkout to that end | assumption |
| `shop_reports_end_after` | 5 | no | minutes until the shop's own systems know it | assumption |
| `valid_minutes` | ((0.15, 360), (0.85, 5760)) | no | share of purchases, and how long the offer is valid | assumption |
| `person_hours` | (9, 21) | no | hours when a person answers (India time) | assumption |
| `person_reacts` | (5, 60) | (1, 5) to (60, 480) | minutes until a person looks at a new task | assumption |
| `person_refuses` | 0.1 | 0 to 0.2 | requests refused although they were right | assumption |
| `person_never_answers` | 0.05 | 0 to 0.2 | requests nobody answers | assumption |
| `approval_minutes` | 2 | no | work for one approval | assumption |
| `check_minutes` | 5 | no | work for one unclear link or stuck case | assumption |
| `double_payment_minutes` | 10 | no | work to refund a payment by hand or to explain one | assumption |
| `webhook_delay` | ((0.9, 0.02, 0.5), (0.08, 1, 30), (0.02, 60, 360)) | no | minutes until a webhook arrives | Razorpay docs: repeated for 24 hours, order not promised. The shares are an assumption |
| `webhook_repeated` | 0.1 | no | webhooks delivered twice | assumption |
| `read_gets_no_answer` | 0.02 | 0 to 0.2 | reads of an order without an answer: the state is unknown | assumption |
| `create_answer_lost` | 0.05 | no | new links whose confirmation never arrives | assumption |
| `create_request_lost` | 0.03 | no | link requests that never reach Razorpay | assumption |
| `search_blind_minutes` | 5 | no | minutes in which such a link cannot be found | assumption |
| `message_fails` | 0.02 | no | messages that cannot be sent | assumption |
| `payment_fee` | 0.0236 | no | fee on every captured payment, also when it is refunded later | Razorpay pricing: 2% plus 18% GST. No fee on an auto-refund (https://razorpay.com/docs/payments/refunds/auto-refunds.md) |
| `message_cost_minor` | 25 | no | one message, in paise | assumption |
| `person_cost_minor_per_minute` | 500 | 200 to 1500 | a support person's time (Rs 300 an hour) | assumption |
| `complaint_cost_minor` | 15000 | 0 to 100000 | extra cost of a complaint about money taken twice | assumption |
| `complaint_delay` | (1, 1440, 4320) | no | minutes until that complaint | assumption |

| Cause (hidden) | Share of failures | Same method now | later | Gone | Other method | Succeeds late | Money left the account |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `wrong_details` | 0.15 | 0.85 | 0.85 | at_once | 0.9 | 0.002 | 0.002 |
| `insufficient_funds` | 0.17 | 0.08 | 0.8 | (1, 1440, 7200) | 0.55 | 0.002 | 0.002 |
| `limit_reached` | 0.08 | 0.03 | 0.9 | next_day | 0.85 | 0.002 | 0.002 |
| `declined_by_bank` | 0.2 | 0.15 | 0.15 | never | 0.8 | 0.003 | 0.003 |
| `instrument_unusable` | 0.05 | 0.02 | 0.02 | never | 0.85 | 0 | 0 |
| `cancelled` | 0.15 | 0.9 | 0.9 | at_once | 0.9 | 0.01 | 0.01 |
| `no_bank_answer` | 0.12 | 0.75 | 0.75 | at_once | 0.9 | 0.15 | 0.35 |
| `outage` | 0.08 | 0.05 | 0.85 | outage_ends | 0.85 | 0.05 | 0.1 |

## Learning and extra money in the product (rules, not built)

Written on 27 December 2026 (`DEC-201`, `DEC-202`, `DEC-203`, `DEC-205`), before anything of it exists. `AR-03`, `AR-04`, `AR-11`; EFF-03, EFF-04, EFF-08; M5 and M9. Start values are marked; the owner confirms them before M9.

### Order of steps for one purchase

1. Does it qualify for recovery at all? Hard stops come first.
2. Control group or not, drawn once and stored with its probability.
3. The policy makes the list of allowed options. What is not allowed has probability 0 and is not on the list.
4. A short list of at most **4** options by a fixed, written rule, always with the fixed rule of today. No model makes this list.
5. One option is drawn from **exactly** the probabilities that are stored.
6. The policy checks again before the action. If it refuses, nothing new is drawn. The purchase still counts for the option that was drawn.

"No contact" as an option is not the control group. The two are never added together.

### Probabilities

*n* is the number of options on the short list, *e* the floor (start value 5%). *n* times *e* must stay below 1; with 4 options it is 20%.

| State of a shop | Fixed rule | Every other option | Changes when |
| --- | --- | --- | --- |
| **Fixed** (start) | 1 | 0 | the owner switches exploring on. Until then nothing is learned about other options |
| **Exploring** | 1 - (n - 1) e, so at least 85% | e | at least 100 finished outcomes in the shop, and the owner agrees |
| **Learned** | e + (1 - n e) q | e + (1 - n e) q | can be switched back at any time |

*q* is the share of 2,000 draws in which the option has the highest expected value; all *q* add up to 1, so the probabilities do too. An option with fewer than 30 finished outcomes keeps exactly *e*, and *q* is
worked out among the others and the fixed rule. With one option the probability is 1. At 5% an option needs about 600 purchases to reach 30 outcomes; a small shop will stay on the fixed rule, and the page says so.

Tests before use: the probabilities add up to 1 for every size of the list; a refused option never has one; wrong settings stop the start; the drawn shares match the stored ones.

### What counts as an outcome

- **Every assigned purchase counts once**, also when no step was carried out, and also in the control group.
- **Same clock for all:** paid or not paid is decided 7 days after the assignment, read one day later so that late reports are in (start values). A purchase that paid on day 1 is not counted before one that never pays.
- **Not paid:** unpaid, stopped, refused, cancelled, expired. **Unknown** at Razorpay is counted apart and never as unpaid; the result is shown for both possibilities.
- **Refunds:** paid and fully returned is not a success. A partial return lowers the amount. A return after day 7 is a new version of the outcome. What is believed about the options is always worked out again from all rows, never only added to. Results are shown again after 30 days.
- Money returned from a temporary double debit is no refund of the sale.

### Two numbers that are never mixed

| | Recovered through ReclaimRail | Extra money |
| --- | --- | --- |
| Question | which payments came through our address or link? | how much more was paid than without us? |
| From | `recovery_credits` and the ledger | the control group only |
| Needs | one confirmed payment | two groups of finished outcomes |
| May say | "paid through our address" | "estimated extra, with this range" |
| Never | extra, earned, caused | a single number without a range |

### Control group

A setting of each shop, 0 to 50%, off at the start; 10% is the proposal. A new share starts a new group in the calculation. Below 100 finished purchases in either group only the counts are shown.
To see a rise from 8% to 12% paid (range of 95%, chance of 80% to see it):

| Left alone | Control | Contacted | Together |
| --- | --- | --- | --- |
| 50% | 880 | 880 | 1,760 |
| 20% | 491 | 1,962 | about 2,450 |
| 10% | 419 | 3,768 | about 4,190 |

**Correction, 27 December 2026:** the row for 20% said 2,453 contacted and 2,950 together. C1 found it; the first number was already the sum.

A simulation can show that these methods find a known truth. It never shows what a real shop earns.

### How C1 works it out, and what differs from the specification

- **Range:** Wilson limits with Newcombe's method for the share, and the same form for money with known prices (`DEC-228`). Resampling, as the specification says, held the truth in only 85 to 88% with about 100 purchases left alone.
- **Weights:** a purchase counts with the inverse of its stored probability, on every level of the table.
- **Words:** an unclear result is `difference_not_known`, never "no effect".
- **Looks:** one planned look. Ten looks at a shop without any effect "found" one in 14.1% of the runs.
- **Result (SIMULATION, declared in `b7e9309`, run once):** 48 of 48 checks. **Against it:** a simple rule "give the hint that fits the cause" beat the learner in one of three worlds (Rs 635 to 603 a purchase); with 8 failed purchases a day it reached 15% and 45% of the possible gain, and in one world stayed below the best single option; with 4,190 purchases and a real rise from 8% to 12% the money showed it in only 14% of the runs, the share in 73%.
- **Chosen by us and not measured:** the order of the short list, "close" at 20% of the draws, and that an answer of the strategist gives its option the largest probability. "No contact" is on most lists, so in the state *exploring* 5% of the contacted purchases are not written to, on top of the control group.
