# How ReclaimRail could earn more than a strong reminder

Research report, 1 January 2027, session C. EFF-03, EFF-04, EFF-05, EFF-08; AR-03 to AR-07, AR-09, AR-11; F-09, F-19, F-31.
**No simulation was played, no rule, simulator, baseline or setting was changed, and nothing here is approved.** Stage 2.6 stays locked.

Kinds of evidence, never mixed: **[LOG]** counted from the saved run of [`commercial_effect`](../commercial_effect/README.md) (SIMULATION, invented
customers); **[SUM]** arithmetic with the simulation's own assumptions; **[CODE]** read in this repository; **[DOC]** Razorpay's documents, read
on this day; **[SEARCH]** known only from a search result, source not opened; **[OPINION]** my judgement. Money is rupees for a set of
120 checkouts. Every [LOG] and [SUM] question was asked after the result was known, so it is a hint and no proof.

## 1. Answer in short

1. **The new rules could not win.** For all 1,604 customers that both decided about, rules 1 and 2 and the fast reminder on the original
   order chose **the same action** [LOG]. They differ in ten minutes and in a question to a person. Both can only cost.
2. **So the run did not test our intelligence.** No approach in it used the cause of a failure, another payment method or the end of an outage.
   The product cannot carry them out today either: its list holds today's step and "no contact" (T-159) [CODE].
3. **The best place to look is not a better message.** After the best reminder, 94 customers came back and their payment **failed again**.
   That is more than the 74 it won [LOG]. Another 543 unpaid checkouts, 361 of them failed
   payments, had no permission to be written to.
4. **First step: a better payment page, by plain rules:** name the method that will work, do not send people into an outage,
   and help while the customer is still there. The simulation's own numbers give the first part about **Rs +653 a set, but the range is -293 to
   +1,598** [SUM]. Promising, not shown.
5. **Machine learning: not now.** There is no real outcome to learn from, and a fixed table gets most of the gain in our own studies. A model
   must later beat that table, not a plain reminder.
6. **The simulator cannot settle it.** It knows no fraud, no dispute and no opt-out, a customer's annoyance costs almost nothing, and it
   leaves out the strongest rival of all: Razorpay's own retry in Checkout.
7. **Honest expectation [OPINION]:** a small extra income over a strong reminder is possible and will be hard to prove. The stronger case stays:
   paid once, checked before each contact, and far less work than our own rules of today.

## 2. Where the gaps come from [LOG]

New rules minus each strong baseline, split by what happened with the question to a person:

| | Fast, original order | Fast, links | 180 min, original order | 180 min, links |
| --- | --- | --- | --- | --- |
| **Money, all** | **-702** | **-665** | **+765** | **+788** |
| a person refused (19 checkouts) | **-586** | **-586** | -6 | -6 |
| a person said yes (77; for 38 the customer had already left) | -26 | -26 | -76 | -76 |
| nobody was asked (3,498) | -90 | -54 | +847 | +870 |
| First message after a failure, median: ours 26 min | 10 min | 16 min | 191 min | 198 min |
| **Minutes of a person, ours 282** | 100 | 110 | 90 | 100 |

- **Money against the fast ones:** 84% to 88% of the gap is the refusals, and that is **one** order of Rs 17,820. The rest is the ten minutes.
  This is no stable number: with other purchases it could be zero or twice as much.
- **Money against the slow ones:** the whole lead is speed. A timer can copy it.
- **Work:** the whole difference is approvals, 192 of our 282 minutes. The other 90 minutes (double payments, questions about a double debit)
  are the same for everybody, so work equal to a reminder is the best that can be reached, not less.
- **Per question:** the 102 questions cost about Rs 180 each, lost sales included. On an order of Rs 15,000 a question pays only if it
  stops a wrong or fraudulent one in more than about 1 of 80 cases. Nobody knows the real share.
- **Large orders decide everything:** 210 of 3,600 checkouts, 3 extra sales, 30% of all extra money of the best reminder.
- **At a margin of 20%** instead of the full price the gap to the fast order reminder is Rs -151 (-374 to +72), and the lead over today's rules
  Rs +724 (+357 to +1,091). No conclusion turns round.

### What the best reminder leaves behind [LOG]

Each checkout once. "Worth" is the price of the orders, **not** money that can be won.

| Where it stopped | Checkouts | Worth a set | What could help |
| --- | --- | --- | --- |
| paid at once, or later without us | 1,481 | 142,812 | nothing; leave them alone |
| won by the reminder | 74 | 5,604 | - |
| **came back, and the payment failed again** | **94** | **10,512** | **right method, right moment** |
| came back too late | 212 | 23,123 | be there earlier; offer held longer by the shop |
| **no permission to write** | **543** | **49,496** | **help on the shop's own page; no message needed** |
| permission, but never written to | 149 | 14,682 | the offer ended or the shop cancelled first; 18 messages could not be sent |
| no reaction | 1,019 | 100,629 | mostly nothing; more messages annoy |
| paid, then returned or too late | 28 | 2,096 | - |

More messages are not the way: 1,166 second messages went to customers among whom only 7 were won, and a second message annoys 1 in 10
by assumption. After an abandoned checkout 747 messages won **one** sale.

## 3. Less delay and fewer questions, without less safety

Ordered by safety, the safest first. "Owner" means that an owner's decision is needed before it is used.

| # | Change | Why it is safe | What it can bring | Needs |
| --- | --- | --- | --- | --- |
| A | **Help on the page right after the failure.** The shop's page asks us at once: fresh read, then the original order with advice | nobody is written to, so no permission is needed; the customer acts; the order can be paid once; the fresh look stays before every try | can reach the 361 failed payments without permission and those who leave early; no person | clear failures: a contract with the shop's page. **Unclear failures: owner,** rule 30 and `DEC-200` |
| B | **Decide before the customer waits.** The person sees a large case while the fresh read runs, and the letter is ready | changes no right, only the order of work | part of the 38 answers that came too late | small work |
| C | **One standing yes for a narrow case:** original order, unchanged amount, clean read, no dispute or message, up to a limit and a number a day | bound to exact facts; any new fact ends it; it can be taken back at once | most of the 192 minutes | **owner:** it changes who approves; invariants 12 to 14 must be kept and tested |
| D | **No question for a clear failure on the original order,** whatever the amount, up to a set limit | the customer already chose this amount; the order exists; we move no money | the same minutes, simpler than C | **owner;** first count what such questions ever stopped |
| E | **Shorter wait after unclear failures outside Test Mode** | only with Razorpay's written answer (EFF-06, step 1) | the largest gain over today's product | **owner** and Razorpay. Not before |

**Not proposed:** dropping the fresh read, treating a vague reason as "not paid", writing without permission, a third message, or an approval by silence.
C and D are alternatives. I would choose D for the original order and keep the question for conflicts, disputes and possible double payments.

**One thing our page lacks today [CODE]:** our payment page switches Razorpay's retry off (`pay-page.tsx`), on purpose: a second try inside Checkout would
skip our look at the first one. That is right. But the customer also loses Razorpay's hint to the next best method, and our page puts nothing in
its place. Any shop with plain Checkout has that hint.

## 4. Outages and advice about the method

**What exists [CODE]:** downtime notices are typed, stored and matched to a payment; an outage of our own detector or a notice can pause recovery; it
restarts in steps. The pause by a notice and the reading of the list are off. **Missing:** advice to the customer. Today an outage only makes us wait.

**What Razorpay offers [DOC]:**

- Notices name method, bank or UPI app and severity, and recommend an action: [warn about it or disable it and offer
  alternatives](https://razorpay.com/docs/api/payments/downtime/entity.md).
- Checkout can [reorder, highlight or hide methods](https://razorpay.com/docs/payments/payment-gateway/web-integration/standard/configure-payment-methods/understand-configuration.md).
- By default Checkout itself [suggests the next best option](https://razorpay.com/docs/payments/payment-gateway/features.md) after a failure, "based on the reason for the
  failure and the customer's past transaction history". It knows more about the customer than we ever will.
- **Test Mode has a [downtime simulator](https://razorpay.com/docs/webhooks/validate-test.md),** being rolled out to shops in India. Section 13 of the specification still
  lists this as an open blocker. Somebody with the Dashboard must look whether our account has it. Nothing was tried.

**What the logs say about outages:** 110 failures with permission, 18 bought anyway, 92 needed help.

| Of the 92 | |
| --- | --- |
| still want it when the outage ends | 65 |
| have another method | 61 |
| would change it only when advised | 18 |
| won by the fast reminder, by the 180-minute one, by the new rules | 8, 10, 6 |

So **both** answers are needed, in this order:

1. *Another method works:* say so at once. Do not wait.
2. *No other method, or not taken:* write **once** when the end is confirmed, in the staged order that exists, and only if the purchase is still valid.
   Never promise a time. If the end is not confirmed, fall back to the normal reminder.
3. *Not sure whether the outage hit this payment:* say nothing about an outage. What is not sure stops nothing today, and that stays.

**Advice by reason.** The product's table already names the hint; it is not carried out (`domain/strategy/options.py`).

| Visible reason | Advice | In the simulation, same method now / another |
| --- | --- | --- |
| instrument unusable | another method | 2% / 85% |
| limit reached | another method, or after midnight | 3% / 85% |
| bank or app down | another method, else after the end | 5% / 85% |
| not enough money | another account or card; no wording that shames | 8% / 55% |
| declined by the bank | another method | 15% / 80% |
| wrong PIN or details, cancelled | try again, no advice to change | 85 to 90% / 90% |
| vague or unknown | **no cause is named;** show all methods | unknown |

**How much?** Of 183 visits after a failure 94 were not paid. In 68 the shop can see a reason that fits. Only **15** of these customers would change
their method when advised and not by themselves. Their expected sales, minus the ones that could be lost, are Rs +653 a set (-293 to +1,598)
[SUM]. This is small because the simulation lets advice change so few people. It does not count a second try, customers who were never
written to, or better timing. The share who follow advice is an **assumption** (35% by themselves, 65% with advice); nobody measured it.

## 5. Value, ranking, timing and choice

**The right number** is not "how likely will they pay" but "how much does our step change":
`(chance with step - chance without) x amount x margin - message - minutes of a person - expected harm`.
Every chance in it is unknown for real customers. `NOT_CALIBRATED` stays on all of it.

| Question | Finding | Recommendation |
| --- | --- | --- |
| **Rank cases by value?** | A message costs Rs 0.25 and there is no limit on them, so an order of cases wins nothing. Only a person's time is scarce. "Large amounts first" had no proven gain (`DEC-168`); EFF-04 is answered "no" | Rank only the queue of the person, by time left first, then by amount. Keep EFF-04 closed |
| **Leave some alone?** | The best reminder wrote to 1,508 customers; 98 would have bought anyway. This saves annoyance, not money | Cut the weakest first: the second message after no visit, and abandoned checkouts. Test it against annoyance |
| **Time for each customer?** | Most shops see a customer once, so there is nothing to learn from. Speed explains the whole lead over slow timers | The moment of the failure, when they are at the screen. Then events: end of the outage, a date the customer named. No personal model |
| **Abandoned checkouts** | A large field study found that reminders within an hour **lowered** purchases and those after one to three days raised them ([Li et al.](https://journals.sagepub.com/doi/10.1177/0022242920959043)) [SEARCH] | Keep the day of waiting. Never copy the speed of failed payments to abandoned ones |
| **Choose between steps?** | This is where approaches can really differ: advice, moment, or silence | A fixed table first (section 4), then learning inside it |

## 6. Would a model help?

| Approach | Good for | Data it needs | Judgement |
| --- | --- | --- | --- |
| **Fixed table by reason, outage and permission** | the first large part of the gain | none | **build first; it is the rival of all others** |
| Predict who will pay | reports | labelled outcomes | **no:** it finds those who pay anyway. In retention, [targeting by risk was worse than by effect](https://www.ama.org/2019/04/24/escarzas-retention-futility-targeting-high-risk-customers-might-be-ineffective-wins-2018-award/) [SEARCH] |
| Small Bayesian table with a control group (C1, built, in the shadow) | learning which of 2 to 4 steps works for a class of causes | hundreds to thousands of outcomes for each class | **second,** once steps can be carried out |
| Contextual bandit | many options, fast feedback, large traffic | very much traffic; outcome here only after 7 days | later. Adyen uses one for [retries of subscriptions](https://adyen.com/knowledge-hub/rescuing-failed-subscription-payments-using-contextual-multi-armed-bandits), where retries need no customer [SEARCH] |
| Uplift model (two models, causal forest) | different effects for different customers | random assignment and tens of thousands of purchases | later, across many shops. One public test set has [14 million](https://arxiv.org/abs/2604.06123) customers [SEARCH] |
| Language model | words of a customer, conflicting evidence | independent messages | only where such words exist (AR-03); never for chances |

**Our own evidence:** in study C1 (SIMULATION) a plain hint rule brought 73% and 57% of everything the best possible choice could add in a large shop. In a
small shop the learner was **worse** than that rule (454 against 623, and 470 against 558 rupees a purchase).

**Purchases needed in each of two groups** (two-sided 5%, 80% chance to see it):

| Share paid | 20% to 25% | 20% to 22% | 10% to 12% | 10% to 11% |
| --- | --- | --- | --- | --- |
| Purchases in each group | 1,091 | 6,507 | 3,838 | 14,748 |

To show that two halves of the customers react differently needs about four times as many if that difference is as large as the effect
itself, and sixteen times if it is half as large. A shop with 1,000 failed payments a month needs over a year to see 20% against 22%. **Therefore a model for one small
shop cannot be justified.** To be recorded from the first day: allowed steps, chosen step, its probability, reason, method, outage, hour, amount band,
outcome after 7 days, refund, dispute, opt-out, minutes of a person. Nobody's name or number.

## 7. Does the simulator model harm and cost well enough? No

| Subject | In the simulator [CODE] | Good enough? | Who is favoured today |
| --- | --- | --- | --- |
| Double payment, captured | yes: 10 minutes, Rs 150, fee, refund | mechanism yes, size unknown; 0 to 2 cases in 3,600, too rare to compare | nobody clearly |
| Double debit for a while | counted; 30% ask the shop; no value for days without the money | partly | approaches that act fast |
| **Rivals' safety** | every reminder borrows our fresh read, our withdrawal of links and our search for double payments | right for a comparison of choices, **wrong as a picture of a simple tool** | the reminders |
| **Fraud** | none | no | whoever asks nobody |
| **Disputes, chargebacks** | none | no | whoever asks nobody |
| **A person's judgement** | says no to 1 in 10 right requests by chance, also no when paid or ended | no: apart from that the person can only cost | whoever asks nobody |
| **Annoyance** | the customer gives up **this** purchase. No later purchase, no complaint, no bad review | no | whoever writes more |
| **Opt-out** | none: permission never changes | no | whoever writes more |
| Customer's words, promises | none | no | reminders; we stop for them |
| **Costs of the shop** | message, minutes, fee. No margin, no set-up, no price of the product | no | us, the larger system |
| **Razorpay's own retry** | 40% try again at once, **with the same method** | no: in reality Checkout suggests another | us, if advice were added now |
| Share of outages and silent banks | 20% of failures | doubtful: a report on November 2026 puts technical UPI declines at [0.25%, others at 11.29%](https://lapaasvoice.com/upi-technical-declines-fall-to-0-25-across-top-20-banks-in-november/) [SEARCH, second hand, UPI only] | us, if outage rules were added now |

The errors go both ways. **Correcting only the ones that hurt us would be tuning.** All rows are corrected together, before any new approach is
played, or none.

## 8. What no simulation can tell us

- Whether a real customer follows advice about a method, and whether our page adds anything to Razorpay's own hint.
- How often a person stops a real mistake or fraud, and how often they are wrong.
- What an annoyed customer buys next year; how many opt out; how often a dispute follows.
- Whether shops trust and use the page, and what setting it up costs them.
- The real share of vague reasons, outages and late successes.
- The worth of a proof in a dispute. Our receipts may help there; nothing measured.

The first needs Test Mode for "does it work" and real customers for "does it help". A simulation can show only **under which assumptions**
we would win. That map is its proper use, and the specification says so too.

## 9. A fair evaluation. Proposal: not approved, not declared

**Rule above all:** rivals, world, measures and thresholds are written and frozen before our new approach is played in it. Another person or
session writes the world than the one that writes the approach.

**Baselines.** Each later one is stronger. We claim only against those we beat.

| | Baseline |
| --- | --- |
| B0 | nobody writes |
| B1 | Razorpay's own Checkout retry with its next best option, no message |
| B2 | B1 and a reminder after 5 minutes on the original order, no person |
| B3 | B2 with the fixed hint by reason |
| B4 | B3 that also writes at the end of an outage |
| B5 | the best fixed wait and hint, chosen on **other** purchases |
| B6 | today's product |

The product is judged against **B2**. Any intelligence is judged against **B4 and B5**, which already have the same advice. Otherwise the gain of a
rule would be sold as the gain of a model. Each baseline is played twice: with our safety checks, and as a simple tool without them. The second
shows what the safety is worth.

**Worlds.**

- **200 independent worlds.** Each draws *all* assumptions at once from written ranges and gets its **own** purchases. The world is the unit of the
  statistics. In the last run 50 worlds shared ten sets, so they were not 50 proofs.
- Three differently built models of a customer, one of them by somebody who does not know our rules.
- Ranges from sources where there are any; otherwise wide, and marked as assumptions.
- **Test worlds that must come out right:** messages have no effect (nobody may win); advice has no effect (ours must equal B2); messages do harm
  (silence must win); a person is right; a person only guesses; much fraud; almost no outages; nearly all reasons vague.

**Measures.**

| | |
| --- | --- |
| Main | money at the shop's margin, after fees, messages, minutes, complaints, disputes and lost later purchases, for each eligible purchase |
| Must not be worse | captured double payments, messages after a known payment, opt-outs, annoyed customers, disputes. Zero messages without permission |
| Second claim | minutes of a person: at most those of B2 plus 10% |
| Always shown | range, share of worlds ahead, result without the three largest gains, result below Rs 10,000, by cause, all losses |

**When is it a yes?** Whole range above zero against B2 **and** ahead in at least 70% of the worlds **and** no harm worse. Questions in a fixed order; after the
first no, nothing more is claimed. One run. A missed result is published.

**Size.** With the spread of the small estimate above, Rs 653 would need about **120 sets** of 120 checkouts; with the larger spread seen between
approaches about 200. The last run had 30. So 200 worlds of 120 checkouts is the smallest sensible run.

**In a real shop,** the only proof of income: chance sends each failed purchase to *left alone* (10%), *B2* (45%) or *ReclaimRail* (45%). Everybody counts, whatever
happened. Seven days, then one day for late reports. One planned look. About 6,500 purchases in each of the two large groups for a rise from 20% to
22%. Needs a pilot shop, the owner and customers' permissions.

## 10. Plan, in order of priority

Nothing here is started. Session A gives numbers and places it in "Final order: four passes". Each step ends if its stop rule is met.

| P | Step | Belongs to | Before it | Stop if | Decision |
| --- | --- | --- | --- | --- | --- |
| **1** | **Carry out the advice.** The page shows the method that fits the reason, and puts it first in Checkout. Off by default. The fresh look and "retry off" stay. Text for vague reasons names no cause | AR-02, AR-03, T-159, F-16 | contract (session A) | one wrong or invented cause is shown in the tests | owner: scope |
| **2** | **Outage advice:** another method now, else once after the confirmed end | AR-09, F-09 | 1; look for the downtime simulator in the Dashboard | advice appears for a payment that the outage did not surely hit | owner: notices on in Test Mode |
| **3** | **Count what questions ever stop,** then choose C or D of section 3 | AR-06, EFF-05 | none | a question stopped a real wrong action of that kind | **owner** |
| **4** | **Repair the simulator in both directions** (section 7) and freeze rivals and worlds. New version beside the old one; old results stay | AR-05, EFF-08 | other author for the worlds | a test world comes out wrong | owner: work and plan |
| **5** | **Declare and play once** the comparison of section 9 | EFF-03, EFF-08 | 1, 2, 4 | the result is no: publish, drop the claim about income | owner: one run |
| **6** | **Help on the page right after the failure,** first for clear failures | AR-07, AR-10 | 1; a shop page that asks us | it delays a customer who would have paid anyway | owner for unclear ones |
| **7** | **Pilot shop with a group left alone** | AR-11, EFF-08 | 1, 3, consent, Live Mode (not approved) | harm is worse at the planned look | owner |
| **8** | **Learning** among the steps that can be carried out | AR-04, EFF-04 | 7, over 100 outcomes, B4 as rival | not better than B4 | owner |

**My recommendation:** approve steps 1 and 2 as one small piece of work, and step 3 as a count. They are useful to customers even if they earn
nothing extra, they make our page at least as good as plain Checkout, and they are the first thing on which ReclaimRail and a timer really differ.
Step 4 can run beside them, in other hands.

**Until step 5 is done** the submission should not say that we earn more than reminders. It may say, always as a simulation: more than doing
nothing, and 82% less work than our rules of today.

**What would prove this report wrong:** customers ignore advice about the method; Razorpay's own hint already does all of it; or outages and
documented reasons are rare in real shops. Steps 1 to 5 would show the last two, only step 7 the first.

### Added after the comparison with pull request 76

Session A had built the larger part of step 1 in [76](https://github.com/dhanushgowdars/ReclaimRail/pull/76) before this report was finished. So step 1 is **not built twice**. What is left, and the order from now on, stands in
[`PLAN.md`](PLAN.md). Also found then: while the first way to pay has a serious outage, our page lets the customer pay in **no** way, although the other ways may work.

**Added with package 5:** today's product, with its waits, ends Rs 3,835 a set behind the fast reminder (range -6,244 to -1,425; SIMULATION). Rs 3,817 of it comes from failures that wait 24 hours. See [`PACKAGE-5-DECISION-TABLE.md`](PACKAGE-5-DECISION-TABLE.md).

**Correction to sections 3 and 4:** the outage rule is rarely the only hold. Of the 92 customers hit by an outage, **none** had a failure that our rule 30 treats as over, so the 24 hours would have held them too. What section 4 says about another way
"at once" needs a changed rule 30 as well, and nobody proposes that here.

## 11. Limits of this report

- One saved run, few sales: 74 won by the best rival. One order of Rs 17,820 moves most numbers of section 2.
- Sources marked [SEARCH] were not opened: this environment does not reach the sites, or only a summary was read. Check them before quoting.
- No real customer, shop, fraud or dispute stands behind any number.

`python -m studies.incremental_value.build` works the numbers of [LOG] and [SUM] out again and compares them with `results.json`.
