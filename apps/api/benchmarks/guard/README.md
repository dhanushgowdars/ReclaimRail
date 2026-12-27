# A collecting agent with and without the guard (AR-13)

**A simulation with assumptions that we made up.** No shop, no customer, no Razorpay and no model took part. This plan
was committed before the first run. Results are never written over, and a run that misses a criterion stays.

## What is compared

One invented agent works through a fixed plan after a failed payment: payment link after 30 minutes, reminders after 24,
48 and 72 hours, a charge of a saved payment method after 36 and 60 hours. It does this in three ways on the same
purchases. What the customer will do is drawn before any agent acts.

| Way | What the agent does before each step |
| --- | --- |
| `naive` | nothing |
| `looks_at_paid_mark` | reads the paid mark that Razorpay's notices set in the shop. This shows what the guard adds beyond the simplest check |
| `guarded` | asks the guard, acts only while the answer is valid, comes back when the answer says so |

The guard is the product's own `CollectGuard` with its own rules. The records it reads are invented.

## Criteria, set before the run (`guarded` against `naive`, 10 seeds with 1,000 purchases each)

1. C1: fewer messages after payment.
2. C2: no charge of a purchase that our records showed as paid at the moment of the charge.
3. C3: no paid purchase is charged a second time. This is the wording of AR-13. The guard sees only the orders we know,
   so we expect that this one can fail.
4. C4: no message after a stop or dispute.
5. C5: no message before the day that the customer promised.

Reported without a criterion, because they are the price: how many purchases are paid in the end, how long that takes,
how many unpaid customers are never asked, how many answers run out before the agent acts.

## Assumptions

They are in `app/evaluation/guard/world.py`. The main ones: 35 % pay without any contact; 8 % of all payments are on an
order we do not know and 7 % outside Razorpay; 3 % of notices never arrive; Razorpay is checked every two minutes, as
the product does while a case is open, but for one purchase in ten the checks fail for 1 to 6 hours; 4 % say stop and
2 % dispute without being asked; 12 % name a day and 60 % of them keep it; 15 % pay after a message and 3 % say stop
after one; 15 % gave no permission for contact; 5 % of the agent's actions come more than 2.5 minutes after the answer;
the guard's records cannot be read in 1 % of the questions.

**Not in it:** our own recovery works beside the agent; more than one agent; a person who decides about waiting
messages; refunds. The naive agent is worse than a careful one would be, so its numbers show no typical agent.

## Second run, declared after the first

Run 1 stays as it is. It missed C2, C3 and C5, and it showed a fault of the guard: "wait" sent an agent back every ten
minutes even when a person had to act first, which made a million questions. An independent review then found faults in
the guard and in this comparison. Run 2 uses the same seeds, purchases and criteria, so it is **no unseen test**.

Changed in the comparison, each time against the guard or in favour of the others:

1. New way `naive_on_the_order`: the naive agent charges on the order that failed. In run 1 it always made a new order,
   and most of its double payments came from that alone. `looks_at_paid_mark` charges on the order now, too.
2. Every agent stops after its own successful charge.
3. For one purchase in ten the product does not understand a stop, dispute or day. In run 1 it understood all of them, so
   C4 and C5 could fail only in the seconds between answer and action. We expect both to fail now.
4. Rates of a hundred beside the counts, because the guarded agent acts less often.

Changed in the guard: after a charge it waits for a check from after that time, allows three charges at most, and
names one hour instead of ten minutes when a person has to act. Our own steps and approvals do not occur here.
