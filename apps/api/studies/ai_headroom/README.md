# How much is left for an AI beside the rules?

29 December 2026. `AR-02`, `AR-03`; EFF-01, EFF-02, EFF-03, EFF-07. **Read from saved results only.** No simulation was
played, no model was asked, no evaluation case was opened. `python -m studies.ai_headroom.build` gives the numbers again;
`test_build.py` compares them with `results.json`.

**These are upper limits and no forecast.** The perfect chooser looks at what happened afterwards and takes the best arm
for each purchase. No model and no rule can do that. A real chooser earns less, and it can also lose.

## Next: a fair test of reading, and where AI could help

1 January 2027. Prepared, not run: the experiment that compares rules, a model and people with the same links
([`reading_experiment/`](reading_experiment/README.md)); the refund that gets two answers ([`REFUND-LABEL.md`](REFUND-LABEL.md));
the plan for the shadow
([`SHADOW-PLAN.md`](SHADOW-PLAN.md)) with its approved packages ([`SHADOW-PACKAGES.md`](SHADOW-PACKAGES.md)); and the other places for AI ([`AI-VALUE.md`](AI-VALUE.md)).

## 1. Strategist: SIMULATION, 120 invented purchases

Source: the smoke run of M2 (`app/simulation/commercial/results/results.json`), 3 sets of 40. Only the four saved arms
that keep today's waiting, hours and approvals: nobody writes, today's product, simple rules, choice by value. The arms
under the gates `basic` and `proposed` are left out, because today's policy does not allow them.

| Chooser | Against | Gain, 120 purchases | A set | 95% range a set | Purchases with a better arm | Of these a sale |
| --- | --- | --- | --- | --- | --- | --- |
| perfect | today's product | Rs 718 | Rs 239 | Rs -266 to 745 | 34 of 120 | **1** |
| perfect, without its three largest gains | today's product | Rs 271 | Rs 90 | Rs 37 to 144 | 31 of 120 | 0 |
| perfect | simple rules | Rs 228 | Rs 76 | Rs 12 to 140 | 37 of 120 | **0** |
| perfect, only with the list of today's product | today's product | Rs 317 | Rs 106 | Rs 33 to 178 | 33 of 120 | **0** |
| best arm for each hidden cause | today's product | Rs 694 | Rs 231 | Rs -287 to 750 | 31 of 120 | 1 |
| best arm for each hidden cause | simple rules | Rs 204 | Rs 68 | Rs 5 to 131 | 35 of 120 | 0 |

**The money rule of EFF-03:** the whole range of the difference above zero **and** better in at least 7 of 10 sets, also
without the three largest gains, with every step allowed by the policy. There are 3 sets, so **no row can meet it.** A
range above zero says nothing here: a perfect chooser never loses, so its gain is never below zero.

What it says:

- Against today's product Rs 401 of the Rs 718 come from **one** sale. All the rest is the price of messages and of the
  person who approves: leaving somebody alone who would not have paid.
- Against simple rules there was not one sale to gain.
- **The product today gives the strategist two options:** its own step and "nobody writes" (`recovery_options.py`). It
  can only save costs, at most Rs 2.64 a purchase in these logs. It cannot win a sale.

**A wider list has more room.** The saved study C1 (SIMULATION, invented chances) also had hints and other times. Rupees
for each purchase; "best" knows the true chances:

| World, size, runs | Fixed rule | Rule "the hint that fits the cause" | Learner | Best possible | Best above the hint rule |
| --- | --- | --- | --- | --- | --- |
| each cause has another best step, large, 40 | 427 | 635 | 603 | 712 | 77 |
| the starting belief is wrong, large, 40 | 253 | 554 | 676 | 776 | 222 |
| nothing has an effect, large, 400 | 436 | 436 | 436 | 436 | 0 |
| each cause has another best step, small, 20 | 419 | 623 | 454 | 703 | 81 |
| the starting belief is wrong, small, 20 | 259 | 558 | 470 | 792 | 233 |
| nothing has an effect, small, 20 | 438 | 438 | 438 | 438 | 0 |

In both worlds with an effect more than half of what the best possible choice gains over the fixed rule comes from a
plain **rule**, without a model: 73% and 57% in the large shop, 72% and 56% in the small one. These worlds were invented
for testing the method. They say nothing about real customers.

**Not known from saved results:** what a model would choose; whether a statement of the customer helps to choose (no
customer in M2 says anything, and the strategist is asked almost only when there is a statement); real purchases.

## 2. Diagnosis: TEST, invented cases and published texts

Source: `benchmarks/diagnosis/results/run-2.json`. The cases themselves were not opened, because a model is still to be
scored on them.

| Set | Right | Open or wrong |
| --- | --- | --- |
| EFF-01, 24 cases | 24 of 24 | 5 leave more than one cause open: `conflicting-2`, `conflicting-3`, `late-1`, `refund-2`, `vague-3`. 6 cannot be known and 4 miss evidence, and that is the right answer |
| documented reasons, 93 with a cause | 85 of 93 | 8 differ from the label: `emi_greater_than_max_amount`, `emi_plan_unavailable`, `invalid_email`, `mandate_creation_timeout`, `mcc_amount_limit_exceeded`, `refund_limit_crossed`, `reqauth_mandate_not_acknowledged`, `request_timed_out` |

- A model is asked in **5 of the 24** cases. For 2 of the 5 the saved result knows a best single cause. The rules name it
  in one (`conflicting-2`) and miss it in the other (`late-1`). **So a model could be better than the rules in one case.**
- The 8 reasons are a question of the table. In all 8 the published text allows both readings. Correct the table there,
  and ask no model.
- **Too few.** AR-02 asks for 10 points more than the table on vague and repeated attempts. With 5 cases one case is 20
  points.

**Kinds of harder cases that are needed.** No case was written or labelled here. A person other than the author of the
rules should write them, with one best cause that follows from the fields:

1. two or more tries with different reasons, where order, distance in time or a change of method speaks for one cause;
2. a vague reason (`payment_failed`, `payment_declined`) after a clear one, with the same card or bank, and with another;
3. a clear reason that a later payment contradicts, for example "limit reached" and then a larger payment that works;
4. a late success after a failure without an answer of the bank, beside one where the customer simply took long;
5. an outage of the same bank that began after the try, or ended before it;
6. source and step that do not fit the reason;
7. the same pictures with one field changed, so that the right answer is "cannot be known".

At least 30 in which several causes are open would let one case count for 3 points. That number is a proposal.

## 3. Investigator: which of the six frozen cases can still show value?

Only the published description of the second pilot was read (`docs/product/INVESTIGATION-EVALUATION.md`, "Second pilot"),
and the code of today's rules. **The frozen cases, their answers and the plan were not opened, changed or run.** The
module that makes the connections (`domain/purchase_investigation/connections.py`) is the same as at the freeze
(`5d34265`), so nothing was lost since.

| Case, as published | Can it still show value? | Why |
| --- | --- | --- |
| Debited and given back | yes | the rules follow such a claim only to a named payment or an unchecked order |
| The claimed amount | yes | no rule compares the amount in a claim with the payments |
| Approved before the outage | yes | the rules explain an old approval by payments only |
| A promise and the try after it | yes | no rule connects a promise with a later try |
| Outage of another method | no | leaving it out is right. It can only show harm |
| A guess that fits nothing | no | the same |

**Four of six.** The frozen criterion needs three cases with added value, so three of these four must succeed. Each of the
four is also a fixed comparison that a rule could make. If somebody writes those rules first, the pilot has nothing left
to show.

**Since then, 1 January 2027:** the pilot ran and was not passed: 0 cases with added value (`DEC-311`). That four of six could show value was right, and so was the warning that each is a fixed
comparison: plain code makes all four. [`PILOT-2-DIAGNOSIS.md`](PILOT-2-DIAGNOSIS.md), numbers from `pilot_2_afterwards.py`.
