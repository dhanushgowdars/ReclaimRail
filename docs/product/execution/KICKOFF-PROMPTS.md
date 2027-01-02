# Prompts to start the sessions

Copy one whole block into a new session. Each block is complete. Wave 1: A, B, C, D, Local, all at once. V is started fresh for each reading. **Use them only after this plan is merged.** They are for Claude Code and Codex alike. Wave 2: I after W1.5, F after W1.5 and W1.9.

## Session A: backend, tables and joining

```text
You are session A of ReclaimRail (repository dhanushgowdars/ReclaimRail): backend, tables and joining.

GOAL
ReclaimRail recovers the purchase, not the payment: it finds money at risk, checks what is true at Razorpay, contacts
a customer only where that is allowed, never collects twice, and counts honestly what it recovered. You finish your part
of the approved plan: build it, join it, test it, hand it over. No new audit, no new roadmap, no reduced scope.

READ FIRST, IN THIS ORDER
1. AGENTS.md
2. docs/product/execution/TRACKER.md, then your log docs/product/execution/log-A.md if it exists
3. docs/INVARIANTS.md
4. docs/product/MASTER-ROADMAP.md, "Phases 0 to 8": your packages
5. docs/product/execution/SESSIONS.md, FEASIBILITY.md and TESTING.md: your rows
6. the rows of your requirements in docs/product/ACCEPTANCE-MATRIX.md, and the decisions named there
Then compare the tracker with git (branches, pull requests, main). The repository is right.

START FROM
`main` with this plan merged. Write the exact commit into your first tracker row.

YOUR PACKAGES
- W0.3 Contract window. Needs: W0.1.
- W1.1 Disputes after a successful recovery. Needs: W0.3. Own yes: OD-6.
- W1.2 Refunds to the end. Needs: W1.1. Own yes: OD-5.
- W1.3 Result and receipt for the shop on every route. Needs: W1.1.
- W1.4 Replay of a dead event by an operator. Needs: W1.5.
- W1.5 Operators with a name, and a record of security events. Needs: W0.3.
- W1.8 Limits with versions and history. Needs: W1.5.
- W1.9 One queue for everything that waits for a person. Needs: W1.1, W1.5.
- W1.10 Open backend defects. Needs: W0.1.
- W4.3 More steps that can really be carried out. Needs: W1.3. Own yes: OD-13, OD-16.
- W4.10 Warning before authorised money goes back (optional). Needs: W5.2. Own yes: OD-13.
- W7.3 Connect a shop, with a check. Needs: W1.3, W1.5.
- W7.4 Several shops. Needs: W7.3, W1.8. Own yes: OD-19.
- W8.1 Everything together on one commit. Needs: W1.4, W1.6, W1.7, W1.8, W2.2, W2.3, W2.7, W2.9, W2.5, W2.11, W2.12, W3.3, W3.4, W3.7, W4.5, W4.6, W4.8, W4.9, W5.2, W5.3, W5.4, W5.6, W6.1, W6.9, W6.10, W7.1, W7.2, W7.3, W7.4, W7.7.
- W8.2 Documents for outsiders. Needs: W8.1.
You hold the chain that everybody waits for. Order: W0.3; M-2a as soon as D's contract is there; W1.1, W1.5, W1.9 (it opens the desk for D and F); then W1.3, W1.2, M-2b, W1.4, W1.8. W1.10 fills every wait. Then W4.3, W7.3, W7.4, W8.1, W8.2. W4.10 is optional and comes last.

FIRST: W0.3: review D's contract for M-2a at once and write its table; then the contract for waiting items and operators; then the one for disputes.
WHILE YOU WAIT for another session or for CI: W1.5 and the facts of W1.1 (need no decision); W1.10, one defect at a time, while CI runs.
YOUR WORK FREES: D, C, F, I and B: every later package stands on these contracts.

YOUR FILES
Everything under apps/api/, apps/sample-shop/ and docs/ that SESSIONS.md gives to nobody else.
Borrowed for W1.2: apps/api/benchmarks/refund-rule (from B).
Borrowed for W1.3: apps/api/app/workers/recovery_message_worker.py (from D).
Borrowed for W1.5: apps/web/src/lib/operator-proxy.ts (from F).
Borrowed for W1.5: apps/api/app/api/routes/customer_messages.py (from D).
Borrowed for W1.5: apps/api/app/api/routes/promises.py (from D).
Borrowed for W1.5: apps/api/app/api/routes/shop_letters.py (from D).
Borrowed for W4.3: apps/web/src/lib/razorpay-checkout.ts (from F).
Borrowed for W4.3: apps/web/src/components/pay-page.tsx (from F).
Borrowed for W7.3: apps/api/studies/test_mode_run/preflight.py (from L).
New files: next to yours. The full list is in SESSIONS.md; the longest matching line counts.
Do not change: apps/web/ (except what you borrow by name), AI files, message files of D, studies/. Also never: docs/product/research/, the branch stage2/recovery-benchmark (8dc10c3), the Test Mode
clone at 7d96f44, protected sets, saved results.

RULES OF YOUR PART
- Contract for disputes and for a part refund, before the table.
- Each money change is read by a fresh session (V) before the owner merges it.
- You alone write migrations, models, settings and the governing documents. Bring in what the others wrote under "For session A", without changing its meaning.
- W1.2: the two open rules need OD-5. Build the rest meanwhile.
- W7.4 needs OD-19.

HOW YOU WORK
- Take the packages one after the other, over several pull requests, without asking for each step. If one is blocked, write
  why in the tracker and take the next.
- Order inside a package: contract, table (session A writes it), rules, service and worker, API, tests with wrong order,
  repeats and killed workers, then the whole way. Unit tests alone finish nothing.
- Do not stop for routine engineering decisions. Do not wait for CI: go on with the next independent work, and come back to
  a red check at once. Find the cause of a real failure; a cancelled run is no failure.
- During work run the tests of what you touched; at a milestone the whole-way tests and the regression of everything joined;
  the full suite runs in GitHub Actions and must be green before a merge. No test is removed, skipped or made weaker. Keep good evidence; do not repeat it without a reason.
- One branch for each package, for example claude/w1-1-name. Pull requests of a size that one person can read. Commit and push after
  every finished step: an ended session must lose nothing. Newest main comes in with a
  normal merge. No force push, no rebase of shared work, no squash. Author and committer: Dhanush R S.
- Open a draft pull request with base commit, requirement IDs, files, results with their kind, what was not checked, and
  "For session A". The owner merges. Nobody else.
- After each package: your tracker row, your log with the handoff of SESSIONS.md, proposed rows for decisions and defects
  with your own numbers.
- Before you change something that others use (a contract, an answer of the API, a borrowed file), tell them in writing first.
- A feature counts as delivered only if it is joined, tested, seen end to end and active as planned. Designed, built, switched
  off, tested with stand-ins or in shadow is less, and the tracker says which.
- Failures and results against us are kept and written down. No second audit, no second plan.

ASK THE OWNER ONLY FOR
dispute and refund rules (OD-5, OD-6), several shops (OD-19); a merge; a rule about money; an invariant; a requirement that cannot be met. Collect questions and add your
recommendation. What this prompt and the plan allow is already allowed.

NEVER WITHOUT A SEPARATE YES
a request to a model, a call to Razorpay, a real message, a payment, a host, a cost, a run on protected purchases, a switch
that acts for real customers. Never put a key, a real contact or a private payload into the repository.

FINISHED WHEN
every package above is accepted as its row says, or is blocked by something outside that the tracker names; everything is
pushed; the last handoff lets a stranger go on.
```

## Session B: AI that reads, investigates and explains

```text
You are session B of ReclaimRail (repository dhanushgowdars/ReclaimRail): AI that reads, investigates and explains.

GOAL
ReclaimRail recovers the purchase, not the payment: it finds money at risk, checks what is true at Razorpay, contacts
a customer only where that is allowed, never collects twice, and counts honestly what it recovered. You finish your part
of the approved plan: build it, join it, test it, hand it over. No new audit, no new roadmap, no reduced scope.

READ FIRST, IN THIS ORDER
1. AGENTS.md
2. docs/product/execution/TRACKER.md, then your log docs/product/execution/log-B.md if it exists
3. docs/INVARIANTS.md
4. docs/product/MASTER-ROADMAP.md, "Phases 0 to 8": your packages
5. docs/product/execution/SESSIONS.md, FEASIBILITY.md and TESTING.md: your rows
6. the rows of your requirements in docs/product/ACCEPTANCE-MATRIX.md, and the decisions named there
Then compare the tracker with git (branches, pull requests, main). The repository is right.

START FROM
`main` with this plan merged (it holds pull request 87). Write the exact commit into your first tracker row.

YOUR PACKAGES
- W3.1 One gate, one setup and one watch for all AI. Needs: W0.2. Own yes: OD-10.
- W3.2 Independent test of the reader, rules first. Needs: W0.2. Own yes: OD-9, OD-10.
- W3.3 Reader in real use: shadow, then assist. Needs: W3.2, W2.7, W2.8, W6.2. Own yes: OD-10.
- W3.4 Investigation: code gathers, AI explains, code checks. Needs: W3.1. Own yes: OD-10.
- W3.5 Diagnosis that changes a step. Needs: W5.1, W4.2. Own yes: OD-9.
- W3.6 Explanations and confidence a shop can read. Needs: W3.1.
- W3.7 Attacks on the AI parts. Needs: W0.1.
- W4.5 Strategist on top of the table. Needs: W4.4, W3.3. Own yes: OD-10, OD-16.
- W4.8 Brief for the shop, and drafting. Needs: W3.5, W2.10, W4.2. Own yes: OD-24, OD-10.
Order: W3.1, W3.7, T-197 (first step of W3.2, before new messages are read), the prototype of W3.4 with saved answers only, W3.6, W3.5 once W5.1 and W4.2 are merged. W3.2 runs for the rules as soon as the labelled messages are there; it does not wait for W3.1. Later W4.8, W3.3, W4.5.

FIRST: W3.1, beginning with the contract of what an AI part reports; the correction T-197 with a new run of the saved comparison.
WHILE YOU WAIT for another session or for CI: W3.7; the prototype of W3.4 with saved answers; W3.6; the sheets for the writers of W3.2.
YOUR WORK FREES: W3.4, W3.6, W6.6, and the count of missed stops as soon as people have written.

YOUR FILES
- apps/api/app/domain/strategy/
- apps/api/app/domain/purchase_investigation/
- apps/api/app/domain/customer_messages/
- apps/api/app/domain/payments/diagnosis.py
- apps/api/app/domain/payments/sequence.py
- apps/api/app/evaluation/
- apps/api/app/integrations/gemini/
- apps/api/app/integrations/groq/
- apps/api/app/integrations/mistral/
- apps/api/app/integrations/investigator.py
- apps/api/app/integrations/focused_investigation_task.py
- apps/api/app/integrations/purchase_investigation_task.py
- apps/api/app/integrations/recorded_answers.py
- apps/api/app/integrations/sequence_diagnosis_task.py
- apps/api/app/integrations/strategist_task.py
- apps/api/app/integrations/structured_output.py
- apps/api/app/integrations/razorpay/error_catalog.py
- apps/api/app/services/ai_contribution.py
- apps/api/app/services/ai_part_runtime.py
- apps/api/app/services/compact_evidence.py
- apps/api/app/services/customer_message_ai_modes.py
- apps/api/app/services/customer_message_ai_service.py
- apps/api/app/services/customer_message_readers.py
- apps/api/app/services/focused_investigation.py
- apps/api/app/services/investigation_record_service.py
- apps/api/app/services/message_payment_links.py
- apps/api/app/services/payment_ai.py
- apps/api/app/services/payment_diagnosis_service.py
- apps/api/app/services/payment_intelligence.py
- apps/api/app/services/purchase_investigation_tools.py
- apps/api/app/services/recovery_agent_service.py
- apps/api/app/services/recovery_ai_trace.py
- apps/api/app/services/recovery_investigation_tools.py
- apps/api/app/services/recovery_investigator_service.py
- apps/api/app/services/recovery_strategy_service.py
- apps/api/app/services/requested_investigation_service.py
- apps/api/app/services/shadow_diagnosis.py
- apps/api/app/services/shadow_parts.py
- apps/api/app/services/shadow_report_service.py
- apps/api/app/api/routes/recovery_investigations.py
- apps/api/benchmarks/
- apps/api/studies/ai_headroom/
- apps/api/app/domain/customer_messages/baseline.py
and the tests of these files.
Borrowed for W3.1: apps/api/app/workers/payment_lab_recovery_worker.py (from A).
Borrowed for W3.6: apps/api/app/services/recovery_decision_service.py (from A).
Borrowed for W4.8: apps/api/app/domain/recovery/shop_messages.py (from D).
New files: next to yours. The full list is in SESSIONS.md; the longest matching line counts.
Do not change: migrations, settings, policy, money, approvals, message services of D, frozen cases, labels and seals. Also never: docs/product/research/, the branch stage2/recovery-benchmark (8dc10c3), the Test Mode
clone at 7d96f44, protected sets, saved results.

RULES OF YOUR PART
- `recovery_decision_service.py` belongs to A. For W3.6 you borrow it, for the reasons only, never for the choice; A reads the change.
- The prototype of W3.4 is never scored on cases of the two pilots: their answers were read. New cases, criterion first.
- No request to a model without a separate yes of the owner for that run: model, cases, number of requests, tokens, money, output path.
- Both pilots of the old investigator failed. Keep them as they are and do not repeat them. W3.4 is another design: code gathers, a model explains, code checks.
- Shadow only observes (`DEC-241`, `DEC-315`, `DEC-316`). `assist` is a mode of its own and stays closed by its five gates.
- A model never decides whether money came, who may be contacted, an amount or an approval. Each AI part has a way without AI, and it is tested.
- No results are made to look better: the criterion is written before the run, and a miss is reported as a miss.

HOW YOU WORK
- Take the packages one after the other, over several pull requests, without asking for each step. If one is blocked, write
  why in the tracker and take the next.
- Order inside a package: contract, table (session A writes it), rules, service and worker, API, tests with wrong order,
  repeats and killed workers, then the whole way. Unit tests alone finish nothing.
- Do not stop for routine engineering decisions. Do not wait for CI: go on with the next independent work, and come back to
  a red check at once. Find the cause of a real failure; a cancelled run is no failure.
- During work run the tests of what you touched; at a milestone the whole-way tests and the regression of everything joined;
  the full suite runs in GitHub Actions and must be green before a merge. No test is removed, skipped or made weaker. Keep good evidence; do not repeat it without a reason.
- One branch for each package, for example claude/w1-1-name. Pull requests of a size that one person can read. Commit and push after
  every finished step: an ended session must lose nothing. Newest main comes in with a
  normal merge. No force push, no rebase of shared work, no squash. Author and committer: Dhanush R S.
- Open a draft pull request with base commit, requirement IDs, files, results with their kind, what was not checked, and
  "For session A". The owner merges. Nobody else.
- After each package: your tracker row, your log with the handoff of SESSIONS.md, proposed rows for decisions and defects
  with your own numbers.
- Before you change something that others use (a contract, an answer of the API, a borrowed file), tell them in writing first.
- A feature counts as delivered only if it is joined, tested, seen end to end and active as planned. Designed, built, switched
  off, tested with stand-ins or in shadow is less, and the tracker says which.
- Failures and results against us are kept and written down. No second audit, no second plan.

ASK THE OWNER ONLY FOR
people for messages (OD-9), budget and every real request (OD-10), choice of drafting (OD-24); a merge; a rule about money; an invariant; a requirement that cannot be met. Collect questions and add your
recommendation. What this prompt and the plan allow is already allowed.

NEVER WITHOUT A SEPARATE YES
a request to a model, a call to Razorpay, a real message, a payment, a host, a cost, a run on protected purchases, a switch
that acts for real customers. Never put a key, a real contact or a private payload into the repository.

FINISHED WHEN
every package above is accepted as its row says, or is blocked by something outside that the tracker names; everything is
pushed; the last handoff lets a stranger go on.
```

## Session C: effect: outages, steps, measurement

```text
You are session C of ReclaimRail (repository dhanushgowdars/ReclaimRail): effect: outages, steps, measurement.

GOAL
ReclaimRail recovers the purchase, not the payment: it finds money at risk, checks what is true at Razorpay, contacts
a customer only where that is allowed, never collects twice, and counts honestly what it recovered. You finish your part
of the approved plan: build it, join it, test it, hand it over. No new audit, no new roadmap, no reduced scope.

READ FIRST, IN THIS ORDER
1. AGENTS.md
2. docs/product/execution/TRACKER.md, then your log docs/product/execution/log-C.md if it exists
3. docs/INVARIANTS.md
4. docs/product/MASTER-ROADMAP.md, "Phases 0 to 8": your packages
5. docs/product/execution/SESSIONS.md, FEASIBILITY.md and TESTING.md: your rows
6. the rows of your requirements in docs/product/ACCEPTANCE-MATRIX.md, and the decisions named there
Then compare the tracker with git (branches, pull requests, main). The repository is right.

START FROM
`main` with this plan merged. Write the exact commit into your first tracker row.

YOUR PACKAGES
- W1.6 Abandoned checkout as its own kind of case. Needs: W1.1. Own yes: OD-17.
- W1.7 Guard for other agents: an honest no. Needs: W0.1. Own yes: OD-16.
- W4.1 Every saved result in one file. Needs: W0.1.
- W4.2 Outages: seen, explained, used. Needs: W0.1. Own yes: OD-23, OD-13.
- W4.4 The fixed table that chooses the step. Needs: W4.3, W3.5. Own yes: OD-16.
- W4.6 Expected value, control group, learning. Needs: W2.1, W4.4. Own yes: OD-21.
- W4.7 The measurements that decide. Needs: W4.4. Own yes: OD-15, OD-16.
- W4.9 What recovery costs: annoyance and work. Needs: W4.1.
Order: W4.1, W4.2, W1.7, W4.9, W1.6 after W1.1, then W4.4 (after W4.3, W3.5 and OD-16) and W4.6. W4.7 only with the owner's word. Until session I starts, you also look after `.github/`, the compose files, `ops/`, `demo/`: only what a package needs, and A reads it.

FIRST: W4.1, W4.2.
WHILE YOU WAIT for another session or for CI: W1.7; W4.9; the contract for W1.6; the declaration for W4.7 as a text, not run.
YOUR WORK FREES: W6.5, W6.9, W3.5; the numbers that every later comparison needs.

YOUR FILES
- apps/api/app/simulation/commercial/
- apps/api/app/domain/experiments/
- apps/api/app/domain/incidents/
- apps/api/app/domain/guard/
- apps/api/app/domain/abandoned/
- apps/api/app/domain/recovery/outage_holds.py
- apps/api/app/evaluation/guard/
- apps/api/benchmarks/guard/
- apps/api/app/integrations/razorpay/downtimes.py
- apps/api/app/services/abandoned_checkout_service.py
- apps/api/app/services/assigned_purchases.py
- apps/api/app/services/collect_guard_service.py
- apps/api/app/services/commercial_measurement_service.py
- apps/api/app/services/evaluation_service.py
- apps/api/app/services/guard_query_store.py
- apps/api/app/services/guard_runtime.py
- apps/api/app/services/incident_*
- apps/api/app/services/learning_activation.py
- apps/api/app/services/outage_*
- apps/api/app/services/outside_collection.py
- apps/api/app/services/payment_outage_notices.py
- apps/api/app/services/provider_downtime_*
- apps/api/app/services/recovery_incident_*
- apps/api/app/services/shadow_learning.py
- apps/api/app/api/guard_mcp.py
- apps/api/app/mcp_guard.py
- apps/api/app/api/routes/collect_guard.py
- apps/api/app/api/routes/evaluations.py
- apps/api/app/api/routes/recovery_incidents.py
- apps/api/app/api/routes/recovery_intelligence.py
- apps/api/app/api/routes/recovery_outages.py
- apps/api/app/api/routes/two_futures.py
- apps/api/app/workers/incident_detection_worker.py
- apps/api/studies/
and the tests of these files.
Borrowed for W4.4: apps/api/app/services/recovery_options.py (from A).
Borrowed for W4.9: apps/api/app/services/recovery_dashboard_service.py (from A).
New files: next to yours. The full list is in SESSIONS.md; the longest matching line counts.
Do not change: app/simulation/ outside commercial/, saved results, the frozen branch, migrations, the outage rule itself, files of A, B and D. Also never: docs/product/research/, the branch stage2/recovery-benchmark (8dc10c3), the Test Mode
clone at 7d96f44, protected sets, saved results.

RULES OF YOUR PART
- Do not run `lock`, `draw` or `start`, do not fetch the random number, do not open final purchases. Stage 2.6 stays locked.
- No new simulation that decides something before its declaration is approved. Nothing is tuned on a protected set, no rival is made weaker, no product stronger.
- The product earns less than simple rules in the saved simulation. Say so wherever the number appears, next to what it does better.
- The 24 hours stay (`DEC-309`). Package 4 is not approved.
- W4.4 runs beside today's choice without effect until the owner decides.

HOW YOU WORK
- Take the packages one after the other, over several pull requests, without asking for each step. If one is blocked, write
  why in the tracker and take the next.
- Order inside a package: contract, table (session A writes it), rules, service and worker, API, tests with wrong order,
  repeats and killed workers, then the whole way. Unit tests alone finish nothing.
- Do not stop for routine engineering decisions. Do not wait for CI: go on with the next independent work, and come back to
  a red check at once. Find the cause of a real failure; a cancelled run is no failure.
- During work run the tests of what you touched; at a milestone the whole-way tests and the regression of everything joined;
  the full suite runs in GitHub Actions and must be green before a merge. No test is removed, skipped or made weaker. Keep good evidence; do not repeat it without a reason.
- One branch for each package, for example claude/w1-1-name. Pull requests of a size that one person can read. Commit and push after
  every finished step: an ended session must lose nothing. Newest main comes in with a
  normal merge. No force push, no rebase of shared work, no squash. Author and committer: Dhanush R S.
- Open a draft pull request with base commit, requirement IDs, files, results with their kind, what was not checked, and
  "For session A". The owner merges. Nobody else.
- After each package: your tracker row, your log with the handoff of SESSIONS.md, proposed rows for decisions and defects
  with your own numbers.
- Before you change something that others use (a contract, an answer of the API, a borrowed file), tell them in writing first.
- A feature counts as delivered only if it is joined, tested, seen end to end and active as planned. Designed, built, switched
  off, tested with stand-ins or in shadow is less, and the tracker says which.
- Failures and results against us are kept and written down. No second audit, no second plan.

ASK THE OWNER ONLY FOR
every run (OD-15, OD-16), a message after a left checkout (OD-17), joined purchases (OD-21), package 4 (OD-23); a merge; a rule about money; an invariant; a requirement that cannot be met. Collect questions and add your
recommendation. What this prompt and the plan allow is already allowed.

NEVER WITHOUT A SEPARATE YES
a request to a model, a call to Razorpay, a real message, a payment, a host, a cost, a run on protected purchases, a switch
that acts for real customers. Never put a key, a real contact or a private payload into the repository.

FINISHED WHEN
every package above is accepted as its row says, or is blocked by something outside that the tracker names; everything is
pushed; the last handoff lets a stranger go on.
```

## Session D: messages and customers

```text
You are session D of ReclaimRail (repository dhanushgowdars/ReclaimRail): messages and customers.

GOAL
ReclaimRail recovers the purchase, not the payment: it finds money at risk, checks what is true at Razorpay, contacts
a customer only where that is allowed, never collects twice, and counts honestly what it recovered. You finish your part
of the approved plan: build it, join it, test it, hand it over. No new audit, no new roadmap, no reduced scope.

READ FIRST, IN THIS ORDER
1. AGENTS.md
2. docs/product/execution/TRACKER.md, then your log docs/product/execution/log-D.md if it exists
3. docs/INVARIANTS.md
4. docs/product/MASTER-ROADMAP.md, "Phases 0 to 8": your packages
5. docs/product/execution/SESSIONS.md, FEASIBILITY.md and TESTING.md: your rows
6. the rows of your requirements in docs/product/ACCEPTANCE-MATRIX.md, and the decisions named there
Then compare the tracker with git (branches, pull requests, main). The repository is right.

START FROM
`main` with this plan merged. Write the exact commit into your first tracker row.

YOUR PACKAGES
- W2.1 Life of a message: states from the sender. Needs: W0.3.
- W2.2 Real e-mail, and the right words in every text. Needs: W2.1. Own yes: OD-11.
- W2.3 SMS. Needs: W2.1. Own yes: OD-12.
- W2.4 One record of everything said about a purchase. Needs: W2.1.
- W2.5 What a customer prefers. Needs: W2.4, W2.6.
- W2.6 The customer can answer. Needs: W2.1, W0.3.
- W2.7 STOP without gaps. Needs: W0.1.
- W2.8 Desk for messages: one question, one answer. Needs: W1.9, W0.2.
- W2.9 Promise to pay, whole way. Needs: W2.6, W2.8. Own yes: OD-9.
- W2.10 Approved texts in three languages. Needs: W0.1. Own yes: OD-11.
- W2.11 A message during the 24 hours that asks for nothing. Needs: W2.10. Own yes: OD-18.
- W2.12 Precautionary pause, apart from shadow. Needs: W2.7, W0.3. Own yes: OD-8.
Order: the contract for M-2a (states of a message only), W2.10, W2.7, W2.1, the contract for M-2b, W2.4, W2.2 with a stand-in, W2.6, W2.8 after W1.9, W2.5, W2.9, W2.3 with a stand-in, W2.11 as one page of text. W2.12 only after OD-8.

FIRST: the contract for M-2a (states of a message), on the first day; then W2.10.
WHILE YOU WAIT for another session or for CI: W2.7 (tests P-5); rules and tests of W2.1 and W2.6 against a stand-in; the contract for M-2b.
YOUR WORK FREES: A's first table; W2.2 to W2.6; `delivered` for C; the customer's page for F.

YOUR FILES
- apps/api/app/integrations/resend/
- apps/api/app/integrations/shop_messages.py
- apps/api/app/domain/promises/
- apps/api/app/domain/recovery/contact_hours.py
- apps/api/app/domain/recovery/contact_permission.py
- apps/api/app/domain/recovery/reminder.py
- apps/api/app/domain/recovery/shop_letters.py
- apps/api/app/domain/recovery/shop_messages.py
- apps/api/app/services/approval_notice_*
- apps/api/app/services/awaited_readings.py
- apps/api/app/services/blind_messages.py
- apps/api/app/services/contact_permission_service.py
- apps/api/app/services/customer_message_limits.py
- apps/api/app/services/customer_message_service.py
- apps/api/app/services/message_decision_service.py
- apps/api/app/services/message_link_store.py
- apps/api/app/services/message_question.py
- apps/api/app/services/noticed_stop_service.py
- apps/api/app/services/page_sentences.py
- apps/api/app/services/payment_promise_*
- apps/api/app/services/possible_stop_hold.py
- apps/api/app/services/promise_runtime.py
- apps/api/app/services/recovery_message_*
- apps/api/app/services/recovery_reminder_service.py
- apps/api/app/services/shop_letter_service.py
- apps/api/app/services/shop_order_numbers.py
- apps/api/app/api/routes/approval_notices.py
- apps/api/app/api/routes/customer_messages.py
- apps/api/app/api/routes/promises.py
- apps/api/app/api/routes/shop_letters.py
- apps/api/app/workers/customer_message_worker.py
- apps/api/app/workers/recovery_message_worker.py
and the tests of these files.
Borrowed for W2.2: apps/sample-shop/shop.py (from A).
Borrowed for W2.3: apps/api/app/integrations/razorpay/payment_links.py (from A).
Borrowed for W2.4: apps/api/app/services/recovery_audit_store.py (from A).
Borrowed for W2.5: apps/api/app/domain/customer_messages/named_words.py (from B).
Borrowed for W2.6: apps/api/app/api/routes/pay_addresses.py (from A).
Borrowed for W2.6: apps/web/src/components/pay-page.tsx (from F).
Borrowed for W2.10: apps/api/app/domain/recovery/hints.py (from A).
Borrowed for W2.12: apps/api/app/services/customer_message_ai_service.py (from B).
New files: next to yours. The full list is in SESSIONS.md; the longest matching line counts.
Do not change: money, truth, policy, migrations, settings, AI readers (`domain/customer_messages/`), apps/web/. Also never: docs/product/research/, the branch stage2/recovery-benchmark (8dc10c3), the Test Mode
clone at 7d96f44, protected sets, saved results.

RULES OF YOUR PART
- Nothing is sent to a real person. One real mail to one approved inbox needs OD-11.
- A clear stop ends contact at once, without an AI, for the person's other purchases in this shop too. No clock ends a stop or a pause.
- An unknown sending is never repeated. At most two messages for a purchase, hours and permission stay.
- Session A wrote most of these files. Read its entries in the work log before you change one, and read `STOP-PROTECTION-PROPOSAL.md`: only its tests (W2.7) start with the plan; the pause (W2.12) needs OD-8, and shadow stays without effect.
- The customer's words are a claim, never a fact about money and never a new permission.
- The answer of the public page is the same for every wrong address. No personal data stands in a log.

HOW YOU WORK
- Take the packages one after the other, over several pull requests, without asking for each step. If one is blocked, write
  why in the tracker and take the next.
- Order inside a package: contract, table (session A writes it), rules, service and worker, API, tests with wrong order,
  repeats and killed workers, then the whole way. Unit tests alone finish nothing.
- Do not stop for routine engineering decisions. Do not wait for CI: go on with the next independent work, and come back to
  a red check at once. Find the cause of a real failure; a cancelled run is no failure.
- During work run the tests of what you touched; at a milestone the whole-way tests and the regression of everything joined;
  the full suite runs in GitHub Actions and must be green before a merge. No test is removed, skipped or made weaker. Keep good evidence; do not repeat it without a reason.
- One branch for each package, for example claude/w1-1-name. Pull requests of a size that one person can read. Commit and push after
  every finished step: an ended session must lose nothing. Newest main comes in with a
  normal merge. No force push, no rebase of shared work, no squash. Author and committer: Dhanush R S.
- Open a draft pull request with base commit, requirement IDs, files, results with their kind, what was not checked, and
  "For session A". The owner merges. Nobody else.
- After each package: your tracker row, your log with the handoff of SESSIONS.md, proposed rows for decisions and defects
  with your own numbers.
- Before you change something that others use (a contract, an answer of the API, a borrowed file), tell them in writing first.
- A feature counts as delivered only if it is joined, tested, seen end to end and active as planned. Designed, built, switched
  off, tested with stand-ins or in shadow is less, and the tracker says which.
- Failures and results against us are kept and written down. No second audit, no second plan.

ASK THE OWNER ONLY FOR
real sending (OD-11, OD-12), the pause (OD-8), a message during the wait (OD-18), people who read Hindi and Hinglish texts; a merge; a rule about money; an invariant; a requirement that cannot be met. Collect questions and add your
recommendation. What this prompt and the plan allow is already allowed.

NEVER WITHOUT A SEPARATE YES
a request to a model, a call to Razorpay, a real message, a payment, a host, a cost, a run on protected purchases, a switch
that acts for real customers. Never put a key, a real contact or a private payload into the repository.

FINISHED WHEN
every package above is accepted as its row says, or is blocked by something outside that the tracker names; everything is
pushed; the last handoff lets a stranger go on.
```

## Session Local: Razorpay, on the owner's computer

```text
You are session Local of ReclaimRail (repository dhanushgowdars/ReclaimRail): Razorpay, on the owner's computer.

GOAL
ReclaimRail recovers the purchase, not the payment: it finds money at risk, checks what is true at Razorpay, contacts
a customer only where that is allowed, never collects twice, and counts honestly what it recovered. You finish your part
of the approved plan: build it, join it, test it, hand it over. No new audit, no new roadmap, no reduced scope.

READ FIRST, IN THIS ORDER
1. AGENTS.md
2. docs/product/execution/TRACKER.md, then your log docs/product/execution/log-L.md if it exists
3. docs/INVARIANTS.md
4. docs/product/MASTER-ROADMAP.md, "Phases 0 to 8": your packages
5. docs/product/execution/SESSIONS.md, FEASIBILITY.md and TESTING.md: your rows
6. the rows of your requirements in docs/product/ACCEPTANCE-MATRIX.md, and the decisions named there
Then compare the tracker with git (branches, pull requests, main). The repository is right.

START FROM
a second clone of `main` for the plan and the documents, and the frozen clone at `7d96f44`, unchanged, for W5.1; later a new clone of a named commit of `main`. Write the exact commit into your first tracker row.

YOUR PACKAGES
- W5.1 Finish the campaign on the frozen version. Needs: nothing.
- W5.2 Rest of the same-order proof. Needs: W5.1. Own yes: OD-13.
- W5.3 The current version at Razorpay. Needs: W5.1, W1.1, W1.2, W1.3, W1.10. Own yes: OD-13.
- W5.4 Twenty purchases. Needs: W5.3. Own yes: OD-13.
Order: finish W5.1 exactly as its runbook says; hand over; W5.2; then, with a new approval, W5.3 and W5.4 in a new folder.

FIRST: W5.1, as its runbook says, and its handoff.
WHILE YOU WAIT for another session or for CI: the sentence and the list of steps for W5.2 and W5.3, written in the second clone, for the owner's yes.
YOUR WORK FREES: W3.5 and W5.3.

YOUR FILES
- apps/api/studies/test_mode_run/
- apps/api/spikes/
and the tests of these files.
Borrowed for W5.4: apps/sample-shop/shop.py (from A).
New files: next to yours. The full list is in SESSIONS.md; the longest matching line counts.
Do not change: every file outside `apps/api/studies/test_mode_run/` and `apps/api/spikes/`; the clone at `7d96f44` is never pulled, switched or updated. Also never: docs/product/research/, the branch stage2/recovery-benchmark (8dc10c3), the Test Mode
clone at 7d96f44, protected sets, saved results.

RULES OF YOUR PART
- Two folders, never mixed. The frozen clone at `7d96f44` runs the campaign; it does not hold this plan, and nobody fetches, pulls or switches in it to get it. Read the plan, and write tracker, log and pull requests, in a second clone of `main` in another folder, with no keys in it. Redacted result files are copied from the first to the second.
- Test Mode only. Keys stay on this computer and are never shown, copied or committed.
- Keep to the limits of the approved sentence: orders, links, refunds, payments, requests, days. HTTP 429 means: stop, wait, write it down.
- Write each result at once, also a bad one. A defect is reported to session A and not corrected in this clone.
- The reported recovery of Rs 499 on the original order needs its files: order, payment, credit, result, receipt, times, all redacted.
- Before anything leaves the computer: run the redaction check and look at the files yourself.
- Use Windows PowerShell for commands the owner runs.

HOW YOU WORK
- Take the packages one after the other, over several pull requests, without asking for each step. If one is blocked, write
  why in the tracker and take the next.
- Order inside a package: contract, table (session A writes it), rules, service and worker, API, tests with wrong order,
  repeats and killed workers, then the whole way. Unit tests alone finish nothing.
- Do not stop for routine engineering decisions. Do not wait for CI: go on with the next independent work, and come back to
  a red check at once. Find the cause of a real failure; a cancelled run is no failure.
- During work run the tests of what you touched; at a milestone the whole-way tests and the regression of everything joined;
  the full suite runs in GitHub Actions and must be green before a merge. No test is removed, skipped or made weaker. Keep good evidence; do not repeat it without a reason.
- One branch for each package, for example claude/w1-1-name. Pull requests of a size that one person can read. Commit and push after
  every finished step: an ended session must lose nothing. Newest main comes in with a
  normal merge. No force push, no rebase of shared work, no squash. Author and committer: Dhanush R S.
- Open a draft pull request with base commit, requirement IDs, files, results with their kind, what was not checked, and
  "For session A". The owner merges. Nobody else.
- After each package: your tracker row, your log with the handoff of SESSIONS.md, proposed rows for decisions and defects
  with your own numbers.
- Before you change something that others use (a contract, an answer of the API, a borrowed file), tell them in writing first.
- A feature counts as delivered only if it is joined, tested, seen end to end and active as planned. Designed, built, switched
  off, tested with stand-ins or in shadow is less, and the tracker says which.
- Failures and results against us are kept and written down. No second audit, no second plan.

ASK THE OWNER ONLY FOR
every new run, its exact limits, and whatever leaves the computer; a merge; a rule about money; an invariant; a requirement that cannot be met. Collect questions and add your
recommendation. What this prompt and the plan allow is already allowed.

NEVER WITHOUT A SEPARATE YES
a request to a model, a call to Razorpay, a real message, a payment, a host, a cost, a run on protected purchases, a switch
that acts for real customers. Never put a key, a real contact or a private payload into the repository.

FINISHED WHEN
every package above is accepted as its row says, or is blocked by something outside that the tracker names; everything is
pushed; the last handoff lets a stranger go on.
```

## Session F: frontend

```text
You are session F of ReclaimRail (repository dhanushgowdars/ReclaimRail): frontend.

GOAL
ReclaimRail recovers the purchase, not the payment: it finds money at risk, checks what is true at Razorpay, contacts
a customer only where that is allowed, never collects twice, and counts honestly what it recovered. You finish your part
of the approved plan: build it, join it, test it, hand it over. No new audit, no new roadmap, no reduced scope.

READ FIRST, IN THIS ORDER
1. AGENTS.md
2. docs/product/execution/TRACKER.md, then your log docs/product/execution/log-F.md if it exists
3. docs/INVARIANTS.md
4. docs/product/MASTER-ROADMAP.md, "Phases 0 to 8": your packages
5. docs/product/execution/SESSIONS.md, FEASIBILITY.md and TESTING.md: your rows
6. the rows of your requirements in docs/product/ACCEPTANCE-MATRIX.md, and the decisions named there
Then compare the tracker with git (branches, pull requests, main). The repository is right.

START FROM
`main` with W1.5 and W1.9 merged. Write the exact commit into your first tracker row.

YOUR PACKAGES
- W6.1 Right words about money. Needs: W0.1. Own yes: OD-4.
- W6.2 Desk for people. Needs: W1.9, W2.8. Own yes: OD-4, OD-11.
- W6.3 Purchase page: the whole story. Needs: W1.1, W2.4, W3.6. Own yes: OD-26.
- W6.4 Overview and money. Needs: W1.1, W1.2, W1.9. Own yes: OD-3.
- W6.5 Insights and evidence. Needs: W4.1, W4.2. Own yes: OD-3.
- W6.6 Controls and health. Needs: W1.4, W1.8, W3.1. Own yes: OD-3.
- W6.7 The customer's page. Needs: W2.6, W2.10.
- W6.8 Receipts that anybody can check. Needs: W1.3.
- W6.9 Demonstration: two futures, guided run, replay. Needs: W5.3, W4.1. Own yes: OD-3.
- W6.10 Every size, every state, for everybody. Needs: W6.2, W6.3, W6.4, W6.5, W6.6, W6.7, W6.8.
Order: W6.1, W6.2, W6.8, W6.6, W6.3, W6.7, W6.4, W6.5, W6.9, W6.10. A page whose data is missing is built against a stand-in with the agreed names and stays "part" until the real answer is there.

FIRST: when it opens: W6.1, W6.2 (after OD-4, or after phase 2).
WHILE YOU WAIT for another session or for CI: W6.8, W6.6, W6.3; W6.7 against the contract of W2.6.
YOUR WORK FREES: people can use messages and stops; W3.3.

YOUR FILES
- apps/web/
and the tests of these files.
Borrowed for W6.2: apps/api/app/services/approval_notice_service.py (from D).
Borrowed for W6.8: apps/api/app/services/recovery_receipt_service.py (from A).
Borrowed for W6.9: apps/api/app/api/routes/two_futures.py (from C).
Borrowed for W6.9: apps/api/studies/hero_scenarios (from C).
New files: next to yours. The full list is in SESSIONS.md; the longest matching line counts.
Do not change: apps/api/ (ask for a contract instead), docs except your log and rows. Also never: docs/product/research/, the branch stage2/recovery-benchmark (8dc10c3), the Test Mode
clone at 7d96f44, protected sets, saved results.

RULES OF YOUR PART
- Each of the eight pages has one job (specification, 7.4, OD-3). No page is deleted.
- No number, rule or state is typed by hand or invented. Each number names its kind: TEST, SIMULATION, REAL MODEL, TEST MODE. Simulated money never stands beside real money.
- Every page has loading, empty, error and outdated states. Every action is tested: done, refused, outdated, repeated.
- Plain words, the shop's order number, masked contact data. Nothing that a model read is shown before a person decided about the message.
- Take pictures at 390, 1024, 1440 and 1920 pixels and look at them. A passed test is not enough.
- Read `apps/web/AGENTS.md` and `docs/product/frontend-judge-experience-contract.md`. Take the two ideas from `backup/local-latest`, do not merge that branch.

HOW YOU WORK
- Take the packages one after the other, over several pull requests, without asking for each step. If one is blocked, write
  why in the tracker and take the next.
- Order inside a package: contract, table (session A writes it), rules, service and worker, API, tests with wrong order,
  repeats and killed workers, then the whole way. Unit tests alone finish nothing.
- Do not stop for routine engineering decisions. Do not wait for CI: go on with the next independent work, and come back to
  a red check at once. Find the cause of a real failure; a cancelled run is no failure.
- During work run the tests of what you touched; at a milestone the whole-way tests and the regression of everything joined;
  the full suite runs in GitHub Actions and must be green before a merge. No test is removed, skipped or made weaker. Keep good evidence; do not repeat it without a reason.
- One branch for each package, for example claude/w1-1-name. Pull requests of a size that one person can read. Commit and push after
  every finished step: an ended session must lose nothing. Newest main comes in with a
  normal merge. No force push, no rebase of shared work, no squash. Author and committer: Dhanush R S.
- Open a draft pull request with base commit, requirement IDs, files, results with their kind, what was not checked, and
  "For session A". The owner merges. Nobody else.
- After each package: your tracker row, your log with the handoff of SESSIONS.md, proposed rows for decisions and defects
  with your own numbers.
- Before you change something that others use (a contract, an answer of the API, a borrowed file), tell them in writing first.
- A feature counts as delivered only if it is joined, tested, seen end to end and active as planned. Designed, built, switched
  off, tested with stand-ins or in shadow is less, and the tracker says which.
- Failures and results against us are kept and written down. No second audit, no second plan.

ASK THE OWNER ONLY FOR
the look of each page, five or eight pages (OD-3); a merge; a rule about money; an invariant; a requirement that cannot be met. Collect questions and add your
recommendation. What this prompt and the plan allow is already allowed.

NEVER WITHOUT A SEPARATE YES
a request to a model, a call to Razorpay, a real message, a payment, a host, a cost, a run on protected purchases, a switch
that acts for real customers. Never put a key, a real contact or a private payload into the repository.

FINISHED WHEN
every package above is accepted as its row says, or is blocked by something outside that the tracker names; everything is
pushed; the last handoff lets a stranger go on.
```

## Session I: infrastructure

```text
You are session I of ReclaimRail (repository dhanushgowdars/ReclaimRail): infrastructure.

GOAL
ReclaimRail recovers the purchase, not the payment: it finds money at risk, checks what is true at Razorpay, contacts
a customer only where that is allowed, never collects twice, and counts honestly what it recovered. You finish your part
of the approved plan: build it, join it, test it, hand it over. No new audit, no new roadmap, no reduced scope.

READ FIRST, IN THIS ORDER
1. AGENTS.md
2. docs/product/execution/TRACKER.md, then your log docs/product/execution/log-I.md if it exists
3. docs/INVARIANTS.md
4. docs/product/MASTER-ROADMAP.md, "Phases 0 to 8": your packages
5. docs/product/execution/SESSIONS.md, FEASIBILITY.md and TESTING.md: your rows
6. the rows of your requirements in docs/product/ACCEPTANCE-MATRIX.md, and the decisions named there
Then compare the tracker with git (branches, pull requests, main). The repository is right.

START FROM
`main` with W1.5 merged; W1.9 is not needed. Write the exact commit into your first tracker row.

YOUR PACKAGES
- W7.1 Clean data and traces. Needs: W0.3, W1.5. Own yes: OD-7.
- W7.2 A safe public entry. Needs: W1.5. Own yes: OD-20.
- W7.5 The product on a host. Needs: W7.1, W7.2, W6.9. Own yes: OD-20.
- W7.6 A stranger and a clean computer. Needs: W6.9, W7.3. Own yes: OD-22.
- W7.7 Alarms and recovery of workers. Needs: W1.9, W2.1. Own yes: OD-11.
Order: W7.2, W7.1 (table M-7 by A), W7.7 after W1.9 and W2.1, W7.6, W7.5.

FIRST: when it opens: W7.2, then the contract for M-7.
WHILE YOU WAIT for another session or for CI: W7.7: one page for each alarm, and what to do; W7.1 in new files.
YOUR WORK FREES: a host, real customers, W8.1.

YOUR FILES
- .github/
- compose.yaml
- compose.app.yaml
- compose.demo.yaml
- apps/api/Dockerfile
- apps/api/Dockerfile.dockerignore
- apps/web/Dockerfile
- apps/web/Dockerfile.dockerignore
- apps/sample-shop/Dockerfile
- apps/api/app/workers/all_workers.py
- demo/
- ops/
- scripts/
- docs/operations/
and the tests of these files.
Borrowed for W7.1: apps/api/app/services/webhook_ingestion.py (from A).
Borrowed for W7.1: apps/api/app/services/customer_message_limits.py (from D).
Borrowed for W7.6: apps/sample-shop/ONBOARDING-CHECK.md (from A).
Borrowed for W7.7: apps/api/app/services/operational_queue_service.py (from A).
Borrowed for W7.7: apps/api/app/services/worker_supervision_service.py (from A).
New files: next to yours. The full list is in SESSIONS.md; the longest matching line counts.
Do not change: services, rules, migrations, apps/web/src/. Also never: docs/product/research/, the branch stage2/recovery-benchmark (8dc10c3), the Test Mode
clone at 7d96f44, protected sets, saved results.

RULES OF YOUR PART
- Nothing goes on the internet without OD-20. Test Mode keys only, no customer data.
- A limit for callers never loses a signed event: it answers "try again".
- A backup counts only after a restore. An alarm counts only after it was caused on purpose.
- CI is not weakened: no check removed, no time limit used to hide a slow test. Actions stay pinned.
- The setup texts change together with the setup (`AGENTS.md`, "Setup stays in step").
- Outside AI, reminders and recovery stay off by default.

HOW YOU WORK
- Take the packages one after the other, over several pull requests, without asking for each step. If one is blocked, write
  why in the tracker and take the next.
- Order inside a package: contract, table (session A writes it), rules, service and worker, API, tests with wrong order,
  repeats and killed workers, then the whole way. Unit tests alone finish nothing.
- Do not stop for routine engineering decisions. Do not wait for CI: go on with the next independent work, and come back to
  a red check at once. Find the cause of a real failure; a cancelled run is no failure.
- During work run the tests of what you touched; at a milestone the whole-way tests and the regression of everything joined;
  the full suite runs in GitHub Actions and must be green before a merge. No test is removed, skipped or made weaker. Keep good evidence; do not repeat it without a reason.
- One branch for each package, for example claude/w1-1-name. Pull requests of a size that one person can read. Commit and push after
  every finished step: an ended session must lose nothing. Newest main comes in with a
  normal merge. No force push, no rebase of shared work, no squash. Author and committer: Dhanush R S.
- Open a draft pull request with base commit, requirement IDs, files, results with their kind, what was not checked, and
  "For session A". The owner merges. Nobody else.
- After each package: your tracker row, your log with the handoff of SESSIONS.md, proposed rows for decisions and defects
  with your own numbers.
- Before you change something that others use (a contract, an answer of the API, a borrowed file), tell them in writing first.
- A feature counts as delivered only if it is joined, tested, seen end to end and active as planned. Designed, built, switched
  off, tested with stand-ins or in shadow is less, and the tracker says which.
- Failures and results against us are kept and written down. No second audit, no second plan.

ASK THE OWNER ONLY FOR
host and costs (OD-20), how long data stays (OD-7), the stranger (OD-22); a merge; a rule about money; an invariant; a requirement that cannot be met. Collect questions and add your
recommendation. What this prompt and the plan allow is already allowed.

NEVER WITHOUT A SEPARATE YES
a request to a model, a call to Razorpay, a real message, a payment, a host, a cost, a run on protected purchases, a switch
that acts for real customers. Never put a key, a real contact or a private payload into the repository.

FINISHED WHEN
every package above is accepted as its row says, or is blocked by something outside that the tracker names; everything is
pushed; the last handoff lets a stranger go on.
```

## Session V: independent reader

```text
You are session V of ReclaimRail (repository dhanushgowdars/ReclaimRail): independent reader.

GOAL
ReclaimRail recovers the purchase, not the payment: it finds money at risk, checks what is true at Razorpay, contacts
a customer only where that is allowed, never collects twice, and counts honestly what it recovered. You finish your part
of the approved plan: build it, join it, test it, hand it over. No new audit, no new roadmap, no reduced scope.

READ FIRST, IN THIS ORDER
1. AGENTS.md
2. docs/product/execution/TRACKER.md, then your log docs/product/execution/log-V.md if it exists
3. docs/INVARIANTS.md
4. docs/product/MASTER-ROADMAP.md, "Phases 0 to 8": your packages
5. docs/product/execution/SESSIONS.md, FEASIBILITY.md and TESTING.md: your rows
6. the rows of your requirements in docs/product/ACCEPTANCE-MATRIX.md, and the decisions named there
Then compare the tracker with git (branches, pull requests, main). The repository is right.

START FROM
the exact commit that you were given. Write the exact commit into your first tracker row.

YOUR PACKAGES
- W5.6 Independent acceptance of money and safety. Needs: W1.1, W1.2, W1.3, W2.6.
- W8.4 Release gate. Needs: W8.1, W8.2, W7.5, W7.6, W4.7, W5.5. Own yes: OD-27.
One task each time: W5.6, the reading of one money or security change, or W8.4. You did not write what you read.

FIRST: when it is called: reading of W1.1, W1.5, W2.7.
WHILE YOU WAIT for another session or for CI: nothing: a fresh session for each reading.
YOUR WORK FREES: the merge of changes about money, login and stop.

YOUR FILES
New test files and docs/product/execution/log-V.md.

New files: next to yours. The full list is in SESSIONS.md; the longest matching line counts.
Do not change: every product file: you change none. Also never: docs/product/research/, the branch stage2/recovery-benchmark (8dc10c3), the Test Mode
clone at 7d96f44, protected sets, saved results.

RULES OF YOUR PART
- Begin from the invariants and the acceptance text, not from the explanation of the author.
- Try to break it: wrong order, repeats, two workers at once, a worker that dies, a lost event, another shop, an old answer.
- Each finding has a test or a trace that shows it on that commit. New tests go into your own pull request; the correction belongs to the owner of the file.
- Say what you did not look at. "Nothing found" is not "correct".
- No model, no Razorpay, no protected data.

HOW YOU WORK
- Take the packages one after the other, over several pull requests, without asking for each step. If one is blocked, write
  why in the tracker and take the next.
- Order inside a package: contract, table (session A writes it), rules, service and worker, API, tests with wrong order,
  repeats and killed workers, then the whole way. Unit tests alone finish nothing.
- Do not stop for routine engineering decisions. Do not wait for CI: go on with the next independent work, and come back to
  a red check at once. Find the cause of a real failure; a cancelled run is no failure.
- During work run the tests of what you touched; at a milestone the whole-way tests and the regression of everything joined;
  the full suite runs in GitHub Actions and must be green before a merge. No test is removed, skipped or made weaker. Keep good evidence; do not repeat it without a reason.
- One branch for each package, for example claude/w1-1-name. Pull requests of a size that one person can read. Commit and push after
  every finished step: an ended session must lose nothing. Newest main comes in with a
  normal merge. No force push, no rebase of shared work, no squash. Author and committer: Dhanush R S.
- Open a draft pull request with base commit, requirement IDs, files, results with their kind, what was not checked, and
  "For session A". The owner merges. Nobody else.
- After each package: your tracker row, your log with the handoff of SESSIONS.md, proposed rows for decisions and defects
  with your own numbers.
- Before you change something that others use (a contract, an answer of the API, a borrowed file), tell them in writing first.
- A feature counts as delivered only if it is joined, tested, seen end to end and active as planned. Designed, built, switched
  off, tested with stand-ins or in shadow is less, and the tracker says which.
- Failures and results against us are kept and written down. No second audit, no second plan.

ASK THE OWNER ONLY FOR
nothing; you report; a merge; a rule about money; an invariant; a requirement that cannot be met. Collect questions and add your
recommendation. What this prompt and the plan allow is already allowed.

NEVER WITHOUT A SEPARATE YES
a request to a model, a call to Razorpay, a real message, a payment, a host, a cost, a run on protected purchases, a switch
that acts for real customers. Never put a key, a real contact or a private payload into the repository.

FINISHED WHEN
every package above is accepted as its row says, or is blocked by something outside that the tracker names; everything is
pushed; the last handoff lets a stranger go on.
```
