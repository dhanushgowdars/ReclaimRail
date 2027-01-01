# Plan: outages, other ways to pay, repeated failures, choice of the step

1 January 2027, session C. Follows from the [report](README.md). Rows: AR-02, AR-03, AR-04, AR-05, AR-07, AR-09, AR-11; EFF-03, EFF-04, EFF-08.

**Decided by the owner on 1 January 2027:** packages **1 and 3 are approved** for session A after [76](https://github.com/dhanushgowdars/ReclaimRail/pull/76) is merged: [`PACKAGES-1-AND-3.md`](PACKAGES-1-AND-3.md). **Package 4 is not approved** until evidence is reviewed. All seven
packages stay in the roadmap. For package 2 only the checklist is prepared: [`PACKAGE-2-TEST-MODE.md`](PACKAGE-2-TEST-MODE.md).

**Nothing here is built.** No simulation, model, Razorpay call or change of a rule belongs to it. Session A writes every product
file; session C writes the measurement. Labels [LOG], [CODE], [DOC] as in the report. All counts are SIMULATION, with invented customers.

## 1. Who already does what

Compared on 1 January 2027 with the code of [76](https://github.com/dhanushgowdars/ReclaimRail/pull/76), and confirmed by session A the same day.

| Part | Where | This plan |
| --- | --- | --- |
| Rule for the sentence, the sentence on the page, hint stored with the address, three options on the shared list, closed words for what a customer named, mode of the strategist | **76, session A.** Built, off by default, not merged | **uses it, repeats nothing.** It was step 1 of the report |
| Connecting words with payments, reading experiment | [77](https://github.com/dhanushgowdars/ReclaimRail/pull/77), session B | not touched |
| Advice after a **second** failure | nobody | package 1 |
| Order of the ways to pay inside Checkout | nobody | package 2 |
| Another way to pay during an outage | nobody | packages 3 and 4 |
| One table that chooses, and its measurement | nobody | packages 5 and 6 |

Packages 2, 4, 5, 6 and 7 each still need the owner's yes.

## 2. What the code does today, and why it matters

| | Finding [CODE] | What it means | Size [LOG], best reminder |
| --- | --- | --- | --- |
| **a** | After a second clear failure the sentence goes away and no new one comes. On purpose in 76: the hint is written once | The customer loses the advice when it is needed most | 94 came back and could not pay: 58 failed once more, **36 more often** |
| **b** | The sentence and Checkout are not connected. Checkout gets no display settings | "Pay in another way" stands on the page, and Checkout may still lead with the broken one | 56 of the 94 have another way |
| **c** | **While the customer's first way to pay has a serious outage, our page lets nobody pay, also not with a card that works.** The rules use the method of the failed payment. No new address is made either | We hold back a customer who could pay now. Read in the code by A and C, run by nobody | 61 of 92 customers hit by an outage have another way |
| **d** | After an outage the cases restart in steps. That part exists | "Write when it is over" needs no new machine | 65 of 92 still want it then |
| **e** | The plan ignores the choice; the strategist is asked by nobody | A cleverer chooser changes nothing before the steps exist | - |

### Corrected on the same day: rule 30 is the larger hold

The first version of this plan did not say how few failures count as over. Only `incorrect_pin` and `insufficient_funds` do. All others wait 24 hours and then need a person, with or without an outage.

- **Of the 92 customers hit by an outage, 0 had such a clear failure** [LOG]. So the outage rule was hardly ever the only thing that held them, and the 61 and 65 above are **not** what package 4 could win. As it is written below, package 4
  would have helped none of them. It could help only somebody whose clear failure happens to fall into an outage.
- **Of the 94 who came back and could not pay, 24 had one.** Packages 1 and 2 reach these early. The others get the advice only after the 24 hours and a person's yes.
- That is why package 3 counts apart what **only** the outage held.

**A limit that stays:** for 40 of the 94 the first reason was vague or uncertain. Rule 30 makes them wait 24 hours, so no advice on the page reaches them early. For 42 the reason names another
way (without risk checks). **42 is the most that packages 1 and 2 can reach there, most of them late, not what they will win.** By the simulation's assumptions few follow advice.

## 3. Packages in order

| | Package | Changes a safety rule? | Needs first | Writer |
| --- | --- | --- | --- | --- |
| **1** | Advice after another failure. **Approved** | no | 76 merged | A |
| **2** | The fitting way first in Checkout | no | 1; one look in Test Mode | A |
| **3** | Outage: count what we hold back. **Approved** | no, it only counts | 1 | A |
| **4** | Outage: pay in another way now. **Not approved** | **yes** | 2 and 3; evidence reviewed; **owner's decision about the rule** | A |
| **5** | One fixed table chooses the step | no | 1, 2; 4 only if approved | table B (`DEC-300`), rest A |
| **6** | Measure it fairly | no | world repaired, frozen plan, **approval for one run** | C |
| **7** | Learning, then a strategist | no | 6 passed, real outcomes | A and B |

1 comes first because it needs no answer of Razorpay and no new rule. 3 comes before 4 so that the owner decides with a number.

### Package 1: advice after another failure (AR-02, AR-03)

- **Does:** after a new clear failure the page shows the sentence of the **newest** diagnosis, by the unchanged rule of 76. No fitting diagnosis: no sentence.
- **How:** a new row beside the address for each sentence, never a change of the stored one. Order, amount, end, approval and number of messages stay. The audit trail says which sentence was shown when. One migration.
- **Not in it:** a sentence that rests only on "failed twice". `DEC-302` (a) allows a hint only for a documented cause. It is question 3 below.
- **Accepted when:** `incorrect_pin`, then `insufficient_funds`: first "check your details", then "another way". A vague or risk reason after a clear one: no sentence. A stop, payment, dispute, outage or closed page: none. Two
  openings at once: one row. The switch off: as before, byte for byte. Migration up, down, up with rows.
- **Stop if** a page ever shows the sentence of an older failure.

### Package 2: the fitting way first in Checkout (AR-03)

- **Does:** with the hint `other_method`, Checkout lists the other ways before the one that failed. **Nothing is hidden,** so a wrong hint costs one tap.
- **How:** the server sends one closed word, the method that failed. The page makes the `sequence` from it and keeps Razorpay's default list. Razorpay documents [`sequence`, `preferences` and
  `hide`](https://razorpay.com/docs/payments/payment-gateway/web-integration/standard/configure-payment-methods/understand-configuration.md) [DOC].
- **`retry` stays off.** Our look between two tries protects against a second payment.
- **First, one look in Test Mode,** after the current run is finished and with its own yes: does the order change, does everything stay usable, what happens with a method the shop does not have?
- **Accepted when:** browser tests for each method, an unknown method, no hint, and a Checkout that ignores the setting. Every method stays reachable.
- **Stop if** Checkout leaves out a way that the shop has, or the look shows that Checkout already does this by itself. Then the sentence is enough.

### Package 3: outage, count what we hold back (AR-09)

- **Details and tests:** [`PACKAGES-1-AND-3.md`](PACKAGES-1-AND-3.md). The policy is asked a second time without the outage, and the answer is only stored.
- **Does:** stores for each step that the outage rule refuses, not only for openings: which way was broken, how sure the match was, whether another way was healthy as far as we know, and how the purchase ended. The answer of the page stays `cannot_check`.
- **Why:** nobody knows how often this happens in real shops. Outages are probably rarer than in the simulation (report, section 7).
- **With it:** look in the Dashboard whether the [simulator for outages](https://razorpay.com/docs/webhooks/validate-test.md) [DOC] is there. Looking changes nothing; using it needs a yes.
- **Accepted when:** each refused opening is counted once; "not sure" is its own group; no number, name or full address of a payment account is stored.
- **Stop if** almost nobody is held back. Then package 4 is not worth a changed rule.

### Package 4: outage, pay in another way now (AR-09). **Waits for the owner**

This **loosens a safety rule** (`INCIDENT_CIRCUIT_BREAKER`), not only a text. An order has no method of its own, so our page alone cannot keep the broken way closed.

| Situation | Proposed answer |
| --- | --- |
| Razorpay or our detector names exactly this bank, network or app, the failure was clear, another way is healthy | page opens; Checkout **hides** the broken way; sentence "You can also pay in another way." |
| Not sure that the outage hit this payment | as today |
| The outage is global, or there is no healthy way | `cannot_check`, as today |
| A payment is undecided, or its reason is vague | `wait`, as today. **An outage never turns "unknown" into "failed"** |
| The outage ends | the steps that exist; at most the messages that exist; never a promised time |

- **Only the opening by the customer changes.** We still write to nobody during an outage.
- **Needs proof first:** that Checkout really enforces `hide` (Test Mode). If it only sorts, this package is dropped or comes back to the owner as a weaker one.
- **Accepted when:** each row above has a test, also an outage that begins or ends between the page and Checkout; the fresh read stays; 0 captured double payments in all replays.
- **Stop if** one undecided payment leads to an open page.

### Package 5: one fixed table chooses the step (AR-03, AR-04)

**Specified in [`PACKAGE-5-DECISION-TABLE.md`](PACKAGE-5-DECISION-TABLE.md). The owner agreed to recording in the shadow as its first form, after the dependencies. Not to be built yet.** It replaces the sketch below, which stays as it was. New there: with today's waits the table alone is expected to lose against a fast reminder in total sales;
only failures that are surely over can show a gain.

Today the rules stand in several places. One table, written down and versioned, makes them comparable. **First match wins.** It can only choose among what the policy allowed before.

| # | What is known | Step | Exists? |
| --- | --- | --- | --- |
| 1 | paid, undecided, vague, dispute, stop, no permission | as the policy says: wait, a person, or nothing | yes |
| 2 | serious outage of exactly this way | no message; page with another way | package 4 |
| 3 | an outage has just ended | the turn in the steps, then today's step | yes |
| 4 | clear failure, documented advice "another way" | original order with that hint | 76, then 2 |
| 5 | clear failure, documented advice "check details" | original order with that hint | 76 |
| 6 | clear failure again on our page | the hint of the newest failure, no extra message | package 1 |
| 7 | clear failure, no advice | original order without a hint | yes |
| 8 | nobody tried to pay | no message, until its own rule is approved (AR-08) | - |

- **A second message** wins little in the logs: 7 sales among 1,166 customers. Leaving it out after no visit is an **option to compare**, not a new rule.
- **No value in rupees decides here.** EFF-04 is answered "no" and stays so until a new result.
- **Stored from the first day:** version of the table, row, allowed steps, chosen step, its probability, outcome after 7 days, refund, stop, minutes of a person. Without that nothing can be learned later.
- **Accepted when:** every row and every border between two rows has a test; the same facts always give the same row; the policy is asked again before the step; with the switch off all stored plans stay the same.

### Package 6: measure it (AR-05, EFF-03, EFF-08)

- Section 9 of the report is the protocol. Order: harms and missing rivals into the world **in both directions**, the written test worlds, freeze, then **one** approved run.
- **Rival for packages 1, 2, 4:** the fast reminder on the original order. **Rival for 5 and every model:** the same reminder **with** the same hints and outage rule. Otherwise a rule's gain would be called intelligence.
- **The hint of 76 must be played as it is:** documented advice only, nothing after a risk check. The sum of Rs +653 in the report also counts risk checks, so the true rule reaches a little less.
- **What session C can prepare after a yes, without a run:** the declaration, the new world with its tests, and the rivals.

### Package 7: learning, then a strategist (AR-03, AR-04, EFF-03, EFF-07)

Opens only when all are true: packages 1, 2 and 5 are in use; package 6 beat its rival; a real group is left alone; more than 100 outcomes for each step compared; outcomes are joined correctly (T-77).
First the small table that learns, which exists in the shadow. A language model only where a customer's own words say something that no field holds. Both can only reorder allowed steps.

## 4. Kept in every package

Fresh read before every opening. Silence is never "not paid". The 24 hours. Approval by amount. At most two messages, only with permission. A stop wins at once. Amount and order never change. Every new switch is off by default.
Rules 1 and 2 stay off. Stage 2.6 stays locked. The clone of the Test Mode run stays at `7d96f44`.

## 5. Questions for the owner

1. **Packages 1 and 3 after 76 is merged?** **Answered: yes.**
2. **Package 4?** **Answered: not before evidence is reviewed.** Only real customers can give it, so not before a pilot shop.
3. **May the page say "You can also pay in another way." after two clear failures with the same method, when no cause is documented?** Open, and today without use: both clear reasons have a documented cause. Recommended: no.
4. **Package 6: may session C prepare the repaired world and its declaration, without playing it?** Recommended: yes; it can run beside A's work and shares no file with it.

## For session A

- Proposed tracker entries, all **open**: (i) no advice after a second failure; (ii) an outage of one way closes the page for every way; (iii) Checkout gets no display settings. Before and after: not measured. Evidence: section 2.
- The condition of `DEC-302` for 76 was "the second pilot has run or was put off". It ran and is closed (`DEC-311`), so this condition is met. The owner merges.
- Section 13 of the specification calls outage events in Test Mode an open blocker. Razorpay documents a simulator. Not tried.
- **Please put all seven packages into `MASTER-ROADMAP.md`** with their state: 1 and 3 approved, 2 checklist only, 4 not approved, 5 to 7 open. The owner asked that none is removed.
- Each package is one branch, one pull request, at most one migration, one after the other.
