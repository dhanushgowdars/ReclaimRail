# The larger commercial comparison: the result

1 January 2027. EFF-03, EFF-05, EFF-08; AR-05, AR-06, AR-07; F-31, F-37; T-20. **SIMULATION: invented customers, no income of a
shop.** The owner approved one run of plan `acaedd9b864e`. It was played once, in 41 minutes: all 4,800 runs, no crash, nothing
added or repeated. **No rule of the product changed.** The new rules are simulated rules, not the product.

## The three answers

Money is in rupees for a set of 120 checkouts, rules 1 and 2 together minus the other approach, 30 sets, with a 95% range.

| | Question | Answer | Number |
| --- | --- | --- | --- |
| 1 | More than nobody writing? | **yes** | +4,737 (+2,748 to +6,726), 28 of 30 sets |
| 2 | At most half of a person's minutes under today's rules? | **yes** | 282 minutes instead of 1,560, 82% less |
| 3 | More than link reminders, slow and fast? | **no, missed** | slow: +788 (-1,175 to +2,751). Fast: -665 (-1,897 to +566) |

Nothing forbade a claim: no message without permission, none after a known payment, no double payment by recovery.

**In one sentence:** the new rules are clearly better than today's rules, in money and in work, and **not shown to be better than a
simple timer**. A timer that writes after 5 minutes was slightly ahead and needs less work.

## Against each approach

| New rules minus | Money a set | Sets ahead | In words |
| --- | --- | --- | --- |
| nobody writes | +4,737 (+2,748 to +6,726) | 28 | more |
| link reminders, 180 minutes | +788 (-1,175 to +2,751) | 14 | no clear difference |
| link reminders, 5 minutes | -665 (-1,897 to +566) | 4 | no clear difference |
| original order, 180 minutes | +765 (-1,187 to +2,716) | 14 | no clear difference |
| **original order, 5 minutes** | **-702 (-1,930 to +527)** | **2** | no clear difference; behind in most sets by the small cost of asking a person |
| today's rules, original order | +3,133 (+1,124 to +5,142) | 25 | more |
| rule 1 only | +1,174 (+494 to +1,854) | 29 | more |
| rule 2 only | +2,846 (+851 to +4,841) | 22 | more |
| real services as they are, links | +3,338 (+1,327 to +5,348) | 25 | more |

Only the first two rows after "nobody writes" and the minutes were questions of the plan; the others are description, and no range is
corrected for their number.

## Customers and work, all 3,600 checkouts

| | Sales | Messages | Annoyed customers | Messages after a payment | Double payments by recovery | Tasks | Minutes | Answers after the customer had left |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| nobody writes | 1,427 | 0 | 0 | 0 | 0 | 8 | 80 | 0 |
| links, 180 min | 1,484 | 2,571 | 123 | 0 | 1 | 10 | 100 | 0 |
| links, 5 min | 1,499 | 2,672 | 126 | 1 | 2 | 11 | 110 | 0 |
| original order, 180 min | 1,485 | 2,574 | 123 | 0 | 0 | 9 | 90 | 0 |
| original order, 5 min | 1,501 | 2,674 | 125 | 1 | 0 | 10 | 100 | 0 |
| today's rules | 1,460 | 2,305 | 111 | 0 | 0 | 744 | 1,560 | 598 |
| rule 1 only | 1,486 | 2,441 | 112 | 0 | 0 | 1,000 | 2,072 | 338 |
| rule 2 only | 1,463 | 2,462 | 122 | 0 | 0 | 88 | 248 | 56 |
| **rules 1 and 2** | **1,498** | **2,619** | **125** | **2** | **0** | **105** | **282** | **45** |
| real services | 1,459 | 1,612 | 81 | 0 | 0 | 930 | 2,076 | 706 |

- **Customers:** 71 customers bought who would not have, and none was lost. Beside the reminders nothing is better for
  customers. Against today more of them are annoyed, 125 against 111, because more messages go out. Two messages came after a payment
  that nobody could know of. All double payments by recovery came from links; they are too few to compare.
- **Work:** much less than today, but **about three times the minutes of a reminder** (282 against 90 to 110).

## Where the new rules lose

- **Against the fast original-order reminder: 4 sales lost, 1 won.** One of them is most of the gap: an order of Rs 17,820 after an
  outage, where the simulated person said no. The reminder asked nobody and sold. That one order is about Rs 580 of the Rs 702 a set. Of the other three,
  two got our message about ten minutes later and one a minute later, and they did not buy.
- **Asking about large amounts:** 102 questions, 19 refused, 45 answered too late. The simulated person refuses one request in ten although it was
  right, so here the question can only cost. What it protects from, fraud or a mistake of the shop, does not exist in this simulation.
- **Against the slow link reminder:** 22 sales won, 8 lost. 5 of the 8 came after an outage: who writes after 15 minutes reaches the customer
  while the bank is still down. Without our three largest gains the lead is gone: Rs -279 a set.
- **Small gain against nobody too:** without its three largest gains Rs +3,402 a set is left.

## Other worlds

Against nobody and against today's rules the new rules were ahead in all 50 worlds. Against the fast reminders, links and original order, they were
**not ahead in any of the 50**, against the slow ones not in 45. This is weaker than it looks: all worlds use the same first 10 sets, and the
lost order of Rs 17,820 is one of them. In these 10 sets we were behind in the default world too (Rs -2,222, -2,215 and -1,231). That is a
fault of the plan: other sets for the worlds would have said more.

## Asked afterwards. Hints, no claims (`afterwards.json`)

- **Only amounts below Rs 10,000:** level with the fast reminders (Rs -90 on the original order, -428 to +249; Rs -54 on links, -395 to +288).
  Against the slow links Rs +870 (+28 to +1,713), a hint that speed helps.
- **Rule 1 brings most of the money** (Rs +1,959 over today, +122 to +3,796) but alone it means more work, because more questions are asked in time.
  Rule 2 alone brings Rs +288 (+190 to +385) and takes the work away.
- **The real services as they are earn less than slow link reminders:** Rs -2,550 a set (-4,385 to -714). This agrees with the older
  simulation (EFF-08).
- The services and the simulated rules of today differ by Rs -204 (-470 to +61), so the simulated rules are a fair picture of the product in money.

## What may be said, and what not

- **May:** "In a simulation, rules 1 and 2 earned more than sending nothing, and more than our rules of today with 82% less work for a person."
- **Not:** more than simple reminders; less work than reminders; better for customers; anything about a real shop or about today's product.
- **For the product:** in this world what earns is writing **soon**. The rest of ReclaimRail must be judged by what it prevents and
  proves (fresh checks, one payment, a traceable decision), not by more sales. The reminders here borrow our fresh check and our search for double
  payments; a real simple tool may have neither.
- A larger run against the slow reminders is not worth it: with this spread about 350 sets would be needed for a difference of Rs 788, and the
  fast reminder stays ahead.

## Check it again

`python -m studies.commercial_effect.study check`, `... .report` and `... .afterwards` work everything out from `logs.json.gz`. The logs of the 300 runs in
the default world are there; of the 4,500 runs in other worlds only the sums were kept, as planned.

---

# The plan, as it stood before the run

### What would be played

30 new sets of 120 checkouts, the same customers and the same luck for everybody.

| Approach | First message after a clear / unclear failure | A person decides |
| --- | --- | --- |
| nobody writes | never | never |
| link reminders, slow | 180 / 180 minutes | never |
| **link reminders, fast** (new) | 5 / 5 minutes | never |
| reminders on the original order, slow | 180 / 180 minutes | never |
| **reminders on the original order, fast** (new) | 5 / 5 minutes | never |
| today's rules, original order | 1 minute / 24 hours | unclear failure, or from Rs 10,000 |
| rule 1 only (new) | 1 / 15 minutes | as today |
| rule 2 only (new) | 1 minute / 24 hours | from Rs 10,000 |
| **rules 1 and 2** | 15 / 15 minutes | from Rs 10,000 |
| the real services as they are: links, AI off | 1 minute / 24 hours | as today |

Messages go out only between 9 and 21 h, at most two, after a fresh read, in every approach.

### The questions, and when the answer is yes

| | Question | Yes only if |
| --- | --- | --- |
| 1 | Do rules 1 and 2 earn more than nobody writing? | the whole 95% range is above zero |
| 2 | Do they need at most half of a person's minutes under today's rules? | the whole range says so |
| 3 | Do they earn more than link reminders? | the whole range is above zero against the slow **and** the fast ones |

They are answered in this order, and after the first no nothing more is claimed. One message without permission or after a
known payment, or more double payments by recovery than today's rules or slow links, forbids every claim. A missed answer is
published as it is. Nothing is added or repeated after the first result.

### Read this before approving

- **It cannot show that we are better than every reminder.** A reminder that opens the original order after 5 minutes uses the same
  way as rule 1, and here also the same fresh read and the same search for double payments. Our new rules differ from it only by
  10 minutes more and by a person for large amounts. So they can hardly earn more. It is played and shown, and expected to be level or
  ahead. What may be claimed at best: more than nobody writing, half the work, more than **link** reminders.
- **Question 2 is nearly decided by the rule itself:** who is not asked has no work. The open part is what that costs in
  money and harm.
- **Customers who dispute or write to us do not exist here.** Rule 2 would ask a person about them, so real work is higher.
- **It says nothing about the product.** The new rules are simulated. The product refuses both settings today (`DEC-213`).
- **Size.** The smoke run saw Rs 12,291 (nobody) and Rs 6,282 (slow links) for 120 checkouts, from five and two more sales.
  30 sets find a difference from about Rs 3,800 and Rs 3,000 a set in 8 of 10 cases. If the spread is twice as large, from about
  Rs 7,600 and Rs 6,100. Nothing is known yet about the fast reminders.

### Other worlds, as planned

Every assumption that the simulation varies is set to its low and its high end, one at a time: 50 worlds, first 10 sets, without the real
services. They show where an answer turns around. No claim rests on them.

### What the run needs

- About an hour with four at a time. One set takes the real services about 6 minutes, every other approach about 0.2 seconds
  (measured once, with a set that is not in the plan; its outcome was not looked at and not kept).
- PostgreSQL. No network, no key, no provider, no AI, no message.
- It can be stopped and goes on with the missing runs. It shows only how many are done. A change of the code stops it.
- Afterwards: `collect` saves raw logs and answers, `check` works them out again.
