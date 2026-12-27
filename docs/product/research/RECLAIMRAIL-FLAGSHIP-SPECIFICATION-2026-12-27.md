# ReclaimRail: flagship product and technical specification

27 December 2026. Basis: the code at the head of pull request 31 (`4fb3f25`), the independent review of 25 December, the independent review of 27 December, and the governing documents. Design only: nothing was run, called or changed.

This document proposes. It approves nothing, removes no requirement and replaces no roadmap. Every item keeps its existing ID (F, P, G, DEMO, REG, BASE, RR, AR, OP, EFF, T). Where something is new, it is marked PROPOSED and listed in section 12 for the owner.

## 0. How to read this

**Status of a component**

| Label | Meaning |
| --- | --- |
| BUILT | in the code and covered by tests with a simulated Razorpay |
| GATED | built, but off by default or without a way in |
| APPROVED | accepted in the matrix (AR, OP, F rows), not built |
| PROPOSED | new in this document or in the 27 December review; needs the owner |

**Kinds of evidence**, as in `ENGINEERING-EVIDENCE.md`: TEST, SIMULATION, REAL MODEL, TEST MODE, and REPLAY (documented Razorpay events played against the real services). They are never added together.

Effort is my judgement: S is up to one day, M is two to three, L is four or more, at a careful pace with tests.

---

## 1. The nine questions, in brief

1. **What will the finished ReclaimRail do?** For every purchase a shop has not been paid for, it establishes what really happened to the money, diagnoses why, chooses the safe step with the highest expected extra revenue, carries it out on the original Razorpay order, confirms the result with the provider, tells the shop so it can fulfil, counts the money once, and reports how much of it would not have come without the product. Other agents can ask it whether they may collect.
2. **How will its intelligence work?** Four techniques, each where it fits: a table and rules for documented facts, statistics that learn from outcomes for step and timing, a random control group for measurement, and language models for text and conflicting evidence only. Every model output is checked against stored evidence before it can influence anything. Section 4.
3. **How do the components connect?** One pipeline: signals, truth, diagnosis, allowed options, selection, safety re-check, durable action, provider confirmation, shop notification, ledger, receipt, learning. Section 6.1 marks each step as built, missing or proposed.
4. **What happens when a component fails?** Every intelligence component has a deterministic fallback one level down, and every provider action is recorded before it is sent and looked up before it is repeated. Section 6.3.
5. **Why would a merchant find it useful?** It recovers sales without charging anyone twice, it needs a person only for real exceptions, the recovered payment lands on the order the shop already knows, and the reported gain is measured against customers who were left alone.
6. **What makes it advanced and different?** Purchase-level payment truth across orders, late-success protection, reconcile-before-retry, self-verifying AI, and incremental measurement with stored assignment probabilities, offered together and exposed to other agents. Section 8 separates what is rare from what is common.
7. **How will we prove it?** A three-level ladder: Test Mode shows the mechanism with real provider answers, replay shows what Test Mode cannot produce, simulation shows that the estimators and learners are correct against a known truth. None is presented as real revenue. Section 9.
8. **What makes it a flagship portfolio project?** One system that shows distributed-systems reliability, financial correctness, applied statistics, bounded AI with evaluation, an agent interface and a full-stack product, with honest evidence for each. Section 8.
9. **What next, and in what order?** M3 as a thin working slice through the real runtime, then diagnosis and outages into decisions, then selection with the control group, then the live reader, the guard for agents, pages and the final run. Section 11.

---

## 2. Product vision

**ReclaimRail is the collect-once control plane for a Razorpay shop.** Its unit is the purchase, not the payment. It answers three questions for every unpaid purchase and acts on the answers:

- *What is true?* Has money moved, on which order, and can an earlier attempt still succeed?
- *What should happen?* Which permitted step has the highest expected extra revenue for this cause, method and moment, or is doing nothing better?
- *What did it earn?* How much was recovered, counted once, and how much of that would have arrived anyway?

It is not a reminder tool. Contacting the customer is one of several steps, and the product is built so that a shop's existing channels, or Razorpay's own agents, can deliver the contact.

### Flagship capabilities

| # | Capability | One-line claim it must earn | Status today |
| --- | --- | --- | --- |
| 1 | Purchase truth engine | One versioned answer about the money across every attempt, order and link | BUILT |
| 2 | Failure diagnosis | A cause, a hypothesis or an honest "cannot be known" for every failure, without a customer message | table BUILT, not connected |
| 3 | Recovery strategy engine | Chooses route, hint and timing inside the policy's allowed list, and learns from outcomes | APPROVED, slot only |
| 4 | Collect-once execution | Finishes the purchase on its original order; a late first payment cannot become a second sale | link route BUILT; original order APPROVED |
| 5 | Incremental measurement | Extra money against customers left alone, with its interval and stored assignment probabilities | APPROVED |
| 6 | Guard for other agents | Any agent can ask "may I collect?" and gets a short-lived, evidence-bound answer | APPROVED |
| 7 | Self-verifying AI | Every model statement is checked against stored evidence; what fails is discarded and the rules decide | claim checker BUILT |
| 8 | Verifiable evidence | A receipt per recovery whose hashes a third party can check | backend BUILT |

Supporting capabilities: outage intelligence, the exception desk, order registration, the customer resume page with the reply reader, the revenue leak brief.

### What the finished product will not be

- A WhatsApp or voice sender. Razorpay and its partners ship these.
- A free agent with payment tools.
- A predictor trained on invented customers and presented as commercial proof.
- A multi-merchant service with partner sign-in. One shop, connected end to end, is the scope. The limit is stated openly.

---

## 3. Architecture

### 3.1 Layers

```text
 SIGNALS            TRUTH               UNDERSTAND          DECIDE                 ACT                    PROVE
 Razorpay events -> payment truth    -> diagnosis        -> policy: allowed     -> original-order      -> ledger (once)
 order registry     purchase record     outage state        options                resume                 receipt
 downtime notices   reconciliation      connections         selection (learned)    link (fallback)        control group
 shop status        late-success        reply reader        adjudicator (AI)       intent to the shop     extra money
 customer replies   guard               investigator        policy checks again    result to the shop     learning
 agent queries                                              person: exceptions     stop / wait
```

| Layer | Exists | Changes | New |
| --- | --- | --- | --- |
| Signals | signed webhooks, outbox, Redis stream, order registration, customer-message endpoint | general intake switched on with evidence | downtime events, purchase status from the shop, resume-page replies, guard queries |
| Truth | truth resolver, purchase grouping, bounded reconciliation, compensation | none | credit for a payment on the original order (T-28) |
| Understand | failure classes (definite, uncertain, unknown), eight connections, outage detector, rule reader, investigator | diagnosis table connected | sequence diagnosis, fused outage state, live reader |
| Decide | policy, limits, stops, fact-bound approvals, ten interventions with alternatives | approvals for exceptions only | option list, value model, adjudicator, experiment assignment |
| Act | durable intents, link creation with lookup, message, link withdrawal | link becomes fallback | resume session, intent delivery to the shop, outcome delivery to the shop |
| Prove | ledger, hash-chained history, receipts, two simulated worlds | receipt hash sent to the shop | assignment log, estimator, posterior snapshots |

### 3.2 Runtime

Today: API, webhook ingress, nine workers and the web app, twelve processes, started by a Windows script. Postgres 17 and Redis 8.

Proposed, without deleting any worker module:

- One entry point that runs all nine worker loops as tasks in one process, for hosting and for the demo. The separate processes stay available for local work.
- Container images for the API and the web app, and a compose profile that starts the whole product on Linux.
- One hosted instance with a stable HTTPS address for Razorpay's webhooks.
- The misnamed `payment_lab_recovery_worker` keeps its file name until a rename is approved; the spec calls it the recovery worker.

### 3.3 New persistent entities

All proposed. Names are suggestions. Each needs a migration tested up, down and up again.

| Entity | Purpose | Key fields | Requirement |
| --- | --- | --- | --- |
| `resume_sessions` | one signed address for one purchase | purchase, order, token hash, expires, opened, payment reported, state | AR-01 |
| `recovery_credits` | one credit per purchase, whatever the route | purchase (unique), route, payment, resume session or link, credited at | T-28, F-27 |
| `merchant_deliveries` | outbox of signed messages to the shop | kind (intent, result), purchase, payload hash, attempts, next try, acknowledged | AR-10, T-27 |
| `failure_diagnoses` | diagnosis of each failed attempt and of the purchase | attempt, causes, status, gaps, documented step, catalog date, hypothesis source | AR-02, T-19 |
| `provider_downtimes` | Razorpay's own downtime notices | provider id, method, issuer or app, severity, begin, end, state, payload hash | AR-09, T-25 |
| `experiment_assignments` | who was left alone and with what probability | purchase (unique), policy version, stratum, arm, probability, assigned at | AR-11 |
| `option_posteriors` | what the value model currently believes | group, option, successes, trials, version, updated at | AR-04 |
| `strategy_choices` | how one step was chosen | decision, allowed options, score per option, chosen, chooser (rule, table, model), probability, runner-up | AR-03 |
| `guard_queries` | every question an outside agent asked | agent, purchase, intended action, verdict, reason, truth version, valid until | AR-13 |
| `approval_notices` | that a person was told | approval, channel, sent, opened | AR-06 |

Extended: `purchases.status` gains cancelled and expired (T-18); `recovery_actions` gains a route; `customer_messages` gains the source `resume_page`.

### 3.4 Complexity to reduce, with the owner's consent

| Item | Proposal |
| --- | --- |
| Gemini planner, Gemini investigator, Mistral client: about 3,300 lines with no runtime effect | mark OBSOLETE in the documents and leave the files; build nothing more on them |
| Step-by-step message reader | stays unused, as decided |
| Twelve processes for a demo | the single worker process above |
| The larger M2 run, a third investigator pilot, more receipt layers | not started |
| Eight documents after every task | keep the rule for milestones; the owner may allow a single work-log entry for small tasks |

---

## 4. Intelligence architecture

### 4.1 Which technique where

| Decision | Technique | Why this one | Why not the others |
| --- | --- | --- | --- |
| Has money moved? | stored provider evidence and code | it is a fact | a model must never set truth (invariants 1 to 10) |
| Why did this attempt fail? | table of Razorpay's 110 documented reasons, plus rules on source, step and method | documented knowledge is a lookup | a model would only restate the table, as the first investigator pilot showed |
| Why did this sequence of attempts fail, when reasons are vague or disagree? | language model over a masked timeline, each cited field checked | open combination of signals; the place where models beat rules | no labelled data to train a classifier |
| Is a method or bank down? | Razorpay's downtime notice first; our rate comparison over time windows second | the provider knows more than one shop's traffic | a model adds nothing to a signed notice |
| Which permitted step, and when? | Beta-Binomial posteriors per cause group and option, chosen by Thompson sampling | few options, binary outcome, little data: a small Bayesian table is the right size | gradient boosting needs data we do not have; a language model explores badly and cannot be audited for probabilities |
| Which step, when a customer's words or conflicting evidence bear on it? | language model picks one option from the allowed list | only it can use unstructured text | the table cannot read "card limit over, UPI tomorrow" |
| Did the product earn anything? | random control group, intention-to-treat difference, interval | the only method that separates caused payments from payments that would have come | last-touch counting overstates, by half or more in vendors' own examples |
| What does the customer mean? | language model, one call, with the rule reader as floor | Hindi, English and mixed text | rules read 9 of 40 exactly right against 31 of 40 (REAL MODEL, invented messages) |
| What should a person look at in a conflict? | tool-calling investigator with the claim checker | long-tail evidence reading | no rule set covers every conflict |
| Is the action allowed? | policy code | safety | never a model |

### 4.2 Components

Each block names its data, trigger, output, effect, baseline, cost and failure behaviour.

**I1. Failure diagnosis (deterministic). AR-02, T-19, F-07, F-14, DEMO-09.**
- *Data and source:* `error_code`, `error_reason`, `error_source`, `error_step`, method, bank or app, from the `payment.failed` payload already stored in `payment_evidence`; all attempts of the purchase.
- *Enough data?* Yes. It needs no history.
- *Trigger:* every failed attempt, inside payment projection.
- *Logic:* `diagnose_attempt` and `diagnose_purchase` in `domain/payments/diagnosis.py`, using `integrations/razorpay/error_catalog.py`. Output per attempt: possible causes (13 classes), status (documented, uncertain, cannot be known), gaps (9 kinds), documented step (8 kinds).
- *Effect on behaviour:* sets the hint of the step (other method, correct details, try later), sets the group used by the value model, turns `do_not_collect` and `shop_setup` into "no recovery, tell the shop", and feeds the settle time under the rule the owner approves.
- *Baseline:* today's three classes. Gate: at least 90% right on documented reasons.
- *Failure:* an unknown reason is "cannot be known" and is treated with today's caution.
- *Cost:* none.

**I2. Sequence diagnosis (language model). AR-02, EFF-01, RR-02.**
- *Trigger:* only when a purchase has two or more failed attempts whose causes differ, or one attempt that is uncertain with gaps and an overlapping outage. Never for a single documented reason.
- *Input:* masked timeline (method, reason fields, minutes between attempts, outage overlap), the catalog entries for the reasons seen. No contact data, no provider IDs, amount as a band.
- *Output (strict form):* one cause class or `cannot_be_known`, the fields that support it, one sentence in plain words.
- *Verification:* each cited field must exist with the cited value; otherwise the answer is discarded.
- *Effect:* a hypothesis label used for the hint and the explanation. It never sets truth and never shortens a wait.
- *Baseline:* the table alone. The model is kept only if it beats the table by 10 points on vague and repeated cases (the existing acceptance of AR-02) with 0 invented causes (EFF-01).
- *Cost:* one call of about 1,500 tokens for a minority of purchases.
- *Failure:* table result stands.

**I3. Outage state (notice plus statistics). AR-09, F-09, F-10, RR-07, T-25.**
- *Data and source:* Razorpay's `payment.downtime.started`, `.updated`, `.resolved`, `.scheduled`, `.cancelled` webhooks and the downtime fetch as fallback every five minutes; our own failure rates in five-minute windows against a twelve-window baseline (`domain/incidents/detector.py`).
- *Enough data?* The notice needs none. Our detector needs traffic a small shop lacks, which is why it becomes the second source.
- *Logic:* a notice opens or closes an outage for its method and issuer; our detector can open one without a notice and is labelled as such. If a "resolved" event is lost, the fetch closes it.
- *Effect:* as today, a severe outage pauses recovery and restarts it in steps. New: an attempt that matches an open outage is diagnosed `bank_or_app_down`; the option list gains "other method now" if another method is unaffected, and "after the outage ends".
- *Baseline:* carrying on regardless. Gate (EFF-03, outage part): fewer failed recovery payments than when recovery goes on.
- *Failure:* no notice and too little traffic means no outage is assumed; nothing is blocked by silence.
- *Blocker:* downtime webhooks are not confirmed in Test Mode. Interim: replay of the documented payloads, labelled REPLAY.

**I4. Value model and selection (statistical learning). AR-04, AR-03, EFF-03, EFF-04, RR-03, RR-08.**
- *Options:* the product of route (original order, link), hint (none, other method, correct details, try later), timing (now, next contact window, after a named event) and status-first (yes, no), as already defined by `Option` in `simulation/commercial/strategies.py`, plus "no contact". The policy removes what is not allowed before anything is scored.
- *Model:* for each group (diagnosis cause group and amount band, as `group_of` does today) and option, a Beta posterior of "purchase paid within seven days". Three levels of pooling: group, cause class, all. A small group borrows from the level above in proportion to its size.
- *Selection:* Thompson sampling. Draw once from each allowed option's posterior and from "no contact", compute expected net value (probability difference times amount after the fee, minus message cost, expected person minutes and expected complaint cost), choose the highest. The probability of each option winning is estimated from 2,000 draws and stored. Each allowed option keeps a floor of 5%.
- *Data and source:* `experiment_assignments`, `strategy_choices` and the ledger. Nothing else.
- *Enough data?* Not at the start, and for a small shop only at the upper pooling levels. See 4.3.
- *Trigger:* whenever the decision service returns an active intervention.
- *Effect:* the chosen option becomes the planned action and goes through the policy again before execution.
- *Baseline:* the fixed rule of today (one link, one message). Gate EFF-03.
- *Proof of method, not of money:* in simulation with a known truth, the learner must approach the best fixed option in at least three differently built worlds, including one where its starting belief is wrong and one where contact has no effect. That shows the learner works. It says nothing about real shops.
- *Cost:* none. Python's standard library suffices.
- *Failure:* no posterior or a corrupt one means the fixed rule decides.

**I5. Strategy adjudicator (language model). AR-03, EFF-07, T-21.**
- *Trigger:* only when (a) a customer statement or a shop note is attached to the purchase, or (b) the diagnosis is a hypothesis from I2 and the two best options are close, or (c) the amount is above a set band and the two best options are close. In all other cases no model is asked.
- *Randomised use:* of the eligible cases, half are decided by the table alone and half may be overruled by the model, chosen by a stored coin flip. This is what makes the model's contribution measurable.
- *Input:* the `Packet` that exists in the simulation (group, possible causes, gaps, documented advice, methods tried, attempts, minutes since the last event, amount band, local hour, allowed options) plus the checked customer claims.
- *Output:* one allowed option key, reason codes, the evidence it used.
- *Verification:* a key outside the list, or evidence that does not exist, discards the answer.
- *Effect:* replaces the table's choice for that case. Every overruling is stored.
- *Baseline:* the table on the other half. Kept only if the whole range of the difference is above zero, or reported as "not better" and switched off (the existing acceptance of AR-03).
- *Cost:* about 2,000 tokens per eligible case, with a daily cap.
- *Failure:* the table decides.

**I6. Incrementality estimator (statistics). AR-11, OP-04, EFF-08, F-31, F-33.**
- *Assignment:* a deterministic hash of the purchase and a shop secret decides the control group, so a crash or a repeat cannot assign twice. Default share 10%, set per shop.
- *Outcome:* paid and not refunded within seven days of assignment, by intention to treat: everyone assigned counts, whether or not a step was carried out.
- *Estimate:* difference in paid share and in revenue per purchase between contacted and control, within amount bands, weighted by the stored probabilities. Interval from the Beta posteriors for shares and from resampling for revenue.
- *Display rule:* below 100 purchases per arm the page shows counts and "not enough to estimate", never a percentage (invariant 24). It also shows the smallest effect the current volume could detect.
- *Enough data?* For a mechanism demonstration, yes. For a real effect, a shop needs roughly 880 purchases per arm to see a rise from 8% to 12%.
- *Proof of method:* in simulation, the 95% interval must contain the known truth in at least 93% of 200 repetitions, and a world without any effect must be called "no effect" at least 95% of the time.
- *Failure:* no control group means the page shows gross recovery labelled "not measured against a control group".

**I7. Reply reader and promise-to-pay (language model). AR-14, RR-06, RR-14, OP-05.**
- *Data and source:* the customer's own words from the resume page, or relayed by the shop through `POST /merchant/customer-messages`. Personal data is masked by `domain/customer_messages/redaction.py` before any call.
- *Model:* the single-call reader behind the existing interface, output form `ModelAnswer` (understood, languages, claims with kind, certainty and quote, unread parts).
- *Trigger:* each stored message, through `customer_message_worker`, within the existing daily limits per purchase, shop and provider.
- *Effect, within invariant 10:* stop goes to a person at once and is also found by code; "already paid" starts a payment check; a date pauses contact until that date and schedules a fresh look on the day. Releasing a pause that only language caused stays switched off until the independent messages exist (DEC-109).
- *Baseline:* the rule reader. Gate: independent messages written and labelled by other people; missed stops and missed "already paid" reported apart.
- *Calibration:* three calls must agree on the claim kind for a date to be accepted; otherwise the message waits for a person.
- *Cost:* about 1,500 tokens a call.
- *Failure:* timeout, a refused request or a malformed answer falls back to the rule reader; the provider circuit (`ai_provider_circuits`) opens after repeated failures; an explicit stop never waits for a model (invariant 27).
- *Missing integration:* the reader has no live mode today, only `off` and `recorded`. See 4.4.

**I8. Exception investigator (tool-calling model with the claim checker). F-11 to F-15, RR-01, EFF-02.**
- *Trigger:* a case enters the exception desk because sources disagree, a double payment is possible, or a dispute is open, and the feature is enabled. Also on request, as today.
- *Tools:* the read-only purchase tools in `services/purchase_investigation_tools.py`; the eight connections computed by code.
- *Output:* hypotheses, gaps, findings and advice in the existing tables; a short brief for the person.
- *Effect:* advice only. A person decides.
- *Baseline:* the brief built from the connections alone. Gate: the frozen second pilot, unchanged, once, with its own approval.
- *Cost:* at most 12,000 tokens an investigation and 20 a day, as set.
- *Failure:* the brief is the rule-built one.

**I9. Revenue leak brief (language model over aggregates). PROPOSED; relates to F-09, F-10, OP-07, RR-07.**
- *Data:* counts computed by code: failures by cause, method, bank, hour and step; outages; purchases that used several orders; purchases without a purchase number; recoveries by option.
- *Trigger:* on request by the shop, at most once a day.
- *Output:* at most five findings, each with its numbers and one suggested change.
- *Verification:* every number in the text must equal a computed aggregate; a finding with a wrong number is dropped.
- *Effect:* none on recovery. It informs the shop.
- *Baseline:* the same aggregates as a plain table. Gate: on a seeded shop, every planted fault is named and a clean shop gets no warning.
- *Failure:* the table is shown without text.

**I10. Claim checker (deterministic). Feature 4, F-17.** Built. It is the common gate behind I2, I5, I7, I8 and I9: a statement counts only if the evidence it names exists and says what the statement says. Known limit: a wrong sentence in the model's own words without an ID or an amount is not recognised; such words are stored apart and shown as unchecked.

### 4.3 Cold start

| Situation | Behaviour |
| --- | --- |
| A new shop, no outcomes | The fixed rule decides: original-order resume, hint from the diagnosis table, first contact when the truth is settled. The value model runs in shadow and only records |
| First outcomes arrive | Posteriors start from a weak, equal belief for every option, labelled `NOT_CALIBRATED`. No public number is used as a prior for customer behaviour, because none is reliable |
| A group has fewer than 30 outcomes | It uses the cause-class level; below that, the shop level |
| The shop level has fewer than 100 outcomes | Selection stays with the fixed rule; exploration is limited to the 5% floor |
| The control group is too small | The money page shows counts only |
| No customer messages yet | The reader is idle; nothing depends on it |

The switch from fixed rule to learned selection is a stored, visible state per shop, and it can be switched back.

### 4.4 Operating modes and failure behaviour of AI

Every AI component gets the same four modes, stored per shop and component. PROPOSED; it extends the existing `off` and `recorded`.

| Mode | Calls a model | Can affect a decision | Used for |
| --- | --- | --- | --- |
| off | no | no | default |
| recorded | no, replays saved answers | no | tests, as today |
| shadow | yes | no; the answer and the rule's answer are stored side by side | measuring before going live |
| live | yes | yes, inside its limits | after its gate is passed and the owner approves |

| Event | Behaviour |
| --- | --- |
| Invented fact or evidence | discarded by the claim checker; the fallback decides; counted |
| Answer not in the required form | one repair attempt at most, then fallback |
| Timeout | fallback after the set time (20 seconds for the reader today) |
| Rate limit | bounded retries with backoff; then fallback; the case is not left waiting |
| Provider outage | the circuit opens; the component behaves as `off` until it closes |
| Daily budget used up | fallback for the rest of the day; shown on the controls page |
| AI switched off entirely | the product runs on table, rules and the fixed strategy. This path is tested in CI on every commit |

Demotion: if in live mode the share of discarded answers over the last 50 calls exceeds a set limit, the component returns to shadow by itself and a person is told.

### 4.5 Models and cost

- The interface is provider-neutral and stays so. The configured provider today is Groq with an open model, at no charge.
- Two tiers are enough: a small, fast model with strict structured output for I2, I5 and I7, and a stronger tool-calling model for I8 and I9.
- Recommendation: build and pass every gate on the free configured provider first. If the owner approves paid use, run each gate once more on one stronger model and choose by the gate, not by reputation. Razorpay's Agent Studio is built on Anthropic's Claude Agent SDK, so a Claude model is the natural second candidate for a Razorpay audience.
- Budgets rather than prices: the token figures above, with the daily caps that already exist for messages (6 calls a purchase, 60 a shop, 120,000 tokens a shop). Prices must be read from the provider's page on the day of approval.

### 4.6 What will not be claimed

- That a learner or a model which does well in our simulation earns money in a real shop.
- That the reader's scores hold for real customers; its labels were made by an AI on invented messages.
- That Test Mode proves production safety. A real late success cannot be produced there.

---

## 5. Feature specifications

Each feature states: problem; status; input and source; logic; components; effect; failure; acceptance; what the user sees; skills shown.

### A. Event intake and delivery reliability. Features 7, 10; F-01 to F-04, P19.
- **Problem:** Razorpay delivers at least once, unordered, and sometimes late.
- **Status:** BUILT.
- **Input:** signed webhooks at `POST /webhooks/razorpay`.
- **Logic:** HMAC check, one row per `X-Razorpay-Event-Id`, outbox row in the same transaction, dispatch to a Redis stream, five attempts with backoff, then a dead-letter queue. Events older than seven days are stored and not projected.
- **Components:** `webhook_ingestion`, `outbox_worker`, `payment_consumer_worker`; tables `webhook_events`, `webhook_deliveries`, `outbox_messages`.
- **Missing:** a test that drives a signed HTTP webhook through Redis and all workers to the ledger (PROPOSED).
- **Acceptance:** that test passes in CI; a repeated or reordered event changes nothing.
- **Visible:** queue and worker health on the controls page.
- **Skills:** transactional outbox, idempotent consumers, at-least-once processing.

### B. Payment truth and the purchase record. Features 1, 2, 7; F-05, F-06, F-20, F-22.
- **Problem:** "failed" can become "paid" for three days; one purchase can span several orders.
- **Status:** BUILT.
- **Input:** payment and order events; bounded reads of `GET /orders/{id}/payments`; order notes carrying the shop's purchase number.
- **Logic:** state machine per attempt, evidence with source, time, freshness and hash, a versioned truth snapshot, conflict becomes `SOURCE_CONFLICT`. Attempts and orders join one purchase, which holds the single recovery slot enforced by the database.
- **Components:** `payment_projector`, `payment_truth_service`, `payment_truth_reconciliation`, `purchase_service`; tables `payment_attempts`, `payment_evidence`, `payment_truth_snapshots`, `purchases`.
- **Change:** purchase status gains cancelled and expired (feature C).
- **Failure:** provider silent means "unknown", never "not paid".
- **Acceptance:** the random event-sequence tests keep every invariant, as today.
- **Visible:** the purchase timeline with every attempt and truth version.
- **Skills:** event sourcing, state machines, financial correctness.

### C. Merchant integration. AR-10, AR-12, REG-01 to REG-12, T-17, T-18, T-27, EFF-09.
- **Problem:** the shop must be able to tell us about orders and endings, and must learn the result, or a recovered payment is never fulfilled.
- **Status:** order registration BUILT; everything else APPROVED.
- **Input, shop to us:** signed `POST /merchant/orders` (exists); PROPOSED signed `POST /merchant/purchases/{ref}/status` with cancelled, expired or changed amount.
- **Output, us to shop:** PROPOSED signed deliveries from `merchant_deliveries`: `recovery.intent` (the resume address and the facts for display) and `purchase.result` (recovered, stopped, needs attention, with the receipt hash). Repeated with backoff until acknowledged; the shop applies each event ID once.
- **Fulfilment:** on the original order, Razorpay's own `order.paid` reaches the shop's existing handler. Our result is the second, explicit signal and the only one for a link.
- **Sample shop:** a small reference shop that creates Test Mode orders with a purchase number, registers them, opens Checkout, shows an order page with "complete payment" from the intent, marks the order fulfilled on the result, and can cancel a purchase.
- **Failure:** the shop's endpoint is down: deliveries wait and retry, a person is told after the budget; recovery itself is not blocked.
- **Acceptance:** EFF-09 as written: eight of eight scenarios through the sample shop with a simulated Razorpay, then in Test Mode one recovery, one blocked case, one withdrawn link; set up by someone else from the README.
- **Visible:** an integration page with the health of each connection.
- **Skills:** API design, signed webhooks, idempotent delivery.

### D. Failure diagnosis. See I1, I2.
- **Missing integration:** persistence of the diagnosis and its use by the decision service. Without it the table changes nothing.
- **Acceptance:** EFF-01; the diagnosis appears in every decision record and on the purchase page.
- **Skills:** knowledge engineering, structured model output with verification.

### E. Outage intelligence. See I3.
- **Status:** our detector, the pause and the staged restart are BUILT; official notices APPROVED.
- **Components today:** `incident_detection_worker`, `outage_resumption`, tables `revenue_incidents`, `incident_events`, `recovery_resumptions`.
- **Acceptance:** AR-09 as written: signed, stored once, a decision changes within 60 seconds, the end is found when its event is lost.
- **Visible:** the outage page (the API `/recovery/dashboard/outages` exists and has no page).
- **Skills:** anomaly detection on small counts, sensor fusion.

### F. Policy, limits, stops and approvals. Features 8, 9; F-21 to F-26; AR-06, EFF-05.
- **Problem:** actions must be bounded, and a person must not be the bottleneck.
- **Status:** BUILT; "exceptions only" and the notification are APPROVED and PROPOSED.
- **Logic today:** hard stops, two messages a purchase, contact hours 9 to 21, approval at ₹10,000 and for every unclear failure, escalation above ₹50,000, approval bound to case version, truth version, action, amount, evidence digest, approver and expiry.
- **Proposed rule, for the owner:** a person is asked only for conflicting evidence, a possible double payment, a dispute, an open customer message, and amounts above the limit. An original-order resume below the limit needs no approval.
- **Notification:** when an approval is created, an e-mail goes to the operator with a signed, single-use link bound to the same evidence digest. Opening it shows the facts and the two buttons.
- **Failure:** an approval nobody answers expires as today and the case is looked at again.
- **Acceptance:** EFF-05 as written, with a person who refuses 5, 10 and 20% of requests.
- **Visible:** the exception desk.
- **Skills:** authorisation bound to state, workflow design.

### G. Recovery routes and durable execution. Features 10, 11; AR-01, AR-07, F-25, T-20, T-24, T-28, T-33.
- **Problem:** a separate link creates a second order, which is why the wait exists.
- **Status:** link route BUILT; original-order route APPROVED, feasibility seen in Test Mode on two orders.
- **Original-order route, step by step:**
  1. The executor writes a `resume_sessions` row and a durable intent, then creates no provider object at all.
  2. The intent is delivered to the shop (feature C) and, where a permission for e-mail exists, sent by the e-mail adapter.
  3. The customer opens `/r/{token}`. The server checks the token, then reads the order and its payments from Razorpay.
  4. Paid: the page says so and closes the session. An authorised payment in progress: the page says the bank is confirming and offers nothing. Purchase cancelled or expired: the page says so. Otherwise Checkout opens on the original order, with the hint from the diagnosis.
  5. Checkout's success callback is stored as a hint only. Truth comes from `payment.captured` or `order.paid`, or from a read.
  6. The ledger writes one `recovery_credits` row when a captured payment on that order was reported by the session, or was created while the session was open.
- **Link route:** unchanged, with its 24-hour wait and its withdrawal on late success. Used when the shop cannot use the original order.
- **Settle rule for the original-order route, for the owner:** the address may open when a fresh read shows no authorised or captured payment and no attempt still in progress, at once for a cancellation by the customer or wrong details, and not before 15 minutes after any other failure. The 24 hours stay for links.
- **Failure:** a lost answer on link creation is looked up before any retry, as today; a resume session needs no provider call, so it cannot be half-created.
- **Residual risk, stated:** a late first payment and the second payment can both leave the customer's account for a while; Razorpay returns one in 5 to 7 working days. Counted as "temporarily debited twice".
- **Acceptance:** AR-01: 20 of 20 Test Mode purchases, no second capture, one credit each.
- **Visible:** route and session state on the purchase page; the resume page itself.
- **Skills:** idempotent external actions, crash safety, payment-provider semantics.

### H. Strategy engine. See I4, I5. AR-03, AR-04.
- **Missing integration:** the option list in the product (it exists only in the simulation), `strategy_choices`, and the hand-over from the decision service to the planner.
- **Acceptance:** 100% of executed steps were on the allowed list; EFF-03 or an honest "not better".
- **Visible:** on each decision, the options, their scores, the choice, who chose, and the runner-up.
- **Skills:** Bayesian bandits, decision under constraints, explainable choice.

### I. Outcome learning and incrementality. See I4, I6. AR-11, RR-08, EFF-10.
- **Logic:** when a purchase reaches its seven-day mark or is paid, one idempotent job updates the posterior of its group and option and the estimator's counts.
- **Acceptance:** AR-11: the estimate with its interval contains the simulation's known truth. EFF-10: each of the ten kinds of change leads to a new stored decision.
- **Visible:** the money page; a learning panel that shows what the model believes and how sure it is.
- **Skills:** causal inference, experiment design, off-policy logging.

### J. Late-success guard and compensation. Feature 2; F-06, F-24.
- **Status:** BUILT.
- **Logic:** success on any attempt of the purchase stops an unsent action, cancels a sent link, and sends a double payment to a person. Before every message, a fresh read of the link and of every known order (invariant 31).
- **Components:** `recovery_compensation_worker`, `pre_contact_check`.
- **Open finding:** a payment on an order nobody reported can still be missed (2 of 1,171 in SIMULATION).
- **Acceptance:** unchanged.
- **Skills:** race handling, compensation.

### K. Ledger, receipts and the evidence chain. Features 12, 14; F-27, F-28, F-44, T-13.
- **Status:** backend BUILT; no page.
- **Change:** the receipt hash travels in `purchase.result`, so the shop holds a copy outside our database. That answers T-13 without a signature scheme.
- **Fix:** the fallback outcome poller checks one link every 120 seconds regardless of its settings; it should honour them.
- **Acceptance:** a changed record is noticed, as today; the public check page says valid, changed or incomplete.
- **Visible:** receipt page and a check page that needs no sign-in.
- **Skills:** tamper-evident logs, double-count prevention.

### L. Exception desk and investigator. See I8. Feature 5; F-11 to F-15, F-23.
- **Status:** investigator GATED; desk is today's review page.
- **Acceptance:** the second pilot's six criteria if it is ever run; otherwise the desk works with the rule-built brief.
- **Skills:** agentic tool use with verification.

### M. Customer interaction (supporting). AR-14, RR-10, RR-14, OP-02, OP-05.
- **Scope:** the resume page, three buttons (pay later with a date, other method, already paid), one free-text field, a stop link, and the status-first wording for unclear cases.
- **Status:** reader in shadow on saved answers; everything else APPROVED or PROPOSED.
- **Effect:** buttons are handled by code; text goes to I7.
- **What the customer reads:** the shop's name, the order reference and the amount, from a fixed template. Never the words "ReclaimRail recovery for payment pay_…".
- **Acceptance:** AR-14: right date on independent messages, no contact before it, order checked again on the day, opt-out always wins.
- **Skills:** multilingual language understanding with a safety floor.

### N. Guard for other agents. AR-13, OP-03.
- **Problem:** a cart agent, a support bot and a reminder tool can all chase the same customer.
- **Status:** APPROVED; the decision logic exists.
- **Interface:** `POST /guard/v1/collect-check` with purchase reference or order ID, intended action and agent name. Answer: allow, wait or deny; a reason code; the truth version; an evidence digest; valid for 120 seconds; when allowed, the safe route to use.
- **Logic:** the pre-contact check and the policy, run without side effects. Every question is stored.
- **MCP server:** four read-only tools: `may_i_collect`, `get_purchase_truth`, `explain_failure`, `get_recovery_receipt`. It adds one dependency, the Python MCP package.
- **Failure:** if truth cannot be read, the answer is "wait", never "allow".
- **Acceptance:** AR-13: a naive agent on the same purchases with and without the guard: fewer messages after payment, no paid purchase charged again.
- **Skills:** agent interoperability, API security, protocol work.

### O. Revenue leak brief. See I9. PROPOSED.

### P. Abandoned checkout, thin. AR-08, T-23.
- **Logic:** a registered order with no payment attempt after a set time opens its own kind of case and can use the same resume address. No early reminder by default; consent as for any contact.
- **Depends on:** G and C.
- **Acceptance:** AR-08 as written.

### Q. Commercial measurement and simulation. Feature 13; AR-05, F-30, F-31, F-37.
- **Status:** two simulated worlds BUILT.
- **Role from now on:** prove invariants, prove estimators and learners against a known truth, and map the assumptions under which a rule wins. Not: produce rupee forecasts.
- **Acceptance:** the method tests of I4 and I6; one worst-case world where contact has no effect.

### R. Frontend. Features 3, 15; RR-15, RR-16, F-39 to F-44. See 7.4.

### S. Deployment and operations. Features 16, 17; RR-17, F-45 to F-50. See 3.2 and M14.

### T. AI operating modes. See 4.4. PROPOSED.

---

## 6. End-to-end operation

### 6.1 The pipeline

| # | Step | What happens | Status |
| --- | --- | --- | --- |
| 1 | Connect | Shop sets keys, registers our webhook address, sends orders with a purchase number | keys by environment variable BUILT; integration page PROPOSED |
| 2 | Order known | `POST /merchant/orders`, read back from Razorpay | BUILT |
| 3 | Event | `payment.failed` arrives, stored once, queued | BUILT |
| 4 | Truth | attempt state, purchase joined, truth version written | BUILT |
| 5 | Case | a recovery case opens after the settle time | GATED: intake off by default |
| 6 | Assignment | control group or not, probability stored | APPROVED |
| 7 | Diagnosis | cause, status, gaps, documented step | table BUILT; not connected |
| 8 | Outage state | notice or our detector | detector BUILT; notices APPROVED |
| 9 | Allowed options | the policy removes what is forbidden | policy BUILT; option list APPROVED |
| 10 | Selection | fixed rule, or value model, or adjudicator | APPROVED |
| 11 | Safety re-check | policy on the newest versions; approval if it is an exception | BUILT |
| 12 | Action | resume session and intent, or link | link BUILT; resume APPROVED |
| 13 | Customer | opens the address; fresh read; pays or states a constraint | APPROVED |
| 14 | Confirmation | captured payment from webhook or read | BUILT |
| 15 | Fulfilment | `order.paid` to the shop; our signed result | Razorpay's own; ours APPROVED |
| 16 | Ledger | one sale, one credit | sale BUILT; credit for the original order APPROVED |
| 17 | Receipt | hashes of truth, decision, approval, action, outcome | BUILT |
| 18 | Learning | posterior and estimator updated | APPROVED |

### 6.2 Scenarios

Status marks: [B] built, [A] approved and missing, [P] proposed.

**S1. Unclear failure, recovered on the original order.**
1. Netbanking payment gets no bank answer; `payment.failed` arrives [B].
2. Truth: failed, may still succeed [B]. Diagnosis: `no_bank_answer`, uncertain [A].
3. Assignment: contacted, probability stored [A].
4. After 15 minutes a fresh read shows no payment in progress [A, needs the owner's rule].
5. Selection: original order, hint "other method", status first [A].
6. Resume session and intent; the shop shows "complete payment" [A].
7. The customer pays by card on the same order; `order.paid` reaches the shop [Razorpay].
8. Ledger: one sale, one credit; receipt issued; result sent to the shop [B, A].
9. Posterior of (`no_bank_answer`, original order with other method) gains one success [A].

**S2. Conflicting states: the first payment succeeds late.**
1. As S1 to step 7.
2. Razorpay reports the first payment as authorised, late [REPLAY only].
3. Truth gets a new version [B]. The order is already paid, so Razorpay does not capture and returns the money (documented; not testable in Test Mode).
4. Ledger still counts one sale [B, seen in the local replay test]. "Temporarily debited twice" is counted with its days [A].
5. If the route had been a link and unpaid, the link is cancelled [B]; if both were captured, the case goes to a person as a possible double payment [B].

**S3. Several orders for one purchase.**
1. The customer returns to the shop and starts a new order with the same purchase number [B].
2. The shop registers it; our read finds its payment [B].
3. The purchase becomes paid; the open resume session closes; an unsent step is stopped; an approval is cancelled [B for links and approvals, A for sessions].
4. No message goes out, because the pre-contact check reads every known order [B].
5. A shop that sends no purchase number does not get this protection; the integration page says so [P].

**S4. Bank outage.**
1. Razorpay sends `payment.downtime.started` for one bank's netbanking [A].
2. Three failures on that bank are diagnosed `bank_or_app_down` [A].
3. Options: other method now, or after the outage ends [A]. Selection picks by the posterior, or the fixed rule picks "other method" [A].
4. `payment.downtime.resolved` is lost; the five-minute fetch closes the outage [A].
5. Waiting cases restart in steps [B].

**S5. Model failure.**
1. A reply arrives; the provider times out [B].
2. The rule reader reads it; if it cannot, the message waits for a person [B].
3. A later answer cites evidence that does not exist; the claim checker discards it and counts it [B].
4. After repeated failures the circuit opens and the component behaves as off [B for the reader].
5. Recovery continues on table and rules throughout [B].

**S6. Worker crash.**
1. The action worker stops after saving the intent for a link and before Razorpay answers [B].
2. On restart it searches for the link by its reference before creating anything [B].
3. A result for the shop that was not acknowledged is sent again; the shop applies its ID once [A].
4. A webhook delivered twice changes nothing [B].

**S7. Customer constraint.**
1. On the resume page the customer writes that the salary comes on the 1st [A].
2. The text is masked and read; three calls agree on a date [A].
3. Contact pauses until that date; on the day the order is read again [A].
4. If the customer wrote "stop" as well, the stop wins at once, by code [B].

**S8. Merchant exceptions.**
1. The shop reports the purchase as sold out [A]. Open sessions close, nothing more is sent, and a payment that still arrives is flagged for refund by the shop.
2. A ₹62,000 purchase fails: it goes to the exception desk and is never automated [B].
3. The operator gets the notice, opens the signed link, reads the brief and approves; the approval is void if any fact changes before execution [P for the notice, B for the binding].

**S9. External agent.**
1. A cart agent calls `may_i_collect` for a purchase paid ten minutes ago [A].
2. The guard reads truth and answers deny, `purchase_already_paid`, with the truth version [A].
3. For an unpaid purchase with an open case it answers wait, or allow with our resume address, valid for 120 seconds [A].
4. Each question is stored and shown on the purchase page [A].

### 6.3 What happens when a component fails

| Failure | Behaviour | Status |
| --- | --- | --- |
| Webhook lost | bounded reconciliation reads find the state | B |
| Webhook repeated or out of order | one row per event ID; the state machine ignores stale transitions | B |
| Razorpay answers 429 | backoff, nine tries, then a person | B |
| Razorpay does not answer a create call | intent stays in flight; lookup before retry | B |
| Razorpay read fails before a message | the message is not sent; "unknown" is never "unpaid" | B |
| Redis down | events stay in the outbox and are dispatched later | B |
| Database down | the webhook is refused and Razorpay retries for 24 hours | B |
| A worker dies | heartbeat goes stale on the health page; work resumes from stored state | B |
| Shop endpoint down | deliveries retry; a person is told; recovery continues | A |
| E-mail cannot be sent | delivery unknown is never sent again (invariant 29); the intent still reaches the shop | B, A |
| Customer opens the address and leaves | the session stays open until it expires; nothing was created at Razorpay | A |
| Two tabs pay at once | Razorpay refuses a payment while one is authorised (seen once in Test Mode); any second capture goes to a person | A |
| Any AI failure | section 4.4 | partly B |
| Value model missing | fixed rule | A |
| Control group missing | gross numbers with a plain label | A |

---

## 7. Interfaces

### 7.1 For the shop's systems

| Call | Direction | Status |
| --- | --- | --- |
| `POST /merchant/orders` | shop to us | BUILT |
| `POST /merchant/customer-messages` | shop to us | BUILT |
| `POST /merchant/recovery-receipts/query` | shop to us | BUILT |
| `POST /merchant/purchases/{ref}/status` | shop to us | PROPOSED (AR-10) |
| `recovery.intent`, `purchase.result` | us to shop, signed, repeated | PROPOSED (AR-10) |

### 7.2 For other agents

`POST /guard/v1/collect-check` and the MCP server of feature N. APPROVED as AR-13.

### 7.3 For the customer

`/r/{token}`: status, Checkout on the original order, three buttons, free text, stop. `/receipt/{id}`: the public check of a receipt.

### 7.4 For the merchant: pages

The eight existing routes are kept and given one clear job each. No page is deleted.

| Existing route | Becomes | Shows | Data exists? |
| --- | --- | --- | --- |
| `/` | Overview | money recovered, extra money against the control group, at risk now, what needs a person | partly |
| `/cases`, `/cases/[id]` | Purchases | one timeline: attempts, truth, diagnosis, options and choice, action, outcome, receipt, agent questions | mostly |
| `/reviews` | Exception desk | only real exceptions, each with its brief and facts | yes |
| `/outcomes` | Money | ledger counted once, control group, interval, smallest detectable effect, cost of messages and people | ledger yes; rest new |
| `/intelligence` | Insights | outages with their source, the leak brief, what the value model believes | outages yes |
| `/safety-controls` | Controls and integration | limits, emergency stop, AI modes and budgets, connection health | partly |
| `/payment-lab` | Demo | the guided Test Mode run | yes |
| `/evaluations` | Evidence | every result by kind, read from the saved files, replacing the static list | files yes |

Rules for all pages: plain words, the shop's order reference instead of a hex case number, every number labelled by its kind of evidence, no state that exists in the data but cannot be read on screen.

### 7.5 Demonstration

**Title: one purchase, collected once.** Six parts. The video uses parts 1, 2, 3, 5 and 6; part 4 is in the interactive demo.

| # | What is shown | Kind of evidence | What it proves |
| --- | --- | --- | --- |
| 1 | In the sample shop a netbanking payment fails. Live: event, truth, diagnosis, the options with their scores, the choice. The customer opens the address and pays by card on the same order. The shop marks it fulfilled. The receipt checks as valid on the public page | TEST MODE | the whole pipeline with real provider answers |
| 2 | The first payment's late authorisation is replayed. Truth gets a new version; the ledger still shows one sale. Beside it, the same purchase handled by a naive link agent: two captures | REPLAY and SIMULATION, labelled | the collect-once property; why purchase truth matters |
| 3 | On the resume page a customer writes a Hinglish sentence about salary day. The model's raw answer, the claim check and the moved date are shown. Then the AI is switched off and the next message is handled by rules | REAL MODEL, live | bounded AI that changes behaviour, and its fallback |
| 4 | A downtime notice is replayed; the next decision changes to another method; the action worker is stopped mid-action and restarted without a second action | REPLAY, live process | outage intelligence and crash safety |
| 5 | An outside agent asks `may_i_collect` for the paid purchase and is refused with a reason; for an unpaid one it gets the safe route | live | interoperability |
| 6 | The money page after a Test Mode batch of 20 purchases, and the evidence page with the estimator's coverage in simulation and the reader's scores | TEST MODE; SIMULATION; REAL MODEL | measurement, with each kind kept apart |

What needs real merchant data and is therefore not shown: the size of any gain, real response rates, a real late success.

---

## 8. Differentiation

### Common, and expected

A policy gate between a model and money. An audit trail. Stop rules, quiet hours, consent. A payment link with a message. A recovered-revenue number. Among the best Track 03 entries also: a control arm and a hash-chained log.

### Rare, and ours if we finish it

| Capability | Why it is rare | Evidence we will have |
| --- | --- | --- |
| One truth for a purchase across attempts, orders and links | no product or rival entry I found describes it | TEST, REPLAY, TEST MODE |
| Protection against a late first payment | Razorpay documents the event; no recovery tool markets a defence | TEST, REPLAY |
| Reconcile before retry on a lost provider answer | one rival has a drill | TEST |
| AI whose every statement is checked, with shadow and live modes and automatic demotion | rivals gate actions, not statements | TEST, REAL MODEL |
| Assignment probabilities stored for every decision | makes learning and measurement the same data | TEST, SIMULATION |
| A guard that other agents call | not found | live demo |
| Receipts a shop can check with a hash it holds itself | not found in any commercial product | TEST |

### What each audience should remember

| Audience | The thing to remember | Where it shows |
| --- | --- | --- |
| Razorpay engineers | it uses their own guidance (one order per purchase, reconcile after 15 minutes, downtime notices) and handles the late authorisation their documents describe | parts 1, 2, 4 |
| Hackathon judges | measured money across a batch with a control group, stop rules, escalation and audit trail, all running | parts 1, 6 |
| AI and ML recruiters | the right tool per decision, a randomised test of the model's own contribution, verified outputs, published negative results | section 4, evidence page |
| Backend recruiters | outbox, idempotent consumers, crash-safe external actions, 2,400 tests, random event sequences | parts 2, 4 |
| Fintech product teams | counts a sale once, never chases a paid customer, tells the shop the result | parts 1, 5 |

### Additions recommended

Only three, all small, all listed for approval: the revenue leak brief (M), the AI operating modes (S to M), the approval notification (S). Not recommended: voice, WhatsApp integration, a second provider, receivables, a trained prediction model.

---

## 9. Proof plan

| Level | What it can show | What it cannot | Planned evidence |
| --- | --- | --- | --- |
| TEST | invariants under crashes, repeats and random sequences; the AI-off path | provider behaviour | the existing suite plus the multi-process test |
| TEST MODE | Razorpay's real answers for orders, payments, links, capture | late success; real customers; lift | M1 results; a batch of 20 purchases through the sample shop, masked and kept |
| REPLAY | late authorisation, downtime notices, events in the wrong order | that Razorpay behaves so live | documented payloads against the real services |
| REAL MODEL | that a model reads text better than rules and that false statements are refused | performance on real customers | the two pilots; the independent messages when people exist |
| SIMULATION | that estimators cover the truth, that the learner finds the best option, where each rule breaks even | any amount of real money | method tests of I4 and I6; break-even maps |

Rules that stay: results are declared before a run, losses are published, gates are not lowered, kinds are never mixed.

---

## 10. Feature-to-implementation matrix

### The 17 original features

| No. | Feature | Section | Status | Completes with | Milestone |
| --- | --- | --- | --- | --- | --- |
| 1 | One purchase, one recovery | B, G | BUILT | credit across routes | M3 |
| 2 | Late-success guard | J | BUILT | resume sessions closed on success | M3 |
| 3 | Two-futures demo | 7.5 part 2 | backend BUILT | page, shown as left alone against recovered | M13 |
| 4 | AI claim checker | I10 | BUILT | used by I2, I5, I9 | M4, M5 |
| 5 | AI investigator | I8, L | GATED | exception brief; second pilot optional | M7 |
| 6 | Outage detection | I3, E | BUILT | official notices, page | M11, M13 |
| 7 | Payment truth across the purchase | B | BUILT | none | kept |
| 8 | Rules and stopping limits | F | BUILT | exceptions-only rule | M7 |
| 9 | Approvals that expire when facts change | F | BUILT | notification | M7 |
| 10 | Crash-safe actions | G, A | BUILT | multi-process test | M3 |
| 11 | Payment links and messages | G, M | link BUILT | original order, intent delivery, shop's name in the text | M3 |
| 12 | Money ledger | K | BUILT | credit for the original order | M3 |
| 13 | Fair measurement | Q, I6 | simulation BUILT | control group in the product | M9 |
| 14 | Recovery receipt | K | backend BUILT | page, hash to the shop | M3, M13 |
| 15 | Simpler product | 7.4 | not started | eight pages with one job each | M13 |
| 16 | One-click online demo | S | not started | containers, hosting | M14 |
| 17 | Real Razorpay Test Mode run | 9 | one old run | batch of 20 with today's version | M14 |

### The accepted direction

| ID | Requirement | Section | Components to build | Reuses | Depends on | Effort | Acceptance |
| --- | --- | --- | --- | --- | --- | --- | --- |
| AR-01 | Original order | G | `resume_sessions`, resume page, executor route, `recovery_credits` | order adapter, pre-contact check, ledger | M1, settle rule | L | 20 of 20, no second capture, one credit |
| AR-02 | Diagnosis | I1, I2 | `failure_diagnoses`, hand-over to decisions, sequence call | `diagnosis.py`, `error_catalog.py`, claim checker | error fields from M1 | M | EFF-01; 90% by table |
| AR-03 | Strategist | I5 | adjudicator, coin flip, `strategy_choices` | `Packet`, `StrategistSlot` design | AR-02, AR-04 | M | 100% inside the list; EFF-03 or "not better" |
| AR-04 | Expected value | I4 | `option_posteriors`, Thompson selection | `ValueTable`, `Option` | AR-11 | M | EFF-04; method test in three worlds |
| AR-05 | Reactive simulation | Q | method tests, worst-case world | `simulation/commercial` | none | S | tests pass; no large run needed |
| AR-06 | Fewer reviews | F | exception rule, notice, signed link | approval binding | AR-01, rule approved | M | EFF-05 |
| AR-07 | Less waiting | G | settle rule for the original-order route | check schedule | AR-01, owner | S | EFF-06 as written |
| AR-08 | Abandoned checkout | P | new case kind | order registration, resume | AR-01, consent rule | S to M | AR-08 as written |
| AR-09 | Downtime events | I3 | webhook handler, fetch, `provider_downtimes`, fusion | incident context, staged restart | none | M | decision changes in 60 seconds |
| AR-10 | Results to the shop, cancellation | C | `merchant_deliveries`, status endpoint | outbox pattern, HMAC keys | none | M | signed, repeated, applied once |
| AR-11 | Extra money | I6 | `experiment_assignments`, estimator, page | ledger | none | M | interval contains the known truth |
| AR-12 | Shop end to end | C | sample shop, integration page | everything | AR-01, AR-10 | L | EFF-09 |
| AR-13 | May I collect | N | guard endpoint, MCP server, `guard_queries` | pre-contact check, policy | AR-01 | M | AR-13 as written |
| AR-14 | Promise-to-pay | I7, M | live and shadow modes, resume-page intake, date handling | reader, redaction, limits, circuit | owner budget, labelled messages | M | AR-14 as written |
| OP-02 | Status before request | M | wording and rule | message executor | owner's rule (RR-10) | S | complaints and payments against silence |
| OP-06 | Authorised money about to be returned | optional | warning before the capture window ends | truth | none | S | warning in time |
| OP-07 | Integration check | I9, C | checks on the integration page | registration data | AR-12 | S | every seeded fault found |

### Proposed additions, without IDs until the owner assigns them

| Proposal | Section | Effort | Acceptance |
| --- | --- | --- | --- |
| Multi-process test from signed webhook to ledger | A | S | passes in CI |
| Approval notification with a signed link | F | S | sent once, bound to the evidence digest, void when facts change |
| AI operating modes with automatic demotion | 4.4 | S to M | each component can be moved between modes; the AI-off path passes CI |
| Revenue leak brief | I9 | M | seeded faults found; clean shop gets none |
| Containers, Linux start, single worker process | 3.2 | M | a stranger starts the product with one command |
| Shop's name and order reference in customer text | M | S | no customer text names an internal ID |
| Outcome poller honours its settings | K | S | test |

---

## 11. Milestone checklist

The milestones are those of "Execution plan M0 to M14". Nothing is renumbered. "Amendment" marks what this document adds or moves, each subject to approval.

| M | Scope | Amendment | Needs first | Effort | Done when |
| --- | --- | --- | --- | --- | --- |
| M0 | Ask whether submissions are open; correct README and the evaluation page | none | owner | S | a written answer is on file; T-29 closed |
| M1 | Same-order proof | finish the delayed look; one more link call | owner's computer | S | `SAME-ORDER-PROOF.md` has all rows filled |
| M2 | Reactive simulation | merge as it is; add the method tests later with M5 and M9 | review | S | merged |
| M3 | Original order, link as fallback, one credit | add: result to the shop, intake on in Test Mode, multi-process test, first hosted run | M1, settle rule | L | acceptance of section 12 of the 27 December review; scenario S1 in Test Mode |
| M4 | Diagnosis connected | can run beside M3; table first, sequence call in shadow | none | M | every decision carries a diagnosis; 90% on documented reasons |
| M11 | Downtime events | move up, next to M4 | none | M | scenario S4 in replay; decision changes in 60 seconds |
| M7 | A person for exceptions | add the notification | M3, rule approved | M | EFF-05 in simulation; scenario S8 |
| M9 | Control group and extra money | build together with M5 | M3 | M | interval covers the truth in 93% of 200 repetitions |
| M5 | Value model, then adjudicator | table and Thompson selection first; model only on eligible cases, randomised | M4, M9 | M to L | learner test in three worlds; 100% of steps inside the list |
| M6 | Reader live, promise-to-pay | not droppable; intake through the resume page | M3, budget | M | scenario S7; shadow then live by its gate |
| M12 | May I collect | move up, after M3 | M3 | M | scenario S9; naive-agent comparison |
| M10 | Cancellation, sample shop | the result half moved to M3 | M3 | M to L | EFF-09, first with a simulated Razorpay |
| M8 | Abandoned checkout | thin form | M3, consent rule | S to M | AR-08 |
| M13 | Pages | start pages for built backend now, beside the backend work | DEC-133 exception | L | section 7.4; browser tests; screenshots inspected |
| M14 | Test Mode batch, hosting, video, submission | hosting moved to M3; here the final run | all above | M to L | batch of 20 kept; a stranger runs it; video recorded |

### Realistic sequence

Four passes, each ending in something that runs. They are an ordering of the milestones above, not new milestones.

1. **It works for one shop.** M0, M1, M2, then M3 with its amendments and the first hosted run.
2. **Intelligence in the path.** M4 and M11 together, M7, then M9 with M5.
3. **AI live and open to others.** M6, M12, the exception brief.
4. **Experience and proof.** M10, M8, M13 (already running beside the others), M14.

The 8 January target does not fit all of this. At a careful pace it is three to five weeks.

**If time is short, the cut line is:** passes 1 and 2 without the adjudicator, plus M6, plus four of the eight pages, plus M14. What moves behind the line, in this order: M8, the leak brief, the adjudicator of M5, M12. Never: evidence, safety tests, honest labels.

---

## 12. Decisions for the owner

| # | Decision | Affects | My recommendation |
| --- | --- | --- | --- |
| 1 | Are submissions open? | everything | ask first |
| 2 | Settle rule for the original-order route: at once for a customer's cancellation or wrong details, 15 minutes otherwise; 24 hours stay for links | AR-07, invariant 30 | approve for Test Mode; confirm with Razorpay |
| 3 | No approval for an original-order resume below the limit; a person only for the listed exceptions | AR-06 | approve |
| 4 | Switch general intake on in Test Mode, with M1 as the evidence reference | task 1.4, DEC-054 | approve |
| 5 | Move "result to the shop" into M3; add the purchase status call | AR-10 | approve |
| 6 | Intent delivered to the shop as the first channel; e-mail as the second | feature 11, F-16 | approve |
| 7 | Control group: 10% by default, seven-day outcome, counted by intention to treat | AR-11 | approve |
| 8 | Value model with Thompson sampling and a 5% floor; fixed rule until 100 outcomes | AR-04 | approve |
| 9 | Adjudicator only on eligible cases and randomised half and half | AR-03 | approve; accept "not better" as a possible result |
| 10 | AI operating modes; reader to shadow, then live by its gate; a date only pauses | AR-14, invariant 10 | approve |
| 11 | Budget and provider for model calls; whether one paid model may be tried | all AI | free provider first |
| 12 | M12 and M6 are no longer first to be dropped | roadmap | approve |
| 13 | Pages for built backend may start now | DEC-133 | approve as an exception |
| 14 | New rows for the seven proposals of section 10 | matrix | approve those you want |
| 15 | Containers, Linux start and a single worker process | setup | approve |
| 16 | Receipt hash sent to the shop with each result | pending decision 19 | approve |
| 17 | Stage 2.6: run once as locked, or leave | Stage 2 | leave; it measures an older product |
| 18 | The eight questions for Razorpay | pending decision 23 | send |
| 19 | Mark the Gemini and Mistral paths OBSOLETE in the documents | hygiene | approve |

---

## 13. Open blockers

| Blocker | What would settle it | Safe behaviour until then |
| --- | --- | --- |
| A real late success cannot be produced in Test Mode | live traffic, or Razorpay's written answer | REPLAY, labelled; "temporarily debited twice" counted; no production claim |
| Whether a late payment on a paid order is always returned (Razorpay's pages differ: "refused" or "auto-refunded") | Razorpay's answer | any second capture goes to a person |
| Whether a failed order can be reopened after a day | M1's second look | sessions expire after 24 hours |
| Whether a customer's cancellation rules out a debit | Razorpay's answer | the settle rule applies only to the original-order route, where a second capture is refused |
| Downtime webhooks in Test Mode | one try from the Dashboard | REPLAY |
| Test Mode request limits (429 after five creations) | spacing; Razorpay's limits | batch of 20, spaced, budgeted |
| No real merchant data | a pilot shop | no claim about real gain |
| Independent labelled messages | people fluent in Hindi and Hinglish | the reader stays in shadow for language-only pauses |
| Partner sign-in for several shops | Razorpay partner access | one shop, stated as a limit |
| Consent for abandonment reminders | legal reading | no reminder without recorded permission |

---

## 14. Definition of done

### Completed

- A failed purchase in the sample shop is finished on its original order through the hosted product, counted once, fulfilled by the shop and given a receipt, with no manual step by us.
- Every decision record shows diagnosis, allowed options, scores, choice, chooser and runner-up.
- The control group exists, the money page shows extra money with its interval or says that the data does not suffice.
- The reader is live inside its limits, the guard answers other agents, official downtime changes a decision.
- A person is asked only for the listed exceptions and is notified.
- With all AI switched off, every test still passes and recovery still works.
- All 31 invariants hold; no existing requirement was dropped.

### Submission-ready

- A public repository whose README lets a stranger start the product with one command on Linux.
- A hosted demo with a stable address.
- A five-minute video of the demonstration in 7.5.
- A Test Mode batch of 20 purchases with masked evidence in the repository.
- The architecture on one page.
- Every number on every page labelled by its kind of evidence; the README table of verified results up to date.
- Known limits listed: one shop, no real late success, no real customers.

### Portfolio-ready

- One page per skill area that links claim, code and evidence: reliability, financial correctness, statistics, AI with evaluation, agent interface, product.
- The negative results kept and explained: the lost benchmark, the failed pilot, the value table that did not beat fixed rules.
- A short written account of the three hardest problems and how each was solved.
- Screenshots inspected by a person, as the workflow requires.

---

## Sources and limits

This specification rests on the repository at `4fb3f25`, the review of 25 December and the review of 27 December, including its web research. No new web research was done for it. Statements about Razorpay's behaviour are from its public documentation as read on 25 and 27 December, partly through a summarising tool; exact wording should be checked before it is quoted. File and table names for new components are suggestions. Effort figures are judgement. Nothing here was run.
