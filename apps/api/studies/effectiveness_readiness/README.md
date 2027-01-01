# Does ReclaimRail earn more, and what is the fastest way to show it?

1 January 2027. EFF-03, EFF-05, EFF-06, EFF-08; AR-05, AR-06, AR-07, AR-11; F-31, F-37. **SIMULATION, read from saved
logs.** No simulation was played, 2.6 was not started, and its random number was not fetched. `python -m
studies.effectiveness_readiness.build` works every number out again and compares it with `results.json`.

**These questions were asked after the results were known.** The answers are good reasons for a declared run. They are
no proof. All money is invented: rupees for a set of 120 purchases, ours minus theirs, with a paired 95% range.

## Answer in short

- **Shown in the simulation:** more money than doing nothing, Rs +24,020 a set (17,789 to 30,251), 10 of 10 sets.
- **Not shown:** more money than simple reminders (Rs -12,436 a set, -27,404 to 2,532). Work is clearly worse: 499 tasks
  against 31.
- **Cause:** one rule group. After an unclear failure we wait 24 hours and then ask a person. 360 of 434 answers came
  after the customer had left.
- **2.6 is ready, but it will not show superiority.** It plays the product of 24 December and would most likely say
  "worse" than reminders.
- **Fastest way:** two decisions of the owner about that rule group, then one larger declared run in the newer
  simulation. Until then only the first point may be claimed.

## Why simple reminders are ahead

| Approach, against simple reminders (180 min) | All purchases | Clear failures (380) | Unclear failures (820) |
| --- | --- | --- | --- |
| product of the lock, 24 December | -12,436 | **+5,776** (8 of 10 sets) | **-18,212** (1 of 10) |
| product of 25 December | -11,962 | +6,250 | -18,212 |
| no question for small amounts | -11,029 | +6,254 | -17,283 |
| vague card failures with a named bank | -9,556 | +5,776 | -15,332 |
| before vague failures waited (2.5d) | +3,729 | +5,836 | -2,107 |
| 6 hours for all; **broke its risk limit** | +8,576 | +5,836 | +2,740 |
| basic agent, writes at once | +24,747 | +13,238 | +11,509 |
| do nothing | -36,456 | -6,735 | -29,721 |

1. **The whole gap comes from unclear failures.** After a clear failure we are ahead.
2. **Less waiting alone is not enough.** On five older sets (older product, never added to the table): no wait +7,354;
   no wait and a person who answers at once +13,747; the person at once but with the wait -622. So the wait and the
   slow answer each cost money. The ranges of the first and third hold zero.
3. **Fewer questions alone are not enough** either: -11,029. The customer has already left after 24 hours.
4. **The lead after clear failures is mostly speed.** We write after 1 minute, the reminders after 180. The basic agent,
   which writes at once, is +13,238 there and beats us by Rs 7,462 (-7,462). In the tuning on 40 purchases the reminders
   earned almost the same with any wait from 5 to 360 minutes, so 180 was hardly tested. **A faster timer could take this
   lead away.** No saved run has such a rival on these sets.
5. **The result depends on an assumed share.** 68% of these failures are unclear. We win Rs 152 on each clear one and
   lose Rs 222 on each unclear one, so a draw needs at most 41% unclear. That number is weak: 17% to 68% when the sets
   are drawn again. The real share is unknown.

The agent after unclear failures and our product after clear ones would be +17,285 (3,142 to 31,428). That was put
together from two runs, never played, and it breaks rule 30. It only shows how much the wait and the question cost.

**What the care buys:** 2 messages after a payment instead of 136, in every set fewer. 0 complaints instead of 31; but 26
of those exist even if nobody writes. In this simulation a customer complains only about a double payment that nobody
gave back. So we **find and return** double payments; it does not show that we annoy fewer people. Double payments by our
own link, 1 against 5, are too few for a claim.

## Work for a person

499 tasks and 1,328 minutes for 1,200 purchases: 434 approvals (868 min), 27 double payments (270), 23 unclear links
(115), 15 stuck cases (75). 413 of the 434 approvals follow an unclear failure.

| Idea (arithmetic, not played) | Approvals | Minutes with all other work | EFF-05: at most 664 |
| --- | --- | --- | --- |
| today | 434 | 1,328 | no |
| a person only for large amounts (rule 2 below, without its rarer reasons) | at least 41 | at least 542 | **yes, if it holds when played** |
| ask the customer first, a person only after an answer | about 183 | 826 | no |

- Other work alone takes 460 minutes, so only 102 approvals fit into EFF-05. **Within rule 30 as it stands the goal is
  out of reach.** This agrees with `DEC-275`.
- With rule 2 at least 106 tasks stay. That misses the goal of AR-06 (60) and is still more than the 31 of the reminders.
  The honest claim would be "much less work than our product before", not "less than reminders".
- "Ask the customer first" is proposal 4 of `MEASUREMENT-PLAN.md`: a message in the wait without a link and without
  asking for money. 183 is the number of these customers who used a link in any of three saved runs. That is a stand-in,
  not a count of answers.

## Is 2.6 ready, and is it still useful?

| Question | Checked on 1 January 2027, in the cloud |
| --- | --- |
| Lock | fits on the frozen branch `8dc10c3`: code, libraries and Python 3.11.18 unchanged |
| Database | PostgreSQL 16, as the lock demands |
| Tests | the four files of the simulation on the frozen branch: 78 passed. That tree stayed clean |
| On `main` | refuses to play, as intended: 306 commits later the product is another one. The saved lock is the same file |
| Result | none. `results/final/` holds only `lock.json` |
| Missing | the owner's two approvals: first the draw, then the start |

**Ready: yes. Useful for today's product: only in part.** It plays the product of 24 December with Payment Links. The
rules that decide the money (24 hours, caution, a person) are the same today. The original order, hours for messages and
later work are not in it. Playing it with today's product would need a change of the locked code (T-167).

How often each wording would come out in 100 such evaluations, if new sets behave like the ten known ones:

| Against | better | no clear difference | worse | With the uncertainty of the ten sets |
| --- | --- | --- | --- | --- |
| simple reminders | 0 | 28 | 72 | 1 / 38 / 61 |
| basic agent | 0 | 0 | 100 | 0 / 1 / 99 |
| doing nothing | 100 | 0 | 0 | 100 / 0 / 0 |

- **It can answer:** does the product of 24 December earn more than doing nothing on purchases nobody has seen? And how
  do safety and work compare? That would be the first result on unseen purchases.
- **It cannot answer:** is today's product better than reminders, does a new rule help, is there less work, what happens
  in a real shop.
- **Advice:** keep the lock. Run 2.6 only as an honest result about extra money over doing nothing, and expect to
  publish "worse than reminders" beside it. Never use its purchases to choose a rule. The work below does not wait for it.

## Fastest way to an effect

1. **Now:** claim only what the first point of "Answer in short" says, always with the word simulation.
2. **Owner, free, longest waiting time:** send the open questions to Razorpay (EFF-06, step 1). Only a state that rules
   out a late success can shorten the wait outside Test Mode.
3. **Owner decides the two rules** that `DEC-200` allows in Test Mode only:
   rule 1, the original order opens 15 minutes after the last failure, after a fresh read; rule 2, a person only from
   Rs 10,000 or when facts conflict, a double payment is possible, or the customer disputes or has written. The causes
   above say that **both together** are needed. Outside Test Mode rule 30 would have to change too.
4. **One declared run** as below.
5. **2.6 apart from it**, whenever the owner wants.

### The run that could decide. Proposal: not approved, not declared, not run

**Played since then, once:** [`../commercial_effect/README.md`](../commercial_effect/README.md). It is newer and wins where it differs: more than
nobody writing and far less work, but **not** more than link reminders. One correction: the new rules can hardly beat a fast reminder **on the original order**, because both do almost the same. So
the claim can at best be "more than link reminders", not "more than every reminder".

- **World:** `app/simulation/commercial/`. It reacts to cause and action and knows the original order.
- **Approaches:** nobody writes; reminders after 180 minutes; **reminders after a few minutes**; the same fast reminders on
  the original order; today's product; today's rules with rules 1 and 2. The third is new and the fairest rival.
  Rivals may use the original order too (T-20).
- **Questions, in this order:** (1) new rules against doing nothing; (2) new rules against the best reminders, chosen
  beforehand on other purchases; (3) minutes of a person against today's product. Always beside them: messages after a
  payment, double payments, late answers.
- **"Better"** only if the whole range is above zero, with the table value for the number of questions. Otherwise "no
  clear difference", and it is published.
- **Size:** about 30 new sets of 120, all played before anyone looks. The smoke run had 3 sets of 40 and decides nothing:
  +2,094 a set (-6,960 to 11,148), better in 1 of 3, with 2 tasks against 30. If that spread is right, 30 sets show a
  difference from about Rs 3,200 a set of 120, half of what the smoke run saw. With three sets this is a rough guess.
- **Needs first:** the owner's approval of size and rules (`MAX_SETS` is 3 and `MAX_CHECKOUTS` is 40 on purpose), the fast
  rival, table values for 30 sets, and the worlds with other assumptions, above all a smaller share of unclear failures.
- **What may stop us:** the original order alone brought no extra money in the smoke run (exactly 0 against links). If
  the fast reminders win, the honest claim is safety and returned double payments, not income.
- **A win of the new rules is a win of a rule in a simulation.** The product itself has shown it only when the real services
  play the same rules. That needs work of session A, because both settings refuse to be switched on today (`DEC-213`).

## Limits

- Invented customers, chances and prices. Money after costs is no profit.
- All sets were known, and the split into clear and unclear failures was made afterwards. Many comparisons were looked
  at; no range is corrected for that.
- A late success after a vague failure is assumed to be rare (1%). So the simulation cannot say that 24 hours are too long.
- The chances for 2.6 assume that sets vary like a normal distribution. Ten sets cannot confirm that.
