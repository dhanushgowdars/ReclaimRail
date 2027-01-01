# Package 5: specification of the decision table

1 January 2027, session C. **A specification. Nothing is built or measured by it, and package 5 may not be built yet.** What the owner decided stands in section 12. Rows: AR-02, AR-03, AR-04, AR-06, AR-09, F-16; EFF-03, EFF-04, EFF-05, EFF-07, EFF-08; T-159.
Read in `main` at `0e51bfd` and in [76](https://github.com/dhanushgowdars/ReclaimRail/pull/76) at `69601b4`. Labels [LOG], [CODE], [DOC] as in the [report](README.md). Every count is **SIMULATION**, from saved logs, with invented customers, read after the result was known.

## 1. Answer first

**The table alone will not beat an ordinary fast reminder in total sales while today's waits stay. We expect to lose that comparison.**

| Failed payment, customer may be written to [LOG] | Our rule calls it over at once | It does not: 24 hours, then a person |
| --- | --- | --- |
| customers | 269 | 1,089 |
| would not buy without help | 225 | 882 |
| of these, still want it 24 hours later | 41 | **176** |
| sales won by the reminder after 5 minutes | 8 | **65** |
| sales won by today's product | **8** | **24** |

- Today's product ends **Rs 3,835 a set behind** the fast reminder (range -6,244 to -1,425). **Rs 3,817 of it** comes from the 882 in the right column, and **no choice of a step can shorten a wait**.
- In the left column both are level: 8 and 8. **This is the place where a better step can make us win.** Following the advice there is worth about Rs 372 a set (range -162 to +907), from **6 customers in 3,600 checkouts**. It is not proven.
- So the honest claim to test is: *for a failure that is surely over, the fitting help wins more than the same reminder without it.* Not: *ReclaimRail earns more than reminders.*

Why build it then: the right help has one written place instead of several; each choice can be explained and compared; and the strategist gets a real list and a fair rival. **If the test says no, the table stays only as an explanation and the sales claim is dropped.**

## 2. What exists and what is missing [CODE]

| Exists, is used again | Missing |
| --- | --- |
| The policy and the list of allowed steps (`recovery_options.py`) | the list holds only: today's step, the same without a sentence, no contact |
| Sentence by documented cause and advice (`domain/recovery/hints.py`, 76), asked in three places: list, new address, opening | a sentence after a second failure (package 1) |
| `RecoveryOption`: way in, hint, time; at most four options (`domain/strategy/options.py`) | order of the ways to pay (package 2); the times "next window" and "after event" are words that nobody carries out |
| Closed words for the way and time a customer named (76); a confirmed day (`domain/promises/`) | they reach only the strategist, no rule |
| Beliefs, value, draw, strategist and adjudicator, all in the shadow | **the plan ignores the choice** (T-159) |
| One stored choice for each purchase (`strategy_choices`) | which rule chose, and why |

**No second engine.** The table becomes the one place that says what "the fixed rule" is. Policy, approval, planner and executor stay as they are and are asked again after it.

## 3. The design: five small questions

One large table would need a row for every combination. Five short ones stay readable. In each, **the first row that fits wins**. The answer is a code such as `G0 H2 W3 T4 C1`.

### Facts that go in

All are stored facts with an ID and a time. Nothing else may be used.

| Fact | Values | From |
| --- | --- | --- |
| answer of the policy, with its reasons | allowed, or the reasons | `options_of_case` |
| newest failed payment: cause, certain or not, documented advice | closed words | `load_known_failure` |
| way of that payment | `upi`, `card`, `netbanking`, `wallet`, other | payment record |
| known serious outage for each way | `outage_known`, `no_outage_known` | incidents and notices, with source |
| ways that the shop has switched on | `upi`, `card`, `netbanking`, `wallet`, or unknown | **missing:** a setting of the shop; no question to Razorpay |
| way and time the customer named **since the newest try** | closed words or nothing | `named_words` |
| confirmed day, stop, permission, contact hours, messages sent | as stored | existing services |
| has an address been opened | yes, no | `resume_sessions.opened_at` |

Never: amount as a reason for a kinder or harsher treatment, a guess of a model, the customer's own text, past behaviour of a person, or "healthy". A missing fact is *unknown* and leads to the plain step.

### G: may we do anything now?

| | When | Answer |
| --- | --- | --- |
| **G1** | the policy refuses or a wait runs: paid, undecided, vague failure in its 24 hours, serious outage of this way, dispute, stop, no permission, named day, limits | **exactly what the product does today.** The other questions are not asked |
| **G0** | allowed, perhaps after a person's yes | go on |

### H: which help does the customer get? (failure-specific)

| | When | Sentence |
| --- | --- | --- |
| **H1** | risk check, several possible causes, no documented cause, or the newest payment is not the diagnosed one | none |
| **H2** | documented cause **and** Razorpay's advice for this reason is another way | "You can also pay in another way." |
| **H3** | the same, and the advice is to correct the details | "Please check the details you enter." |
| **H0** | everything else, also advice to try later or to ask the bank | none |

This is `hint_for` of 76, unchanged. Rule 30 lets only `insufficient_funds` (H2) and `incorrect_pin` (H3) come here at once. The others come after 24 hours and a yes.

### W: which way to pay stands first in Checkout?

Needs package 2. **No way is ever hidden.** Only the order changes.

| | When | Order |
| --- | --- | --- |
| **W1** | the customer named a way, and it is **safe, eligible and available** (below) | the named way first |
| **W2** | H2 | the failed way last |
| **W3** | a **different** way than the failed one has a known serious outage, from real events or a sure notice | that way last |
| **W0** | everything else | Razorpay's own order |

**W1 needs all three. One that is missing or unknown means: W1 does not fit, and the next row is asked.**

| | Means | From |
| --- | --- | --- |
| **safe** | G0: the policy allows paying now. It is not the way that just failed. No serious outage of it is known | policy, payment record, incidents and notices |
| **eligible** | the shop has this way switched on, and it may be used for this order | **missing today:** a list for each shop. Until it exists W1 never fits |
| **available** | Checkout really offers it, seen in Test Mode for this list (package 2) | the result of package 2; Checkout itself has the last word |

- "No outage is known" does not say that the way works. A wish changes the order only. It opens nothing that is closed, and it hides nothing.
- W1 comes before W2 because the customer's own wish counts more than general advice, **among ways that pass these three** (owner, 1 January 2027). W3 is added to W1 and W2: a way that is down never stands first.
- If the customer names the way that just failed, W1 does not fit. H2 and W2 still do, and the customer can choose it all the same.
- W3 uses what we know about outages **without touching the outage rule**: if the customer's own way is down, G1 has already stopped everything. What to do then is package 4, not approved.

### T: when?

The policy says the first moment that is allowed. The table can only choose that one or a **later** one.

| | When | Moment | State |
| --- | --- | --- | --- |
| **T1** | an outage of this way has just ended | the turn of this purchase in the existing steps | as today |
| **T2** | a person confirmed a day | after that day and its fresh read | as today |
| **T3** | the customer wrote "this evening", without a confirmed day | the evening, inside the contact hours and only if the address and the offer last that long | **to be compared, off** |
| **T4** | everything else | first allowed moment | as today |

- "Later day" without a date changes nothing here: it goes to a person as a promise, as today.
- For an outage nobody predicts the end. We wait for the confirmed end.
- No best hour for each customer: most are seen once.

### C: who speaks, and how often?

| | When | Contact | State |
| --- | --- | --- | --- |
| **C1** | the customer is on our page now | the page only, **no message** | as today; sentence with package 1 |
| **C2** | otherwise, first time | the shop's letter or our message, with permission | as today |
| **C3** | reminder is due and the address was never opened | send it, or leave it out | **to be compared, off.** Second messages won 7 sales among 1,166 customers [LOG] |
| **C4** | reminder is due and the address was opened | as today | as today |
| **C5** | everything else | none | as today |

"No contact" stays an option of the comparison and is never chosen by this table on its own.

## 4. Customer preferences

| The customer's wish | Effect | Strength |
| --- | --- | --- |
| stop, dispute, "I have paid" | as today, before everything | binding |
| permission, channel, hours | as today | binding |
| a confirmed day | contact waits | binding |
| a named way | order in Checkout (W1), nothing else, and only if it is safe, eligible and available | a wish |
| a named time of day | T3, later only | a wish, to be compared |

Only words that written rules find count. A model's reading has no effect until AR-14 allows it. No profile of a person is built, and a wish belongs to this purchase only. A wish can never bring a message forward, allow one or change an amount.

## 5. Expected recovery value

**It decides nothing.** EFF-04 is answered "no". It is stored beside each choice, labelled `NOT_CALIBRATED`, by the existing `strategy/value.py`:

`value = chance x (amount x margin - payment fee) - message - minutes x cost of a minute - expected complaint`

- The chance comes only from finished outcomes of **this** step. Under 30 of them the value is *unknown*, not zero and not a guess.
- Margin is a setting of the shop. Without it the page says "turnover", never "profit". **Missing today:** `value.py` has no margin.
- Steps are compared by their **difference**, with its range. A customer who would pay anyway is worth nothing extra, and only a group left alone can show that.

**What it can already tell honestly: when is a question to a person worth its time?** With the assumptions of the simulation (2 minutes, Rs 5 a minute, 20% margin, 2.36% fee), a yes must raise the chance of a sale by at least:

| Order | Needed rise |
| --- | --- |
| Rs 300 | 18.9 percentage points |
| Rs 1,000 | 5.7 |
| Rs 10,000 | 0.6 |

This is a reading aid for the owner. **It removes no question:** questions exist for safety, and that is not a matter of Rs 10.

## 6. Workload of the staff

- Today's product asked for **1,470 minutes** in 3,600 checkouts, about 735 questions [LOG]. That is about 61 minutes, or Rs 306, for each of the 24 sales in the right column.
- **The table adds no question and removes none.** Who must be asked is AR-06 and EFF-05.
- It helps the person in two ways: the step, its code and its reason stand in the request; and the queue is sorted by **time left** until address, offer or approval ends, then by amount. Never by expected value.
- A yes stays bound to the facts. If help or order of the ways would differ after the yes, the page takes the newest help, because neither is part of the approval. Amount, order and recipient are, and a change there ends it, as today.
- **Measured:** questions, minutes, answers that came too late, and sales after a yes. **Limit for the test:** not more minutes than without the table.

## 7. The strategist later

Its place exists (`strategist.py`), and nobody is asked today. With the table:

1. The policy makes the list. The table names its step. Options of the same list that differ in **one** thing follow, at most four in all.
2. It is asked only where a customer's words or conflicting evidence say something that **no row can use**, for example a wish that contradicts the documented advice. If a row fits completely, it is not asked.
3. It sees closed words and IDs: cause, band of the amount, options, the row that fitted, evidence. Never text, contact, amount, provider ID or the value.
4. It may name one option and its evidence. It cannot add one, set a moment before T, write a sentence, or touch G.
5. The adjudicator checks it, and the policy is asked again. Every error, delay or doubt means: **the table decides.**
6. Its rival is **this table**, not a reminder. If it is not better, it stays out.

**Opens only when:** the table is in force, packages 1 and 2 work, EFF-03 is met, an independent message set exists, and the owner approves mode, budget and migration. New for it: the field for the row, and the order of the ways as part of an option. That makes more options, so the limit of four must hold.

## 8. Contract

A pure function. Same facts and version, same answer. No clock, database, network or setting inside.

```python
class Ways(StrEnum):
    AS_RAZORPAY = "as_razorpay"
    NAMED_FIRST = "named_first"
    FAILED_LAST = "failed_last"


@dataclass(frozen=True, slots=True)
class TableDecision:
    version: str  # "recovery-table-v1"
    rows: tuple[str, ...]  # ("G0", "H2", "W2", "T4", "C2")
    option: RecoveryOption  # existing type: way in, hint, time
    ways: Ways
    ways_last: tuple[str, ...]  # known outage of another way (W3)
    evidence_ids: tuple[str, ...]
    unknown: tuple[str, ...]  # facts that were missing


def decide(facts: TableFacts) -> TableDecision | None: ...  # None: G1, today's answer holds
```

- **Called** where `hint_now` is called now: list, new address, opening. So all three say the same.
- **Stored** with `strategy_choices`: version, rows, unknown facts, order of the ways. One migration. At an opening: one line in the audit trail, with package 1's row.
- **Setting:** `recovery_table_mode`: `off` (default), `shadow`, `on`. `on` needs the hints of 76.
- An error inside means: today's plain step, no sentence, Razorpay's order.

## 9. Steps, each with its own yes

**The owner agreed to begin with recording only (5.1 and 5.2), once the dependencies are met.** Nothing starts before that, and 5.3 to 5.5 are not approved.

| | Step | Effect | Owner of the files (`DEC-300`) | Needs |
| --- | --- | --- | --- | --- |
| **5.1** | Table as a pure function that says **exactly what the product does today**, with its tests | none | B (`domain/strategy/`) | 76, packages 1 and 2, and a word of the owner to start |
| **5.2** | Stored in the shadow; page of differences between table and product | none | A | 5.1, migration |
| **5.3** | Table in force for H and W | sentence as before; order of the ways new | A | 5.2 without a difference; package 2 passed in Test Mode |
| **5.4** | T3 and C3 as options to compare | later or fewer messages | A, B | declared comparison |
| **5.5** | Strategist beside the table | none, then by its gate | B, A | section 7 |

Session C writes only the measurement. Package 4 would add rows under G and W. **They are not written here, because it is not approved.**

**Accepted when**

| # | |
| --- | --- |
| 1 | Each row and each border between two rows has a test, and each pair of rows that both fit shows which wins |
| 2 | 5.1: for every one of the documented reasons, with and without outage, yes, stop and named way, the table gives the same step as the product. **Zero differences**, or each is explained to the owner |
| 3 | Off: plans, pages, messages and stored rows are the same as before, byte for byte. Shadow: the same, apart from its own rows |
| 4 | For random facts: nothing that the policy refuses ever comes out; the moment is never earlier; no way is missing; never more than four options |
| 5 | The same facts in another order give the same answer. An unknown word gives the plain step |
| 6 | A second, independent writing of the table by another author gives the same answers |
| 7 | Stop, payment, dispute or outage between choice and action: the policy wins |
| 8 | No question to Razorpay or to a model is added. Migration up, down and up again with rows |
| 9 | A named way that failed, is down, is switched off or is unknown to the shop never comes first |

## 10. How would this beat ordinary reminders, exactly?

| | How | Can an ordinary reminder copy it? | Under today's rules | Proof today |
| --- | --- | --- | --- | --- |
| 1 | Another way after `insufficient_funds`, with the sentence and the order in Checkout | yes, once it reads the reason | **yes, at once** | about Rs 372 a set expected, range includes zero; not played |
| 2 | "Check the details" after `incorrect_pin` | yes | yes, at once | **none.** The simulation gives it no effect at all |
| 3 | The customer's own named way first | hardly; it must read the answer | yes | none; the simulation has no such words |
| 4 | A way that is down not first | only with outage data | yes, if it is not the failed one | none |
| 5 | Newest failure counts, not the first | only if it sees the second try | yes, for the two clear reasons | 24 of the 94 who came back and failed had a clear first reason; not their number with a clear second one |
| 6 | No message after a payment, no second payment, one order | partly | yes | safety, **not more sales**; too rare in the simulation to compare |
| 7 | Fewer useless messages (C3) | yes | after a comparison | annoyance, not money |
| 8 | Help before the 24 hours after unclear failures | it does so today, without care | **no** | here the reminder wins its 41 sales more |

**So the table can win in rows 1 to 5 only, and there only if customers follow.** Everything a fixed table does can be copied. That is why it must never be called intelligence.

**What would prove us wrong:** customers do not change their way; Checkout already leads them there; clear failures are rarer in reality than 15% of all; or the sentence makes people leave.

## 11. A fair test, without assuming success

Two claims, tested in this order. **Both results are always published.** If A is a no, no gain is claimed from B either.

| | Claim A: the help works | Claim B: better than a reminder |
| --- | --- | --- |
| Compared | product with the table, product without it. **Same waits, questions, messages and safety** | product with the table, and the reminder after 5 minutes on the original order |
| Who counts | all purchases whose newest failure is clear, decided before chance | **all** failed purchases |
| We expect | unknown, perhaps a small gain | **to lose**, as in section 1 |
| If yes | "the fitting help won more in this test" | "earned more than a reminder in this test" |
| If no | the sales claim of package 5 is dropped; no wording that suggests it | say it openly, with what the safety costs |

- **Third rival, always shown:** the same reminder **with the same table**. Against that one the table cannot win by choice alone, because both choose alike. It shows what belongs to the rule and what to ReclaimRail. The strategist is later measured against it.
- **Main measure:** money kept at the shop's margin for each purchase that counts, after refunds, fees, messages and minutes, seven days after chance decided. Everybody counts, also those who got nothing.
- **Must not be worse:** payments captured twice, messages after a payment, stops, complaints, minutes of a person. Zero messages without permission.
- **Fixed before the run:** worlds, rivals, sizes, thresholds, the written test worlds and one run. In the world "advice has no effect" claim A must come out as no; in "the sentence drives people away" it must come out as harm.
- **Who writes what:** the world by somebody who did not write the table. It must first get what it lacks: customers' words, effect of "check the details", Checkout's own suggestion, outages of other ways, harm. Each with a range that also allows **no effect**.
- **Yes only if** the whole range is above zero, it is ahead in at least 70% of the worlds, and nothing is worse.

**Size.** At the spread of the small estimate, Rs 372 needs about **116 sets**, near 14,000 checkouts. The planned 200 worlds of package 6 are enough if the guess is right, and too few if the gain is half of it. Then the answer is "not known", not "no effect".

**In a real shop** a rise from 20% to 22% needs about 6,500 clear failures in each group. At the simulation's share of 15% these are about **87,000 failed payments**. A pilot shop is too small to prove sales.
It can show whether customers open the page, change their way and finish, which is a step before money and must be called so.

Nothing of this is run now. It is part of package 6, which still needs the owner's yes.

## 12. Decided by the owner on 1 January 2027

1. **Recording in the shadow is the first form,** after the dependencies are satisfied. **Package 5 is not to be built yet.**
2. **A customer's preference comes first only among safe, eligible and available ways** (W1).
3. **Claim A is tested,** and the comparison with strong reminders (claim B, and the third rival) stays.
4. No wait and no rule about money is loosened, nothing new is switched on, and no further simulation is run.

Still open, each for its own time: 5.3 to 5.5, the run of package 6, and the list of ways for each shop.

**Who does what, when it starts**

| | Writes | Never touches |
| --- | --- | --- |
| **B** | the pure table and its tests in `domain/strategy/` | services, database, settings |
| **A** | facts that go in, the three callers, storage, migration, setting, contract, documents | the rows of the table without B |
| **C** | the plan of the test, rivals, counting | `app/` outside its own folders |
| somebody who wrote neither | the second writing of the table for the comparison, and the world of the test | the first one |

Order: 76, T-190, package 1, package 3 (A, as the owner set it), package 2 after its look in Test Mode, then 5.1 (B), then 5.2 (A).

## For session A

- `domain/strategy/` belongs to B since `DEC-300`. The plan said "table by C"; that was wrong and is corrected.
- **Missing for the value:** a margin for each shop in `strategy/value.py`. Only for display.
- **Proposed tracker entry, open:** "On failures that are surely over, today's product and the fast reminder win the same sales (8 and 8, SIMULATION). Nearly its whole gap (Rs 3,817 of 3,835 a set) lies in the failures that wait. No choice of a step corrects that."
- The roadmap: package 5 is **specified; recording in the shadow agreed as its first form; not to be built yet**.
- **Needed for W1:** a list for each shop of the ways that are switched on. A setting, no call to Razorpay.
