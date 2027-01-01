# The larger commercial comparison: ready to run, closed

1 January 2027. EFF-03, EFF-05, EFF-08; AR-05, AR-06, AR-07; F-31, F-37; T-20. **SIMULATION. Proposal: not approved, not
run. There is no result.** `run` refuses until the owner has approved exactly this plan. No rule of the product changes,
with or without this run: the new waits and approvals live in this folder and in the simulation only.

Why it is needed: [`../effectiveness_readiness/README.md`](../effectiveness_readiness/README.md). The smoke run had 3 sets of 40
checkouts and decides nothing.

## What would be played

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

## The questions, and when the answer is yes

| | Question | Yes only if |
| --- | --- | --- |
| 1 | Do rules 1 and 2 earn more than nobody writing? | the whole 95% range is above zero |
| 2 | Do they need at most half of a person's minutes under today's rules? | the whole range says so |
| 3 | Do they earn more than link reminders? | the whole range is above zero against the slow **and** the fast ones |

They are answered in this order, and after the first no nothing more is claimed. One message without permission or after a
known payment, or more double payments by recovery than today's rules or slow links, forbids every claim. A missed answer is
published as it is. Nothing is added or repeated after the first result.

## Read this before approving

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

## Other worlds

Every assumption that the simulation varies is set to its low and its high end, one at a time: 50 worlds, first 10 sets, without the real
services. They show where an answer turns around. No claim rests on them.

## What the run needs

- About an hour with four at a time. One set takes the real services about 6 minutes, every other approach about 0.2 seconds
  (measured once, with a set that is not in the plan; its outcome was not looked at and not kept).
- PostgreSQL. No network, no key, no provider, no AI, no message.
- It can be stopped and goes on with the missing runs. It shows only how many are done. A change of the code stops it.
- Afterwards: `collect` saves raw logs and answers, `check` works them out again.

## What the owner would approve

1. The plan with the hash that `python -m studies.commercial_effect.study plan` prints, and its size: 300 runs and 4,500 short ones.
2. Then, in a commit of its own, `APPROVED_PLAN` in `study.py` gets this hash. Only then `run` starts.

This is no approval of rules 1 and 2 for the product or for Test Mode, and it has nothing to do with Stage 2.6, which stays locked.
