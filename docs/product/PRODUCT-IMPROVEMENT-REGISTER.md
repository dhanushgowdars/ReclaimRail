# ReclaimRail | Product improvement and acceptance register

**Razorpay AI Buildathon — Track 03: AI Revenue Recovery**  
Owner: Dhanush R S | Revision 1.0 | 25 December 2026  
Suggested repository location: `docs/product/PRODUCT-IMPROVEMENT-REGISTER.md`

**Status:** Owner-requested preservation of the discussion; proposed implementation changes require reconciliation and approval. This is an additive register, not a replacement for MASTER-ROADMAP.md, DECISIONS.md or the frozen evaluation protocol. The latest owner-reported merged checkpoint is PR #26, `52d67b8` (implementation `cf05a6b6485de2abf9e55371fae54469bc57aa85`). The receipt/two-futures milestone is in progress according to the conversation; no completion is assumed. Repository documentation and the official track brief were checked on 25 December; not every historical run or implementation was independently reproduced.

## 1. Product mission and non-negotiable outcomes

Build an evidence-driven AI revenue recovery agent for merchants: detect endangered revenue, diagnose payment problems, investigate financial uncertainty, choose the right intervention, execute bounded actions, monitor the result, and demonstrate incremental revenue and operational value. Do not reduce the project to a message reader, generic chatbot, payment-link generator, dashboard or rule engine with decorative AI.

The official Track 03 brief requires an agent that identifies at-risk revenue, chooses interventions and executes controlled recovery. Its evaluation emphasizes batch-level recovered money, compliant escalation, stopping conditions and an audit trail [1]. Payment degradation, root cause and recovery, and checkout abandonment are our chosen scope; subscriptions, receivables and mandate retry are example directions, not mandatory features to add. Existing Razorpay recovery and retry capabilities do not invalidate the challenge. Do not claim industry-first features or that Razorpay lacks capabilities without evidence. Judge the product against the problem statement and realistic alternatives, not novelty alone.

**Acceptance principle:** Implemented ≠ tested ≠ effective ≠ accepted. A passing test suite proves specified behavior, not merchant adoption or commercial superiority. Do not claim selection, interviews or production readiness. The target is more eligible revenue recovered, fewer unnecessary reviews and delays, meaningful financial AI contribution, no unacceptable safety regressions, understandable recovery decisions and reproducible evidence. Establish numerical acceptance thresholds before testing; do not invent results or revise them after seeing outputs.

**Preserve:** Stage 0–6, historical Phases 1–23, all 17 original core features, DEC-125 priorities, DEC-133 backend-first approach, all later approved decisions and current contracts. Keep the existing architecture unless a concrete evidence-backed defect warrants a targeted change. No silent removal, replacement or scope expansion. Record rejected/deferred ideas with reasons and a revisit condition.

## 2. Starting point and proof already accumulated

**Current implementation baseline (reported at PR #26).** Backend CI: 2,294 passed, zero failed/skipped; 39 study/replay tests; browser and frontend checks passed on both push and PR. GitHub: PR #26, merge `52d67b8`; exact implementation above; frozen Stage 2 branch remains `8dc10c3`. CI verifies code behavior, not production outcomes. Existing frontend is functional but the final product experience is pending.

**Preserved capabilities:** signed webhook ingestion, payment state and reconciliation, purchase-level grouping and merchant order registration, one active recovery per purchase, late-success guard, crash-safe execution, provider retry bounds, consent/opt-out and stopping limits, evidence-versioned approvals, outcome ledger, audit chain, rule-based claim checker, multilingual single-call customer reader, whole-purchase tool investigator, eight deterministic financial evidence connections, ten structured interventions, outage detection and staggered resumption, merchant communication hours, simulation and measurement tools. Some are only simulation/offline verified. The original Test Mode payment demonstration belongs to an earlier version; repeat on the current architecture.

**Original feature preservation checklist (not new scope).** 1 one purchase/one recovery; 2 late-success guard; 3 two-futures interactive demo; 4 AI claim checker; 5 advanced investigator; 6 outage detection; 7 payment truth; 8 stopping rules; 9 evidence-bound approvals; 10 crash-safe actions; 11 payment links/messages; 12 purchase recovery ledger; 13 fair measurement; 14 recovery receipts; 15 simplified merchant interface; 16 hosted interactive demo; 17 actual Razorpay Test Mode proof. Map each to existing requirement IDs and evidence in ACCEPTANCE-MATRIX.md.

### Evidence that must not be lost or overstated

| Evidence | Reported result and limitation |
| --- | --- |
| Purchase grouping study | 1,200 synthetic purchases: post-payment messages 126 → 2; stress 374 → 3; link-caused double payments 3 → 1, stress 11 → 1. No production guarantee; residual risks remain. |
| Earlier commercial comparison | AI off, development simulation: net gain over no recovery: ReclaimRail INR 240,199; simple rules INR 364,559; basic agent INR 612,032. Reviews: 499 / 31 / 56; post-payment messages: 2 / 136 / 501; link-caused duplicate payments: 1 / 5 / 31 (same order of approaches). Lower safety harm came with lower recovery and more review. Reconcile exact study references before publishing. |
| Later commercial option study | Separate 100-run study: current product INR 244,943 simulated net gain over no recovery, 81 extra customers (reported). Option B reduced reviewer answers 431 → 41 and estimated 780 minutes, added INR 9,329 when available and INR 19,345 when busy, but night messages 98 → 285 and no simulated refusals. No policy adoption. Do not mix studies or equate answers with review tasks. |
| Customer AI | Groq GPT-OSS 120B: rules F1 0.31, single call 0.83; 31/40 exact; English 12/14, Hinglish 11/14, Hindi 8/12. 7/7 multi-intent, 6/6 opt-outs; safety wrapper missed no pauses in this run, but 15 unnecessary pauses remained. AI-authored and labelled development data, not independent validation. 51 requests / 91,019 tokens including eight tool-reader cases; tool reader 3/8 exact, not selected. |
| Payment investigator | Six-case pilot: 1/6 accepted, 0/6 meaningful extra value beyond rules; deterministic baseline found all 12 expected findings. No wrong financial conclusion passed verifier. 21 requests / 57,949 tokens. Corrected form built offline, not yet tested by real model. Prior pilot failed; no full run authorized. |
| Approval delay | 360/434 simulated approvals late; 337 of those customers had left before the 24-hour period ended. Earlier study found shorter blanket wait increased risk. Do not remove safeguard by default. |
| Evidence limitations | Phase 17B raw outputs missing from GitHub; check owner’s local `.runtime` without rerunning to manufacture history. Privacy with a real model, actual revenue uplift from AI, real workload reduction, production outage calibration, merchant connectivity and current-version Test Mode are unproven. |

## 3. Defect and improvement register: payment intelligence

Use the IDs below as discussion cross-references (not replacements for official F/P/DEC IDs). P0 = core acceptance priority; P1 = important product improvement; P2 = feasibility or post-hackathon scope. All new changes are proposed until recorded and approved. A documented weakness is OPEN until a correction and its verification are recorded.

| ID / status | Problem and required corrective action | Acceptance evidence |
| --- | --- | --- |
| RR-01 · P0 · OPEN | Financial AI underperforms: earlier pilot failed, model often repeated rules, missed hidden records or made unsupported claims. Finish corrected structured findings, backend-derived subjects, compact context, initial deterministic lookups and bounded tool search; compare against the now stronger rules. | Fresh cases, frozen expectations, tool traces, accepted findings, citation semantics, abstention, incremental correct discoveries and costs. Do not promote a failing model. |
| RR-02 · P0 · OPEN | AI must diagnose payment failures without requiring customer messages. Investigate conflicting attempts, late authorization/capture, refund/retained money, stale approvals, missing orders, ambiguous failure causes, outages and provider unavailability. Distinguish known cause, hypothesis, missing evidence and unavailable truth. | Cases with no message; correct evidence-linked diagnosis, targeted lookup or abstention; no invented cause or payment fact. |
| RR-03 · P0 · PROPOSED | Recovery strategy currently mostly deterministic. Reassess deferred F-19 expected-recovery-value ranking. Explore bounded reasoning, statistical scoring or simple heuristics for selecting among eligible interventions, prioritizing cases, timing, choosing retry/wait/stop/escalate and avoiding wasted attempts. No AI authority over payment truth or safeguards. | Matched comparisons with current deterministic strategy; measurable net recovery and workload benefit, calibration/uncertainty if predictive, cost and latency, documented negative cases. Adopt only proven safe improvements. |
| RR-04 · P0 · OPEN | Excessive manual work: conservative policy escalates ordinary cases. Separate verified eligible automation, evidence-pending wait/stop, and genuinely exceptional human review. Distinguish human tasks, answers, minutes, escalations and review outcomes. Use better evidence and validated AI, not blanket approval removal. | Lower unnecessary reviews and time vs current baseline at predefined safety gates; also report review errors, refusal behavior, missed risks, revenue and customer harm. |
| RR-05 · P0 · OPEN | 24-hour unclear-payment delay loses opportunities. Explore authoritative earlier resolution only where provider evidence actually proves eligible unpaid status. Keep mandatory unclear-failure safeguard and approval expiry until owner approves any evidence-specific rule change. | Provider evidence mapping and targeted replays, late authorization/capture and race cases; no safety regression; predeclared adoption rule. |
| RR-06 · P0 · OPEN | Customer AI adds caution but does not yet reduce unnecessary language holds. Preserve immediate opt-out and real financial claims; distinguish language-only ambiguity from authoritative payment uncertainty. Explore safe resolution or clarifying questions, not automatic release on AI confidence or elapsed time. | Independent multilingual test, false pauses and missed pauses, financial claim checks, review minutes, revenue and no unsafe release. |
| RR-07 · P1 · OPEN | Outage detection is useful only if it improves recovery decisions, not just a chart. Validate isolation, overlapping incidents, freshness, minimum evidence, resume timing and staggered recovery; do not claim a confirmed provider root cause from correlation. | Affected vs unaffected cohorts, false incidents, messages, recovery timing, outcomes and current baseline comparison; real calibration remains a future requirement. |
| RR-08 · P0 · OPEN | Outcome feedback and strategy selection need a closed loop. Reconcile after each permitted action; update case and re-evaluate on new evidence, opt-out, expiry, provider error or payment success. Stop correctly; avoid retry storms. | End-to-end transitions with receipts, bounded retries, stale-state rejection and no duplicate execution; meaningful AI contribution measured, not fabricated online learning. |

## 4. Correct AI architecture and evaluation plan

**Target workflow:** event/purchase detection → authoritative financial evidence → failure diagnosis → targeted read-only investigation (when valuable) → verified findings → rank policy-eligible actions → independent safety checks and approval where required → bounded execution → reconcile, monitor, reconsider and stop → outcome ledger and receipt → offline evaluation and improvement. A normal successful payment or immediate successful retry should take the no-action path without an unnecessary LLM call.

**Use the right component for the job.** Payment truth, money amounts, ownership, consent, safety limits, state transitions and provider action execution are deterministic. Use LLMs for difficult interpretation, investigation planning, explaining competing evidence and suggesting eligible interventions. Use statistics or measured heuristics for outage detection, prioritization and expected value when appropriate. An agent should be able to gather missing evidence, recognize when none is available, decline unsupported conclusions, suggest a next step, and reassess from actual outcomes. Do not introduce an LLM simply to paraphrase known records. Do not call static rules AI; label each contribution accurately.

**Investigator pilot (separate authorization):** prepare six genuinely new synthetic cases and freeze prompts, schema, expected findings, scoring and digest before outputs. Reconcile with existing corrected-evaluation cases and requirements; if the repository already has a different approved count, do not silently change it. Compare deterministic summary, single call and tool-based investigator under matched evidence and cost limits; include cases where rules are sufficient and abstention is correct. Preserve original Phase 17B and failed pilot criteria; any stronger baseline criteria must be declared first. Proposed cap: 36 requests, 144,000 total tokens, 12,000 per investigation, USD 0, Groq GPT-OSS 120B candidate; exact provider limits and current availability must be verified before approval. No external calls while preparing. If the new pilot fails, preserve outputs and decide whether a specific correction is justified; do not run the blocked full study or repeat model selection indefinitely.

**Independent customer-message evaluation:** planned 300–400 messages (or agreed frozen design), unseen by developers and model prompt tuning, independent writers/labelers, two labels and adjudication, English/Hindi/Hinglish, ambiguous claims, opt-outs, multi-intent, benign messages, privacy/redaction and false pauses. Measure accuracy/F1 by intent/language, claims, abstention, missed pauses, false pauses, latency and cost. Retain the single-call candidate, do not re-adopt rejected customer tool reader without evidence. Actual customer data and live inference require separate approval and privacy review.

**Operational AI evaluation:** saved-output shadow test is integration evidence, not real AI effectiveness. Compare rules-only, corrected investigator and verified AI-assisted strategy where eligible under identical policies, cases, timing, consent, reviewer assumptions and cost accounting. Track what AI added, what was rejected, whether action changed, safety decisions, workload, recovery and failures. Prove incremental value before enabling operational authority; a safe fallback remains mandatory. Do not deploy autonomous money actions from raw AI output.

## 5. Commercial effectiveness and policy correction register

| ID / status | Required work | Acceptance evidence |
| --- | --- | --- |
| RR-09 · P0 · OPEN | Re-run focused approval option B comparison with communication hours and realistic reviewer refusals; preserve prior favorable result and shortcomings. No auto-approval merely because amount is small. | Matched available/busy/refusal assumptions, night-message counts, legitimate review decisions, revenue, costs, harm; predefined adoption gate. |
| RR-10 · P1 · PROPOSED | Consent-aware informational messages during waiting (not another payment demand). Confirm channel permission, wording, timing, attempt/message accounting, opt-out, purchase validity and no misleading payment facts. | Targeted scenarios, evidence of usefulness and no unwanted contact or premature payment link. Owner approval before changing policy. |
| RR-11 · P0 · OPEN | Original-order checkout feasibility. Prefer safe merchant checkout resumption when appropriate; verify provider ability, order association, cancellation and competing payment races. Do not assume separate payment links share protections. | Razorpay Test Mode contract proof and merchant callback behavior; record infeasible alternatives and preserve fallback. |
| RR-12 · P0 · OPEN | Prove commercial benefit and reduction in human workload, including after-AI benchmark. Existing simulations show safety trade-offs, not superiority. | Incremental captured/reconciled amount, net gain after defined costs, recovered customers, harm, duplicate payments, late messages, review tasks/answers/minutes, time to recovery and cost. Report absolute and paired differences, uncertainty, negative outcomes and assumptions. |

**Protect Stage 2.** Frozen branch `stage2/recovery-benchmark` at `8dc10c3`; Amendment 2 lock digest `388d31049982996f4d1c01666223f4c1e1ea5e628bebfb1fdaf430505a309f02`; designated drand quicknet round 35161012, 26 December 2026, 12:00 UTC / 17:30 IST. Do not draw randomness, derive seeds, open protected cases or run Stage 2.6 until separately authorized. Follow existing locked protocol (20 sets of 120 purchases, six configurations, paired analysis) exactly, including required lock-time proof. No parameter tuning on final results. The final 2.6 result is distinct from a later after-AI evaluation. Finish 2.7–2.9: six demonstration scenarios, reproducibility and acceptance. Do not wait idly on protected benchmark before independent product work, or compromise the freeze to test new features.

**Adoption discipline:** Compare with no recovery, simple rules, basic agent, current product and a realistic existing recovery workflow if feasible. Do not label a simplified baseline as Razorpay's real commercial product. Compare identical simulated scenarios and report safe trade-offs, not just gross recovered money. A new strategy should improve the desired merchant outcomes without violating fixed risk limits; if it does not, do not claim success. Prefer existing saved logs, focused tests and small justified experiments over repeated 100-run sweeps. No invented production recovery rate or staff-time guarantee.

## 6. Merchant integration and real end-to-end product

RR-13 (P0, OPEN): deliver a working sample merchant integration, not just a dashboard of preloaded cases. Merchant/operator authenticates (current server-configured tokens vs proposed usable setup workflow), selects Test Mode, connects server-side credentials and webhook signing secret, configures policies, consent, communication hours, support message pathway, and verifies integration before enabling recovery. No customer ReclaimRail account required. Keep secrets server-side; tenant/account isolation, least privilege and authorization mandatory. Full self-service production onboarding and provider marketplace support are future scope unless explicitly approved.

**Real transaction sequence:** Customer shops on a sample merchant site → merchant creates a Razorpay order and registers it against a stable purchase identifier with ReclaimRail → Razorpay checkout processes payment → signed provider events and bounded API reconciliation update purchase status → if paid or immediate retry succeeds, stop/no action → if genuinely abandoned, still unpaid and valid, evaluate recovery → collect missing evidence and diagnose with AI when it adds value → select eligible recovery action, wait or human exception → recheck evidence at execution → send approved payment link or original-checkout continuation if supported → reconcile payment capture, expiry, failure, cancellation or opt-out → merchant fulfillment/status updated through a verified integration contract → record money, costs, audit and receipt. Demonstrate the actual process, not a hypothetical screenshot.

**Integration requirements to verify:** existing signed `POST /merchant/orders` registration, account ownership, idempotency, amount/currency and conflicting identifiers; signed payment webhooks and API reconciliation when a webhook is missed; merchant-side validity, availability, cancellation/expiry and amount changes; multiple orders for one stable purchase; verified fulfillment/status synchronization (proposed integration, not assumed built); support message entry (`POST /merchant/customer-messages`, verify actual request schema in contracts); authorized delivery and receipt of communications. Exact routes, payloads, authentication and setup commands must come from repository contracts and be tested. Do not assume external payments or unregistered orders are visible.

RR-14 (P0, OPEN): make message AI reachable through a real integration pathway. A merchant support inbox, email/chat connector or operator forwards a purchase-linked message via the signed API. Razorpay SMS replies do not automatically reach ReclaimRail. For hackathon, implement a working sample merchant support message flow or explicit operator entry, with a truthful simulated channel where necessary. Demonstrate how a customer message reaches the agent, the claim is interpreted, verified, and action is updated. Do not build a full chatbot, WhatsApp provider or arbitrary production integrations without approval. Observe privacy and consent; no direct customer contact from an unapproved channel.

### Required scenario matrix (all must show actual outcomes)

| Scenario | Correct behavior and evidence |
| --- | --- |
| Normal capture / incorrect UPI PIN then immediate successful retry | Existing checkout handles retry; reconcile paid purchase and take no action; no needless AI or reminder. |
| Confirmed abandonment with valid unpaid purchase | Wait/reconcile, check consent/validity, choose bounded eligible recovery; verify recovery capture or expiry. Do not claim incremental revenue without baseline. |
| Separate order B pays while order A/recovery link is open | Associate both with same purchase, suppress contact and withdraw eligible link; demonstrate race handling; no promise that every provider race can be prevented. |
| Pending authorization, timeout, conflicting evidence, refund or possible duplicate | AI may investigate and request missing evidence; do not infer paid/unpaid, release a hold or create new link without authority; escalate genuinely unresolved cases. |
| Bank/payment-method outage then recovery | Pause appropriate groups, unaffected groups remain eligible, monitor fresh evidence, recheck purchase status and gradually resume. Show benefit vs indiscriminate recovery, not outage chart alone. |
| Customer message: payment claim, ambiguous Hinglish, opt-out | Show merchant ingestion, intent interpretation, authoritative verification, safe pause/stop and next action. AI claim is not a payment fact. |
| Link payment succeeds, fails, expires or customer ignores it | Verify capture, close and ledger; otherwise bounded reconciliation/reminders or stop. No indefinite action loops. |
| Provider 429/timeouts, worker crash, duplicate/out-of-order events, stale approval, canceled purchase | Idempotency, bounded retry, reconciliation before re-execution, invalidate outdated approvals, stop on ineligible purchase; preserve unresolved evidence and escalate where needed. |

## 7. Recovery receipts, product experience and evidence presentation

RR-15 (P0, IN PROGRESS according to owner conversation): finish existing whole-recovery receipt and two-futures milestone without interruption. Reuse audit chain, ledger, purchase and payment truth, AI records, decision/evidence versions and approvals. Receipt binds source records, timestamps, provenance, action alternatives, selected intervention, rejected claims, constraints, execution attempts, outcomes, AI contribution and unresolved uncertainty. Include recovered, waiting, escalated, already-paid, rejected and no-action cases. Versioned canonical serialization, hash integrity, trustworthy anchor where available, authorized retrieval and verification, historical versions, tenant isolation and redaction. A hash alone cannot prove authenticity against an attacker who can rewrite both payload and hash; state actual trust boundary. Do not invent missing history.

**Two-futures backend:** use matched saved scenario evidence comparing current approach and baseline under identical assumptions. Expose event timeline, decisions, interventions, money, duplicate risk, human work, costs and reasons for divergence. Include unfavorable as well as favorable outcomes. Distinguish counterfactual simulation from observed Test Mode. Do not rerun large studies merely for a chart.

RR-16 (P1, PENDING Stage 4): premium fintech merchant experience only after backend/AI acceptance work. Command Center, case queue, Investigation Room with source evidence and tool trace, human reviews, outage intelligence, recovery alternatives, outcome ledger, verifiable receipt, Evidence Lab and two-futures interactive comparison, Payment Lab/sample merchant journey, settings/setup and responsive navigation. Show how to operate: log in/setup, inspect queue, understand diagnosis, resolve exceptional case, approve/reject/stop, inspect recovery and proof. Show normal cases processed without operator work. No fabricated data presented as real; demo fixture labels and genuine results must be distinct. No cosmetic AI chat in place of working recovery.

RR-17 (P0, PENDING Stage 5–6): verify current-version Razorpay Test Mode for successful and blocked recovery, link cancellation, order/attempt association, late capture, applicable provider failure shapes and original-order feasibility. Verify Docker and Windows startup, all workers, migrations and clean deployment; secure configuration, authorization, tenant isolation, data retention, logging and privacy. Provide public hosted interactive demo, reproducible setup, architecture, honest results and failure handling, README, five-minute pitch video and submission. Actual production merchant pilot, regulatory/contractual review, live channel approvals, security review and multi-provider adapters are future scope, not implied by Test Mode.

## 8. Fixed defects to preserve and unresolved limitations

| Defect / correction already made (reported) | What remains to verify or protect |
| --- | --- |
| Independent failed orders → purchase grouping and registration | No invisible external orders; provider-backed association and race verification; maintain one active recovery. |
| Late success → guard, approval invalidation and eligible link withdrawal | Residual link-caused double payment and two late messages in simulations; prove bounded behavior under races. |
| Duplicate actions / crashes → durable execution and reconciliation | Test provider response ambiguity, idempotency and no blind repeat; current Test Mode. |
| Stuck 429 and late-success crash → corrected retry/escalation and guard | Keep regression tests; no unlimited retry or unrecorded side effect. |
| Opt-out and stale decisions → immediate stop, evidence-bound approval | Preserve 24/7 opt-outs, payment checks and approval expiry. |
| AI hallucinated identifiers, weak semantic citations, overlooked other orders → structured findings, claim check, whole-purchase tools and gaps | Real corrected pilot, meaningful additional reasoning, abstention, privacy and token/cost measurement remain open. |
| Wrong outage window, isolation and overlapping counts → fixed incident lifecycle and deduplication | Healthy-window thresholds provisional; real calibration and financial effect pending. |
| Nighttime contact → merchant timezone hours (09–21 default) | Realistic commercial retest; no approval/link expiry extension, morning recheck; after-hours payment truth/opt-outs unaffected. |
| Context size / runtime inconsistency → compact context, worker/startup/config docs | Compact estimate is not measured savings; actual model usage and local Docker/Windows verification pending. |

## 9. Engineering evidence and mandatory continuity protocol

RR-18 (P0, ONGOING): preserve both successes and failures. The owner specifically requires proof of what was built, tested, discovered, corrected, improved, rejected or deferred in every phase. Use existing documents instead of creating a competing source of truth. For every issue assign existing requirement/decision IDs (or new approved IDs), severity, reproduction, root cause, status, impact, corrective design, test, actual before/after result, evidence location, commit/PR/CI, remaining limitation and next action. Mark FIXED only with evidence; mark VERIFIED only when corresponding verification passed; mark EFFECTIVE only after appropriate outcome measurement. Keep raw logs, frozen inputs, prompts/model IDs, seeds, token/cost reports and reproducibility commands. Sanitize secrets and personal data. Preserve failed trials and historic metrics; never overwrite unfavorable outcomes or fabricate lost artifacts.

| Existing file | Required update |
| --- | --- |
| MASTER-ROADMAP.md / FUTURE-FEATURES.md | Preserve original commitments; map new proposals, ordering and deferred decisions. Reassess F-19 explicitly. |
| PROGRESS.md / ACCEPTANCE-MATRIX.md | Each requirement, status, proof, blocker and next task; acceptance gates for AI, recovery, workload and merchant journey. |
| DECISIONS.md / WORK-LOG.md | Owner approval, reasoning, rejected alternatives, defects and fixes; no silent design changes. |
| ENGINEERING-EVIDENCE.md | Index all results, evidence type and references, before/after, failures, reproduction and limitations. |
| MESSAGE-EVALUATION.md / INVESTIGATION-EVALUATION.md / MEASUREMENT-PLAN.md | Frozen evaluation plans, raw artifacts, scores, costs, safety, commercial metrics and honest interpretations. |
| AGENTS.md / docs/contracts.md / README.md | Permanent continuity rules, actual interfaces and runtime instructions; accurate product description and evidence links. |

PR #26 evidence to add if not already recorded: PR https://github.com/dhanushgowdars/ReclaimRail/pull/26 ; push CI https://github.com/dhanushgowdars/ReclaimRail/actions/runs/51766091568 ; PR CI https://github.com/dhanushgowdars/ReclaimRail/actions/runs/51766116322 ; merge and implementation SHA above. Recover Phase 17B local raw responses if available; mark unavailable otherwise. Do not rerun to rewrite history. Update after each milestone, not only before submission. Before merging, verify remote SHA, clean branch, CI and unchanged frozen benchmark. Owner merges normally; no force-push, rebase, squash, auto-merge or weakened protections.

## 10. Revised work order and release gates

1. Finish current receipt/two-futures milestone; save this register and reconcile its IDs with all existing requirements. Do not interrupt, amend or rebuild completed work just to add documentation.
2. Validate corrected payment investigator via separately approved focused pilot. Prepare safe strategy improvement proposal (RR-03 / F-19) and specific failure-to-fix plan; do not launch another broad evaluation automatically.
3. Improve payment diagnosis, intervention selection and review burden using verified evidence. Run focused option B / communication hours and early-resolution feasibility checks; keep safeguards until explicitly approved. Add feedback and merchant validity handling where supported.
4. In parallel only when authorized: preserve and execute frozen Stage 2.6 protocol, then 2.7–2.9. Independently validate multilingual AI, operational AI and after-AI commercial results; compare with deterministic baseline and account for costs/harm. No post-hoc tuning of protected data.
5. Complete sample merchant end-to-end integration and backend acceptance (including provider feasibility); ensure AI contribution, recovery outcomes and human workload are evidenced. Stage 4 premium product experience and actual interactive demo.
6. Stage 5 current-version Test Mode, runtime and hosted deployment; Stage 6 final audit, evidence, video and submission. No claim of completion until acceptance matrix is backed by actual proof. If a high-priority improvement cannot be proven, disclose limitation, preserve safe fallback and revise scope only with owner approval.

**Release gates:** A: correct functional recovery path, failure handling and tenant safety. B: meaningful measured payment-side AI contribution, or honestly documented limitation and safe fallback if unsuccessful (owner acceptance required). C: measured revenue and staff-work outcomes with explicit safety limits, no invented superiority. D: end-to-end merchant/Test Mode evidence. E: accessible working demo, reproducibility, documentation and submission. Gate B and C are not satisfied by message F1 or test count alone. No new paid usage, live credentials, real customer data or external model calls without permission. Use targeted local regressions plus full CI, avoid wasteful polling and repeated large sweeps; record resource consumption.

## 11. Repository adoption instruction

After the active milestone, give Claude this Markdown file and ask it to save it at the suggested path, compare every RR-01–RR-18 item against the current repository, map each to existing requirement/decision IDs, classify as already verified / implemented only / open / proposed / deferred, and update the canonical roadmap, progress, acceptance matrix, decisions and evidence without deleting any existing feature. Flag conflicts and obtain approval before policy changes, external calls, benchmark access or adding new major scope. Record the revised work order and explicit merchant and AI effectiveness gates. Commit documentation with the next appropriate PR, report SHA, CI, mappings and remaining blockers. Do not simply mark these items completed or start all proposed work at once. This register is an input to the repository's governing documents, not an independent parallel roadmap.

## Source and verification notes

[1] Razorpay AI Buildathon, Track 03: https://razorpay.com/buildathon/ (official brief checked 25 December 2026).  
[2] Project roadmap: https://github.com/dhanushgowdars/ReclaimRail/blob/main/docs/product/MASTER-ROADMAP.md  
[3] Project progress: https://github.com/dhanushgowdars/ReclaimRail/blob/main/docs/product/PROGRESS.md  
[4] Engineering evidence: https://github.com/dhanushgowdars/ReclaimRail/blob/main/docs/product/ENGINEERING-EVIDENCE.md  
[5] Owner/Claude reports and product discussion on 25 December 2026, including PR #26, prior experiment reports and proposed improvements. Some figures are reported historical results and should be reconciled with their exact raw study before publication. No code, repository file or frozen branch was changed by creating this document. New proposals and priority labels here are not yet repository decisions.

---

# Part 2. Reconciliation with the repository

Added on 25 December 2026 (`DEC-180`), from `main` at `f018e98`. **Part 1 above is the owner's document, unchanged:** its 162 lines have the SHA-256
`ab7692fda551553e38fa9a61210b5ed25364a21882712c7e42f312c444bf940f` (`head -n 162` of this file). It is input for the governing documents and no second roadmap.

| Question | The only place |
| --- | --- |
| What the owner asked for | Part 1 |
| Which requirement covers it, and what is still open | "The 18 improvements" below |
| Known weaknesses and failed experiments | "Tracker" below |
| When an improvement counts as reached | `ACCEPTANCE-MATRIX.md`, "Effectiveness gates" |
| In which order it is worked on | `MASTER-ROADMAP.md`, "Execution plan M0 to M14" |
| Where the money is lost | `MEASUREMENT-PLAN.md`, "Where the money is lost" |

## The 18 improvements

Classes: **verified**, **built** (not proven to help), **open**, **proposed** (needs the owner before anything is built), **deferred**. No row is finished.
P0 to P2 in Part 1 are the owner's order for this register. They do not replace the priorities `SC`, `P1`, `P2` of the matrix.

| ID | Requirements and decisions | Class | What exists | What is missing | Gate |
| --- | --- | --- | --- | --- | --- |
| RR-01 Financial AI | F-11 to F-15, F-17, F-36; P17B-07 to P17B-11, P18-01 to P18-06; `DEC-166`, `DEC-169`, `DEC-170`, `DEC-177` | built, **not effective** | corrected form, first lookups and eight connections by code, claim check, second pilot frozen | any answer of a real model to the corrected form; anything it finds beyond the rules | EFF-02 |
| RR-02 Diagnosis without a message | F-07, F-10, F-12, F-14; DEMO-09; `DEC-136`, `DEC-137`, `DEC-169` | built in part, effect open | gaps, connections and advice for every case, also without a message; "not paid" is never concluded | the four answers "known cause, hypothesis, evidence missing, cannot be known" as a result of its own; a cause for each failure (DEMO-09 is `NOT IMPLEMENTED`); a test without messages | EFF-01 |
| RR-03 Recovery strategy | F-16, F-18, F-19; DEMO-10; P18-07 to P18-12; `DEC-143`, `DEC-182` | selection built; ranking **deferred**, its feasibility check **proposed** | ten interventions chosen by the policy, with reasons against the others | any measured effect; order by value; choice of time | EFF-03, EFF-04 |
| RR-04 Manual work | F-22, F-23; `DEC-149`, `DEC-161`, `DEC-168`, `DEC-172` | **open** | work and its reasons are counted; needless questions during a wait are gone | fewer questions: 499 tasks, 360 of them after the customer had left | EFF-05 |
| RR-05 The 24-hour wait | F-05, F-25; `DEC-074`, `DEC-080`, `DEC-087`, `DEC-167` | **open**, blocked on evidence | the wait, four checks during it, shorter and longer waits measured | one real Razorpay payload that says "this payment can no longer succeed" | EFF-06 |
| RR-06 Language pauses | F-13, F-15, F-36; `DEC-109`, `DEC-113`, `DEC-117`, `DEC-122`, `DEC-150` | built, **shadow only** | one-call reader, claim check, deadline for language pauses | independent messages; any pause really released. Today 15 of 15 needless pauses remain | EFF-07 |
| RR-07 Outages | F-09, F-10, F-41; `DEC-145` to `DEC-161` | built, effect not measured | detection by shop, bank, method; pause; restart in steps; source of each outage | benefit against carrying on; values from real traffic; page | EFF-03 |
| RR-08 Closed loop | F-05, F-06, F-20, F-22, F-24, F-26, F-29; `DEC-140`, `DEC-143` | mostly **verified** with a simulated Razorpay | new evidence ends plans and approvals; bounded retries; a new decision for each state | one test over all events; what the shop changes (cancelled, sold out, new price); results fed back into the choice of strategy | EFF-10 |
| RR-09 Option B again | F-22, F-31; `DEC-168`, `DEC-172` | **open** | the study, its verdict and its two flaws | the same hours in every arm; a person who refuses | EFF-05 |
| RR-10 Message during the wait | F-16; `DEC-167`; rules 26 to 28 | **proposed** | nothing | a rule for such messages, approved by the owner, before any code | EFF-06 |
| RR-11 Original order | F-25; `DEC-085`, `DEC-167` | **proposed**, feasibility first | the Test Mode plan (`STAGE-2.5D-PROPOSAL.md`, section 9) | Test Mode keys and approval | EFF-06, EFF-09 |
| RR-12 Commercial benefit | F-31, F-36, F-37; P23-03 to P23-05; DEMO-08; `DEC-078`, `DEC-088`, `DEC-089` | **open, not met** | an honest benchmark. It says that simple rules earn more | today's product was never played; no arm with AI | EFF-08 |
| RR-13 Merchant integration | F-38, F-45 to F-49; REG-01 to REG-12; DEMO-01 to DEMO-07 | parts built, whole **open** | signed orders, webhooks, checks at Razorpay, Payment Lab | a sample shop; a report back to the shop; validity of the purchase; a setup others can follow | EFF-09 |
| RR-14 Way in for messages | F-13, F-16; `DEC-096`, `DEC-122`; `docs/contracts.md`, section 28 | backend built, way in **open** | signed `POST /merchant/customer-messages`, tested up to the stored decision | a support form of the sample shop, or an operator's entry, that uses it | EFF-09 |
| RR-15 Receipts, two futures | F-28, F-44, feature 3; P21-07, P21-08, P22-10; DEMO-12; `DEC-176`, `DEC-178` | backend **verified** in tests | receipts, their check, 1,200 pairs (pull request 27) | pages; a receipt of a real Test Mode recovery | matrix rows |
| RR-16 Product experience | F-08, F-23, F-32, F-33, F-39 to F-44; P22-01 to P22-10 | **open**, Stage 4 | working pages of earlier phases | the redesign, after the gates of the backend (`DEC-133`) | Stage 4 |
| RR-17 Test Mode, hosting, submission | F-25, F-38, F-45 to F-50; P23-06 to P23-12; DEMO-01 to DEMO-07 | **open**, Stages 5 and 6 | two recoveries with an older version, raw files not kept | everything with today's version | Stages 5, 6 |
| RR-18 Evidence and continuity | BASE-09; `DEC-160`, `DEC-173`, `DEC-181` | rule in force, never finished | evidence index since Phase 1; the tracker below | every later milestone | `AGENTS.md` |

### The 17 features

Nothing is removed or lowered. Details: `MASTER-ROADMAP.md`, "The 17 features" and "Requirement IDs by stage".

| Features | Improvements |
| --- | --- |
| 1 one recovery, 2 late success, 7 payment truth, 9 approvals, 10 crash safety, 12 ledger | RR-08, RR-13, RR-17 |
| 4 claim checker, 5 investigator | RR-01, RR-02, RR-06 |
| 6 outages | RR-07 |
| 8 rules and limits | RR-03, RR-04, RR-05 |
| 11 links and messages | RR-10, RR-11, RR-14 |
| 13 fair measurement | RR-09, RR-12 |
| 3 two futures, 14 receipt | RR-15 |
| 15 simpler product | RR-16 |
| 16 online demo, 17 Test Mode | RR-17 |

### Where Part 1 and the repository differ

| Part 1 | Repository |
| --- | --- |
| Newest state is pull request 26, 2,294 tests; RR-15 in progress | Pull request 27 is merged: 2,363 backend tests, 43 in `studies`, 19 browser tests. The backend of RR-15 is built |
| 360 of 434 approvals late, 337 left during the wait | Right. **337 lost customers are not 337 lost sales:** simple rules sold to 55 of them and lost the other 282 too |
| Final evaluation needs proof of the time of the lock | Found: run [51501060635](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/51501060635) of commit `8dc10c3` started on 24 December 2026, 03:31:05 UTC, before the deadline of 25 December, 12:00 UTC. Nothing was drawn |
| Phase 17B raw answers may be on the owner's PC | Still missing here. Only the owner can look |

### Conflicts that need the owner

1. **RR-03 and F-19.** F-19 is deferred, and "a model that predicts who will pay" is excluded. The owner's order covers a feasibility check only. A trained model stays excluded.
2. **RR-13.** A sample shop, a report back to the shop, the validity of a purchase and a setup for shops are in no approved requirement. They are new scope, held in EFF-09 until approved.
3. **RR-16** names more pages than the five of Stage 4 (Evidence Lab, Outages, Payment Lab, Settings). To be decided when Stage 4 is planned.
4. **RR-05, RR-09 and RR-10** would change rules 28 and 30 of `INVARIANTS.md` or the approvals. Nothing changes before evidence and a decision.

## Tracker of weaknesses and failed experiments

Required by the owner on 25 December 2026 (`DEC-181`). Rule: `AGENTS.md`, "Defects and failed experiments are tracked". Defects that were corrected earlier are listed in
`ENGINEERING-EVIDENCE.md`, "Defects found and corrected"; smaller open points stay in `PROGRESS.md`, "Open points". Neither list is closed by this one.

| Status | Means |
| --- | --- |
| open | not corrected. An idea or a plan does not change this |
| corrected | the correction is in the code. Not proven yet |
| verified | its tests pass, with the evidence named |
| effective | the result it was made for has improved, measured |
| limit | known and accepted for now, with the reason. Still a weakness |
| failed | an experiment that did not reach its goal. The result stays for good |

### The six negative results of pull request 27

SIMULATION, 1,200 known purchases, product of 2.5d, AI off. Full numbers and rebuild: `MEASUREMENT-PLAN.md`, "Where the money is lost". No new run was made. "After" is empty in all six, because
no correction has been measured.

**T-01. Rs 124,360 less than simple rules (Rs 240,199 against Rs 364,559), 477 paid against 517.** Status: **open**

| | |
| --- | --- |
| Root cause | The 24-hour wait after an unclear failure. In 820 unclear failures we are Rs 182,116 behind, in 380 clear ones Rs 57,756 ahead. Two vague reasons, `payment_declined` and `payment_failed`, make up Rs 110,698 of the Rs 182,116 |
| Proposed correction | Proof from Razorpay that ends a wait early (RR-05), the original order (RR-11), a message during the wait (RR-10). Not a shorter wait for all: 6 hours broke the risk limit |
| Before | Rs -124,360; before the caution of 2.5d it was Rs +37,289 |
| Regression tests | `test_payment_failures.py`, `test_safe_core_integration.py` keep the wait; `test_build.py` in `studies/two_futures` keeps the numbers |
| Evidence | `apps/api/app/evaluation/two_futures.json.gz`; `app/simulation/results/classification`, `timing` |
| Commit, pull request | `44fd62a` (the wait), pull request 20; `5d34265`, pull request 27 |
| Limits | late payments, patience and answers of customers are assumed |

**T-02. 499 tasks for a person against 31.** Status: **open**

| | |
| --- | --- |
| Root cause | Rule 30: after an unclear failure a person decides. 434 tasks are approvals, 413 purchases had an unclear first failure; 360 answers came after the customer had left. The rest: 27 double payments, 23 unclear links, 15 refused messages |
| Proposed correction | Ask only where a person can change something: option B again, with hours and a person who refuses (RR-09). Close a case without a question when the purchase is no longer wanted, if the shop can tell us (RR-13) |
| Before | 499 tasks, 1,328 minutes |
| Regression tests | `test_recovery_decision_integration.py` (no question while a wait runs), `studies/approval_options/test_study.py` |
| Evidence | `studies/approval_timing`, `studies/approval_options` |
| Commit, pull request | `34c0061`, pull request 25 |
| Limits | Work explains only Rs 5,090 of the Rs 124,360. **Fewer reviews alone cannot close the gap.** The simulated person never refuses |

**T-03. 337 customers left during a wait that was not needed.** Status: **open**

| | |
| --- | --- |
| Root cause | The same wait. No late payment was coming, but nothing we can see says so. In 175 of the 337 the hidden cause was even a clear one, reported with a vague reason. All 337 also cost an approval after the customer had gone |
| Proposed correction | as T-01 |
| Before | 337. Simple rules sold to 55 of them, the basic agent to 107. 94 had left within one hour, 169 within three |
| Regression tests | as T-01 |
| Evidence | `reclaimrail_waited_without_need` in the two-futures file; `studies/approval_timing/results.json` |
| Commit, pull request | as T-01 |
| Limits | The wait is not useless: 118 of the 820 unclear payments did succeed late, 43 of them after more than three hours |

**T-04. Two messages after a payment.** Status: **corrected** for shops that report their orders, **open** for all others

| | |
| --- | --- |
| Root cause | The customer paid 1.0 and 2.1 minutes after a clear failure, on a new order nobody had reported. Our message left at 1.1 and 6.5 minutes. The fresh check reads known orders only |
| Proposed correction | Orders reported before checkout (built, REG-08) and 30 minutes of waiting after a new order; always used by the sample shop (RR-13) |
| Before | 3 of 1,208, then 2 of 1,171; links withdrawn within a minute, nobody paid twice |
| Regression tests | `test_the_first_message_is_not_sent_after_a_paid_second_order` and the others of REG-08 |
| Evidence | purchases `timing-2026-12-08:108` and `timing-2026-12-09:74` |
| Commit, pull request | `642b825`, pull request 21 |
| Limits | Never measured with reported orders. An unreported order and the last seconds before a message stay invisible |

**T-05. One double payment caused by our link.** Status: **limit**

| | |
| --- | --- |
| Root cause | `bank_not_available` in an outage. We waited 24 hours, a person approved at 25.0 hours, the customer paid at 25.1, and the first payment succeeded at 39.2. Every rule was kept; the wait is shorter than the longest late payment (10 of 118 came after 24 hours) |
| Proposed correction | New payment on the original order, if Test Mode and Razorpay confirm that a late payment is returned (RR-11). 48 hours would have avoided it and cost Rs 40,154 |
| Before | 1; simple rules 5, basic agent 31 |
| Regression tests | `test_ledger_follows_a_purchase_from_risk_to_recovery_and_refund` and scenario 1 of `studies/hero_scenarios`: shown to a person, nothing claimed |
| Evidence | purchase `timing-2026-12-09:72` |
| Commit, pull request | none that prevents it |
| Limits | One case is too few to compare rates. A person who approves cannot see it either |

**The common cause.** T-01, T-02 and T-03 are one weakness: we cannot tell a dead payment from a slow one, so we wait, and then ask about customers who have left. Only better evidence about the
payment solves it. A model, a ranking or a faster reviewer does not.

### Failed experiments and other open weaknesses

| ID | Problem and root cause | Proposed correction | Status | Before → after | Regression tests | Evidence | Commit, pull request | Limits |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| T-06 | **First investigator pilot not passed.** Answers did not fit the form, connections were not made, one reading was stopped by our own limit | corrected form, connections by code; second pilot (RR-01) | failed; correction **corrected**, not proven | 1 of 6 accepted, 0 added value → not measured | `test_investigation_pilot_result.py`, `test_focused_investigation.py`, `test_second_investigation_pilot.py` | `benchmarks/investigation-pilots/pilot-1` | `45b60c1`, 25; `cf05a6b`, 26; `5d34265`, 27 | second pilot frozen and not approved; six cases show a direction only |
| T-07 | **Phase 17B thresholds not met** (truth 20 to 30%, abstention 0%); raw answers were written to an ignored folder | independent evaluation (priority 6); the owner looks for the files | failed, open | needed 80%, citations 100% | tests of `phase17b_*` | `docs/archive/CURRENT-STATE.md`; raw answers NOT KEPT | `0ba09c0` to `936b1d6`, 20 | cannot be checked again |
| T-08 | **Step-by-step reader of messages:** 3 of 8 right, 0 of 8 hidden records. It rarely looked anything up | none; one call is used | failed | - | `test_message_format.py` rebuilds the report | `benchmarks/message-pilots/round-2` | 20 | stays in the code, not in use |
| T-09 | **Needless language pauses:** the AI may only add caution, so it removes none | release only after independent proof (RR-06) | open | 15 of 15 → 15 of 15; read alone 5 of 15 | `test_customer_message_ai_integration.py` | same | 20 | labels by an AI, 40 invented messages |
| T-10 | **Four approval changes, none adopted.** Three had no proven gain. Option B did, but mostly by messages at night, and with a person who never refuses the study cannot show its risk | option B again (RR-09) | three failed; B **open** | 431 answers → 41; Rs +9,329, three of four extra sales at night | `studies/approval_options/test_study.py` | `studies/approval_options` | `34c0061`, 25 | hours are built since (`cf05a6b`), not in the simulation |
| T-11 | **The simulation is older than the product.** The newest runs (25 December, approval study) know no hours for messages, no shop that reports its orders and no connected evidence; the numbers of T-01 to T-05 are older still | next task of the roadmap. M2: hours for messages now hold for the real services in the new world; registered orders and connected evidence are still missing there | open | - | - | `MEASUREMENT-PLAN.md`, "Known simplifications" | - | no money result describes today's product |
| T-12 | **What AI adds to money is unknown.** AI was off in every money run | EFF-07, after EFF-02 | open | 0 shown | `test_requested_investigation_integration.py` counts contributions | `ENGINEERING-EVIDENCE.md` | - | - |
| T-13 | **Receipts are not signed.** Someone who rewrites the whole database, or the newest receipt of a purchase without a case, is found only with a hash kept outside | send each hash to the shop (owner's decision 19) | **corrected** in M3-11 and M3-12 for reported orders: the shop gets the hash with each result and keeps it outside our database | no copy outside → one for each result | `test_recovery_receipt_integration.py`, `test_sample_shop.py`, `test_whole_way_integration.py` | `docs/contracts.md`, section 33 | `5d34265`, 27; `00e0606`, [37](https://github.com/dhanushgowdars/ReclaimRail/pull/37) | does not prove who wrote it, or that Razorpay was right |
| T-14 | **No receipt for cases that ended more than 7 days before.** Nothing is filled in afterwards; what was not recorded stands in `missing` | none: filling in would be inventing | limit | - | same | same | same | history before 25 December stays without receipts |
| T-15 | **Shops without a purchase number:** orders are not joined, and the rule monitor cannot see it | purchase number required in the setup for shops (RR-13) | limit | 2 with, 126 without, messages after a payment | `studies/purchase_grouping/test_study.py` | `studies/purchase_grouping` | 20 | silence of the monitor proves nothing |
| T-16 | **"Too many requests" could leave a case without anyone told** | done on `main` | verified on `main`; limit in the locked benchmark | stuck → 9 tries, then a person | `test_rate_limited_link_integration.py` | `studies/hero_scenarios/evidence` | `DEC-095`, 20 | the frozen branch keeps the defect, and its Razorpay never sends 429 |
| T-17 | **No proof with Razorpay for today's version.** Two old Test Mode results, raw files not kept | Test Mode check now, full run in Stage 5 (RR-05, RR-17) | open. M1 gave the first kept Test Mode evidence, for the original order only | - | - | pull requests 13 and 14 | 13, 14 | error fields, order lists and link orders are read from documents only |
| T-18 | **A shop cannot say that a purchase is cancelled, sold out or has a new price.** Only an operator's stop exists | EFF-09, after approval | open | - → 3 messages after the end of a purchase in the M2 smoke run (simulation), 0 for approaches that read the shop's status | - | code read on 25 December 2026; `commercial/results/results.json` | - | a link could go out for goods that no longer exist |
| T-19 | **No cause for a single failure** (DEMO-09). Only definite, uncertain or unknown | EFF-01 | **corrected**, not connected. B1: diagnosis of a stored purchase, 24 of 24 in EFF-01 by rules | - | `test_payment_failures.py`, `test_payment_diagnosis.py` | `domain/payments/failures.py` | - | nothing stores or shows it until B2; one author for cases and rules |
| T-20 | **Recovery makes a second order.** A payment link has its own order, so a late first payment and the link can both be paid. Much of the 24-hour wait exists for this. Root cause: the choice of links in the first design | original order (AR-01) | open. M1: a failed order can be paid again in Test Mode; not built | 1 double payment caused; 337 customers lost while waiting → not measured | `test_same_order_payment_integration.py` (our side only) | review, sections 1 and 6; T-01, T-05 | none | Razorpay's behaviour not proven; rivals become safer too |
| T-21 | **AI changes no decision.** The worker asks no model; the message reader has no live setting; `judge_ai` may only add caution. A design choice after the failed pilots | strategist inside the allowed list (AR-03) | open | 0 decisions changed | `test_recovery_decision_integration.py` | `payment_lab_recovery_worker.py`, `intervention.py` | none | needs T-22 first |
| T-22 | **The simulation cannot reward a better step.** A link payment fails 10% of the time whatever the cause; hour, method and amount change nothing; late success is probably too common | AR-05: a second world, `app/simulation/commercial/` (M2) | verified for the new world: cause, method, hour, amount and action change the result. The old world stays as it was. Not effective: no run is large enough to compare | - → smoke run, all ranges contain zero | `test_commercial_simulation.py` | `app/simulation/assumptions.py`, `world.py`; extends T-11 | none | any new assumption can also favour us, so it needs a source or a range |
| T-23 | **No case for an abandoned checkout.** Only failed attempts open one, though Part 1 calls abandonment our scope | AR-08 | open | 0 cases | - | `failed_payment_recovery_batch.py` | none | consent rule open |
| T-24 | **Most interventions are not interventions.** Eight of ten are a form of wait, stop or ask a person; "offer another method" is stored and nothing carries it out | AR-01, AR-03, AR-14 | open | 1 real step: link with message | - | `planner.py`, `recovery_action_executor.py` | none | - |
| T-25 | **Razorpay's downtime events are not used.** Our detector needs at least 20 attempts of its own first | AR-09 | open until B2 stores the events. The entry, the tables and the rules exist | - | - | `domain/incidents/detector.py` | none | a small shop sees no outage today |
| T-26 | **Caution after vague reasons cost Rs 161,649** and avoided no double payment in that study | real evidence on the reasons (AR-02), original order (AR-01) | open | Rs 401,848 → Rs 240,199; paid 534 → 477; tasks 302 → 499 | `test_payment_failures.py` keeps today's rule | `app/simulation/results/classification`; `DEC-080`, `DEC-087`; part of T-01 | `44fd62a`, 20 | simulation; the caution stays until it is replaced |
| T-27 | **The shop never hears the result.** No signed message from us exists. The other half, a shop that cannot cancel, is T-18 | AR-10 | **verified**: M3-10 and M3-11 for our side, M3-12 for a shop that understands the messages and delivers once | no message → one signed result for each ended case of a reported order, again only when something changed | `test_original_order_recovery_integration.py`: silent, redirecting and wrong shop, last try, two workers, changed key; `test_sample_shop.py`, `test_whole_way_integration.py` | review, section 8 | `7b4348f`, `e456138`, [34](https://github.com/dhanushgowdars/ReclaimRail/pull/34), `00e0606`, [37](https://github.com/dhanushgowdars/ReclaimRail/pull/37) | no real shop has received one; a cancellation by the shop is T-18 |
| T-28 | **Our ledger credits nothing for a resumed order.** It knows a recovery only by its link; a second attempt on the original order counts as the customer's own payment | store that the customer came through our address, then credit once (AR-01, M3) | **verified** in M3-08, with a simulated Razorpay. Before: open, needed by M3 | recovered Rs 0 of Rs 3,499 → Rs 3,499, once, for a payment that the address reported. Without that report the same amount stands as "paid while the address was open" and never as recovered | `test_original_order_recovery_integration.py`: one credit after repeated events, two workers, a late report, a refund and a second payment. `test_a_second_attempt_on_the_same_order_counts_once` still shows no credit without an address | same | `7b4348f`, `e456138`, [34](https://github.com/dhanushgowdars/ReclaimRail/pull/34) | coming through our address is still no proof that we caused the sale; that needs AR-11 |
| T-29 | **README claims more than is kept:** both paths "exercised end to end in Razorpay Test Mode". It was an older version, raw files not kept. The evaluation page still shows 48 scripted cases | correct both (M0) | open | - | - | `README.md`; T-17; W11 in `STAGE-2.5D-PROPOSAL.md` | none | - |
| T-30 | **The proof tool masks its own event name.** `order_created` is saved as `order_***reated`, because the pattern for IDs also fits the name. No ID is shown by it, and the verdict does not read that name | match only real IDs, for example 14 characters with the exact prefixes, or mask values and not names. Old lines stay as written | open | 4 of 4 such lines changed | none | `studies/same_order_proof/proof.py` (`_ID`); `evidence/events.jsonl` | `f9bc6f2`, 30 | shorter or new ID forms must still be masked |
| T-31 | **A new tab looks like a new browser.** The session code of the proof page is kept per tab, so "another browser session: yes" can come from a tab | store the kind of browser window as a note, or a code per browser profile | open | order a: settled only by the owner's statement; order b: Incognito, seen in a screenshot | none | `studies/same_order_proof/page.py`; notes in `evidence/events.jsonl` | same | - |
| T-32 | **Payment Link test of M1: inconclusive.** Razorpay answered HTTP 429, so no link and no order ID was seen. Why is a guess: a request limit of the account; the tool did not keep the reason. The place in the budget was used, because it is counted first | none now: not retried (`DEC-191`). Later in the Test Mode run of F-25, and keep the reason of a refusal | open | 0 links seen | - | `evidence/events.jsonl`, 16:34:28 UTC | same | whether a link always has its own order is still only read in documents (T-20) |
| T-33 | **Checkout does not protect a customer who comes back.** For a paid order it showed only "Something went wrong". For an order with an authorised payment it offered every method and refused only after the card was entered | look at Razorpay first, do not open such an order, say why ourselves (`DEC-192`, AR-01, M3) | **verified**: every opening asks Razorpay first (M3-05), and the page says why it does not open (M3-06) | seen once each | `test_original_order_recovery_integration.py`: captured, authorised, unknown failed try, silent, other amount, 24-hour wait; `pay-page.spec.ts` | `SAME-ORDER-PROOF.md`, orders a and c | `7b4348f`, `e456138`, [34](https://github.com/dhanushgowdars/ReclaimRail/pull/34), `00e0606`, [37](https://github.com/dhanushgowdars/ReclaimRail/pull/37) | a payment can still start between our look and the opening |
| T-34 | **Razorpay's error pages are not complete and disagree.** M1 returned the source `bank` for Netbanking; no page lists it there. `payment_failed` and `payment_cancelled` have different causes on the list page and on the cards page. An example uses `invalid_otp`, which is not in the list. Cause: the documentation; why is not known | keep both causes, report the gap, never guess (`DEC-197`); ask Razorpay; compare with real fields in F-25 | corrected and verified as handling; the contradiction itself stays **open** | - | `test_the_real_netbanking_failure_of_m1_shows_its_undocumented_source`, `test_several_documented_causes_stay_uncertain` | `error_catalog.py`; M1 `evidence/events.jsonl` | `9e7e466`, 31 | the table is only as right as pages read on 25 December 2026 |
| T-35 | **The M2 smoke run separates nobody.** 3 sets of 40 checkouts, differences of one to three sales, every range contains zero. Selection by expected value was not better than fixed rules. Cause: far too few checkouts, by intention; whether more would show a gain is not known | a declared run of roughly 20 to 60 sets, with a rule for "better" written first and the owner's approval | limit, open | Rs 6,009 (rules) against Rs 1,742 (value) under the basic gate; Rs 12,291 against Rs 12,300 under the proposed one | the code refuses larger runs: `test_a_larger_experiment_needs_the_owner` | `app/simulation/commercial/results/` | `9e7e466`, 31 | no answer to EFF-03, EFF-04, EFF-05 or EFF-07 |
| T-36 | **The fallback check of paid links is slower than its settings.** One link every 120 seconds, fixed in the code to protect Test Mode from 429. If events are lost, about 720 links a day | number and pause from the settings, one link at a time, at most one in 120 seconds, longer after 429 (AR-21, `DEC-227`) | **verified** | always one in 120 seconds → what the settings say. The defaults keep one in 120 | `test_recovery_outcome_worker.py` | `recovery_outcome_worker.py` | `00e0606`, [37](https://github.com/dhanushgowdars/ReclaimRail/pull/37) | **still about 720 links a day** until the owner allows a faster pace. The first form allowed one in 30 seconds and made an older `.env` four times as fast; that is taken back. The longer pause after 429 is forgotten at a restart; the usual one is not |
| T-37 | **No test goes the whole way.** Tests call services directly; the start test starts all processes and sends no payment. A fault between processes would be seen first with Razorpay | AR-15, task M3-13 | **verified** (TEST) | 0 → 1 test: signed webhook over HTTP, Redis, nine workers, page entry, ledger, receipt, result, delivery; events repeated and swapped; one worker killed | `test_whole_way_integration.py` | `test_runtime_startup_integration.py` | `00e0606`, [37](https://github.com/dhanushgowdars/ReclaimRail/pull/37) | a simulated Razorpay is still no Razorpay |
| T-38 | **The customer reads an internal text:** "ReclaimRail recovery for payment pay_…". No shop, no order. It can look like fraud | AR-20 | open for links; the new page is right (M3-06) | - | none | `recovery_action_executor.py`, `description=` | none | whether customers trust it more is not measurable without real ones |
| T-39 | **Nobody is told that an approval waits.** Part of the late answers in T-02 and T-10 | AR-16 | open | 360 of 434 answers too late in the older simulation; 23 of 30 in the M2 smoke run | none | `recovery_approval_service.py` has no notice | none | the simulation assumes when a person looks |
| T-40 | **Recovery for real shops is off, and M1 does not give the evidence its switch asks for.** The switch exists because nobody has seen how Razorpay marks a failed payment on **our own link**. The link test of M1 was inconclusive (T-32) | for the thin slice a narrow switch: reported orders of one sample shop, no links in that setup (M3-14). The general switch waits for a look at a real link. **Since M3-01** the product refuses to start with both switches on | **corrected for the slice** in M3-14: a narrow switch for the reported orders of one shop. The general switch stays open | - | `test_runtime_configuration.py` keeps the rule; `test_no_case_is_opened_for_an_order_the_shop_did_not_report` | `failed_payment_recovery_batch.py`, first lines; `config.py` | `7b4348f`, `e456138`, [34](https://github.com/dhanushgowdars/ReclaimRail/pull/34) | a shop that installs the product today sees no recovery |
| T-41 | **The approval rule knows only links.** For every other action it answers "no approval needed". An original order added without a change here would pass a large amount or an unclear failure without a person. Cause: links were the only action with money. No harm today | first task of the slice after the database: M3-03 | **verified** in M3-03. The approval rule and the lock of the database changed in one step | an original order would have needed no person → it is asked for from the same amount as a link and after every unclear failure | `test_the_original_order_is_never_easier_than_a_link` (23 situations), `test_original_order_recovery_integration.py`, `test_a_model_cannot_name_the_original_order`, migration test with stored rows | `recovery_approval_service.py`, `build_recovery_approval_requirement`; `recovery_plan_service.py`, `_append_approval_policy_check` | `7b4348f`, `e456138`, [34](https://github.com/dhanushgowdars/ReclaimRail/pull/34) | Before that: M3-01 did not touch it; M3-02 let the action be stored only as refused. Fewer approvals (rule 2) stay impossible |
| T-42 | **Our simulation cannot prove that a strategist or value table is good.** Its hidden table of causes comes from the same common sense a model has, and the value table learns in the world that tests it | use it only for safety rules and to test methods against a known truth; several worlds, one of them without any effect (AR-04, AR-11) | limit | - | none yet | second review, section 5; `commercial/assumptions.py` | none | real gain needs a real shop |
| T-43 | **The product starts only with a Windows script.** No container image, no start on Linux, web app in development mode | AR-19 | **verified** for a start on one computer | Windows script only → one command on Linux, macOS or Windows; nine workers in one process, about 107 MB | CI job "Containers"; `test_all_workers.py`, `test_runtime_startup_integration.py` | `compose.app.yaml` | `00e0606`, [37](https://github.com/dhanushgowdars/ReclaimRail/pull/37) | no host, HTTPS, backup or limits against abuse; needs the owner |
| T-44 | **The backend job in GitHub Actions was close to its limit of 15 minutes.** On `9fbfd46`, documents only, one run needed 12:51 and passed; the other was stopped after 15 minutes. Cause: 2,427 tests one after another on machines of different speed | four parts side by side, each with its own databases; the limit stays (`DEC-214`) | effective | 9:36 and 12:49 on `9e7e466`, 12:51 and stopped on `9fbfd46` → on `7fd3a35` the longest backend part needs 3:47 and 4:41 | `test_the_parts_in_ci_run_every_backend_test_once`, `test_the_required_backend_check_fails_unless_every_job_behind_it_passed` | runs 52050283129 and 52050279460; `.github/workflows/ci.yml` | M3-01, [32](https://github.com/dhanushgowdars/ReclaimRail/pull/32) | files are dealt out in turn, not by time, so parts differ in length. The slowest single file needs about 3 minutes |
| T-45 | **A secret that is too short was printed when the product refused to start.** The error of the settings repeated the refused value, and the start writes it to the log. Found while M3-01 added more reasons to refuse | settings errors name the setting, never the value | verified | the value of a short `contact_fingerprint_key` stood in the error → not any more | `test_a_refused_start_shows_no_key_whatever_the_reason`, `test_a_refused_start_names_every_problem_and_no_secret` | `apps/api/app/core/config.py`, `hide_input_in_errors` | M3-01, [32](https://github.com/dhanushgowdars/ReclaimRail/pull/32) | old logs on the owner's computer were not looked at |
| T-46 | **The shop was told "recovered" for money that had gone back.** The refund was read and used only for double payments, and a waiting message was not looked at again. Never merged | `needs_attention` with `payment_returned`; each try compares the message with what is true now | **verified** | said "recovered" → says it no more, before and after a first try | `test_original_order_races_integration.py` | independent read of `7b4348f`; same tests on the old and the new code | `7b4348f`, `e456138`, [34](https://github.com/dhanushgowdars/ReclaimRail/pull/34) | a refund after the shop has confirmed reaches it as a new message; goods already sent stay sent |
| T-47 | **Razorpay's event and an opened page could block each other.** The event took the case last, everything else takes it first. PostgreSQL ended the event. Never merged | a payment on an order with an address takes action and case first, `lock_recovery_of_order` | **verified** | deadlock → both finish | `test_original_order_races_integration.py` | independent read of `7b4348f`; same tests on the old and the new code | `7b4348f`, `e456138`, [34](https://github.com/dhanushgowdars/ReclaimRail/pull/34) | the older order "payment, then case" remains for a payment without an address; the event is then delivered again |
| T-48 | **The browser's report could be the victim of the same block,** so its payment did not count. Never merged | same order of locks for the report | **verified** | report lost → stored | `test_original_order_races_integration.py` | independent read of `7b4348f`; same tests on the old and the new code | `7b4348f`, `e456138`, [34](https://github.com/dhanushgowdars/ReclaimRail/pull/34) | - |
| T-49 | **Report and event at the same moment: the credit kept the weaker reason.** The report looked for the payment before the event was finished. Never merged | the report waits for the case first, then looks | **verified** | Rs 0 of the payment recovered → the whole payment, once | `test_original_order_races_integration.py` | independent read of `7b4348f`; same tests on the old and the new code | `7b4348f`, `e456138`, [34](https://github.com/dhanushgowdars/ReclaimRail/pull/34) | - |
| T-50 | **A case could wait for ever after its address was closed,** by a stop of the customer or a newer order after the last message. The shop heard nothing. Never merged | the case ends at once; a dispute goes to a person | **verified** | waiting without a next step after 30 days → ended, result sent | `test_original_order_races_integration.py` | independent read of `7b4348f`; same tests on the old and the new code | `7b4348f`, `e456138`, [34](https://github.com/dhanushgowdars/ReclaimRail/pull/34) | - |
| T-51 | **The receipt called a payment "recovered" that we only saw,** and the page called it a double payment. The basis of the credit was missing in both. Never merged | own kind of receipt, basis in the receipt, own state on the page | **verified** | "recovered" → `paid_while_address_open` | `test_original_order_races_integration.py` | independent read of `7b4348f`; same tests on the old and the new code | `7b4348f`, `e456138`, [34](https://github.com/dhanushgowdars/ReclaimRail/pull/34) | the page is checked by types and lint, not by a browser test yet (M3-06) |
| T-52 | **One credit for each run, and a failing one stopped refunds too.** The batch of links was used for credits. Never merged | 50 for each run, each one on its own | **verified** | a failure stopped the run → only itself | `test_original_order_races_integration.py` | independent read of `7b4348f`; same tests on the old and the new code | `7b4348f`, `e456138`, [34](https://github.com/dhanushgowdars/ReclaimRail/pull/34) | a credit that fails always is written to the log only; nobody is told |
| T-53 | **Finished cases with nothing new could hold back a new result.** They were read again each time and filled the list. Never merged | cases that write nothing do not count; the next page is read | **verified** | 0 → 1 result behind a full page | `test_original_order_races_integration.py` | independent read of `7b4348f`; same tests on the old and the new code | `7b4348f`, `e456138`, [34](https://github.com/dhanushgowdars/ReclaimRail/pull/34) | such cases are still read again for 7 days |
| T-54 | **The fallback check of links always asked about the same link.** It took the oldest open one, one at a time, so others were never read | turns by the last look or, for a new link, by when it was made | **verified** | 1 link for ever → each in turn | `test_every_open_link_gets_its_turn_when_one_is_read_at_a_time` | found while correcting T-36 | `00e0606`, [37](https://github.com/dhanushgowdars/ReclaimRail/pull/37) | with very many links each turn is long |
| T-55 | **A payment in the second of the opening got no credit.** Razorpay gives whole seconds, so it looked older than the address, and the shop was told `paid_without_us`. Never seen outside tests | compare in whole seconds | **verified** | none → credited | `test_a_payment_in_the_second_of_the_opening_is_ours` | `test_whole_way_integration.py` failed because of it | `00e0606`, [37](https://github.com/dhanushgowdars/ReclaimRail/pull/37) | a payment begun in another window in that same second is credited too, with the weaker basis |
| T-56 | **A copy of the example settings did not start.** Two empty keys were called too short, also on Windows | an empty line means no key | **verified** | refused → starts | `test_the_example_can_be_copied_without_changing_any_rule` | first start with untouched copies | `00e0606`, [37](https://github.com/dhanushgowdars/ReclaimRail/pull/37) | the workers still need a Test Mode key |
| T-57 | **A diagnosis or a learned choice could have made a payment disappear.** The new places ran inside the transaction of the payment. If a part caught a database error itself, all was rolled back and called a success. No part was joined; never merged | run after the payment, with a session, a transaction and 5 seconds of its own | **verified** | payment lost → payment stored, seven kinds of failure | `test_a_part_that_fails_leaves_payment_and_decision_as_they_are` | independent read, shown with PostgreSQL | `00e0606`, [37](https://github.com/dhanushgowdars/ReclaimRail/pull/37) | raw SQL text in a part is not checked |
| T-58 | **A faulty row of the ledger stopped the rows after it and hid "too many requests"**, so the pause did not grow | each row on its own, the error is reported beside the result; the pause survives a restart | **verified** | all stopped → only itself | `test_a_faulty_row_of_the_ledger_holds_back_no_other_and_hides_nothing`, `test_recovery_outcome_worker.py` | independent read | `00e0606`, [37](https://github.com/dhanushgowdars/ReclaimRail/pull/37) | a faulty row is tried again every 10 seconds and needs a person |
| T-59 | **The sample shop offered to pay again while a payment was unclear,** and said "did not go through" to a customer who had paid at our address. One answer that was not HTTP ended its reports. Never merged | it keeps the reported payment first, offers nothing while a person or Razorpay must answer, and neutral words | **verified** | "Pay" in 6 unclear cases → 0 | `test_sample_shop.py` | independent read, shown with the shop | `00e0606`, [37](https://github.com/dhanushgowdars/ReclaimRail/pull/37) | the closed browser: corrected in T-64 |
| T-60 | **The page of the customer could get stuck** when Checkout was blocked, empty or broken, and its test did not notice a report that never arrived. Never merged | a way out in each case; the test waits for the answer of the server | **verified** | stuck in 3 cases → 0 | `pay-page.spec.ts` | independent read | `00e0606`, [37](https://github.com/dhanushgowdars/ReclaimRail/pull/37) | Razorpay's script runs in this page and could read its address; to be looked at in Test Mode |
| T-61 | **Two of Razorpay's reasons were described wrongly in our table:** `payment_cancelled` named a bank outage for every method, `otp_expired` counted as wrong details (B1) | follow the published text | **corrected**, merged | 83 → 85 of 93 texts; the first run missed the 90% | `test_diagnosis_evaluation.py` | `463e67f` | `463e67f`, [36](https://github.com/dhanushgowdars/ReclaimRail/pull/36) | the second run came after the labels were seen; eight readings stay open |
| T-62 | **A privacy test of the receipts failed by chance:** it looks for the first digits of a phone number, and a random hash held the same five. No personal data was stored | leave IDs and hashes out before looking | **verified** | fails rarely → cannot by an ID | `test_personal_details_and_link_addresses_stay_out` | push run [52093216061](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52093216061) | [37](https://github.com/dhanushgowdars/ReclaimRail/pull/37) | none |
| T-63 | **Razorpay's script could read the secret address of a customer.** It runs inside our page, and the secret stood in the address bar. Found while A2 was built | the secret goes into a cookie that no script can read, before the script is loaded; the address holds only a name (`DEC-229`) | **verified** | secret in address and list of requests → in none of 10 places a script can see | `pay-page.spec.ts` | `apps/web/src/proxy.ts`, `pay-address-cookie.ts` | `cf82787`, [38](https://github.com/dhanushgowdars/ReclaimRail/pull/38) | the script keeps the rights of the page and can ask our two entries for this purchase. A browser without cookies cannot pay there |
| T-64 | **The sample shop missed a payment when the browser was closed.** It listened to nobody but the browser | an entry of its own for Razorpay's signed events; it then asks Razorpay before it delivers | **verified** | never found → found by the event, delivered once | `test_sample_shop.py`, four new | `apps/sample-shop/shop.py` | `cf82787`, [38](https://github.com/dhanushgowdars/ReclaimRail/pull/38) | needs a second webhook in the Dashboard; not tried with Razorpay |
| T-65 | **A shadow part could hold up or lose a payment.** (1) The note for a part shared the transaction of the payment: with a broken job table no attempt was stored, with a held table the webhook waited. (2) Foreign keys held the purchase: a payment waited 4 seconds, and a deadlock ended the product's side. (3) An error in the job table stopped the ledger worker. (4) 20 slow jobs could delay the ledger by 100 seconds. Nothing was switched on, so no payment was affected | savepoint and half a second at most; no foreign keys to the product; the worker goes on; 10 seconds a round; each part behind a switch that is off (`DEC-226`, `DEC-231`) | **verified** | each case shown by the review → tests pass | `test_shadow_parts_integration.py` | independent review of 27 December 2026, shown with PostgreSQL | `cf82787`, [38](https://github.com/dhanushgowdars/ReclaimRail/pull/38) | the 5 seconds of a part cannot stop a calculation that never waits. A lost note is found only by the hourly function |
| T-66 | **The shadow tables could not hold what they promised.** The order of the options was lost, so a stored choice could not be checked against its draw; a second report about one attempt was never looked at; two shares could stand in one generation; a choice could contradict its group or its draw; an outcome could have another currency or a wrong version; a diagnosis could not return to earlier facts; a guess was accepted without a fact, and a cause that the rules had closed | migration `9c4e17d2b6a0`, made while the tables were empty | **verified** | 9 contradictions accepted → refused; every type comes back equal from its row | `test_shadow_parts_integration.py`, `test_joined_parts_integration.py` | the same review | `cf82787`, [38](https://github.com/dhanushgowdars/ReclaimRail/pull/38) | a shadow part is trusted code: a mistake is refused, intent is not |
| T-67 | **Seven weak points in the arithmetic of C1,** among them a range for money that was too narrow (82 to 88% instead of 95%) and a rule that froze learning. Found by an independent read before the declared run | corrected before the run; two new cases in the study | **verified** (SIMULATION) | range 82 to 88% → 95.5 to 98.4% | tests of `domain/experiments/`, `domain/strategy/`; the study | `simulation/commercial/learning/results/` | `a62642d`, [35](https://github.com/dhanushgowdars/ReclaimRail/pull/35) | the learner is weak in small shops and lost to a simple rule in one of three worlds |
| T-68 | **Twelve weak points in B1,** the most serious: one downtime that did not fit stopped every read while the state said "success", and old records kept a newer lost end from being found. Found by an independent read; never in use | corrected with tests | **verified** (TEST) | not measured | `test_*downtime*.py`, `test_payment_sequence*.py` | `463e67f` | `463e67f`, [36](https://github.com/dhanushgowdars/ReclaimRail/pull/36) | no event of Razorpay was ever received |

Rows are never removed. An improvement of a number is written into "after", next to the old one.

# Part 3. Findings of the independent review, traced

Added on 25 December 2026 (`DEC-185`, `DEC-190`). Requirement, priority, dependencies, status, acceptance and evidence of every `AR` and `OP` stand once, in `ACCEPTANCE-MATRIX.md`, "Accepted direction". This table only links them.

| Finding of the review | Tracker | Correction | Improvements | Milestone |
| --- | --- | --- | --- | --- |
| Separate recovery orders create avoidable risk | T-20, T-28, T-32, T-33 | AR-01 | RR-05, RR-11 | M1, M3 |
| AI does not influence decisions at run time | T-21, T-12 | AR-02, AR-03, AR-04 | RR-01, RR-02, RR-03, RR-08 | M4, M5 |
| The simulator cannot reward better steps | T-22, T-11 | AR-05 | RR-09, RR-12 | M2 |
| Abandonment has no way in | T-23 | AR-08 | none, new | M8 |
| Most interventions are wait, stop or ask | T-24 | AR-01, AR-03, AR-14 | RR-03 | M3, M5, M6 |
| Official downtime events are unused | T-25 | AR-09 | RR-07 | M11 |
| Caution cost Rs 161,649 | T-26, T-01 | AR-02, AR-07 | RR-05 | M3, M4 |
| No cancellation, no result to the shop | T-18, T-27 | AR-10 | RR-13 | M10 |
| Provider evidence for today's version is incomplete | T-17, T-29 | AR-12 | RR-17 | M0, M1, M14 |
| Too many reviews | T-02 | AR-06 | RR-04, RR-09 | M7 |
| Money is not measured against customers left alone in the product | none, new | AR-11 | RR-12 | M9 |
| Agents outside cannot ask us | none, new | AR-13 | RR-13 | M12 |

**Kept as they are:** RR-06 (AR-14, M6), RR-10 (OP-02), RR-14 (AR-12), RR-15 and RR-16 (M13), RR-18 (every milestone). No RR, T, F, P or EFF row was removed or changed in status.

# Part 4. The second review and the final specification, traced

Added on 27 December 2026 (`DEC-198`, `DEC-210`). Both texts stand unchanged in [`research/`](research/). Status and acceptance stay in the matrix.

| Finding | Tracker | Correction | Milestone |
| --- | --- | --- | --- |
| Off by default, recovers nothing for a real shop | T-40 | M3-14, AR-12 | M3 |
| No AI in a decision | T-21 | AR-02, AR-03, AR-14, AR-17 | M4 to M6 |
| The shop never learns the result; a link is paid on an order it does not know | T-27, T-20 | AR-10, AR-01 | M3 |
| Waiting costs more than it protects, because of the second order | T-01, T-20, T-26 | AR-01, AR-07; only conditional (`DEC-200`) | M3 |
| First contact with Razorpay comes last | T-17, T-37 | AR-15, then the Test Mode run | M3, M14 |
| Customer text without a shop | T-38 | AR-20 | M3, M10 |
| Nobody is told about approvals | T-39 | AR-16 | M7 |
| Slow fallback check | T-36 | AR-21 | M3 |
| Our simulator cannot judge the strategist | T-42, T-35 | rules in `MEASUREMENT-PLAN.md` | M5, M9 |
| Only Windows, no container | T-43 | AR-19 | M3, M14 |
| Submissions open or not | T-29 | M0 | M0 |

**Errors in the specification itself, corrected on adoption:** the floor for up to 49 options adds up to 245% (`DEC-201`); successes were counted before failures (`DEC-202`); the size of a control group of 10% was given for equal groups (`DEC-205`);
a cancellation was read as safe to open at once (`DEC-200`); evidence of M1 was offered for a switch it does not cover (T-40).

The numbers of the reviews about waiting (under Rs 1 against about Rs 470 for each unclear failure) are arithmetic on our own assumptions, not a measurement. They change no rule.
