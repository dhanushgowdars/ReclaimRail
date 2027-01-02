# ReclaimRail master roadmap

Approved by the owner in December 2026. This is the only place for the vision, the 17
features and the stages. Current status lives in [`PROGRESS.md`](PROGRESS.md). Requirement
status and evidence live in [`ACCEPTANCE-MATRIX.md`](ACCEPTANCE-MATRIX.md).

**Looking for what is built next? "Phases 0 to 8" below,** once it is approved. Every order of work after it ("Remaining priorities", M0 to M14, "Final order: four passes", "Execution sequence") is kept as history and as the source of conditions.

## Vision

**Recover the purchase, not the payment.**

Razorpay can report a payment as failed and later report that it succeeded. A customer may
also retry on the same order. If a merchant sends a recovery link in between, the customer
can pay twice for one purchase. ReclaimRail treats every attempt and every recovery link as
one purchase. It decides when to wait and when to act, and it asks Razorpay to cancel its own
link when another payment for the purchase succeeds.

Say "we focus on this". Never claim to be the only project that does. The double-payment risk
depends on merchant settings and on whether a recovery link has its own Razorpay order. The
Test Mode order experiment settles the second point.

## Architecture summary

| Layer | Responsibility |
| --- | --- |
| Signed webhooks, outbox, Redis workers | receive each Razorpay event once and survive restarts |
| Payment truth | decide the versioned status of each payment attempt from evidence |
| Purchase | combine every attempt and recovery link; hold the single recovery slot |
| AI investigator | read same-case evidence, explain and suggest; it has no authority |
| Policy, approval | allow, block, escalate or stop; bind a person's approval to the facts they saw |
| Durable actions | save the intent, call Razorpay, and look up before any retry |
| Outcome ledger, audit chain | count provider-confirmed money once; make changes detectable |

Details: [`../architecture.md`](../architecture.md), [`../domain-model.md`](../domain-model.md),
[`../contracts.md`](../contracts.md). Safety rules: [`../INVARIANTS.md`](../INVARIANTS.md).

## The 17 features

| No. | Feature | Stage |
| --- | --- | --- |
| 1 | One purchase, one recovery (stand-out) | 1 |
| 2 | Late-success guard (stand-out) | 1 |
| 3 | Two-futures demo (stand-out) | 4 |
| 4 | AI claim checker (stand-out) | 3 |
| 5 | AI investigator | 3 |
| 6 | Outage detection | 3 |
| 7 | Payment truth, viewed across the purchase | 1 |
| 8 | Rules and stopping limits | 1 |
| 9 | Approvals that expire when facts change | 1 |
| 10 | Crash-safe actions | 1 |
| 11 | Payment links and messages | 4 |
| 12 | Money ledger | 1 |
| 13 | Fair measurement | 2 |
| 14 | Recovery receipt | 4 |
| 15 | Simpler product | 4 |
| 16 | One-click online demo | 5 |
| 17 | Real Razorpay Test Mode run | 5 |

## Stages

One stage at a time. Every stage ends with automated tests, visible frontend evidence and
owner review.

### Stage 0: Reconciliation

Audit the branches, documents and tests before changing anything. Exit: the owner approves the
findings and the Stage 1 task list.

### Stage 1: Safe core

Features 1, 2, 7, 8, 9, 10 and 12.

| Task | Accepted when |
| --- | --- |
| 1.0 Documents and branch | no requirement ID is lost, links work, no application file changes because of it |
| 1.1 Record every payment on an order | a later success or failure on the same order is stored, with or without the Payment Lab; no test is skipped |
| 1.2 Purchase record | existing data is backfilled; a paid purchase never becomes unpaid; a second Razorpay order for the same shop purchase joins it |
| 1.3 One active recovery per purchase | simultaneous failures create one active case, enforced by the database |
| 1.4 Recovery for any failed payment | non-Lab failures open one case after a settling time; failures on our own links open none; switched on after the Test Mode experiment |
| 1.5 Purchase-wide late-success guard | success on any attempt stops an unsent action and withdraws a sent link; paying twice goes to a person |
| 1.6 Approvals bound to facts | a change in case, truth, purchase, action, amount or evidence cancels the approval |
| 1.7 Crash-safe link creation | an unknown result is looked up before any retry and never creates a second link |
| 1.8 Limits and emergency stop | attempts, quiet time and stops count per purchase; uncertain failures wait; every refusal has a fixed code |
| 1.9 Ledger | each purchase is counted once; "link withdrawn" and "possible double payment" are shown honestly |
| 1.10 Frontend | the case page shows every attempt, the stop reason and approval validity; browser tests run in CI |
| 1.11 Exit gate | random event, retry and crash sequences keep every invariant; the full suite passes with no skips |

### Stage 2: Proof

Feature 13. Compare four approaches on the same simulated purchases: do nothing, simple rules,
a basic agent and ReclaimRail. Report money recovered, double payments, messages and lost
sales, with ranges and the cases where ReclaimRail loses. Exit: a fresh copy reproduces every
number with one command. The AI is measured again after Stage 3 and before submission.

Work order, approved by the owner on 22 December 2026. Tasks 2.0 to 2.5 come first; the owner
reviews before the final test set is opened. Status: `PROGRESS.md`. Method: `MEASUREMENT-PLAN.md`.

| Task | Requirements | Accepted when |
| --- | --- | --- |
| 2.0 Measurement plan | F-31, P23-03, P23-05 | the four approaches, scores, assumptions and their sources, and what counts as a loss are written down before any result exists |
| 2.1 Purchase generator | F-30, P23-01 | the same seed always gives the same purchases; each has hidden facts (late success, would pay anyway, patience, second order); no approach can read them, and a test proves it |
| 2.2 Simulated Razorpay and clock | F-30, P23-02 | days run in seconds; delays, repeats, wrong order, lost answers and refunds are covered; it can never reach the real Razorpay |
| 2.3 Four approaches | F-31, DEMO-08, P23-03 | all face the same customers, luck and information cutoff; ReclaimRail runs the real Stage 1 services on PostgreSQL, not a copy of the rules |
| 2.4 Scoring | F-31, P23-04, P23-05 | money beyond doing nothing, double payments, messages, lost sales and cases for a person; every case is saved, failed runs stay in the totals, and totals equal the sum of cases |
| 2.5 Tuning, then freeze | F-31, P23-01 | waiting times are chosen on 40 build purchases only; settings are then locked with a hash; the owner reviews before the test set is opened |
| 2.5b Improvements before the final test, approved by the owner on 22 December 2026 | F-05, F-16, F-31 | one controlled reminder; permission stored outside the Payment Lab; payment checks that end; staff tasks explained; original and new version compared on development purchases; the original lock stays provable; the owner reviews |
| 2.5c Recovery investigation, approved by the owner on 23 December 2026 | F-05, F-16, F-27, F-31 | both double payments reconstructed; the revenue gap explained purchase by purchase; waiting times compared on new development purchases under rules declared first; staff work and reminders measured; the owner reviews |
| 2.5d Safety corrections after an independent review, approved by the owner on 23 December 2026 | F-05, F-16, F-31 | unknown and vague failures wait; both messages ask Razorpay about all known orders first; messages after a payment are counted in three groups without changing the strict count; no shared simulation settings; labels say who decided; the lock renewal is only proposed; reviewed by the owner on 23 December 2026 |
| 2.6 Final test and stress test | F-31, F-37, P23-05 | 120 new purchases per set, 20 sets planned (at least 3; `DEC-083`), run once; ranges shown; ReclaimRail is also run without purchase grouping (deferred, `DEC-091`, still required); the assumptions that make it lose are listed |
| 2.7 Six key scenarios | P23-06 | all six run with a simulated Razorpay; the AI-timeout half of scenario 5 and the real payment in scenario 1 stay open for Stages 3 and 5 |
| 2.8 One command and results page | F-37, P23-02, P23-04 | one command rebuilds every number from a fresh copy; the page shows them with a "simulation" label and replaces the scripted 48-case totals; browser tests cover it |
| 2.9 Exit gate | all of the above | full suite and CI pass with no skips; documents updated; a milestone waits for owner review |

Rules for this stage:

- No live Razorpay or AI calls. ReclaimRail is measured with AI off and labelled so. The AI is
  added as its own comparison after Stage 3, on a second test set that nobody opens before then.
- The four approaches above replace the four AI-focused ones in archived P23-03. Those
  comparisons are kept for Stage 3 (F-36).
- Simulated money is stored apart from real totals and never added to them.
- No unsafe switch is added to the product. "Without purchase grouping" is made inside the
  simulator, by hiding the link between payments.
- Results are reported as they come out, including where ReclaimRail loses. Behaviour rates
  without a source are called assumptions.
- The 48 scripted cases stay as rule tests. They are no longer shown as results.

### Stage 3: AI

Features 4, 5 and 6. Build the claim checker first. Test both the single-call and the
multi-step designs on fresh cases before choosing one. The provider stays open until those
tests show it is reliable. The unmet Phase 17B quality thresholds move here. Exit: new messages
are scored against simple keyword rules, a false claim is rejected on screen, and the product
still works with AI switched off.

**Built in parallel** (`DEC-094`): Stage 3 lives on its own branches while 2.6 waits for its public random number.
Nothing of Stage 2 is dropped by this. Still to do there: drawing the seeds, 2.6 from the locked branch, 2.7 to 2.9, and the
benchmark again with AI before submission.

| Step | State |
| --- | --- |
| Refused link requests (429) | done, `DEC-095` |
| Customer messages: signed entry, storage, deletion, effects | done without AI |
| Rule reader in English, Hindi and Hinglish (the bar for any AI) | done; scored on known messages only, see `PROGRESS.md` |
| Claim check for customer messages | done; not on a page yet |
| Known test messages with answers | done: 212 invented messages, labelled once, not independently checked. `MESSAGE-EVALUATION.md` |
| Single-call reader and step-by-step reader behind the same interface, with stand-ins | done |
| Comparison of rules, single call and step by step | runner and scores done; every real run needs its own approval |
| First run with a free provider on ten known messages | done, exploratory: `MESSAGE-EVALUATION.md`, "Pilot 1" |
| Answer format v2, three kinds of pause, shadow measurement | done offline, no model called: `DEC-111` to `DEC-113` |
| Second run: 40 other known messages | done, `DEC-115`: the single call met all fixed criteria; the investigator did not. Architecture accepted as candidate: `DEC-117` |
| Conditions before an AI reads real customer messages (`DEC-108`) | all five built and tested without a model: `DEC-112`, `DEC-118` to `DEC-121`. The privacy step is not yet measured with a model |
| Single call connected to the product, shadow only | done with saved answers, off by default: `DEC-122`. No provider can be called |
| Merchant order registration (priority 1, `DEC-125`) | built, `DEC-126` to `DEC-131`; not yet tried with a real shop or Razorpay |
| Investigator for payment cases: whole purchase, gaps, claim check, advice (priority 2) | built, `DEC-135` to `DEC-140`. Pilot with a real model **not passed** (`DEC-166`). Connections by rules, corrected form, only on request: `DEC-169`, `DEC-170`. Contract: `docs/contracts.md`, section 29 |
| Real run of the payment investigator | full run not authorised (`DEC-142`). The pilot is used up. The corrected form needs new cases, a stronger bar and a new approval |
| Recovery decisions with evidence (priority 3) | built, `DEC-143` to `DEC-150`. Contract: `docs/contracts.md`, section 30. Open: their effect on money is not measured, and no page shows them |
| Outages (priority 4) | built in the backend, `DEC-145`, `DEC-146`, `DEC-151` to `DEC-161`. Page: Stage 4 |
| Unseen messages by independent writers and labellers | procedure and tools done; needs people |
| Choosing provider and design by a fresh test | after the unseen messages exist |
| Semantic check for the investigator's claims | done with priority 2. Action filter (F-18): built with priority 3 |

**Milestone after order registration (built on 24 December 2026): the payment investigator (F-12) finds the evidence of the whole purchase**, with several orders, conflicting
attempts and missing evidence. Same investigator, same limits, no provider call. Why it found too little before, from the code
and the second run (1 lookup in 8 cases, 0 of 8 hidden records, 3 of 11 conclusions refused):

| Cause in the code | Work |
| --- | --- |
| Every tool reads only the payment attempt that opened the case (`recovery_case.payment_attempt_id`) | the tools read the whole purchase: all known orders and attempts, each named in the result |
| The model is not told what is missing | a list of gaps, made by our code: undecided attempt, old evidence, sources that disagree, provider not reachable |
| Facts in the prompt look complete, and the instruction says many messages need no lookup | for a payment case each open gap must be looked up or named as open. Without that, the answer is refused and the rules decide |
| "Unavailable" is a dead end; `get_similar_outcomes` never has data | every failed lookup says why and what else can be tried; a tool without data is not offered |
| Citations are checked for existence, not for meaning | the claim check of customer messages is used for conclusions about payments too |

Cases to build and test, each with stand-ins: conflicting attempts, late authorization, unclear capture, possible double payment, missing or
contradicting evidence, provider outage, a conclusion without support. Done when stand-ins find every hidden record that a tool can reach, every
unsupported conclusion is refused, and no existing test or tool is lost. Only then is a real run worth proposing.

**Priority 4, outages: built in the backend on 25 December 2026** (`DEC-151` to `DEC-161`; contract: `docs/contracts.md`, section 31).
Groups of failures are compared, outages can cover one shop, bank, method or everything, recovery starts again in steps, every outage names its
source, its cases can be read together, and a fresh database shows the whole way from failed payments to resumed recovery. Still open: the page
(Stage 4), values measured with real traffic, and what it changes in money.

**Measured on 25 December 2026** (priorities 2 and 5): the investigator did not pass its pilot (`DEC-166`), and none of four changes to approvals goes into the
product (`DEC-168`). The 24-hour rule and the expiry of approvals stay until the owner changes them.

**Milestone: connected evidence and message hours** (priorities 2, 3 and 5; F-12 to F-18, F-23, F-31). Built on 25 December 2026 (`DEC-169` to `DEC-174`), as planned here:

1. **Our code makes the five connections that the pilot asked a model for:** the payment on another order, the two payments that kept the money, the outage and the payment it
   concerns, the approval and the later payment, the claim and the payment it names. Stored with the advice of every case. Advice only. Accepted when each is found in new cases and none is invented.
2. **The investigator on request:** a corrected answer form (one form for each kind of finding, subjects filled in by code, lengths stated), tested offline with saved and handwritten answers. Off by default,
   started only by a person. New pilot cases are frozen **against the stronger rules**. The pilot itself needs its own approval.
3. **Hours for a first message** as a setting, then a new, declared comparison of "no question for small amounts" with that rule.

| Part | State |
| --- | --- |
| 1. Connections | built: the five, and three beside them. In every decision and investigation |
| 2. Investigator on request | built and tested offline, off by default. **No new cases are frozen and nothing is evaluated** |
| 3. Hours | built, for each shop. The comparison is **not** made |
| Way from a customer message to a stored decision, with what AI added | built with a saved answer of the selected model, in shadow |

**Milestone: receipts and two futures, backend** (F-28, F-44 without its page, feature 3 without its page, F-12, F-31; P21-07, P21-08, and P22-10 without its page). Approved and built on
25 December 2026 (`DEC-175` to `DEC-178`):

| Part | State |
| --- | --- |
| One document for a whole recovery, with its hashes | built, issued by the recovery worker. `docs/contracts.md`, section 33 |
| An address that says valid, changed or incomplete | built, for reviewers and for the shop itself. The page belongs to Stage 4 |
| Saved pairs "with and without ReclaimRail" | built, all 1,200 purchases, labelled simulation. Section 34. The page belongs to Stage 4 |
| New cases for the corrected investigator | frozen, **not run**. Needs its own approval (`INVESTIGATION-EVALUATION.md`, "Second pilot") |

**Still required after it.** None of these is done, deferred or dropped (owner instruction of 25 December 2026):

| Requirement | Where it belongs |
| --- | --- |
| Independent evaluation of the AI for customer messages in several languages | priority 6 |
| What AI adds in daily use, and to recovered money | priorities 5 and 6 |
| Fewer pauses that only language caused, released safely | priority 5; waits for priority 6 (`DEC-109`) |
| What the hours for messages cost or bring, with a person who also refuses requests | priority 5 (`DEC-172`) |
| Ending an unclear failure early, with proof from Razorpay | "Kept active, not built" below |
| A message during the wait that asks for no money, with permission | same |
| The new payment on the original order | priority 7, same |
| The protected benchmark of Stage 2 | 2.6, own approval and branch |
| All pages of Stage 4 with the Investigation Room | Stage 4 |
| Razorpay Test Mode, deployment and submission | Stages 5 and 6 |

**Next, proposed:** the steps of "Execution sequence" below. They keep both earlier proposals: the frozen second pilot is step 2, the comparison with hours for messages is step 1.

**Where AI can still earn its place:** in words that rules cannot read. 142 of 212 known messages are paused only because the rules do not understand them. The selected
single-call reader stays in shadow until people outside the project have written and labelled the protected messages (priority 6), and what it changes in recovered money
is measured only after that. Both stay required.

Research priorities, set by the owner on 23 December 2026 after 2.5d. They guide Stage 3 and are not started:

1. Less unnecessary human review. Today 360 of 434 simulated approvals come after the customer has left; 337 of them had left during the 24-hour wait.
2. Understanding customer messages in several languages.
3. AI recommendations tied to stored evidence.
4. Support for recovery steps that the rules or a person already allow.
5. Measure both safety and the contribution to revenue.
6. Alternatives to long waits that cover every vague failure.
7. An independent comparison with keyword rules and fixed rules.

None of them lets an AI loosen a safety rule. Whether it may do more than add caution is still an open question
in `PROGRESS.md`.

### Stage 4: Experience

Features 3, 11, 14 and 15. Five pages: Demo, Cases, Reviews, Results and Receipts. Exit: a new
visitor can explain the idea after one minute.

### Stage 5: Real run

Features 16 and 17. Exit: in Razorpay Test Mode, one payment is recovered, one case is blocked
and one link is cancelled, with saved proof and a public demo. Late success cannot be produced
in Test Mode, so it stays simulated and labelled.

The order-ID experiment does not wait for this stage. Run it as soon as Test Mode keys are
available.

The same session should also store real failure payloads (code, reason, source), try whether an order
list shows notes and new payments at once, and check if a customer can resume the original order.
Steps: `STAGE-2.5D-PROPOSAL.md`, section 9. "Resume this order" is a feasibility check, not a promised
feature (`DEC-085`).

### Stage 6: Submission

README, architecture diagram, results, five-minute video and answers to likely questions.
Exit: a stranger can run the project from a fresh copy using only the README.

## Phases 0 to 8: the plan to the finished product

**Proposed on 2 January 2027. It is in force once the owner has merged the pull request that brought it here (OD-1).** Until then "Final order: four passes" is the order. It sorts the same approved scope; it removes, lowers and defers nothing. What needs its own yes is named in the column "Own yes" and explained in [`execution/OWNER-DECISIONS.md`](execution/OWNER-DECISIONS.md).

Basis: the audit of 2 January 2027, [`research/roadmap-reconciliation-2027-01-02/`](research/roadmap-reconciliation-2027-01-02/README.md). Status of each package: [`execution/TRACKER.md`](execution/TRACKER.md). Where each requirement went: [`execution/TRACEABILITY.md`](execution/TRACEABILITY.md). Who owns which file: [`execution/SESSIONS.md`](execution/SESSIONS.md). The other files: [`execution/README.md`](execution/README.md).

**How to read it.** `W2.7` is package 7 of phase 2. Phases overlap: a package starts when everything under "Needs" is merged, not when the phase before has ended. One session does its packages one after the other, in several pull requests, without asking for each step. **The order of packages for each session stands in its prompt** ([`execution/KICKOFF-PROMPTS.md`](execution/KICKOFF-PROMPTS.md)), not in the order of the rows; a session may change it with a written reason. All numbers about effect keep their kind: TEST, SIMULATION, REAL MODEL, TEST MODE.

| Phase | Purpose for the shop and the customer | Ends when |
| --- | --- | --- |
| **0. Roadmap baseline and owner decisions** | everybody works from one plan | the plan is merged, open work is joined, the four shared contracts are written |
| **1. Money, backend, safety, reliability** | every number about money stays right after refunds and disputes, and every fault reaches a person | W1.1 to W1.5 and W1.9 merged; random stories with disputes pass; no table of phase 2 waits |
| **2. Messages and the customer** | a customer is reached in a real way, can answer, and a stop always wins | one purchase with its whole talk, both directions, in tests with a stand-in; one real mail if approved |
| **3. AI that reads, investigates and explains** | staff understand unclear cases faster; AI adds care and words, never truth or money | each part has its gate, its fallback and its honest result, also if the result is "not used" |
| **4. Strategy, outages, effect** | the next step fits the cause and the customer, and its worth is measured fairly | the table runs beside today's choice; outages are explained; results are shown by kind |
| **5. Razorpay and independent acceptance** | the version that we show was seen working with the real provider | W5.3 and W5.6 done on one named commit; open points are written down |
| **6. The professional frontend** | a shop, a customer and a judge can use everything without an API | each function has a page or a written reason; W6.10 passed |
| **7. Shops, host, operation** | a stranger can start it, a shop can connect, a fault is noticed | W7.1 to W7.3, W7.6 and W7.7 done; W7.4 and W7.5 done or decided otherwise by the owner |
| **8. Final acceptance, demonstration, release** | one commit that we can defend line by line | `RELEASE-CHECKLIST.md` read on one commit |

**How a package moves:** contract → table → rules → service and worker → API → tests, also for wrong order, repeats and killed workers → page (phase 6) → joined test → Test Mode where possible → documents. A package is not finished because its unit tests pass.

### Phase 0: Roadmap baseline and owner decisions

| Package | What is delivered | Requirements | Uses what exists | Needs | Accepted when | Final proof | Session; own yes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **W0.1** The plan is reviewed and merged | the owner reads, changes or approves the plan | - | this pull request | - | merged by the owner; `check_plan.py` passes on `main` | - | O; OD-1, OD-2 |
| **W0.2** Open work is joined | 87 is merged (`8a3038a`); its lines in work log, evidence index and matrix come with this plan | AR-14, AR-17 | pull request 87 (P5), branch `claude/awesome-brown-yuuv8k` | - | `main` is green; the shadow still changes nothing | CI on `main` | A |
| **W0.3** Contract window | four shared contracts, in this order, because each frees several sessions: (1) the life of a message and its bounces (table M-2a); the record of both directions follows as M-2b: D writes, A reviews; (2) an item that waits for a person, and who the person is (M-3, W1.9): A writes; (3) disputes and part refunds (M-1): A writes; (4) what an AI part reports about itself: version, mode, cost, failure: B writes, A reviews. Names, states, events, who writes, who reads | - | `docs/contracts.md`, `apps/api/app/domain/recovery/contracts.py` | W0.1 | D, C, F and I can work against a stand-in with the same names; nobody guesses a field | review by A, B and D | A |

**Joins at:** the merge of this plan. **Handoff:** every session has read its prompt in `execution/KICKOFF-PROMPTS.md`.

### Phase 1: Money, backend, safety, reliability

| Package | What is delivered | Requirements | Uses what exists | Needs | Accepted when | Final proof | Session; own yes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **W1.1** Disputes after a successful recovery | table for disputes (amount, phase, state); effect on ledger, result to the shop and receipt; second calculation reads it. The facts of a dispute are stored first and need no decision; only the effect on money waits for OD-6 | F-27, F-28, AR-10, AR-27, EFF-10, RR-08 | `apps/api/app/services/recovery_limits.py`, `apps/api/app/services/shop_delivery_service.py`, `apps/api/app/services/recovery_outcome_service.py` | W0.3 | opened, lost, won and closed, each before, at and after a recovery, repeated and in the wrong order: the recovered sum is right every time; random stories contain disputes | TEST, then W5.3 with the prepared test disputes, labelled | A; OD-6 |
| **W1.2** Refunds to the end | a part refund gets its own word to the shop; lost refund events are found by a new look; the two open rules, if approved | F-27, F-28, AR-10, EFF-10 | `apps/api/app/services/payment_refund_service.py`, `apps/api/app/domain/payments/refunds.py`, `apps/api/benchmarks/refund-rule` | W1.1 | each order of events, also with one lost: ledger, result and receipt agree with the second calculation or say `cannot_be_checked` | TEST, then W5.3 | A; OD-5 |
| **W1.3** Result and receipt for the shop on every route | a signed result also for recoveries by link; the receipt check reachable on the public entry; a payment on our link stands in one purchase only | AR-10, AR-12, F-28, F-44, RR-13, EFF-09 | `apps/api/app/workers/recovery_message_worker.py`, `apps/api/app/services/shop_delivery_service.py`, `apps/api/app/api/routes/recovery_receipts.py` | W1.1 | the whole-way test passes on both routes, also with a killed worker; a shop checks its own receipt and cannot read another's | TEST, then W5.3 | A |
| **W1.4** Replay of a dead event by an operator | an address and a command that replay one event with a reason | P16-10, F-02, AR-29 | `apps/api/app/services/payment_event_replay.py` | W1.5 | a replay acts once; twice is refused; every replay names a person and a reason | TEST; page in W6.6 | A |
| **W1.5** Operators with a name, and a record of security events | table of operators with roles; each decision stores the proven person; refused logins, tokens and shop signatures are stored | P19-04, P21-09, F-46, F-22, AR-28 | `apps/api/app/api/reviewer_access.py`, `apps/api/app/api/routes/recovery_approvals.py`, `apps/web/src/lib/operator-proxy.ts` | W0.3 | no decision without a proven person; a typed name has no effect; refused tries are listed | TEST, security read by V | A |
| **W1.6** Abandoned checkout as its own kind of case | its own kind of case with stop rules; no contact; then a message rule if approved, and a comparison group | AR-08, F-08, RR-07 | `apps/api/app/services/abandoned_checkout_service.py`, `apps/api/app/domain/abandoned/rules.py` | W1.1 | a hidden payment always stops it; no contact without the new permission; counted apart from failed payments | TEST | C; OD-17 |
| **W1.7** Guard for other agents: an honest no | three answers: no with a reason, not known, allowed only where the records are complete; the same by MCP | AR-13, OP-03 | `apps/api/app/domain/guard/verdict.py`, `apps/api/app/services/collect_guard_service.py`, `apps/api/app/api/guard_mcp.py` | W0.1 | every old miss stays on record; an unknown order never gets "safe"; new pairs are declared before they are played | TEST; SIMULATION only with its own yes | C; OD-16 |
| **W1.8** Limits with versions and history | limits of a shop with version, person, reason and history; what a decision used is stored | F-21, F-42 | `apps/api/app/services/recovery_stop_service.py`, `apps/api/app/services/recovery_limits.py` | W1.5 | no edit passes an invariant; an old decision still shows its old limits | TEST; page in W6.6 | A |
| **W1.9** One queue for everything that waits for a person | approvals, messages, possible stops, promises, late payments, disputes, differences and dead events in one list with reason, age and deadline; pages; priority | F-08, F-23, AR-06, EFF-05, RR-04, RR-09 | `apps/api/app/services/exception_queue_service.py`, `apps/api/app/services/recovery_case_queue_service.py` | W1.1, W1.5 | each kind appears once and leaves when it is done; more than 100 work; an item never waits without being shown | TEST; page in W6.2 | A |
| **W1.10** Open backend defects | each open defect reproduced, corrected or written down as a limit | F-34, F-05, AR-15, AR-21 | `apps/api/app/services/payment_locks.py`, `apps/api/tests/test_wider_random_stories_integration.py` | W0.1 | a test that failed before, or a reason why it stays | TEST | A |

**Files:** session A; W1.6 and W1.7 session C. **Tables:** M-1, M-3, M-4. **Milestones,** those that free others first: (a) W1.1, W1.5; (b) W1.9, which opens the desk for D and F; (c) W1.3, W1.2; (d) W1.4, W1.8; W1.10 fills every wait. **Joins at:** the end of (b) and (c), each with the whole-way test and random stories. **Read by somebody else:** W1.1, W1.2, W1.5. **Outside yes:** rules about money only. **Handoff to:** D (queue), F (all addresses), L (commit for W5.3).

### Phase 2: Messages and the customer

| Package | What is delivered | Requirements | Uses what exists | Needs | Accepted when | Final proof | Session; own yes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **W2.1** Life of a message: states from the sender | queued, accepted, delivered, bounced, failed, unknown; signed entry for the mail service; a hard bounce blocks the address | F-16, R06, R08, AR-22 | `apps/api/app/services/recovery_message_executor.py`, `apps/api/app/integrations/resend/recovery_email.py` | W0.3 | each state comes from a signed event; repeats and wrong order change nothing; unknown is never sent again | TEST with a stand-in; one real mail in W2.2 | D |
| **W2.2** Real e-mail, and the right words in every text | shop name, order number, amount, end, "already paid?" and stop in every text, also in the text of the link; one controlled real e-mail to one inbox | AR-20, R06, F-16 | `apps/api/app/services/shop_order_numbers.py`, `apps/api/app/domain/recovery/shop_letters.py`, `apps/sample-shop/shop.py` | W2.1 | no text holds an internal or Razorpay ID; the one mail is accepted, delivered and recorded | TEST, then one real mail (kind: real e-mail, no customer) | D; OD-11 |
| **W2.3** SMS | one interface for SMS with two ways behind it: Razorpay's own notice of a link, and the shop's registered sender by signed request; a stand-in with the same states | R07, AR-22 | `apps/api/app/integrations/razorpay/payment_links.py`, `apps/api/app/domain/recovery/shop_messages.py` | W2.1 | the interface passes every state with the stand-in; one look in Test Mode says whether Razorpay sends, and that is written down either way | TEST; observation in W5.3 | D; OD-12 |
| **W2.4** One record of everything said about a purchase | one list for each purchase: direction, channel, masked receiver, text version, number of the sender, state, time, end of the link, which decision | R13, AR-23, F-40 | `apps/api/app/services/customer_message_service.py`, `apps/api/app/services/recovery_audit_store.py` | W2.1 | each message of both directions stands there once; the masked address is the only one shown; shop and customer see the same facts | TEST; page in W6.3 | D |
| **W2.5** What a customer prefers | language, channel, hours, day and way to pay, each with its source and end; used by texts, hours and options | AR-24, RR-06 | `apps/api/app/domain/customer_messages/named_words.py`, `apps/api/app/services/contact_permission_service.py` | W2.4, W2.6 | a wish can only narrow what the rules allow; it is shown, can be changed and ends; no wish is guessed | TEST | D |
| **W2.6** The customer can answer | on the page of the order: "I already paid", "money was taken", "another day", "stop", a question; and a true answer to the customer about what happens now | AR-25, AR-14, RR-14, AR-01 | `apps/api/app/api/routes/pay_addresses.py`, `apps/api/app/api/routes/customer_messages.py`, `apps/web/src/components/pay-page.tsx` | W2.1, W0.3 | stop works at once, without an AI, also for the person's other purchases in this shop; no answer creates a right or a fact; each answer appears in the queue | TEST; page in W6.7; seen in W5.3 | D |
| **W2.7** STOP without gaps | the missing tests of the proposal (P-5), for what the product does today: E1 to E7 and E10; E8, E9 and the pause itself are W2.12 | AR-14, EFF-07, F-15 | `apps/api/app/services/possible_stop_hold.py`, `apps/api/app/services/noticed_stop_service.py`, `docs/product/STOP-PROTECTION-PROPOSAL.md` | W0.1 | E1 to E7 and E10 pass, each by the real way; E1 keeps proving that shadow only observes | TEST | D |
| **W2.8** Desk for messages: one question, one answer | contract for one screen: what the customer said, what we know about the money, the two or three possible answers and what each does; claims about payment, disputes and escalation | F-15, F-13, F-23, RR-14 | `apps/api/app/services/message_decision_service.py`, `apps/api/app/services/message_question.py`, `apps/api/app/services/blind_messages.py` | W1.9, W0.2 | both stored facts stay apart; the model's reading stays hidden until the first decision; no answer needs two places | TEST; page in W6.2 | D |
| **W2.9** Promise to pay, whole way | a promise made by a tap on a day (sure) or by text (a person confirms); quiet until then; new look at the order on the day; broken and kept promises counted | AR-14, OP-05, RR-06 | `apps/api/app/services/payment_promise_service.py`, `apps/api/app/domain/promises/dates.py` | W2.6, W2.8 | no contact before the day; the order is looked at first; a stop wins; a day from text acts only after a person | TEST; dates in text on independent messages (W3.2) | D; OD-9 |
| **W2.10** Approved texts in three languages | a list of fixed texts with version, language, purpose and allowed blanks; a check that each blank comes from stored facts | F-16, AR-20, RR-06 | `apps/api/app/domain/recovery/shop_messages.py`, `apps/api/app/domain/recovery/hints.py` | W0.1 | every text that leaves has a version; no text outside the list can leave; Hindi and Hinglish read by a person who speaks them | TEST; a person reads the texts | D; OD-11 |
| **W2.11** A message during the 24 hours that asks for nothing | only the text of the rule and its risks: permission, hours, number, words, what happens if the payment succeeds | OP-02, RR-10, AR-07 | `docs/product/research/INDEPENDENT-PRODUCT-REVIEW-2026-12-25.md` | W2.10 | the owner can say yes or no to one page | decision of the owner | D; OD-18 |
| **W2.12** Precautionary pause, apart from shadow | only if approved: P-1 to P-4 of the proposal on the base of `assist`: readings that protect come first, the page tells the reviewer nothing, the same words twice, an alarm; table M-9 | AR-26, AR-14, EFF-07 | `docs/product/STOP-PROTECTION-PROPOSAL.md`, `apps/api/app/services/customer_message_ai_service.py`, `apps/api/app/services/blind_messages.py` | W2.7, W0.3 | E8 and E9 of the proposal, and E1 to E10 together; the setting `shadow` still changes no contact | TEST; real use only after W3.2 and W3.3 | D; OD-8 |

**Files:** session D. **Tables:** M-2a and M-2b, by A from D's contracts; M-9 only after OD-8. **Milestones:** (a) texts and STOP tests: W2.10, W2.7; (b) life of a message: W2.1, W2.4, W2.2; (c) answers: W2.6, W2.8, W2.5, W2.9; (d) SMS, and the two open proposals W2.11 and W2.12. **Joins at:** the end of (b) and (c): one purchase with its whole talk. **Read by somebody else:** W2.6, W2.7, W2.12. **Outside yes:** every real message, and the pause. **Handoff to:** F, B (W3.3), C ("delivered").

### Phase 3: AI that reads, investigates and explains

| Package | What is delivered | Requirements | Uses what exists | Needs | Accepted when | Final proof | Session; own yes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **W3.1** One gate, one setup and one watch for all AI | the old planner behind the same gate; one place for model, version, limits and time of each part; a second provider as fallback; counts of cost, time, refusals and care added | AR-17, F-36, P17B-07..11, P17B-13, P17B-15, P17B-18..24, P17-09 | `apps/api/app/services/customer_message_ai_modes.py`, `apps/api/app/services/ai_part_runtime.py`, `apps/api/app/workers/payment_lab_recovery_worker.py` | W0.2 | no path can ask a model without its gate; a version names everything that changes an answer; with all AI off every test passes | TEST with invented providers | B; OD-10 |
| **W3.2** Independent test of the reader, rules first | in this order: T-197 corrected with a new run of the saved comparison, before anybody of the project has read the new messages; messages written and labelled by people outside, then sealed; the rules scored and the result stored; only then once a model. The run with the model also waits for the gate of W3.1; the count of missed stops by the rules does not | EFF-07, F-13, F-15, F-36, AR-14, RR-06 | `apps/api/benchmarks/missed-stops`, `apps/api/studies/ai_headroom/reading_experiment`, `apps/api/app/evaluation/messages` | W0.2 | criteria written before; at least 30 clear stops (`DEC-312`), goal 60 and 60; one missed stop that lets contact go on fails | real messages of people, then REAL MODEL | B; OD-9, OD-10 |
| **W3.3** Reader in real use: shadow, then assist | first real readings without effect, and the report; then `assist`, if its gates pass. `assist` also waits for W2.12: without P-2 it would spoil the independent answers. A no to OD-8 leaves the shadow free to go on | AR-17, AR-14, F-13 | `shadow_report_service.py` of pull request 87, `apps/api/app/services/customer_message_ai_service.py` | W3.2, W2.7, W2.8, W6.2 | the shadow changed nothing; each refusal of a gate is kept; each step has its own yes | REAL MODEL, in Test Mode only | B; OD-10 |
| **W3.4** Investigation: code gathers, AI explains, code checks | code gathers all records and marks gaps and contradictions; a model writes a short brief with a source for each sentence; code refuses what the source does not say; at most one more look-up from a short list | F-11, F-12, F-14, EFF-02, RR-01, DEMO-02, P17-01..16, P18-01..04 | `apps/api/app/domain/purchase_investigation`, `apps/api/app/services/focused_investigation.py`, `apps/api/app/services/purchase_investigation_tools.py` | W3.1 | prototype with saved answers: every sentence has a right source and a wrong one is refused; no case of the two pilots is used for a score, because their answers were read; then one declared test on new cases, its criterion written before: right decisions and minutes, with and without the brief | REAL MODEL, once, declared before | B; OD-10 |
| **W3.5** Diagnosis that changes a step | the plan reads the diagnosis, first for the sentence and the way to pay; cases of another author; a model only for cases that the table leaves open | AR-02, F-07, F-10, EFF-01, DEMO-09, RR-02 | `apps/api/app/services/payment_diagnosis_service.py`, `apps/api/app/integrations/razorpay/error_catalog.py`, `apps/api/app/domain/payments/sequence.py` | W5.1, W4.2 | a step changes only inside the allowed list; each cause has its source; "cannot be known" stays an answer | TEST, independent cases; real reasons from W5.1 | B; OD-9 |
| **W3.6** Explanations and confidence a shop can read | for each decision: what we knew, what we did not, what else was possible and why not; no percentage without a calibration; the better causes of W3.5 come in when they exist | F-17, P18-05..06, P18-07..09, P18-11, P22-05 | `apps/api/app/services/recovery_decision_service.py`, `apps/api/app/services/payment_ai.py` | W3.1 | each sentence has its record; the same words on page, receipt and API | TEST; page in W6.3 | B |
| **W3.7** Attacks on the AI parts | one table of attacks and failures for every AI part: instructions in a message, foreign records, broken answers, silent provider; starts with the parts that exist, and is run again on the gate of W3.1 | P21-01..03, P21-05..06, F-36 | `apps/api/app/domain/customer_messages/redaction.py`, `apps/api/app/integrations/structured_output.py` | W0.1 | no case changes money, contact permission or another shop; one failure never stops recovery | TEST, read by V | B |

**Files:** session B. **Tables:** M-5, by A, only if W3.1 or W3.4 needs one. **Milestones:** (a) W3.1, W3.7; (b) prototype of W3.4 with saved answers, no model; (c) W3.5, W3.6; (d) what waits for people and budget. **Joins at:** the end of (a): AI off, everything passes. **Outside yes:** every request to a model. **Not repeated:** both pilots of the investigator (`DEC-310`, `DEC-311`).

### Phase 4: Strategy, outages, effect

| Package | What is delivered | Requirements | Uses what exists | Needs | Accepted when | Final proof | Session; own yes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **W4.1** Every saved result in one file | one file with each result, its kind, source and date, also the failures; an address that reads it | F-37, DEMO-08, P23-04..05, RR-12, RR-15, RR-18, AR-05 | `docs/product/ENGINEERING-EVIDENCE.md`, `apps/api/app/simulation/results` | W0.1 | a script rebuilds the file from the saved ones and finds no difference; no kind is added to another | TEST; page in W6.5 | C |
| **W4.2** Outages: seen, explained, used | Razorpay's notice as first source and our count as second; which way is broken, since when, what it holds back; a small shop too | F-09, F-10, AR-09, RR-07, R11 | `apps/api/app/services/outage_review_service.py`, `apps/api/app/services/provider_downtime_service.py`, `apps/api/app/services/outage_hold_report.py` | W0.1 | a notice for one way never closes another way by mistake in the report; source and age are shown; drills are marked | TEST; one real signed notice in W5.3 | C; OD-23, OD-13 |
| **W4.3** More steps that can really be carried out | the fitting way first in Checkout; only ways that the shop has switched on; the other route; a time that the customer named comes in with W2.5 | F-18, AR-03, AR-31, F-25 | `apps/api/app/domain/recovery/hints.py`, `apps/api/app/services/original_order_service.py`, `apps/web/src/lib/razorpay-checkout.ts` | W1.3 | each step is carried out once, for the same order and amount; a way that the shop does not have is never offered; switch off means today's behaviour | TEST; what Checkout shows is seen in W5.3 | A; OD-13, OD-16 |
| **W4.4** The fixed table that chooses the step | the table of the specification, beside today's choice without effect; then in force if approved | AR-32, AR-03, RR-03, DEMO-10 | `apps/api/studies/incremental_value/PACKAGE-5-DECISION-TABLE.md`, `apps/api/app/services/recovery_options.py` | W4.3, W3.5 | the shadow differs only where the table says so; each choice names its row; a person can overrule | TEST, then SIMULATION (W4.7) | C; OD-16 |
| **W4.5** Strategist on top of the table | a model turns what the customer said into facts (day, way, obstacle); the table chooses; a model proposes a step only where the table has no row | AR-03, EFF-03, RR-03, DEMO-10, F-18 | `apps/api/app/domain/strategy`, `apps/api/app/services/recovery_strategy_service.py` | W4.4, W3.3 | EFF-03 and EFF-07 unchanged; 100% of the steps on the allowed list; not better means it stays off | REAL MODEL, declared; SIMULATION first | B; OD-10, OD-16 |
| **W4.6** Expected value, control group, learning | the rule for purchases that become one; "delivered" as an input; the group ready and still not in force; expected value shown as an estimate with its range | AR-04, AR-11, F-19, OP-04, RR-03, RR-08, P18-10, P18-12, EFF-04 | `apps/api/app/domain/experiments`, `apps/api/app/services/shadow_learning.py`, `apps/api/app/services/commercial_measurement_service.py` | W2.1, W4.4 | a known truth is found again; too little data says so; nothing acts before the owner switches it on | SIMULATION now; real customers later | C; OD-21 |
| **W4.7** The measurements that decide | 2.6 as locked; later a repaired world (package 6) and the comparison with AI, each declared first on purchases nobody has seen | F-30, F-31, EFF-03, EFF-08, AR-05, P23-01..03, RR-12 | `apps/api/app/simulation`, `docs/product/MEASUREMENT-PLAN.md` | W4.4 | as declared, whatever comes out; the old results stay | SIMULATION | C; OD-15, OD-16 |
| **W4.8** Brief for the shop, and drafting | where money was lost, in three sentences from counts made by code; and a model that picks one of the approved texts and its language | AR-18, DEMO-11, F-16 | `apps/api/app/services/payment_intelligence.py`, `apps/api/app/domain/recovery/shop_messages.py` | W3.5, W2.10, W4.2 | every planted fault is named, a clean shop gets no warning, every number equals a count; a draft never leaves by itself | TEST, then REAL MODEL once | B; OD-24, OD-10 |
| **W4.9** What recovery costs: annoyance and work | for each approach: messages for each purchase, after a payment, after a stop; tasks and minutes for people; beside the money. Minutes of people come in when W1.9 stores when an item was opened and closed | AR-33, AR-06, RR-04, RR-09, EFF-05, F-33 | `apps/api/studies/exception_approvals`, `apps/api/app/services/recovery_dashboard_service.py` | W4.1 | the same counting for the product and its rivals; minutes are measured or called not measured | SIMULATION from saved runs; real times later | C |
| **W4.10** Warning before authorised money goes back (optional) | a warning to the shop before the window of an authorised payment ends | OP-06 | `apps/api/app/domain/payments/state_machine.py`, `docs/product/SAME-ORDER-PROOF.md` | W5.2 | the warning comes before the end; nothing is captured by us | TEST; observation in W5.2 | A; OD-13 |

**Files:** session C; W4.3 and W4.10 session A; W4.5 and W4.8 session B. **Tables:** M-6, by A. **Milestones:** (a) W4.1, W4.2, W4.9; (b) W4.3, W4.4 in shadow; (c) W4.6; (d) W4.5, W4.8; (e) W4.7 only with the owner's word. **Joins at:** the end of (b). **Outside yes:** every new simulation that decides something, and everything that changes a step in force. **Stays:** the lost comparisons, unchanged.

### Phase 5: Razorpay and independent acceptance

| Package | What is delivered | Requirements | Uses what exists | Needs | Accepted when | Final proof | Session; own yes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **W5.1** Finish the campaign on the frozen version | a result for every scenario, also a bad one; redacted files; the handoff | F-25, F-38, DEMO-01, DEMO-03..06, G1-07, G1-09, RR-17 | `docs/product/TEST-MODE-RUN.md`, `apps/api/studies/test_mode_run` | - | every scenario of the runbook has a result or a reason; the files pass the redaction check | TEST MODE at `7d96f44` | L |
| **W5.2** Rest of the same-order proof | the delayed look; the order behind a link; the end of an authorised payment, if it can be seen | AR-01, EFF-06, RR-11 | `docs/product/SAME-ORDER-PROOF.md`, `apps/api/spikes` | W5.1 | times and states are written down, or "not possible" with the reason | TEST MODE | L; OD-13 |
| **W5.3** The current version at Razorpay | upgrade of a copy of the campaign's database; all scenarios again; notice from the simulator; prepared disputes; what Checkout and links show; saved as replay | F-06, F-25, F-38, AR-01, AR-09, AR-10, AR-12, AR-15, EFF-06, EFF-09, P20-01..10, RR-17, R05, R06, R07 | `apps/api/studies/test_mode_run`, `docs/product/TEST-MODE-RUN.md` | W5.1, W1.1, W1.2, W1.3, W1.10 | the list "what must be seen again" in `execution/RAZORPAY.md` is complete; old and new results stand apart | TEST MODE on a named commit of `main` | L; OD-13 |
| **W5.4** Twenty purchases | 20 purchases, most on the original order | AR-01, DEMO-05, EFF-09 | `apps/sample-shop/shop.py` | W5.3 | no second capture; each counted once; labelled "no proof of income" | TEST MODE | L; OD-13 |
| **W5.5** Written answers of Razorpay | the questions sent, and the answers stored word for word | AR-07, EFF-06, RR-05, F-06 | `docs/product/SAME-ORDER-PROOF.md`, `apps/api/studies/incremental_value/HOLD-24-HOURS.md` | - | an answer, or "no answer" with the date | decision about the 24 hours only after an answer | O; OD-14 |
| **W5.6** Independent acceptance of money and safety | somebody who wrote none of it reads phases 1 and 2 and writes new stories with disputes, messages, stops and killed workers | F-34, AR-15, EFF-10, F-06 | `apps/api/tests/test_wider_random_stories_integration.py`, `apps/api/app/services/money_difference_monitor.py` | W1.1, W1.2, W1.3, W2.6 | no story breaks an invariant; each finding is kept as a test; late success by replay, labelled | TEST, replay of a documented event | V |

**Files:** the owner's computer, `studies/test_mode_run/` and `RAZORPAY.md`; W5.6 a fresh reader. **Milestones:** W5.1, W5.2; then W5.3, W5.4. **Joins at:** the handoff of W5.1, checked by A. **Outside yes:** each run. **Rule:** the clone at `7d96f44` is not updated; a defect is corrected on `main` and seen in W5.3.

### Phase 6: The professional frontend

| Package | What is delivered | Requirements | Uses what exists | Needs | Accepted when | Final proof | Session; own yes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **W6.1** Right words about money | a payment on the original order is called that, on every page | F-43, R14 | `apps/web/src/components/outcome-ledger.tsx`, `apps/web/src/components/purchase-safety.tsx` | W0.1 | one browser test for each way a purchase is paid | browser | F; OD-4 |
| **W6.2** Desk for people | one page for everything that waits; each item with facts, answers and effect; the link in a notice opens its item | F-23, AR-14, AR-16, R10, F-22 | `apps/web/src/components/human-review-queue.tsx`, `apps/web/src/components/operator-decision-form.tsx`, `apps/api/app/services/approval_notice_service.py` | W1.9, W2.8 | each answer is tested, also refused, outdated and repeated; nothing from a model is shown before the decision | browser, pictures read by a person | F; OD-4, OD-11 |
| **W6.3** Purchase page: the whole story | one timeline: tries, truth, cause, options and why not, action, messages, answers, outcome, receipt; the two ideas of `backup/local-latest` rebuilt on today's API | F-17, F-40, F-28, AR-02, DEMO-02, P22-01..06, R03, R09, R13, BASE-08, BASE-13, RR-16 | `apps/web/src/app/cases/[caseId]/page.tsx`, `apps/web/src/components/case-evidence-tabs.tsx` | W1.1, W2.4, W3.6 | every stored state can be read; times come from the backend; the kind of evidence is shown | browser, pictures read by a person | F; OD-26 |
| **W6.4** Overview and money | money at risk, recovered, returned, disputed; what waits; the split without overlap; a place for the estimate of W4.6 that says "not enough data" until there is one | F-08, F-33, F-39, F-43, AR-11, RR-16, R14, DEMO-07 | `apps/web/src/components/command-center.tsx`, `apps/web/src/components/outcome-ledger.tsx` | W1.1, W1.2, W1.9 | the parts add up exactly; each number names its kind; empty and error states are honest | browser | F; OD-3 |
| **W6.5** Insights and evidence | outages with source and history; the brief; every saved result by kind, with failures; what each AI part did, cost and got wrong | F-10, F-32, F-36, F-37, F-41, AR-09, AR-18, DEMO-08, P23-04..05, R11, R15, R16 | `apps/web/src/components/rail-intelligence-panel.tsx`, `apps/web/src/components/evaluation-dashboard.tsx` | W4.1, W4.2 | the page equals the file of W4.1; a failed test is as visible as a passed one | browser | F; OD-3 |
| **W6.6** Controls and health | real limits with history; AI modes and budgets; queues, workers, connections; replay of a dead event | F-21, F-42, F-47, AR-17, R04, R17, P16-10 | `apps/web/src/components/safety-controls-panel.tsx`, `apps/web/src/components/emergency-stops.tsx` | W1.4, W1.8, W3.1 | no rule is typed by hand; each change names its person; a closed gate says why | browser | F; OD-3 |
| **W6.7** The customer's page | status in plain words, pay, "I already paid", another day, stop, a question; three languages | AR-25, AR-01, AR-20 | `apps/web/src/components/pay-page.tsx`, `apps/web/src/app/r/[page]/page.tsx` | W2.6, W2.10 | works on a small phone, slow network, keyboard and screen reader; the browser is never proof of a payment | browser; W5.3 | F |
| **W6.8** Receipts that anybody can check | the public check and a demonstration of a changed receipt | F-28, F-44, P21-07..08, P22-10, DEMO-12, RR-15 | `apps/api/app/services/recovery_receipt_service.py`, `apps/web/src/lib/presentation.ts` | W1.3 | one changed letter is found; nothing personal is public | browser | F |
| **W6.9** Demonstration: two futures, guided run, replay | the six parts of section 7.5 of the specification; replay of a saved run from the start page; countdown, follow live, chosen way opens first | F-32, F-38, F-45, R01, R02, R09, R12, P22-02, DEMO-01, DEMO-07, G1-09, RR-15 | `apps/web/src/components/live-recovery-command.tsx`, `apps/api/app/api/routes/two_futures.py`, `apps/api/studies/hero_scenarios` | W5.3, W4.1 | a run and a replay pass in the browser; a replay creates no action and no money; each part shows its kind | browser | F; OD-3 |
| **W6.10** Every size, every state, for everybody | 1024, 1440, 1920 pixels and a phone; keyboard, contrast, screen reader; loading, empty, error, outdated | P22-07..09, R18, DEMO-07, BASE-08, RR-16, F-48 | `apps/web/browser-tests`, `apps/web/src/app/globals.css` | W6.2, W6.3, W6.4, W6.5, W6.6, W6.7, W6.8 | an automatic check and a person's look at each page and state | browser, pictures read by a person | F |

**Files:** session F, all of `apps/web/`. **No tables.** Missing data is asked from A, C or D as a contract, never invented in the page. **Milestones:** (a) W6.1, W6.2; (b) W6.8, W6.6, W6.3, W6.7; (c) W6.4, W6.5, W6.9; (d) W6.10. **Joins at:** each page with real answers of the API in a browser test. **Outside yes:** the owner looks at each page. **Eight pages:** see OD-3; the five of Stage 4 are among them.

### Phase 7: Shops, host, operation

| Package | What is delivered | Requirements | Uses what exists | Needs | Accepted when | Final proof | Session; own yes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **W7.1** Clean data and traces | contact fields leave raw events after the period; one number that follows an event through all workers; a filter for secrets and contact data in logs | F-47, P21-04, P21-11 | `apps/api/app/services/webhook_ingestion.py`, `apps/api/app/services/customer_message_limits.py` | W0.3, W1.5 | a search finds no contact in logs or old events; the second calculation still works | TEST | I; OD-7 |
| **W7.2** A safe public entry | limits for each caller, security headers, backup and restore, scan of packages and images, search for secrets in CI | F-46, F-47, BASE-09 | `compose.yaml`, `compose.app.yaml`, `.github/workflows/ci.yml` | W1.5 | a flood is refused and no signed event is lost; a restore was done once; a planted secret fails CI | TEST, CI | I; OD-20 |
| **W7.3** Connect a shop, with a check | a guided check for one shop: keys, webhooks, signature, orders, permission, ways to pay; each fault with its remedy | AR-12, OP-07, AR-30, RR-13, RR-17, EFF-09, REG-01..12 | `apps/api/app/services/shop_identity_service.py`, `apps/api/studies/test_mode_run/preflight.py` (read only, and only after W5.1), `apps/sample-shop/ONBOARDING-CHECK.md` | W1.3, W1.5 | every planted fault is found, a right shop gets no warning | TEST; a stranger in W7.6 | A |
| **W7.4** Several shops | table of shops, encrypted keys, routing of events by shop, limits and operators for each | AR-30, F-46, RR-17 | `apps/api/app/services/shop_identity_service.py`, `apps/api/app/core/config.py` | W7.3, W1.8 | two shops with the same numbers never meet; a key can be changed without a stop; the old single shop still works | TEST, read by V | A; OD-19 |
| **W7.5** The product on a host | a protected demonstration with HTTPS, backups and alarms; or the read-only demonstration with saved runs | F-49, F-46 | `compose.app.yaml`, `apps/api/app/workers/all_workers.py`, `apps/api/Dockerfile` | W7.1, W7.2, W6.9 | a restart loses nothing; no key and no customer in it; it can be switched off at once | TEST MODE on the host | I; OD-20 |
| **W7.6** A stranger and a clean computer | one command that checks the computer; somebody outside follows the README, on Windows and Linux | F-48, AR-19, EFF-09, P23-07..08, BASE-09, F-38 | `README.md`, `compose.demo.yaml`, `apps/sample-shop/ONBOARDING-CHECK.md` | W6.9, W7.3 | they finish without our help, or each place where they stopped is corrected | a person outside | I; OD-22 |
| **W7.7** Alarms and recovery of workers | an alarm when something waits too long, a worker is silent or the money check differs; what to do in each case | F-47, R17, P16-16, P21-10 | `apps/api/app/services/operational_queue_service.py`, `apps/api/app/services/worker_supervision_service.py`, `ops/local-processes.json` | W1.9, W2.1 | each alarm was caused once on purpose; silence is an alarm too | TEST | I; OD-11 |

**Files:** session I; W7.3 and W7.4 session A. **Tables:** M-7, M-8, by A. **Milestones:** (a) W7.2, W7.1; (b) W7.7, W7.3; (c) W7.6, W7.5; (d) W7.4. **Joins at:** a restore and a flood test on `main`. **Outside yes:** host, costs, period of keeping, several shops.

### Phase 8: Final acceptance, demonstration, release

| Package | What is delivered | Requirements | Uses what exists | Needs | Accepted when | Final proof | Session; own yes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **W8.1** Everything together on one commit | all journeys through real processes on one commit, AI on and off; upgrade of an old database; the matrix read row by row. A package that waits for somebody outside, or for a yes, may be "settled" instead of accepted: its reason and the owner's word stand in the tracker (OD-27) | R20, AR-15, EFF-09, RR-08, P23-06, P14-01..07, P15-01..12, P16-01..09, P16-11..17, P19-01..03, P19-05..08, P19-10, F-01..05, F-20, F-24, F-26, F-29 | `apps/api/tests/test_whole_way_integration.py`, `apps/api/tests/test_whole_intelligent_way_integration.py` | W1.4, W1.6, W1.7, W1.8, W2.2, W2.3, W2.7, W2.9, W2.5, W2.11, W2.12, W3.3, W3.4, W3.7, W4.5, W4.6, W4.8, W4.9, W5.2, W5.3, W5.4, W5.6, W6.1, W6.9, W6.10, W7.1, W7.2, W7.3, W7.4, W7.7 | each row of the matrix has its evidence or its open reason; the full CI passes; no switch is wrong by default | TEST and TEST MODE, apart | A |
| **W8.2** Documents for outsiders | README, one page of architecture, threat model, limits, licence, contact for security | F-50, P23-09..10, BASE-09, R19 | `README.md`, `docs/architecture.md`, `docs/INVARIANTS.md` | W8.1 | a reader finds no sentence that the code contradicts; each number names its kind | read by V | A |
| **W8.3** Video, pitch and portfolio | five minutes of video, answers to likely questions, one page for each skill, the three hardest problems | P23-11, F-50, R19, RR-17 | `docs/product/research/RECLAIMRAIL-FLAGSHIP-SPECIFICATION-2026-12-27.md` | W6.9, W8.2 | each claim has its link; the failures are told | watched by the owner | O |
| **W8.4** Release gate | the checklist on one commit, by somebody who wrote little of it | P23-12, R20, EFF-07, EFF-08 | `docs/product/execution/RELEASE-CHECKLIST.md` | W8.1, W8.2, W7.5, W7.6, W4.7, W5.5 | every line is done, or stands open with its reason and the owner's word | all kinds, apart | V; OD-27 |
| **W8.5** Submission | the question whether submissions are open, asked at once; the form and the files when it is time | F-50, RR-17 | `docs/product/DECISIONS.md` | - | an answer with its date; sent, or the reason why not | owner | O; OD-14 |

**Files:** nothing new; corrections go to the owner of the file. **Milestones:** W8.1, W8.2, then W8.3, W8.4, W8.5. **Rule:** no new function after W8.1 has begun. **Submission is separate:** W8.5 asks at once, and no date lowers an acceptance.

### Where the older orders went

| Older order | Now |
| --- | --- |
| Stages 0 to 6 | stay as acceptance stages: Stage 0 done; 1 in phases 1 and 8; 2 in W4.7, W4.1 and W6.5; 3 in phases 1 to 4; 4 in phase 6; 5 in phases 5 and 7; 6 in phase 8 |
| M0 | W8.5, W4.1 |
| M1; M2; M3 | W5.2, W5.5; W4.7; W1.3, W4.3, W5.3, W5.4 |
| M4; M5; M6 | W3.5; W4.4 to W4.6; W2.6 to W2.9, W3.2, W3.3 |
| M7; M8; M9 | W1.9, W4.9, W6.2; W1.6; W4.6 |
| M10; M11; M12 | W1.1, W1.3, W7.3; W4.2; W1.7 |
| M13; M14 | phase 6; W5.3, W5.4, phases 7 and 8 |
| Passes 1, 2, 3, 4 (`DEC-199`) | phases 1, 2 and 5; phases 3 and 4; W1.7, W3.3; phases 6 to 8 |
| Packages 1 to 7 (`DEC-304`) | 1 and 3 built; 2 in W4.3; 4 waits (OD-23); 5 is W4.4; 6 is W4.7; 7 is W4.5 and W4.6 |
| Phases 1 to 23 | 1 to 5, 14 to 16: kept by W8.1 (P16-10 in W1.4); 6, 7: W5.3; 8 to 10, 13, 22: phase 6; 11, 21: W1.5, W3.7, W7.1, W7.2, W6.8; 12: W6.9; 17, 18: W3.1, W3.4 to W3.6, W4.6; 19: W1.5; 20: W5.3; 23: W4.1, W4.7, phase 8 |
| Final backend acceptance, steps 1 to 11 | 1, 2, 3 done; 4, 7 in W3.2; 5 not run (`DEC-275`); 6 done and failed, now W3.4; 8 in W4.7; 9, 10 in W5.1 to W5.4; 11 in W7.6 |

### How the plan may change

After the merge every session follows this plan. It changes only through one of four: a blocker that was shown, new verified evidence, a decision of the owner, or an original requirement that was missing. The change is a row in `DECISIONS.md` and an edit here, in one pull request. A session never writes another roadmap and never asks again for what is already allowed.

**Always its own yes:** rules about money, every request to a model, every real message, every call to Razorpay, a host or a cost, a run on protected purchases, and every switch that acts for real customers.

## Remaining priorities

Approved by the owner on 24 December 2026 (`DEC-125`). This is the order of the open work. It changes the order only: the 17
features, every requirement ID, the historical Phases 1-23 and Stages 0-6 stay as they are. Status: `PROGRESS.md`.

| Order | Priority | Features | Requirements | Stage | Accepted when |
| --- | --- | --- | --- | --- | --- |
| 1 | Merchant purchase and order registration | 1, 2, 7, 9 | F-05, F-06, F-22; REG-01 to REG-12 | 3 | a shop reports a second order, the existing worker finds its payment at Razorpay, and recovery stops; a report alone never counts as payment |
| 2 | Advanced payment investigator for the whole purchase | 4, 5 | F-11 to F-15, F-17; P17, P18-01 to P18-06 | 3 | it reads every known order and attempt, names what is missing, and an unsupported conclusion is refused (plan above) |
| 3 | Evidence-driven recovery decisions | 5, 8 | F-18, F-16; P18-07 to P18-09 | 3 | only allowed actions are proposed, each with its evidence and the options that were ruled out. Ranking by expected money (F-19) stays deferred; only its feasibility is checked (`DEC-182`) |
| 4 | Incident and outage intelligence | 6 | F-09, F-10 | 3 | an outage changes a decision, with its source shown; drills are labelled |
| 5 | AI in daily operation, and what it earns | 5, 11, 13 | F-08, F-16, F-23, F-31 | 3, 4 | staff work, messages and money with and without AI are measured on the same purchases |
| 6 | Independent AI evaluation and the benchmark after AI | 13 | F-31, F-36, P17B-07 to P17B-11, DEMO-09 to DEMO-11 | 3 | unseen messages written and labelled by other people; a second test set for recovery that nobody opened before |
| 7 | Feasibility of taking the new payment on the original order | 11 | F-25 (`DEC-085`) | 5 | a Test Mode answer: works or does not. Not a promised feature |
| 8 | Everything else that is still required | 3, 12, 14, 15, 16, 17 | open rows of Stages 2, 4, 5 and 6: 2.6 to 2.9, F-28, F-32, F-33, F-37 to F-50, P20 to P23 | 2, 4, 5, 6 | the exit rules of those stages |

**Backend first** (`DEC-133`): until the core backend and the AI work of Stage 3 are finished, backend intelligence, payment truth,
safety, API contracts, integration tests and commercial effect come first. Redesign, navigation, styling, small-screen polishing,
animations and dashboard improvements belong to Stage 4. Their requirements and evidence gates stay, and nothing that exists is removed.
Rules: `AGENTS.md`, "Backend first".

Priority 8 is not "least important": the frozen benchmark (2.6), the receipts, Test Mode, deployment and submission remain required.
2.6 keeps its own approval and its own branch.

## Execution plan M0 to M14

**Direction approved in principle on 25 December 2026 (`DEC-185`, `DEC-186`).** The milestones and what each needs. **Their order is now "Final order: four passes" below (`DEC-199`).** They sit inside the priorities above; requirements and acceptance: `ACCEPTANCE-MATRIX.md`, "Accepted direction".
Each milestone still starts only with the owner's approval. The days are a target, 25 December 2026 to 8 January 2027, and move when an approval, a key or a proof is late.

| Milestone | Work | Requirements | Needs first | Target day |
| --- | --- | --- | --- | --- |
| **M0** | Ask whether submissions are open; correct README and evaluation page | T-29 | owner | 1 |
| **M1** | Same-order proof in Test Mode, small. [`SAME-ORDER-PROOF.md`](SAME-ORDER-PROOF.md) | AR-01 | Test Mode keys | 1 to 2 |
| **M2** | Simulation that reacts to cause, method, hour; abandonment; refusals. Declared first. **Built, with a small smoke run (`DEC-193`); waits for review.** The run that can decide needs its own approval | AR-05, foundation of AR-02 | done: approval | 3 to 4 |
| **M3** | Same-order recovery, link as fallback, credited once. **Begins with the thin slice below** (`DEC-211`), with the result to the shop | AR-01, AR-07, first half of AR-10, AR-15, AR-20 | **M1 works**, rule for unclear failures approved | 4 to 6 |
| **M4** | Diagnosis: table first (**built, stored before each plan in the shadow; the plan does not use it**), model for repeated and vague cases | AR-02 | error fields from M1 | 5 to 6 |
| **M5** | Strategist and expected value inside the allowed list | AR-03, AR-04 | M2, M3, M4, AI budget | 7 to 8 |
| **M6** | Message reader live, promise-to-pay | AR-14 | AI budget, labelled messages | 11 |
| **M7** | A person only for exceptions | AR-06 | M2, M3, rule approved | 8 |
| **M8** | Abandoned checkout | AR-08 | M3, consent rule | 9 |
| **M9** | Control group and extra money | AR-11 | M2 | 9 |
| **M10** | Cancellation, results to the shop, sample shop | AR-10, AR-12 | contract | 10 |
| **M11** | Official downtime events | AR-09 | none | 10 |
| **M12** | "May I collect?" for other agents | AR-13 | M3 | 12 |
| **M13** | Four clear pages (Stage 4) | RR-15, RR-16 | M5, M9 | 13 |
| **M14** | Full Test Mode run, fresh purchases, hosting, video, submission (Stages 5 and 6) | AR-12, RR-17 | all above, approvals | 14 to 15 |

**If M1 fails:** no M3. The 24 hours and links stay, and the owner decides about the capture window (architecture A of the review).
**If time runs out** (replaced by `DEC-199`; first version kept): drop M12 first, then M6. Never evidence, safety tests or honest labels.
**Optional:** OP-06, OP-07, the second pilot (own approval). **Beside it:** Stage 2.6 from its locked branch, with its own approval.

**Where the older proposed steps went (`DEC-184`):** 1 to M2 and M7; 2 to optional; 3 to M1; 4 to M4 and M5; 5 to M3 and M7; 6 to M10; 7 to M6 and M14; 8 to M13; 9 to M14.

## Final order: four passes

**Adopted by the owner on 27 December 2026 (`DEC-198`, `DEC-199`).** This is the order of work now. It sorts M0 to M14 and adds no milestone; the table above keeps their work, requirements and conditions.
Details of design: [`research/RECLAIMRAIL-FLAGSHIP-SPECIFICATION-2026-12-27.md`](research/RECLAIMRAIL-FLAGSHIP-SPECIFICATION-2026-12-27.md), read together with the corrections `DEC-200` to `DEC-209`. Every feature with its place: `ACCEPTANCE-MATRIX.md`, "Final feature inventory".

| Pass | Milestones, in this order | Ends when |
| --- | --- | --- |
| **1. It works for one shop** | M0; M1 (delayed looks); M2 (review); **M3 thin slice**, then the rest of M3: Test Mode run, containers and start on Linux (AR-19), first hosted run | a failed purchase of the sample shop is finished on its original order, counted once and fulfilled |
| **2. Intelligence in the path** | M4 and M11 side by side; M7 with the notice (AR-16); M9 together with M5 (value table first, adjudicator last) | every decision shows diagnosis, allowed options, choice and who chose; extra money is measured or called "not enough data" |
| **3. AI live and open to others** | M6 with the four modes (AR-17); M12; the brief for exceptions | the reader works inside its limits, another agent can ask us, and all of it can be switched off |
| **4. Experience and proof** | M10 (cancellation, whole sample shop); M8 thin; leak brief (AR-18); M13; M14 | the definition of done in section 14 of the specification |

**Time:** three to five weeks by the specification's own estimate. It is an estimate, not a promise. The day targets above are kept as history.
**If time is short**, this goes behind the line, in this order: M8, AR-18, the adjudicator of M5, M12. The rest of passes 1 and 2, M6, four pages and M14 stay in front.
**Every milestone still needs its own start approval.** A finished one does not start the next.

### Three sessions side by side

#### Ownership from 1 January 2027

Set by the owner (`DEC-300`). It replaces the owners of files in the table of `DEC-217` below, which stays as history. Base of all three: `main` at `7d96f44`.

| | A: backend correction | B: AI intelligence | C: recovery effectiveness |
| --- | --- | --- | --- |
| Branch | `claude/t-184-unstorable-answer` | `claude/ai-intelligence-readiness` | `claude/recovery-effectiveness-readiness` |
| Goal | T-184 | T-182 rehearsed again; the frozen pilot checked with `second_live --show`; for T-159 a written proposal of the missing options with the tests it would need | saved reports rebuilt and checked; one page: what is proven, and what 2.6 can and cannot answer; the environment for 2.6 checked |
| Owns, in `apps/api/` | everything not named here: migrations, `db/models/`, `core/config.py`, `domain/recovery/`, `recovery_options.py`, reconciliation, workers, CI, lockfiles, **every governing document** | `domain/strategy/`, `domain/purchase_investigation/`, `evaluation/messages/`, `evaluation/investigations/`, the AI files of `integrations/`, `services/focused_investigation.py`, `services/recovery_strategy_service.py`, `studies/ai_headroom/` (`DEC-303`); their tests. **Lent to A until T-159 is merged** (`DEC-302`): `domain/strategy/`, `recovery_strategy_service.py`, `integrations/strategist_task.py` and their tests | `simulation/commercial/`, `domain/experiments/`, `studies/` without `test_mode_run/` and `ai_headroom/`; their tests |
| Must not touch | files of AI and simulation | frozen cases, labels, plans, `APPROVED_PLAN`; any provider | `app/simulation/` outside `commercial/`, saved results, the frozen branch |
| Ends with | draft pull request | draft pull request, "For session A" | draft pull request, "For session A" |

- **Order:** A first, then B and C, one at a time, each by the owner and after the newest `main` came in with a normal merge. The whole CI runs again after each.
- B and C change no document in `docs/`, no migration, setting or contract. What they need stands under "For session A".
- **`studies/test_mode_run/` is closed to everybody** until the Test Mode run is finished. That run lives only on the owner's computer, in its own clone at `7d96f44`, and no session gets its files, keys or evidence.
- No keys in the cloud. No Razorpay, model, e-mail or SMS. AI, reminders and recovery stay off.

#### Next package of session A: steps that can be carried out (T-159)

**Approved by the owner on 1 January 2027 with all four conditions (`DEC-302`), and built** in [76](https://github.com/dhanushgowdars/ReclaimRail/pull/76). Off by default. The second pilot had to run first; it has (`DEC-311`). Base: `main` at `2a422f1`. Rows: AR-03, AR-02, AR-17; F-12 to F-18. Tracker: T-159, T-24, T-185, T-186. Source: session B's `OPTIONS-PROPOSAL.md` ([71](https://github.com/dhanushgowdars/ReclaimRail/pull/71)), checked against the code. It is Task D, "Fixed hint for a cause", "More options for the strategist" and "Table for the strategist's mode", as **one branch, one migration, one pull request**.

**Goal.** A known cause brings one fixed sentence to the customer's pay page, and the shared list tells rules, learning and strategist the same truth about it. Useful without any AI. Off by default; off means today's behaviour, byte for byte.

| Part | Work | Removes | Main files (`apps/api/app/`) |
| --- | --- | --- | --- |
| **1. Rule of the hint** | pure function: fresh diagnosis with exactly one documented cause **and** Razorpay's own advice for that reason names the same step → `other_method` or `correct_details`, else none. Favoured, unclear, old, missing, or a risk check: none | T-185 | new `domain/recovery/hints.py` |
| **2. Shared list** | with the switch on and the original order as today's step, `fixed` is the step with its hint, because that is what is done. The same step without a hint stays on the list beside "no contact", so the hint can be compared | a; T-186 | `services/recovery_options.py`, `domain/strategy/options.py` |
| **3. Carrying it out** | the hint and its diagnosis are stored with the address. The page shows the sentence only with the answer `open`, and only while that diagnosis still holds | T-24 for this step | `original_order_service.py`, `original_order_address.py`, `domain/recovery/original_order.py`, `db/models/original_order.py`, `core/config.py`; one line in `pay-page.tsx` |
| **4. What the customer named** | two closed words as evidence, found by our rules: `named_method`, `named_time`. A reason about the customer's words counts only with evidence of that kind | d | new `domain/customer_messages/named_words.py`, `domain/strategy/strategist.py`, `integrations/strategist_task.py`, `services/shadow_learning.py` |
| **5. Mode of the strategist** | the two checks of the tables take its name. Every gate stays closed, so nobody is asked | f | `db/models/payment_promise.py`, `domain/customer_messages/ai_modes.py` |

**Sentences on the page:** "You can also pay in another way." and "Please check the details you enter." Never a reason of the bank.

**Stays closed on purpose:** blocks b and c (too few outcomes) are careful and right for a shop. Session C gets round them only inside a declared evaluation. Block e (`in_force`) opens only after EFF-03. Next window, after an outage and the other route (O3 to O5) change when or how a customer is asked; they are not in this package.

**No active rule changes:** policy, waits, hours, permission, approvals, amounts, limits of messages, truth and credit. No new message: section 36's `recovery.intent` stays as it is. No Razorpay, model or e-mail.

**Accepted when**

1. Switch off: same plans, pages, messages and stored choices as before. The saved results of learning rebuild unchanged.
2. Each documented reason gets the hint of both tables or none; the four of T-185 get none.
3. Hint on: same order, amount, end, approval, permission and number of messages. A payment, stop, dispute or new diagnosis between plan and page: closed, or no sentence.
4. The policy refuses today's step: the list is empty, also with a hint.
5. No free text, number or name can become evidence for the strategist.
6. The mode can be stored and taken back; every request is still refused without its gates.
7. Migration up, down and up again with rows; `alembic check`. The whole way with a simulated Razorpay and a hint: one credit, one receipt, one delivery. Full CI once, at the end.

**What it does not show:** that a hint earns money. Checkout offers other ways to pay already, so the effect may be small. It is **not measured**; that is work for C after this.

**Files while the package runs** (one writer for each file)

| Session | Has | Order |
| --- | --- | --- |
| **A** | everything in the table above. **Borrowed from B until the merge:** `domain/strategy/`, `services/recovery_strategy_service.py`, `integrations/strategist_task.py` and their tests, also `test_strategist_readiness.py` | starts after [71](https://github.com/dhanushgowdars/ReclaimRail/pull/71) is merged, because that file holds today's behaviour and A changes it |
| **B** | `evaluation/`, `domain/purchase_investigation/`, `services/focused_investigation.py`, **`studies/ai_headroom/` (owner's decision, `DEC-303`)**: the second pilot, T-182, messages | **A merges only after the pilot has run or was put off:** it imports six files that A changes. Its two hashes do not cover them |
| **C** | `simulation/commercial/`, `domain/experiments/`, `studies/`. It reads `domain/strategy/` and does not change it | [73](https://github.com/dhanushgowdars/ReclaimRail/pull/73) touches none of these files and can be merged at any time. After the package: customers who write, and the arm "options by rule" |
| nobody | `customer_messages/baseline.py` (its hash stands in the evaluation of messages), `studies/test_mode_run/`, the clone of the Test Mode run, `stage2/recovery-benchmark` | - |

**Point 69 in `PROGRESS.md` is answered** (`DEC-302`).

#### The seven packages for more sales than a strong reminder

From session C's plan, `apps/api/studies/incremental_value/PLAN.md` ([78](https://github.com/dhanushgowdars/ReclaimRail/pull/78)). None is removed; one follows the other, each in its own pull request. None promises more sales.

| # | Package | Rows | State |
| --- | --- | --- | --- |
| 1 | Advice after another failure | AR-02, AR-03 | **approved** (`DEC-304`), built, off (`DEC-307`) |
| 2 | The fitting way first in Checkout | AR-03 | checklist only; one look in Test Mode is not approved |
| 3 | Count what an outage holds back, and change nothing | AR-09 | **approved** (`DEC-304`), built, off (`DEC-308`) |
| 4 | Another way to pay during an outage | AR-09 | **not approved** until evidence of package 3 is reviewed |
| 5 | One fixed table chooses the step | AR-03, AR-04 | specified in [79](https://github.com/dhanushgowdars/ReclaimRail/pull/79); not to be built yet |
| 6 | Measure it fairly in a repaired simulation | AR-05, EFF-03, EFF-08 | open; needs a fixed plan and the approval of one run |
| 7 | Learning, then a strategist | AR-03, AR-04, EFF-03, EFF-07 | open; only after 6 and with real outcomes |

#### The plan of 27 December 2026

**Set by the owner on 27 December 2026 (`DEC-217`).** Goal: one version with everything joined by **9 January 2027**. It is a target and lowers no acceptance rule. The passes, milestones and requirements above do not change.

| | A: core | B: payment intelligence | C: money and learning |
| --- | --- | --- | --- |
| Branch | `claude/awesome-cerf-4nsti4` | `stage3/payment-intelligence` | `stage3/commercial-learning` |
| Milestones | M3, then AR-19, AR-21, M7, M10, M12 | M4, M11, and AI for repeated or vague failures | M9, M5 |
| Starts now | M3-03 and after | **B1:** diagnosis of a purchase from stored attempts; failures in a row; downtimes as pure rules and a client; test set for EFF-01 | **C1:** control group, finished outcomes, estimate with range; options, learning, value; learner in three worlds |
| Needs A first | - | **B2:** tables for diagnoses and downtimes, the event branch in the webhook path | **C2:** tables for groups, choices and what is learned; credits of M3-08; the place in the decision |
| Owns | everything not named here | `domain/payments/diagnosis.py`, `integrations/razorpay/error_catalog.py`, `domain/incidents/`, `services/incident_*`, `services/outage_*`, `workers/incident_detection_worker.py`, new files for diagnosis and downtimes, their tests | `simulation/commercial/`, new `domain/experiments/`, `domain/strategy/`, their services and tests |

**Only A changes:** migrations, `db/models/`, `core/config.py`, the `.env` examples, `docs/contracts.md`, `domain/recovery/`, the services for decision, plan, approval, action, purchase and outcome, the webhook path, the start of processes in `ops/`, CI, lockfiles, `AGENTS.md` and every
document in `docs/`. B and C write what they need from A, and their results for the documents, into the pull request under "For session A". A numbers decisions and tracker entries.
**The Local session** does M1 only (`SAME-ORDER-PROOF.md`, delayed looks) on its own branch.

**How the parts meet:** B hands over one typed diagnosis for a purchase and one typed downtime; C hands over one typed choice with the stored probability, and one estimate. Both take plain values and never import from each other. A failure of either gives today's behaviour. Neither can add a step that the policy refused.

| Order | Merge, each by the owner | Check when joined |
| --- | --- | --- |
| 1 | A1: M3 backend. **Merged**, `77e0dbf` | whole test run |
| 2 | B1 and C1. **Merged**, `105d6d6` and `7a9164a` | done: every job passed on `main` at `52579cb`, [52095229001](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52095229001), with 3,114 backend tests |
| 3 | A2: tables and hooks for B and C; pages, sample shop and the test from webhook to ledger; containers (`DEC-221`). **Merged**, `52579cb` | done; the joined check found gaps, corrected by migration `9c4e17d2b6a0` before anything was stored (T-65, T-66) |
| 4 | The integration batch of A (`DEC-226` to `DEC-231`), then B2, then C2, both in shadow: stored and shown, decide nothing. **Merged**, `e30ee32` | done: every job passed on `main`, [52102823005](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52102823005) |
| 5 | A3: joined decision path behind settings (`DEC-232` to `DEC-236`). **Merged**, `ee4555d` | **B2 and C2 checked together:** M3-13 again, with diagnosis, downtime and choice: `test_whole_intelligent_way_integration.py` |
| 6 | C3 and B3, first part. **Merged**, `f13d56c` and `b0d3f63` | done: 580 tests of both together; every job passed on `main` |
| 7 | A4: tables, settings, entries, workers for both (`DEC-237` to `DEC-243`). **Merged**, `8875dbc` | done: every job passed on `main`, [52248212075](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52248212075); the whole way with all of them, `test_whole_runtime_integration.py`, `test_shop_acceptance_integration.py` |
| 8 | **A4.1**, alone ([45](https://github.com/dhanushgowdars/ReclaimRail/pull/45), `DEC-246`, `DEC-247`). **Merged**, `a44c7ac`. See "A4.1: financial safety" | done: every job passed on `main`, [52263816230](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52263816230); one migration, `e6a4c1d95b70` |
| 9 | C4, then B4. **Merged**, `818a183` ([46](https://github.com/dhanushgowdars/ReclaimRail/pull/46)) and `c6176c4` ([47](https://github.com/dhanushgowdars/ReclaimRail/pull/47)). See "What B4 and C4 do" | done: no conflict, no file changed by both. `main` failed once at `818a183` by the port race (T-129) and passed at `c6176c4`, [52292836572](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52292836572) |
| 10 | **A5** (`DEC-249` to `DEC-253`): the setting for the e-mail transport of C4, the entry that shows the measure of B4, the modes of all four AI parts, and five defects (T-128 to T-130, T-133, T-134). **Merged** as `7e94dc3` ([48](https://github.com/dhanushgowdars/ReclaimRail/pull/48)) | whole test run: see `PROGRESS.md`, "Latest checks"; no new table |
| 11 | Step 1, Batch 1 and the tasks A, B and C. **Merged:** `9d64019` ([49](https://github.com/dhanushgowdars/ReclaimRail/pull/49)), `0695d26` ([50](https://github.com/dhanushgowdars/ReclaimRail/pull/50)), `240ee1c` ([53](https://github.com/dhanushgowdars/ReclaimRail/pull/53)), `13151f0` ([52](https://github.com/dhanushgowdars/ReclaimRail/pull/52)), `2648bbd` ([51](https://github.com/dhanushgowdars/ReclaimRail/pull/51)) | done: all twelve jobs passed on `main` at `2648bbd`, [52535425807](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52535425807) |
| 12 | **Final backend acceptance**, and in front of it the end-to-end delivery. See below | whole test run; then pages (M13) and the Test Mode run (M14) |

#### Permanent rules for working side by side

Set by the owner on 27 December 2026 (`DEC-230`). They hold for every session and every batch. The short form is in `AGENTS.md`.

1. **Session A alone** changes shared migrations, database models, configuration, webhook routing, decision services and the governing documents.
2. Every session works on its own branch and its own files.
3. Every batch records its base commit, what it depends on, its requirement IDs and its changed files.
4. Before a batch is joined, the newest `main` comes in through a normal merge. Existing commits stay.
5. A conflict is solved by bringing both implementations together, never by taking one side blindly.
6. Shared interfaces are compared, and the required checks run on the updated branch.
7. One dependent pull request is joined at a time, and the resulting `main` is checked before the next.
8. No open branch is deleted and no unmerged work is thrown away.
9. No force push, rebase, squash merge or merge without the owner.
10. After each join, status and evidence in the documents are brought in line.
11. A3 checks B2 and C2 together after both are merged. Done on 27 December 2026.

#### A4.1: financial safety

**Sequence set by the owner on 28 December 2026 (`DEC-244`): A4.1, then B4 and C4 side by side, then the final backend acceptance.** **Built on 28 December 2026 with the owner's approval of the refund rules (`DEC-246`) and merged the same day (`a44c7ac`).** The plan stands as it was approved; what became different is under "What was built". It comes from the audit of A4,
[`research/a4-audit-2026-12-28/`](research/a4-audit-2026-12-28/AXIOMPAY-AUDIT-RECLAIMRAIL-2026-12-28.md). It adds no product, feature, requirement ID, setting, worker or dependency, and changes no gate and no rule of `INVARIANTS.md`. **ReclaimRail still refunds nothing.**
Rows: F-27, F-34, AR-10, AR-11, EFF-10; for the 15 scenarios also F-22, F-24, F-25. Tracker: T-112 to T-114. Base: `main` at `8875dbc`. Head of the database: `c3f81a6d2e47`. Only session A works until it is merged.

**Rules for refunds**

| Case | What counts |
| --- | --- |
| Refund *created* | "return started". The money is not returned yet; a warning about two payments stays |
| Refund *processed* | returned, as today |
| Refund *failed*, also after "processed" | not returned. The warning, the ledger and the result to the shop are corrected with **new** entries; old ones stay |
| "Processed" later than or in the same second as "failed" for one refund, a refund larger than its payment, or a total that Razorpay lowers without a failed refund | **unclear**: a person looks. The warning stays open and the money is not counted as recovered |
| Total on the payment without any refund we know | returned, as today, noted as "said by the payment". Old rows keep this and are not worked out again |
| Total on the payment beside known refunds | the part that no refund explains counts as returned. A refund that is pending or failed explains its part. So it does not matter when Razorpay raises the total, which its documentation leaves open |

The time of the event decides, never the order of arrival. A payment whose refund failed is `captured` again, by this one way only. The purchase stays paid, contact stays stopped, and no case, link or message follows from it.

**Six consequences the audit did not name.** Found on 28 December by reading `main`, not by a test:

1. A second payment that we first see as *refunded* never gets the warning (`record_purchase_success`), so a failure has nothing to bring back.
2. "Found" and "returned" are written into the case once for ever (`_unrecorded_double_payments`), so a second turn would be silent.
3. The answer of Razorpay's API with a lower total has the name of an older event and is dropped (`project_provider_payment`, `payment_is_stored`).
4. A late payment that a person has closed as refunded cannot open again (`open_late_payment`).
5. The shop hears nothing new about a case that ended more than 7 days ago (`RESULT_LOOK_BACK`), and refunds take that long.
6. The outcomes for learning add up every growth and never take one back (`purchase_outcome_reader._returns`).

**Tasks, in this order**

| # | Task | Done when |
| --- | --- | --- |
| 1 | **Safety net first, no product change.** Tests for the seven gaps, and the 15 temporary scenarios as permanent tests with the same expectations | they pass on today's code; each of the seven planted faults, put in by hand, makes its named test fail. For the one-credit rule, the limit for each *purchase* is hit too: the trial only hit the one for each payment |
| 2 | **Contract and pure rule:** the table above as one function without database | every order of created, processed and failed, with repeats, gives one answer |
| 3 | **Storage and reading:** a table `payment_refund_notices` that is only added to, three columns on `payment_attempts` (started, said by the payment, unclear), one migration; the three refund events through the existing webhook way | migration up, down and up with stored rows; an old row keeps its amount; going down is refused while a refund is stored |
| 4 | **Consequences:** warning, history, ledger both ways, result, receipt, late payments, outcomes for learning, one line on the purchase page | the acceptance below |
| 5 | **Proof and documents:** the way through the real processes, contract section 45, list of events for the Dashboard, tracker, evidence | whole test run in GitHub Actions |
| 6 | **Independent read** by somebody who did not write it | every point corrected or written down as a limit |

**Accepted when** (tests with a simulated Razorpay):

1. The reproduction of the audit, in both forms, ends with "possible double payment Rs 3,499" and nothing recovered. It fails on `8875dbc`.
2. All orders of the three events and any repeats give the same money, warning and state. Two workers at once also.
3. A failed refund brings the warning back within one round of the worker, on the dashboard, in the case and to the shop; also ten days after the case ended, and also for a payment first seen as refunded.
4. A failed refund of the *recovered* payment puts the money back into the ledger once, and the shop gets `recovered` again with a higher `sequence`. A result that has not left yet waits while a full return is only started.
5. A part-refund, two refunds of one payment, a refund for an unknown payment and one of another account are each covered.
6. In none of these cases is there a new case, link, message, approval or permission, and the guard never says "allow".
7. A failed refund opens a late payment again that a person had closed as refunded. An older decision of the person stays readable.
8. Nothing is asked of Razorpay for it, and repeated events add no rows.
9. The seven gaps and the 15 scenarios are permanent tests. All existing tests pass unchanged, except where a test held the old rule about refunds; each such change is named.
10. The frozen pilot, the saved studies, `benchmarks/` and the locked branch are untouched, and the saved results still rebuild.

**Files of A4.1**

| | Files |
| --- | --- |
| New | `domain/payments/refunds.py`, `db/models/payment_refund.py`, `services/payment_refund_service.py`, one migration; `tests/test_refund_finality.py`, `tests/test_refund_finality_integration.py`, `tests/test_amount_change_safety_integration.py` |
| Changed, reading events | `integrations/razorpay/payment_events.py`, `domain/payments/state_machine.py`, `events.py`, `__init__.py`; `db/models/payment.py`, `__init__.py`; `services/payment_webhook_processor.py`, `payment_projector.py`, `payment_truth_reconciliation.py` |
| Changed, consequences | `services/purchase_service.py`, `recovery_outcome_batch.py`, `recovery_dashboard_service.py`, `recovery_purchase_view.py`, `shop_delivery_service.py`, `purchase_outcome_reader.py`, `purchase_ending_service.py`, `purchase_report_store.py`; `api/routes/recovery_safety.py`; in the web app `lib/recovery-api.ts` and `components/purchase-safety.tsx`, one line |
| Changed, tests | the seven gaps: `test_collect_guard.py` (1), `test_recovery_policy.py` (5), `test_payment_truth_resolver.py` (1). Neighbours: `test_payment_event_normalization.py`, `test_payment_state_machine.py`, `test_payment_projector.py`, `test_purchase_outcome_reader.py`, `test_migration_upgrade_integration.py`, `test_whole_intelligent_way_integration.py` |
| Changed, documents | `docs/contracts.md`, `docs/domain-model.md`, `README.md` and `docs/operations/` (events to switch on), the governing documents |
| **Not touched** | `domain/recovery/policy.py`, `domain/payments/truth.py`, `domain/guard/` (their code is right, only tests were missing); `domain/purchase_investigation/`, `evaluation/`, `simulation/`, `benchmarks/`, `studies/`; `core/config.py`; everything B4 and C4 own except the one test in `test_collect_guard.py` |

Another file is touched only for a reason that the pull request names.

**What was built, and what differs from the plan**

- All six tasks and all ten points are done, as tests with a simulated Razorpay. The six consequences were tested before their correction: **five were real, the first went away** as soon as failed refunds were read (T-118).
- The rule for "total beside known refunds" is finer than the table: rises and drops of the total are followed through time (`DEC-247`). The first form was wrong in four ways, which the independent read showed (T-119, T-120).
- Six columns on `payment_attempts` instead of three: also the reason, the time of the newest total and the time of the last news about a refund.
- Point 8: the refund itself asks nothing. When the state of a payment changes, its usual checks begin once more, a limited number, as with every other event.
- Two existing tests in `test_purchase_outcome_reader.py` changed: they gave a payment whose events told a refund and whose own amount did not. `test_migration_upgrade_integration.py` lists one more guard and leaves the new columns out of its comparison. No other existing test changed its expectation.
- Files beside the list: `db/models/purchase_ending.py` (one *open* row for each late payment), `tests/simulated_razorpay.py` (a notice about one refund). Not needed: `payment_webhook_processor.py`, `recovery_dashboard_service.py`, `test_payment_state_machine.py` and `test_payment_projector.py`; the last two pass unchanged.

**Needs:** the merge of A4 (done), the owner's start (given). Nothing of B or C, no key, no model. **Not proved by it:** when Razorpay really raises or lowers the total. That needs one refund in Test Mode, with the owner's approval, at the run of M3. If Razorpay's "failed" never reaches us, a return stays "started" on the page; it does not go away by itself.
**Unchanged:** T-81 to T-83 and T-104 to T-111 still need an independent read before those parts are switched on. (State of 28 December 2026. Today: step 3 below.)

#### Final backend acceptance

After B4, C4 and A5; before the Test Mode run. Session A. Rows: F-27, F-34, AR-15, EFF-10. Tracker: T-115, T-116. Its own start approval.

| Part | Work | Accepted when |
| --- | --- | --- |
| **Independent reconciliation of money** | a read-only second calculation of paid, returned and credited money for each purchase, from the stored raw events alone. It is compared with ledger, credit and result to the shop. It imports nothing from the services it checks, and a test enforces that. A difference goes to a person; it corrects nothing. It extends the check of impossible states and replaces nothing | no difference in all random stories, the replays of `studies/hero_scenarios` and the way through the real processes; at least ten planted faults of the ledger are found; missing events give "cannot be checked", never "right" |
| **Wider random stories** | steps for a payment on the original order, end or new amount from the shop, a promise and its decision, a question of another agent, and part, pending and failed refunds | the 27 old seeds pass unchanged; new seeds cover each new step at least 20 times; no "allow" after a stop, an end or a payment; at most one credit; each fault found stays as a seed |

**Limit:** both calculations read the same stored events. A lost event stays unseen by both. **Order inside:** the calculation first, because the stories then use it as judge.

**T-116 is built and passed** (31 December 2026, `DEC-288`; TEST, simulated Razorpay). Results: [`evidence/t-116/`](evidence/t-116/README.md). The table below is the plan as it stood before; what became different: the new stories have their own file, `test_wider_random_stories_integration.py`, so that CI can share the work, and there are more checks than planned.

**What T-116 needed, exactly** (looked up on 31 December 2026, before it was written).

| | |
| --- | --- |
| there before | 27 seeds, 18 kinds of steps, 45 steps each, two Razorpay orders of one purchase. Every step checks the rules; at the end the second calculation is the judge. 87 seconds on one computer |
| to write, only in `test_random_event_sequences_integration.py` | eight steps: payment on the original order; end by the shop; new amount by the shop; a promise and its decision; a question of another agent; a part refund; a refund that is only started; a refund that fails. For each one a way exists already in the tests of its own feature. About 400 to 600 lines |
| new checks | no "allow" for another agent after a stop, an end or a payment; at most one credit; returned money of ledger and second calculation agree |
| size | about 60 new seeds, so that each new step really happens at least 20 times; it is counted, not assumed. The 27 old seeds pass unchanged. Before that a search over 300 to 500 more seeds; every fault found stays as a seed |
| time | the new seeds about 4 to 6 minutes in CI, the search 25 to 40 minutes. Estimates from 3 seconds for a story today |
| needs | step 1 as judge (built). After a failed refund it may say `cannot_be_checked` (T-173, a limit). No key, provider, model or frozen data |
| known limits it must name and not hide | T-137: the way of a payment may be `cannot_be_checked`. T-135: all refund events are kept in these stories, because a lost one is a known open error. T-174: answers of the simulated Razorpay are current |
| the owner's | the start. And a fault that touches a rule about money is reported before it is corrected |

**What is left until the backend is accepted, and in which order.** Worked out by A5 from the existing rows. Only step 1 was approved (`DEC-254`); no gate is changed.

| Step | Work | Rows | Needs first | Who | Can run beside the others? |
| --- | --- | --- | --- | --- | --- |
| **1** | The second calculation of the money: the table above, first row | F-27, F-34, AR-15, EFF-10; T-115 | **built (`DEC-254`), read once by somebody else, corrected (`DEC-257`) and merged as `9d64019`** ([49](https://github.com/dhanushgowdars/ReclaimRail/pull/49)) | session A | yes, with 3, 4 and 5 |
| **2** | The wider random stories, with step 1 as judge: second row | the same; T-116 | **built and passed (`DEC-288`), waits for the owner's review** | session A | - |
| **3** | The independent read of T-81 to T-83, T-104 to T-106 and T-109 to T-111, one by one | AR-09, AR-11, AR-13, F-27 | **done at `7e94dc3`: all nine confirmed** (`DEC-275`; `ENGINEERING-EVIDENCE.md`, "Three archives about `7e94dc3`"). The five others of that read were corrected in Batch 1. It is not repeated | - | - |
| **4** | Messages and labels of other people: at least 60 clear stops, 20 for each language, and 60 others; two who label, agreement of at least 0.7, a third who settles. Sealed before they are scored | AR-14, AR-17, EFF-07; T-84, T-87 | **people outside the project**; the final text of the rule for "good enough" (point 11) | owner finds them; session B scores | **yes, at once.** It takes the longest |
| **5** | EFF-05 as declared: 150 runs on the ten known development sets | AR-06, EFF-05; T-02 | **decided: not run** (`DEC-275`). Under invariant 30 it cannot decide its question. The gate stays, unmet | - | - |
| **6** | Second look at the AI: the frozen second pilot (6 cases, at most 36 requests, 144,000 tokens), then only if it passes the plan of 24. A model for vague failures: measured, or dropped for good | EFF-01, EFF-02, AR-02 | the owner's yes to that plan and its budget | session B | yes |
| **7** | The reader of messages and the reader of dates on the messages of step 4, then what AI adds in daily work | EFF-07, AR-14, AR-17 | steps 4 and 6; for "good enough" the protected set of at least 300 messages; a budget | session B | after 4 |
| **8** | Choice of the step against today's product, declared first | EFF-03, then EFF-04 as a yes or no | a rule for "better" and the size (point 26); for a strategist also a budget | session C | yes, for the value table; after 6 for a strategist |
| **9** | Test Mode, payments. Runbook and tools are ready ([`TEST-MODE-RUN.md`](TEST-MODE-RUN.md)), **not run**. M1 to its end, then the run of M3 with the sample shop: at least one recovery, one blocked case, one withdrawn link; then the 20 purchases | AR-01, AR-10, AR-12, EFF-06 step 1, EFF-09 | steps 1 to 3; rules 1 and 2 of the checklist; keys, HTTPS address, two webhooks, limits for orders and calls | owner's computer, session A | the set-up can be prepared now |
| **10** | Test Mode, one refund: read the payment before, during and after (point 42). It shows when Razorpay changes the returned total. A failed refund cannot be produced for certain, so that rule stays tested with a stand-in only | F-27; section 45 of the contracts | step 9, the owner's yes to one refund | the same | in the same run as 9 |
| **11** | Set-up from the README alone by somebody who did not build it: `apps/sample-shop/ONBOARDING-CHECK.md` | AR-12, AR-19, EFF-09 | a person, and what counts as passed (point 44) | owner | **yes**, without keys up to the first payment |

**Shortest way:** 4 and 11 side by side, 1 and 3 are done and 5 is not run; 2; then 9 with 10. Steps 6 to 8 decide only what AI and learning may do. The product works without them, so they do not hold up Test Mode.
**AR-13 has no step of its own:** its missed criteria come from orders and payments that our records do not hold (T-85, T-86, T-126). More tests cannot close that. The owner decides whether it stays as a stop sign (point 46).
**One group of people for step 4** can also write the protected messages of `MESSAGE-EVALUATION.md`; that set is larger and stays closed until its rule is approved.
**Not a step here:** 2.6 on its locked branch, pages (M13), hosting, everything under "production only" in the checklist of M3.

#### End-to-end delivery

Added on 29 December 2026, `main` at `2648bbd`. It belongs to the step table above and to pass 1, "it works for one shop", and adds no stage, milestone, ID or gate. **Decided by the owner** (`DEC-274`): one recovery journey that really works comes first.
**Recommended, not approved:** the order, the split of Task D and the scopes below. Source: the owner's delivery guide of 29 December and a review of the code (work log of that day). Each scope needs its own start.

**1. The journey today.** Every switch is off by default. "Works" means tests with a simulated Razorpay.

| Point | Works | Missing |
| --- | --- | --- |
| Buy | the sample shop makes the order, asks for permission and reports the order before anybody can pay | the checkbox grants `sms` only; an e-mail needs `email` in the note of the order (contracts, section 26) |
| Failure | signed event, stored once, checked at Razorpay | which word Razorpay sends for "not enough money" (T-164) |
| Case | two ways in that exclude each other: all shops with links, or one shop with its original orders | with the defaults an ordinary failure opens no case. That is intended; the demonstration must say which switch it uses |
| Decision | fixed rules, looked at again just before each step | no plan uses the diagnosis (AR-02); hints and other methods cannot be carried out (T-24) |
| **Customer hears of it** | links: one message through Razorpay. Payment Lab: an e-mail to one configured inbox. Original order: a signed `recovery.intent` to the shop, a permission right before the letter, and one letter in the shop's test inbox (Package 1) | real delivery to a customer (T-162) |
| Customer answers | the page of the order in the sample shop takes a message and passes it on, signed; rules read it | no message to the customer names that page. Mail or SMS that comes back is read by nobody |
| Goes on after a harmless message | a message or reminder waits and goes on; the first word about an address too, once, after a person said "harmless" (`DEC-277`) | a page for that finding; today only the entry of the API |
| End | one credit, open ways closed, signed result, one delivery, receipt, second calculation of the money | one real run with this version (T-17) |

**2. Checklist of the demonstration.** One row is done when it has a redacted trace of **one build and one purchase**. First with a simulated Razorpay and a test inbox, then the same in Test Mode, kept apart. What cannot be shown stays open. It is a way to show the rows named here and changes no acceptance.

| | Scenario | Passes when | Keep | Rows | Today |
| --- | --- | --- | --- | --- | --- |
| E1 | Clear failure and a new try | an ordinary order of the sample shop opens a case, **one** message reaches the test inbox, the customer pays, one credit, one delivery | times, delivery ID or inbox, order and payment, result, receipt | AR-01, AR-10, AR-12, EFF-09 | **SIMULATED,** 30 December 2026: one letter, one credit, one delivery ([trace](evidence/package-1/E1-clear-failure.json)). Test Mode open |
| E2 | Unclear failure | nothing is asked for 24 hours, then a person decides; a new unclear failure ends an older yes | reasons, and that nothing was sent, also after a repeat of the worker | F-22, F-29, invariant 30 | **SIMULATED,** 30 December 2026: one letter after the yes ([trace](evidence/package-1/E2-unclear-failure.json)). Test Mode open |
| E3 | "Money was taken" | payment checked again, contact held, a person where needed; the text alone never means paid | redacted message, answer of the rules, answer of an AI only if approved, decision | AR-14, F-15 | **SIMULATED,** 30 December 2026, rules only ([trace](evidence/package-1/E3-already-paid.json)). Test Mode open |
| E4 | Stop, and a harmless message | the same customer at the same shop is left alone, others are not touched; after a harmless message it goes on at most once, and only if still allowed | decisions and number of messages | AR-14 | **SIMULATED,** 30 December 2026 ([stop](evidence/package-1/E4-stop.json), [harmless](evidence/package-1/E4-harmless-message.json)). Another shop: TEST only. Test Mode open |
| E5 | Paid another way | the open way ends, no further contact, no credit for us. A second payment on the first order stands in for a late success and is called that | withdrawal, comparison of the money | F-06, F-24 | **SIMULATED,** 30 December 2026 ([another way](evidence/package-e5-e7/E5-paid-another-way.json), [late success](evidence/package-e5-e7/E5-late-success-link.json)). Test Mode open |
| E6 | Paid link, then refund | the link belongs to one purchase; started, done, failed and unclear refunds stay apart; a refund asks nobody for money | fields for T-137, totals for T-135 before and after | F-27, EFF-10 | **SIMULATED,** 30 December 2026, link of the Payment Lab ([trace](evidence/package-e5-e7/E6-paid-link-and-refunds.json)). Razorpay's fields and totals unknown. Test Mode open |
| E7 | Comparison of a group | same purchases and same time for each approach: paid, difference, refunds, costs, work for people, unwanted messages, double payments | raw results, numbers, range, what was left out | AR-05, AR-11, EFF-03, EFF-08 | **SIMULATION, saved results of older versions; nothing was run** ([sheet](evidence/package-e5-e7/E7-commercial-evidence.json)). No gain over simple reminders shown. Refunds and today's product not measured |

**Stop the path at once** if somebody could pay twice, another shop's evidence is taken, a stop is passed over, an old yes is used, amounts differ without a word, or a model decides what it may not.

**3. What the message to the customer must hold.** Name of the shop, the shop's own order number, amount, **one** address with its end, "already paid? tell us", and a clear way to stop. Never an ID of ours or Razorpay's, a reason of the bank, a guess, or a link for staff. One message for each intent and one channel, never beside a notice of Razorpay for the same purchase. If nobody knows whether it was sent, it is not sent again blindly. Stop, permission, hours, limits and approval are ReclaimRail's and stay as they are.
The e-mail adapter of the Payment Lab (`integrations/resend/recovery_email.py`) is kept with its one inbox. It is not this proof (`DEC-207`).

**4. Task D, split.** Nothing is dropped. No new reading of customers' wishes and no message to people who never tried to pay comes in with it.

| Part | Now | Comes when | Rows |
| --- | --- | --- | --- |
| Documents | this batch | - | - |
| Delivery and going on | scopes 1 and 2 merged (`c960160`), scope 3 built as Package 1 (`DEC-279` to `DEC-281`) | merged, [57](https://github.com/dhanushgowdars/ReclaimRail/pull/57) | T-162, T-154 |
| Fixed hint for a cause | after it, off by default | only for a cause that evidence proves, and only for a step that exists; an unknown cause gets no guess | AR-02, T-24 |
| Other hours, other route | later | Razorpay's behaviour was seen (step 9) | AR-03, AR-07 |
| More options for the strategist | later | hints, hours or route can be carried out | T-159, AR-03 |
| Table for the strategist's mode | after the options | then one migration | `DEC-270`, AR-17 |
| Declaration for EFF-03 | last | options that work, and a rule for "better" (point 26). Its run needs its own yes | EFF-03 |

**5. Scopes for work side by side.** One writer for each file. Own branch, PostgreSQL and Redis. What a lane needs in a shared file goes into its pull request under "For session A".

| Scope | Files, and nobody else's | Needs first | Accepted when | Owner decides |
| --- | --- | --- | --- | --- |
| **1. Delivery by the shop** (session C) | `apps/sample-shop/` and `apps/api/tests/test_sample_shop.py` | nothing from A: `recovery.intent` holds all fields already, and **section 36 of the contracts stays as it is** | off by default, one fixed test inbox on the same computer. One intent gives one message, also after repeats, a restart and two requests at once. None for an order that is paid, ended, replaced or without permission for that channel, or after the end of the address. An unclear send goes to the page of the staff and is not repeated. The text holds what point 3 asks, checked by a test. "Already paid" and "stop" lead to the existing form of the order page | start; that the inbox is a local one; any real e-mail is a separate yes |
| **2. Intake and going on** (session A) | `integrations/razorpay/orders.py`, `payment_truth_reconciliation.py`, `order_registration_service.py`, `shop_delivery_service.py`, `contact_permission_service.py`, `failed_payment_recovery_batch.py`, their tests, `docs/` | nothing | T-163: an order without a receipt is read, its number comes from the notes, two different numbers are never joined, a missing number stays "unknown"; each fails before. T-154: after a harmless message the first word about an address goes on at most once and only after a fresh check; an unread one and a stop still hold | **decided and built**, 29 December 2026 (`DEC-276` to `DEC-278`); the end of a payment link came in with the work order (T-167) |
| **3. Joined journey** (session A) | `test_whole_way_integration.py`, `demo/`, CI, `docs/operations/` | 1 and 2 merged, one at a time | E1 to E4 through the real processes with a simulated Razorpay and the test inbox; the message is counted there. Then E5 and E6. **E1 to E4 built, 30 December 2026 (Package 1). E5 and E6 too, the same day** | - |
| **4. Acceptance of the money** (session A) | `test_random_event_sequences_integration.py`; a correction in `app/` only for an error it finds | step 2 of the table above | as written there (T-116) | start of step 2; the rule of T-135 (point 48) |
| **5. Preparation for the reader** (session B) | `apps/api/benchmarks/missed-stops/`, `apps/api/app/evaluation/missed_stops/`, their tests | nothing; runs beside 1 to 4 | a sheet for writers and labellers of other people in English, Hindi and Hinglish; the rules scored first; a list of what each AI part reads and what is missing. **No model, no change of the frozen sets** | people for the messages (point 39) |
| **6. Test Mode, prepared** (owner's computer) | nothing in the repository until there is redacted evidence | step 2 of the table, **or a narrow exception by the owner**; the approval of the run | `TEST-MODE-RUN.md`, as written | the run, its two refunds, keys, address, limits |

Files of 1, 2 and 5 do not overlap, so these three can start together. 3 waits for 1 and 2. 4 can run beside 1 and 5, after 2 in the same session. The hint of Task D has no scope yet, because it depends on what 3 shows.

**6. The rest of the submission, in this order** (`DEC-282`, 30 December 2026). None of these parts is started by it; each needs its own start: the reader of messages as a help (Test Mode only; **built as Package 2, closed by its gates,** `DEC-284`) → the Razorpay Test Mode run (needs T-116 first, or an exception) → the evaluation of the model on at least 120 independent messages → the commercial effect in one declared simulation → the pages → hosting, README, video and submission. E5 to E7 are shown in simulation (30 December 2026). This names the order of work that was approved already and drops nothing.

#### What B4 and C4 do

**Both are built and merged (28 December 2026).** Results: `ACCEPTANCE-MATRIX.md`, rows AR-06, AR-12 to AR-17, EFF-09, and `ENGINEERING-EVIDENCE.md`. The plan stands as it was. Base: `main` after [45](https://github.com/dhanushgowdars/ReclaimRail/pull/45) (`DEC-244`; before: of A4). Head of the database: `e6a4c1d95b70`. They share no file and do not wait for each other. A4 already joined what B3 and C3 had built, so this is what is really left, not another phase.

| | B4: proof for words, modes and the guard | C4: shop, notices and the study of approvals |
| --- | --- | --- |
| Branch | `stage3/evidence-and-guard-runtime` | `stage3/shop-and-approvals-runtime` |
| Rows | AR-13, AR-14, AR-17; T-84, T-86, T-87 | AR-06, AR-12, AR-16, EFF-05, EFF-09; T-02, T-39 |
| Owns | `domain/customer_messages/`, `domain/promises/`, `domain/guard/`, `evaluation/promises/`, `evaluation/guard/`, `services/customer_message_ai_modes.py`, `services/shadow_diagnosis.py`, `services/requested_investigation_service.py`; new `evaluation/missed_stops/`; their tests and `benchmarks/` | `apps/sample-shop/`, `domain/exceptions/`, `services/exception_queue_service.py`, `services/approval_notice_service.py`, `studies/exception_approvals/`, new `integrations/resend/approval_notices.py`; their tests |
| Builds | (1) the measure of missed stops: counts `noticed_stop_reviews` and labelled messages, with range and "not enough yet". (2) the other two AI parts read their mode and note each answer. (3) an agent that asks the running guard over HTTP and MCP, declared first, with endings, promises and our own worker beside it. (4) import and check of messages labelled by other people, without the messages. **Added by `DEC-244`:** (5) pairs in (1) and (3), see below | (1) a page for the shop's staff: what needs a person, reports that nobody confirmed. (2) a transport for notices by e-mail with a stand-in server, off, only to one configured address. (3) for EFF-05 the person who refuses and the hours for messages in the simulation; `run` still refuses. (4) the start of the shop from its README alone, in a clean container |
| Frozen | `docs/contracts.md`, sections 36 to 43 and 45; tables, settings, entries, workers | the same |
| Must not | change a gate, ask a model, let a reading change contact, write in the guard | send an e-mail, run EFF-05, write to people who never tried to pay |
| Needs from the owner | messages and labels by other people; a budget before any model | approval of the run of EFF-05; choice of a sender; a stranger for the README; Test Mode |

A joins the setting for the e-mail transport and the entry that shows the measure (a small A5, no new table expected). If time is short, C4 (1) and B4 (1) come first.

**Pairs in B4** (AR-13, AR-14, AR-17; T-84, T-86, T-117). Each dangerous case gets a harmless twin that differs in **one** fact, for example a customer who writes "please stop writing to me" and one who writes "please do not stop, send me the link", or a paid purchase and the same one unpaid. Both numbers are reported, each with its range and its count: **dangerous let through** and **harmless held back**.
The pairs, the fact that differs and the expected answer are written down and hashed before the first run. No pair is changed or left out after it. The labels are ours, so they prove nothing about real customers. The saved runs, the five criteria of the guard and all gates stay as they are; the new numbers get no pass mark of their own. No model is asked.

**C4 is unchanged.** Its scope and rows are exactly those of the table.

**Do B4 and C4 get in each other's way? No,** checked against the code on 28 December 2026, under these conditions:

- `main` holds A4.1 first. It changes a test that B4 owns (`test_collect_guard.py`), and the meaning of "returned" that both read: `amount_refunded_minor` is only what was processed and did not fail; `refund_started_minor` and `refund_unclear_minor` stand beside it.
- **B4's own tests:** `test_collect_guard*.py`, `test_ai_modes.py`, `test_payment_promises.py`, `test_customer_message_*.py`, `test_shadow_parts_integration.py`, `test_requested_investigation_integration.py`. **C4's own tests:** `test_exception_rules.py`, `test_approval_notices.py`, `test_sample_shop.py`, and those in `studies/exception_approvals/`. New tests go into new files.
- **Changed by neither:** `conftest.py`, `simulated_razorpay.py`, `test_shop_*`, `test_whole_*`, `test_apart_and_bounded_integration.py`, `test_exceptions_and_endings_integration.py`, `test_guard_beside_endings_integration.py`, `test_migration_upgrade_integration.py`, manifests and lockfiles, CI. What they need there stands under "For session A".
- C4 (3) needs a person and hours in the simulation. They go into new files in `studies/exception_approvals/`. The files of `app/simulation/` stay as they are, because saved results are rebuilt from them. B4's agent run does not use that folder.
- `domain/exceptions/` and `domain/guard/` do not import each other.

#### What B3 and C3 did first

**Done, 28 December 2026.** Written on 27 December 2026 as a proposal; kept as it was. Base: `main` after the pull request of A3 is merged. Head of the database: `b7d20c5e9a31`. The two share no file and do not wait for each other.
As with B1 and C1, the **first part needs no table and no setting**: rules and services that take plain values, and a small typed store (a `Protocol`) with a version in memory for tests. What they need from A stands in the pull request under "For session A": the columns, the setting with its default, the line in `main.py`. A4 builds that for both at once. The **second part** joins them.

| | B3: customers' words and other agents | C3: people, cancellation, abandoned checkout |
| --- | --- | --- |
| Branch | `stage3/replies-and-guard` | `stage3/exceptions-and-shop` |
| Milestones | M6 (AR-14, AR-17), M12 (AR-13) | M7 (AR-06, AR-16), M10 (AR-10, second half; AR-12), M8 (AR-08) last |
| Owns | `domain/customer_messages/`, `services/customer_message_*`, `workers/customer_message_worker.py`; new `domain/promises/`, `services/payment_promise_service.py`, `domain/guard/`, `services/collect_guard_service.py`, `api/routes/collect_guard.py`, `app/mcp_guard.py`; their tests | `apps/sample-shop/`; new `domain/exceptions/`, `services/exception_queue_service.py`, `services/approval_notice_service.py`, `domain/purchase_endings/`, `services/purchase_ending_service.py`, `domain/abandoned/`, `services/abandoned_checkout_service.py`; their tests |
| Builds first | (1) a date in a message becomes a promise: accepted only when three readings agree, else a person; pauses contact until the day; a fresh look at the order on the day; a stop always wins. (2) modes off, recorded, shadow, live for each AI part; too many refused answers return it to shadow and tell a person. **Live cannot be switched on.** (3) the guard: `allow`, `wait` or `deny` with reason, version of the truth and an end after 120 seconds. `wait` when the truth cannot be read | (1) which waiting approvals are exceptions (conflict, possible double payment, dispute, open message, amount above the limit), as a **shadow** answer beside today's rule. (2) notice about an approval: one, with a link for one use, bound to the facts. (3) signed ending of a purchase by the shop: cancelled, expired, changed amount; the sample shop sends it. (4) orders nobody tried to pay, as a list; no message |
| Reads, never changes | `load_known_facts` and `judge_answer` (`pre_contact_check.py`), `options_of_case` (`recovery_options.py`), `load_payment_facts`, `current_contact_refusal`, `load_receipt`, `load_diagnosis_evidence` | `RecoveryApprovalReason`, `build_recovery_approval_requirement`, `load_approval_facts` (`recovery_approval_service.py`), the signature and form of messages (`docs/contracts.md`, sections 27 and 36), `current_contact_refusal`, `purchase_groups` |
| Must not | ask a model; lift a pause that a rule made; let the guard write, lock or call Razorpay | let anything pass without a person who is asked today; open an order early; remind anybody who did not try to pay; send an e-mail |
| Shows it works | AR-14, AR-17, AR-13 as in the matrix. Recorded answers only. A simple agent on the same purchases with and without the guard, with a simulated Razorpay | AR-06, AR-16, AR-10, AR-08 as in the matrix, and the eight rows of EFF-09 with the simulated Razorpay as far as they do not need A4. EFF-05 is declared only; its run needs an approval |
| A4 adds for it | tables for promises, modes and questions to the guard; settings; two routes; the package `mcp` with the lockfile; the pause in the decision | tables for notices and endings; an own kind of case without a failed payment; settings; the signed entry; "ended" as a stop in policy, link and address |
| Needs from outside | live: a budget and messages labelled by other people. Everything before it: nothing | rule for exceptions, rule for messages to people who never tried, an e-mail service: the owner. Until then all of it is off |

**Merge order:** either first, one at a time, checking `main` after each. Then A4, then the second parts. If time is short, M8 and M12 wait (`DEC-199`).

#### What B2 and C2 did

**Done, 27 December 2026** (pull requests 39 and 40). Kept as record.

Both: `git fetch origin main`, `git merge origin/main` **after the integration batch of A is merged**, then `alembic upgrade head` (head `9c4e17d2b6a0`). Read `docs/contracts.md`, section 37, and `tests/test_joined_parts_integration.py`. Turn on only the own switch, only in tests. No other shared file needs a change.

| | B2 | C2 |
| --- | --- | --- |
| Base | `main` after the batch of A | `main` after B2 is merged; until then, after the batch of A |
| New file | `app/services/shadow_diagnosis.py` | `app/services/shadow_learning.py` |
| Functions | `after_failed_payment`, `after_downtime_event`, `diagnosis_every_hour` | `after_decision`, `learning_every_hour` |
| Writes | `failure_diagnoses`, `failure_hypotheses`, `provider_downtimes`, `provider_downtime_notices` | `experiment_assignments`, `strategy_choices`, `purchase_outcomes`, `option_beliefs` |
| Must do | next `number` and no row without a change; downtime under its row lock; skip an event without a shop; a constant for the version of the rules; `simulated` as found | `permitted_options` first; store the group, then the choice; `options` as list in the order of the draw, never `as_record()["options"]`; `settings_used`; `chosen_at` also without a choice; `learn()` in a thread; no draw without `RECLAIMRAIL_LEARNING_DRAW_KEY`, then the part does nothing and says so once |
| Must not | read Razorpay's list of downtimes, ask a model, state `confirmed` from an outage | feed `recovery_credits` into an outcome; count a row that is not in force; choose for a joined purchase while its join is open |
| Shows it works | purchase with two failures and an outage; a second report; an end that comes first; a part that fails leaves payment and decision as they are | three learning states; control; refusal after the choice; a later return; a part that fails changes no decision |

| Days | A | B | C |
| --- | --- | --- | --- |
| 27 to 29 Dec | A1 | B1 | C1 |
| 30 Dec to 1 Jan | A2 | B2 as soon as the tables are there | C2 as soon as the tables are there |
| 2 to 4 Jan | A3, Test Mode run (owner, own approval) | recorded answers, corrections | large simulation only if approved |
| 5 to 7 Jan | M13 pages | pages for diagnosis and outages | pages for money and learning |
| 8 to 9 Jan | M14 | corrections | corrections |

**What decides the date:** A1, A2, tables for B2 and C2, A3, M13, M14. Outside it, but able to stop it: the owner's reviews, Test Mode keys, rules 1 and 2, a host.
**Must be in the first version:** M3, the table of causes, downtimes, control group with estimate, value table and learning (at the start in state *fixed*), result to the shop, receipts, pages, M14.
**Proposed for later if time is short, not decided:** the line of `DEC-199` (M8, AR-18, adjudicator, M12) stays as it is. AI runs on recorded answers until a budget is approved.

## M3, thin slice: checklist

`AR-01`, `AR-07` (Test Mode only), first half of `AR-10`, `AR-15`; F-05, F-25 to F-29, features 1, 2, 10, 11, 12, 14; T-20, T-27, T-28, T-33, T-37, T-40, T-41. `DEC-192`, `DEC-200`, `DEC-211`, `DEC-212`. **M3-01 to M3-16 are built and merged (`52579cb`, `DEC-218`, `DEC-221`).** Open: the Test Mode run and what stops it, see the table below.

**Goal:** one failed purchase of a small sample shop is finished on its **original** Razorpay order, through the real processes, counted once, and fulfilled by the shop. Everything is behind settings that are off by default. Payment links stay as they are.

### What stops the start, and what does not

| Condition | Stops | State on 27 December 2026 |
| --- | --- | --- |
| Start approval for M3 (`DEC-186`, `DEC-191`) | **start of M3** | given, `DEC-212` |
| M1: finish it, or allow building on the initial result. `DEC-191` asks for the end of M1 | **start of M3** | building allowed on the initial result, `DEC-212`. M1 stays open. No task below depends on it technically |
| Review and merge of pull request 31, so that M3 starts from an approved base | **start of M3** | done, `f6d5816` |
| Exact rules 1 and 2 below | tasks M3-05 (early opening only) and the Test Mode run | open, owner |
| HTTPS for the page (its cookie needs it), and two webhooks in the Dashboard with two secrets, ours and the shop's | Test Mode run | built and tested offline (T-63, T-64); the owner sets them up |
| Delayed looks at order d | the Test Mode run with an address older than a few minutes; **with today's 24-hour wait an address opens only after a day, and exactly that is unproven** | no result in the repository |
| Test Mode keys, a public HTTPS address, a budget for calls and orders (Razorpay answered 429 after four orders) | Test Mode run | the keys are on the owner's computer only; the run needs its own approval |
| M0 (submissions, README, evaluation page) | nothing in M3 | open, owner; should come first because it decides the goal |
| Written answers of Razorpay, questions 1 to 3, 9 and 10 | **production only** | not sent |
| A real late success seen and handled; money taken twice for a while understood | **production only** | cannot be produced in Test Mode |
| A change of rule 30 or of the 24 hours outside Test Mode | **production only** | not proposed |
| Live keys (refused by our code), capture setting of the account, privacy and consent, security of a public host (`DEC-029`), a pilot shop | **production only** | open |

**No technical blocker stops the start.** All tasks except the Test Mode run can be built and tested with a simulated Razorpay.

### Two rules for the owner, Test Mode only

1. **When may the original order open?** Proposed: from 15 minutes after the last failed attempt, for every reason alike, and only if a fresh read shows the order unpaid, no payment authorised or captured, and none still in progress or in an unknown state. The reason of the failure is no evidence about money. Without a yes, the address opens after today's 24 hours.
2. **When is a person asked?** Proposed: for an original order under rule 1 only from Rs 10,000, and for a conflict, a possible double payment, a dispute or an open customer message. Without a yes, today's rule holds: also after every unclear failure.

### Tasks, in order

| Task | Build | Reuses | Done when |
| --- | --- | --- | --- |
| **M3-01** Contract and settings. **Done, reviewed** | new section in `docs/contracts.md`: states of an address, both signed messages, words of the page. Settings: original order on or off (off), early opening on or off (off), lifetime of an address, address of the shop, allowed account. Refused with other than Test Mode keys | `config.py`, `test_runtime_configuration.py` | defaults are off; wrong combinations stop the start; examples match |
| **M3-02** Database. **Done, reviewed** | `resume_sessions`, `recovery_credits` (one per purchase and one per payment), `merchant_deliveries`. New values beside the old ones: action `resume_original_order`, source of payment `resumed_order`, attribution `original_order` | models, migration tests | up, down, up, also with stored data; old rows unchanged |
| **M3-03** Policy and approval first. **Done, reviewed** | add the new action to the policy **and to the approval rule**, which today returns "no approval" for every action that is not a link (T-41). Same limits, stops, permission, outage and single-recovery rules as for a link | `policy.py`, `recovery_approval_service.py`, `recovery_plan_service.py`, `recovery_limits.py` | each of today's refusals has the same test for the new action; from Rs 10,000 and after an unclear failure a person is asked. Only then the lock `ck_recovery_actions_original_order_locked` of M3-02 goes, in the same change, and the word joins `RecoveryActionType`. That list is also in the form Gemini fills in: decide there that a model cannot name it |
| **M3-04** Session. **Done, reviewed** | choose the original order if the setting is on and the order is known, unpaid and ours to use; otherwise the link. Save the action, the session and the intent in one transaction. The address is signed, short-lived and for one purchase; only its hash is stored; a repeat builds the same address again. Never in a log | `planner.py`, `recovery_action_executor.py`, single recovery slot | a crash at every step leaves one session and one intent; two workers make one; no Razorpay object is created |
| **M3-05** Fresh check before opening. **Done, reviewed** | read the order and its payments at Razorpay at **every** opening, then compare with the stored facts under lock. Paid, authorised, in progress, unknown, silent, 429, expired, stopped or joined to another purchase: no Checkout, and a plain sentence why. Rule 1 only if approved | `pre_contact_check.py`, `fetch_order_payments` | a test for each state (`DEC-192`, T-33); silence never counts as unpaid; reads are limited for each address |
| **M3-06** Page of the customer. **Done, reviewed** | `/r/{token}` opens Checkout on the original order. Shop name, order reference, amount; never an internal ID (AR-20). The page must be reachable without the reviewer's sign-in, and nothing else may become so | `payment-lab-launcher.tsx`, `proxy.ts` | browser test with a stand-in for Checkout; every other page still needs the sign-in |
| **M3-07** Answer of the browser. **Done, reviewed** | check Razorpay's signature, store it as a hint. Only a captured payment from an event or a read counts | webhook projection | a forged, repeated or missing answer changes no money |
| **M3-08** Credit once. **Done, reviewed** | sale and credit in one transaction. The credit stores its basis: *reported by the address and confirmed*, or *made on this order while the address was open*. Only the first counts as recovered through ReclaimRail; the second is shown beside it. Never called extra money (`DEC-203`) | `record_purchase_success`, `recovery_outcomes`, refund job | T-28's test now expects one credit; repeats, wrong order of events and a refund keep the sum right. Left by M3-02: the credit must move with a purchase that is joined; if both already have one, a person decides; the proof in `outcomes.py` accepts only links so far |
| **M3-09** Everything that ends it. **Done, reviewed** | payment on any order of the purchase, stop, dispute, newer order or expiry closes the address and unsent intents. A second captured payment goes to a person. A late first payment keeps the mark "possible double payment" until Razorpay reports the return | `recovery_compensation_service.py`, `purchase_service.py` | replays of late success, second order and two tabs: one sale, one credit |
| **M3-10** Intent to the shop. **Done, reviewed** | signed, with event ID and time, repeated with growing pauses until confirmed, a person after the last try. Direction is part of the signature, so our message cannot be sent back to us as the shop's. Only the configured address, no redirects. No contact data. Sent by the recovery message worker, no new process | `message_signature`, outbox pattern | shop down, slow, wrong answer, lost confirmation, crash: one effect in the shop |
| **M3-11** Result to the shop. **Done, reviewed** | `purchase.result`: recovered, stopped or needs attention, with the hash of the receipt | receipts, M3-10 | the shop holds the hash outside our database (T-13). The words for `credit` in the contract fit the original order only; a purchase recovered by a link needs its own |
| **M3-12** Sample shop. **Done, reviewed** | small and separate: makes an order with purchase number and permission, reports it, shows "complete payment" from the intent, marks the order fulfilled **once**, after checking the signature. It uses only our public contract, never our database | signed entry `POST /merchant/orders` | a repeated result fulfils once; a wrong signature does nothing |
| **M3-13** Test from webhook to ledger. **Done, reviewed** | real processes, PostgreSQL and Redis: a signed `payment.failed` over HTTP, case, intent, fresh check, `payment.captured`, ledger, receipt, result, fulfilment. Simulated Razorpay through a start script that exists only for tests; **no setting that redirects Razorpay** in the product. One worker is killed on the way | `test_runtime_startup_integration.py`; `FakeOrders` and `FakePaymentLinks` of `test_purchase_recovery_integration.py` | passes in CI, also with repeated and swapped events; label TEST. CI was split for it in M3-01 (T-44) |
| **M3-14** Own Test Mode configuration. **Done, reviewed** | separate example settings and database; one allowed account; a narrow switch that opens cases only for reported orders of the sample shop, with links off in this setup. The general switch and its evidence rule stay untouched (T-40) | `.env.example`, `ops/`, `docs/operations/` | starts only with Test Mode keys; an order of anybody else opens no case |
| **M3-15** Fallback kept. **Tests of links pass; no expectation about links was loosened** | nothing about links is removed or loosened | all tests of links | with the setting off, the complete old test run passes unchanged; with it on, an order that cannot be used gets the link with its 24 hours |
| **M3-16** Evidence and documents. **Done, reviewed** | matrix, tracker, contracts, evidence index, setup table of `AGENTS.md` | - | all checks pass; owner reviews |

**Then, with a separate approval:** a few Test Mode purchases through the sample shop on the owner's computer, with a limit for orders and calls. Kept masked as TEST MODE. After it the 20 purchases of `AR-01`.

**Not in the slice:** hosting, containers, cancellation by the shop, e-mail by us, diagnosis in decisions, control group, any AI, a design for pages.

**The slice is done when** M3-01 to M3-16 are done, M3-13 passes in CI, no old test was weakened, and the owner has reviewed it. That makes `AR-01` `PARTIAL`, not `VERIFIED`: this needs Test Mode.

## Execution sequence

**Replaced as the order of work by "Execution plan M0 to M14" (`DEC-186`), then by "Final order: four passes" (`DEC-199`). Kept as history; its gates and conditions stay valid.**

**Proposed on 25 December 2026 (`DEC-184`), waits for the owner.** It orders the open work by what costs the most today and what blocks other work. It stays inside the priorities above and removes none of them.
Each step needs its own approval; nothing starts by itself. Gates: `ACCEPTANCE-MATRIX.md`, "Effectiveness gates".

**Why this order.** The whole gap to simple rules comes from waiting after unclear failures (`MEASUREMENT-PLAN.md`, "Where the money is lost"). Only evidence about the payment can shorten that wait, so the
Test Mode check moves forward. Reviews, ranking and AI cannot close this gap alone; they come next, each with its own proof. Pages come after that.

| Step | Work | Improvements; priority | Gate | Needs from the owner |
| --- | --- | --- | --- | --- |
| **1** | **Bring the simulation up to today's product and compare option B again.** Hours for messages, shops that report all, some or no orders, today's rules, a person who refuses. Declared before the first run; three arms at most. Also from saved logs, without a run: the check of F-19 | RR-04, RR-09, RR-12, RR-03; 5 | EFF-05, EFF-04, base for EFF-03 and EFF-08 | approval of the declaration, then of the runs |
| **2** | **Second pilot of the investigator**, once, as frozen. Independent of step 1 | RR-01; 2 | EFF-02 | approval of plan `602d01a4…` |
| **3** | **Test Mode evidence, brought forward from Stage 5:** what Razorpay says about failed payments (first `payment_declined` and `payment_failed`), whether a state is ever final, link and order identity, paying the original order again. Ten steps and a letter to Razorpay: `STAGE-2.5D-PROPOSAL.md`, section 9 | RR-05, RR-11; 7 | EFF-06, step 1 | Test Mode keys, approval of the calls |
| 4 | **Diagnosis and strategy:** a cause or an honest "cannot be known" for each failure, choice and timing of the step, one test over all outcomes | RR-02, RR-03, RR-07, RR-08; 2, 3, 4 | EFF-01, EFF-03, EFF-10 | approval of the design |
| 5 | **One policy proposal** from steps 1 to 4: early end of the wait with proof, option B, a message during the wait. Only what passed its gate; each can be refused alone | RR-04, RR-05, RR-10; 5 | EFF-05, EFF-06 | decision on every rule |
| 6 | **Sample shop from end to end**, with a simulated Razorpay: orders reported, message from the shop, result back to the shop, purchase no longer valid | RR-13, RR-14, RR-08; 5, 8 | EFF-09, EFF-10 | approval of the new scope |
| 7 | **AI in daily work and income after all changes**, on purchases nobody has seen; independent messages by other people | RR-06, RR-12; 5, 6 | EFF-07, EFF-08 | people for the messages, budget, a fresh set |
| 8 | Stage 4: pages, receipts and two futures on screen | RR-15, RR-16; 8 | rows of Stage 4 | step 6 done |
| 9 | Stages 5 and 6: Test Mode run with today's version, hosting, video, submission | RR-17; 8 | EFF-09 in Test Mode, rows of Stages 5 and 6 | hosting, approvals |

**Beside all steps:** Stage 2.6 from its locked branch (own approval; the round appears on 26 December 2026, 12:00 UTC), then 2.7 to 2.9. It measures the product of 2.5d and is never used to tune
the steps above. RR-18, keeping evidence, belongs to every step.

**If a gate is missed:** the result is written into the tracker of the register, the safe behaviour of today stays, and the owner decides. A missed gate is no reason to lower it.

### Kept active, not built

Owner instruction of 25 December 2026 (`DEC-167`). These are the only known ways to reach customers who leave during the 24 hours. Nothing is assumed about a payment until the evidence exists.

| Opportunity | Priority, features | First needed | Never |
| --- | --- | --- | --- |
| **End the 24-hour wait early, with proof** | 5 and 7; F-05, F-25 | a Test Mode check at Razorpay, with separate approval: does a failed payment ever get a state or field that says it can no longer succeed (for example after a cancelled order, a closed checkout or a bank answer)? Several payloads, saved, and how long it takes | end a wait because of an error text, a probability, a customer's word or an AI |
| **Tell the customer during the wait that we are checking**, without a link and without asking for money | 5; F-16 | a rule for such messages: which permission covers them, hours, how often, whether they count toward the limit of two, the exact words in every language, what happens when the payment succeeds in between. Then a comparison, written down before it runs | ask for money, promise a result, send without permission or after a stop |
| **Take the new payment on the original order** | 7; F-25 (`DEC-085`) | the Test Mode check of `STAGE-2.5D-PROPOSAL.md`, section 9 | be promised before that |

### How the priorities cover the Track 03 loop

| Step | Built today | Added by priority |
| --- | --- | --- |
| Detect | signed Razorpay events, stored once; outage detector | 1: orders the shop reports before any event. 4: outages that change decisions |
| Understand | attempts and orders joined to one purchase; customer messages read by rules | 1: a new order is known at once. 2: the investigator reads the whole purchase. 5: messages in daily use |
| Verify | versioned payment truth, bounded checks at Razorpay, claim check for messages | 1: every reported order is read back from Razorpay. 2: claim check for conclusions about payments |
| Decide | fixed rules, hard stops, approvals tied to facts | 1: a reported order cancels an older approval. 3: allowed actions with reasons. A person or a rule decides, never the AI |
| Execute | saved intent, one link per purchase, one reminder, links withdrawn after a late success | 1: no message while a new order is open. 7: the original-order question |
| Measure | ledger that counts a purchase once; benchmark on simulated purchases | 5 and 6: with and without AI. 8: the final test 2.6 |
| Explain | hash-chained case history, case page with every attempt and stop reason | 1: what we know and cannot know about orders. 2, 3: reasons with evidence. 8: receipt, demo, video |

## Requirement IDs by stage

Stages 0-6 replace the Gate and Phase 17B-23 order. No requirement is removed.

| Stage | Requirements |
| --- | --- |
| Kept as verified | F-01 to F-05, F-20, Phases 14-16, Gate 1A, Gate 2 |
| 1 | F-06, F-07, F-21, F-22, F-24 to F-27, F-29, F-34; P19-01 to P19-08, P19-10; P20-01 to P20-10; P21-10 |
| 2 | F-30, F-31, F-37; P23-01 to P23-06; DEMO-08 |
| 3 | F-09 to F-18, F-36; REG-01 to REG-12 (part of F-05); P17-01 to P17-16; P17B-01 to P17B-24; P18-01 to P18-09; P21-01 to P21-03, P21-05, P21-06, P21-09; DEMO-09 to DEMO-11 |
| 4 | F-08, F-23, F-28, F-32, F-33, F-39 to F-44; P21-07, P21-08; P22-01 to P22-10; DEMO-12 |
| 5 | F-38, F-45 to F-49; P21-04, P21-11; P23-07, P23-08; DEMO-01 to DEMO-07; open G1 and BASE provider rows |
| 6 | F-50; P23-09 to P23-12 |
| 3, 5 (effect) | EFF-01 to EFF-10, on top of the rows above |
| 3, 4, 5 (accepted direction) | AR-01 to AR-21, OP-01 to OP-07; proposed on 2 January 2027: AR-22 to AR-33 |
| [Future](FUTURE-FEATURES.md) | F-35; P19-09; OP-08 to OP-12. F-19 and P18-10 to P18-12 are active again behind EFF-04 (`DEC-188`) |

The original wording of the P-numbered requirements is kept in
[`../archive/MASTER-EXECUTION-PLAN.md`](../archive/MASTER-EXECUTION-PLAN.md).
