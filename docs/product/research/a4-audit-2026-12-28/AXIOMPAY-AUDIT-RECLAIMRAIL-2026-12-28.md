# AxiomPay ideas against the real ReclaimRail code

Audit and plan only. 28 December 2026. Nothing in the repository was changed, committed or pushed. No AI model and no Razorpay account was called.

**What was read:** the whole AxiomPay report; `claude/awesome-cerf-4nsti4` at `817d088` (A4, [PR 44](https://github.com/dhanushgowdars/ReclaimRail/pull/44)), which contains all of `main`. During the audit it moved to `83b2a41`. That commit changes no file behind a finding here, and all 20 CI jobs pass on it.

**What was run,** on an exported copy with its own database: a reproduction of the refund problem, and 435 planted faults in seven files of money rules.

---

## 1. Conclusion

1. **The report is right that AxiomPay should not be a separate project.** It is only partly right about what ReclaimRail needs. It takes ReclaimRail for a refund product. ReclaimRail makes no refund, and automatic refunds are excluded (`FUTURE-FEATURES.md`, "Excluded"). So refund idempotency keys, a refund agent and refund limits have nothing to attach to.
2. **Most of its financial safety is already built,** often more strictly than proposed: look up before retry, approvals tied to facts, "unknown is not failed", one credit per purchase, seeded random stories, frozen test sets.
3. **Four ideas are worth taking:** refund finality, planted faults, a second calculation of the money, and paired cases in evaluations.
4. **The most important result is a real defect, not a feature.** We read refunds but do not know "pending" or "failed". A double payment can be shown as settled although the customer never got the money back (section 3).
5. **None of this will noticeably raise recovered revenue.** The largest commercial weakness is unchanged: safe, but Rs 12,436 per set *behind* simple rules in the simulation (`EFF-08`, not met). These additions improve trust, not income, and must not push back M1, M3 or `EFF-05`.

---

## 2. Comparison matrix

**Classes:** DONE = fully implemented and verified by tests · PART = partially · PLAN = planned, not built · ADD = missing and valuable · NO = unnecessary or incompatible · LATER = future.
"Verified" here means automated tests with a simulated Razorpay, unless another kind is named. Paths are below `apps/api/`.

### Financial rules

| AxiomPay idea | Class | What the code really does | Proof |
| --- | --- | --- | --- |
| Deterministic correctness engine (R-F1) | DONE | `resolve_payment_truth`, `evaluate_recovery_proposal`, `RecoveryOutcomeProof`; no model involved | `test_payment_truth_resolver.py`, `test_recovery_policy.py`, `test_recovery_outcomes.py` |
| Whole numbers in the smallest unit (R-F2) | DONE | `amount_minor` with a currency everywhere; unlike currencies are never compared (`purchase_outcome_reader.money_of`) | `test_purchase_outcome_reader.py` |
| Nine currencies | NO | the shops and Test Mode use INR | - |
| Order, payment, capture (R-F3) | DONE | `decide_payment_transition` never goes back; late success has its own reason | `test_payment_state_machine.py`, `test_payment_projection_integration.py` |
| **Refund pending, processed, failed (R-F3, V4)** | **ADD** | only `payment.refunded` and `refund.processed` are read (`payment_events.py`, `PAYMENT_EVENT_STATES`). No refund is stored by its own ID | section 3 |
| Approval tied to amount, state and expiry (R-F4, INV-09, INV-16) | DONE | `load_approval_facts`; any changed fact cancels it, expiry 24 h | `test_any_changed_fact_cancels_the_approval`, `test_an_approval_expires` |
| Look up before retry (V3, INV-18) | DONE | a lost answer becomes `needs_check`; the link is searched by its reference first | `test_link_behind_a_lost_answer_is_found_and_used`, `test_failed_searches_are_not_counted_as_empty` |
| Same key for each retry (INV-15) | DONE | fixed `reference_id` for each action; Razorpay refuses it twice | `test_person_is_wrong_and_razorpay_still_refuses_a_second_link` |
| `X-Refund-Idempotency`, minimum 100 paise, balance errors (INV-13, 15, 19) | NO | we create no refund | - |
| Repeated and unordered events (INV-20) | DONE | stored once; order does not matter | `test_duplicate_webhook_does_not_create_another_outbox_message`, `test_no_story_breaks_a_payment_rule` |
| Refund total equals the refund objects (INV-14) | ADD | cannot be checked today: the objects are not stored | part of A-1 |
| Unknown is never success or failure (INV-12) | DONE | invariants 1 and 17; the guard says "wait" | `test_silence_and_half_answers_never_count_as_not_paid` |
| "Refund started" differs from "refunded" (INV-11) | ADD | everything is called returned | part of A-1 |

INV-01 to INV-12 are named but not written out in the report. I compared only those whose content can be read from its corrections.

### Verification and tests

| AxiomPay idea | Class | What the code really does | Proof |
| --- | --- | --- | --- |
| **Independent verifier (V1)** | **PART** | three separate looks exist: the live check for five impossible states (`recovery_invariant_monitor.py`); the outcome reader, which never asks our own credit (`purchase_outcome_reader.py`); scores from the hidden log of the simulated world (`simulation/scoring.py`). None recalculates the *ledger* from the raw events | `test_an_impossible_state_stops_recovery_for_that_shop` |
| **Planted faults, "who checks the checker" (V2)** | **ADD** | no tool and no result in the repository | section 4 |
| Random sequences | PART | 27 seeds with crashes, lost answers, joins, refunds and people, checked after each step. **Not in them:** payment on the original order, endings from the shop, promises, the guard, partial or failed refunds | `test_random_event_sequences_integration.py`, 18 kinds of steps |
| Lost answers and crashes injected (V9) | DONE | `lose_next_create_answer`, `lose_next_create_request`, a crash at every step, a killed worker through real processes | `test_worker_crash_at_every_step_leaves_one_link`, `test_whole_way_integration.py` |
| Failed run becomes a test (V7) | PART | the seed is in the test name and three broken stories stay. Not made shorter automatically | `SEEDS` in the same file |
| Simulator checked against real answers (R-F9) | PART | Test Mode events of M1 are saved. No test compares `tests/simulated_razorpay.py` with them | `studies/same_order_proof/evidence/events.jsonl` |
| Hash-chained record | DONE | audit chain and receipts; a rewritten database is found only with a hash kept outside | `test_recovery_receipt_integration.py` |
| Labels for kinds of evidence (V8) | DONE | TEST, SIMULATION, REAL MODEL, TEST MODE, never added together | `ENGINEERING-EVIDENCE.md`, `test_every_answer_says_that_it_is_a_simulation` |
| Test keys only | DONE | orders, payment page and settings require `rzp_test_` | `orders.py`, `core/config.py` |
| Secret scan in CI | ADD | none in `.github/` | - |

### AI, agents and evaluation

| AxiomPay idea | Class | What the code really does | Proof |
| --- | --- | --- | --- |
| Naive agent against guarded agent (R-F7, R-F8) | PART | exists for *collecting*, 10,000 invented purchases. **3 of 5 criteria missed** | `benchmarks/guard/results/run-2.json` |
| MCP gateway for agents (R-F5) | DONE, off | our guard has HTTP and MCP addresses, read-only. It answers; it does not carry out the payment | `test_mcp_stands_at_the_same_door`, `test_apart_and_bounded_integration.py` |
| Recovery through Razorpay's own MCP server | NO | a second way to move money beside the one with saved intents would weaken invariants 15 to 18 | - |
| **Each trap has a legitimate twin (V5)** | **PART** | the guard run counts lost sales (8,752 to 7,379 paid) and customers never asked (1,008), but cases are not paired | `app/evaluation/guard/run.py` |
| "Cannot be known" as its own result | DONE | 6 of 6 such invented cases (`EFF-01`) | `test_diagnosis_evaluation.py` |
| Success in *all* repeated runs, pass^k (V6) | LATER | each model case ran once. Only useful with an approved model budget | - |
| Ranges by group of cases | DONE | per set of purchases, not per purchase | `domain/experiments/ranges.py`, `MEASUREMENT-PLAN.md` |
| Sealed test set | DONE | locked benchmark, protected messages, frozen pilot | `evaluation/messages/protected.py` |
| No model as judge | DONE | scoring is code everywhere | `evaluation/*/scoring.py` |
| Untrusted text cannot command | DONE | text is a claim, never a permission | `test_hostile_text_can_only_bring_a_person_in` |
| OpenRouter, DeepSeek, 800 runs | NO | needs a budget and answers no open question of ours | - |
| CI gate for changed models | LATER | the gates of AR-17 cover it; no model is live | `customer_messages/ai_modes.py` |

### Product

| AxiomPay idea | Class | Remark |
| --- | --- | --- |
| Side-by-side view of two approaches | PLAN | two-futures data and API are built (`test_two_futures.py`); the page is feature 3, Stage 4 |
| Page "how healthy is the checker" | LATER | a section of the evidence page in M13, not a new page |
| Demo without keys | PLAN | feature 16, M14 |
| Payouts, refund actions, digital twin, fine-tuning, new name | NO | outside the goal |

---

## 3. The defect: a refund that fails

**What is known**

- Razorpay lists four refund events: `refund.created`, `refund.processed`, `refund.failed` and `refund.speed_changed` ([Razorpay: refund events](https://razorpay.com/docs/webhooks/refunds)). A refund can also stay pending ([Razorpay: refunds FAQ](https://razorpay.com/docs/us/payments/refunds/faqs.md)).
- We read only `refund.processed`. The other three are skipped without a note for a person (`payment_webhook_processor.py`, disposition `SKIPPED`).
- The returned amount can only grow (`payment_projector.py`: `max(...)`), and `refunded` is a final state (`state_machine.py`).
- The same amount is taken from Razorpay's answers to our own questions (`payment_truth_reconciliation.py`). If Razorpay raises it while a refund is still pending, we already call it returned.

**Reproduced** (TEST, simulated events, both forms: state `refunded`, and `captured` with the full amount returned)

| Moment | Ledger |
| --- | --- |
| Customer paid twice | possible double payment Rs 3,499 |
| Refund of the second payment reported | recovered Rs 3,499, the double payment is gone |
| Later report: captured, nothing returned | **unchanged** |

**What it means:** the warning for the person disappears and does not come back, while the customer has paid twice. In the other direction, a failed refund of the recovered payment would understate recovered money and tell the shop `payment_returned`.

**What it does not mean:** nobody is asked for money again. Contact stays stopped.

**What is not known:** whether Razorpay raises `amount_refunded` when a refund is created or when it is processed, and whether it lowers it after a failure. The documentation does not say, and its sample for `refund.failed` shows the *same* returned amount as the one for `refund.processed`. So the amount on the payment cannot be trusted alone. How often this happens is not measured.

---

## 4. Measured: do our tests notice planted faults?

One small fault at a time, for example `<` instead of `<=`, or a rule that never applies. In memory only. First against the unit tests beside each file.

| File | Tried | Caught | Missed |
| --- | --- | --- | --- |
| `domain/payments/truth.py` | 60 | 48 | 12 |
| `domain/payments/state_machine.py` | 25 | 20 | 5 |
| `domain/payments/failures.py` | 50 | 41 | 9 |
| `domain/recovery/policy.py` | 90 | 62 | 28 |
| `domain/recovery/outcomes.py` | 60 | 48 | 12 |
| `domain/recovery/outcome_classifier.py` | 60 | 55 | 5 |
| `domain/guard/verdict.py` | 90 | 80 | 10 |
| **Together** | **435** | **354 (81%)** | **81** |

I then tried 13 of the most important misses again, against the database tests and other tests that name the same rules. **Five were caught there, one changes nothing, seven stay real gaps:**

| Where | Fault that nobody noticed | Why it matters |
| --- | --- | --- |
| `guard/verdict.py:403` | after a charge, an answer of Razorpay from up to two minutes *before* it is accepted | a second agent could charge again. The test tries only "long before" and "now" |
| `recovery/policy.py:440, 547, 584` | the list shown to a person says "passed" for *already paid*, *sources disagree*, *customer named a day*, and the reverse | the decision itself is made elsewhere and stays right; the person would see the wrong reason |
| `recovery/policy.py:654` | the same for a wrong currency | same |
| `recovery/policy.py:326` | an amount exactly at the automatic limit is treated the other way | the border is not tested |
| `payments/truth.py:86` | the oldest list of payments counts instead of the newest | a payment that appears later would stay "missing" |

**The product code is right in all seven places.** The tests would not notice if somebody broke it.

**Limits:** a random part of the places in most files; simple faults only; many of the other 68 misses concern input checks or change nothing, and were not looked at one by one; the seven were not tried against the whole suite. `domain/experiments/outcomes.py` was started and not finished, because its tests are slow. 81% is no quality mark and should not become a target.

---

## 5. Would the ideas really help?

| Idea | Financial safety | AI | Recovery | Reliability | Evaluation | Shop | Revenue |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A-1 refund finality | **yes** | - | - | yes | cleaner outcomes | **yes**, correct warnings | small correction, up or down |
| A-2 planted faults | indirectly | - | - | **yes** | **yes** | - | none |
| A-3 second calculation | **yes** | - | - | **yes** | yes | trust in the numbers | none |
| A-4 wider random stories | **yes** | - | - | **yes** | yes | - | none |
| A-5 paired cases | - | **yes** | shows needless "wait" | - | **yes** | - | only by showing where we wait too much |
| A-6 to A-8 | small | later | - | yes | yes | - | none |

---

## 6. Recommendations, in order

Effort: S up to one day, M two to three, L four or more. All can be built for Rs 0 without a model. `A-n` are names in this report, **not** new requirement IDs.

### A-1. Refund finality · first · M

- **Build:** store each refund by its ID with amount and state; read `refund.created`, `refund.processed` and `refund.failed`; only *processed* counts as returned; *pending* shows "return started"; *failed* opens the double payment again, corrects the ledger with a new entry, and tells a person. We still refund nothing.
- **Belongs to:** F-27, AR-10, AR-11, `EFF-10` ("refund" is one of its ten changes). Tracker entry by session A.
- **Needs:** one migration, so session A. Changes how the ledger reads refunds; old rows stay.
- **Risk:** existing refunds have no object. They stay "returned, source: payment" and are not recalculated.
- **Accepted when:** all orders of created, processed and failed give the same end; repeats change nothing; a failed refund brings the warning back within one round of the worker; the shop gets a corrected result; contact stays stopped in every case; the table in section 3 ends with "possible double payment".
- **Test Mode check, with your approval:** one test refund, reading the payment before, during and after. It settles when `amount_refunded` changes. It cannot show a failed refund for certain.

### A-2. Close the seven gaps, then keep the tool · second · S, then S

- **Build:** tests for the seven places; the small tool (about 60 lines, no new library) as a study started by hand, not at every push.
- **Belongs to:** F-34, Stage 2 "Proof".
- **Accepted when:** each of the seven faults makes a named test fail; every other miss in the chosen files is caught or explained in one line as harmless. No percentage as a goal, because that invites tests without meaning.
- **Risk:** running time. Seven files took about ten minutes on four processors.

### A-3. A second calculation of the money · third · M

- **Build:** a small read-only part that works out paid, returned and credited money for each purchase from the stored raw events alone, and compares it with ledger, credit and result to the shop. It imports nothing from the services it checks; a test enforces that. A difference goes to a person. It corrects nothing.
- **Extends** the check of impossible states and the outcome reader. It replaces neither.
- **Belongs to:** F-27, F-34, AR-15. Best after A-1, otherwise it repeats the same blind spot.
- **Accepted when:** no difference in all random stories, the replays of `studies/hero_scenarios` and the way through real processes; at least ten planted ledger faults are found; a purchase with missing events is "cannot be checked", never "right".
- **Limit:** both read the same stored events. A lost event stays unseen by both.

### A-4. Random stories for what was built since · third, beside A-3 · M

- **Build:** steps for payment on the original order, end or new amount from the shop, a promise and its decision, an allowed question of another agent, and partial, pending and failed refunds.
- **Why:** F-34 is `VERIFIED` for the rules of its time. A1 to A4 came later and are proved only by individual tests. The race that A4 corrected in `83b2a41` is the kind of fault such stories look for.
- **Accepted when:** the old 27 seeds still pass unchanged; new seeds cover every new step at least 20 times; no allow after a stop, cancellation or payment; at most one credit; each fault found stays as a seed.

### A-5. Paired cases in B4 · with B4 · S

- **Build:** in the new measurement of missed stops and in the agent run: for each dangerous case a harmless twin that differs in one fact. Report both numbers: dangerous let through, harmless held back.
- **Belongs to:** AR-13, AR-14, AR-17; T-84, T-86.
- **Accepted when:** pairs are declared before the run; both numbers have their range. Existing runs and their five criteria stay untouched.

### A-6 to A-8. Small ones

| | What | Where | Effort | Accepted when |
| --- | --- | --- | --- | --- |
| A-6 | compare the simulated Razorpay with saved Test Mode answers | before the Test Mode run, M3 / M14 | S | every field we read exists with the same type in both; differences are listed |
| A-7 | secret scan in CI | session A, any time | S | a planted fake key makes the job fail |
| A-8 | "right in all repeats" for model runs | only with an approved budget, new plans only | S | several repeats per case are declared and paid for. **The frozen second pilot is not changed** |

### Not recommended

Refund creation and its keys, recovery through Razorpay's MCP server, more currencies, a model as judge, new paid benchmarks, a separate viewer, and any replacement of the existing checks.

---

## 7. Place in the roadmap

No stage, feature or requirement is removed, moved or renamed. "Final order: four passes" stays.

| Step | When | Who | Depends on |
| --- | --- | --- | --- |
| Merge A4 (PR 44) | now, your decision | owner | - |
| A-2, the seven tests | with B4 and C4. The guard test belongs to B, the others to A | A, B | A4 |
| A-1 | small step A5, before promises or the guard are switched on | A | A4 |
| A-5 | inside B4 | B | your start of B4 |
| A-3, A-4 | after A5, **before** the Test Mode run | A | A-1 |
| A-6, A-7 | before the Test Mode run | A | - |
| One test refund | with the Test Mode run of M3 | owner | your approval |
| A-8 | with the first approved model run | - | budget |

If time is short, A-1 and the seven tests stay. A-3 to A-8 may wait. M1, M3 and `EFF-05` come before all of them, because only those can improve income.

---

## 8. A reusable library later?

**Possible, but not now.** `app/domain` has about 14,000 lines and imports no database, web or provider library, which is the hard part and already done.

| Candidate | Ready? | What is in the way |
| --- | --- | --- |
| payment truth, state machine, failure classes | nearly | types come from `domain/recovery/contracts` |
| money proof `RecoveryOutcomeProof` | nearly | names tied to payment links |
| assignment, ranges, extra money (`experiments`) | yes | imports nothing else from the product |
| guard rules | no | imports recovery, promises, endings and investigation |
| second calculation (A-3) | would be the best core | does not exist yet |

**Order:** build A-3 without imports from our services; keep the border with a test; extract only when a **second** project really uses it, for example ReviewBound. Before that, a library costs versions and documents and earns nothing. It is new scope and would need your decision in `FUTURE-FEATURES.md`.

---

## 9. Corrections to the AxiomPay report

| Report | What I found |
| --- | --- |
| ReclaimRail overlaps in "refunds" | wrong: we read refunds and create none |
| Razorpay's change #146 is probably in no release; newest is v1.2.1 | outdated. It was merged on 27 October 2026, and [version 1.3.0](https://github.com/razorpay/razorpay-mcp-server/releases) is dated 13 November, so it is probably included. I did not check the package itself |
| "Refund once after a timeout" as main demo | not our product. Our equal scene exists: a lost answer for a link, then one link |
| At least 90% of planted faults caught as gate | arbitrary; explaining each miss is more honest |
| "Pending is not success" | right, and it exposed a real gap |
| Results about other projects and studies | not checked by me, and no recommendation here depends on them |

## 10. Limits of this audit

- One reader, no second opinion. Code was read where a feature of the report touches it, not line by line.
- "Done" rests on existing tests and CI. I did not run the whole suite again.
- Simulated events only. The behaviour of Razorpay after a failed refund stays open.
- Benefits in section 5 are judgement, except where a number is given.
