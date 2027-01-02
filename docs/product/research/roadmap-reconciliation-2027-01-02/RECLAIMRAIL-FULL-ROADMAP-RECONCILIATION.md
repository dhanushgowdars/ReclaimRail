# ReclaimRail: full roadmap reconciliation and feasibility

2 January 2027. Read-only audit by Session C. **Nothing here is approved, and nothing was published.** The official roadmap, product code and frozen evidence were not changed.

Base: `main` at `873c38a`. Also looked at: the frozen Test Mode clone `7d96f44`, the open pull request [86](https://github.com/dhanushgowdars/ReclaimRail/pull/86) (`2a7b188`), and the branch `claude/p5-shadow-report` (`3b2e5c5`).

## 1. The answer first

1. **The original product is still there.** No feature was deleted. All 17 features, F-01 to F-50, AR-01 to AR-21 and the older numbers still have a place. But a good part is off, runs only in the shadow, or stops before a page or a person.
2. **Nothing is verified end to end at Razorpay with today's version.** The whole way from webhook to ledger passes in tests with a simulated Razorpay. Real Test Mode evidence is one small proof about paying the same order again (two orders). Two older recoveries used older code and their evidence was not kept.
3. **The backend is not finished.** I found three gaps that stand in no tracker row I could find:
   - **A dispute after a successful recovery changes nothing.** The ledger, the result for the shop and the receipt still say "recovered".
   - **On the general payment-link way, no shop ever gets a result.** The sender starts only with the original-order switch.
   - **The replay of failed events is recorded as complete (P16-10), but nothing in the product can start it.**
4. **AI is the largest distance from the original idea.** No setting can switch on any model request today; it needs a change in the code. Reading customer messages has promising results. The investigator failed twice. The strategist was never asked a real question.
5. **Three things cannot be built safely or honestly as first planned.** For each there is an alternative in part 8: a shorter 24-hour wait, a free-running AI investigator, and proof of extra income without real customers.
6. **Requirements that quietly disappeared:** real SMS (R07), true delivery states (R08), and one clear record of each message and link (R13). They were written on 30 August 2026 and no current document names them.
7. **The largest risk is outside the code.** I found no official statement that submissions are still open. Second-hand pages name September 2026.

**Recommended:** first close the money and delivery gaps, and finish the running Test Mode campaign. Then prove today's version at Razorpay. AI work runs beside it. Pages follow, then hosting and submission. Part 12 has the packages, owners and order.

## 2. How to read this

Three things are kept apart for every requirement:

| Column | Question |
| --- | --- |
| Status | one of your 12 words: how far is it? |
| Verified by | TEST (simulated Razorpay), SIMULATION, REAL MODEL, TEST MODE. Never added together |
| Active | does it run when somebody starts the product with the normal settings? |

- **Code inspection is not proof of running.** For this audit I read code and existing results. I ran no tests, no simulation, no model and no Razorpay call. "TEST" means a test exists and its result is on record in GitHub Actions or the evidence index. The last finished run on `main` was green at `1830769`; the run of `873c38a` was still going when I looked.
- **VERIFIED END TO END** is used only for a requirement seen with a real Razorpay Test Mode answer on today's version. **No row has it.**
- The repository uses other words (`VERIFIED`, `PARTIAL`, ...). They are not changed. Where my word is lower, the reason stands in the row.
- "Shadow" means: it calculates and stores, and changes nothing.

### Sources, and what is missing

Read: `AGENTS.md`, invariants, roadmap, progress, acceptance matrix, decisions, improvement register with its 192 tracker entries, evidence index, work log in parts, contracts in parts, the three research papers of December, the archived plans, and the full Git history since 23 August 2026 (591 commits).

| Missing | Effect |
| --- | --- |
| Written requirements of Phases 1 to 13 | recovered only from pull requests 1 to 12, the matrix, and `docs/archive/completion-roadmap.md` (R01 to R20). I invented nothing in their place |
| Evidence of the two older Test Mode recoveries | they are described in pull requests only |
| Files on your computer that were never pushed | 11 results of the investigator, logs, and the results of the delayed looks of M1, if they were made |
| Official deadline and scoring of the Buildathon | the page names none |
| Results of the running Test Mode campaign | with the Local session; not read or asked for |

## 3. Counts

Counted by script, not estimated. No percentages: the rows differ too much in size.

**By the repository's own words (acceptance matrix, 173 rows):** 74 VERIFIED, 84 PARTIAL, 2 BROKEN, 13 NOT IMPLEMENTED.

**By your 12 words (the 105 rows of part 4: F, AR, DEMO, EFF, OP):**

| Status | Rows |
| --- | --- |
| VERIFIED END TO END | 0 |
| IMPLEMENTED AND TESTED | 13 |
| PARTIALLY IMPLEMENTED | 46 |
| SIMULATED ONLY | 4 |
| SHADOW ONLY | 9 |
| IMPLEMENTED BUT DISCONNECTED | 2 |
| DISABLED BY DEFAULT | 10 |
| BLOCKED | 8 |
| NOT STARTED | 7 |
| EXPLICITLY DEFERRED BY OWNER | 6 |
| REMOVED OR REGRESSED | 0 |
| UNKNOWN | 0 |

**Feasibility of the same rows:**

| Class | Rows |
| --- | --- |
| FEASIBLE NOW | 20 |
| FEASIBLE AFTER DEPENDENCIES | 31 |
| NEEDS A BOUNDED PROTOTYPE | 6 |
| NEEDS EXTERNAL PROVIDER CONFIRMATION | 2 |
| NEEDS REAL DATA OR INDEPENDENT EVALUATION | 21 |
| ARCHITECTURAL CHANGE REQUIRED | 6 |
| CURRENTLY UNSAFE | 1 |
| INSUFFICIENT EVIDENCE | 5 |
| done, keep in regression | 13 |

**The product:** 437 Python modules, of which 343 can be reached from the running services. Most of the others belong to simulation and evaluation, which is intended. 69 API addresses. 11 web routes.

## 4. Original against current: every requirement

Paths without a prefix start at `apps/api/app/`. "web:" means `apps/web/src/`.

### 4.1 The 17 features

| No. | Original feature | Status | What is missing most |
| --- | --- | --- | --- |
| 1 | One purchase, one recovery | IMPLEMENTED AND TESTED (links); original order DISABLED BY DEFAULT | real delivery to the customer; Test Mode |
| 2 | Late-success guard | IMPLEMENTED AND TESTED | real late success: only with live payments |
| 3 | Two-futures demo | IMPLEMENTED BUT DISCONNECTED | the page. The API is ready |
| 4 | AI claim checker | IMPLEMENTED AND TESTED | it proves citations, not every conclusion; page |
| 5 | AI investigator | BLOCKED | failed twice; another design needed |
| 6 | Outage detection | PARTIALLY IMPLEMENTED | real notice; page; too few payments in a small shop |
| 7 | Payment truth across the purchase | IMPLEMENTED AND TESTED | T-135; Test Mode |
| 8 | Rules and stopping limits | IMPLEMENTED AND TESTED | changing limits on screen |
| 9 | Approvals that expire | IMPLEMENTED AND TESTED | who approved is not proven; notices have no page |
| 10 | Crash-safe actions | IMPLEMENTED AND TESTED | seen at a real provider |
| 11 | Payment links and messages | PARTIALLY IMPLEMENTED | delivery states, a real channel for shops, link text |
| 12 | Money ledger | PARTIALLY IMPLEMENTED | disputes after recovery, lost refund events |
| 13 | Fair measurement | SIMULATED ONLY | product is behind simple rules; 2.6 locked; control group |
| 14 | Recovery receipt | IMPLEMENTED BUT DISCONNECTED | page |
| 15 | Simpler product | PARTIALLY IMPLEMENTED | Stage 4 |
| 16 | One-click online demo | PARTIALLY IMPLEMENTED | runs on one computer; no host |
| 17 | Real Test Mode run | PARTIALLY IMPLEMENTED | tools ready, campaign running; then once more on `main` |

### 4.2 F, AR, DEMO, EFF and OP, one row each

**F-01 to F-50**

| ID | Intended | Status | Verified by | Active | Code | Data, API, page | Missing, depends on | Feasibility |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| F-01 | Signed webhooks, stored once | IMPLEMENTED AND TESTED | TEST | always on; needs a webhook secret | `api/routes/webhooks.py`, `services/webhook_ingestion.py` | tables `webhook_*`; API yes; no page needed | a kept Test Mode event of today's version | done, keep in regression |
| F-02 | Outbox and workers | IMPLEMENTED AND TESTED | TEST, real processes | always on | `services/outbox_dispatcher.py`, `services/payment_stream_consumer.py` | `outbox`; queue depth by API, no page | an entry point for the replay of dead letters (see P16-10) | done, keep in regression |
| F-03 | Payment state only moves forward | IMPLEMENTED AND TESTED | TEST | always on | `services/payment_projector.py` | `payment`; case page | Test Mode | done, keep in regression |
| F-04 | Versioned payment truth from evidence | IMPLEMENTED AND TESTED | TEST | always on | `services/payment_truth_service.py` | `payment_truth`; case page | Test Mode | done, keep in regression |
| F-05 | Bounded checks at Razorpay | IMPLEMENTED AND TESTED | TEST | always on with a test key | `services/payment_truth_reconciliation.py`, `domain/payments/check_schedule.py` | yes; worker metrics on a page | Test Mode | done, keep in regression |
| F-06 | Late success stops recovery | PARTIALLY IMPLEMENTED | TEST; late success SIMULATED | always on | `services/recovery_compensation_service.py`, `services/purchase_service.py` | yes; case page | an order that nobody reports stays invisible; a real late success needs live payments | NEEDS EXTERNAL PROVIDER CONFIRMATION |
| F-07 | Versioned failure reasons | PARTIALLY IMPLEMENTED | TEST | rules on; the larger table informs only shadow parts | `domain/payments/failures.py`, `integrations/razorpay/error_catalog.py` | yes; reason on the case page | the words Razorpay really sends (T-164); comes from the Test Mode run | FEASIBLE AFTER DEPENDENCIES |
| F-08 | Risk list and work queue | PARTIALLY IMPLEMENTED | TEST, browser (wording) | always on | `services/recovery_case_queue_service.py`, `services/recovery_dashboard_service.py` | API; `/` and `/cases`, at most 100 cases | priority inputs, paging, other kinds of work in one queue | FEASIBLE NOW |
| F-09 | Rail health and pause in an outage | PARTIALLY IMPLEMENTED | TEST | own detector on; an active HIGH or CRITICAL outage really blocks | `domain/incidents/detector.py`, `services/incident_persistence.py`, `services/outage_resumption.py` | `incident`; `/intelligence` shows the older view | page for source, history and restart; starts only from 20 attempts in 5 minutes, so a small shop never sees it | FEASIBLE NOW |
| F-10 | Who is affected by an outage | PARTIALLY IMPLEMENTED | TEST | on | `domain/incidents/`, `services/outage_review_service.py` | API without a page | Razorpay's bank fields not confirmed; page | FEASIBLE AFTER DEPENDENCIES |
| F-11 | Read-only evidence tools | PARTIALLY IMPLEMENTED | TEST | only when an operator asks; switch off | `services/purchase_investigation_tools.py`, `services/recovery_investigation_tools.py` | `investigation`; stored results on the case page | real provider evidence behind the older tools | FEASIBLE AFTER DEPENDENCIES |
| F-12 | Investigator that looks things up in steps | PARTIALLY IMPLEMENTED | TEST; REAL MODEL failed twice | **closed**: no gate can be passed by a setting | `services/recovery_investigator_service.py`, `services/focused_investigation.py` | yes; partly on the case page | it used no tool in pilot 2; needs another design (part 8) | NEEDS A BOUNDED PROTOTYPE |
| F-13 | Claims tied to evidence | PARTIALLY IMPLEMENTED | TEST; REAL MODEL (messages) | reader: saved answers only | `domain/customer_messages/claims.py`, `domain/purchase_investigation/` | `customer_message`; API without a page | independent messages; page | NEEDS REAL DATA OR INDEPENDENT EVALUATION |
| F-14 | Code checks the meaning of each claim | PARTIALLY IMPLEMENTED | TEST | on for every AI answer that is stored | `domain/customer_messages/claims.py`, `domain/purchase_investigation/advice.py` | stored; rejected claims not on a page | wrong conclusions from right evidence are not caught in every case | FEASIBLE AFTER DEPENDENCIES |
| F-15 | Stops and asks when it does not know | PARTIALLY IMPLEMENTED | TEST; REAL MODEL 1 of 2 | rules on | `services/customer_message_service.py`, `domain/customer_messages/ai_modes.py` | API without a page | score on unseen messages | NEEDS REAL DATA OR INDEPENDENT EVALUATION |
| F-16 | Messages within consent, and a drafter | PARTIALLY IMPLEMENTED | TEST | fixed texts on; **no drafter exists** | `services/recovery_message_executor.py`, `services/contact_permission_service.py`, `integrations/resend/recovery_email.py` | `contact_permission`; consent on the case page | the drafter itself; delivery state; a real channel for shops | FEASIBLE AFTER DEPENDENCIES |
| F-17 | Explanations from evidence | PARTIALLY IMPLEMENTED | TEST | on | `services/recovery_decision_service.py`, `services/recovery_case_detail_service.py` | API; partly on the case page | `/decisions` and `/looks` have no page | FEASIBLE NOW |
| F-18 | Only allowed steps, without coordinates | PARTIALLY IMPLEMENTED | TEST | on | `domain/recovery/intervention.py`, `services/recovery_options.py` | `recovery_decision`; API without a page | 8 of 10 steps wait, stop or ask; another method or time cannot be carried out (T-24) | FEASIBLE AFTER DEPENDENCIES |
| F-19 | Rank steps by expected net money | SHADOW ONLY | SIMULATION, TEST | off, and held out of force by the database | `services/shadow_learning.py`, `domain/strategy/`, `domain/experiments/` | `intelligence`; API without a page | EFF-04 was answered "no" for now; needs real outcomes | NEEDS REAL DATA OR INDEPENDENT EVALUATION |
| F-20 | Rule engine decides | IMPLEMENTED AND TESTED | TEST | always on | `domain/recovery/policy.py` | yes; case page | Test Mode | done, keep in regression |
| F-21 | Safety controls with versions | PARTIALLY IMPLEMENTED | TEST, browser | emergency stop on | `services/recovery_stop_service.py` | `recovery_stop`; `/safety-controls` | other limits cannot be edited with version and history | FEASIBLE NOW |
| F-22 | Approval tied to the facts | IMPLEMENTED AND TESTED | TEST, browser | always on | `services/recovery_approval_service.py` | `recovery`; `/reviews` | who decided is free text, not a proven identity | done, keep in regression |
| F-23 | Queue for people | PARTIALLY IMPLEMENTED | TEST, browser | approvals on | `services/exception_queue_service.py`, `api/routes/recovery_dashboard.py` | API; `/reviews` shows approvals only | messages, promises, late payments, exceptions have no page | FEASIBLE NOW |
| F-24 | Intent saved before each call | IMPLEMENTED AND TESTED | TEST, crash tests | always on | `services/recovery_action_executor.py` | yes; case page | Test Mode | done, keep in regression |
| F-25 | Life of a payment link | PARTIALLY IMPLEMENTED | TEST; TEST MODE only with older code, not kept | on with a test key | `integrations/razorpay/payment_links.py`, `services/link_withdrawal.py` | yes; case page | create, read, cancel, expire once in Test Mode; one link request met HTTP 429 in M1 | FEASIBLE AFTER DEPENDENCIES |
| F-26 | No second link after a crash | IMPLEMENTED AND TESTED | TEST, crash tests | always on | `services/recovery_action_executor.py` | yes | the answer to a repeated reference in Test Mode | done, keep in regression |
| F-27 | Money ledger from provider evidence | PARTIALLY IMPLEMENTED | TEST | on | `services/recovery_outcome_batch.py`, `services/payment_refund_service.py`, `services/money_difference_monitor.py` | `recovery_outcome`; `/outcomes` | T-135, T-148, T-150, T-174; **a dispute after recovery changes nothing (part 5)** | FEASIBLE NOW |
| F-28 | Receipt that shows tampering | PARTIALLY IMPLEMENTED | TEST | on | `services/recovery_receipt_builder.py`, `services/recovery_receipt_service.py` | `recovery_receipt`; API without a page | page; dispute is not in it; a shop cannot reach the check on the public entry | FEASIBLE NOW |
| F-29 | Clear rules for stopping | IMPLEMENTED AND TESTED | TEST, browser | always on | `services/recovery_limits.py` | yes; case page | Test Mode | done, keep in regression |
| F-30 | Repeatable scenario lab | PARTIALLY IMPLEMENTED | SIMULATION | command line | `app/simulation/` | own databases | 2.6 locked | NEEDS REAL DATA OR INDEPENDENT EVALUATION |
| F-31 | Fair comparison with simple rules | PARTIALLY IMPLEMENTED | SIMULATION: product is behind | command line | `app/simulation/` | `/two-futures` API without a page | 2.6, comparison after AI | NEEDS REAL DATA OR INDEPENDENT EVALUATION |
| F-32 | Comparison as a "race" on screen | NOT STARTED | none | none | none | data: `api/routes/two_futures.py` | the page | FEASIBLE AFTER DEPENDENCIES |
| F-33 | Money split without overlap | PARTIALLY IMPLEMENTED | TEST | on | `services/recovery_dashboard_service.py` | `/outcomes` | one exact split into parts on the page | FEASIBLE NOW |
| F-34 | Random stories against the safety rules | IMPLEMENTED AND TESTED | TEST | CI | `tests/test_random_event_sequences_integration.py`, `tests/test_wider_random_stories_integration.py` | none needed | disputes after recovery are not in the stories | done, keep in regression |
| F-35 | Panel for controlled faults | EXPLICITLY DEFERRED BY OWNER | none | none | none | none | `DEC-045`; the process tests cover the safety aim | FEASIBLE AFTER DEPENDENCIES |
| F-36 | Test of AI quality and attacks | PARTIALLY IMPLEMENTED | REAL MODEL, invented messages | command line | `app/evaluation/messages/`, `app/evaluation/investigations/` | command line; no page | protected messages by other people; investigator failed | NEEDS REAL DATA OR INDEPENDENT EVALUATION |
| F-37 | Results anybody can rebuild | PARTIALLY IMPLEMENTED | SIMULATION | command line | `python -m app.simulation check` | `/evaluations` is a fixed list and reads no result | page of task 2.8 | FEASIBLE NOW |
| F-38 | Guided live run in Test Mode | PARTIALLY IMPLEMENTED | TEST; older TEST MODE runs not kept | on with a test key | `services/payment_lab_live_run_service.py` | `payment_lab`; `/payment-lab`, not browser tested | a full run with today's version | FEASIBLE AFTER DEPENDENCIES |
| F-39 | Overview for the shop | PARTIALLY IMPLEMENTED | TEST, browser (wording) | on | `api/routes/recovery_dashboard.py` | `/` | all kinds of work, extra money, states | FEASIBLE AFTER DEPENDENCIES |
| F-40 | One page with the whole investigation | PARTIALLY IMPLEMENTED | browser, also 390 px | on | `web: app/cases/[caseId]/page.tsx` | yes | diagnosis, options, receipt, looks, one timeline | FEASIBLE AFTER DEPENDENCIES |
| F-41 | Page for rail health | PARTIALLY IMPLEMENTED | browser (wording) | on | `web: app/intelligence/page.tsx` | uses the older `/incidents` | `/outages` has no page; only the newest case is shown | FEASIBLE NOW |
| F-42 | Page for safety controls | PARTIALLY IMPLEMENTED | browser | on | `web: app/safety-controls/page.tsx` | yes | 15 rules are typed in by hand; AI modes, limits, budgets | FEASIBLE AFTER DEPENDENCIES |
| F-43 | Page for outcomes | PARTIALLY IMPLEMENTED | browser | on | `web: components/outcome-ledger.tsx` | yes | **wrong words for the original-order way (part 7)**; extra money | FEASIBLE NOW |
| F-44 | Page that checks a receipt | IMPLEMENTED BUT DISCONNECTED | TEST (backend) | API on | `api/routes/recovery_receipts.py` | API without a page | the page and a tamper demo | FEASIBLE NOW |
| F-45 | Replay of a verified run | PARTIALLY IMPLEMENTED | none for today's version | only inside a started run | `api/routes/payment_lab_status.py`, `web: components/live-recovery-command.tsx` | API `/replays/latest` | no saved run of today's version; not on the start screen | FEASIBLE AFTER DEPENDENCIES |
| F-46 | Protected access | PARTIALLY IMPLEMENTED | TEST, browser | on | `api/reviewer_access.py`, `web: lib/operator-proxy.ts` | `/access` | one shared code, no person, no roles; limits are lost at a restart | ARCHITECTURAL CHANGE REQUIRED |
| F-47 | Health, tracing, clean logs | PARTIALLY IMPLEMENTED | TEST | on | `api/routes/health.py`, `services/operational_queue_service.py` | API; workers on a page, queues not | no request ID, no global log filter, no alarms | FEASIBLE NOW |
| F-48 | Starts from a fresh clone | PARTIALLY IMPLEMENTED | TEST, CI on Linux | on | `compose.app.yaml`, `compose.demo.yaml` | README | a person from outside; matrix row is behind the code | FEASIBLE NOW |
| F-49 | Protected hosted demo | NOT STARTED | none | none | none | none | host, HTTPS, security, `DEC-029` | FEASIBLE AFTER DEPENDENCIES |
| F-50 | README, video, submission | PARTIALLY IMPLEMENTED | none | none | `README.md` | none | video, threat model, package, release gate | FEASIBLE AFTER DEPENDENCIES |

**AR-01 to AR-21**

| ID | Intended | Status | Verified by | Active | Code | Data, API, page | Missing, depends on | Feasibility |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| AR-01 | Recovery on the original order | DISABLED BY DEFAULT | TEST, real processes; TEST MODE: same-order proof only, 2 orders | off; one shop; 24 h wait stays | `services/original_order_service.py`, `services/shop_delivery_service.py`, `api/routes/pay_addresses.py` | `original_order`; `/r/[page]` | real delivery by a shop (T-162), rest of M1, rules 1 and 2, 20 purchases | FEASIBLE AFTER DEPENDENCIES |
| AR-02 | Diagnosis from Razorpay's fields | SHADOW ONLY | TEST; model never asked | off | `services/payment_diagnosis_service.py`, `services/shadow_diagnosis.py` | `failure_diagnoses`; API, no page | no plan reads it; cases of another author (T-160) | FEASIBLE AFTER DEPENDENCIES |
| AR-03 | AI strategist in the decision path | SHADOW ONLY | TEST with a stand-in; SIMULATION | closed | `services/recovery_strategy_service.py`, `services/decision_intelligence.py` | stored; no page | never asked a model; two possible steps are missing; EFF-03 | NEEDS A BOUNDED PROTOTYPE |
| AR-04 | Expected value | SHADOW ONLY | SIMULATION | off | `app/simulation/commercial/value.py`, `services/shadow_learning.py` | stored, `NOT_CALIBRATED` | real outcomes | NEEDS REAL DATA OR INDEPENDENT EVALUATION |
| AR-05 | Simulation that reacts | SIMULATED ONLY | SIMULATION, small run and one larger comparison | command line | `app/simulation/commercial/` | none | review; its world is assumed, not observed | NEEDS REAL DATA OR INDEPENDENT EVALUATION |
| AR-06 | Fewer needless reviews | SHADOW ONLY | TEST; effect not measured | off | `domain/exceptions/rules.py`, `services/exception_queue_service.py` | API without a page | EFF-05 not run by decision (`DEC-275`) | INSUFFICIENT EVIDENCE |
| AR-07 | Less waiting | BLOCKED | TEST: the refusal only | refused | `core/config.py` (`original_order_early_opening_enabled`) | none | no-go (`DEC-309`); needs Razorpay's written answer | CURRENTLY UNSAFE |
| AR-08 | Abandoned checkout | DISABLED BY DEFAULT | TEST | off | `services/abandoned_checkout_service.py`, `domain/abandoned/rules.py` | list by API, no page | own kind of case, message rule, comparison | FEASIBLE AFTER DEPENDENCIES |
| AR-09 | Razorpay's downtime notices | DISABLED BY DEFAULT | TEST, made-up notices | two switches off; regular reads refused | `services/payment_outage_notices.py`, `services/provider_downtime_service.py` | yes; API, no page | one real notice from the simulator of the Dashboard | FEASIBLE AFTER DEPENDENCIES |
| AR-10 | Results to and endings from the shop | DISABLED BY DEFAULT | TEST, real processes | only with the original-order switch | `services/shop_delivery_service.py`, `services/purchase_ending_service.py` | `purchase_ending`, `merchant_deliveries`; late payments without a page | **no result on the general link way; dispute and part refund after success (part 5)** | FEASIBLE NOW |
| AR-11 | Extra money against a control group | SHADOW ONLY | SIMULATION; TEST | off | `domain/experiments/`, `services/commercial_measurement_service.py` | `intelligence`; API without a page | control group in force; real customers | NEEDS REAL DATA OR INDEPENDENT EVALUATION |
| AR-12 | A shop connected end to end | PARTIALLY IMPLEMENTED | TEST, 8 of 8 rows, simulated Razorpay | one shop by environment settings | `apps/sample-shop/shop.py`, `services/shop_identity_service.py` | no onboarding page or API | Test Mode; a stranger; more than one shop | ARCHITECTURAL CHANGE REQUIRED |
| AR-13 | "May I collect?" for other agents | DISABLED BY DEFAULT | TEST; SIMULATION 3 of 5 criteria missed, twice | two switches off | `api/routes/collect_guard.py`, `app/api/guard_mcp.py`, `services/collect_guard_service.py` | `guard_query`; API and MCP, no page | unknown orders; T-125 | INSUFFICIENT EVIDENCE |
| AR-14 | Promise to pay | DISABLED BY DEFAULT | TEST; date rules missed on unseen messages | off; a person confirms each day | `services/payment_promise_service.py`, `api/routes/promises.py` | `payment_promise`; API, **no page for the person who must decide** | independent messages (T-84, T-87, T-123) | NEEDS REAL DATA OR INDEPENDENT EVALUATION |
| AR-15 | Test from webhook to ledger | IMPLEMENTED AND TESTED | TEST, real processes in CI | CI | `tests/test_whole_way_integration.py` | none needed | Test Mode | done, keep in regression |
| AR-16 | Notice about a waiting approval | DISABLED BY DEFAULT | TEST with a stand-in mail server | off; default way is "simulated" | `services/approval_notice_service.py`, `integrations/resend/approval_notices.py` | `approval_notice`; **its link has no page** | page, sender, one receiver | FEASIBLE AFTER DEPENDENCIES |
| AR-17 | Four modes for each AI part | PARTIALLY IMPLEMENTED | TEST | off; `assist` and `live` closed in code | `services/customer_message_ai_modes.py`, `services/ai_part_runtime.py` | API without a page | a recorded gate, a budget, the page | NEEDS REAL DATA OR INDEPENDENT EVALUATION |
| AR-18 | Leak brief | NOT STARTED | none | none | none | none | after diagnosis | NEEDS A BOUNDED PROTOTYPE |
| AR-19 | Containers, one process for all workers | PARTIALLY IMPLEMENTED | TEST, CI | on | `compose.app.yaml`, `app/workers/all_workers.py` | none needed | a stranger; a host | FEASIBLE NOW |
| AR-20 | Shop name and order number in every text | PARTIALLY IMPLEMENTED | TEST for the page | on | `services/recovery_action_executor.py`, `services/shop_order_numbers.py` | page right | link text still says "ReclaimRail recovery for payment pay_…" (T-38); mail of the lab | FEASIBLE NOW |
| AR-21 | Link check follows its settings | IMPLEMENTED AND TESTED | TEST | always on | `app/workers/recovery_outcome_worker.py` | none needed | a faster pace is the owner's choice | done, keep in regression |

**DEMO-01 to DEMO-12**

| ID | Intended | Status | Verified by | Active | Code | Data, API, page | Missing, depends on | Feasibility |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| DEMO-01 | Real failure becomes a case | BLOCKED | TEST | waits for the Test Mode run | `studies/test_mode_run/` | case page | the run | FEASIBLE AFTER DEPENDENCIES |
| DEMO-02 | Investigation with checked claims | PARTIALLY IMPLEMENTED | TEST | rules only | see F-11 to F-18 | case page, partly | model gate or an honest rule fallback on the page | FEASIBLE AFTER DEPENDENCIES |
| DEMO-03 | Policy and approval of the same case | PARTIALLY IMPLEMENTED | TEST, browser | on | see F-20 to F-23 | `/reviews` | same case in Test Mode | FEASIBLE AFTER DEPENDENCIES |
| DEMO-04 | Official link, paid | BLOCKED | TEST | waits for the run | see F-24 to F-26 | case page | the run | FEASIBLE AFTER DEPENDENCIES |
| DEMO-05 | Exactly one counted outcome | BLOCKED | TEST | waits for the run | see F-27 | `/outcomes` | the run | FEASIBLE AFTER DEPENDENCIES |
| DEMO-06 | One case safely blocked | BLOCKED | TEST | waits for the run | see F-29 | case page | the run | FEASIBLE AFTER DEPENDENCIES |
| DEMO-07 | Five clear pages | PARTIALLY IMPLEMENTED | browser, partly | on | `web: app/` | yes | all states, sizes, inspected pictures | FEASIBLE AFTER DEPENDENCIES |
| DEMO-08 | Rules against AI, same information | PARTIALLY IMPLEMENTED | REAL MODEL and SIMULATION files exist | no page | `app/evaluation/`, `app/simulation/` | `/evaluations` shows neither old nor new totals | the page; an AI arm with money effect | FEASIBLE AFTER DEPENDENCIES |
| DEMO-09 | AI names the cause | SHADOW ONLY | rules 24 of 24 TEST; model never asked | off | see AR-02 | stored, no page | independent cases, a gate | NEEDS REAL DATA OR INDEPENDENT EVALUATION |
| DEMO-10 | Step fits the cause | SHADOW ONLY | TEST | off | see AR-03 | stored, no page | diagnosis in the plan; EFF-03 | NEEDS REAL DATA OR INDEPENDENT EVALUATION |
| DEMO-11 | Prepared message that is not sent | NOT STARTED | fixed texts only | none | none | none | drafter with a check; optional | NEEDS A BOUNDED PROTOTYPE |
| DEMO-12 | Receipt check before release | IMPLEMENTED BUT DISCONNECTED | TEST (backend) | API on | see F-28, F-44 | no page | page | FEASIBLE NOW |

**EFF-01 to EFF-10.** Gates, not features

| ID | Intended | Status | Verified by | Active | Code | Data, API, page | Missing, depends on | Feasibility |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| EFF-01 | Diagnosis without a message | PARTIALLY IMPLEMENTED | TEST: 24 of 24, same author as the rules | gate | `benchmarks/diagnosis/` | none | cases of another author; AI part | NEEDS REAL DATA OR INDEPENDENT EVALUATION |
| EFF-02 | Investigator adds something | PARTIALLY IMPLEMENTED | REAL MODEL: failed twice, 1 of 6 | gate | `app/evaluation/investigations/` | none | another design, then a new declared test | NEEDS A BOUNDED PROTOTYPE |
| EFF-03 | Better step and time | SIMULATED ONLY | SIMULATION: not met, Rs +165 a set, −405 to +736 | gate | `app/simulation/commercial/` | none | approval; real outcomes | NEEDS REAL DATA OR INDEPENDENT EVALUATION |
| EFF-04 | Can expected value rank? | SIMULATED ONLY | SIMULATION: "no" for now | gate | same | none | EFF-03 | NEEDS REAL DATA OR INDEPENDENT EVALUATION |
| EFF-05 | Fewer reviews | BLOCKED | declared, not run | gate | `studies/exception_approvals/` | none | closed by `DEC-275`; a new design needs a new decision | INSUFFICIENT EVIDENCE |
| EFF-06 | Less waiting | BLOCKED | step 1 has no evidence | gate | none | none | Razorpay's answer | NEEDS EXTERNAL PROVIDER CONFIRMATION |
| EFF-07 | What AI adds each day | NOT STARTED | 0 shown | gate | none | none | AI in use, then unseen cases | NEEDS REAL DATA OR INDEPENDENT EVALUATION |
| EFF-08 | More income for the shop | SIMULATED ONLY | SIMULATION: not met, Rs −12,436 a set against simple rules, −27,405 to +2,533; +24,020 against nothing | gate | `app/simulation/` | none | real control group | NEEDS REAL DATA OR INDEPENDENT EVALUATION |
| EFF-09 | A shop end to end | PARTIALLY IMPLEMENTED | TEST: 8 of 8 rows | gate | `apps/sample-shop/` | yes | Test Mode; a stranger | FEASIBLE AFTER DEPENDENCIES |
| EFF-10 | Each outcome leads to a new look | PARTIALLY IMPLEMENTED | TEST | gate | `services/decision_intelligence.py` | API without a page | dispute after success | FEASIBLE NOW |

**OP-01 to OP-12**

| ID | Intended | Status | Verified by | Active | Code | Data, API, page | Missing, depends on | Feasibility |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| OP-01 | Safe resume | DISABLED BY DEFAULT | see AR-01 | off | see AR-01 | yes | see AR-01 | FEASIBLE AFTER DEPENDENCIES |
| OP-02 | Status before a request | BLOCKED | none | none | `services/` none | none | a message rule (RR-10); research found no proven gain | NEEDS REAL DATA OR INDEPENDENT EVALUATION |
| OP-03 | May I collect? | DISABLED BY DEFAULT | see AR-13 | off | see AR-13 | yes | see AR-13 | INSUFFICIENT EVIDENCE |
| OP-04 | Extra money | SHADOW ONLY | see AR-11 | off | see AR-11 | yes | see AR-11 | NEEDS REAL DATA OR INDEPENDENT EVALUATION |
| OP-05 | Promise to pay | DISABLED BY DEFAULT | see AR-14 | off | see AR-14 | yes | see AR-14 | NEEDS REAL DATA OR INDEPENDENT EVALUATION |
| OP-06 | Warn before authorised money returns | NOT STARTED | none | optional | none | none | manual capture; end of the window was never observed | NEEDS A BOUNDED PROTOTYPE |
| OP-07 | Check of a shop's connection | NOT STARTED | none | optional | parts in `studies/test_mode_run/preflight.py` | none | own page and seeded faults | FEASIBLE NOW |
| OP-08 | Do-not-contact list | EXPLICITLY DEFERRED BY OWNER | none | none | stops for a person exist | none | privacy design | ARCHITECTURAL CHANGE REQUIRED |
| OP-09 | B2B receivables | EXPLICITLY DEFERRED BY OWNER | none | none | none | none | invoices, due dates, other consent | ARCHITECTURAL CHANGE REQUIRED |
| OP-10 | Subscriptions | EXPLICITLY DEFERRED BY OWNER | none | none | none | none | Razorpay retries these itself | ARCHITECTURAL CHANGE REQUIRED |
| OP-11 | Voice in Hinglish | EXPLICITLY DEFERRED BY OWNER | none | none | none | none | telephone rules, recordings | INSUFFICIENT EVIDENCE |
| OP-12 | Second payment provider | EXPLICITLY DEFERRED BY OWNER | none | interface only | `integrations/razorpay/` | none | second adapter and its truth rules | ARCHITECTURAL CHANGE REQUIRED |

### 4.3 Requirements of the older phases, Gates and orders (P14 to P23, P17B, REG, BASE, G)

Grouped where every member has the same state.

| ID | Intended | Status | Verified by, and gap |
| --- | --- | --- | --- |
| P14-01 to P14-07 | contracts and safety rules | IMPLEMENTED AND TESTED | TEST. Seven classes of `domain/recovery/contracts.py` are used by no product code |
| P15-01 to P15-12 | evidence and versioned truth | IMPLEMENTED AND TESTED | TEST |
| P16-01 to P16-09 | webhooks, order, retry, dead letters | IMPLEMENTED AND TESTED | TEST |
| P16-10 | an operator replays one dead letter, with a reason | IMPLEMENTED BUT DISCONNECTED | **Recorded as complete in the archive.** `services/payment_event_replay.py:25` is tested, but no address, worker or script calls it |
| P16-11 to P16-17 | locks, backoff, breaker, heartbeat | IMPLEMENTED AND TESTED | TEST |
| P17-01 to P17-05 | tools, session, hypotheses, budgets | PARTIALLY IMPLEMENTED | TEST; closed in the product |
| P17-06 to P17-12 | answer format, prompt, fallback, privacy | PARTIALLY IMPLEMENTED | TEST; the real model used no tool in pilot 2 |
| P17-13 to P17-16 | repeat, outdated, page, shadow | PARTIALLY IMPLEMENTED | TEST; page partly |
| P17B-01 to -06, -12, -14, -16, -17 | preparation and safe limits of the model tests | IMPLEMENTED AND TESTED | TEST and REAL MODEL smoke |
| P17B-07 to -11, -13, -15, -18 to -24 | quality thresholds and choice of a model | PARTIALLY IMPLEMENTED | thresholds never met or never completed; moved to Stage 3 |
| P18-01 to P18-04 | claims checked by code | PARTIALLY IMPLEMENTED | TEST; independent proof missing |
| P18-05, P18-06 | confidence in parts, honest calibration | PARTIALLY IMPLEMENTED | values are labelled `NOT_CALIBRATED`; no calibration |
| P18-07 to P18-09 | step without coordinates, trusted data, allowed list | PARTIALLY IMPLEMENTED | TEST; missing steps T-24 |
| P18-10 | rank by money | SHADOW ONLY | see F-19 |
| P18-11 | alternatives that were not chosen | PARTIALLY IMPLEMENTED | stored; not on a page |
| P18-12 | where a ranking comes from | SHADOW ONLY | stored |
| P19-01 to P19-03, P19-05 to P19-08, P19-10 | policy and approval | IMPLEMENTED AND TESTED | TEST |
| P19-04 | expiry and identity of the approver | PARTIALLY IMPLEMENTED | expiry works. Identity: `reviewer_id` is free text (`api/routes/recovery_approvals.py:73`) |
| P19-09 | two people for risky steps | EXPLICITLY DEFERRED BY OWNER | `DEC-045` |
| P20-01 to P20-10 | durable provider calls and attribution | IMPLEMENTED AND TESTED | TEST with a simulated Razorpay; one real run missing |
| P21-01 to P21-03 | trusted and untrusted text, strict tools | PARTIALLY IMPLEMENTED | built and tested with other rows (F-11, F-18); the gate itself was never accepted |
| P21-04 | secrets and personal data removed | PARTIALLY IMPLEMENTED | messages and AI input yes; no global log filter |
| P21-05, P21-06 | model and provider failures | PARTIALLY IMPLEMENTED | many cases tested; no complete table accepted |
| P21-07, P21-08 | receipt chain and check | IMPLEMENTED BUT DISCONNECTED | TEST; no page, and no way in on the public entry |
| P21-09 | record of security events | PARTIALLY IMPLEMENTED | refused Razorpay webhooks only; not bad shop signatures, tokens or logins |
| P21-10 | monitor that stops recovery | IMPLEMENTED AND TESTED | TEST |
| P21-11 | how long data is kept | PARTIALLY IMPLEMENTED | message text 30 days; raw events for ever (T-166) |
| P22-01 | link to one case | IMPLEMENTED AND TESTED | browser |
| P22-02 | label Test Mode, replay, simulation | PARTIALLY IMPLEMENTED | general label; `evidence_kind` of the API is not used |
| P22-03 | times from the backend | PARTIALLY IMPLEMENTED | clocks count on in the browser |
| P22-04 | technical proof to open | PARTIALLY IMPLEMENTED | partly |
| P22-05 | why not another step | PARTIALLY IMPLEMENTED | if stored; no scores |
| P22-06 | outdated state | PARTIALLY IMPLEMENTED | cancelled approvals only |
| P22-07 | keyboard and accessibility | PARTIALLY IMPLEMENTED | focus styles; no test |
| P22-08 | screen sizes | PARTIALLY IMPLEMENTED | 390 px only; 1024, 1440, 1920 open |
| P22-09 | loading, empty, error | PARTIALLY IMPLEMENTED | uneven |
| P22-10 | receipt check page | NOT STARTED | no page |
| P23-01, P23-02 | frozen scenarios, kinds kept apart | PARTIALLY IMPLEMENTED | SIMULATION; 2.6 locked |
| P23-03 | four approaches, one of them one AI call, one the tool investigator | PARTIALLY IMPLEMENTED | **changed:** four approaches without AI (`DEC-059`, roadmap 2.3). The AI ones are to follow in the comparison after AI, which is open |
| P23-04, P23-05 | result of each case, honest report | PARTIALLY IMPLEMENTED | SIMULATION; page missing |
| P23-06 | six demonstration stories | IMPLEMENTED AND TESTED | TEST: `studies/hero_scenarios/` |
| P23-07 | one command checks the environment | PARTIALLY IMPLEMENTED | start checks; no own command |
| P23-08 | reset and example data | IMPLEMENTED AND TESTED | CI plays the demo three times |
| P23-09 | README and architecture | PARTIALLY IMPLEMENTED | `docs/architecture.md` still describes a Gemini planner |
| P23-10 | threat model, limits, method | PARTIALLY IMPLEMENTED | limits and method yes; no threat model |
| P23-11 | pitch and backup | NOT STARTED | no video |
| P23-12 | release gate | NOT STARTED | none |
| REG-01 to REG-12 | orders reported by the shop | IMPLEMENTED AND TESTED | TEST |
| BASE-01 to -07, -10 to -12, -14 | base of the project | IMPLEMENTED AND TESTED | recorded evidence |
| BASE-08, BASE-09, BASE-13 | browser, documents, real case on a page | PARTIALLY IMPLEMENTED | open parts |
| G1-01 to -06, -08, -10 to -12 | Gate 1 | IMPLEMENTED AND TESTED | recorded evidence |
| G1-07, G1-09 | event and case from Razorpay itself | BLOCKED | wait for the Test Mode run |
| G1A-01 to G1A-08, G2-01 to G2-10 | Gates 1A and 2 | IMPLEMENTED AND TESTED | closed |

### 4.4 R01 to R20, the completion plan of 30 August 2026

Today's documents do not refer to these numbers. Three have no successor.

| ID | Intended | Status | Successor today | Gap |
| --- | --- | --- | --- | --- |
| R01 | live steps only from backend evidence | PARTIALLY IMPLEMENTED | F-38 | no browser test of a run |
| R02 | clear live experience | PARTIALLY IMPLEMENTED | F-38, P22 | F-38 |
| R03 | full AI trace is understandable | PARTIALLY IMPLEMENTED | F-40 | citations are only counted; better panel waits on a branch |
| R04 | rules are visible and decide | PARTIALLY IMPLEMENTED | F-20, F-42 | typed-in rule text |
| R05 | own amount | PARTIALLY IMPLEMENTED | F-38 | TEST; not seen again at Razorpay |
| R06 | real e-mail with consent | PARTIALLY IMPLEMENTED | F-16, T-162 | lab only, one inbox |
| R07 | real SMS with consent | UNKNOWN | **none** | calls exist through Razorpay's `notify_by`; never proved, never mentioned again |
| R08 | queued, accepted, delivered, failed, unknown | PARTIALLY IMPLEMENTED | **none** | only "accepted" and "unknown"; delivered and bounced do not exist |
| R09 | real times of each phase | PARTIALLY IMPLEMENTED | P22-03 | partly |
| R10 | approvals are checked again | IMPLEMENTED AND TESTED | F-22 | TEST |
| R11 | outage visible in recovery | PARTIALLY IMPLEMENTED | F-09, F-41 | page is older than the backend |
| R12 | late success shown | SIMULATED ONLY | F-06, M14 | cannot be made in Test Mode |
| R13 | message and link evidence is clear | PARTIALLY IMPLEMENTED | **none** | no receiver (masked), channel, provider number and state in one place |
| R14 | all views agree | PARTIALLY IMPLEMENTED | F-39 to F-44 | F-43 has wrong words |
| R15 | batch result can be repeated | SIMULATED ONLY | F-30, F-37 | SIMULATION |
| R16 | AI against a baseline | PARTIALLY IMPLEMENTED | F-36 | failed for the investigator; good for messages |
| R17 | health of workers and connections | PARTIALLY IMPLEMENTED | F-47 | queues have no page |
| R18 | accessibility and sizes | PARTIALLY IMPLEMENTED | P22-07, P22-08 | open |
| R19 | submission package | PARTIALLY IMPLEMENTED | F-50 | open |
| R20 | regression and release discipline | PARTIALLY IMPLEMENTED | P23-12 | CI strong; no fresh Test Mode run |

### 4.5 RR-01 to RR-18, your improvement list

| ID | Main successor | State |
| --- | --- | --- |
| RR-01 financial AI | F-11 to F-15, EFF-02 | built, not effective; failed twice |
| RR-02 diagnosis | AR-02, EFF-01 | shadow |
| RR-03 strategy | AR-03, AR-04, EFF-03 | shadow; not met |
| RR-04, RR-09 manual work, option B | AR-06, EFF-05 | open; test not run by decision |
| RR-05 24-hour wait | AR-07, EFF-06 | no-go for now |
| RR-06 language pauses | AR-14, EFF-07 | shadow; independent messages missing |
| RR-07 outages | AR-09 | built; effect not measured |
| RR-08 closed loop | EFF-10 | mostly tested; dispute after success missing |
| RR-10 message during the wait | OP-02 | only proposed; no message rule |
| RR-11 original order | AR-01 | built, off |
| RR-12 income | AR-11, EFF-08 | not met |
| RR-13 shop integration | AR-10, AR-12, EFF-09 | tested; Test Mode and a stranger open |
| RR-14 way in for messages | AR-14 | backend built; no page, no e-mail intake |
| RR-15 receipts, two futures | F-28, F-44 | backend only |
| RR-16 product experience | F-39 to F-44 | Stage 4, not started |
| RR-17 Test Mode, hosting, submission | F-38, F-45 to F-50 | open |
| RR-18 evidence kept | BASE-09 | followed |

## 5. Milestones, stages and phases

| Milestone | Status | To finish it |
| --- | --- | --- |
| M0 are submissions open | BLOCKED, owner | one question to Razorpay |
| M1 same-order proof | PARTIALLY IMPLEMENTED, TEST MODE | delayed look; order behind a link (HTTP 429) |
| M2 reacting simulation | SIMULATED ONLY | your review |
| M3 original order | DISABLED BY DEFAULT | real delivery; rules 1 and 2; Test Mode |
| M4 diagnosis | SHADOW ONLY | independent cases; connection to the plan |
| M5 strategist and value | SHADOW ONLY | design of part 8, gate, budget |
| M6 messages and promises | DISABLED BY DEFAULT | messages by other people; page |
| M7 people only for exceptions | SHADOW ONLY | new evidence design, because EFF-05 is closed |
| M8 abandoned checkout | DISABLED BY DEFAULT | today only a list: case, message rule, comparison |
| M9 control group | SHADOW ONLY | rule for joined purchases, then real orders |
| M10 results to the shop | DISABLED BY DEFAULT | link way, dispute, part refund |
| M11 downtime notices | DISABLED BY DEFAULT | one real notice from the simulator |
| M12 guard for agents | DISABLED BY DEFAULT | unknown orders; 3 of 5 criteria missed |
| M13 pages | NOT STARTED as a milestone | part 10 |
| M14 full run, hosting, submission | PARTIALLY IMPLEMENTED | tools only |

| Stage | State |
| --- | --- |
| 0 Reconciliation | done, except files on your computer |
| 1 Safe core | done with a simulated Razorpay |
| 2 Proof | 2.0 to 2.5 done; 2.6 locked; 2.7 prepared; 2.8 and 2.9 not started |
| 3 AI | large parts built; acceptance open |
| 4 Experience, 5 Real run, 6 Submission | not started as stages; parts exist |

| Phases | State in the repository's words |
| --- | --- |
| 1 to 5, 14 to 16 | VERIFIED. Correction needed: P16-10 cannot be started |
| 6 to 13 | PARTIAL: mostly fresh browser and Test Mode proof is missing |
| 17A, 17B | PARTIAL: quality thresholds never reached |
| 18 to 20 | PARTIAL: real provider run, confidence, two-person approval (deferred) |
| 21 | PARTIAL: retention, security events, clean logs, access |
| 22 | PARTIAL: no gate passed |
| 23 | PARTIAL: final benchmark, page, video, threat model |

## 6. The main journeys through the code

From reading the code. Each step that is called "tested" has tests with a simulated Razorpay.

| # | Journey | Works until | Where it breaks or stops |
| --- | --- | --- | --- |
| J1 | Payment fails → truth → case | webhook `api/routes/webhooks.py:121` → outbox → Redis → `services/payment_webhook_processor.py:103` → `services/payment_projector.py:414` → truth | **With normal settings no case opens** (`core/config.py:236`, `:243`). Intended, but a demonstration must say which switch it uses. Only the Payment Lab opens cases by default |
| J2 | Case → link → message → paid → ledger | plan `domain/recovery/planner.py:263` → policy → approval → `services/recovery_action_executor.py:1559` → message → `services/recovery_outcome_reconciler.py:537` → ledger | delivery is unknown after "accepted". **No result to the shop:** the sender needs the original-order switch (`workers/recovery_message_worker.py:174`, `:246`), and that excludes general intake (`core/config.py:756`) |
| J3 | Case → original order → shop letter → paid → receipt → result | `services/original_order_service.py:250` → `services/shop_delivery_service.py:170` → `/r/[page]` → `services/original_order_credit.py:94` → ledger, receipt and signed result | off; one shop; the sample shop writes to a test folder. A shop on the public entry cannot check its receipt: the address is mounted in `main.py:94` and not in `webhook_main.py` |
| J4 | Unclear failure → 24 h → person | hold `domain/payments/failures.py:56` → `services/recovery_approval_service.py:155` → `/reviews` | nobody is told. The notice is off, and the link in it leads to no page |
| J5 | Late success, second payment | `services/recovery_compensation_service.py:542` cancels the link; doubles are flagged (`services/purchase_service.py:89`) | no automatic refund, by design. Late payments after an ended purchase have no page |
| J6 | Refund | `services/payment_refund_service.py:96` → ledger and receipt | a part refund still tells the shop "recovered", without a remark; lost refund events (T-135) |
| J7 | Dispute | before payment: case to a person, page closed, message stopped (`services/recovery_limits.py:368`) | **after recovery:** `_what_happened` (`services/shop_delivery_service.py:848`) does not read disputes in the "recovered" branch; ledger and receipt do not either |
| J8 | Customer writes → stop, paid, dispute, promise | signed entry `api/routes/customer_messages.py` → rules in the same request → stop or pause | a person must read it, and **there is no page**. The customer gets no answer. The pay page has no message box and no stop link |
| J9 | Promise → day → new look | `services/payment_promise_service.py` | off; a person must confirm by API |
| J10 | Outage → pause → restart in steps | own detector really blocks by default | needs 20 attempts in 5 minutes; Razorpay's notices are behind two switches |
| J11 | Diagnosis → plan | stored before each plan | the plan does not read it. It reaches a customer only as one of two fixed sentences, off |
| J12 | Outcome → learning → next choice | stored in the shadow | the code and the database forbid any effect (`services/shadow_learning.py:491`) |
| J13 | Left checkout → case | a list | nothing follows |
| J14 | Other agent → guard → answer | REST and MCP, part of the webhook service | off, also in the demo; no page |
| J15 | Dead event → replay | counted in the queue view | **no way to start it** |
| J16 | New shop → connected | keys in an environment file | one shop, one Razorpay account; no page, no API, no table for shops |

### Built and tested, but never called by the product

| Code | Today | Wanted by |
| --- | --- | --- |
| `services/payment_event_replay.py` | no caller | P16-10. Connect it |
| `domain/purchase_investigation/claim_links.py`, `link_records.py`, `message_step.py`, `past_way.py`, `services/message_payment_links.py` | no caller on `main` | F-13, F-14. **Pull request 86 and P5 connect most of it. Do not build it again** |
| `integrations/mistral/evidence_investigator.py`, the Gemini investigator and planner factories | no caller | P17B. Keep as history or remove by decision |
| seven classes in `domain/recovery/contracts.py` | no caller | P14 |
| `StepByStepReader` in `services/customer_message_readers.py` | evaluation only | failed in the test; stays out |

**One thing to close:** `workers/payment_lab_recovery_worker.py:86` sets the Gemini planner to `None` by hand. It does not stand behind the gates of the other AI parts. Changing that one line would let it send. It should go through the same gate.

### API addresses without a web page

Customer messages (list and decide), promises, possible stops, missed stops, AI modes, approval notices, outages and holds, receipts and their check, two futures, left checkouts, late payments, exceptions, commercial measurement, decision report, money check, decisions and looks of a case, queues.

### The frozen clone against `main`

`7d96f44` → `873c38a`: pull requests 71 to 85, 179 files, 26,185 new lines, four migrations (`b6e1d84f27a9`, `e4a91c7d52b8`, `a7d3e95b14c6`, `c5b8f20d61ae`) and three new switches, all off.

**The campaign proves `7d96f44`, not `main`.** After it, these must be checked together again:

1. the upgrade of a database that holds real campaign data, through four migrations, and `d9e2a47b60c3` if 86 is merged;
2. an answer of Razorpay that cannot be stored (T-184);
3. hints, and the sentence of the newest failure, on the real page;
4. counting of outage holds;
5. one clear failure, one unclear failure, one link, one refund, one late success in the order of section 5 of the runbook;
6. every package of Phase 1 below.

### Open work of other sessions, not repeated here

| Work | State | Meaning for the plan |
| --- | --- | --- |
| [86](https://github.com/dhanushgowdars/ReclaimRail/pull/86), P3 and P4: tables and blind answers for the message reader | draft; merges cleanly into `main` today; its checks were still running | first place in the migration order |
| `claude/p5-shadow-report`, P5: report of the shadow | no pull request; builds on 86; merges cleanly with 86. Directly into `main` it conflicts in `PROGRESS.md` only | after 86 |
| Test Mode campaign | Local, on `7d96f44` | do not touch that clone |

## 7. Requirement drift

"Without approval" means: I found no decision. It does not mean bad intent.

| What | Original | Today | Approved? | Keep the aim by |
| --- | --- | --- | --- | --- |
| R07 real SMS | consented SMS with evidence | never mentioned again | **without approval** | Razorpay's own link notification in Test Mode first |
| R08 delivery states | five different states | "accepted" and "unknown" | **without approval** | package A5 |
| R13 message record | who, channel, number, state, expiry | spread or missing | **without approval** | A5 and D3 |
| P16-10 replay | operator, reason | cannot be started, recorded as complete | **marked complete too early** | A4 |
| F-43 words for money | correct way of payment | a payment on our original-order page is called "Payment link paid" (`outcome-ledger.tsx:317`) and "without the recovery link" (`purchase-safety.tsx:16`) | **defect** | D1, soon |
| AR-16 notice | link opens the approval | link has no page | **gap**, not named in the matrix | D2 |
| P19-04 identity | who approved | free text | **marked as passed too widely** | A4 |
| F-16 AI drafter | drafts a message | fixed texts | drift; no decision found | B6 |
| F-12 investigator | adds findings | rules; AI closed | decided after failed tests (`DEC-310`, `DEC-311`) | B3 |
| F-19, AR-03 | ranks by money | shadow | decided; gate not met | B5, C2 |
| M8 left checkout | own case and contact | a list | partly decided | A7 |
| P23-03 four approaches | two with AI | none with AI yet | decided (`DEC-059`), AI later | C3 |
| Judge experience: countdown, follow live, replay at the start, method opens first | promised in the contract | missing | contract never withdrawn | D5 |
| Eight pages (`DEC-198`) or five (Stage 4) | both are written | contradiction | **your choice** | keep the eight, they include the five |
| `backup/local-latest`, seven commits | better evidence panel for the AI trace | never merged | named, not done | D3 |
| F-35, P19-09, OP-08 to OP-12 | part of the vision | deferred | **decided by you** | stay visible in part 8 |

**Wording that is behind the code:** matrix row DEMO-08 says the page shows old totals; it now shows a fixed list of scenarios. F-45 says "none"; a small replay exists. `docs/architecture.md` still describes a Gemini planner and correlation IDs that do not exist. `PROGRESS.md` names 85 as the next task; it is merged. Session A should correct these.

**Kept on purpose:** both failed investigator tests, the missed criteria of the guard and the promises, the loss against simple rules, the 24 hours. Nothing in this report lowers a threshold or a safeguard.

## 8. Feasibility of every major capability

Five checks each: **Tech** (fits the system, provider, cost), **Way** (the whole journey), **Value** (for whom, better than a reminder?), **AI**, **Safe**. Sources stand in part 14.

### 8.1 Recovery on the original order (AR-01, F-25, feature 1)
**FEASIBLE AFTER DEPENDENCIES**
- **Tech:** built. Razorpay's Orders API groups several payments on one order. Two orders in Test Mode confirmed a later payment with another method.
- **Way:** complete in tests, see J3. Missing: a letter that reaches a real inbox (T-162), and the receipt check on the public entry.
- **Value:** the strongest difference to a reminder or a new link. A second payment on the same order is documented to be returned by Razorpay. Not proven: that more customers finish.
- **AI:** not needed.
- **Safe:** the browser is never proof. Rules 1 and 2 stay off until you decide.
- **Show it:** fail, open, pay with another method, one sale in the ledger, signed result at the shop.

### 8.2 Payment links (F-25, F-24, F-26)
**FEASIBLE AFTER DEPENDENCIES** (Test Mode run)
- **Tech:** built. Razorpay allows 30 links per business in Test Mode, so a batch must be small. Reminders by Razorpay are on by default for links made by API; our code switches them off (`integrations/razorpay/payment_links.py:234`), which protects our limit of two messages.
- **Way:** complete except the result to the shop.
- **Value:** useful fallback, but Razorpay sells link reminders itself. It is no reason to choose us.
- **Safe:** crash tests are strong. HTTP 429 must be expected.

### 8.3 Refunds (F-27, J6)
**FEASIBLE NOW** for the code; a **failed** refund needs **provider confirmation**
- **Tech:** events for created, processed and failed refunds exist. I found no documented way to make a refund fail in Test Mode.
- **Way:** ledger and receipt work. Missing: T-135 (lost events), T-174, and a clear word for a part refund.
- **Value:** correct money. A shop must not count returned money.
- **Safe:** ReclaimRail should never create a refund by itself. T-135 changes a money rule and needs your yes.
- **Alternative for the failure:** replay of the documented event, labelled REPLAY.

### 8.4 Disputes after success (new finding)
**FEASIBLE NOW** in code; the full life needs **live payments**
- **Tech:** six events are already stored. Missing: amount, phase and final state in their own table, and their effect.
- **Way:** event → dispute record → ledger shows "recovered, disputed" → result `needs_attention` → new receipt version → page. Lost: taken out of the recovered sum. Won: put back.
- **Value:** money that is charged back is not recovered. Without this our main number can be too high.
- **Safe:** never accept or contest a dispute for the shop.
- **Test Mode:** accounts hold prepared test disputes. Only `under_review` and `lost` can be triggered there; `created`, `won` and `closed` are live only. They do not belong to our own recovered payments, so the link to a recovery is proven by replay.

### 8.5 Late success and duplicates (F-06, feature 2)
Stop logic: built. Real proof: **NEEDS EXTERNAL PROVIDER CONFIRMATION**
- **Tech:** Razorpay can turn a failed payment into an authorised one later and asks banks for up to three days. This is not simulated in Test Mode.
- **Value:** our best safety argument: in the SIMULATION 2 messages after payment against 136 for simple rules.
- **Alternative:** replay of a documented event on a real Test Mode order, clearly labelled, until a live pilot exists.

### 8.6 A shorter wait after unclear failures (AR-07, EFF-06)
**CURRENTLY UNSAFE**
- **Why:** nothing from Razorpay says that an unclear failure is final after a shorter time. You accepted the no-go (`DEC-309`).
- **Value:** it is where most lost sales are, in the SIMULATION.
- **Strongest safe path:** keep 24 hours. Use the original order first, where Razorpay documents that a second success is returned. Make clear failures fast. Ask Razorpay the written questions when you allow it. A message during the wait that asks for no money (OP-02) needs its own rule and has no proven gain.

### 8.7 Approvals and notices (F-22, F-23, AR-06, AR-16)
**FEASIBLE NOW**; fewer reviews: **INSUFFICIENT EVIDENCE**
- **Way:** approve and refuse work. The notice needs a page, a sender and one receiver. Identity needs named users (8.19).
- **Cost:** Resend's free plan allows 100 mails a day and 3,000 a month. Enough.
- **Value:** in an older simulation 360 of 434 approvals came after the customer had left. A notice that arrives early can help; this was not measured.
- **Safe:** a person always decides after an unclear failure (`DEC-275`).

### 8.8 The life of a message (F-16, R06, R07, R08, R13)
**FEASIBLE AFTER DEPENDENCIES**
- **Tech, e-mail:** Resend offers delivery and bounce events. This needs a signed entry, a table and states. A domain that you own is needed.
- **Tech, SMS:** our own SMS in India needs registration of company, sender name and texts (DLT). Without a registered company this is not realistic for this project.
- **Alternative for SMS:** Razorpay's own notification of a link, or the shop's own registered sender. ReclaimRail already asks the shop to send its letter. Whether Razorpay really sends SMS in Test Mode is **not documented**: observe it once.
- **Value:** without "delivered" we cannot tell "customer ignored it" from "customer never got it". Learning and measurement need this.
- **Safe:** consent, hours, two messages and "unknown is never sent again" stay.

### 8.9 Understanding customers, STOP, already paid (F-13, AR-14, EFF-07)
Rules: in use. AI reader: **NEEDS REAL DATA OR INDEPENDENT EVALUATION**
- **Tech:** one call per message is enough. Groq's published limits for this model disagree between its own pages (10 or 30 requests a minute, 100 or 1,000 a day). The exact limit stands in your console. Fine for shadow, not for volume.
- **Way:** 86 and P5 build the shadow with blind answers. Missing: a page for the person, a box on the pay page, an answer to the customer.
- **Value:** the best case for AI. REAL MODEL on 40 invented messages: 31 exactly right, rules 9. 142 of 212 known messages wait only because rules do not understand them.
- **AI:** reads words. Code connects them to payments. Rules decide.
- **Safe:** a clear stop works without AI. AI may ask for a stop, never lift one. At least 60 clear stops and 60 others, written and labelled by other people.
- **Limit:** rules know English, Hindi and Hinglish. A stop in Tamil only waits for a person.

### 8.10 Promise to pay (AR-14)
**NEEDS REAL DATA OR INDEPENDENT EVALUATION**
- **Way:** complete by API. A person must confirm the day and has no page.
- **Value:** useful with salary days; the Buildathon page itself names a promise tracker as an example.
- **AI:** finds the day in the sentence; code checks the date; a person confirms. Date rules missed on unseen messages, so nothing confirms itself.

### 8.11 AI diagnosis (AR-02, F-07, EFF-01)
Table: **FEASIBLE AFTER DEPENDENCIES**. Model: **NEEDS REAL DATA OR INDEPENDENT EVALUATION**
- **Finding:** the table solves 24 of 24 invented cases, and only 1 case left room for a model. Most causes are a lookup.
- **Better use of AI:** explain several conflicting attempts in plain words to the merchant, and only for cases the table leaves open.
- **Way:** the plan must be allowed to read the diagnosis. First effect: which fixed sentence and which method is offered.
- **Value:** matters only if it changes a step. Today it does not.

### 8.12 AI investigator with tools (F-11, F-12, EFF-02, feature 5)
**NEEDS A BOUNDED PROTOTYPE**
- **What failed:** 1 of 6 answers accepted, twice. In the second test it made no lookup at all and read "pending" as "failed". Our checks refused every unsafe answer.
- **Do not repeat:** the same free loop with a better prompt or another model.
- **Other design with the same aim:** (1) code collects *all* records of the purchase; (2) code marks gaps and contradictions; (3) AI gets this full, short file and does two things: connects the customer's words to records, and writes a brief for the person with a citation for each sentence; (4) code checks each sentence; (5) only if something is missing may AI choose *one* lookup from a short list, and code runs it.
- **Keeps the original aim:** gathering evidence with tools, and a real investigation. The tools are then run by code, where they were reliable.
- **Measure:** same cases with and without the brief: right decision, minutes per case, unsupported sentences. Criteria written before the run. No past threshold lowered.
- **Not proven:** that it saves time. So: prototype with saved answers first, then one approved test.

### 8.13 AI strategist, timing (AR-03, F-18, EFF-03)
**NEEDS A BOUNDED PROTOTYPE**
- **Finding:** even a perfect chooser won only about Rs 239 per set in the SIMULATION, one sale. The list of steps is too short: eight of ten wait, stop or ask.
- **First make real steps:** another method, a time the customer named, another way (order or link). These are code.
- **Then choose by numbers:** chances and values are statistics. A language model is the wrong tool for them.
- **Where AI fits:** turn a sentence ("salary on the 5th, UPI is not working") into facts: day, method, obstacle. The rules then offer fitting steps.
- **Measure:** same purchases with and without those facts. EFF-03 and EFF-07 stay as they are.

### 8.14 Expected value and learning (F-19, AR-04, AR-11)
**NEEDS REAL DATA OR INDEPENDENT EVALUATION**
- **Tech:** built; the method found a known truth in 94 to 98% of runs (SIMULATION).
- **Way:** stored, never in force. Open: which draw counts when two purchases turn out to be one.
- **Value:** the honest answer to "did you cause this money?". Few products publish it.
- **Limit:** a small shop needs a long time for enough outcomes. A Test Mode batch cannot show income: testers are not customers.

### 8.15 Measurement and the final benchmark (EFF-08, 2.6 to 2.9)
**NEEDS REAL DATA OR INDEPENDENT EVALUATION**
- 2.6 is ready and locked. It measures an older product. Running it needs your yes.
- Result today: the product earns less than simple rules in the SIMULATION and sends far fewer wrong messages. Say both.
- For the Buildathon's "measured money recovered across a batch": a Test Mode batch of 20 purchases shows working recovery, not extra income. It must be labelled so.

### 8.16 Outage intelligence (F-09, F-10, AR-09)
**FEASIBLE AFTER DEPENDENCIES**
- **Tech:** Razorpay has five downtime events, for cards, netbanking and UPI, and a **simulator in the Dashboard** for Test Mode (India). So one real signed notice can be had without waiting for an outage.
- **Note:** the webhook needs a public address. Some tunnel hosts are refused; `ngrok.io` is named. The runbook uses Cloudflare.
- **Value:** do not send customers into a broken bank. Package 3 now counts how often this happens.
- **Alternative for small shops:** Razorpay's notice is the main source, our own count the second.

### 8.17 Abandoned checkout (AR-08)
**FEASIBLE AFTER DEPENDENCIES**
- **Tech:** Razorpay offers an abandonment event only for Magic Checkout. For others our way is right: the shop reports the order, and we check that nobody paid.
- **Missing:** own kind of case, a message rule, a comparison group, a page.
- **Value:** the Buildathon page names checkout drop-off. Many others offer it; ours checks for hidden payments first.
- **Safe:** consent for this kind of message is a separate question. Default: no contact.

### 8.18 Guard for other agents, MCP (AR-13)
Use as a stop sign: **FEASIBLE NOW**. As permission to collect: **INSUFFICIENT EVIDENCE**
- **Finding:** right where our records hold the fact (0 of 22 wrong, twice). Where they do not, 5 of 9 were let through.
- **Strongest honest form:** it may say "no" with a reason, and "I do not know" when the shop's orders are not complete. It never says "safe" for unknown orders.
- **Value:** new as shops use several agents. Razorpay publishes an MCP server; I found no such question in it.
- **Show it:** an outside agent asks about a paid purchase and is refused.

### 8.19 Onboarding, several shops, users (AR-12, F-46, P19-04)
**ARCHITECTURAL CHANGE REQUIRED** for several shops; one shop: FEASIBLE NOW
- **Today:** one account from settings; one shared code; the approver is free text.
- **Needed:** tables for shops, encrypted keys or Razorpay's partner sign-in (OAuth), webhook routing by shop, users and roles, limits for each shop.
- **Value:** necessary for a product, not for one demonstration shop.
- **Path:** first named users and a guided connection check for one shop (OP-07). Then several shops. The partner sign-in needs a partner account.
- **Safe:** data isolation between accounts is tested already; secrets in a database need a key plan.

### 8.20 Leak brief for the merchant (AR-18)
**NEEDS A BOUNDED PROTOTYPE**
- **Tech:** small. Code counts; AI writes three sentences; code checks each number.
- **Value:** saves reading, and shows AI that is safe and useful. Works without customer contact.
- **Measure:** every planted fault is named, a clean shop gets no warning, every number equals a count.

### 8.21 AI message draft (F-16, DEMO-11)
**NEEDS A BOUNDED PROTOTYPE**
- **Path:** AI chooses among approved sentences and a language; code fills in shop, amount and link. Free text stays unsent and is shown to a person.
- **Why not free sending:** registered SMS texts are fixed anyway, and a wrong promise costs trust.

### 8.22 Audit, security, operation (F-47, P21)
**FEASIBLE NOW**
- Missing: request ID, log filter, limits per caller on the public entry, record of bad logins and signatures, retention of raw events, backups, alarms.
- **Retention needs your number.** The money check needs the amounts longer than the contact data, so: remove contact fields early and keep the rest.

### 8.23 Pages (F-39 to F-45, P22)
**FEASIBLE AFTER DEPENDENCIES**: most data exists already. See part 10.

### 8.24 Hosting (F-49)
**FEASIBLE AFTER DEPENDENCIES**
- **Tech:** needs web, API, webhook entry, 9 workers (can be one process), PostgreSQL, Redis.
- **Free plans do not fit the live product.** Example Render: free web services sleep after 15 minutes, no free background worker, free PostgreSQL ends after 30 days. Small paid services start at 7 dollars a month each. I do not give a total; it depends on your choice.
- **Alternative without cost:** host only the read-only demonstration with saved, labelled runs, and run the live part from your computer. Second choice: one small server with the existing containers.
- **Safe:** Test Mode keys only, no customer data, `DEC-029` decided before.

### 8.25 Deferred by you

| Capability | Class | Strongest path later |
| --- | --- | --- |
| Subscriptions (OP-10) | ARCHITECTURAL CHANGE REQUIRED | Razorpay retries and now offers this itself; add only what it lacks |
| B2B receivables (OP-09) | ARCHITECTURAL CHANGE REQUIRED | promise and consent parts can be reused |
| Voice in Hinglish (OP-11) | INSUFFICIENT EVIDENCE | start with written Hinglish, which exists |
| Second provider (OP-12) | ARCHITECTURAL CHANGE REQUIRED | truth rules for each provider |
| Do-not-contact list (OP-08) | ARCHITECTURAL CHANGE REQUIRED | stop for a person within one shop exists |
| Two-person approval (P19-09) | FEASIBLE AFTER DEPENDENCIES | after named users |
| Fault panel (F-35) | FEASIBLE AFTER DEPENDENCIES | only in the simulated demo |

The Buildathon page names failed subscriptions and B2B receivables among its examples. They stay deferred unless you change that. The chosen core (payment failures, left checkouts, promises) answers the task without them.

## 9. The 26 areas you named

| Area | State in one line | Packages |
| --- | --- | --- |
| Payment detection and reconciliation | strong, tested; Test Mode missing | L1, L3, A4 |
| Merchant registration, purchase identity | one shop, tested | A9, L3 |
| Recovery lifecycle, attribution | good; two defects in what is told | A2, A3, D1 |
| Original order and links | built; off or unproven at Razorpay | A3, A5, L1, L3 |
| Refunds and disputes | refunds good with known holes; disputes after success missing | A2 |
| Late success, duplicates | strong in tests | L3 (replay) |
| Approvals, safety rules | strong; identity and notice weak | A4, D2 |
| Message lifecycle | weakest part of the backend | A5 |
| Consent, hours, limits | built, on | keep |
| Several languages | rules for three languages; AI shadow | B1, B2 |
| STOP, paid, promises, preferences | backend good; no page, no answer to the customer | A6, D2, D4 |
| Independent human review | tools ready, no people | B2 |
| AI diagnosis and investigation | shadow; closed | B3, B4 |
| Tools for evidence | built | B3 |
| AI strategist | never asked | B5 |
| Expected value, choice | shadow | C2, B5 |
| Learning from outcomes | shadow, not in force | C2 |
| Outage intelligence | built; notices off | L3, D3 |
| Abandoned checkout | a list | A7 |
| Agent guard and MCP | built, off | A8 |
| Onboarding and isolation | isolation tested; no onboarding | A9 |
| Measurement | honest; result is negative | C1, C3 |
| Audit, reliability, security | core strong; operation weak | A4, E1, E2 |
| Razorpay proof | small | L1 to L4 |
| Pages | first versions | D1 to D6 |
| Deployment, demo, submission | local demo good; rest open | E3, S1 |

## 10. Frontend and deployment

Keep all eleven routes. Nothing is deleted.

| Page (target) | Today | Missing |
| --- | --- | --- |
| Overview `/` | counters, latest cases | every kind of waiting work; extra money; shop's order number instead of `CASE-…` |
| Purchases `/cases` | good detail page, tabs | one timeline, diagnosis, options and why not, receipt, looks; more than 100 cases |
| Exception desk `/reviews` | approvals | messages, possible stops, promises, late payments, disputes, notice link |
| Money `/outcomes` | ledger, totals | correct words for the original order; split without overlap; control group and range |
| Insights `/intelligence` | newest case, older outage view | outages with source, leak brief, learning |
| Controls `/safety-controls` | stop, worker state, 15 typed-in rules | real values, AI modes and budgets, queues, connection |
| Demo `/payment-lab` | guided run, no browser test | replay at the start, countdown, follow live, chosen method opens first |
| Evidence `/evaluations` | fixed list | saved results by kind, two futures, failures |
| Customer page `/r/…` | strong, tested | "I paid", "stop", "another day", free text |
| Public receipt check | none | whole page, tamper demo |
| Connection of a shop | none | guided check |

For all: 1024, 1440 and 1920 pixels and a phone, keyboard, contrast, loading, empty and error states, one test for each action, pictures that a person looked at.

**Deployment:** containers and a simulated demo exist and run in GitHub Actions. Missing: host, HTTPS, backups, alarms, security headers outside the customer page, scanning of packages and images, licence, security contact, threat model, video.

**Rule "backend first":** pages start after Phase 2. Only two exceptions are proposed, both allowed by `DEC-133`: wrong words about money (D1), and the working desk a person needs for a backend function (D2). D2 needs your yes, because the decision "pages before Stage 4" is open.

## 11. What blocks acceptance

### Backend

| # | Blocker | Requirements | Package |
| --- | --- | --- | --- |
| 1 | dispute after recovery | F-27, F-28, AR-10, EFF-10 | A2 |
| 2 | lost refund events, part refund, T-174 | F-27 | A2, your yes |
| 3 | no shop result on the link way | AR-10, AR-12 | A3 |
| 4 | receipt check not reachable for a shop | F-28, F-44 | A3 |
| 5 | no start for replay of dead events | P16-10 | A4 |
| 6 | approver not identified; security events | P19-04, P21-09, F-46 | A4 |
| 7 | delivery states and a real channel | F-16, R06 to R08, R13, T-162 | A5 |
| 8 | internal text in the link | AR-20, T-38 | A5 |
| 9 | raw events kept for ever | P21-11, T-166 | E1, your number |
| 10 | another method or time cannot be carried out | F-18, T-24 | B5 with A |
| 11 | diagnosis has no effect on a plan | AR-02 | B4 |
| 12 | today's version never seen at Razorpay | F-25, F-38, DEMO-01 to -06, G1-07, G1-09 | L3 |

### AI

| Gap | What closes it |
| --- | --- |
| no gate can be passed, by design | a recorded result, your yes, a budget; then a small code change |
| messages were written by us | other people write and label (EFF-07, T-84) |
| investigator failed twice | B3, other design, then one declared test |
| strategist never asked | first new steps, then B5 |
| diagnosis cases by the same author | independent cases (T-160) |
| effect of AI on money or minutes: 0 shown | B3 and B5 measure minutes and decisions first |
| the older planner is not behind the gate | B1 |

### Razorpay

| Proof | Possible in Test Mode? | Package |
| --- | --- | --- |
| failure, block, recovery on the original order, link paid, link cancelled, full refund | yes | L1, then L3 |
| delayed look after 24 hours, order behind a link | yes, if not limited by 429 | L2 |
| downtime notice | yes, by the simulator | L3 |
| dispute `lost` and `under_review` | yes, only prepared disputes | L3 |
| failed refund | no documented way | replay |
| late authorisation; dispute created or won | no | replay; live later |
| is a failure ever final? | only a written answer | owner |
| SMS or mail of a link in Test Mode | not documented; observe | L3 |
| 20 purchases, no second capture | yes; at most 30 links | L4 |

### Assumptions that nobody has proven

1. Submissions are still open.
2. A customer finishes more often on the original order.
3. The behaviour in our simulation is like real customers.
4. Razorpay returns a second success on one order for every method.
5. A brief by AI saves a person time.
6. Shops report all their orders.
7. The start values (hours 9 to 21, two messages, limits) are good values.

## 12. Plan to finish the whole product

**Proposed. Not approved. The official roadmap stays as it is.** It fits into the four passes of `DEC-199` and keeps backend before pages.

### Sessions and files

| Session | Owns | Never touches |
| --- | --- | --- |
| **A** backend core | all migrations and models, settings, webhook routing, decision and money services, governing documents | `apps/web`, AI files, studies |
| **B** AI | `domain/strategy/`, `domain/purchase_investigation/`, `evaluation/`, AI files of `integrations/`, `services/focused_investigation.py`, `services/recovery_strategy_service.py`, `studies/ai_headroom/` | migrations, policy, money |
| **C/E** measurement and operation | `simulation/commercial/`, `domain/experiments/`, `studies/`; **new:** compose files, `Dockerfile`s, `ops/`, `.github/workflows/`, backup scripts, new files for request ID and log filter | product services, migrations |
| **D** pages (new session) | `apps/web/` only, with browser tests | `apps/api` |
| **Local** your computer | Test Mode runs, `studies/test_mode_run/` | every other file |

C/E is one session: C has little to do while new experiments are not approved. New ownership of files needs your yes, because `DEC-217` and `DEC-300` set it.

**One chain of migrations, in this order, all by A:** `d9e2a47b60c3` (86) → A2 disputes → A4 users and security events → A5 delivery states → A7 left checkouts → A6 customer page → E1 retention → A10 versions of limits → A9 shops. B, C and D agree on a contract first and use a stand-in until the table is there. If a package needs no table, its place is skipped.

### Phase 0: decisions (owner)

| Decision | Needed for |
| --- | --- |
| Are submissions open? May the questions be sent to Razorpay? | everything about dates; 8.6 |
| This plan, the sessions and their files | all |
| Refund rule T-135, and T-174 | A2 |
| How long raw contact data stays | E1 |
| Sender domain and one test receiver | A5 |
| People who write and label messages | B2 |
| May the desk (D2) be built before Stage 4? | D2 |
| Eight pages (recommended) or five | D3 |

### Phase 1: close the backend

| Package | Requirements | Deliverable | Needs | Owner | Accepted when | Evidence | Your approval | Feasibility |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **A1** join open work | F-13, AR-14, AR-17 | 86, then P5, in `main` | green checks | A, B | `main` green; shadow still changes nothing | CI | merge | FEASIBLE NOW |
| **A2** money after success | F-27, F-28, AR-10, EFF-10, T-135, T-174 | dispute table; effect on ledger, result, receipt; part refund has its own word; lost refund events | A1; refund rule | A | each dispute state before, at and after recovery; repeats and wrong order; sum is right each time; random stories include disputes | TEST, migration up, down, up | **yes, money rule** | FEASIBLE NOW |
| **A3** shop result on both ways | AR-10, AR-12, F-28, F-44 | signed result also for general intake; receipt check on the public entry | contract | A | the whole-way test passes on both ways, with killed worker | TEST | switch stays off | FEASIBLE NOW |
| **A4** operator and replay | P16-10, P19-04, P21-09, F-46 | start of a replay with reason; named operators; stored bad logins and signatures | A2 | A | a replay changes things once; every decision names a proven person | TEST | no | FEASIBLE NOW |
| **A5** message lifecycle | F-16, AR-20, R06 to R08, R13, T-38, T-162 | states accepted, delivered, bounced, failed, unknown; signed entry for the mail service; shop name and order number in the link text; one record of each message | A4; domain | A | each state from a signed event; unknown never sent again; no internal number in a text | TEST, then one real mail | **yes, real mail** | FEASIBLE AFTER DEPENDENCIES |
| **A6** customer page, backend | AR-14, AR-20, spec 7.3 | "I paid", "stop", "another day", free text from `/r` | A5 | A | stop works at once without AI; no new right from a message | TEST | wording | FEASIBLE AFTER DEPENDENCIES |
| **A7** left checkout | AR-08, M8 | own kind of case, contact off by default | A2 | A | a hidden payment always stops it; no contact without the new consent | TEST | **message rule** | FEASIBLE AFTER DEPENDENCIES |
| **A8** guard as stop sign | AR-13, T-125 | "no" with reason, "I do not know", never "safe" for unknown orders | contract | A, B | old misses stay on record; new pairs declared before | TEST, SIMULATION on approval | before a new simulation | FEASIBLE NOW |
| **A10** limits with versions | F-21, F-42 | limits with version and history; nothing looser than the invariants | A4 | A | no edit can pass a hard limit | TEST | list of editable limits | FEASIBLE NOW |
| **E1** clean data | P21-04, P21-11, F-47, T-166 | contact fields removed after your period; log filter; request ID | period; A for the table | C/E, A | search finds no contact in logs; money check still works | TEST | **yes, period** | FEASIBLE NOW |
| **E2** safe entry | F-46, F-47, P21 | limits per caller, security headers, backup and restore, package and image scan, `127.0.0.1` where possible | none | C/E | restore tried; flood is refused; events are not lost | TEST, CI | no | FEASIBLE NOW |
| **B1** one gate for all AI | AR-17 | old planner behind the same gate; unused AI code listed | A1 | B, A for the worker | no path can send without a gate | TEST | no | FEASIBLE NOW |

### Phase 2: prove it at Razorpay (Test Mode)

| Package | Requirements | Deliverable | Needs | Owner | Accepted when | Your approval | Feasibility |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **L1** finish the campaign on `7d96f44` | DEMO-01 to -06, F-25, F-38, G1-07, G1-09 | results of the runbook, cleaned | running | Local | every scenario has a result, also a bad one | given by you for this run | FEASIBLE NOW |
| **L2** rest of M1 | AR-01 | delayed look; order behind a link | L1 | Local | real times, or "not possible" | inside your yes for M1 | FEASIBLE NOW |
| **L3** the new `main` | all above, AR-01, AR-09, AR-10, AR-12, EFF-09, T-164 | upgrade of the campaign database; scenarios again; downtime simulator; test disputes; one real mail | A1 to A5, L1 | Local, A | the list in part 6 passes; saved for replay | **yes, new run** | FEASIBLE AFTER DEPENDENCIES |
| **L4** batch of 20 | AR-01, DEMO-05 | 20 purchases, most on the original order, few links | L3 | Local | no second capture; each counted once; labelled "no income proof" | **yes** | FEASIBLE AFTER DEPENDENCIES |

If L1 finds a defect, A corrects it on `main`, and L3 proves the correction. The clone is not changed.

### Phase 3: AI with a real use (beside Phases 1 and 2)

| Package | Requirements | Deliverable | Needs | Owner | Accepted when | Your approval | Feasibility |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **B2** reader of messages | F-13, F-15, F-36, AR-14, EFF-07 | independent test; then shadow with budget; then `assist` | A1, people | B | criteria written before; no missed stop is let through; existing gates unchanged | **people, budget, model call, each step** | NEEDS REAL DATA OR INDEPENDENT EVALUATION |
| **B3** investigation brief | F-11, F-12, F-14, EFF-02, P17, P18 | design of 8.12, first with saved answers | A1 | B | every sentence has a right citation; then minutes and decisions with and without | **real test** | NEEDS A BOUNDED PROTOTYPE |
| **B4** diagnosis that matters | AR-02, F-07, F-10, DEMO-09, EFF-01 | table read by the plan for method and sentence; independent cases | L1 for real reasons | B, A for the plan | the step changes only inside the allowed list | rule change | FEASIBLE AFTER DEPENDENCIES |
| **B5** more real steps, then strategist | AR-03, F-18, T-24, EFF-03, DEMO-10 | another method, named time, other way; facts from customer words | A6, B2, B4 | B, A for carrying out | each step carried out once; gates EFF-03 and EFF-07 unchanged | **model call, later any effect** | NEEDS A BOUNDED PROTOTYPE |
| **B6** leak brief and draft | AR-18, F-16, DEMO-11 | 8.20 and 8.21 | B4 | B | numbers equal counts; draft is never sent by itself | model call | NEEDS A BOUNDED PROTOTYPE |

### Phase 3b: measurement

| Package | Requirements | Deliverable | Needs | Owner | Accepted when | Your approval | Feasibility |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **C1** saved results for the page | F-37, DEMO-08, P23-05 | one file with every saved result, its kind and source, also failures | none | C/E | equal to the saved files, checked by script | no | FEASIBLE NOW |
| **C2** control group ready | AR-04, AR-11, F-19 | rule for joined purchases; delivery state as an input; still not in force | A5 | C/E, A | known truth is found again | **yes, before in force** | NEEDS REAL DATA OR INDEPENDENT EVALUATION |
| **C3** 2.6, then after AI | F-31, 2.6 to 2.9, EFF-08, P23-03 | the locked benchmark; later a new unopened set | your yes | C/E | as declared, whatever comes out | **yes, separately. Stays locked until then** | NEEDS REAL DATA OR INDEPENDENT EVALUATION |

### Phase 4: the complete professional frontend

| Package | Requirements | Deliverable | Needs | Owner | Accepted when |
| --- | --- | --- | --- | --- | --- |
| **D1** right words about money (early) | F-43 | original-order recovery is named rightly | none | D | browser test for each way of payment |
| **D2** desk for people (early, if you agree) | F-23, AR-14, AR-16, R10 | messages, possible stops, promises, late payments, exceptions, target of the notice link | API exists | D | each action tested, also refused, outdated and repeated |
| **D3** Overview, Purchases, Money, Insights, Controls | F-08, F-17, F-33, F-39 to F-43, P22, R03, R11, R13, R14, R17 | pages of part 10; the better evidence panel from `backup/local-latest` | A2 to A5, A10 | D | part 10 for all sizes and states |
| **D4** customer page | AR-14, AR-20 | buttons, free text, stop | A6 | D | phone, keyboard, slow network |
| **D5** demo and replay | F-32, F-38, F-45, R01, R02, R09, judge contract | replay of a saved run at the start; countdown; follow live; two futures | L3 | D | a run and a replay pass in the browser; a replay makes no new action |
| **D6** receipts and evidence | F-28, F-37, F-44, DEMO-08, DEMO-12, P22-10 | public check, tamper demo, results by kind | A3, C1 | D | changed receipt is seen; failures are visible |

All of Phase 4 is FEASIBLE NOW or FEASIBLE AFTER DEPENDENCIES. It needs your look at each page.

### Phase 5: several shops, host

| Package | Requirements | Deliverable | Needs | Owner | Your approval | Feasibility |
| --- | --- | --- | --- | --- | --- | --- |
| **A9** shops and onboarding | AR-12, F-46, OP-07 | shops, keys, routing, guided connection check | all other migrations | A, then D | scope and key plan | ARCHITECTURAL CHANGE REQUIRED |
| **E3** host | F-49, feature 16 | protected demo with HTTPS, backups, alarms; or the read-only demo | E1, E2, D5 | C/E | **host, cost, `DEC-029`** | FEASIBLE AFTER DEPENDENCIES |
| **E4** a stranger tries it | EFF-09, AR-19, F-48 | somebody outside follows the README | D5 | owner, C/E | person | FEASIBLE AFTER DEPENDENCIES |

A9 is last in the chain because it touches most tables. If submissions are open and the time is short, you can decide to submit before A9. That would be a change of order, not of scope.

### Phase 6: submission

| Package | Requirements | Deliverable | Owner | Accepted when |
| --- | --- | --- | --- | --- |
| **S1** package | F-50, P23-07, P23-09 to P23-12, R19, R20 | README, corrected architecture, threat model, limits, licence, environment check, five-minute video, answers to likely questions | A writes, all check | release gate passes on one commit; every number names its kind |

### The order in one view

```
Phase 0 decisions
   |
   +-- A1 -> A2 -> A4 -> A5 -> A7 -> A6 -> A10 ------------> A9
   |          A3, A8 (no table)   |
   +-- L1 -> L2 ----------------- L3 -> L4
   +-- B1, B3 (saved answers) -> B4 -> B5, B6
   |        B2 waits for people
   +-- C1, E2 -> E1 -> C2         C3 only with your yes
   +-- D1, (D2) ----------------- D3 -> D4, D5, D6 -> E3, E4 -> S1
```

**What sets the pace:** A's chain of migrations, then L3, then the pages. More sessions do not make A faster. The people for B2 and the answer about submissions take time outside the project, so start them first.

## 13. What can start at once, in parallel

Without a conflict of files or migrations, after your yes to this plan:

| Session | Start with | Why it is free |
| --- | --- | --- |
| A | A1, then A2 | 86 is ready to be finished |
| B | B1 and B3 with saved answers | own files, no model call |
| C/E | C1, then E2 | own files |
| D | D1; prepare the designs of Phase 4 | web only |
| Local | L1, L2 | frozen clone |
| You | submissions, people for messages, retention period, refund rule | outside the code |

**Each package follows the rules you set:** own branch, base commit and IDs written down, newest `main` brought in before joining, one dependent pull request at a time, tests on the joined result, documents by A, no merge without you.

## 14. Sources

**Razorpay, official, read on 2 January 2027:**
[track 03 and deliverables](https://razorpay.com/buildathon/) ·
[late authorisation](https://razorpay.com/docs/payments/payments/late-authorisation.md) and [several payments on one order](https://razorpay.com/docs/payments/payments/late-authorisation/handle.md) ·
[downtime](https://razorpay.com/docs/payments/payment-gateway/rainy-day/downtime.md) and [its simulator](https://razorpay.com/docs/webhooks/validate-test.md) ·
[dispute events](https://razorpay.com/docs/webhooks/disputes.md) and [test disputes](https://razorpay.com/docs/payments/disputes/test-integration.md) ·
[refund events](https://razorpay.com/docs/webhooks/refunds.md) ·
[links, limit of 30 in Test Mode](https://razorpay.com/docs/api/payments/payment-links/create-standard.md) and [reminders](https://razorpay.com/docs/payments/payment-links/reminders.md) ·
[left carts, Magic Checkout only](https://razorpay.com/docs/payments/magic-checkout/abandoned-cart.md) ·
[partner sign-in](https://razorpay.com/docs/partners/technology-partners.md) ·
[rate limits](https://razorpay.com/docs/api/understand.md)

**Others, read as search extracts, so check them again before a decision:**
[Groq limits](https://console.groq.com/docs/rate-limits) (its pages disagree) ·
[Resend limits](https://resend.com/docs/knowledge-base/account-quotas-and-limits) ·
[Render free plan](https://render.com/docs/faq), [free plans](https://render.com/articles/platforms-with-a-real-free-tier-for-developers-in-2026), [prices](https://render.com/hosting/fastapi) ·
[SMS registration in India](https://www.plivo.com/docs/sms/concepts/dlt-registration-process) (a vendor's page)

**Not found:** a deadline of the Buildathon; a way to make a refund fail in Test Mode; whether links send SMS or mail in Test Mode; a published number for Razorpay's API limit.

**Numbers from the repository:** `docs/product/ENGINEERING-EVIDENCE.md`, `MEASUREMENT-PLAN.md`, `MESSAGE-EVALUATION.md`, `INVESTIGATION-EVALUATION.md`, `ACCEPTANCE-MATRIX.md`, `SAME-ORDER-PROOF.md`.

## 15. Limits of this audit

- I read code; I did not run the product. A journey marked as broken was found by following calls and settings, and the most important ones were checked twice.
- "No caller" comes from a graph of imports and a search by name. A call that is built at run time could be missed.
- `work log`, contracts and decisions are long. I read them by topic, not every line.
- The state of branches, pull requests and CI is of 2 January 2027 and changes quickly.
- I asked no other session. Work that is not pushed is unknown to me.
