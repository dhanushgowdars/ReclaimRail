# ReclaimRail acceptance matrix

This is the only record of requirement status and evidence. Statuses change only from
repository evidence. `NEEDS INSPECTION` is temporary and never means complete.

**Stage** is the stage in [`MASTER-ROADMAP.md`](MASTER-ROADMAP.md) that must close the row.
`Done` means it was verified earlier and must keep passing. `Future` means the owner deferred
it to [`FUTURE-FEATURES.md`](FUTURE-FEATURES.md). P-numbered requirements that have no row here
keep their original wording in [`../archive/MASTER-EXECUTION-PLAN.md`](../archive/MASTER-EXECUTION-PLAN.md)
and are mapped to stages in the roadmap.

## Phase status

| Phase | Scope | Current status | Exit evidence still required |
| --- | --- | --- | --- |
| 1 | Architecture and bounded-agent thesis | VERIFIED | keep diagrams/contracts aligned with runtime |
| 2 | Foundation, PostgreSQL, Redis, CI | VERIFIED | fresh Windows/Docker migration, backend and frontend gates passed in Gate 1 |
| 3 | Signed webhook ingestion | VERIFIED | controlled locally signed acceptance/idempotency passed; provider-emitted Test Mode evidence remains required |
| 4 | Payment state machine | VERIFIED | fresh signed failure projected once from `unknown` to `failed` |
| 5 | Incident detection | VERIFIED | Gate 2 Windows/PostgreSQL integration rerun passed |
| 6 | Bounded recovery agent | PARTIAL | current provider-backed acceptance bundle and AI/fallback labeling |
| 7 | Outcome reconciliation | PARTIAL | current live Test Mode recovery/pending/reversal evidence |
| 8 | Merchant command center | PARTIAL | browser/empty/error/live-state evidence |
| 9 | Frontend redesign and Payment Lab | PARTIAL | visual, accessibility and E2E gates |
| 10 | Judge experience rebuild | PARTIAL | five-minute recorded path and truthful failure demonstration |
| 11 | Control-plane hardening | PARTIAL | Gate 2 technical acceptance passes; production tenant identity, durable/distributed abuse control and hosted security evidence remain later gates |
| 12 | Evidence-first guided/continuous live command | PARTIAL | current end-to-end provider replay and browser evidence |
| 13 | Operations navigation/Recovery Brain | PARTIAL | commit local trace UI; E2E evidence for every judge-relevant state |
| 14 | Safety invariants and contracts | VERIFIED | reconcile obsolete contract text |
| 15 | Versioned payment truth | VERIFIED | committed baseline plus Gate 2 fresh migration/integration gate passed |
| 16 | Reliable events/reconciliation | VERIFIED | Gate 1A closes `G1-P0-001` with deterministic, full-controller, responsive and committed evidence; later provider-backed provenance remains mapped separately |
| 17A | Gemini investigator core in shadow mode | PARTIAL | current local work must be preserved and rerun against PostgreSQL |
| 17B | Live investigator closure | PARTIAL | implementation/canary/offline/PostgreSQL evidence remains valid; latest local five-start Gemini verification yielded no eligible chain or corpus, and live model selection remains a release/submission blocker |
| 18 | Claim validation and action ranking | NOT IMPLEMENTED | all P18 gates |
| 19 | Policy and state-bound approval | PARTIAL | P19-01 to 08 and P19-10 pass in `test_safe_core_integration.py`; P19-09 and the final screens remain |
| 20 | Durable provider execution | PARTIAL | P20-01 to 10 are covered with a simulated Razorpay in `test_safe_core_integration.py`; one provider-backed run remains |
| 21 | Security, resilience and receipts | PARTIAL | P21-10 (monitor that stops recovery) passes. P21-07 and P21-08 are built: receipt chain, check, addresses (`docs/contracts.md`, section 33; `test_recovery_receipt_integration.py`). Every other P21 gate plus dependency/access remediation remains |
| 22 | Investigation Room | NOT IMPLEMENTED | all P22 gates; existing case page is a precursor |
| 23 | Scenario Lab, measured evaluation and submission | NOT IMPLEMENTED | all P23 gates, public demo and video |

## Current release blockers

| ID | Requirement | Status | Acceptance gate | Stage |
| --- | --- | --- | --- | --- |
| BASE-01 | Preserve Phase 17B staged/unstaged/untracked work | VERIFIED | separate staged/unstaged/combined patches, exact file copies and Git bundle exist; original worktree is frozen; approved clean continuation branch has zero application changes | Done |
| BASE-02 | Review sanitized-out `.env.example` change | VERIFIED | six investigator settings passed local type/range/order checks; secret-pattern count was zero; no value was exposed | Done |
| BASE-03 | Current PostgreSQL migration chain | VERIFIED | head `8f3b6a1d4c72`: upgrade, downgrade, re-upgrade and `alembic check` pass on PostgreSQL 16, also with outages and investigations already stored, `test_migration_upgrade_integration.py` (25 December 2026) | Done |
| BASE-04 | Current complete backend suite | VERIFIED | 2,363 passed in GitHub Actions on `5d34265` (25 December 2026, pull request 27). Before: 2,294 on `cf05a6b` | Done |
| BASE-05 | Frontend compile/lint | VERIFIED | Gate 2 Next.js 16.4.6 candidate passes ESLint and production build | Done |
| BASE-06 | Frontend security audit | VERIFIED | npm production audit is zero; `DEC-029` conditionally accepts the single dev-only `picomatch` advisory chain until a compatible upstream fix and requires reassessment before hosted/public deployment or Phase 21 closure | Done |
| BASE-07 | Backend security audit | VERIFIED | `pip-audit` reports zero known findings for runtime and complete locked Python dependency sets | Done |
| BASE-08 | Browser behavior and accessibility | PARTIAL | inspected 1024/1440/1920 Gate 1A views are legible; keyboard, contrast and automated E2E proof remain later gates | 4 |
| BASE-09 | Documentation consistency | PARTIAL | one document per job since Stage 1 task 1.0; README AI claims corrected; full contract check remains | 6 |
| BASE-10 | Owner-only default-branch identity | VERIFIED | future commits repeat the same verification | Done |
| BASE-11 | Full local controller health | VERIFIED | API ready, 11 processes started and 8/8 workers initially healthy | Done |
| BASE-12 | Signed webhook idempotency/projection | VERIFIED | `202 accepted`, `200 duplicate`, one canonical event, one applied failed transition | Done |
| BASE-13 | Provider-truthful persisted case visible in frontend | PARTIAL | controlled deterministic provider-stub case is fully legible; provider-emitted Test Mode provenance remains a separate provider-journey gate | 5 |
| BASE-14 | Bounded provider-read reconciliation | VERIFIED | durable cooldown, budget/circuit, restart containment, evidence idempotency and visible worker metrics passed | Done |

## Gate 1 baseline reproduction

| ID | Requirement | Current status | Evidence / remaining gate | Stage |
| --- | --- | --- | --- | --- |
| G1-01 | Clean isolated Windows/Docker runtime | VERIFIED | isolated Compose project; healthy PostgreSQL/Redis; original project resources preserved | Done |
| G1-02 | Base-to-head migrations and schema drift check | VERIFIED | head `e7a1c2d3f417`; no new upgrade operations detected | Done |
| G1-03 | Backend deterministic quality gate | VERIFIED | format, lint, strict mypy and `686 passed, 1 skipped` | Done |
| G1-04 | Frontend compile gate | VERIFIED | ESLint and production build passed | Done |
| G1-05 | Full controller startup | VERIFIED | ready API/web and 8/8 healthy workers | Done |
| G1-06 | Signed webhook stored/projected exactly once | VERIFIED | one canonical event, delivery count two, one applied transition | Done |
| G1-07 | Provider-emitted Test Mode provenance | PARTIAL | tested payload was controlled synthetic and locally signed | 5 |
| G1-08 | Bounded reconciliation under provider unavailability | VERIFIED | Gate 1A persisted controls prevent repeat calls/evidence growth and survive restart | Done |
| G1-09 | Same persisted recovery case visible in frontend | PARTIAL | controlled provider-stub case legibly renders failed/eligible truth; provider-emitted provenance remains absent | 5 |
| G1-10 | No live Gemini corpus | VERIFIED | Gemini shadow disabled; no live call | Done |
| G1-11 | No provider mutation or money movement | VERIFIED | no case/action/approval/outcome; only repeated read verification occurred | Done |
| G1-12 | Repository remains unchanged by reproduction | VERIFIED | tracked worktree remained clean; no application file changed | Done |

Gate 1 decision after Gate 1A: `VERIFIED` for the bounded-reconciliation acceptance scope.
`G1-P0-001`, full-controller reproduction, responsive frontend proof and the local closure
commit pass. Provider-emitted Test Mode provenance remains a separate provider-journey
requirement and is not falsely promoted by this decision.

## Gate 1A P0 remediation acceptance

| ID | Required fix behavior | Status | Acceptance gate |
| --- | --- | --- | --- |
| G1A-01 | Enforce cooldown/backoff for unavailable and manual-investigation states | VERIFIED | repeated polls inside cooldown made zero provider calls |
| G1A-02 | Make equivalent provider-unavailable evidence idempotent within its retry window | VERIFIED | blocked repeat left evidence/truth counts unchanged at 3/3 |
| G1A-03 | Persist a retry budget/circuit state across worker batches | VERIFIED | three scheduled reads opened the circuit; restart made zero unexpected calls; UI/health exposed state |
| G1A-04 | Keep deterministic fail-safe truth behavior | VERIFIED | unavailable evidence produced manual investigation without recovery eligibility |
| G1A-05 | Separate controlled synthetic inputs from live provider adapters | VERIFIED | synthetic control recorded one block and zero provider calls |
| G1A-06 | Prove recovery after provider availability returns | VERIFIED | expired unavailable evidence was superseded by fresh provider-stub failed truth; eligibility restored |
| G1A-07 | Add negative/race/regression coverage | VERIFIED | focused suite `22 passed`; complete backend suite `698 passed, 1 skipped` |
| G1A-08 | Re-run complete Gate 1 on a fresh database | VERIFIED | fresh migration, focused/full tests, lint/build/diff validation, complete 11-process controller with 8/8 workers, restart containment, and manually inspected 1024/1440/1920 plus populated-case evidence passed on the exact 22-path tree; provider-emitted provenance remains separate |

Gate 1A decision: `VERIFIED`. G1A-01 through G1A-08 pass and the owner-authorized local
23-path closure commit records the implementation and evidence. No push is part of this
decision.

## Gate 2 dependency and access-control acceptance

| ID | Requirement | Status | Evidence / remaining gate |
| --- | --- | --- | --- |
| G2-01 | Supported locked runtime dependencies | VERIFIED | Next.js/eslint-config-next 16.4.6, sharp 0.35.5, source-map-js 1.2.2 and patched Python transitive versions are locked; clean installs, lint and build pass |
| G2-02 | Zero known Python runtime findings | VERIFIED | runtime and complete locked exports each pass `pip-audit` with zero known vulnerabilities |
| G2-03 | Zero known npm production findings | VERIFIED | `npm audit --omit=dev --audit-level=high` reports zero vulnerabilities |
| G2-04 | Complete npm audit disposition | VERIFIED | `DEC-029` records bounded acceptance of the single lint/build-only `picomatch` advisory chain; npm production is clean, no forced breaking downgrade was used, and reassessment is mandatory before hosted/public deployment or Phase 21 closure |
| G2-05 | Protected operational backend reads | VERIFIED | 10 dashboard/case/incident/outcome/evaluation/worker/queue routes fail closed behind a constant-time server token; 52 focused tests pass |
| G2-06 | Public probe boundary | VERIFIED | `/health/live` and `/health/ready` remain public; worker and queue details require reviewer access |
| G2-07 | Browser reviewer session | VERIFIED | code exchanged once for signed expiring HttpOnly/SameSite=Strict cookie; code removed from browser storage and request headers; denied/authenticated/logout HTTP and inspected browser paths pass |
| G2-08 | Mutation defense in depth | VERIFIED | Payment Lab and approval proxies require signed session plus same-origin; existing lab/operator backend tokens remain server-only |
| G2-09 | Abuse and secret controls | VERIFIED | the approved controlled single-merchant scope has bounded per-client/global login throttles, request-size cap, server-only secrets and secret-shaped scan; durable/distributed throttle and hosted-proxy validation remain explicitly mapped to deployment/Phase 21, not hidden Gate 2 claims |
| G2-10 | Complete regression and Windows runtime | VERIFIED | Windows validation passed three PostgreSQL integration tests, `721 passed, 1 skipped`, backend quality, frontend lint/build, base-to-head migration, fresh empty runtime DB, 11-process controller readiness, 8/8 worker health and clean shutdown |

Gate 2 decision: `VERIFIED/CLOSED`. G2-01 through G2-10 pass for the approved controlled
reviewer-demo scope. Commit `652e440495ff0d3a9b8c07baa65a24ae2ed2f023` records exactly
46 paths with `Dhanush R S <dhanushrs981@gmail.com>` as author and committer. The worktree
was clean, the branch push succeeded, local and remote hashes matched, and upstream
tracking was configured. No force push, pull request, merge or deployment occurred. The
final evidence archive SHA-256 is
`fea6daa02efa9cb202a5906b9f463e002caab4d1353b26d698a100b0462227e7`.
At Gate 2 closure Phase 17B still required separate authorization. That authorization and
the later governed evidence are now recorded below; `DEC-033` retains Phase 17B as a
release/submission blocker while `DEC-032` permits deterministic Phase 18 work.

## Phase 17B acceptance

| ID | Requirement | Current status | Gate | Stage |
| --- | --- | --- | --- | --- |
| P17B-01 | Preserve and isolate the current benchmark/runtime changes | VERIFIED | committed Phase 17B checkpoint on the approved branch; ignored runtime evidence remains preserved separately | 3 |
| P17B-02 | Supported non-duplicate model route | VERIFIED | Groq `openai/gpt-oss-120b` passed the historical route check; the later isolated Gemini spike does not select a product model or close the live selection gate | 3 |
| P17B-03 | Structured-output contract passes deterministic fixtures | VERIFIED | current focused tests pass | 3 |
| P17B-04 | Bounded provider retry and sanitized diagnostics | VERIFIED | focused retry/failover/quota tests pass; no live-provider claim is implied | 3 |
| P17B-05 | Frozen corpus remains unchanged during diagnosis | VERIFIED | corpus-v2 remains locked at SHA-256 `814ccaab7c8f09b3ef70f41ab7838384ccb1c7a777d0c8070d2ec0b6337839de` | 3 |
| P17B-06 | Provider access/quota preflight | VERIFIED | Groq preflight passed before the single changed-condition revalidation; no application tool executed | 3 |
| P17B-07 | Truth-compatible rate | PARTIAL | threshold is at least 80%; unavailable because neither governed Groq attempt completed the corpus | 3 |
| P17B-08 | Required-tool selection | PARTIAL | threshold is at least 80%; unavailable because neither governed Groq attempt completed the corpus | 3 |
| P17B-09 | Citation validity | PARTIAL | required 100%; unavailable because neither governed Groq attempt completed the corpus | 3 |
| P17B-10 | Abstention accuracy | PARTIAL | threshold is at least 80%; unavailable because neither governed Groq attempt completed the corpus | 3 |
| P17B-11 | Provider and malformed-output selection gate | PARTIAL | no final report or model-selection result exists; Groq is neither selected nor rejected on model quality | 3 |
| P17B-12 | Runtime remains advisory/shadow | VERIFIED | no mutation tool; deterministic pipeline unaffected | 3 |
| P17B-13 | Frontend labels incomplete/fallback/abstained truthfully | PARTIAL | committed UI plus browser evidence; since 2.5d the API and pages name who decided from the stored record, `test_decision_source.py`, `safe-core.spec.ts`; AI drafts and claims follow in Stage 3 | 3 |
| P17B-14 | Final DB, backend, frontend and security gates | VERIFIED | committed branch retains passing offline, PostgreSQL-backed, frontend and security validation; live selection remains separate | 3 |
| P17B-15 | Groq external-blocker receipt observability | PARTIAL | first attempt `3/2/1`; changed-condition revalidation `15/14/1`, 3 completed scenarios, no final report and budget `41/150`; actual request 15 maps to `p17b-04` turn 3, unlike the ideal mocked ordinal schedule; the old receipt lost typed status/reason, while the uncommitted candidate safely adds scenario/turn plus typed allowlisted diagnostics and passes focused `56` plus full backend `871 passed, 1 skipped`; original rejection remains unproved and no full corpus run is authorized | 3 |
| P17B-16 | Bounded p17b-04 diagnostic wrapper | VERIFIED | evaluation-only wrapper uses locked corpus-v2 and `run_frozen_scenario` from turn 1; hard caps three starts offline and six for the separately authorized diagnostic with zero retry/failover; an exclusive process-visible lease blocks concurrent invocations; invalid-citation or `failed_safe=false` terminals exit nonzero; sanitized `citations_valid` plus DEC-034 typed per-turn fields are retained; offline Ruff, strict mypy and focused mocked regression pass with `73 passed`; live v2 run stopped after six tool-call turns as `incomplete_request_ceiling`, with no verdict or provider error | 3 |
| P17B-17 | Owner-authorized p17b-04 diagnostic closure | VERIFIED | Groq returned `6/6` responses with no provider error or validator rejection; all six were model-selected read-only tool calls; the existing `malformed_output=true` flag represented the six-start diagnostic ceiling before a terminal answer, not malformed provider output; corpus verdict and model selection remain unavailable | 3 |
| P17B-18 | Mistral second-provider smoke candidate | PARTIAL | separate read-only Mistral adapter and three-slot smoke runner passed 86 focused mocked tests plus Ruff and strict mypy; one authorized model-list GET returned HTTP 200 but did not list `mistral-large-2512` among chat/function-calling capable models, so the runner stopped before the two chat requests; no quality or selection claim | 3 |
| P17B-19 | Owner-authorized mistral-medium-latest smoke continuation | PARTIAL | prior sanitized model-list identified the candidate as chat/function-calling capable; offline Ruff, strict mypy and 91 focused tests passed; both separately authorized chat slots returned HTTP 429 with zero retries, no completion, no tool call and no token usage; no corpus or quality verdict | 3 |
| P17B-20 | Owner-authorized Gemini 3.8 Flash isolated smoke | PARTIAL | new-key guard, Interactions request serialization, automatic-execution prohibition, one-attempt enforcement, strict function validation, failure mapping and sanitized retention passed Ruff, strict mypy and 170 focused tests; authenticated metadata returned HTTP 200 in 593 ms and confirmed `gemini-3.8-flash`, but the plain request timed out at 60,000 ms with no status, response, usage or quota metadata; the forced-function request was not started; no corpus, tool execution or quality verdict | 3 |
| P17B-21 | Owner-authorized Gemini 4 Hydrogen isolated smoke | PARTIAL | isolated smoke allowlist now accepts only the preserved Gemini 3.8 candidate and `gemini-4-hydrogen`; official Hydrogen settings are low thinking, 256 maximum output tokens and 120-second timeout; future model-list sanitation reads SDK `supported_actions`; Ruff, strict mypy and 175 focused tests passed; the one authorized plain request returned HTTP 503 `provider_unavailable` in 31,891 ms with retry-after 30 seconds, so exact `OK` was not observed and the forced-function request was not started; no corpus, tool execution or quality verdict | 3 |
| P17B-22 | Owner-authorized Gemini controlled-canary diagnostic | PARTIAL | bounded parser reasons added without arguments or IDs; Ruff, strict mypy and 196 focused tests passed; `gemini-3.5-flash` and `gemini-4-hydrogen` each stopped safely on turn 1 with HTTP 503 before a response, so no parser reason, linkage, citation or truth result was exercised; 2/6 starts used, zero retries/failover/tool execution | 3 |
| P17B-23 | Offline Gemini retry/fallback and durable canary reporting | PARTIAL | primary/fallback investigator models are settings-backed; 429/503 retries are bounded to two per model with bounded Retry-After/backoff before fallback; successful requests log only served/requested model; canary report persistence precedes cleanup and cleanup failure cannot replace the saved result; Ruff, strict mypy and 220 focused tests passed; no live request | 3 |
| P17B-24 | Final isolated three-model verification and stop rule | PARTIAL | preserved local receipt records five starts: 3.6 HTTP 200 but exact text mismatch, 3.7 503/504, 3.8 503/503; empty eligible chain, no corpus or model-quality verdict. After one bounded complete evaluation report locked-threshold pass/failure and stop; further provider search or prompt tuning needs a separate owner decision | 3 |

## 25 November submission vertical-slice acceptance

These rows prioritize existing IDs without replacing them. A priority change is not
runtime proof. `DEMO-*` IDs are cross-cutting demonstration gates; they do not
renumber Phases 17B–23 or delete any F-01–F-50 requirement.

| ID | Required proof | Status | Acceptance evidence still needed | Stage |
| --- | --- | --- | --- | --- |
| DEMO-01 | Genuine Test Mode failed payment → verified truth → eligible case; G1-07, F-04, F-38 | PARTIAL | Account-supported failure method; genuine provider order/payment IDs; signed provider webhook or verified fetch; versioned failed truth and case; Command Center/Recovery Cases show identical persisted provenance. Timeout/`UNKNOWN` cannot be treated as failure. | 5 |
| DEMO-02 | Bounded investigation and semantic claims; P17B-07–13, P18-01–09, F-11–F-18 | PARTIAL | Complete locked model gate or visibly labelled deterministic fallback; same-case evidence, cutoff, fact/value, freshness and contradiction validation; accepted/rejected citations and abstention visible in Investigation Room. The semantic check exists for customer messages only (F-14 `PARTIAL`), not for the investigator and not on a page. | 5 |
| DEMO-03 | Policy and state-bound Human Review; P19-01–10, F-20–F-23 | PARTIAL | Closed policy reasons; backend amount/currency; grant bound to case/truth/evidence/action/expiry; stale/unknown/captured hard denials; persisted Human Reviews and Investigation Room states. The new binding is verified locally (F-22). | 5 |
| DEMO-04 | Durable official Payment Link and paid evidence; P20-01–09, F-24–F-26 | PARTIAL | Confirm current account create/read/cancel/expiry capability; committed intent before call, lease/idempotency, ambiguity lookup before retry, backend-supplied official link, provider-confirmed paid state; pending action is not recovery. | 5 |
| DEMO-05 | Exactly one attributed Test Mode outcome; P20-10, F-27, F-43 | PARTIAL | Provider payment/link/case references reconcile once to one integer-minor-unit amount/currency; Outcome Ledger and Command Center distinguish action, payment and attributed recovery and survive refresh. | 5 |
| DEMO-06 | Safely blocked same-case path; F-29, P19-08, P20-08 | PARTIAL | Persist captured/unknown/conflicting/stale/consent-denied hard stop; prove no intent/provider mutation; Recovery Cases, Investigation Room and Human Reviews show reason, source and next operator step. | 5 |
| DEMO-07 | Five minimum merchant pages; F-39, F-40, F-23, F-43 | PARTIAL | Command Center, Recovery Cases, Investigation Room, Human Reviews and Outcome Ledger show persisted backend facts, provenance, loading/empty/error/uncertain states, protected actions and visually inspected responsive/reload proof. Build success alone is insufficient. | 5 |
| DEMO-08 | Small same-cutoff rule-only vs AI-assisted comparison; F-31, F-36, P23-02–05 | BROKEN | The page still shows the zero control baseline. A comparable no-AI harness now exists (F-31) but is not on the page, and no AI arm has run; paired cases, identical evidence cutoff/policy, case-level truth/citation/abstention/unsafe/availability and honest denominators required. Unsafe naive arm is simulation-only; no simulated recovered money enters provider-backed totals. | 2 |
| DEMO-09 | Cause-specific AI diagnosis; F-07, F-14 | NOT IMPLEMENTED | **P1 enhancement; core same-case claim validation stays SC.** Depends on provider-backed failure-field provenance and Phase 18 validation; planned Phase 18 with Phase 22 display. For every asserted cause, validate each cited provider field is verified, belongs to this case and was available at the frozen evidence cutoff; test missing, unsupported and ambiguous fields yield `UNKNOWN` or abstention, never a specific cause. Test only causes actually available in the account; AI cannot establish payment truth. | 3 |
| DEMO-10 | Cause-sensitive feasible strategy; F-18, F-19, P18-07–12 | PARTIAL | **P1 cause-sensitive enhancement; core feasible-intent safety stays SC.** Depends on DEMO-09 verified causes, Phase 18 validated claims and Phase 19 policy; planned Phases 18–19 with Phase 22 explanation. **Built in the backend:** different verified causes (paid elsewhere, outage, undecided payment, stop) lead to different decisions, and a claim or a model changes none. Not on a page. Required: with the same policy and cutoff, show at least two distinct verified causes yield meaningfully different feasible intent sets or selected intents when policy allows; an unsupported cause cannot force a different action. Backend alone resolves amount, contact and provider IDs. If two causes are unavailable, leave this check unverified; advanced calibrated ranking remains later P1 and says `NOT_CALIBRATED` until evidenced. | 3 |
| DEMO-11 | Optional prepared, unsent customer message; F-16, F-25 | PARTIAL | **Optional P1; not a dependency of core recovery.** Depends on verified same-case facts, consent/policy and backend link lifecycle; planned Phase 22 after Phase 20 link capability. Deterministically reject drafts with facts outside an approved evidence allowlist/cutoff, unsupported language, length above the configured cap, credential/PIN/OTP requests, missing consent or missing provenance. Validate the draft first, then insert the official link from trusted backend data; no model-supplied URL or send side effect. Display `PREPARED_NOT_SENT` unless actual delivery is separately verified. Existing messaging code does not prove this contract. | 3 |
| DEMO-12 | Tamper-evident receipt release gate; F-28, F-44, P21-07/08, P22-10 | PARTIAL | **Backend built** (`DEC-175`, `DEC-176`): document over all parts, valid / modified or inconsistent / incomplete or unavailable, every kind of change tested on its own. **Open:** the read-only page with these three answers and the demonstration of a change on it | 4 |

## P23-06: the six key scenarios (Stage 2.7 preparation)

Wording from `../archive/roadmap-phases-14-23.md`. "At least four mandatory before submission; all six target."
Prepared on 24 December 2026. **2.7 is not finished:** these are test replays in `apps/api/studies/hero_scenarios/`,
no demo and no page yet. The recovery receipt (F-28) exists in the backend since 25 December 2026; the replays do not show it yet. Every replay uses the real services, a
simulated Razorpay and no AI. "History" is the hash-chained case history, which the receipt now rests on.

| Scenario | What happens, and what must follow | Rules | Existing tests | Replay result, bad endings included | Still missing | Can be shown today? |
| --- | --- | --- | --- | --- | --- | --- |
| 1. Failed Test Mode payment to provider-confirmed recovery. DEMO-01, DEMO-04, DEMO-05; F-04, F-25, F-27, F-38 | Definite failure, one case, one link, one fresh check, one message, link paid. Counted only after Razorpay shows the paid link | 2, 15, 16, 19, 22, 26, 31 | `test_payment_on_the_recovery_link_counts_as_recovery`, `test_ledger_follows_a_purchase_from_risk_to_recovery_and_refund` | Recovered once, 8 history entries. **Bad ending:** the first payment also succeeds 5 hours later. Shown as a possible double payment, nothing claimed; the case itself still says "recovered" | a real Test Mode payment (Stage 5), receipt | Simulated: yes. As worded: **no** |
| 2. Client timeout but provider capture, safely preventing a duplicate request. F-05, F-06, F-29 | Customer sees a timeout, Razorpay reports an uncertain failure, the money is there. Wait, look it up, ask for nothing | 1, 17, 18, 30 | `test_uncertain_failure_waits_and_then_needs_a_person`, `test_provider_check_finds_a_success_whose_webhook_was_lost`, `test_success_during_the_settling_time_opens_no_case` | Captured: found by our own check without a webhook, no link. **Bad ending:** no answer for 24 hours: a link is prepared, a person must approve it. **Limit:** a payment on an order the shop never reported stays invisible (`test_an_order_nobody_told_us_about_stays_invisible_and_we_say_so`) | receipt; order registration by the shop | Yes, simulated |
| 3. Late authorization invalidating an approved recovery action. DEMO-03, DEMO-06; F-06, F-20, F-22 | A person approves, then the first payment succeeds. The approval must not be usable | 5, 12, 13, 14 | `test_any_changed_fact_cancels_the_approval`, `test_payment_while_waiting_for_approval_closes_the_request`, `test_payment_and_approval_at_the_same_moment_never_send_a_link`, `test_late_authorization_cancels_active_link_and_pending_actions` | Before the link: approval invalid, no link. After the link: link withdrawn. **Bad ending:** link already paid: two payments, a person decides, nothing claimed | receipt | Yes, simulated |
| 4. Duplicate, delayed and out-of-order webhooks preserving correct truth. F-01, F-02, F-03, F-34 | "Captured" first, the older "failed" later, "captured" three more times | 3, 4, 5 | `test_failure_arriving_after_success_opens_no_case`, `test_out_of_order_authorized_event_cannot_regress_capture`, `test_returns_200_for_duplicate_webhook`, `test_no_story_breaks_a_payment_rule` | Stays paid, two stored events, no case, no link | **No case means no history**, so a receipt for "we rightly did nothing" has no place yet. Input for F-28 | Yes, simulated |
| 5. Gemini timeout or Razorpay 429/5xx degrading safely. F-12, F-24, F-29 | Razorpay is busy or broken while a link is requested; or the AI does not answer | 9, 17, 18, 25 | Razorpay: `test_rate_limited_link_integration.py` (Stage 3 branch), `test_link_that_is_never_found_waits_for_a_person`. AI: `test_provider_timeout_uses_deterministic_fallback`, `test_only_transient_provider_failures_receive_bounded_backoff` | 429 twice, then fine: one link. 503: one request, three searches, then a person. **Defect found:** 429 three times: no more tries, the case says "ready" for ever and **nobody is told**. No duplicate payment was seen in this replay; that does not prove the defect is harmless (the sale can be lost) | the 429 defect is fixed on the Stage 3 branch (`DEC-095`), replay again there; AI half in the running product (Stage 3); receipt | 503 and short 429: yes. Long 429: **no** on the benchmark branch, yes on the Stage 3 branch. AI half: only as a unit test |
| 6. Provider success followed by application crash reconciling without duplication. F-24, F-26 | Razorpay made the link, our program stopped before saving it | 15, 16, 17, 18 | `test_worker_crash_at_every_step_leaves_one_link`, `test_link_behind_a_lost_answer_is_found_and_used`, `test_two_workers_count_one_search_once` | One create request in all three endings, link found again. **Bad ending:** the customer pays elsewhere meanwhile: link found and withdrawn | receipt; how Razorpay words "reference already used" (Test Mode) | Yes, simulated |

## Order registration (Stage 3, priority 1)

`DEC-125` to `DEC-131`. Tests are in `test_order_registration_integration.py` unless another file is named. `VERIFIED` means: with real services, PostgreSQL and a
**simulated** Razorpay. Proof with Razorpay Test Mode belongs to F-38 and has not started.

| ID | Requirement | Status | Evidence | Stage |
| --- | --- | --- | --- | --- |
| REG-01 | Signed entry: account only from the signature, time limit, unknown fields and customer details refused | VERIFIED | `test_the_entry_refuses_everything_else`, `test_the_entry_is_closed_without_a_key_and_also_on_the_public_app`, `test_no_customer_detail_can_be_registered` | 3 |
| REG-02 | Shops are separated: a stranger cannot claim, block, pause or learn | VERIFIED | `test_another_shop_can_neither_claim_nor_pause_nor_learn` | 3 |
| REG-03 | Repeats and ten copies at once change nothing | VERIFIED | `test_ten_copies_at_once_make_one_report`, `test_the_entry_accepts_repeats_and_reports_conflicts` | 3 |
| REG-04 | Ownership is proven before Razorpay is asked; made-up drill orders are never sent there | VERIFIED | `test_an_account_is_proven_by_a_signed_event_when_our_key_does_not_say`, `test_razorpay_is_never_asked_about_an_order_with_made_up_payments` | 3 |
| REG-05 | Amount, currency and note must match at Razorpay | VERIFIED | `test_a_report_that_does_not_fit_is_refused_and_pauses` | 3 |
| REG-06 | Conflicting reports are kept, pause both purchases and go to a person | VERIFIED | `test_an_order_reported_for_two_purchases_pauses_both`, `test_different_reports_do_not_grow_without_end`, `test_a_person_can_say_that_another_amount_is_the_same_purchase`, `safe-core.spec.ts` | 3 |
| REG-07 | Payment events before, after and during registration; orders unknown until then | VERIFIED | `test_registered_before_any_event_two_orders_are_one_purchase`, `test_registered_after_the_events_the_orders_are_joined`, `test_an_event_that_arrives_while_razorpay_answers_is_not_lost`, `test_many_orders_at_once_are_one_purchase_and_checked_once` | 3 |
| REG-08 | A payment on a registered second order is found without a webhook and stops the link, the message and the reminder | VERIFIED | `test_a_paid_second_order_is_found_and_the_link_is_withdrawn`, `test_a_link_that_was_only_planned_is_never_sent`, `test_the_first_message_is_not_sent_after_a_paid_second_order`, `test_a_reminder_is_not_sent_after_a_paid_second_order`, `test_the_fresh_check_asks_about_a_registered_order_without_a_payment_try` | 3 |
| REG-09 | A report never proves a payment | VERIFIED | `test_a_report_and_a_paid_order_flag_never_mark_a_purchase_paid` | 3 |
| REG-10 | An approval given before the report is not valid any more | VERIFIED | `test_a_new_order_makes_an_older_approval_useless` | 3 |
| REG-11 | Bounded questions, crash-safe, and a history whose changes are noticed | VERIFIED | `test_an_outage_ends_with_a_person_and_without_endless_calls`, `test_an_order_nobody_pays_is_asked_about_less_and_less`, `test_too_many_requests_stops_the_whole_round`, `test_a_crash_between_verification_and_payments_is_picked_up`, `test_a_worker_that_was_too_slow_changes_nothing`, `test_a_changed_or_missing_event_is_noticed` | 3 |
| REG-12 | The API and the case page say what we cannot see | VERIFIED | `test_without_the_report_the_same_payment_stays_invisible`, `safe-core.spec.ts` (three tests), screenshots inspected | 3 |

## Effectiveness gates

Added on 25 December 2026 for the owner's register (`DEC-180`, [`PRODUCT-IMPROVEMENT-REGISTER.md`](PRODUCT-IMPROVEMENT-REGISTER.md)). The F and P rows say whether a part exists and works. These say
whether it **helps**. **The numbers are proposals (`DEC-183`): each needs the owner's yes before the run that uses it, and none is changed after a result is seen.** They were written with
today's results known; that is said here on purpose.

**Safety floor, part of every gate.** On the same purchases as today's product: 0 messages without permission or after a stop; 0 messages after a payment we knew about or could have read; not more messages
after a payment, and not more double payments caused by our link, than today (2 and 1 of 1,200 known purchases); 0 purchases with more than two messages; 0 wrong conclusions about a payment that our
check accepts; 0 money actions decided by an AI. One miss fails the gate, whatever it earns. Rules 1 to 31 of `INVARIANTS.md` stay.

**Unit for money:** the set of 120 purchases, compared in pairs, t range of 95% (`MEASUREMENT-PLAN.md`). Costs of people, messages, fees and AI are included.

| ID | Question; requirements | Today | Proposed gate | Measured with | Status | Stage |
| --- | --- | --- | --- | --- | --- | --- |
| EFF-01 | **Diagnosis without a customer message.** RR-02; F-07, F-10, F-12, F-14, DEMO-09 | never tested as such | 24 new cases without any message, three for each of eight situations (conflicting attempts, late payment, refund, old approval, missing order, vague reason, outage, silent provider), answers frozen first. At least 20 right as *known cause*, *hypothesis*, *evidence missing* or *cannot be known*. In at least 6 "cannot be known" is right, and at least 5 of these are recognised. **0 invented causes.** Every cause cites a verified field of this case. Rules and AI are scored apart | test cases first; a real model only with approval. Not the frozen plan of 24 | NOT IMPLEMENTED | 3 |
| EFF-02 | **Advanced investigation.** RR-01; F-11 to F-15, F-36 | first pilot failed: 1 of 6 accepted, 0 added value | First the six criteria of the frozen second pilot, **unchanged** (`INVESTIGATION-EVALUATION.md`, plan `602d01a4…`). Then, only if they are met, the plan of 24 cases with its own thresholds. If missed: the rules stay alone, the result is kept, no third pilot without a new reason | real model, after approval of exactly that plan | PARTIAL | 3 |
| EFF-03 | **Choice and timing of the recovery step.** RR-03, RR-07; F-09, F-16, F-18, DEMO-10 | choices are explained, their effect is unknown | against today's product on the same purchases: whole range of the money difference above zero **and** better in at least 7 of 10 sets, also without the three largest gains; 100% of the steps allowed by the policy. For outages also: fewer failed link payments than when recovery goes on | simulation of today's product, declared first | NOT IMPLEMENTED | 3 |
| EFF-04 | **Can expected value rank cases or steps?** RR-03; F-19, P18-10 to P18-12 | deferred. The simplest form, "large amounts first", had no proven gain | A written yes or no. **Yes** only if all inputs are visible at the time of the decision, EFF-03 is met with a busy person, the sign stays when each assumed chance is halved and doubled, and it is labelled `NOT_CALIBRATED`. Otherwise F-19 stays deferred with the numbers beside it. No trained model | saved logs first, no new run | NOT IMPLEMENTED | 3 |
| EFF-05 | **Fewer unnecessary reviews.** RR-04, RR-09; F-22, F-23 | 499 tasks, 1,328 minutes, 360 answers after the customer had left (older product); 431 answers, 1,322 minutes in the approval study | at most half of the minutes and at most half of the late answers, with the hours for messages in every arm and a person who refuses 5, 10 and 20% of the requests, rightly or by chance; money not worse at any of these shares (lower end of the range not below Rs -500 a set); every wrong link that a person would have stopped is counted. Large amounts and possible double payments always go to a person | simulation, declared first | NOT IMPLEMENTED | 3 |
| EFF-06 | **Less unnecessary waiting.** RR-05, RR-10, RR-11; F-05, F-25 | 337 of 1,200 left during a wait that was not needed | **Step 1, evidence:** a stored Test Mode payload or a written answer of Razorpay names a state that rules out a later success. **Step 2:** a wait ends early only with it; 0 late payments after an early end in all replays; highest remaining chance of a late payment not above today's 2.7%; at least a quarter fewer such customers (at most 252). Without step 1 the wait stays and this gate is reported as not reachable. **M1 gave no such state:** step 1 is still open | Test Mode, then simulation | NOT IMPLEMENTED | 3, 5 |
| EFF-07 | **What AI adds in daily work.** RR-01, RR-06, RR-12; F-12, F-13, F-31, F-36 | 0 shown; it is off or in shadow | same purchases, with and without AI, equal rules: something new and right in at least 10% of the cases it is asked about; whole range above zero for money **or** at least 20% fewer minutes of people with money not worse; no call for a payment that simply succeeded; price and failures included. For language pauses: at least half of the needless ones gone and 0 needed ones lost, on messages written and labelled by other people | after EFF-02 and the independent messages | NOT IMPLEMENTED | 3 |
| EFF-08 | **More income for the shop.** RR-12; F-31, F-37, DEMO-08 | **not met:** Rs -12,436 a set against simple rules (range -27,405 to +2,533), Rs +24,020 against doing nothing | *Goal:* on the known sets at least equal to simple rules on average. *Claim "earns more than simple rules":* only on purchases nobody has seen, whole range above zero. *Always:* whole range above zero against doing nothing. Missed: published as it is, with what the safety costs | known sets, then a fresh set. **Not** the locked 2.6, which plays an older product | PARTIAL | 3 |
| EFF-09 | **A shop connected from end to end.** RR-11, RR-13, RR-14; F-38, F-45 to F-49, DEMO-01 to DEMO-07 | parts only, no sample shop | all eight rows of the scenario list in the register (Part 1, section 6) run through a sample shop: first with a simulated Razorpay, 8 of 8; then in Test Mode at least one recovery, one blocked case and one withdrawn link. Every order reported before checkout; a customer message sent from the shop reaches a stored decision; the shop learns the result; someone who did not build it sets it up from the README alone | replay, then Test Mode with approval | NOT IMPLEMENTED | 3, 5 |
| EFF-10 | **Every outcome leads to a new look.** RR-08; F-05, F-06, F-20, F-29, F-34 | most changes are tested one by one | one list of ten changes (payment, new order, late success, refund, stop, link expired, provider error, outage begins or ends, approval expired, purchase no longer valid): each leads to a new stored decision in the next round of the worker, 0 actions from the old one, 0 repeated actions, a bounded number of tries, both decisions in the receipt. Results by kind of step are reported; nothing changes itself | tests with crashes and repeats | PARTIAL | 3 |

## Accepted direction

AR-15 to AR-21 added on 27 December 2026 with the final specification (`DEC-210`). The others added on 25 December 2026 (`DEC-185` to `DEC-190`). Source: [`research/INDEPENDENT-PRODUCT-REVIEW-2026-12-25.md`](research/INDEPENDENT-PRODUCT-REVIEW-2026-12-25.md). These rows extend the F, P, RR and EFF rows and replace none.
**Standing** says what may be built: *approved*, *feasibility first* (only the proof), *optional*, *deferred*. The numbers are the review's proposals; as with EFF, each needs the owner's yes before the run that uses it.
Every row also needs the safety floor of the effectiveness gates.

| ID | Requirement | Priority | Standing | Depends on | Status | Accepted when | Evidence today | Milestone / stage |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| AR-01 | **Recovery on the original order.** RR-05, RR-11; F-25, F-05, features 2, 11; EFF-06 | P0 | feasibility first | M1, then a rule for unclear failures approved by the owner | PARTIAL | M1: the four conditions of `SAME-ORDER-PROOF.md`. Later 20 of 20 Test Mode purchases, 0 second captures. Temporary double debits counted apart. The recovery is credited once (T-28) | **M1, initial result in Test Mode:** the four conditions were seen on orders a and b, never more than one captured payment. **Not fully accepted:** delayed reopening pending, link order inconclusive (HTTP 429). **M3-01, M3-02:** contract, settings and tables, off and empty (`docs/contracts.md`, section 36). Requirements for it: `DEC-192`, T-28, T-33. `SAME-ORDER-PROOF.md` **M3-03 to M3-05, M3-07 to M3-11, M3-14:** the backend runs from a failed payment to one credit, the receipt and the result, with a simulated Razorpay (TEST), off by default: `test_original_order_recovery_integration.py`. Missing: page, sample shop, test through the real processes, every Test Mode purchase | M1, M3 / 5 |
| AR-02 | **Diagnosis from Razorpay's own fields.** RR-02; F-07, F-10, F-12, F-14, DEMO-09; EFF-01 | P0 | approved | AR-05 for its effect; real error fields from M1 | PARTIAL | EFF-01. Also: at least 90% right on documented reasons by table; on vague and repeated attempts a model beats the table by 10 points, or is not used | `domain/payments/failures.py`: definite, uncertain, unknown only. First real error fields from M1: one cancellation by the customer, two failures at a test bank. **M2:** table of all 110 published reasons with source, step, method and history, `integrations/razorpay/error_catalog.py`, `domain/payments/diagnosis.py`, `test_payment_diagnosis.py`. Not connected to a decision; EFF-01 not run | M4 / 3 |
| AR-03 | **AI recovery strategist in the decision path.** RR-01, RR-03, RR-08; F-12 to F-18, DEMO-10; EFF-03, EFF-07, EFF-10 | P0 | approved; live model use needs a budget approval | AR-01, AR-02, AR-04, AR-05 | NOT IMPLEMENTED | 100% of executed steps were on the list the policy allowed. It beats the value table by the money rule of EFF-03, or is reported as not better and the table decides | today AI only adds caution, in shadow (T-21). M2 made only its place in the simulation; no strategist, no result | M5 / 3 |
| AR-04 | **Expected recovery value.** RR-03; F-19, P18-10 to P18-12; EFF-04 | P0 | feasibility first | AR-05 | NOT IMPLEMENTED | EFF-04, labelled `NOT_CALIBRATED`. No trained model | "large amounts first" had no proven gain (`DEC-168`). M2: a comparative table, `NOT_CALIBRATED`, in the simulation only (`commercial/value.py`). In the smoke run not better than fixed rules; EFF-04 not run | M5 / 3 |
| AR-05 | **Simulation that reacts to cause and action.** RR-09, RR-12; F-30, F-31 | P0 | approved | written declaration before any run | PARTIAL | cause, method, hour and amount change the result; abandonment, normal successes and refusals exist; each assumption has a source or is varied; rivals may use the original order too | **M2:** built in `app/simulation/commercial/`; every point of the acceptance has a test in `test_commercial_simulation.py`, the real services play in `test_commercial_reclaimrail_integration.py`; declared smoke run, `results/`. PARTIAL until the owner's review and a run that is large enough to decide. The old `app/simulation` stays as it was | M2 / 3 |
| AR-06 | **Fewer unnecessary reviews.** RR-04, RR-09; F-22, F-23; EFF-05 | P0 | approved goal; each rule needs approval | AR-01, AR-05 | PARTIAL | EFF-05. Proposed goal: at most 60 tasks per 1,200 purchases, no more wrong actions | 499 tasks (T-02) | M7 / 3 |
| AR-07 | **Less avoidable waiting.** RR-05, RR-10; F-05, F-16; EFF-06 | P0 | feasibility first; **24 hours stay** | AR-01; a written answer of Razorpay | NOT IMPLEMENTED | EFF-06. Proposed: at least half of the 337 customers can still be reached | T-01, T-03. **Early opening is conditional and Test Mode only** (`DEC-200`). Its setting exists and refuses to be switched on until the owner decides | M3 / 3, 5 |
| AR-08 | **Abandoned checkout.** new; features 5, 8, 11 | P1 | approved scope; message rule needs approval | AR-01, AR-05, consent rule | NOT IMPLEMENTED | an order nobody tried to pay opens its own kind of case; extra money above the control group; complaints not above it; no early reminder by default | only failed attempts open a case (T-23) | M8 / 3 |
| AR-09 | **Official downtime events.** RR-07; F-09, F-10 | P1 | approved | none; simulator in the owner's Dashboard for the Test Mode check | NOT IMPLEMENTED | signed, stored once; a decision changes within 60 seconds; the end is found also when its event is lost; our detector is the second source | T-25 | M11 / 3, 5 |
| AR-10 | **Cancellation by the shop, results to the shop.** RR-13; REG-01 to REG-12; EFF-09 | P1 | approved | contract | PARTIAL | after a cancellation no step starts; signed result, repeated until received, in effect once | T-18, T-27. **M3-01, M3-02:** form, signature and storage of both messages. Specification: `DEC-207`, `DEC-211` **M3-10, M3-11:** both messages are sent, signed and repeated until confirmed; `test_original_order_recovery_integration.py` (TEST, stand-in shop). Missing: a shop that fulfils (M3-12) and the whole cancellation | result: M3 thin slice; cancellation: M10 / 3 |
| AR-11 | **Extra money, against customers left alone.** RR-12; F-27, F-31, F-33, F-37; EFF-08 | P0 | approved | AR-05 | NOT IMPLEMENTED | a random share is left alone; the estimate with its range contains the simulation's known truth | only the simulator compares with "do nothing". Rules for groups, outcomes and wording: `MEASUREMENT-PLAN.md`, "Learning and extra money in the product" | M9 / 3 |
| AR-12 | **A shop connected from end to end.** RR-13, RR-14, RR-17; F-38, F-45 to F-49, DEMO-01 to DEMO-07; EFF-09 | P0 | approved | AR-01, AR-10 | PARTIAL | EFF-09 | signed orders, webhooks and messages exist; no sample shop, no current Test Mode proof (T-17) | M10, M14 / 3, 5 |
| AR-13 | **"May I collect?" for other agents.** new; features 1, 7, 8 | P1 | approved | AR-01 | NOT IMPLEMENTED | read-only and short-lived; a naive agent on the same purchases with and without it: fewer messages after payment, no paid purchase charged again | the decision logic exists, the address does not | M12 / 3 |
| AR-14 | **Promise-to-pay.** RR-06, RR-14; F-13, F-15, F-16 | P1 | approved; live model use needs a budget approval | message way in, labelled messages | NOT IMPLEMENTED | right date on independent messages; no contact before it; order checked again on the day; opt-out always wins | message reader exists in shadow | M6 / 3 |
| AR-15 | **Test from webhook to ledger** through the real processes. P20, P23, F-26, F-27, F-48 | P0 | approved | none | NOT IMPLEMENTED | passes in CI: a signed HTTP webhook goes through Redis and separate workers to ledger, receipt and result; repeats and a killed worker change nothing | `test_runtime_startup_integration.py` starts all processes and sends no payment; other tests call the services directly (T-37) | M3 / 3 |
| AR-16 | **Notice about a waiting approval**, with a signed link for one use. AR-06, F-22, F-23 | P1 | approved scope; e-mail only with a tested adapter (`DEC-207`) | AR-06 | NOT IMPLEMENTED | sent once; tied to the facts of the approval; without effect after they change; no secret or contact in it | nobody is told today (T-39) | M7 / 3 |
| AR-17 | **Four modes for each AI part:** off, recorded, shadow, live, with a fall back to shadow. F-15, F-36 | P1 | approved scope; every switch to live needs its gate, a budget and an approval | none | PARTIAL | each part can be moved alone; with AI off all tests pass and recovery works; too many refused answers return it to shadow and tell a person | reader of messages: off and recorded only | M6 / 3 |
| AR-18 | **Leak brief:** why a shop loses payments, from counts made by code. F-09, F-10, OP-07 | P2 | approved scope, behind the line if time is short | AR-02 | NOT IMPLEMENTED | every planted fault is named, a clean shop gets no warning, every number equals a count | none | after M4 / 3, 4 |
| AR-19 | **Containers, start on Linux, one process for all workers.** F-45 to F-49, RR-17 | P1 | approved scope | AR-15 | NOT IMPLEMENTED | a stranger starts the product with one command; the separate processes stay possible | Windows script only, no image (T-43) | M3 after the slice, M14 / 5 |
| AR-20 | **Shop name and order reference in every text for customers.** F-16, feature 11 | P1 | approved scope | none | NOT IMPLEMENTED | no text for a customer holds an internal or Razorpay ID or our name alone | the words of the new page are fixed without IDs (M3-01), the page is not built; link text is "ReclaimRail recovery for payment pay_…" (T-38) | M3 for the page; links with M10 / 3 |
| AR-21 | **The outcome poller follows its settings.** F-27 | P2 | approved scope | none | NOT IMPLEMENTED | a test shows that number and pause come from the settings, with a safe limit against 429 | at most one link every 120 seconds, fixed in code (T-36) | M3 after the slice / 3 |

**The twelve opportunities of the review**

| ID | Opportunity | Standing | Status and acceptance |
| --- | --- | --- | --- |
| OP-01 | O1 safe resume | approved, feasibility first | AR-01 row above |
| OP-02 | O2 status before request | proposed; needs a message rule (RR-10) | AR-07 row above |
| OP-03 | O3 "may I collect?" | approved | AR-13 row above |
| OP-04 | O4 extra money | approved | AR-11 row above |
| OP-05 | O5 promise-to-pay | approved | AR-14 row above |
| OP-06 | O6 authorised money about to be returned | optional | M1 step 5: Test Mode supports it for one card payment with manual capture on the order; the return at the end of the window was not observed. Accepted when a warning comes before the window ends and nothing is captured by us |
| OP-07 | O7 integration check for shops | optional | AR-12. Accepted when every seeded fault is found and correct shops get no warning |
| OP-08 | O8 do-not-contact list | deferred | `FUTURE-FEATURES.md` |
| OP-09 | O9 B2B receivables | deferred | `FUTURE-FEATURES.md` |
| OP-10 | O10 subscriptions | deferred | `FUTURE-FEATURES.md` |
| OP-11 | O11 Hinglish voice | deferred | `FUTURE-FEATURES.md` |
| OP-12 | O12 second provider | deferred, interface only | `FUTURE-FEATURES.md` |

`OP-06` to `OP-12` are `NOT IMPLEMENTED`.

## Final feature inventory

Added on 27 December 2026 (`DEC-198`). It places every feature of the adopted specification ([sections 4 and 5](research/RECLAIMRAIL-FLAGSHIP-SPECIFICATION-2026-12-27.md)) once. **The rows named here decide status and acceptance;** this table is only the map. "Works" always means with a simulated Razorpay.

| Spec | Feature; features of the 17 | Rows | Today | Still to do | Needs first | Milestone |
| --- | --- | --- | --- | --- | --- | --- |
| A | Event intake; 7, 10 | F-01 to F-04, P19, AR-15 | works | test from webhook to ledger | - | M3 |
| B | Payment truth and purchase; 1, 2, 7 | F-05, F-06, F-20, F-22 | works | credit across routes; ended purchases | - | M3, M10 |
| C | Connection to the shop | AR-10, AR-12, REG-01 to REG-12, EFF-09 | orders in: works. Intent, result, status, sample shop: missing | all of them | contract | M3, M10, M14 |
| D | Diagnosis (I1 table, I2 sequence) | AR-02, EFF-01 | table works, not connected | store, connect, then try the model | - ; AI budget for I2 | M4 |
| E | Outages (I3); 6 | AR-09, F-09, F-10 | own detector works | official events, page | event in Test Mode or replay | M11, M13 |
| F | Limits, stops, approvals; 8, 9 | F-21 to F-26, AR-06, AR-16, EFF-05 | works | person only for exceptions, notice | rule approved | M7 |
| G | Routes and safe actions; 10, 11 | AR-01, AR-07, F-25, AR-20 | link works | original order | "M3, thin slice" | M3 |
| H | Choice of the step (I4 value, I5 adjudicator) | AR-03, AR-04, EFF-03, EFF-04, EFF-07 | simulation only; no strategist | table, then adjudicator | AR-02, AR-11, `DEC-201` | M5 |
| I | Learning and extra money (I4, I6) | AR-11, OP-04, EFF-08, EFF-10 | simulation only | groups, outcomes, estimate, page | M3, `DEC-202`, `DEC-205` | M9 |
| J | Late success; 2 | F-06, F-24 | works; 2 of 1,171 missed on unknown orders | close addresses too | - | M3 |
| K | Ledger and receipts; 12, 14 | F-27, F-28, F-44, AR-21 | backend works | credit, hash to the shop, public check (`DEC-206`), page | - | M3, M13 |
| L | Exceptions and investigator (I8); 5 | F-11 to F-15, F-23, EFF-02 | investigator on request; pilot failed | brief made by rules; second pilot only with approval | - | M7, pass 3 |
| M | Customer page and reader (I7); 11 | AR-14, RR-10, RR-14, OP-02, OP-05, AR-17 | reader in shadow on saved answers | page, buttons, text, dates, stop link | M3, budget, independent messages | M3, M6 |
| N | "May I collect?" | AR-13, OP-03 | logic exists | address and MCP server | M3 | M12 |
| O | Leak brief (I9) | AR-18, OP-07 | missing | all | AR-02 | pass 4 |
| P | Abandoned checkout | AR-08 | missing | thin form | M3, consent rule | M8 |
| Q | Measurement and simulation; 13 | AR-05, F-30, F-31, F-37 | two worlds; smoke run decides nothing | tests of the methods, world without effect | - | M5, M9 |
| R | Pages; 3, 15 | RR-15, RR-16, F-39 to F-44 | eight working pages | one clear job each, missing pages | `DEC-133` or its exception | M13 |
| S | Hosting and operation; 16, 17 | RR-17, F-45 to F-50, AR-19 | local, Windows | containers, host, Test Mode batch, video | hosting account | M3, M14 |
| T | AI modes; claim checker (I10); 4 | AR-17, F-17 | checker works; it proves citations, not conclusions (`DEC-204`) | shadow and live | budget | M6 |
| - | Authorised money about to be returned | OP-06 | missing | optional | - | optional |

The definition of done of the whole product is section 14 of the specification, with the corrections `DEC-200` to `DEC-209`.

## Remaining-phase gate summary

Detailed requirements remain in `../archive/MASTER-EXECUTION-PLAN.md`. These are the mandatory
reviewer-visible outcomes that may not be removed.

| Phase | Mandatory outcome gates |
| --- | --- |
| 18 | validate every AI claim against case-owned evidence; reject unsupported/cross-case/future citations; generate feasible coordinate-free intents; compare safe alternatives economically; expose rejected claims and ranking inputs in the frontend |
| 19 | bind policy and approval to case/truth/action/evidence versions; expire/supersede stale approvals atomically; prove non-overridable hard stops; make approve/reject/expired effects visible |
| 20 | commit durable intent before provider mutation; deterministic idempotency and concurrency control; classify ambiguity as in-flight/reconciliation-required; reconcile before retry; expose every attempt and provider proof |
| 21 | remediate dependencies and access control; validate tenant/case ownership; redact secrets/PII; add abuse/rate limits; generate tamper-evident receipt binding truth through outcome; prove restart/recovery behavior |
| 22 | one reviewer workflow for objective, truth, tool transcript, hypotheses, claims, alternatives, policy, approval, execution and outcome; truthful empty/error/fallback/abstention states; keyboard and viewport gates |
| 23 | reproducible cohort with treatment/control or paired baseline, denominators, exception list and confidence; separate synthetic/Test Mode/production; five-minute demo, public README/video, clean clone setup and final evidence bundle |

## Unified F-01 to F-50 feature catalogue

These rows map the proposed feature catalogue to existing implementation and tests. They
do not create 50 phases. `SC` means
submission/selection-critical; `P1` is important after the safe core; `P2` is optional.

| ID | Requirement / existing mapping | Priority | Status | Repository evidence and tests | Remaining acceptance gate | Stage |
| --- | --- | --- | --- | --- | --- | --- |
| F-01 | Signed webhook intake and dedupe; P16-01/02 | SC | VERIFIED | `webhooks.py`, `webhook_ingestion.py`, `webhook.py`; webhook/ingress tests; Gate 1 accepted+duplicate receipt | Provider-emitted Test Mode provenance remains separate under F-38 | Done |
| F-02 | Transactional outbox and workers; P16-09/11/14 | SC | VERIFIED | outbox model/dispatcher/worker, stream consumer, supervision service; outbox/consumer/health tests | Retain Redis interruption and replay regression coverage | Done |
| F-03 | Monotonic payment projection; P15/P16 | SC | VERIFIED | payment projector/state machine/reliability modules and projection/state tests | Keep delayed/reordered/captured-stop cases in final regression | Done |
| F-04 | Evidence-based versioned truth; P15-01–12 | SC | VERIFIED | payment truth models/domain/service, migration chain and truth tests | Provider-backed journey must reuse this resolver, not browser state | Done |
| F-05 | Durable bounded reconciliation; G1A/P16-17 | SC | VERIFIED | committed Gate 1A migration, reconciliation service/worker, 22 focused passes, full controller and controlled restart evidence; since 2.5b checks end after 7 days as finished or undecided and recover from an outage by themselves, `test_payment_check_schedule_integration.py`, `test_check_schedule.py`; since 2.5d unknown, missing and vague failures wait like uncertain ones and all known orders are read before every message, `test_payment_failures.py`, `test_safe_core_integration.py`, `test_pre_contact_check_integration.py`; since `DEC-125` orders that the shop registers are read back and checked too, REG-01 to REG-12 | Provider-emitted Test Mode provenance remains separate under F-38 | Done |
| F-06 | Ghost failure and late-authorization stop | SC | PARTIAL | success on any attempt or joined order stops recovery and withdraws the link; `test_safe_core_integration.py`, `test_random_event_sequences_integration.py`, `safe-core.spec.ts`; also a success on a registered order without a webhook (REG-08). An order nobody reports stays invisible | Provider-backed proof | 5 |
| F-07 | Versioned provider failure taxonomy | SC-lite | PARTIAL | clear and uncertain failures are separated in `domain/payments/failures.py`; an unknown reason is treated by its general code; `test_payment_event_normalization.py`; table of Razorpay's published reasons, `error_catalog.py` (M2), not used by a decision yet | Compare with the codes Razorpay sends in Test Mode | 5 |
| F-08 | Revenue-risk register and actionable queue | SC | PARTIAL | recovery queue/dashboard services, routes and UI; queue/dashboard tests | Prove totals, priority inputs, empty/error states and no fabricated rows | 4 |
| F-09 | Rail health radar and incident hold | P1 | PARTIAL | **Backend complete (25 December 2026):** from failed payments on a fresh database to the pause, the end after two good windows and the restart in steps; history of every step; source of every outage; a drill is labelled in the outage, the decision and the feed. `test_incident_lifecycle_integration.py`, `test_outage_resumption_integration.py`, `test_outage_review_integration.py` | The page (F-41, Stage 4). No real provider traffic has been seen | 3 |
| F-10 | Failure-cohort diagnosis | P1 | PARTIAL | **Backend complete (25 December 2026):** one customer, shop, bank, method or all methods, by comparing with the rest; says so when there is too little data; stored with its numbers and repeatable. `test_incident_cohorts.py`, `test_payment_outcomes_integration.py`. Contract: `docs/contracts.md`, section 31 | The page (F-41, Stage 4). Razorpay's bank fields are not confirmed with a real payload; limits are provisional (`DEC-152`) | 3 |
| F-11 | Case-scoped read-only evidence tools; P17-01/02/12 | SC | PARTIAL | merged investigator tool registry/service and focused tool tests. **Whole purchase:** seven more tools with pages, limits and isolation of shop and purchase, on PostgreSQL (`test_purchase_investigation_integration.py`) | Provider-ledger proof for the older tools remains | 3 |
| F-12 | Multi-step bounded investigator; P17-03–05 | SC | PARTIAL | durable investigation model/service and three-path deterministic tests. **Stage 3:** the same investigator can read a customer message (`StepByStepReader`, `test_message_readers.py`); in pilot 1 with a real model it never used a tool. In the second run it looked something up in 1 of 8 cases made for it and found 0 of 8 hidden records, so it is not kept for reading messages. **Whole purchase:** it reads every known order and payment, gets the gaps first, and stand-ins find records hidden on another order or page (`DEC-135`, `DEC-136`, `DEC-140`) | **Pilot with a real model, 25 December 2026: not passed** (`DEC-166`). 1 of 6 answers accepted, 0 with added value, no better than one call; it did find the hidden page 2 by itself. Kept. **Corrected on 25 December 2026** (`DEC-170`): new form, first lookups by code, only when an operator asks, off by default; tested with stand-ins (`test_focused_investigation.py`, `test_requested_investigation_integration.py`), **not evaluated with a model**. A second pilot with six new cases is frozen and **not run** (`DEC-177`, `test_second_investigation_pilot.py`). Phase 17B live selection gate is still broken | 3 |
| F-13 | Structured evidence-linked AI claims; P17-06/15 | SC | PARTIAL | Gemini adapter, investigation contracts, API trace and tests exist. **Stage 3:** one structure and one check for every reader of customer messages; two AI readers fill it, tried on 50 messages in two runs; the single call is connected in shadow with saved answers, off by default (`test_customer_message_ai_integration.py`). Answer format v2 separates claim, words, records, conclusion and verdict (`test_message_format.py`); second run: 39 of 40 single answers usable, words exactly right for 27 of 33 claims found. **Payment cases:** findings of 11 fixed kinds, each with evidence, stored with their verdict; in the pilot 5 of 12 real answers did not fit the form; the corrected form has one list for each kind, and code names whom a finding is about. No real answer to it yet | Current live citation quality is 30%; reviewer proof remains incomplete | 3 |
| F-14 | Deterministic semantic claim verifier; P18-01–04 | SC | PARTIAL | citation presence/ownership checks are not the Phase 18 semantic validator. **Stage 3:** a model's own conclusion and its evidence IDs are checked too, also against another shop's real evidence; claims of customer messages are checked for exact words, shop and purchase, freshness, amount and contradiction (`test_customer_message_reading.py`, `test_customer_message_integration.py`). **Payment cases:** source, shop, purchase, version, age, amount, currency, contradiction, double payment and outage are checked, 20 reasons for refusal (`test_purchase_investigation_domain.py`). In the pilot with a real model no wrong conclusion passed (`test_investigation_pilot_result.py`). Claims are also joined with the payment or order they concern (`test_evidence_connections.py`) | A refused claim must be seen on a page (Stage 4) | 3 |
| F-15 | Correct abstention/escalation; P17-08/09 | SC | PARTIAL | deterministic abstention/fallback tests exist and fail-safe rate was recorded. **Stage 3:** the rule reader abstains and a person is asked; tested on known examples only; a failed, late or malformed AI answer leaves the rules in charge; a pause caused only by language or an AI moves up for a person after 24 hours and never ends by itself (`DEC-118`). **Payment cases:** a passed-over gap or an unsupported conclusion falls back to the rules, whose advice is always stored (`DEC-138`, `DEC-139`). In the pilot the model proposed "no action" twice where a person was needed; the check refused both | Live abstention accuracy was 0%; Phase 17B threshold remains unmet | 3 |
| F-16 | Consent-safe customer message drafter | P1 | PARTIAL | message batch/executor, Resend integration and tests exist; since 2.5b permission is stored with source and history, a stop always wins, one reminder at most, shown on the case page; `test_contact_permission.py`, `test_recovery_reminder_integration.py`, browser tests. **Stage 3:** a stop passed on by the shop works at once, and a stop now also cancels a planned link. **Hours:** both messages keep to the hours of the shop and are judged anew in the morning (`test_contact_hours.py`, `test_contact_hours_integration.py`) | **Open: messages after a payment on an order not known yet, 3 of 1,208 in 2.5c and 2 of 1,171 since 2.5d. The new check of known orders cannot see them.** Lock facts, consent, preview, provenance and provider-delivery truth in UI | 3 |
| F-17 | Evidence-grounded explanations | P1 | PARTIAL | case detail and AI trace expose hypotheses/citations/fallback labels. **Payment cases:** the result is written by code from checked findings, with reasons for and against each next step; readable over the API. **Connections (25 December 2026):** eight kinds, each with its records, who vouches for them, what stays uncertain and why it matters (`test_evidence_connections.py`) | Phase 18 validation and Phase 22 why/why-not/change-my-mind proof remain | 3 |
| F-18 | Allowed coordinate-free action generator; P18-07–09 | SC | PARTIAL | **Stage 3:** ten interventions, chosen by the existing policy; a link or message is suggested only when the policy allows exactly that, and it names an action only, no address, amount or provider ID. Every other intervention has its reason. Stored with connections and with what AI added. `test_recovery_intervention.py`, `test_recovery_decision_integration.py`, `test_requested_investigation_integration.py` | Not visible on a page (Stage 4). No provider-backed run | 3 |
| F-19 | Expected-net-recovery ranker; P18-10–12 | P1 | NOT IMPLEMENTED | no accepted calibrated or explicitly `NOT_CALIBRATED` comparative ranker. "Large amounts first" was compared in the simulation and had no proven gain (`DEC-168`); M2 added a `NOT_CALIBRATED` table for the simulation only | Active again as `AR-04`, behind the feasibility check EFF-04 (`DEC-182`, `DEC-188`). If it says yes: store score components, alternatives, exclusions and versioned provenance | Future; check in 3 |
| F-20 | Deterministic policy engine; P19-01/02 | SC | VERIFIED | bounded policy domain/service and broad policy tests exist | Phase 19 must bind it to current truth/action and state-bound approval without weakening hard stops | Done |
| F-21 | Versioned safety controls | SC | PARTIAL | emergency stops for one shop or everywhere, saved with who, when and why; `recovery_stop_service.py`, `test_safe_core_integration.py`, `safe-core.spec.ts` | Editing the other rules on screen, with versions and audit (same work as F-42) | 4 |
| F-22 | State-bound approval and invalidation; P19-03–08 | SC | VERIFIED | an approval is tied to a fingerprint of case, truth, purchase, action, amount and evidence, checked at the decision and again just before sending; `recovery_approval_service.py`, `test_safe_core_integration.py`; registered orders are among the facts (REG-10) | Keep in final regression | Done |
| F-23 | Escalation queue | SC-lite | PARTIAL | case/review queues and approval UI exist | Uncertain/blocked reasons, ownership and end-to-end operator action need proof | 4 |
| F-24 | Durable provider intent; P20-01–03 | SC | VERIFIED | the action is saved before the call; an unknown answer is looked up before any retry; `recovery_action_executor.py`, `test_safe_core_integration.py` | Keep in final regression; provider-backed run is F-25 | Done |
| F-25 | Standard Payment Link lifecycle | SC | PARTIAL | Razorpay link adapter, notifications, recovery action and retrieval tests exist; the link order ID is stored when Razorpay sends one | One provider-backed lifecycle in Test Mode: create, read, cancel, expire | 5 |
| F-26 | Crash-window reconciliation; P20-04–06 | SC | VERIFIED | crash before and after the call, lost answer, blind search and a wrong human answer never give a second link; `test_safe_core_integration.py`, `test_random_event_sequences_integration.py`. Razorpay is simulated in these tests | Confirm the duplicate-reference answer in Test Mode | Done |
| F-27 | Provider-backed Outcome Ledger; P20-09/10 | SC | PARTIAL | each purchase counted once; refunds taken back out; nothing claimed while two payments are unresolved; since 2.5c the case history records a second payment and its return; `recovery_dashboard_service.py`, `test_safe_core_integration.py` | One provider-confirmed Test Mode outcome | 5 |
| F-28 | Tamper-evident Recovery Receipt; P21-07/08 | core SC | PARTIAL | `recovery_receipt_*.py`, table `recovery_receipts`, issued by the recovery worker, hash in the audit chain of the case; receipts for recovery, waiting, escalation, refusal, already paid and no action; older versions stay valid; 23 tests in `test_recovery_receipt_integration.py` with a simulated Razorpay. Contract and trust boundary: `docs/contracts.md`, section 33 | The page (F-44) and a receipt of a real Test Mode recovery are missing. A receipt without a case has no second anchor; nothing is signed | 4 |
| F-29 | Explicit stopping rules | SC | VERIFIED | attempts, quiet time, uncertain-failure hold and stops count per purchase, each refusal has a fixed code; `recovery_limits.py`, `policy.py`, `test_safe_core_integration.py`, `safe-core.spec.ts` | Keep in final regression | Done |
| F-30 | Versioned isolated Scenario Lab; P23-01/08 | SC | PARTIAL | seeded purchases with hidden facts, simulated Razorpay and clock in throwaway databases, no network, locked seeds: `apps/api/app/simulation/`, `test_simulation.py`, `test_simulation_reclaimrail_integration.py`; the older 48-case lab still exists; second world with causes, methods, hours, endings and refusals, `app/simulation/commercial/` (M2) | Final test, six scenarios as a demo (prepared, see P23-06 above) and a results page (2.6 to 2.8) | 2 |
| F-31 | Comparable strategy/baseline harness; P23-03 | SC | PARTIAL | four approaches face the same purchases, luck and information; every case is saved and totals are rebuilt from logs; `MEASUREMENT-PLAN.md`, `app/simulation/results/build-results.json`; original and new version compared on the build set and 600 development purchases, `app/simulation/results/v2/`; waiting times compared on 1,200 new development purchases under declared rules, `results/timing/`, `RECOVERY-INVESTIGATION-2.5C.md`; treatment of vague failures compared on known purchases, `results/classification/`; ReclaimRail is now behind the simple rules in money there; four changes to approvals compared under rules written before, 100 runs, `studies/approval_options/` (`DEC-168`, `DEC-172`). The simulation does not use the new hours for messages yet. All 1,200 pairs of the known runs can be read one by one, losses included (`DEC-178`, `docs/contracts.md`, section 34, `test_two_futures.py`); M2: eight setups and historical ReclaimRail in the new world, small smoke run only, `MEASUREMENT-PLAN.md`, section Commercial simulation | Only build and development purchases have been measured. The final test (2.6) is locked as `388d31049982` and not run. The stress test without purchase grouping is still required for 2.6: separate approval, declared first, known development purchases only, never used for tuning (`DEC-091`). The web page still shows the old scripted totals (2.8). AI arms follow in Stage 3 | 2 |
| F-32 | “Race” comparison screen | P2 | NOT IMPLEMENTED | no accepted implementation evidence | Optional only after honest comparable metrics pass | 4 |
| F-33 | Non-overlapping money waterfall; P23-05 | SC-lite | PARTIAL | outcomes/evaluation UI exists | Define one exact denominator partition and prove bucket reconciliation | 4 |
| F-34 | Property-based invariant fuzzing | P1 | VERIFIED | 27 seeded stories mix failures, late success, retries, crashes, joins, refunds and people; every step checks the rules; `test_random_event_sequences_integration.py` | Keep in final regression | Done |
| F-35 | Controlled chaos panel | P2 | NOT IMPLEMENTED | failure tests exist; no isolated operator-facing chaos control | Must never touch provider-backed proof or real accounting | Future |
| F-36 | AI quality/adversarial evaluation | SC | BROKEN | **Stage 3:** 212 known messages in three languages, scores and safety counts for rules, single call and step by step (`MESSAGE-EVALUATION.md`, `test_message_evaluation.py`); one real model tried on ten of them (pilot 1): 8 of 10 usable answers, 0 safety violations, too few to judge quality. Second run, 40 new messages, criteria fixed before: single call F1 0.83, 31 of 40 exactly right, 0 safety violations, all criteria met; investigator missed two. AI-made labels; the protected evaluation is still missing. Earlier: live report selected no model: 20% truth/tool, 30% citations, 0% abstention | Deterministic diagnostics then one approved frozen live run meeting locked thresholds | 3 |
| F-37 | Reproducible results report | SC | PARTIAL | 23 November versioned-prompt report retained ten denominators, 37 starts and five retries, but local day token guard refused transport for the last two cases | Stage 2 simulation results rebuild from saved logs with `python -m app.simulation check`; the one-command report and page are task 2.8. AI report: thresholds failed; the ten-row report is not a complete provider evaluation; owner review required before another run | 2 |
| F-38 | Guided real Razorpay Test Mode Live Run | SC | PARTIAL | Payment Lab route/services/UI and provider verification code exist | Complete genuine failure→case→action→paid link→attributed outcome path absent | 5 |
| F-39 | Merchant Command Center | SC | PARTIAL | dashboard service/API and command-center UI compile and render | Current live-data, empty/error, responsive and protected-action evidence required | 4 |
| F-40 | Investigation Room | SC | PARTIAL | deep case page/evidence tabs are a substantial precursor | The backend of the receipt exists (section 33). Phase 22 alternatives, validation, receipt page, stale-state and accessibility gates remain | 4 |
| F-41 | Rail Radar UI | P1 | PARTIAL | intelligence route/panel and incident feed exist; the backend for it is ready (`docs/contracts.md`, section 31) | Show only observed/drill-labelled signals with fresh runtime proof | 4 |
| F-42 | Safety Controls UI | SC | PARTIAL | rulebook and Gate 1A worker counters are visible | Responsive/keyboard proof plus authorized persisted/audited edits remain | 4 |
| F-43 | Outcomes and waterfall UI | SC | PARTIAL | Outcome Ledger and evaluation dashboards exist | Correct attribution, denominator partition and drilldown proof remain | 4 |
| F-44 | Receipt verification UI | SC | PARTIAL | **Backend only:** read-only addresses for reviewer and shop, redacted, with the three answers; tests for foreign shops and for each change | P22-10 remains mandatory: the page itself and an isolated tamper demo required before release | 4 |
| F-45 | Verified provider-backed run replay | SC | NOT IMPLEMENTED | no accepted genuine completed-run replay evidence | Replay must be read-only, labelled and produce no new actions/metrics | 5 |
| F-46 | Protected lab/operator access | SC | PARTIAL | Gate 2 candidate adds signed reviewer sessions, same-origin checks, bounded login attempts and protected reads while retaining specialized mutation tokens | Hosted proxy validation, durable/distributed abuse control and production identity/tenant model remain | 5 |
| F-47 | Health, queues, correlation and redacted observability | SC | PARTIAL | public live/ready and protected workers/queues, supervised workers and Gate 1A metrics pass | End-to-end correlation, redaction, abuse signals and hosted operations evidence remain | 5 |
| F-48 | Clean-clone reproducibility | SC | PARTIAL | locked installs, controller and migration scripts reproduced locally | One-command empty-provider vs seeded-lab bootstrap from a fresh clone remains | 5 |
| F-49 | Protected hosted demo | P1 | NOT IMPLEMENTED | repository is local PowerShell processes plus Compose data services | Deployment/access decision, HTTPS webhook and protected operations required | 5 |
| F-50 | Submission documentation and video | SC | NOT IMPLEMENTED | audit docs exist, but README/video/evidence package are incomplete | Final README, architecture, evaluation, limitations, five-minute video and release gate | 6 |

## Required phase completion record

Copy this table into `WORK-LOG.md` for every phase:

| Field | Required value |
| --- | --- |
| Phase and requirement IDs | exact IDs |
| Baseline branch/commit | full commit |
| Changed files | complete list |
| Commands | exact commands, using PowerShell for owner-run steps |
| Backend result | pass/fail/skip counts and environment |
| Migration result | upgrade/check and database provenance |
| Frontend result | lint/build/E2E plus route/viewports |
| Security result | npm and Python audit findings/dispositions |
| Provider result | not run, or bounded sanitized evidence |
| Frontend evidence | screenshots/video/API-to-UI mapping |
| Limitations | explicit unresolved items |
| Git identity | author and committer |
| Decision | owner approved/rejected/deferred |
