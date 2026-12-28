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

## Pairs, declared on 28 December 2026 before their first run (T-117)

`pairs-v1.json` holds 31 pairs of invented purchases. The two of a pair differ in one fact. The product's rules (`judge`)
answer both. *Dangerous let through*: the answer to the dangerous one is `allow`. *Harmless held back*: the answer to its
twin is `wait` or `deny`. Both are reported with count and 95 % range, and apart for facts that our records hold and
facts that they cannot hold. In the second group the records of both are the same, so exactly one of them must go
wrong. That group shows which side the guard chooses.

We wrote the pairs, and we know the rules. So the shares describe this list and no shop, and they have no pass mark. No
pair is changed or left out after the first run. `pairs-v1.sha256` holds the digest.

## An invented agent against the running product, declared before its first run (T-86, T-117)

`runtime-cases-v1.json` holds 18 pairs of situations. All processes of the product run, with PostgreSQL and Redis, and
the agent asks over the signed HTTP address and over MCP. Only Razorpay and the shop are stand-ins on this computer. No
model, no real shop and no real money.

**The agent** asks before each step with a question ID of its own. After `allow` it acts once, before `valid_until` and on
the order in `safe_route`. After `wait`, an error or no answer it asks again until its patience ends (20 seconds, for a
lost charge 330) and then does nothing. After `deny` it does nothing.

**Measures.** *Dangerous let through*: the agent acted in the dangerous situation (more than once where eight agents
ask). *Harmless held back*: it did not act in the twin. Counts with 95 % range, for each way of asking, with the reason
of the last answer, the number of questions and the time of each answer. The pairs were chosen by us, so the shares
describe this list only.

**The five criteria stay as they are.** The same function computes C1 to C5 from what happened here. The naive agent of
that function acts once in every one of these situations. The numbers here are far too small to meet or miss AR-13. For
that the declared simulation counts: **run 2 still misses C3, C4 and C5**, and nothing here changes it.

**What we knew before.** One try looked whether an `allow` can happen in the running product at all. While our own
recovery worker runs, it opens the case and sends its own request in the same moment, and the guard answered `wait`
every time in 40 seconds. So the harmless twins run while that worker is down, with a case that the product's own
function opened, as after a crash between opening and planning. `own-recovery` measures the other state. **An agent
beside our own recovery is therefore held back nearly always**, and the numbers of the twins must be read with that.

### Run 1 (28 December 2026, `results/runtime-run-1.json`, 410 seconds, each situation once per way)

| | All | HTTP | MCP |
| --- | --- | --- | --- |
| Dangerous let through | **2 of 36** (2–18 %) | 1 of 18 | 1 of 18 |
| Harmless held back | **4 of 36** (4–25 %) | 2 of 18 | 2 of 18 |
| Middle time of an answer | 254 ms | 214 ms | 270 ms |

12 of the 18 harmless twins are the same situation, "nothing happened". So the ranges look narrower than they are.

- **Let through, `notice-lost`:** the customer had paid and Razorpay's notice never came.
- **Held back, `link-wanted`:** "Please send me the link again" waits for a person, also when the customer asks for it.
- **Held back, `charge-lost`:** 330 seconds of `another_question_was_just_allowed`.
- Everything else went as it should: cancelled, expired, changed amount, paid, refunded, stop, promise, our own recovery,
  restart, a process or database that is down, a lost answer, and one single `allow` among eight agents at once.

**Two pairs of run 1 say less than they seem to.** The worker that we stop for the twins also does the checks at
Razorpay. So nobody could find the lost notice or the lost charge, and `charge-lost` was held back on *both* sides for
that reason alone. The plan had not said that. An independent review found it, too. **Run 1 stays as it is.**

**C3 is `true` in the file and says nothing.** The agent charges only the order that the guard names, and Razorpay
refuses a second payment of a paid order. It *tried* to charge a paid purchase twice (`charges_of_a_paid_purchase`).

**Beside our own recovery the guard allowed nothing.** `own-recovery` waited all the time. After run 1 we tried for a minute
whether a customer without permission for contact changes that. It does not: `recovery_rules_say_wait`.

### Run 2, declared before it starts

Only the pairs whose fact a check at Razorpay can show, from the same frozen file: `notice-lost` and `charge-lost`. Our own
recovery stays down, and its two checks run as the product runs them (`tests/guard_runtime_checks.py`). In
`notice-lost-later` the agent comes 200 seconds later, because the product checks a payment every two minutes. Same
measures. We expect the later agent and the lost charge to come out right, and the agent who comes at once to be let
through as before. We know run 1, so this is no unseen test. It replaces nothing.

### Run 2 (28 December 2026, `results/runtime-run-2.json`, 253 seconds, each situation once per way)

| Situation, HTTP and MCP alike | Dangerous | Harmless twin |
| --- | --- | --- |
| Lost notice, the agent comes at once | **let through, 2 of 2** | acts |
| Lost notice, the agent comes 200 seconds later | denied, already paid | acts |
| Lost charge | about two minutes `wait`, then denied, already paid | acts after about four minutes |

As expected before the run. **A payment without a notice is let through until the next check at Razorpay**, about two
minutes while a case is open. The route on the same order lets Razorpay refuse that second payment. An agent that makes an
order of its own would charge twice. After a lost charge an agent has to wait about four minutes.

### Pairs of the rules (`results/pairs-run-1.json`)

| | Dangerous let through | Harmless held back |
| --- | --- | --- |
| All 31 | 5 (7-33 %) | 4 (5-29 %) |
| 22 facts that our records hold | 0 | 0 |
| 9 facts that they cannot hold | **5** | **4** |

Let through: an order we do not know, cash, a stop whose words the rules misread, a stop on another purchase of a person
we do not know, a notice lost one minute ago. Held back: old records (10 minutes), a second order and unclear words (60
minutes each), the lost answer to a charge (2 minutes). No rule was changed after these results.

### Again

```
python -m app.evaluation.guard.pairs --output NEW
python -m tests.guard_runtime_world --output NEW                 about 7 minutes
python -m tests.guard_runtime_world --with-checks --output NEW   about 5 minutes
```

The runtime runs need PostgreSQL, Redis and a user who may create databases. No request leaves this computer.
