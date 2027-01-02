# Appendix B. Code trace: AI, messages and learning

Raw working note of 2 January 2027: AI gates, messages, promises, outages, guard. Written by a reading helper of Session C, kept as it came. Only a local folder path was taken out. Code: `main` at `873c38a`, read and not run. Where it differs from the report, the report is right; corrections stand in [`README.md`](../README.md).

---

Code trace of main at 873c38a. Static reading only; nothing was run. Paths are relative to `apps/api/app` unless noted. "C" = core/config.py.

**Headline facts**
- No API or worker path can send a model request today, whatever keys or settings are set.
- With defaults, only Payment Lab failures get recovery cases. Merchant intake needs `recovery_general_intake_enabled` or `original_order_recovery_enabled`, both false (workers/payment_lab_recovery_worker.py:283; .env.example:160,169).

## 1. AI (FACT)
**The gate.** Every caller uses `no_gate_has_passed`, which returns `()` (services/customer_message_ai_modes.py:108). Shadow needs the BUDGET gate; assist and live need all five (domain/customer_messages/ai_modes.py, `GATES`).
- `GatePass(` is never constructed under app/ or scripts/. The `gates=` parameters are for tests.
- No setting, table or route can pass a gate. It needs a code change.
- The DB also forbids `live`, and allows `assist` only for the message reader (db/models/payment_promise.py:111-115).
- `APPROVED_PLAN = None` (evaluation/messages/live.py:41, evaluation/investigations/live.py:66, second_live.py:68) locks evaluation runs, not the product.

| Part | Caller | Setting (default) | What blocks it | Who uses the result |
|---|---|---|---|---|
| Gemini planner | lab recovery worker → `execute_recovery_agent` → `plan_with_gemini_fallback` | `gemini_api_key` only | `provider = None` hard-coded (payment_lab_recovery_worker.py:86); `create_gemini_recovery_plan_provider` is imported but never called. **Not behind the gate system**: changing line 86 would let it send | It would become the plan, after the policy check |
| Investigator (Groq) | POST /recovery/…/cases/{id}/investigations | `recovery_investigator_on_request_enabled` (false) | Mode stays off without the gate → 503 (requested_investigation_service.py:155-184) | Stored, shown on case page; advice only |
| Message reader | customer_message_worker.py:198 | `customer_message_ai_mode` (off) | `GatedReader`, `refuse_without_gate` | Shadow: nobody. Assist: adds care only |
| Diagnosis model | incident_detection_worker.py:181 `OpenQuestions` | `payment_diagnosis_model` (off) | Desk gate, checked twice (provider_requests.py) | Stored hypothesis; no decision |
| Strategist | `DecisionIntelligence._ask` | `recovery_strategist_mode` (off) | Desk dropped if a gate is missing (`DecisionIntelligence.__init__`) | Stored beside the rule's choice |

- The worker passes no investigator provider, so planning stores a rules-only investigation.
- "recorded" modes replay hand-written answers and are refused in production.
- The phase17b scripts are separate CLI tools. The Groq canary refuses without `--owner-approved-live-run`; I did not check the others.

**No code found:** AI-drafted customer message (F-16/DEMO-11; the ACCEPTANCE-MATRIX row says PARTIAL) and leak brief (AR-18).

**Customer texts are all fixed:**
- Resend template (integrations/resend/recovery_email.py:74-96), for the lab demo recipient.
- Otherwise Razorpay's own link notification. Link description: "ReclaimRail recovery for payment pay_…" (recovery_action_executor.py:882,1304).
- Pay-page words: `PAGE_WORDS` (domain/recovery/original_order.py).
- Original-order letters are written by the shop (sample-shop/shop.py:1832).

## 2. Diagnosis
- FACT: `shadow_diagnosis_enabled` is false. When on, it runs after a failed payment, in a frequent sweep, hourly, and before plans. It writes `failure_diagnoses`.
- FACT: readers are `decision_looks`, shadow learning, MCP `explain_failure`, and hints. Plan and policy do not use it: `look()` returns only a plan ID. The active failure holds come from the separate written rules in domain/payments/failures.py.
- FACT: hints are two sentences, "You can also pay in another way." and "Please check the details you enter." (domain/recovery/hints.py:19-20). They are stored with the address (original_order_service.py:351) and shown on the pay page. `original_order_hints_enabled` and `original_order_newest_hint_enabled` are both false. page_sentences.py runs only with both on. Checkout options and method order do not change.

## 3. Strategist and learning
- FACT: `shadow_learning_enabled` is false, and a draw key is also needed. Before a plan it draws an arm and a choice; an hourly job stores outcomes and beliefs.
- FACT: `in_force=False` is hard-coded (shadow_learning.py:491,622) and the DB enforces it (`ck_experiment_assignments_shadow`, db/models/intelligence.py:380). Lab and invented payments are excluded.
- FACT: learning never changes an executed action. Only in-force rows teach, so the estimate is always "Not measured against a control group."
- FACT: learning_activation.py activates nothing. It lists blockers for GET /recovery/dashboard/commercial-measurement. No web page calls that route, and no product code writes `LearningSetting`.

## 4. Customer messages
- Entry: POST /merchant/customer-messages, HMAC per shop, 5-minute window, 503 without `merchant_message_keys` (empty by default). It is on both the API and webhook apps.
- Rules run inside the request (customer_message_service.py:474). The worker only escalates pauses, runs AI jobs and looks after promises.
- Effects:
  - Clear stop → permission record; contact ends.
  - Says paid or dispute → payment check; pause for a person unless our records confirm the payment.
  - Unsure stop, contradiction, or not understood → pause for a person. An open message blocks all automated steps (policy.py `CUSTOMER_MESSAGE_OPEN`).
  - Promise → section 5.
- A person resolves via POST /recovery/customer-messages/{id}/resolve. A stop stays in force.
- **No reply to the customer.** `acknowledgement` is only returned to the operator; nothing sends it.
- Languages: written rules for English, Hindi, Hinglish only (domain/customer_messages/baseline.py). INFERENCE: other languages mostly become NOT_UNDERSTOOD and wait for a person, so a stop in Tamil pauses but is not recorded as a stop.
- The pay page `/r/[page]` has no message box and no stop link (apps/web/src/components/pay-page.tsx). Stop and already-paid buttons exist only in the sample shop (shop.py:1795-1906).
- **No web UI** for customer messages.

## 5. Promises
- `payment_promises_enabled` is false. When on, a named day goes to NEEDS_PERSON; an operator confirms, changes or refuses it by API (api/routes/promises.py:139). Nothing confirms itself, because the AI mode cannot count.
- A holding promise, including one still waiting for a person, blocks every automated step (policy.py:299, recovery_limits.py:294). On the day, payment evidence is checked first. A payment, stop or dispute ends it.
- **No web UI.**

## 6. Consent, hours, limits
- Limits: 2 customer messages per purchase, 4 hours between contacts, 3 recovery attempts (policy.py:41-52). Hours 9–21 Asia/Kolkata.
- Consent, message count and quiet period apply to messages and the original-order address (`CONTACT_RULE_ACTIONS`, domain/recovery/models.py:122; policy.py:335-350). **Creating a payment link is not in that set**; a stop still blocks it.
- Hours are checked at:
  - first message (recovery_message_executor.py:566)
  - reminder (reminder.py:146, recovery_reminder_service.py:280); reminder is on by default, at least 6h after the first
  - address (original_order_service.py:340)
  - delivery to the shop (shop_delivery_service.py:464)
  - shop letter permission (shop_letter_service.py `_why_not`), which also rechecks stops. Permission lasts at most 60s and the shop must ask for it.

## 7. Outages
- Own detector: always running, no switch. **An active HIGH or CRITICAL outage does block automated steps with defaults** (policy.py:259-266; planner.py:313). It is rechecked at plan, approval, execution and sending.
- Thresholds: 5-minute window, ≥20 attempts, ≥5 failed attempts from ≥3 purchases, failed amount ≥ ₹500, ≥6 baseline windows, rate ≥15% and ≥2× baseline (domain/incidents/detector.py:152-164). INFERENCE: Test Mode or low traffic will almost never trigger it.
- Invented events never affect real purchases (recovery_incident_context.py, `incident_concerns`).
- Drill: POST …/incidents/test-drill, default off, never in production. It creates an incident that blocks like a real one.
- Razorpay notices: storing needs `shadow_diagnosis_enabled`; pausing needs `provider_outage_pause_enabled` (false, Test Mode only). `downtime_reads_enabled=true` makes startup fail (`original_order_problems` in C).
- outage_holds: counting only, default off.
- Resumption: staged restart is live (incident_persistence.py:459, recovery_limits.py:263), but cases join only through merchant intake (failed_payment_recovery_batch.py:644).

## 8. Abandoned checkout
Default off. A side job in recovery_outcome_worker writes a list (shop_side_jobs.py:120), noting if the purchase is paid or ended later. GET `/abandoned-checkouts` returns it with `contact: "none"`. Nothing follows: no case, message or web page.

## 9. External agent guard
- REST POST `/collect-check` (on both apps) and MCP POST /guard/mcp. Both default off.
- mcp_guard.py is a library. **There is no separate MCP process.** guard_mcp.py is mounted inside webhook_main.py when `collect_guard_mcp_enabled` is true. The webhook process is in ops/local-processes.json, compose.app.yaml and compose.demo.yaml, and not in all_workers. No compose or demo file turns the guard on.

## 10. Evaluation
- evaluations.py: 48 hand-written scenarios stored in the DB, labelled `controlled_synthetic` / `source: "scripted"`.
- two_futures.py: one saved file, evaluation/two_futures.json.gz, hash-checked, labelled SIMULATION.
- The web page calls neither. `/evaluations` is a static manual test plan ("Evidence Lab", 9 scenarios) with no totals (components/evaluation-dashboard.tsx).

## 11. Tested but never called by the product
Whole modules, from an import graph rooted at main, webhook_main and the workers:
- domain/purchase_investigation/claim_links, link_records, message_step, past_way
- services/message_payment_links (no importer in app/, studies/ or scripts/)
- services/payment_event_replay, so dead-letter events have no replay entry point
- integrations/mistral/evidence_investigator

Functions with no product caller:
- `create_gemini_recovery_plan_provider`, `create_gemini_evidence_investigator`, `OrderedEvidenceInvestigator`, `mistral_transport`
- `add_reading` (customer_message_service.py:700), `StepByStepReader`
- `PaymentPromises.contact_hold` (the product uses `load_promise_hold`)
- `policy_still_allows`, `diagnose_purchase_payments`, `observation_of`, `purchases_needed`
- `registration_history_is_intact`, `action_requires_human_approval`, `RecordedStrategist`
- contract classes in domain/recovery/contracts.py: PaymentEvidence, PaymentTruthSnapshot, AIClaim, InvestigationHypothesis, PolicyDecisionContract, ApprovalGrant, ProviderActionAttempt

**Not dead:** exceptions.v1 (domain/exceptions/rules.py) is used by a shadow comparison (off by default), GET `/exceptions` and approval notices. It never decides an approval.

**Method limit:** function checks matched names, so a dead function sharing a name with a live one could be missed.
