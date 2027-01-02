# Appendix C. Code trace: pages and deployment

Raw working note of 2 January 2027: pages, missing pages, deployment. Written by a reading helper of Session C, kept as it came. Only a local folder path was taken out. Code: `main` at `873c38a`, read and not run. Where it differs from the report, the report is right; corrections stand in [`README.md`](../README.md).

---

Read-only audit of main 873c38a. I read code only and ran nothing. Paths are relative to the repository root. W = apps/web/src, API = apps/api/app.

# PART A: FRONTEND

**Shared plumbing**
- Server reads: W/lib/recovery-api.ts:571-654. Operator POSTs: W/lib/operator-proxy.ts:61.
- One global loading state (W/app/loading.tsx) and one global error state (W/app/error.tsx). /r has its own.
- `loadRecoveryDashboard` always calls summary, incidents (limit 5), cases and outcomes (recovery-api.ts:576-579). If any one fails, the whole page errors.
- Cases are capped at 100 with no paging. Outcome history stops at offset 10,000.

## Routes

"Wording only" = the test at safe-core.spec.ts:270 (an h1 is visible, no AI claims).

| Route | Shows / calls | States | Action | Browser test |
|---|---|---|---|---|
| / | Counters, 6 latest cases, attention list. Dashboard + /recovery/stops + ledger?entry=possible_double_payment (W/app/page.tsx:7-11) | empty yes; stops failure is shown | none | stop banner + wording |
| /access | Access-code form, POST /api/reviewer/session, rate limit in memory | error yes | login | seed.setup.ts, spec:190 |
| /cases | Search, filter, sort (case-explorer.tsx). Dashboard, limit 100 | empty yes | none | wording only |
| /cases/[id] | Purchase block + 4 tabs. /dashboard/cases/{id} and /{id}/purchase (page.tsx:264-267) | "unavailable" card, but it mixes "not found" with "API down" | contact permission, unconfirmed link, order decision | best covered, including 390 px |
| /evaluations | Static list of 9 scenarios, **no API call** (evaluation-dashboard.tsx:8-18) | n/a | links only | wording only |
| /intelligence | **Newest case only**, plus incidents (page.tsx:7-9) | empty yes | none | wording only |
| /outcomes | 4-5 totals, purchases behind each, outcome list, daily chart. Dashboard, outcomes, ledger | empty yes | filters only | totals, spec:156 |
| /payment-lab | Start form, live timeline. /payment-lab/runs, /runs/{id}, /replays/latest | error, retry and 30 s delay warning | start run, approve/reject, copy link | **wording only; no run, replay or approval test** |
| /r/[page] | Customer page. /pay-addresses/open and /report | error, unknown, waiting | pay | strong, 6+ tests (pay-page.spec.ts) |
| /reviews | Pending, expired, cancelled. /recovery/approvals three times (page.tsx:13-17) | empty + unavailable | approve/reject | approve (spec:54) and cancelled; **no reject test** |
| /safety-controls | Stops, static rule text, worker metrics. Stops, /health/workers, dashboard | "Unavailable" | stop / release | spec:247 |

**Hard-coded values**
- 9 scenarios (evaluation-dashboard.tsx:8-18) and 15 rules (safety-controls-panel.tsx:12-28), including times such as 10 min/1 h/6 h/24 h. They are not read from settings.
- ₹10,000 in the reviews text (reviews/page.tsx:35,47,53; human-review-queue.tsx:43) and in case-explorer.tsx:41, although the threshold is configurable.
- Lab amount ₹3,499 and default 10001 (payment-lab-launcher.tsx:53-54).
- Reviewer name is fixed: "merchant-reviewer" (review-decision-controls.tsx:14, operator-decision-form.tsx:32) and "payment-lab-demo-operator" (launcher:192).
- I found no invented money figures.

**Internal IDs shown**
- CASE-hex on /, /cases, /intelligence, /reviews, /outcomes and the case header (page.tsx:243). Section 7.4 asks for the shop's order reference.
- pay_/order_ IDs (purchase-safety.tsx:34-40), provider reference, hashes and resolver version on the case page.
- Only the purchase ledger uses `purchase_reference` (purchase-ledger.tsx).

**False or misleading wording**
- outcome-ledger.tsx:316-317 says "Payment link paid" for every recovered row; purchase-ledger.tsx says "Paid through our link". Both are wrong for a recovery on the original order (`RESUMED_ORDER`).
- purchase-safety.tsx:15-18 says "Paid by the customer without the recovery link" for the same case. That hides our own recovery.
- safety-controls-panel.tsx:57 says "Every claim links back to a case receipt". No receipt page exists.
- rail-intelligence-panel.tsx:24 says "not by Gemini". Stale; it appears only when an incident exists, so the wording test misses it.
- live-recovery-command.tsx:145 links to `/?liveCase=…#recovery-queue`. Nothing reads that parameter and no such anchor exists.
- README says the Command center shows worker health. It does not.
- The evaluations page shows **no old totals**. ACCEPTANCE-MATRIX:169 ("still shows the zero control baseline") is out of date.

## Backend without a page

**Confirmed by grep over W: no reference to any of these.**
- customer-messages list and resolve; promises and decision; noticed-stops and review; missed-stops; ai-modes; money-check
- outages and holds (the page uses the older /incidents); receipts and verification; two-futures
- abandoned-checkouts; late-payments and close; exceptions
- commercial-measurement; decision-report; approval-notices open/decide; health/queues

Also missing: case `/looks`, case `/decisions`, requesting an investigation (POST), controlled-batch evaluations, outage test drill, and the order-registration list.

- **Approval notice link: no page.** `approval_notice_page_url` exists only in config (API/core/config.py:307, 823; services/shop_side_jobs.py:53). A sent link would need a page that does not exist.
- **Case page:** the purchase view **is** rendered (page.tsx:245), with orders, contact, attempts, approvals and stop reasons. Looks and decisions are **not**. Stored investigations are rendered from case detail (page.tsx:104-127).

## Planned vs existing

**Section 7.4, eight pages**

| Planned | Status |
|---|---|
| Overview | partly: no extra money vs control group; "needs a person" covers approvals and double payments only |
| Purchases | partly: tabs, not one timeline; no diagnosis, option scores, receipt or agent questions |
| Exception desk | partly: approvals only; no messages, promises, late payments or exceptions; no brief |
| Money | partly: ledger yes; control group, interval, smallest effect and costs missing |
| Insights | partly: incidents only; no source-labelled outages, leak brief or value model |
| Controls and integration | partly: stop + static rules + worker metrics; no AI modes, budgets, limits or connection health |
| Demo | partly (see below) |
| Evidence | missing: still a static list, no saved results |

**Stage 4, five pages** (MASTER-ROADMAP:246): Demo partly, Cases partly, Reviews partly, Results partly (/outcomes), **Receipts missing**. The public `/receipt/{id}` of section 7.3 is also missing. On /r, the three buttons, free text and stop are missing; it offers only continue/pay/check again.

**Judge contract**

| Element | Status |
|---|---|
| Guided run | exists |
| Verified replay | partly: offered only inside an already started run (live-recovery-command.tsx:115, 145), not on the start screen; README says no saved run of today's version exists |
| Custom investigation | partly: amount and method only; no scenario, incident or availability check |
| Selected method opens first | missing: `payment_method_hint` is never passed to Checkout (launcher:259-268) |
| Contact prefill | partly: email only |
| 5-second countdown | missing: only server text (API/services/payment_lab_live_run_service.py:828) |
| Follow live | missing: it auto-scrolls on step change (:100-104), with no control |
| Completed steps collapse; newest live case pinned | missing |
| Timeout diagnostics | partly: worker health and delay warning |

**Phase 22**

| ID | Status |
|---|---|
| P22-01 deep link | exists |
| P22-02 provenance | partly: generic Test Mode label; the API's `evidence_kind` is not used |
| P22-03 backend timestamps | mostly; elapsed clocks tick in the browser from server timestamps |
| P22-04 expandable proof | partly |
| P22-05 alternatives | partly: shown if stored in the trace; no scores |
| P22-06 stale state | partly: cancelled approvals with changes, version check |
| P22-07 accessibility | partly: focus style, one reduced-motion block (globals.css:643, 1025); no tests; tabs have no arrow keys |
| P22-08 responsive | partly: only 390 px tested, not 1024/1440/1920 |
| P22-09 states | partly: see table |
| P22-10 receipt check | missing |

## Unmerged branch origin/backup/local-latest (5136b19, 22 Dec 2026)
- **investigation-evidence-panel.tsx:** each claim has clickable citations to the tool step that returned it; facts resolved per evidence ID; unanswered questions; warnings for uncited, abstained or incomplete results. **Main is partial** (page.tsx:104-127): only citation counts, no links, no unanswered questions, no uncited warning.
- **planner-result-summary.tsx:** rule-based vs AI plan, fallback reason, "saved result, no new AI call". **Main has an equivalent** through `decision_source` (page.tsx:92-97); only the "Started / saved result" sentence is missing.

# PART B: DEPLOYMENT AND OPERATIONS

**What one command starts**
- compose.yaml: PostgreSQL + Redis only.
- compose.yaml + compose.app.yaml: migrations, API, webhook entry, 9 workers in one process, web. Sample shop with `--profile shop`. Needs three env files and Test Mode keys first.
- compose.demo.yaml with demo/ports.env: whole product simulated, no keys, no way outside. A second command plays 9 stories; `down --volumes` resets.
- scripts/ReclaimRail-Local.ps1: Start/Stop/Status without app containers.

**CI jobs (ci.yml):** backend (summary gate), backend-code, backend-tests (7 parts), studies, browser, containers, demo (played three times), frontend. Not present: deployment, image publishing, dependency/secret/image scanning, Windows or macOS run. apps/sample-shop/check_readme.sh is not run in CI.

| Topic | Status |
|---|---|
| Hosting, HTTPS, public address, backups, log access, abuse limits | **missing**, stated in docs/operations/local-control-plane.md:239. Webhook needs a manual tunnel |
| Health | exists: /live, /ready, /workers, /queues. No page for queues, no alerts |
| Monitoring | missing: worker metrics in the heartbeat only; no Prometheus, OpenTelemetry or Sentry |
| Correlation IDs | missing as request/trace IDs (no middleware); only business IDs. docs/architecture.md section 11 claims correlation IDs and structured logs, but workers use plain-text `basicConfig` |
| Log redaction | no logging filter. Redaction covers customer messages, investigation evidence and Test Mode captures. httpx is not silenced, so INFO lines probably contain provider URLs with IDs (inferred, not observed) |
| Security headers | only on /r (W/proxy.ts:44-48); next.config.ts sets none |
| Login rate limit | in memory, trusts x-forwarded-for (session/route.ts:27-60); lost on restart |
| Sign-in | one shared access code; no user identity |

**Windows-only:** both scripts/*.ps1 (including the older data reset), ops/local-processes.json (`npm.cmd`), TEST-MODE-RUN.md, and most README/operations commands. Linux has the container path.

**README and submission**

| Item | Status |
|---|---|
| F-48 clean clone | mostly: demo and containers jobs prove it on Linux; matrix row 457 is out of date. No independent person has tried the shop (ONBOARDING-CHECK.md) |
| F-50 | partly: README is substantial; no video or final package |
| P23-07 environment check | partly: the start checks; no separate verify command |
| P23-08 reset/seed | exists for the simulated demo; the Windows reset is separate |
| P23-09 README/architecture | partly: both have mermaid diagrams, but docs/architecture.md still describes "Gemini Planner" and "The LLM proposes", against README and code |
| P23-10 | partly: limits in README "What is verified, and what is not" and ENGINEERING-EVIDENCE "What is missing"; trust boundaries in architecture section 7. **No threat model, no separate limitations document** |
| P23-11 pitch and backup | missing: video link is a placeholder; the simulated demo can serve as backup |
| P23-12 release gate | not done |

Also missing: LICENSE, SECURITY file, screenshots. apps/web/README.md is still the create-next-app template.

**Largest gaps, my ranking:** (1) receipt page, (2) desk for messages/promises/late payments; promises already need someone to look, (3) approval-link page, (4) evidence page with saved results, (5) replay on the start screen and a tested lab run, (6) original-order wording in the ledger, (7) hosting/HTTPS/backups, (8) threat model, video, outdated architecture.md.

No memory facts were used.
