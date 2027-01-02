# From every requirement to its package

Made on 2 January 2027, `main` at `c81ea4a`, from the audit in [`../research/roadmap-reconciliation-2027-01-02/`](../research/roadmap-reconciliation-2027-01-02/README.md). Proposed until merged.

**What this file decides:** only *where a requirement goes*. Its status and acceptance stand in [`../ACCEPTANCE-MATRIX.md`](../ACCEPTANCE-MATRIX.md); if the two differ, the matrix is right. What a package needs and how it is accepted stands in [`../MASTER-ROADMAP.md`](../MASTER-ROADMAP.md), "Phases 0 to 8". Paths under "Code today" start at `apps/api/app/` unless they say `web:` (`apps/web/src/`).

## Coverage

| | Number |
| --- | --- |
| requirement IDs looked at | 352 |
| go to one or more packages | 296 |
| closed before, kept green and read again in W8.1 | 49 |
| deferred by the owner, with their place in `FUTURE-FEATURES.md` | 7 |
| without a destination | 0 |

`python docs/product/execution/check_plan.py` counts this again from the documents and fails if one is missing.

**Restored,** because no decision ever removed them: R07 (SMS), R08 (delivery states), R13 (one record), P16-10 (replay), P19-04 (who approved), the target of the approval notice (AR-16), the answers of the customer (specification 7.3), the drafter (F-16, DEMO-11).
**Deferred by the owner, unchanged:** F-35, P19-09, OP-08 to OP-12. **Optional:** OP-06 (W4.10), OP-07 (now part of W7.3).

## The 17 features

| Feature | Packages |
| --- | --- |
| 1 One purchase, one recovery | W8.1, W5.3 |
| 2 Late-success guard | W5.6, W5.5 |
| 3 Two futures | W6.9 |
| 4 AI claim checker | W3.4, W3.7 |
| 5 AI investigator | W3.4 |
| 6 Outage detection | W4.2, W6.5 |
| 7 Payment truth | W8.1 |
| 8 Rules and limits | W1.8, W6.6 |
| 9 Approvals that expire | W1.5, W6.2 |
| 10 Crash-safe actions | W8.1, W5.3 |
| 11 Links and messages | W2.1 to W2.10, W6.7 |
| 12 Money ledger | W1.1, W1.2, W6.4 |
| 13 Fair measurement | W4.1, W4.6, W4.7, W4.9 |
| 14 Receipt | W1.3, W6.8 |
| 15 Simpler product | W6.1 to W6.10 |
| 16 Online demo | W7.5 |
| 17 Test Mode run | W5.1 to W5.4 |

## F, AR, DEMO, EFF and OP

"Accepted when: matrix row, and W1.1" means: the text in the matrix and the acceptance of that package. The last package closes the row.

| ID | Source | Intended | Code today | Runs today? | Status in the matrix; evidence | Missing | Package | Needs first | Accepted when | Final check |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **F-01** | catalogue F | Signed webhooks, stored once | `api/routes/webhooks.py`, `services/webhook_ingestion.py` | always on; needs a webhook secret. tables `webhook_*`; API yes; no page needed | VERIFIED; TEST | a kept Test Mode event of today's version | W8.1 | W1.4, W1.6, W1.7, W1.8, W2.2, W2.3, W2.7, W2.9, W2.5, W2.11, W2.12, W3.3, W3.4, W3.7, W4.5, W4.6, W4.8, W4.9, W5.2, W5.3, W5.4, W5.6, W6.1, W6.9, W6.10, W7.1, W7.2, W7.3, W7.4, W7.7 | matrix row, and W8.1 | TEST and TEST MODE, apart |
| **F-02** | catalogue F | Outbox and workers | `services/outbox_dispatcher.py`, `services/payment_stream_consumer.py` | always on. `outbox`; queue depth by API, no page | VERIFIED; TEST, real processes | an entry point for the replay of dead letters (see P16-10) | W1.4, W8.1 | W1.5, W1.6, W1.7, W1.8, W2.2, W2.3, W2.7, W2.9, W2.5, W2.11, W2.12, W3.3, W3.4, W3.7, W4.5, W4.6, W4.8, W4.9, W5.2, W5.3, W5.4, W5.6, W6.1, W6.9, W6.10, W7.1, W7.2, W7.3, W7.4, W7.7 | matrix row, and W8.1 | TEST and TEST MODE, apart |
| **F-03** | catalogue F | Payment state only moves forward | `services/payment_projector.py` | always on. `payment`; case page | VERIFIED; TEST | Test Mode | W8.1 | W1.4, W1.6, W1.7, W1.8, W2.2, W2.3, W2.7, W2.9, W2.5, W2.11, W2.12, W3.3, W3.4, W3.7, W4.5, W4.6, W4.8, W4.9, W5.2, W5.3, W5.4, W5.6, W6.1, W6.9, W6.10, W7.1, W7.2, W7.3, W7.4, W7.7 | matrix row, and W8.1 | TEST and TEST MODE, apart |
| **F-04** | catalogue F | Versioned payment truth from evidence | `services/payment_truth_service.py` | always on. `payment_truth`; case page | VERIFIED; TEST | Test Mode | W8.1 | W1.4, W1.6, W1.7, W1.8, W2.2, W2.3, W2.7, W2.9, W2.5, W2.11, W2.12, W3.3, W3.4, W3.7, W4.5, W4.6, W4.8, W4.9, W5.2, W5.3, W5.4, W5.6, W6.1, W6.9, W6.10, W7.1, W7.2, W7.3, W7.4, W7.7 | matrix row, and W8.1 | TEST and TEST MODE, apart |
| **F-05** | catalogue F | Bounded checks at Razorpay | `services/payment_truth_reconciliation.py`, `domain/payments/check_schedule.py` | always on with a test key. yes; worker metrics on a page | VERIFIED; TEST | Test Mode | W1.10, W8.1 | W0.1, W1.4, W1.6, W1.7, W1.8, W2.2, W2.3, W2.7, W2.9, W2.5, W2.11, W2.12, W3.3, W3.4, W3.7, W4.5, W4.6, W4.8, W4.9, W5.2, W5.3, W5.4, W5.6, W6.1, W6.9, W6.10, W7.1, W7.2, W7.3, W7.4, W7.7 | matrix row, and W8.1 | TEST and TEST MODE, apart |
| **F-06** | catalogue F | Late success stops recovery | `services/recovery_compensation_service.py`, `services/purchase_service.py` | always on. yes; case page | PARTIAL; TEST; late success SIMULATED | an order that nobody reports stays invisible; a real late success needs live payments | W5.3, W5.5, W5.6 | W5.1, W1.1, W1.2, W1.3, W1.10, W2.6 | matrix row, and W5.6 | TEST, replay of a documented event |
| **F-07** | catalogue F | Versioned failure reasons | `domain/payments/failures.py`, `integrations/razorpay/error_catalog.py` | rules on; the larger table informs only shadow parts. yes; reason on the case page | PARTIAL; TEST | the words Razorpay really sends (T-164); comes from the Test Mode run | W3.5 | W5.1, W4.2 | matrix row, and W3.5 | TEST, independent cases; real reasons from W5.1 |
| **F-08** | catalogue F | Risk list and work queue | `services/recovery_case_queue_service.py`, `services/recovery_dashboard_service.py` | always on. API; `/` and `/cases`, at most 100 cases | PARTIAL; TEST, browser (wording) | priority inputs, paging, other kinds of work in one queue | W1.6, W1.9, W6.4 | W1.1, W1.5, W1.2 | matrix row, and W6.4 | browser |
| **F-09** | catalogue F | Rail health and pause in an outage | `domain/incidents/detector.py`, `services/incident_persistence.py`, `services/outage_resumption.py` | own detector on; an active HIGH or CRITICAL outage really blocks. `incident`; `/intelligence` shows the older view | PARTIAL; TEST | page for source, history and restart; starts only from 20 attempts in 5 minutes, so a small shop never sees it | W4.2 | W0.1 | matrix row, and W4.2 | TEST; one real signed notice in W5.3 |
| **F-10** | catalogue F | Who is affected by an outage | `domain/incidents/`, `services/outage_review_service.py` | on. API without a page | PARTIAL; TEST | Razorpay's bank fields not confirmed; page | W3.5, W4.2, W6.5 | W5.1, W0.1, W4.1 | matrix row, and W6.5 | browser |
| **F-11** | catalogue F | Read-only evidence tools | `services/purchase_investigation_tools.py`, `services/recovery_investigation_tools.py` | only when an operator asks; switch off. `investigation`; stored results on the case page | PARTIAL; TEST | real provider evidence behind the older tools | W3.4 | W3.1 | matrix row, and W3.4 | REAL MODEL, once, declared before |
| **F-12** | catalogue F | Investigator that looks things up in steps | `services/recovery_investigator_service.py`, `services/focused_investigation.py` | **closed**: no gate can be passed by a setting. yes; partly on the case page | PARTIAL; TEST; REAL MODEL failed twice | it used no tool in pilot 2; needs another design (audit, part 8) | W3.4 | W3.1 | matrix row, and W3.4 | REAL MODEL, once, declared before |
| **F-13** | catalogue F | Claims tied to evidence | `domain/customer_messages/claims.py`, `domain/purchase_investigation/` | reader: saved answers only. `customer_message`; API without a page | PARTIAL; TEST; REAL MODEL (messages) | independent messages; page | W2.8, W3.2, W3.3 | W1.9, W0.2, W2.7, W6.2 | matrix row, and W3.3 | REAL MODEL, in Test Mode only |
| **F-14** | catalogue F | Code checks the meaning of each claim | `domain/customer_messages/claims.py`, `domain/purchase_investigation/advice.py` | on for every AI answer that is stored. stored; rejected claims not on a page | PARTIAL; TEST | wrong conclusions from right evidence are not caught in every case | W3.4 | W3.1 | matrix row, and W3.4 | REAL MODEL, once, declared before |
| **F-15** | catalogue F | Stops and asks when it does not know | `services/customer_message_service.py`, `domain/customer_messages/ai_modes.py` | rules on. API without a page | PARTIAL; TEST; REAL MODEL 1 of 2 | score on unseen messages | W2.7, W2.8, W3.2 | W0.1, W1.9, W0.2 | matrix row, and W3.2 | real messages of people, then REAL MODEL |
| **F-16** | catalogue F | Messages within consent, and a drafter | `services/recovery_message_executor.py`, `services/contact_permission_service.py`, `integrations/resend/recovery_email.py` | fixed texts on; **no drafter exists**. `contact_permission`; consent on the case page | PARTIAL; TEST | the drafter itself; delivery state; a real channel for shops | W2.1, W2.2, W2.10, W4.8 | W0.3, W0.1, W3.5, W4.2 | matrix row, and W4.8 | TEST, then REAL MODEL once |
| **F-17** | catalogue F | Explanations from evidence | `services/recovery_decision_service.py`, `services/recovery_case_detail_service.py` | on. API; partly on the case page | PARTIAL; TEST | `/decisions` and `/looks` have no page | W3.6, W6.3 | W3.1, W1.1, W2.4 | matrix row, and W6.3 | browser, pictures read by a person |
| **F-18** | catalogue F | Only allowed steps, without coordinates | `domain/recovery/intervention.py`, `services/recovery_options.py` | on. `recovery_decision`; API without a page | PARTIAL; TEST | 8 of 10 steps wait, stop or ask; another method or time cannot be carried out (T-24) | W4.3, W4.5 | W1.3, W4.4, W3.3 | matrix row, and W4.5 | REAL MODEL, declared; SIMULATION first |
| **F-19** | catalogue F | Rank steps by expected net money | `services/shadow_learning.py`, `domain/strategy/`, `domain/experiments/` | off, and held out of force by the database. `intelligence`; API without a page | NOT IMPLEMENTED; SIMULATION, TEST | EFF-04 was answered "no" for now; needs real outcomes | W4.6 | W2.1, W4.4 | matrix row, and W4.6 | SIMULATION now; real customers later |
| **F-20** | catalogue F | Rule engine decides | `domain/recovery/policy.py` | always on. yes; case page | VERIFIED; TEST | Test Mode | W8.1 | W1.4, W1.6, W1.7, W1.8, W2.2, W2.3, W2.7, W2.9, W2.5, W2.11, W2.12, W3.3, W3.4, W3.7, W4.5, W4.6, W4.8, W4.9, W5.2, W5.3, W5.4, W5.6, W6.1, W6.9, W6.10, W7.1, W7.2, W7.3, W7.4, W7.7 | matrix row, and W8.1 | TEST and TEST MODE, apart |
| **F-21** | catalogue F | Safety controls with versions | `services/recovery_stop_service.py` | emergency stop on. `recovery_stop`; `/safety-controls` | PARTIAL; TEST, browser | other limits cannot be edited with version and history | W1.8, W6.6 | W1.5, W1.4, W3.1 | matrix row, and W6.6 | browser |
| **F-22** | catalogue F | Approval tied to the facts | `services/recovery_approval_service.py` | always on. `recovery`; `/reviews` | VERIFIED; TEST, browser | who decided is free text, not a proven identity | W1.5, W6.2 | W0.3, W1.9, W2.8 | matrix row, and W6.2 | browser, pictures read by a person |
| **F-23** | catalogue F | Queue for people | `services/exception_queue_service.py`, `api/routes/recovery_dashboard.py` | approvals on. API; `/reviews` shows approvals only | PARTIAL; TEST, browser | messages, promises, late payments, exceptions have no page | W1.9, W2.8, W6.2 | W1.1, W1.5, W0.2 | matrix row, and W6.2 | browser, pictures read by a person |
| **F-24** | catalogue F | Intent saved before each call | `services/recovery_action_executor.py` | always on. yes; case page | VERIFIED; TEST, crash tests | Test Mode | W8.1 | W1.4, W1.6, W1.7, W1.8, W2.2, W2.3, W2.7, W2.9, W2.5, W2.11, W2.12, W3.3, W3.4, W3.7, W4.5, W4.6, W4.8, W4.9, W5.2, W5.3, W5.4, W5.6, W6.1, W6.9, W6.10, W7.1, W7.2, W7.3, W7.4, W7.7 | matrix row, and W8.1 | TEST and TEST MODE, apart |
| **F-25** | catalogue F | Life of a payment link | `integrations/razorpay/payment_links.py`, `services/link_withdrawal.py` | on with a test key. yes; case page | PARTIAL; TEST; TEST MODE only with older code, not kept | create, read, cancel, expire once in Test Mode; one link request met HTTP 429 in M1 | W4.3, W5.1, W5.3 | W1.3, W1.1, W1.2, W1.10 | matrix row, and W5.3 | TEST MODE on a named commit of `main` |
| **F-26** | catalogue F | No second link after a crash | `services/recovery_action_executor.py` | always on. yes | VERIFIED; TEST, crash tests | the answer to a repeated reference in Test Mode | W8.1 | W1.4, W1.6, W1.7, W1.8, W2.2, W2.3, W2.7, W2.9, W2.5, W2.11, W2.12, W3.3, W3.4, W3.7, W4.5, W4.6, W4.8, W4.9, W5.2, W5.3, W5.4, W5.6, W6.1, W6.9, W6.10, W7.1, W7.2, W7.3, W7.4, W7.7 | matrix row, and W8.1 | TEST and TEST MODE, apart |
| **F-27** | catalogue F | Money ledger from provider evidence | `services/recovery_outcome_batch.py`, `services/payment_refund_service.py`, `services/money_difference_monitor.py` | on. `recovery_outcome`; `/outcomes` | PARTIAL; TEST | T-135, T-148, T-150, T-174; **a dispute after recovery changes nothing (audit, part 5)** | W1.1, W1.2 | W0.3 | matrix row, and W1.2 | TEST, then W5.3 |
| **F-28** | catalogue F | Receipt that shows tampering | `services/recovery_receipt_builder.py`, `services/recovery_receipt_service.py` | on. `recovery_receipt`; API without a page | PARTIAL; TEST | page; dispute is not in it; a shop cannot reach the check on the public entry | W1.1, W1.2, W1.3, W6.3, W6.8 | W0.3, W2.4, W3.6 | matrix row, and W6.8 | browser |
| **F-29** | catalogue F | Clear rules for stopping | `services/recovery_limits.py` | always on. yes; case page | VERIFIED; TEST, browser | Test Mode | W8.1 | W1.4, W1.6, W1.7, W1.8, W2.2, W2.3, W2.7, W2.9, W2.5, W2.11, W2.12, W3.3, W3.4, W3.7, W4.5, W4.6, W4.8, W4.9, W5.2, W5.3, W5.4, W5.6, W6.1, W6.9, W6.10, W7.1, W7.2, W7.3, W7.4, W7.7 | matrix row, and W8.1 | TEST and TEST MODE, apart |
| **F-30** | catalogue F | Repeatable scenario lab | `app/simulation/` | command line. own databases | PARTIAL; SIMULATION | 2.6 locked | W4.7 | W4.4 | matrix row, and W4.7 | SIMULATION |
| **F-31** | catalogue F | Fair comparison with simple rules | `app/simulation/` | command line. `/two-futures` API without a page | PARTIAL; SIMULATION: product is behind | 2.6, comparison after AI | W4.7 | W4.4 | matrix row, and W4.7 | SIMULATION |
| **F-32** | catalogue F | Comparison as a "race" on screen | none | none. data: `api/routes/two_futures.py` | NOT IMPLEMENTED; none | the page | W6.5, W6.9 | W4.1, W4.2, W5.3 | matrix row, and W6.9 | browser |
| **F-33** | catalogue F | Money split without overlap | `services/recovery_dashboard_service.py` | on. `/outcomes` | PARTIAL; TEST | one exact split into parts on the page | W4.9, W6.4 | W4.1, W1.1, W1.2, W1.9 | matrix row, and W6.4 | browser |
| **F-34** | catalogue F | Random stories against the safety rules | `tests/test_random_event_sequences_integration.py`, `tests/test_wider_random_stories_integration.py` | CI. none needed | VERIFIED; TEST | disputes after recovery are not in the stories | W1.10, W5.6 | W0.1, W1.1, W1.2, W1.3, W2.6 | matrix row, and W5.6 | TEST, replay of a documented event |
| **F-35** | catalogue F | Panel for controlled faults | none | none. none | NOT IMPLEMENTED; none | `DEC-045`; the process tests cover the safety aim | deferred by the owner: `FUTURE-FEATURES.md` | - | written when it comes back | comes back by a decision of the owner |
| **F-36** | catalogue F | Test of AI quality and attacks | `app/evaluation/messages/`, `app/evaluation/investigations/` | command line. command line; no page | BROKEN; REAL MODEL, invented messages | protected messages by other people; investigator failed | W3.1, W3.2, W3.7, W6.5 | W0.2, W0.1, W4.1, W4.2 | matrix row, and W6.5 | browser |
| **F-37** | catalogue F | Results anybody can rebuild | `python -m app.simulation check` | command line. `/evaluations` is a fixed list and reads no result | PARTIAL; SIMULATION | page of task 2.8 | W4.1, W6.5 | W0.1, W4.2 | matrix row, and W6.5 | browser |
| **F-38** | catalogue F | Guided live run in Test Mode | `services/payment_lab_live_run_service.py` | on with a test key. `payment_lab`; `/payment-lab`, not browser tested | PARTIAL; TEST; older TEST MODE runs not kept | a full run with today's version | W5.1, W5.3, W6.9, W7.6 | W1.1, W1.2, W1.3, W1.10, W4.1, W7.3 | matrix row, and W7.6 | a person outside |
| **F-39** | catalogue F | Overview for the shop | `api/routes/recovery_dashboard.py` | on. `/` | PARTIAL; TEST, browser (wording) | all kinds of work, extra money, states | W6.4 | W1.1, W1.2, W1.9 | matrix row, and W6.4 | browser |
| **F-40** | catalogue F | One page with the whole investigation | `web: app/cases/[caseId]/page.tsx` | on. yes | PARTIAL; browser, also 390 px | diagnosis, options, receipt, looks, one timeline | W2.4, W6.3 | W2.1, W1.1, W3.6 | matrix row, and W6.3 | browser, pictures read by a person |
| **F-41** | catalogue F | Page for rail health | `web: app/intelligence/page.tsx` | on. uses the older `/incidents` | PARTIAL; browser (wording) | `/outages` has no page; only the newest case is shown | W6.5 | W4.1, W4.2 | matrix row, and W6.5 | browser |
| **F-42** | catalogue F | Page for safety controls | `web: app/safety-controls/page.tsx` | on. yes | PARTIAL; browser | 15 rules are typed in by hand; AI modes, limits, budgets | W1.8, W6.6 | W1.5, W1.4, W3.1 | matrix row, and W6.6 | browser |
| **F-43** | catalogue F | Page for outcomes | `web: components/outcome-ledger.tsx` | on. yes | PARTIAL; browser | **wrong words for the original-order way (audit, part 7)**; extra money | W6.1, W6.4 | W0.1, W1.1, W1.2, W1.9 | matrix row, and W6.4 | browser |
| **F-44** | catalogue F | Page that checks a receipt | `api/routes/recovery_receipts.py` | API on. API without a page | PARTIAL; TEST (backend) | the page and a tamper demo | W1.3, W6.8 | W1.1 | matrix row, and W6.8 | browser |
| **F-45** | catalogue F | Replay of a verified run | `api/routes/payment_lab_status.py`, `web: components/live-recovery-command.tsx` | only inside a started run. API `/replays/latest` | NOT IMPLEMENTED; none for today's version | no saved run of today's version; not on the start screen | W6.9 | W5.3, W4.1 | matrix row, and W6.9 | browser |
| **F-46** | catalogue F | Protected access | `api/reviewer_access.py`, `web: lib/operator-proxy.ts` | on. `/access` | PARTIAL; TEST, browser | one shared code, no person, no roles; limits are lost at a restart | W1.5, W7.2, W7.4, W7.5 | W0.3, W7.3, W1.8, W7.1, W6.9 | matrix row, and W7.5 | TEST MODE on the host |
| **F-47** | catalogue F | Health, tracing, clean logs | `api/routes/health.py`, `services/operational_queue_service.py` | on. API; workers on a page, queues not | PARTIAL; TEST | no request ID, no global log filter, no alarms | W6.6, W7.1, W7.2, W7.7 | W1.4, W1.8, W3.1, W0.3, W1.5, W1.9, W2.1 | matrix row, and W7.7 | TEST |
| **F-48** | catalogue F | Starts from a fresh clone | `compose.app.yaml`, `compose.demo.yaml` | on. README | PARTIAL; TEST, CI on Linux | a person from outside; matrix row is behind the code | W6.10, W7.6 | W6.2, W6.3, W6.4, W6.5, W6.6, W6.7, W6.8, W6.9, W7.3 | matrix row, and W7.6 | a person outside |
| **F-49** | catalogue F | Protected hosted demo | none | none. none | NOT IMPLEMENTED; none | host, HTTPS, security, `DEC-029` | W7.5 | W7.1, W7.2, W6.9 | matrix row, and W7.5 | TEST MODE on the host |
| **F-50** | catalogue F | README, video, submission | `README.md` | none. none | NOT IMPLEMENTED; none | video, threat model, package, release gate | W8.2, W8.3, W8.5 | W8.1, W6.9 | matrix row, and W8.5 | owner |
| **AR-01** | accepted direction | Recovery on the original order | `services/original_order_service.py`, `services/shop_delivery_service.py`, `api/routes/pay_addresses.py` | off; one shop; 24 h wait stays. `original_order`; `/r/[page]` | PARTIAL; TEST, real processes; TEST MODE: same-order proof only, 2 orders | real delivery by a shop (T-162), rest of M1, rules 1 and 2, 20 purchases | W2.6, W5.2, W5.3, W5.4, W6.7 | W2.1, W0.3, W5.1, W1.1, W1.2, W1.3, W1.10, W2.10 | matrix row, and W6.7 | browser; W5.3 |
| **AR-02** | accepted direction | Diagnosis from Razorpay's fields | `services/payment_diagnosis_service.py`, `services/shadow_diagnosis.py` | off. `failure_diagnoses`; API, no page | PARTIAL; TEST; model never asked | no plan reads it; cases of another author (T-160) | W3.5, W6.3 | W5.1, W4.2, W1.1, W2.4, W3.6 | matrix row, and W6.3 | browser, pictures read by a person |
| **AR-03** | accepted direction | AI strategist in the decision path | `services/recovery_strategy_service.py`, `services/decision_intelligence.py` | closed. stored; no page | PARTIAL; TEST with a stand-in; SIMULATION | never asked a model; two possible steps are missing; EFF-03 | W4.3, W4.4, W4.5 | W1.3, W3.5, W3.3 | matrix row, and W4.5 | REAL MODEL, declared; SIMULATION first |
| **AR-04** | accepted direction | Expected value | `app/simulation/commercial/value.py`, `services/shadow_learning.py` | off. stored, `NOT_CALIBRATED` | PARTIAL; SIMULATION | real outcomes | W4.6 | W2.1, W4.4 | matrix row, and W4.6 | SIMULATION now; real customers later |
| **AR-05** | accepted direction | Simulation that reacts | `app/simulation/commercial/` | command line. none | PARTIAL; SIMULATION, small run and one larger comparison | review; its world is assumed, not observed | W4.1, W4.7 | W0.1, W4.4 | matrix row, and W4.7 | SIMULATION |
| **AR-06** | accepted direction | Fewer needless reviews | `domain/exceptions/rules.py`, `services/exception_queue_service.py` | off. API without a page | PARTIAL; TEST; effect not measured | EFF-05 not run by decision (`DEC-275`) | W1.9, W4.9 | W1.1, W1.5, W4.1 | matrix row, and W4.9 | SIMULATION from saved runs; real times later |
| **AR-07** | accepted direction | Less waiting | `core/config.py` (`original_order_early_opening_enabled`) | refused. none | NOT IMPLEMENTED; TEST: the refusal only | no-go (`DEC-309`); needs Razorpay's written answer | W2.11, W5.5 | W2.10 | matrix row, and W5.5 | decision about the 24 hours only after an answer |
| **AR-08** | accepted direction | Abandoned checkout | `services/abandoned_checkout_service.py`, `domain/abandoned/rules.py` | off. list by API, no page | PARTIAL; TEST | own kind of case, message rule, comparison | W1.6 | W1.1 | matrix row, and W1.6 | TEST |
| **AR-09** | accepted direction | Razorpay's downtime notices | `services/payment_outage_notices.py`, `services/provider_downtime_service.py` | two switches off; regular reads refused. yes; API, no page | PARTIAL; TEST, made-up notices | one real notice from the simulator of the Dashboard | W4.2, W5.3, W6.5 | W0.1, W5.1, W1.1, W1.2, W1.3, W1.10, W4.1 | matrix row, and W6.5 | browser |
| **AR-10** | accepted direction | Results to and endings from the shop | `services/shop_delivery_service.py`, `services/purchase_ending_service.py` | only with the original-order switch. `purchase_ending`, `merchant_deliveries`; late payments without a page | PARTIAL; TEST, real processes | **no result on the general link way; dispute and part refund after success (audit, part 5)** | W1.1, W1.2, W1.3, W5.3 | W0.3, W5.1, W1.10 | matrix row, and W5.3 | TEST MODE on a named commit of `main` |
| **AR-11** | accepted direction | Extra money against a control group | `domain/experiments/`, `services/commercial_measurement_service.py` | off. `intelligence`; API without a page | PARTIAL; SIMULATION; TEST | control group in force; real customers | W4.6, W6.4 | W2.1, W4.4, W1.1, W1.2, W1.9 | matrix row, and W6.4 | browser |
| **AR-12** | accepted direction | A shop connected end to end | `apps/sample-shop/shop.py`, `services/shop_identity_service.py` | one shop by environment settings. no onboarding page or API | PARTIAL; TEST, 8 of 8 rows, simulated Razorpay | Test Mode; a stranger; more than one shop | W1.3, W5.3, W7.3 | W1.1, W5.1, W1.2, W1.10, W1.5 | matrix row, and W7.3 | TEST; a stranger in W7.6 |
| **AR-13** | accepted direction | "May I collect?" for other agents | `api/routes/collect_guard.py`, `app/api/guard_mcp.py`, `services/collect_guard_service.py` | two switches off. `guard_query`; API and MCP, no page | PARTIAL; TEST; SIMULATION 3 of 5 criteria missed, twice | unknown orders; T-125 | W1.7 | W0.1 | matrix row, and W1.7 | TEST; SIMULATION only with its own yes |
| **AR-14** | accepted direction | Promise to pay | `services/payment_promise_service.py`, `api/routes/promises.py` | off; a person confirms each day. `payment_promise`; API, **no page for the person who must decide** | PARTIAL; TEST; date rules missed on unseen messages | independent messages (T-84, T-87, T-123) | W0.2, W2.6, W2.7, W2.9, W2.12, W3.2, W3.3, W6.2 | W2.1, W0.3, W0.1, W2.8, W1.9 | matrix row, and W6.2 | browser, pictures read by a person |
| **AR-15** | accepted direction | Test from webhook to ledger | `tests/test_whole_way_integration.py` | CI. none needed | VERIFIED; TEST, real processes in CI | Test Mode | W1.10, W5.3, W5.6, W8.1 | W0.1, W5.1, W1.1, W1.2, W1.3, W2.6, W1.4, W1.6, W1.7, W1.8, W2.2, W2.3, W2.7, W2.9, W2.5, W2.11, W2.12, W3.3, W3.4, W3.7, W4.5, W4.6, W4.8, W4.9, W5.2, W5.4, W6.1, W6.9, W6.10, W7.1, W7.2, W7.3, W7.4, W7.7 | matrix row, and W8.1 | TEST and TEST MODE, apart |
| **AR-16** | accepted direction | Notice about a waiting approval | `services/approval_notice_service.py`, `integrations/resend/approval_notices.py` | off; default way is "simulated". `approval_notice`; **its link has no page** | PARTIAL; TEST with a stand-in mail server | page, sender, one receiver | W6.2 | W1.9, W2.8 | matrix row, and W6.2 | browser, pictures read by a person |
| **AR-17** | accepted direction | Four modes for each AI part | `services/customer_message_ai_modes.py`, `services/ai_part_runtime.py` | off; `assist` and `live` closed in code. API without a page | PARTIAL; TEST | a recorded gate, a budget, the page | W0.2, W3.1, W3.3, W6.6 | W3.2, W2.7, W2.8, W6.2, W1.4, W1.8 | matrix row, and W6.6 | browser |
| **AR-18** | accepted direction | Leak brief | none | none. none | NOT IMPLEMENTED; none | after diagnosis | W4.8, W6.5 | W3.5, W2.10, W4.2, W4.1 | matrix row, and W6.5 | browser |
| **AR-19** | accepted direction | Containers, one process for all workers | `compose.app.yaml`, `app/workers/all_workers.py` | on. none needed | PARTIAL; TEST, CI | a stranger; a host | W7.6 | W6.9, W7.3 | matrix row, and W7.6 | a person outside |
| **AR-20** | accepted direction | Shop name and order number in every text | `services/recovery_action_executor.py`, `services/shop_order_numbers.py` | on. page right | PARTIAL; TEST for the page | link text still says "ReclaimRail recovery for payment pay_…" (T-38); mail of the lab | W2.2, W2.10, W6.7 | W2.1, W0.1, W2.6 | matrix row, and W6.7 | browser; W5.3 |
| **AR-21** | accepted direction | Link check follows its settings | `app/workers/recovery_outcome_worker.py` | always on. none needed | VERIFIED; TEST | a faster pace is the owner's choice | W1.10 | W0.1 | matrix row, and W1.10 | TEST |
| **DEMO-01** | demonstration | Real failure becomes a case | `studies/test_mode_run/` | waits for the Test Mode run. case page | PARTIAL; TEST | the run | W5.1, W6.9 | W5.3, W4.1 | matrix row, and W6.9 | browser |
| **DEMO-02** | demonstration | Investigation with checked claims | see F-11 to F-18 | rules only. case page, partly | PARTIAL; TEST | model gate or an honest rule fallback on the page | W3.4, W6.3 | W3.1, W1.1, W2.4, W3.6 | matrix row, and W6.3 | browser, pictures read by a person |
| **DEMO-03** | demonstration | Policy and approval of the same case | see F-20 to F-23 | on. `/reviews` | PARTIAL; TEST, browser | same case in Test Mode | W5.1 | - | matrix row, and W5.1 | TEST MODE at `7d96f44` |
| **DEMO-04** | demonstration | Official link, paid | see F-24 to F-26 | waits for the run. case page | PARTIAL; TEST | the run | W5.1 | - | matrix row, and W5.1 | TEST MODE at `7d96f44` |
| **DEMO-05** | demonstration | Exactly one counted outcome | see F-27 | waits for the run. `/outcomes` | PARTIAL; TEST | the run | W5.1, W5.4 | W5.3 | matrix row, and W5.4 | TEST MODE |
| **DEMO-06** | demonstration | One case safely blocked | see F-29 | waits for the run. case page | PARTIAL; TEST | the run | W5.1 | - | matrix row, and W5.1 | TEST MODE at `7d96f44` |
| **DEMO-07** | demonstration | Five clear pages | `web: app/` | on. yes | PARTIAL; browser, partly | all states, sizes, inspected pictures | W6.4, W6.9, W6.10 | W1.1, W1.2, W1.9, W5.3, W4.1, W6.2, W6.3, W6.5, W6.6, W6.7, W6.8 | matrix row, and W6.10 | browser, pictures read by a person |
| **DEMO-08** | demonstration | Rules against AI, same information | `app/evaluation/`, `app/simulation/` | no page. `/evaluations` shows neither old nor new totals | BROKEN; REAL MODEL and SIMULATION files exist | the page; an AI arm with money effect | W4.1, W6.5 | W0.1, W4.2 | matrix row, and W6.5 | browser |
| **DEMO-09** | demonstration | AI names the cause | see AR-02 | off. stored, no page | NOT IMPLEMENTED; rules 24 of 24 TEST; model never asked | independent cases, a gate | W3.5 | W5.1, W4.2 | matrix row, and W3.5 | TEST, independent cases; real reasons from W5.1 |
| **DEMO-10** | demonstration | Step fits the cause | see AR-03 | off. stored, no page | PARTIAL; TEST | diagnosis in the plan; EFF-03 | W4.4, W4.5 | W4.3, W3.5, W3.3 | matrix row, and W4.5 | REAL MODEL, declared; SIMULATION first |
| **DEMO-11** | demonstration | Prepared message that is not sent | none | none. none | PARTIAL; fixed texts only | drafter with a check; optional | W4.8 | W3.5, W2.10, W4.2 | matrix row, and W4.8 | TEST, then REAL MODEL once |
| **DEMO-12** | demonstration | Receipt check before release | see F-28, F-44 | API on. no page | PARTIAL; TEST (backend) | page | W6.8 | W1.3 | matrix row, and W6.8 | browser |
| **EFF-01** | effect gate | Diagnosis without a message | `benchmarks/diagnosis/` | gate. none | PARTIAL; TEST: 24 of 24, same author as the rules | cases of another author; AI part | W3.5 | W5.1, W4.2 | matrix row, and W3.5 | TEST, independent cases; real reasons from W5.1 |
| **EFF-02** | effect gate | Investigator adds something | `app/evaluation/investigations/` | gate. none | PARTIAL; REAL MODEL: failed twice, 1 of 6 | another design, then a new declared test | W3.4 | W3.1 | matrix row, and W3.4 | REAL MODEL, once, declared before |
| **EFF-03** | effect gate | Better step and time | `app/simulation/commercial/` | gate. none | NOT IMPLEMENTED; SIMULATION: not met, Rs +165 a set, −405 to +736 | approval; real outcomes | W4.5, W4.7 | W4.4, W3.3 | matrix row, and W4.7 | SIMULATION |
| **EFF-04** | effect gate | Can expected value rank? | same | gate. none | PARTIAL; SIMULATION: "no" for now | EFF-03 | W4.6 | W2.1, W4.4 | matrix row, and W4.6 | SIMULATION now; real customers later |
| **EFF-05** | effect gate | Fewer reviews | `studies/exception_approvals/` | gate. none | NOT IMPLEMENTED; declared, not run | closed by `DEC-275`; a new design needs a new decision | W1.9, W4.9 | W1.1, W1.5, W4.1 | matrix row, and W4.9 | SIMULATION from saved runs; real times later |
| **EFF-06** | effect gate | Less waiting | none | gate. none | NOT IMPLEMENTED; step 1 has no evidence | Razorpay's answer | W5.2, W5.3, W5.5 | W5.1, W1.1, W1.2, W1.3, W1.10 | matrix row, and W5.5 | decision about the 24 hours only after an answer |
| **EFF-07** | effect gate | What AI adds each day | none | gate. none | NOT IMPLEMENTED; 0 shown | AI in use, then unseen cases | W2.7, W2.12, W3.2, W8.4 | W0.1, W0.3, W0.2, W8.1, W8.2, W7.5, W7.6, W4.7, W5.5 | matrix row, and W8.4 | all kinds, apart |
| **EFF-08** | effect gate | More income for the shop | `app/simulation/` | gate. none | PARTIAL; SIMULATION: not met, Rs −12,436 a set against simple rules, −27,405 to +2,533; +24,020 against nothing | real control group | W4.7, W8.4 | W4.4, W8.1, W8.2, W7.5, W7.6, W5.5 | matrix row, and W8.4 | all kinds, apart |
| **EFF-09** | effect gate | A shop end to end | `apps/sample-shop/` | gate. yes | PARTIAL; TEST: 8 of 8 rows | Test Mode; a stranger | W1.3, W5.3, W5.4, W7.3, W7.6, W8.1 | W1.1, W5.1, W1.2, W1.10, W1.5, W6.9, W1.4, W1.6, W1.7, W1.8, W2.2, W2.3, W2.7, W2.9, W2.5, W2.11, W2.12, W3.3, W3.4, W3.7, W4.5, W4.6, W4.8, W4.9, W5.2, W5.6, W6.1, W6.10, W7.1, W7.2, W7.4, W7.7 | matrix row, and W8.1 | TEST and TEST MODE, apart |
| **EFF-10** | effect gate | Each outcome leads to a new look | `services/decision_intelligence.py` | gate. API without a page | PARTIAL; TEST | dispute after success | W1.1, W1.2, W5.6 | W0.3, W1.3, W2.6 | matrix row, and W5.6 | TEST, replay of a documented event |
| **OP-01** | review of 25 Dec. | Safe resume | see AR-01 | off. yes | see AR row; see AR-01 | see AR-01 | W5.2, W5.3 | W5.1, W1.1, W1.2, W1.3, W1.10 | matrix row, and W5.3 | TEST MODE on a named commit of `main` |
| **OP-02** | review of 25 Dec. | Status before a request | `services/` none | none. none | see AR row; none | a message rule (RR-10); research found no proven gain | W2.11 | W2.10 | matrix row, and W2.11 | decision of the owner |
| **OP-03** | review of 25 Dec. | May I collect? | see AR-13 | off. yes | see AR row; see AR-13 | see AR-13 | W1.7 | W0.1 | matrix row, and W1.7 | TEST; SIMULATION only with its own yes |
| **OP-04** | review of 25 Dec. | Extra money | see AR-11 | off. yes | see AR row; see AR-11 | see AR-11 | W4.6 | W2.1, W4.4 | matrix row, and W4.6 | SIMULATION now; real customers later |
| **OP-05** | review of 25 Dec. | Promise to pay | see AR-14 | off. yes | see AR row; see AR-14 | see AR-14 | W2.9 | W2.6, W2.8 | matrix row, and W2.9 | TEST; dates in text on independent messages (W3.2) |
| **OP-06** | review of 25 Dec. | Warn before authorised money returns | none | optional. none | NOT IMPLEMENTED; none | manual capture; end of the window was never observed | W4.10 | W5.2 | matrix row, and W4.10 | TEST; observation in W5.2 |
| **OP-07** | review of 25 Dec. | Check of a shop's connection | parts in `studies/test_mode_run/preflight.py` | optional. none | NOT IMPLEMENTED; none | own page and seeded faults | W7.3 | W1.3, W1.5 | matrix row, and W7.3 | TEST; a stranger in W7.6 |
| **OP-08** | review of 25 Dec. | Do-not-contact list | stops for a person exist | none. none | NOT IMPLEMENTED; none | privacy design | deferred by the owner: `FUTURE-FEATURES.md` | - | written when it comes back | comes back by a decision of the owner |
| **OP-09** | review of 25 Dec. | B2B receivables | none | none. none | NOT IMPLEMENTED; none | invoices, due dates, other consent | deferred by the owner: `FUTURE-FEATURES.md` | - | written when it comes back | comes back by a decision of the owner |
| **OP-10** | review of 25 Dec. | Subscriptions | none | none. none | NOT IMPLEMENTED; none | Razorpay retries these itself | deferred by the owner: `FUTURE-FEATURES.md` | - | written when it comes back | comes back by a decision of the owner |
| **OP-11** | review of 25 Dec. | Voice in Hinglish | none | none. none | NOT IMPLEMENTED; none | telephone rules, recordings | deferred by the owner: `FUTURE-FEATURES.md` | - | written when it comes back | comes back by a decision of the owner |
| **OP-12** | review of 25 Dec. | Second payment provider | `integrations/razorpay/` | interface only. none | NOT IMPLEMENTED; none | second adapter and its truth rules | deferred by the owner: `FUTURE-FEATURES.md` | - | written when it comes back | comes back by a decision of the owner |
| **AR-22** | restored or new | Real channels and the life of a message | see matrix row | not in use | PARTIAL | e-mail of the Payment Lab and links of Razorpay; only "accepted" and "unknown" (T-208, T-209) | W2.1, W2.3 | W0.3 | matrix row, and W2.3 | TEST; observation in W5.3 |
| **AR-23** | restored or new | One record of everything said about a purchase | see matrix row | not in use | NOT IMPLEMENTED | facts are spread (T-210) | W2.4 | W2.1 | matrix row, and W2.4 | TEST; page in W6.3 |
| **AR-24** | restored or new | What a customer prefers | see matrix row | not in use | NOT IMPLEMENTED | two closed words as evidence (T-159) | W2.5 | W2.4, W2.6 | matrix row, and W2.5 | TEST |
| **AR-25** | restored or new | The customer can answer on the page | see matrix row | not in use | NOT IMPLEMENTED | only the page of the sample shop passes messages on | W2.6, W6.7 | W2.1, W0.3, W2.10 | matrix row, and W6.7 | browser; W5.3 |
| **AR-26** | restored or new | Precautionary pause for a stop that only a model saw | see matrix row | not in use | PARTIAL | most of `assist` is built and closed by its gates (T-200) | W2.12 | W2.7, W0.3 | matrix row, and W2.12 | TEST; real use only after W3.2 and W3.3 |
| **AR-27** | restored or new | A dispute changes the recovered money, the result and the receipt | see matrix row | not in use | NOT IMPLEMENTED | events are stored; no effect after a recovery (T-201) | W1.1 | W0.3 | matrix row, and W1.1 | TEST, then W5.3 with the prepared test disputes, labelled |
| **AR-28** | restored or new | Operators with a name and a role, and a record of security events | see matrix row | not in use | PARTIAL | one shared code (T-206); refused Razorpay events only | W1.5 | W0.3 | matrix row, and W1.5 | TEST, security read by V |
| **AR-29** | restored or new | An operator replays one dead event | see matrix row | not in use | PARTIAL | service and tests, no way to start it (T-203) | W1.4 | W1.5 | matrix row, and W1.4 | TEST; page in W6.6 |
| **AR-30** | restored or new | Connect a shop | see matrix row | not in use | NOT IMPLEMENTED | one shop by settings; data of accounts is kept apart in tests | W7.3, W7.4 | W1.3, W1.5, W1.8 | matrix row, and W7.4 | TEST, read by V |
| **AR-31** | restored or new | Only ways to pay that the shop has, the fitting one first | see matrix row | not in use | NOT IMPLEMENTED | Checkout gets no display settings (T-195) | W4.3 | W1.3 | matrix row, and W4.3 | TEST; what Checkout shows is seen in W5.3 |
| **AR-32** | restored or new | A fixed table chooses the step | see matrix row | not in use | NOT IMPLEMENTED | `PACKAGE-5-DECISION-TABLE.md` | W4.4 | W4.3, W3.5 | matrix row, and W4.4 | TEST, then SIMULATION (W4.7) |
| **AR-33** | restored or new | Annoyance and staff work are counted beside the money | see matrix row | not in use | PARTIAL | messages and tasks are counted in saved simulations | W4.9 | W4.1 | matrix row, and W4.9 | SIMULATION from saved runs; real times later |

## Older phases, gates, orders and base

| ID | Source | Intended | State found | Evidence or gap | Package | Needs first | Accepted when | Final check |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **P14-01 to P14-07** | plan, phases 14 to 23 | contracts and safety rules | implemented and tested | TEST. Seven classes of `domain/recovery/contracts.py` are used by no product code | W8.1 | W1.4, W1.6, W1.7, W1.8, W2.2, W2.3, W2.7, W2.9, W2.5, W2.11, W2.12, W3.3, W3.4, W3.7, W4.5, W4.6, W4.8, W4.9, W5.2, W5.3, W5.4, W5.6, W6.1, W6.9, W6.10, W7.1, W7.2, W7.3, W7.4, W7.7 | W8.1 | TEST and TEST MODE, apart |
| **P15-01 to P15-12** | plan, phases 14 to 23 | evidence and versioned truth | implemented and tested | TEST | W8.1 | W1.4, W1.6, W1.7, W1.8, W2.2, W2.3, W2.7, W2.9, W2.5, W2.11, W2.12, W3.3, W3.4, W3.7, W4.5, W4.6, W4.8, W4.9, W5.2, W5.3, W5.4, W5.6, W6.1, W6.9, W6.10, W7.1, W7.2, W7.3, W7.4, W7.7 | W8.1 | TEST and TEST MODE, apart |
| **P16-01 to P16-09** | plan, phases 14 to 23 | webhooks, order, retry, dead letters | implemented and tested | TEST | W8.1 | W1.4, W1.6, W1.7, W1.8, W2.2, W2.3, W2.7, W2.9, W2.5, W2.11, W2.12, W3.3, W3.4, W3.7, W4.5, W4.6, W4.8, W4.9, W5.2, W5.3, W5.4, W5.6, W6.1, W6.9, W6.10, W7.1, W7.2, W7.3, W7.4, W7.7 | W8.1 | TEST and TEST MODE, apart |
| **P16-10** | plan, phases 14 to 23 | an operator replays one dead letter, with a reason | implemented but disconnected | **Recorded as complete in the archive.** `services/payment_event_replay.py:25` is tested, but no address, worker or script calls it | W1.4, W6.6 | W1.5, W1.8, W3.1 | W6.6 | browser |
| **P16-11 to P16-15, P16-17** | plan, phases 14 to 23 | locks, backoff, breaker, heartbeat | implemented and tested | TEST | W8.1 | W1.4, W1.6, W1.7, W1.8, W2.2, W2.3, W2.7, W2.9, W2.5, W2.11, W2.12, W3.3, W3.4, W3.7, W4.5, W4.6, W4.8, W4.9, W5.2, W5.3, W5.4, W5.6, W6.1, W6.9, W6.10, W7.1, W7.2, W7.3, W7.4, W7.7 | W8.1 | TEST and TEST MODE, apart |
| **P16-16** | plan, phases 14 to 23 | locks, backoff, breaker, heartbeat | implemented and tested | TEST | W7.7, W8.1 | W1.9, W2.1, W1.4, W1.6, W1.7, W1.8, W2.2, W2.3, W2.7, W2.9, W2.5, W2.11, W2.12, W3.3, W3.4, W3.7, W4.5, W4.6, W4.8, W4.9, W5.2, W5.3, W5.4, W5.6, W6.1, W6.9, W6.10, W7.1, W7.2, W7.3, W7.4 | W8.1 | TEST and TEST MODE, apart |
| **P17-01 to P17-05** | plan, phases 14 to 23 | tools, session, hypotheses, budgets | partially implemented | TEST; closed in the product | W3.4 | W3.1 | W3.4 | REAL MODEL, once, declared before |
| **P17-06 to P17-08, P17-10 to P17-12** | plan, phases 14 to 23 | answer format, prompt, fallback, privacy | partially implemented | TEST; the real model used no tool in pilot 2 | W3.4 | W3.1 | W3.4 | REAL MODEL, once, declared before |
| **P17-09** | plan, phases 14 to 23 | answer format, prompt, fallback, privacy | partially implemented | TEST; the real model used no tool in pilot 2 | W3.1, W3.4 | W0.2 | W3.4 | REAL MODEL, once, declared before |
| **P17-13 to P17-16** | plan, phases 14 to 23 | repeat, outdated, page, shadow | partially implemented | TEST; page partly | W3.4 | W3.1 | W3.4 | REAL MODEL, once, declared before |
| **P17B-01 to P17B-06, P17B-12, P17B-14, P17B-16 to P17B-17** | plan, phases 14 to 23 | preparation and safe limits of the model tests | implemented and tested | TEST and REAL MODEL smoke Matrix: VERIFIED. | W8.1 (keep) | - | matrix row, already met | stays green in CI; read once more in W8.1 |
| **P17B-07 to P17B-11, P17B-13, P17B-15, P17B-18 to P17B-24** | plan, phases 14 to 23 | quality thresholds and choice of a model | partially implemented | thresholds never met or never completed; moved to Stage 3 Matrix: PARTIAL. | W3.1 | W0.2 | matrix row, and W3.1 | TEST with invented providers |
| **P18-01 to P18-04** | plan, phases 14 to 23 | claims checked by code | partially implemented | TEST; independent proof missing | W3.4 | W3.1 | W3.4 | REAL MODEL, once, declared before |
| **P18-05, P18-06** | plan, phases 14 to 23 | confidence in parts, honest calibration | partially implemented | values are labelled `NOT_CALIBRATED`; no calibration | W3.6 | W3.1 | W3.6 | TEST; page in W6.3 |
| **P18-07, P18-08, P18-09** | plan, phases 14 to 23 | step without coordinates, trusted data, allowed list | partially implemented | TEST; missing steps T-24 | W3.6 | W3.1 | W3.6 | TEST; page in W6.3 |
| **P18-10** | plan, phases 14 to 23 | rank by money | shadow only | see F-19 | W4.6 | W2.1, W4.4 | W4.6 | SIMULATION now; real customers later |
| **P18-11** | plan, phases 14 to 23 | alternatives that were not chosen | partially implemented | stored; not on a page | W3.6 | W3.1 | W3.6 | TEST; page in W6.3 |
| **P18-12** | plan, phases 14 to 23 | where a ranking comes from | shadow only | stored | W4.6 | W2.1, W4.4 | W4.6 | SIMULATION now; real customers later |
| **P19-01 to P19-03, P19-05 to P19-08, P19-10** | plan, phases 14 to 23 | policy and approval | implemented and tested | TEST | W8.1 | W1.4, W1.6, W1.7, W1.8, W2.2, W2.3, W2.7, W2.9, W2.5, W2.11, W2.12, W3.3, W3.4, W3.7, W4.5, W4.6, W4.8, W4.9, W5.2, W5.3, W5.4, W5.6, W6.1, W6.9, W6.10, W7.1, W7.2, W7.3, W7.4, W7.7 | W8.1 | TEST and TEST MODE, apart |
| **P19-04** | plan, phases 14 to 23 | expiry and identity of the approver | partially implemented | expiry works. Identity: `reviewer_id` is free text (`api/routes/recovery_approvals.py:73`) | W1.5 | W0.3 | W1.5 | TEST, security read by V |
| **P19-09** | plan, phases 14 to 23 | two people for risky steps | explicitly deferred by owner | `DEC-045` | deferred by the owner: `FUTURE-FEATURES.md` | - | written when it comes back | comes back by a decision of the owner |
| **P20-01 to P20-10** | plan, phases 14 to 23 | durable provider calls and attribution | implemented and tested | TEST with a simulated Razorpay; one real run missing | W5.3 | W5.1, W1.1, W1.2, W1.3, W1.10 | W5.3 | TEST MODE on a named commit of `main` |
| **P21-01, P21-02, P21-03** | plan, phases 14 to 23 | trusted and untrusted text, strict tools | partially implemented | built and tested with other rows (F-11, F-18); the gate itself was never accepted | W3.7 | W0.1 | W3.7 | TEST, read by V |
| **P21-04** | plan, phases 14 to 23 | secrets and personal data removed | partially implemented | messages and AI input yes; no global log filter | W7.1 | W0.3, W1.5 | W7.1 | TEST |
| **P21-05, P21-06** | plan, phases 14 to 23 | model and provider failures | partially implemented | many cases tested; no complete table accepted | W3.7 | W0.1 | W3.7 | TEST, read by V |
| **P21-07, P21-08** | plan, phases 14 to 23 | receipt chain and check | implemented but disconnected | TEST; no page, and no way in on the public entry | W6.8 | W1.3 | W6.8 | browser |
| **P21-09** | plan, phases 14 to 23 | record of security events | partially implemented | refused Razorpay webhooks only; not bad shop signatures, tokens or logins | W1.5 | W0.3 | W1.5 | TEST, security read by V |
| **P21-10** | plan, phases 14 to 23 | monitor that stops recovery | implemented and tested | TEST | W7.7 | W1.9, W2.1 | W7.7 | TEST |
| **P21-11** | plan, phases 14 to 23 | how long data is kept | partially implemented | message text 30 days; raw events for ever (T-166) | W7.1 | W0.3, W1.5 | W7.1 | TEST |
| **P22-01** | plan, phases 14 to 23 | link to one case | implemented and tested | browser | W6.3 | W1.1, W2.4, W3.6 | W6.3 | browser, pictures read by a person |
| **P22-02** | plan, phases 14 to 23 | label Test Mode, replay, simulation | partially implemented | general label; `evidence_kind` of the API is not used | W6.3, W6.9 | W1.1, W2.4, W3.6, W5.3, W4.1 | W6.9 | browser |
| **P22-03** | plan, phases 14 to 23 | times from the backend | partially implemented | clocks count on in the browser | W6.3 | W1.1, W2.4, W3.6 | W6.3 | browser, pictures read by a person |
| **P22-04** | plan, phases 14 to 23 | technical proof to open | partially implemented | partly | W6.3 | W1.1, W2.4, W3.6 | W6.3 | browser, pictures read by a person |
| **P22-05** | plan, phases 14 to 23 | why not another step | partially implemented | if stored; no scores | W3.6, W6.3 | W3.1, W1.1, W2.4 | W6.3 | browser, pictures read by a person |
| **P22-06** | plan, phases 14 to 23 | outdated state | partially implemented | cancelled approvals only | W6.3 | W1.1, W2.4, W3.6 | W6.3 | browser, pictures read by a person |
| **P22-07** | plan, phases 14 to 23 | keyboard and accessibility | partially implemented | focus styles; no test | W6.10 | W6.2, W6.3, W6.4, W6.5, W6.6, W6.7, W6.8 | W6.10 | browser, pictures read by a person |
| **P22-08** | plan, phases 14 to 23 | screen sizes | partially implemented | 390 px only; 1024, 1440, 1920 open | W6.10 | W6.2, W6.3, W6.4, W6.5, W6.6, W6.7, W6.8 | W6.10 | browser, pictures read by a person |
| **P22-09** | plan, phases 14 to 23 | loading, empty, error | partially implemented | uneven | W6.10 | W6.2, W6.3, W6.4, W6.5, W6.6, W6.7, W6.8 | W6.10 | browser, pictures read by a person |
| **P22-10** | plan, phases 14 to 23 | receipt check page | not started | no page | W6.8 | W1.3 | W6.8 | browser |
| **P23-01, P23-02** | plan, phases 14 to 23 | frozen scenarios, kinds kept apart | partially implemented | SIMULATION; 2.6 locked | W4.7 | W4.4 | W4.7 | SIMULATION |
| **P23-03** | plan, phases 14 to 23 | four approaches, one of them one AI call, one the tool investigator | partially implemented | **changed:** four approaches without AI (`DEC-059`, roadmap 2.3). The AI ones are to follow in the comparison after AI, which is open | W4.7 | W4.4 | W4.7 | SIMULATION |
| **P23-04, P23-05** | plan, phases 14 to 23 | result of each case, honest report | partially implemented | SIMULATION; page missing | W4.1, W6.5 | W0.1, W4.2 | W6.5 | browser |
| **P23-06** | plan, phases 14 to 23 | six demonstration stories | implemented and tested | TEST: `studies/hero_scenarios/` | W8.1 | W1.4, W1.6, W1.7, W1.8, W2.2, W2.3, W2.7, W2.9, W2.5, W2.11, W2.12, W3.3, W3.4, W3.7, W4.5, W4.6, W4.8, W4.9, W5.2, W5.3, W5.4, W5.6, W6.1, W6.9, W6.10, W7.1, W7.2, W7.3, W7.4, W7.7 | W8.1 | TEST and TEST MODE, apart |
| **P23-07** | plan, phases 14 to 23 | one command checks the environment | partially implemented | start checks; no own command | W7.6 | W6.9, W7.3 | W7.6 | a person outside |
| **P23-08** | plan, phases 14 to 23 | reset and example data | implemented and tested | CI plays the demo three times | W7.6 | W6.9, W7.3 | W7.6 | a person outside |
| **P23-09** | plan, phases 14 to 23 | README and architecture | partially implemented | `docs/architecture.md` still describes a Gemini planner | W8.2 | W8.1 | W8.2 | read by V |
| **P23-10** | plan, phases 14 to 23 | threat model, limits, method | partially implemented | limits and method yes; no threat model | W8.2 | W8.1 | W8.2 | read by V |
| **P23-11** | plan, phases 14 to 23 | pitch and backup | not started | no video | W8.3 | W6.9, W8.2 | W8.3 | watched by the owner |
| **P23-12** | plan, phases 14 to 23 | release gate | not started | none | W8.4 | W8.1, W8.2, W7.5, W7.6, W4.7, W5.5 | W8.4 | all kinds, apart |
| **REG-01 to REG-12** | order registration | orders reported by the shop | implemented and tested | TEST Matrix: VERIFIED. | W7.3 | W1.3, W1.5 | matrix row, and W7.3 | TEST; a stranger in W7.6 |
| **BASE-01 to BASE-07, BASE-10 to BASE-12, BASE-14** | base | base of the project | implemented and tested | recorded evidence Matrix: VERIFIED. | W8.1 (keep) | - | matrix row, already met | stays green in CI; read once more in W8.1 |
| **BASE-08** | base | browser, documents, real case on a page | partially implemented | open parts Matrix: PARTIAL. | W6.3, W6.10 | W1.1, W2.4, W3.6, W6.2, W6.4, W6.5, W6.6, W6.7, W6.8 | matrix row, and W6.10 | browser, pictures read by a person |
| **BASE-09** | base | browser, documents, real case on a page | partially implemented | open parts Matrix: PARTIAL. | W7.2, W7.6, W8.2 | W1.5, W6.9, W7.3, W8.1 | matrix row, and W8.2 | read by V |
| **BASE-13** | base | browser, documents, real case on a page | partially implemented | open parts Matrix: PARTIAL. | W6.3 | W1.1, W2.4, W3.6 | matrix row, and W6.3 | browser, pictures read by a person |
| **G1-01 to G1-06, G1-08, G1-10 to G1-12** | Gate 1 | Gate 1 | implemented and tested | recorded evidence Matrix: VERIFIED. | W8.1 (keep) | - | matrix row, already met | stays green in CI; read once more in W8.1 |
| **G1-07** | Gate 1 | event and case from Razorpay itself | blocked | wait for the Test Mode run Matrix: PARTIAL. | W5.1 | - | matrix row, and W5.1 | TEST MODE at `7d96f44` |
| **G1-09** | Gate 1 | event and case from Razorpay itself | blocked | wait for the Test Mode run Matrix: PARTIAL. | W5.1, W6.9 | W5.3, W4.1 | matrix row, and W6.9 | browser |
| **G1A-01 to G1A-08, G2-01 to G2-10** | Gate 1A | Gates 1A and 2 | implemented and tested | closed Matrix: VERIFIED. | W8.1 (keep) | - | matrix row, already met | stays green in CI; read once more in W8.1 |

## R01 to R20, the plan of 30 August 2026

| ID | Intended | State found | Lives on as | Missing | Package | Accepted when | Final check |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **R01** | live steps only from backend evidence | partially implemented | F-38 | no browser test of a run | W6.9 | W6.9 | browser |
| **R02** | clear live experience | partially implemented | F-38, P22 | F-38 | W6.9 | W6.9 | browser |
| **R03** | full AI trace is understandable | partially implemented | F-40 | citations are only counted; better panel waits on a branch | W6.3 | W6.3 | browser, pictures read by a person |
| **R04** | rules are visible and decide | partially implemented | F-20, F-42 | typed-in rule text | W6.6 | W6.6 | browser |
| **R05** | own amount | partially implemented | F-38 | TEST; not seen again at Razorpay | W5.3 | W5.3 | TEST MODE on a named commit of `main` |
| **R06** | real e-mail with consent | partially implemented | AR-22, F-16 | lab only, one inbox | W2.1, W2.2, W5.3 | W5.3 | TEST MODE on a named commit of `main` |
| **R07** | real SMS with consent | unknown | AR-22 | calls exist through Razorpay's `notify_by`; never proved, never mentioned again | W2.3, W5.3 | W5.3 | TEST MODE on a named commit of `main` |
| **R08** | queued, accepted, delivered, failed, unknown | partially implemented | AR-22 | only "accepted" and "unknown"; delivered and bounced do not exist | W2.1 | W2.1 | TEST with a stand-in; one real mail in W2.2 |
| **R09** | real times of each phase | partially implemented | P22-03 | partly | W6.3, W6.9 | W6.9 | browser |
| **R10** | approvals are checked again | implemented and tested | F-22 | TEST | W6.2 | W6.2 | browser, pictures read by a person |
| **R11** | outage visible in recovery | partially implemented | F-09, F-41 | page is older than the backend | W4.2, W6.5 | W6.5 | browser |
| **R12** | late success shown | simulated only | F-06, M14 | cannot be made in Test Mode | W6.9 | W6.9 | browser |
| **R13** | message and link evidence is clear | partially implemented | AR-23 | no receiver (masked), channel, provider number and state in one place | W2.4, W6.3 | W6.3 | browser, pictures read by a person |
| **R14** | all views agree | partially implemented | F-39 to F-44 | F-43 has wrong words | W6.1, W6.4 | W6.4 | browser |
| **R15** | batch result can be repeated | simulated only | F-30, F-37 | SIMULATION | W6.5 | W6.5 | browser |
| **R16** | AI against a baseline | partially implemented | F-36 | failed for the investigator; good for messages | W6.5 | W6.5 | browser |
| **R17** | health of workers and connections | partially implemented | F-47 | queues have no page | W6.6, W7.7 | W7.7 | TEST |
| **R18** | accessibility and sizes | partially implemented | P22-07, P22-08 | open | W6.10 | W6.10 | browser, pictures read by a person |
| **R19** | submission package | partially implemented | F-50 | open | W8.2, W8.3 | W8.3 | watched by the owner |
| **R20** | regression and release discipline | partially implemented | P23-12 | CI strong; no fresh Test Mode run | W8.1, W8.4 | W8.4 | all kinds, apart |

## RR-01 to RR-18, the owner's list

| ID | Aim | Packages |
| --- | --- | --- |
| **RR-01** | AI that helps with money | W3.4 |
| **RR-02** | diagnosis | W3.5 |
| **RR-03** | choice and time of the step | W4.4, W4.5, W4.6 |
| **RR-04** | too much work for people | W1.9, W4.9 |
| **RR-05** | the 24 hours | W5.5 |
| **RR-06** | needless language pauses | W2.5, W2.9, W2.10, W3.2 |
| **RR-07** | outages | W1.6, W4.2 |
| **RR-08** | closed loop of results | W1.1, W4.6, W8.1 |
| **RR-09** | fewer approvals | W1.9, W4.9 |
| **RR-10** | a message during the wait | W2.11 |
| **RR-11** | payment on the original order | W5.2 |
| **RR-12** | income | W4.1, W4.7 |
| **RR-13** | shop integration | W1.3, W7.3 |
| **RR-14** | way in for messages | W2.6, W2.8 |
| **RR-15** | receipts, two futures | W4.1, W6.8, W6.9 |
| **RR-16** | a finished product | W6.3, W6.4, W6.10 |
| **RR-17** | Test Mode, host, submission | W5.1, W5.3, W7.3, W7.4, W8.3, W8.5 |
| **RR-18** | keeping evidence | W4.1 |

## The scope named on 2 January 2027, A to H

**A. Money and recovery**

| Named | Package | Note |
| --- | --- | --- |
| payment truth, authorised, captured, late success | W8.1, W5.3, W5.6 | built; keep |
| duplicate protection, one credit | W8.1, W5.4 | built; keep |
| refunds, and refunds whose event was lost | W1.2 | - |
| disputes after a recovery | W1.1 | - |
| result to the shop on every route | W1.3 | - |
| failed-event replay | W1.4 | - |
| recovery links and the original order | W4.3, W5.2, W5.3 | built, off or unproven |
| reconciliation and independent check | W5.6, W1.2 | second calculation built |

**B. Messages and customers**

| Named | Package | Note |
| --- | --- | --- |
| consent, quiet hours, limits | W2.7, W2.10 | built; keep |
| e-mail | W2.1, W2.2 | - |
| SMS | W2.3 | - |
| scheduling, delivery, bounce, retry | W2.1 | unknown is never retried |
| one history of both directions | W2.4 | - |
| customer answers, already paid, money was taken | W2.6, W2.8 | - |
| several languages | W2.10, W3.2 | rules read three languages |
| promise to pay | W2.9 | - |
| preferences | W2.5 | - |
| STOP and the person's other purchases | W2.7, W2.12 | built; gaps T-84, T-200 |
| precautionary protection, apart from shadow | W2.12 | OD-8 |
| disputes, escalation, reviewer decisions | W2.8, W1.9 | - |
| customer page, page for the shop | W6.7, W6.2, W6.3 | - |

**C. AI**

| Named | Package | Note |
| --- | --- | --- |
| message reader | W3.2, W3.3 | - |
| common setup, versions, provider fallback | W3.1 | - |
| shadow, assist, gates | W3.3, W2.12 | - |
| evidence links and source check | W3.4, W3.6 | - |
| evaluation labelled by people | W3.2 | OD-9 |
| diagnosis | W3.5 | - |
| investigator with tools, revised | W3.4 | the failed pilots stay and are not repeated |
| strategist, step and time | W4.5, W4.4 | - |
| expected value, learning | W4.6 | - |
| drafting, support for the shop | W4.8, W3.6 | - |
| cost, time, safety in operation | W3.1, W7.7 | - |
| attacks | W3.7 | - |

**D. Effect**

| Named | Package | Note |
| --- | --- | --- |
| another failure, preferred and other ways to pay | W4.3, W2.5 | package 1 built, off |
| order of ways in Checkout, ways the shop has | W4.3 | - |
| outage detection, measurement, decisions | W4.2 | package 3 built, off |
| decision table, strategy | W4.4, W4.5 | - |
| annoyance, staff work | W4.9 | - |
| extra income, fair comparison | W4.6, W4.7 | no gain over simple rules shown so far |
| experiments and learning | W4.7, W4.6 | 2.6 stays locked |

**E. Shops and operation**

| Named | Package | Note |
| --- | --- | --- |
| onboarding, connection | W7.3 | - |
| several shops kept apart | W7.4 | OD-19 |
| orders, signed results, receipts | W1.3, W6.8 | - |
| approvals, identity of the reviewer | W1.5, W6.2 | - |
| notices and where they lead | W6.2, W7.7 | - |
| abandoned checkout | W1.6 | - |
| guard and MCP | W1.7 | - |
| limits and their history | W1.8, W6.6 | - |
| monitoring, independent integration test | W7.7, W5.6 | - |

**F. Frontend**

| Named | Package | Note |
| --- | --- | --- |
| command centre, queue, money | W6.4, W6.2 | - |
| case, evidence, strategy, history | W6.3 | - |
| outages, AI evaluation, insights | W6.5 | - |
| controls | W6.6 | - |
| receipts | W6.8 | - |
| customer page | W6.7 | - |
| interactive demonstration, two futures, replay | W6.9 | - |
| onboarding page | W7.3, W6.6 | - |
| screen sizes, accessibility, all states | W6.10 | - |
| unmerged improvements | W6.3 | OD-26 |

**G. Razorpay**

| Named | Package | Note |
| --- | --- | --- |
| frozen campaign, current version, batch, questions | W5.1, W5.2, W5.3, W5.4, W5.5 | `RAZORPAY.md` |

**H. Security and release**

| Named | Package | Note |
| --- | --- | --- |
| login, secrets, limits for callers | W1.5, W7.2 | - |
| retention, deletion, logs, tracing | W7.1 | - |
| backup, restore, alarms, workers | W7.2, W7.7 | - |
| host and its costs | W7.5 | OD-20 |
| one command, clean computer, stranger | W7.6 | - |
| architecture, threat model, documents | W8.2 | - |
| video, portfolio, submission | W8.3, W8.5 | eligibility is separate from completion |
| release gate | W8.4 | - |

## Open defects and limits of the tracker

The text stands in [`../PRODUCT-IMPROVEMENT-REGISTER.md`](../PRODUCT-IMPROVEMENT-REGISTER.md). A limit is looked at in its package and may stay a limit.

| Package | Entries |
| --- | --- |
| W0.2 | T-200 |
| W1.1 | T-201 |
| W1.2 | T-135, T-174, T-173, T-207 |
| W1.3 | T-202, T-204, T-137 |
| W1.4 | T-203 |
| W1.5 | T-206 |
| W1.7 | T-85, T-86, T-125, T-126 |
| W1.8 | T-176 |
| W1.9 | T-39, T-91, T-158 |
| W1.10 | T-176, T-138, T-153, T-127, T-131, T-30, T-31 |
| W2.1 | T-208 |
| W2.2 | T-131, T-162, T-38 |
| W2.3 | T-209 |
| W2.4 | T-210 |
| W2.5 | T-192 |
| W2.7 | T-84, T-124, T-156, T-197, T-198, T-199 |
| W2.8 | T-158, T-198, T-155 |
| W2.9 | T-87, T-165 |
| W2.12 | T-200 |
| W3.1 | T-191, T-212, T-09, T-21 |
| W3.2 | T-84, T-197, T-87, T-123, T-08 |
| W3.3 | T-178, T-189 |
| W3.4 | T-189, T-06, T-07, T-187, T-188, T-190 |
| W3.5 | T-26, T-34, T-160, T-164 |
| W3.7 | T-188 |
| W4.1 | T-29 |
| W4.2 | T-194, T-11 |
| W4.3 | T-24, T-159, T-195, T-33, T-20 |
| W4.4 | T-196 |
| W4.5 | T-159, T-12, T-42 |
| W4.6 | T-77 |
| W4.7 | T-11, T-196, T-12, T-42, T-10, T-35 |
| W4.9 | T-02 |
| W5.1 | T-34, T-164, T-17 |
| W5.2 | T-20, T-32 |
| W5.3 | T-135, T-137, T-209, T-164, T-195, T-17 |
| W5.4 | T-20 |
| W5.5 | T-01 |
| W6.1 | T-211 |
| W6.2 | T-200, T-39, T-205 |
| W6.5 | T-29 |
| W7.1 | T-166, T-213 |
| W7.2 | T-213 |
| W7.7 | T-39, T-131, T-155 |
| W8.2 | T-14, T-15 |
