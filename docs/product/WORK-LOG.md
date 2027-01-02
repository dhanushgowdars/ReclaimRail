# ReclaimRail work log

Append-only. Do not rewrite failed results to make a later run look clean. Record a new
entry explaining the correction.

## 31 October 2026 — repository reset audit

### Scope

- Read-only audit of the uploaded local snapshot and the public GitHub repository.
- No application code, dependency, runtime configuration, Git reference or provider state changed.
- No live Gemini request was executed.

### Repository evidence

- Public remote `main`: `19126456b37d21d1ead659762c5f92916f3a64e1`.
- Local base: same commit.
- Local branch: `phase-17b/live-investigator-closure`.
- Worktree: 26 changed paths; 19 staged, 12 unstaged, 3 untracked.
- Git identity: `Dhanush R S <dhanushrs981@gmail.com>`.
- GitHub open pull requests: none.
- GitHub checks for `1912645`: Backend quality and Frontend quality both succeeded on
  26 September 2026.
- Default branch: 159 commits, all with the required owner identity.
- Other remote branches: retain wrong-email and AI-authored historical commits; no cleanup performed.

### Commands and results

| Command | Result |
| --- | --- |
| archive path-safety and inventory check | 407 entries; 4,363,449 uncompressed bytes; zero unsafe paths |
| `git ls-remote --heads ...` | remote `main` matched the local base; stale local remote refs identified |
| `uv sync --locked --group dev` | passed |
| `uv run --frozen ruff format --check .` | 253 files already formatted |
| `uv run --frozen ruff check .` | passed |
| `uv run --frozen mypy app` | passed; 120 source files |
| `uv run --frozen pytest -q` | 738 passed, 12 skipped, 3 failed because no database URL was configured |
| `uv run --frozen alembic heads` | one head, `e7a1c2d3f417` |
| `npm ci --include=optional` | passed; 368 packages installed |
| `npm run lint` | passed |
| `npm run build` | passed; all current routes compiled |
| `npm audit --omit=dev` | failed: 1 critical and 2 high findings |
| project-site-packages `pip-audit` | failed: 10 known findings in 4 packages |
| secret-pattern scan of sanitized snapshot | no live-key pattern found; synthetic test identifiers only |
| archive-to-audit-tree integrity comparison | 368 original files checked; zero unexpected changes or missing files after restoring generated output |

The first `pip-audit` invocation audited the temporary audit tool environment rather than
the project and is not used as product evidence. It was corrected by auditing
`apps/api/.venv/lib/python3.11/site-packages`, which produced the recorded findings.

The Next.js production build regenerated `apps/web/next-env.d.ts`. That generated change
was restored byte-for-byte to the uploaded snapshot version after the build. The final
integrity comparison found changes only in the six requested audit documents.

### Backend test blockers

The failing tests were:

1. `test_runner_creates_incident_from_real_payment_history`;
2. `test_aggregates_first_outcome_without_late_authorization_rewrite`;
3. `test_failure_then_late_authorization_is_atomic_and_idempotent`.

All stopped at `RuntimeError: Database URL is not configured`. No assertion in their
business behavior ran. A Windows/Docker PostgreSQL rerun is required before closure.

### Live investigator evidence reviewed

Latest supplied report: `.runtime/phase17b-live-final-v3.json`.

- selected model: none;
- truth compatibility: 20%;
- tool selection: 20%;
- citation validity: 30%;
- abstention accuracy: 0%;
- provider failures: 60%;
- malformed output: 0%;
- failed safe: 70%;
- p95 latency: 34,523 ms.

Classification: Phase 17B is `BROKEN` for completion but its safety degradation is useful
evidence. No rerun was made.

### External documentation checks

- Razorpay's September student Buildathon round is complete; future Buildathons were
  publicly indicated but no new date was verified.
- No authoritative public list of every shortlisted or selected student was found. Public
  participant posts report 25,000+ submissions and a final intern cohort drawn from 16
  campuses, but those posts do not establish a complete roster or exact cohort size.
- Google currently lists `gemini-3.8-flash`, `gemini-3.6-flash` and
  `gemini-3.5-flash-lite` as available stable endpoints.
- Google documents `gemini-3.7-flash` as deprecated and transparently routed to
  `gemini-3.8-flash`, so it is not independent failover capacity.

Sources checked on 31 October 2026:

- `https://razorpay.com/buildathon/`
- `https://razorpay.com/ai-builders/`
- `https://in.linkedin.com/in/sumitpremi`
- `https://ai.google.dev/gemini-api/docs/models/gemini-3.7-flash`
- `https://ai.google.dev/gemini-api/docs/models/gemini-3.8-flash`

### Documentation changes from this audit

- added root `AGENTS.md`;
- added `docs/product/CURRENT-STATE.md`;
- added `docs/product/DECISIONS.md`;
- added `docs/product/ACCEPTANCE-MATRIX.md`;
- added `docs/product/WORK-LOG.md`;
- updated `docs/product/MASTER-EXECUTION-PLAN.md` with the audit reset and ordered gates.

### Remaining limitations

- The uploaded snapshot excluded `.env.example`; its staged diff was not inspected.
- No PostgreSQL/Redis runtime was available in the audit environment.
- No current browser screenshot, accessibility run or end-to-end judge recording was supplied.
- No live Razorpay or Gemini mutation/request was made.
- Documentation was prepared in the audit workspace; owner review is required before
  applying it to the Windows repository.

## 31 October 2026 — Gate 0 preservation checkpoint

The owner accepted the audit as a working baseline, not as a guarantee of correctness,
and authorized Gate 0 only. Application-code modification, commit, deletion and reset
remain prohibited until evidence is shown and the owner explicitly approves the next action.

Read-only preservation was created from the Windows repository:

- branch: `phase-17b/live-investigator-closure`;
- head: `19126456b37d21d1ead659762c5f92916f3a64e1`;
- Git identity: `Dhanush R S <dhanushrs981@gmail.com>`;
- staged paths: 19;
- unstaged paths: 12;
- paths present in both staged and unstaged states: 8;
- untracked paths: 3;
- complete local backup SHA-256:
  `333eb01e641f6ffcba543475cde44f2345e6281a411ddc5823704747b69e9285`;
- shareable report SHA-256:
  `81d412c215e62f3fbc9560c9b07f4e81f55c1ce5391aa4b7d204256e14ad1f2c`.

The complete backup contains separate staged, unstaged and combined binary patches,
exact staged-index files, working-tree files, untracked files, a Git bundle and hashes.
It remains only on the owner's machine and must not be uploaded because it includes the
staged `.env.example` version. The shareable report archive matched its expected hash and
contained no unsafe archive paths.

The `.env.example` diff adds six investigator model/retry/budget variables. No credential
variable name was added. A second local, value-free validation passed for all model-name,
numeric range and retry-order checks; `PotentialSecretVariableCount=0` and `Overall=PASS`.
No environment value was printed or uploaded. `BASE-02` is now `VERIFIED`.

With explicit owner approval, Git created a separate worktree and branch:

- worktree: `D:\NEW VOLUME\INTERNSHIP PREP\RAZORPAY\ReclaimRail-Audit-Reset`;
- branch: `audit/current-state-reset`;
- head: `19126456b37d21d1ead659762c5f92916f3a64e1`;
- changed paths: exactly the six audit documents;
- application paths changed: zero;
- `git diff --check`: passed;
- staged files, commits and pushes: none.

The original mixed Phase 17B worktree remains unchanged and frozen. `BASE-01` and
`BASE-02` are now `VERIFIED`. Gate 0 remains `PARTIAL` only until the owner reviews and
authorizes the documentation commit; application implementation is still unauthorized.

## 8 November 2026 — Gate 0 documentation commit authorization

The owner reviewed the final six-path evidence and authorized exactly one local,
documentation-only commit with message
`docs(audit): establish verified current-state baseline`.

Authorized commit scope:

- `AGENTS.md`;
- `docs/product/ACCEPTANCE-MATRIX.md`;
- `docs/product/CURRENT-STATE.md`;
- `docs/product/DECISIONS.md`;
- `docs/product/MASTER-EXECUTION-PLAN.md`;
- `docs/product/WORK-LOG.md`.

Required identity is `Dhanush R S <dhanushrs981@gmail.com>` for both author and committer.
The commit must contain zero application paths, leave a clean worktree and remain local;
push is not authorized. A successful commit satisfying those checks is the Gate 0
completion artifact. Gate 1 remains unauthorized pending a separate owner decision.

## 8 November 2026 — Gate 1 committed/runtime baseline reproduction

### Authorization and scope

The owner authorized Gate 1 baseline reproduction only. Application behavior changes,
feature implementation, commit, push, reset and deletion were not authorized. Work ran in:

- worktree: `D:\NEW VOLUME\INTERNSHIP PREP\RAZORPAY\ReclaimRail-Audit-Reset`;
- branch: `audit/current-state-reset`;
- head: `8dc1655cfae5ac3507e82d766e81b463cdf617dd`;
- author/committer identity: `Dhanush R S <dhanushrs981@gmail.com>`;
- isolated Compose project: `reclaimrail_gate1`.

The tracked worktree remained clean. Ignored local environment/dependency/runtime files were
created as required for reproduction. No environment value or credential was printed.

### Environment and dependency reproduction

Read-only preflight recorded Git, uv, Python, Node, npm and Docker versions; Docker was
running; required ports and existing original-project containers/volumes were inventoried;
no service, dependency or database was changed during preflight.

Three ignored environment files were prepared with fresh local credentials. Gemini shadow
runtime was disabled. Locked installs completed:

- backend: `uv sync --locked --group dev`, Python 3.11.8;
- frontend: CI-pinned npm 11.13.0 through `npx`, Next.js 16.3.5;
- `uv.lock` SHA-256:
  `00c9d2d556bcfc22d8b85b48f38565a112a97a67608b11f472222624f6b9e639`;
- `package-lock.json` SHA-256:
  `c96187c2a25c02927315727f6cd950ad55f46411ba5b5846a52ea98922794563`;
- both lockfiles unchanged.

The npm install reported 13 known findings across all installed dependencies: 8 moderate,
4 high and 1 critical. No `npm audit fix` or forced upgrade was run because Gate 1 did not
authorize dependency changes.

### Isolated infrastructure and migration evidence

PostgreSQL `17.11-alpine` started healthy at `127.0.0.1:55432`. Redis initially failed to
bind `56379`; Windows excluded the `56300-56399` range. An early diagnostic script also
failed because it rejected an empty line, and its replacement failed due an invalid Docker
format template. Those script failures are retained as evidence.

The port conflict was diagnosed directly with Windows port-exclusion output. Only ignored
environment values were changed to `16379`, and only the failed Gate 1 Redis container was
recreated. Redis then became healthy. Original `reclaimrail` containers and volumes were
not changed.

Fresh Alembic migration from base to the single head completed through
`e7a1c2d3f417`. A PowerShell 5.1 output-capture wrapper incorrectly raised
`NativeCommandError` on Alembic INFO output written to stderr. Direct commands then proved:

- `alembic current`: `e7a1c2d3f417 (head)`, exit 0;
- `alembic heads`: `e7a1c2d3f417 (head)`, exit 0;
- `alembic check`: `No new upgrade operations detected.`, exit 0;
- PostgreSQL connectivity: passed;
- Redis connectivity: passed.

The wrapper failure was tooling noise, not a migration failure. Future Windows commands
must not combine `$ErrorActionPreference = "Stop"` with redirected native stderr when the
tool legitimately logs INFO output there.

### Backend and frontend quality gates

| Gate | Result |
| --- | --- |
| Ruff format | passed; 249 files already formatted |
| Ruff lint | passed |
| strict mypy | passed; 119 source files |
| pytest | `686 passed, 1 skipped in 16.81s`; exit 0 |
| frontend ESLint | passed; exit 0 |
| Next.js production build | passed; exit 0 |

The one skip was
`tests\test_recovery_action_executor_integration.py:57`: known persisted execution-counter
integration race; provider idempotency is covered separately. This remains a recorded
limitation, not an unexplained skip.

The frontend build compiled `/`, `/cases`, `/cases/[caseId]`, `/evaluations`,
`/intelligence`, `/outcomes`, `/payment-lab`, `/reviews`, `/safety-controls` and its two
current API routes. There is no frontend unit or E2E test suite.

### Full controller startup and browser evidence

The first full startup timed out after 120 seconds. Logs showed four provider-facing
workers required a Razorpay key ID and secret. A value-free check proved the frozen original
worktree contained a Test Mode-looking key ID, key secret and webhook secret. The isolated
database still had zero recovery cases, actions, outcomes and approvals.

Only the existing Razorpay Test Mode key ID/secret were copied into the ignored Gate 1
backend environment without printing values. The isolated generated webhook secret was
retained. The tracked controller then reported:

- `ReclaimRail is ready`;
- API readiness: ready;
- 11/11 processes running;
- 8/8 workers healthy with zero consecutive failures;
- controller start exit 0;
- controller status exit 0.

Browser evidence showed the Payment Lab rendered at
`http://127.0.0.1:3000/payment-lab`. This proves a live compiled page and navigation shell,
not the required same-case recovery acceptance.

### Signed webhook and projection evidence

A locally signed controlled synthetic `payment.failed` payload was submitted to the local
webhook service with unique synthetic provider event, payment and order identifiers.

Results:

- first receipt: HTTP 202, `accepted`;
- exact replay: HTTP 200, `duplicate`;
- both receipts returned the same canonical event ID;
- canonical webhook count: one;
- delivery count: two;
- processing status: `processed`;
- payment transition: `unknown -> failed`, `applied`, reason `initialized`;
- transition evidence source: `verified_webhook`.

The evidence proves signature verification, durable idempotency and projection. It does
not prove a provider-emitted Razorpay Test Mode webhook. The payload provenance is
controlled synthetic and must remain labelled that way.

### Failed case gate and P0 reconciliation defect

The repository's existing case service was invoked only after projection. It correctly
refused to create a recovery case with `recovery_not_eligible`. A read-only diagnosis found:

- payment state `failed`, state version 1;
- recovery eligibility false;
- no recovery stop timestamp/reason;
- latest truth `manual_investigation_required`;
- diagnostic sample truth version 127;
- diagnostic sample evidence count 128;
- first two evidence rows: verified webhook failure and merchant-database failure;
- remaining sampled rows: authoritative reconciliation
  `provider.available=false` evidence.

Repository code and logs established `G1-P0-001`:

1. the Payment Lab recovery worker calls `reconcile_payment_truth_batch` whenever the
   Razorpay order provider is configured;
2. manual-investigation candidates are immediately selectable on every poll;
3. unavailable evidence uses a timestamp in `source_reference`, defeating idempotent
   insertion for equivalent failures;
4. every row reruns truth resolution and can append a new snapshot; and
5. the circuit counter is scoped to one batch, so a single repeatedly failing candidate
   never opens a durable circuit across batches.

Final log evidence contained 453 reconciliation batch lines and all 453 reported:

```text
checked=1 projected=0 unavailable=1 persistence_failures=0 circuit_opened=False
```

The typical interval was approximately 1.3 seconds. The earlier webhook command printed
`RazorpayApiCalled=False` because that command itself did not call Razorpay; that statement
was incomplete at system level. The enabled background worker made repeated Test Mode
provider-read attempts. This correction is intentionally retained.

No recovery case, action, approval, outcome, Payment Link or money-moving provider
execution occurred. Gemini shadow remained disabled and no live Gemini call/corpus ran.

### Containment and final state

The full tracked controller was stopped immediately after the amplification was confirmed.
All 11 application processes stopped successfully. PostgreSQL and Redis were left preserved
for audit evidence. Runtime status then reported no ReclaimRail process state, API readiness
unavailable and worker diagnostics unavailable. Git status remained clean.

### Gate 1 decision

Gate 1 is `BROKEN` because mandatory bounded reconciliation and same persisted-case frontend
proof failed. Passed sub-gates remain individually `VERIFIED`; they are not discarded.

No application code, tracked runtime configuration, branch, commit or Git reference was
changed. No commit or push was performed. The recommended next phase is the separately
approved Gate 1A remediation defined in the master plan and acceptance matrix.

## 17 November 2026 — Gate 1 documentation closure preparation

The six audit documents were refreshed from the owner's uploaded documentation-only ZIP.
This preparation records the 8 November evidence and creates the Gate 1A specification.
It does not authorize or implement Gate 1A, change application code, restart services,
alter the preserved database, commit or push. Owner review of the complete six-path diff is
required before applying or committing the documentation refresh.

## 17 November 2026 — Gate 1A bounded reconciliation candidate

### Authorization and repository state

The owner authorized Gate 1A only after the Gate 1 documentation commit. The worktree was:

- `D:\NEW VOLUME\INTERNSHIP PREP\RAZORPAY\ReclaimRail-Audit-Reset`;
- branch `audit/current-state-reset`;
- parent `8703bfbd9a3b36dcf4a1af74a1bb04ea76311f5d`;
- identity `Dhanush R S <dhanushrs981@gmail.com>`;
- 15 changed application/test/frontend paths;
- zero staged files, commits or pushes.

No live Gemini call, live Razorpay verification, provider mutation or money movement was
authorized or performed.

### Changed application/test/frontend paths

1. `apps/api/.env.example`
2. `apps/api/app/core/config.py`
3. `apps/api/app/db/models/__init__.py`
4. `apps/api/app/db/models/payment_truth.py`
5. `apps/api/app/services/payment_truth_reconciliation.py`
6. `apps/api/app/workers/payment_lab_recovery_worker.py`
7. `apps/api/migrations/versions/f8c1b2d3e4a5_add_truth_reconciliation_control.py`
8. `apps/api/tests/test_payment_lab_recovery_worker.py`
9. `apps/api/tests/test_payment_truth_reconciliation.py`
10. `apps/api/tests/test_payment_truth_reconciliation_control_integration.py`
11. `apps/api/tests/test_worker_supervision_config.py`
12. `apps/web/src/app/safety-controls/page.tsx`
13. `apps/web/src/components/operations-page.tsx`
14. `apps/web/src/components/safety-controls-panel.tsx`
15. `apps/web/src/lib/recovery-api.ts`

The candidate adds durable per-attempt reconciliation state, persisted cooldown/backoff,
retry budget, circuit/exhaustion state, stable unavailable-evidence identity, synthetic
provider blocking, restart-safe worker metrics and a Safety Controls representation.

### Deterministic commands and results

The guarded Windows validation ran these commands from `apps/api` or `apps/web` as
applicable:

| Command | Result |
| --- | --- |
| `uv run --frozen alembic upgrade head` | passed |
| `uv run --frozen alembic current` | `f8c1b2d3e4a5 (head)` |
| `uv run --frozen alembic heads` | `f8c1b2d3e4a5 (head)` |
| `uv run --frozen alembic check` | passed; no new upgrade operations |
| `uv run --frozen ruff format --check .` | passed; 251 files already formatted |
| `uv run --frozen ruff check .` | passed |
| `uv run --frozen mypy app` | passed; 119 source files |
| focused Gate 1A pytest selection | `22 passed in 2.55s` |
| `uv run --frozen pytest -q` | `698 passed, 1 skipped in 13.69s` |
| `npm run lint` | passed |
| `npm run build` | passed; Next.js 16.3.5 routes compiled |

The one skip remains the known persisted execution-counter integration race recorded in
Gate 1. No new skip was introduced by Gate 1A.

An earlier focused run produced `21 passed, 1 failed`: the provider-recovery test projected
fresh failed truth but did not restore `recovery_eligible`. The correction added the
provider event entity expected by canonical processing and required the reconciliation
path to confirm processor disposition before reporting projection. The next focused and
complete runs passed. The failed run remains part of the audit trail.

### Controlled runtime evidence

The owner ran:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass `
  -File "$env:USERPROFILE\Downloads\ReclaimRail-Gate1A-Runtime-Evidence-20261117\Run-ReclaimRail-Gate1A-Runtime-Evidence.ps1"
```

The final run used a fresh database
`reclaimrail_gate1a_runtime_20261117153137`, isolated Redis logical DB 15, and migrated from
base through `f8c1b2d3e4a5`. It started only the API, web and target Payment Lab recovery
worker. Results:

- API ready and target worker healthy;
- repeated attempt inside the open circuit made zero provider calls;
- circuit scenario evidence/truth counts remained 3/3 before and after the blocked repeat;
- three scheduled unavailable calls opened the persisted circuit;
- worker restart made zero unexpected provider calls;
- synthetic path recorded one block and zero provider calls;
- expired unavailable evidence was superseded by fresh deterministic provider-stub failed
  evidence, restoring `recovery_eligible=true`;
- worker metrics exposed calls, unavailable results, two cooling controls, one open circuit,
  one exhausted control and one synthetic block;
- temporary processes stopped; runtime changed zero application files.

Controlled case `a809f8fc-7b5a-43b4-943f-f6addeb8cc21` rendered ₹3,499 INR, failed state,
open recovery eligibility and no active link. Stored truth was ordered newest first:
version 2 `payment_failed` after version 1 `manual_investigation_required`. The audit chain
was valid.

The first runtime wrapper failed before startup with `ModuleNotFoundError: app` because its
external harness did not set the API import path. After that wrapper was corrected, a
second run failed its evidence assertion because the verifier selected the oldest truth
record instead of the newest. Neither was an application failure; both wrapper failures
and their preserved logs remain recorded. The third run passed.

Final shareable evidence archive:

- file: `ReclaimRail-Gate1A-Runtime-Evidence-20261117-153137-shareable.zip`;
- SHA-256: `1cd41edd8e5929df24f51e211f560ad0703bc2c5a852fe1b39bc80b1f2830027`;
- screenshot commands: `CAPTURE_SAFETY-1024X1400`, `CAPTURE_SAFETY-1440X1800`,
  `CAPTURE_SAFETY-1920X2200`, `CAPTURE_CASE-1440X2200`; all exited 0.

### Frontend evidence review

The Safety Controls page visibly documents that provider reconciliation is bounded and
shows live worker values. Automated browser assertions found all six Gate 1A metrics in the
DOM. Manual inspection found limitations that keep the browser gate `PARTIAL`:

- at 1024px the navigation and right-side policy-table content are clipped;
- at 1920px the first reconciliation columns are legible, while open-circuit, exhausted
  and synthetic-block columns require horizontal scrolling and are not in the static image;
- the 1440px case header clearly shows the same failed ₹3,499 case, but lower evidence cards
  are washed out in the capture;
- no keyboard, focus-order, contrast or automated frontend behavior test was run.

### Decision and remaining limitations

Requirements G1A-01 through G1A-07 are `VERIFIED`. G1A-08 and Gate 1A overall are
`PARTIAL` because the full tracked 11-process controller, clean responsive browser proof
and provider-emitted Test Mode provenance remain absent. No live provider call is required
to prove the already-closed amplification defect; any bounded read-only verification needs
separate owner approval.

The next allowed work is Gate 1A closure only: owner review, responsive evidence correction,
full-controller rerun, exact staged-diff verification and one owner-authorized local commit.
Gate 2, Phase 17B and new feature work remain unauthorized.

## 18 November 2026 — unified roadmap reconciliation draft

### Authorization and scope

The owner supplied `ReclaimRail_Unified_Master_Roadmap_2026-11-17.md` and authorized a
documentation reconciliation without losing existing work or beginning Gate 2, Phase 18
or unrelated implementation. The six audit documents remain authoritative for repository
state. No application behavior, database contents, Git index, commit, branch, remote or
provider state is changed by this reconciliation draft.

### Preflight stop and preservation

The Gate 1A closure runner stopped at its first changed-path guard:

```text
Initial changed-path verification failed. Expected 21, found 22.
```

The runner stopped before installing its two frontend corrections or starting validation.
The guard was not weakened. The additional path remains preserved and is classified
`NEEDS INSPECTION` until exact `git status --short` output identifies it. A read-only
branch/HEAD/identity/status command was requested; no environment value is printed.

### Roadmap conflicts resolved in the draft

1. The proposal's `19 passed, 2 failed` snapshot is superseded by the append-only Gate 1A
   record: intermediate `21 passed, 1 failed`, then focused `22 passed`, full backend
   `698 passed, 1 skipped`.
2. M0–M8 are retained as priority/crosswalk views only. They do not replace the established
   Gate 1A → Gate 2 → Phase 17B → Phases 18–23 order.
3. The F-01 to F-50 catalogue is mapped to existing phases, code/tests and current evidence;
   appearance in the catalogue is not proof that a feature is missing or complete.
4. Stale-approval prevention and durable provider intent/reconciliation remain mandatory
   selection-critical safety requirements.
5. Provider-backed Test Mode, replay and controlled synthetic cohorts remain separate.
6. Account-specific Razorpay capability verification is moved early, but no provider call
   or mutation is authorized by the roadmap integration itself.
7. Submission-critical safety, one provider-backed journey, honest AI evidence and
   reproducibility take priority over optional P1/P2 polish.

### Documentation draft

- adds `docs/product/UNIFIED-MASTER-ROADMAP.md` as `DRAFT — RECONCILED, NOT LOCKED`;
- updates `AGENTS.md` with document authority, read order and `NEEDS INSPECTION`;
- references the unified blueprint from `MASTER-EXECUTION-PLAN.md` without replacing its
  historical requirements or active work order;
- adds the evidence-mapped F-01 to F-50 ledger to `ACCEPTANCE-MATRIX.md`;
- records the stale test snapshot, 22-path blocker and exact Gate 1A remainder in
  `CURRENT-STATE.md`;
- records proposed roadmap decisions separately from locked decisions in `DECISIONS.md`;
- appends this entry without rewriting earlier failures.

The draft is not installed, staged, committed, pushed or locked. Final hashes and an
installation package must wait until the unexpected local path is identified and the
draft is checked against the exact current repository documents.

## 18 November 2026 — exact 22-path inventory and frontend revalidation

The owner supplied the complete read-only Git status for branch
`audit/current-state-reset` at `8703bfbd9a3b36dcf4a1af74a1bb04ea76311f5d`.
The previously unexpected twenty-second path is
`apps/web/src/app/globals.css`. Its diff contains a bounded responsive Safety Controls
containment grid, responsive navigation changes and disabled case-tab entrance animation;
`git diff --check` passed. The worktree contains 16 application/test/frontend paths and
six audit documents, with zero staged paths.

Fresh frontend validation on the exact 22-path worktree reported:

- ESLint exit `0`;
- Next.js 16.3.5 production build exit `0`;
- TypeScript and all recorded application routes compiled;
- Git diff check exit `0`;
- staged count `0`; and
- changed-path count `22`.

This resolves the changed-path identity and frontend compilation questions. Gate 1A
remains `PARTIAL` pending inspected responsive evidence, full tracked-controller evidence,
authority-document finalization and owner-reviewed commit closure. No application file,
Git index entry, commit or remote reference was changed by this documentation update.

### Fresh full-controller reproduction

The owner then created fresh database
`reclaimrail_gate1a_controller_20261118152748`, isolated Redis logical database 14 and
applied every migration from base through `f8c1b2d3e4a5 (head)`. The tracked local
controller started the API, webhook receiver, eight workers and web application: all 11
processes reported running, API readiness was `ready`, and workers reported `8/8 healthy`
with zero consecutive failures. The worktree remained at 22 changed paths with zero staged
files. Live Gemini and Razorpay mutation were not authorized. Gate 1A now remains partial
only for sustained/bounded log confirmation, inspected responsive browser proof,
authority-document finalization and owner-reviewed commit closure.

### Responsive archive inspection

The owner supplied `ReclaimRail-Gate1A-Responsive-Evidence-20261118-153152-shareable.zip`
with SHA-256 `d6437133b1604432f67aaa5cc96bdc9928c2ab1395eb70347ffaf46bea8bebac`.
It contains six valid PNGs at the declared 1024×1400, 1440×1800 and 1920×2200 sizes.
Visual inspection established:

- the new 1024 navigation grid no longer clips the Evidence Lab item;
- Safety Controls renders cleanly at 1440 and 1920;
- Cases empty state is readable without horizontal clipping at all three widths;
- the 1024 Safety Controls policy-rulebook table still clips the rightmost column; and
- the fresh controller database contains zero cases, so these screenshots do not prove
  the populated case-detail washout is fixed.

The earlier controlled-runtime archive was independently rechecked at SHA-256
`1cd41edd8e5929df24f51e211f560ad0703bc2c5a852fe1b39bc80b1f2830027`.
Its deterministic case JSON proves `payment_failed`, recovery eligibility, stable evidence
counts and zero provider calls after restart, but its populated case screenshot visibly
washes out the lower evidence panels. Gate 1A remains `PARTIAL`; no responsive completion
or commit claim is authorized from these archives.

## 18 November 2026 — final Gate 1A runtime and visual evidence

The owner supplied
`ReclaimRail-Gate1A-Runtime-Evidence-20261118-155209-shareable.zip`, SHA-256
`4af876f59b72da82aa330a0848ac9d29ab8c5175b9325802ca6d09ea92987f71`.
The archive contains 27 shareable files: API/worker JSON, the controlled-runtime report,
provider-truthful case JSON, logs and four screenshots. Independent inspection confirmed:

- fresh database `reclaimrail_gate1a_runtime_20261118155209` migrated through
  `f8c1b2d3e4a5`;
- API ready and `payment_lab_recovery` healthy;
- evidence and truth counts remained `3/3` across the blocked repeat;
- repeat inside the open circuit made zero provider calls;
- restart made zero unexpected provider calls;
- persisted cooling count `2`, open circuits `1`, exhausted count `1` and synthetic
  blocks `1` were visible;
- synthetic input made zero provider calls;
- expired unavailable evidence was superseded by deterministic provider `payment_failed`
  truth with recovery eligibility restored;
- case `e3aefb14-8df5-4d93-a803-5750f78429e5` exposed failed/eligible truth and cited
  evidence in the frontend;
- screenshots are valid at Safety Controls 1024×1400, 1440×1800, 1920×2200 and populated
  case 1440×2200;
- manual visual review found the 1024 navigation and rulebook columns readable and the
  populated case evidence fully legible without the earlier animation washout;
- no traceback, critical, unhandled or worker-failed finding appeared in the archive;
- no live Razorpay call, provider mutation or live Gemini call occurred; and
- the runtime changed zero application files, staged zero files, created no commit and
  performed no push.

Together with the previously recorded focused `22 passed`, complete backend `698 passed,
1 skipped`, Ruff/mypy, frontend lint/build, migration/autogenerate checks and fresh full
11-process controller with 8/8 healthy workers, G1A-01 through G1A-08 are `VERIFIED`.
Gate 1A remains administratively `PARTIAL` only until authority-document review and one
owner-authorized local commit. Provider-emitted Test Mode provenance is not deleted: it is
deferred explicitly to the bounded provider-backed journey and remains `PARTIAL` under
Gate 1/F-38.

## 18 November 2026 — unified roadmap approved and documentation installed

The owner approved the reconciled roadmap and authorized documentation-only installation,
with explicit instructions not to stage, commit or push. The guarded installer verified:

- branch `audit/current-state-reset` at
  `8703bfbd9a3b36dcf4a1af74a1bb04ea76311f5d`;
- Git identity `Dhanush R S <dhanushrs981@gmail.com>`;
- all 16 Gate 1A application/test/frontend paths preserved;
- six existing audit documents updated;
- `docs/product/UNIFIED-MASTER-ROADMAP.md` created;
- zero staged files, commits or pushes; and
- no application-code change by the installer.

The resulting worktree has 23 changed paths: 16 application/test/frontend paths and seven
documentation paths. The roadmap is now formally locked through DEC-021–DEC-027. This lock
does not claim that F-01–F-50 are complete; their evidence classifications remain governed
by the acceptance matrix. Gate 1A remains administratively open until the exact staged diff
and required identity are shown and the owner separately authorizes one local commit.

## 18 November 2026 — Gate 1A local commit authorized

The owner explicitly authorized staging and committing exactly the 23 reviewed Gate 1A
paths as one local commit, required identity
`Dhanush R S <dhanushrs981@gmail.com>`, no push, and a mandatory stop after commit
verification. The approved commit message is:

`fix(reconciliation): persist bounded payment truth retries`

The commit contains 16 application/test/frontend paths and seven documentation paths.
Successful pre-commit checks require the parent
`8703bfbd9a3b36dcf4a1af74a1bb04ea76311f5d`, exact file hashes, exact staged paths,
`git diff --cached --check`, required author/committer identity and zero unstaged/untracked
remainder. The resulting commit hash is recorded by Git and the post-commit terminal
evidence rather than embedded in the commit itself. No push is authorized.

## 18 November 2026 — Gate 2 dependency/access-control candidate

The owner authorized Gate 2 implementation on separate branch
`gate2/dependency-access-control` from commit
`1b26642258ed9e5d3c3b4249d8dc2004050276c9`, targeting controlled reviewer-demo access.
The authorization prohibited staging, committing, pushing, merging, deployment and live
Gemini/Razorpay calls. Those prohibitions were preserved.

Implemented scope:

- upgraded and locked the vulnerable Python transitive packages and supported Next.js
  patch line without broad force-upgrades;
- added a fail-closed reviewer token to 10 operational backend reads while retaining
  public liveness/readiness and existing webhook/lab/operator controls;
- added a signed, expiring, HttpOnly, SameSite=Strict reviewer browser session;
- removed reviewer code storage/forwarding from browser state;
- required same-origin requests for Payment Lab and approval mutations;
- added bounded request size and per-client/global in-memory login throttles;
- added the visible access gate and reviewer logout control; and
- updated the local PowerShell controller to authenticate worker diagnostics without
  printing the token.

Validation performed on the exact uncommitted candidate:

| Check | Result |
| --- | --- |
| Backend Ruff format/lint | passed; 227 application/test files formatted and all checks clean |
| Backend strict mypy | passed; 120 source files |
| Reviewer/access focused tests | `52 passed` |
| Non-PostgreSQL backend regression | `703 passed, 16 skipped` |
| PostgreSQL integration | not run in this Linux environment; Docker command unavailable; three integration files remain for Windows |
| Alembic graph | one head, `f8c1b2d3e4a5` |
| Frontend lint | passed |
| Frontend production build | passed on Next.js 16.4.6; access/session routes and Proxy compiled |
| Python runtime audit | zero known vulnerabilities |
| Python complete audit | zero known vulnerabilities |
| npm production audit | zero vulnerabilities |
| npm complete audit | 14 high findings, all one unpatched dev-only `picomatch` advisory chain; no non-breaking fix available |
| HTTP denial/session proof | unauthenticated page `307` to `/access`; unauthenticated API `401`; missing origin `403`; wrong code `401`; valid code `200`; HttpOnly/Strict cookie; authenticated page `200`; mutation without origin `403`; logout `200` |
| Manual browser proof | protected Payment Lab opened only after access; logout visible at 1050px and returned to `/access` |
| Git safety | parent unchanged, zero staged files, zero commits/pushes/merges/deployments |
| Provider use | no Gemini or Razorpay request or mutation |

The complete npm finding is not silently accepted. npm recommends
`npm audit fix --force`, which would install a breaking `eslint-config-next@14.2.35`
downgrade; that command was not run. Gate 2 remains `PARTIAL` pending owner disposition of
the dev-only advisory and an exact Windows/PostgreSQL integration, migration/controller
smoke and final audit rerun. No Phase 17B work began.

## 18 November 2026 — Gate 2 final Windows/PostgreSQL validation

### Authorization and preserved boundary

The owner authorized final Gate 2 Windows/PostgreSQL validation only. Staging, committing,
pushing, merging, deployment, Phase 17B and live Gemini/Razorpay calls remained prohibited.
The exact branch was `gate2/dependency-access-control` at parent
`1b26642258ed9e5d3c3b4249d8dc2004050276c9`, with required identity
`Dhanush R S <dhanushrs981@gmail.com>`, 46 approved changed paths and zero staged files.

### Deterministic and security results

The first complete Windows run validated the expensive gates before its controller wrapper
was interrupted:

| Check | Final result |
| --- | --- |
| PostgreSQL-focused integration | `3 passed` |
| Complete backend suite | `721 passed, 1 skipped` |
| Ruff format/lint | passed |
| Strict mypy | passed for 120 source files |
| Frontend lint/build | passed; Next.js access/session routes and Proxy compiled |
| Python runtime audit | zero known vulnerabilities |
| Python complete audit | zero known vulnerabilities |
| npm production audit | zero vulnerabilities |
| npm complete audit | one unpatched dev-only `picomatch` advisory represented as 14 transitive high findings |

The owner approved the recommended bounded disposition in `DEC-029`: accept the advisory
only for the lint/build development chain while production/runtime audits remain clean; do
not run the breaking `npm audit fix --force`; reassess when a compatible upstream fix is
available and before hosted/public deployment or Phase 21 closure.

### Validation-harness failures retained honestly

The application did not cause the interrupted validation attempts:

1. the initial wrapper used Windows `Start-Process -Wait`, which waited on the long-running
   controller process tree after successful startup;
2. the first continuation removed process-tree waiting but redirected output through pipes
   inherited by the long-running children, so the output reader did not complete;
3. the next attempt correctly returned from the controller command but detected tracked
   processes left by the interrupted continuation and failed closed rather than starting
   duplicates; and
4. after an explicit controller stop, the corrected continuation inherited console output,
   reused the already validated expensive evidence and completed the runtime gate.

Each interrupted attempt restored environment files. Tracked application paths, the Git
index, commits and remotes were unchanged. These were harness defects and are not counted
as passing application evidence.

### Final controlled runtime evidence

The successful continuation used fresh database
`reclaimrail_gate2_runtime_resume_20261118191824` and isolated Redis logical database 11.
Base-to-`f8c1b2d3e4a5` migration passed. The database contained zero payment-attempt,
recovery-case or recovery-action provider-work candidates before controller start.

The complete local controller then started the API, webhook server, web application and all
eight supervised workers. API readiness passed and workers were 8/8 healthy. Runtime HTTP
assertions passed for:

- public `/health/live` and `/health/ready`;
- unauthenticated denial and authenticated access for worker diagnostics;
- unauthenticated Payment Lab redirect to the access gate;
- unauthenticated frontend API denial;
- reviewer-code exchange for a signed `HttpOnly`, `SameSite=Strict` session;
- authenticated Payment Lab access; and
- reviewer logout.

Recent runtime logs contained zero `api.razorpay.com` or Gemini provider-network findings
and zero traceback/critical/unhandled/worker-failed findings. No Razorpay mutation, live
Razorpay request or live Gemini request was made. The controller stopped all 11 processes.
Environment values were not printed.

Final evidence archive:

- path:
  `D:\NEW VOLUME\INTERNSHIP PREP\RAZORPAY\ReclaimRail-Gate2-Runtime-Continuation-20261118-191824-shareable.zip`;
- SHA-256:
  `fea6daa02efa9cb202a5906b9f463e002caab4d1353b26d698a100b0462227e7`.

### Gate decision and next permitted action

G2-01 through G2-10 are technically `VERIFIED` for the controlled single-merchant reviewer
scope. Hosted identity/tenant enforcement, durable distributed abuse controls and public
proxy validation remain later deployment/Phase 21 requirements and were not silently
claimed or removed.

The 46-path candidate remains uncommitted and the overall work order remains `PARTIAL`
until the owner reviews this documentation reconciliation and separately authorizes the
exact local commit. Zero files were staged; zero commits, pushes, merges or deployments
were performed. Phase 17B did not begin.

## 18 November 2026 — Gate 2 closure documentation reconciliation

The owner authorized documentation reconciliation only after reviewing the final validation
output and shareable archive. This update records `DEC-029` and `DEC-030`, refreshes Gate 2
acceptance rows and preserves the distinction between technical verification and an
uncommitted branch. It modifies only the six authority documents already present in the
46-path candidate. It does not stage, commit, push, merge, deploy or begin Phase 17B.

Next action: present the exact six-document diff and full 46-path status for owner review.
Only a later explicit authorization may stage and commit Gate 2.

## 19 November 2026 — Gate 2 commit and remote closure verified

The owner separately authorized and completed the Gate 2 commit and push after the
pre-commit documentation review. Repository evidence records:

- authoritative branch: `gate2/dependency-access-control`;
- verified closure commit:
  `652e440495ff0d3a9b8c07baa65a24ae2ed2f023`;
- parent: `1b26642258ed9e5d3c3b4249d8dc2004050276c9`;
- commit message: `fix(security): add controlled reviewer demo access`;
- author and committer: `Dhanush R S <dhanushrs981@gmail.com>`;
- committed paths: exactly 46, comprising 40 application/test/configuration paths and the
  six authority documents;
- post-commit and post-push worktree: clean;
- push: successful, without force;
- remote verification: local and remote commit hashes matched, with the branch zero ahead
  and zero behind;
- upstream: tracking configured for `origin/gate2/dependency-access-control`;
- pull request, merge and deployment: none; and
- Phase 17B activity: none.

Gate 2 is therefore `VERIFIED` and `CLOSED`. The bounded `picomatch` disposition in
`DEC-029` remains in force and expires before hosted/public deployment or Phase 21 closure.
This post-commit documentation closure changes only the six authority documents. It does
not modify application behavior, rerun accepted Gate 2 evidence, call Gemini or Razorpay,
or authorize Phase 17B. The next possible work order is Phase 17B read-only diagnosis, but
it requires a separate owner decision after this exact documentation diff is reviewed,
committed and pushed through separate approvals.

## 20 November 2026 — Phase 17B configured-model preflight and corpus-contract remediation

The owner authorized bounded Phase 17B Gemini diagnostics. The first two explicit
`gemini-3.8-flash` preflights returned sanitized `503 UNAVAILABLE` evidence; a replacement
key did not alter that provider-boundary result. The owner then directed the configured
`gemini-3.6-flash` route. Its single Generate Content preflight passed with `minimal`
thinking: one SDK attempt, zero retries, 512 maximum output tokens, 120-second timeout,
automatic function execution and continuation disabled, and a forced read-only
`get_truth_snapshot` selection. The returned function was never executed. No Razorpay call
occurred. Ignored local report:
`.runtime/phase17b/preflight-gemini-3.6-flash-generate-content-configured-20261120.json`.

The owner next authorized exactly one frozen v1 corpus pass with `gemini-3.6-flash`,
`minimal` thinking and a 90-request ceiling. A direct-file launch stopped locally before
Gemini because the runner did not add the API root to `sys.path`; module-mode invocation
then performed the one authorized run. It made ten provider requests, one for each scenario,
and stored ignored sanitized evidence at
`.runtime/phase17b/benchmark-gemini-3.6-flash-corpus-v1-20261120.json`. Thresholds failed:
truth-compatible/tool-selection/citation rates were 0%, provider-failure rate was 100%, and
the report recorded six provider rejections plus two quota-exhausted scenarios without raw
provider text, prompts or secrets.

Deterministic analysis found the candidate corpus contract defect: v1 case IDs such as
`case-01` cannot satisfy the UUID-only read-only tool schema; the preflight used a valid
UUID and passed. v1 and its checksum/report remain unchanged as failure evidence. The
candidate now adds frozen `corpus-v2.json` with UUID case IDs, a matching checksum, local
UUID validation before a provider call, corpus-ID propagation, safe per-scenario provider
diagnostics and a direct-script bootstrap fix. No live v2 run was made.

Focused local validation after the remediation:

| Check | Result |
| --- | --- |
| Ruff format/check | passed |
| Strict mypy, Phase 17B modules | passed; 3 source files |
| Focused Phase 17B deterministic suite | `81 passed in 2.56s` |
| Direct runner bootstrap (`--help`) | passed; no network call |

One separately authorized `gemini-3.6-flash` v2 corpus run then completed within its
90-request ceiling. It made ten calls, one per scenario, and failed before tool selection:
eight sanitized `400 INVALID_ARGUMENT` provider rejections and two `429 RESOURCE_EXHAUSTED`
quota failures. Truth-compatible, required-tool-selection and citation rates were all 0%.
The ignored evidence is
`.runtime/phase17b/benchmark-gemini-3.6-flash-corpus-v2-20261120.json`. The UUID corpus
repair was necessary but did not resolve the full multi-function request contract.

Phase 17B remains `BROKEN`. Do not rerun either corpus. The next work is an offline,
deterministic reduction of the full Gemini request shape and tests for the accepted shape;
any subsequent provider request requires a separate owner authorization. No staging, commit,
push, merge, deployment or Razorpay call occurred.

The offline remediation now reduces every Gemini function declaration to the portable schema
subset `type`, `properties`, `required`, `items` and `enum`, stripping Pydantic-only
presentation/validation metadata while retaining backend UUID and strict argument checks.
Focused Ruff format/check, strict mypy and the Phase 17B deterministic selection pass with
`82 passed in 2.73s`. No provider call followed this correction. The next provider gate is
one separately authorized full-declaration preflight using a valid UUID—not another corpus.

That full-declaration preflight subsequently made exactly one Generate Content request with
all eleven read-only tools and two terminal response contracts. It executed no function and
made no Razorpay call, but timed out at 120.859 seconds without a usable model response.
Ignored sanitized evidence:
`.runtime/phase17b/preflight-gemini-3.6-flash-full-declarations-v2-20261120.json`.
No retry is authorized. The next work is offline request-shape and latency reduction before
any further provider request.

## 21 November 2026 — Phase 17B Groq external-blocker hardening

The owner-authorized Groq corpus-v2 run stopped fail-closed after `3` starts, `2` responses
and `1` indeterminate transport request; retries were `0`. The preserved checkpoint is
`.runtime/phase17b/.groq-corpus-v2-20261121-authorized.checkpoint.json` with SHA-256
`38677f99f60ce24be419b9dcf479dd36b543deff9ba592b6afd90c959eda75de`. No final report,
selection claim or corpus rerun is authorized. Live budget is `26/150`.

The benchmark checkpoint now persists only sanitized request-boundary receipts before an SDK
call and after a response, exception, scenario and terminal transition. Receipts contain
timestamps, configured timeout, elapsed time, reconciled counters, safe failure boundary and
classification, plus allowlisted token/quota metadata; they never retain prompts, observations,
raw responses, headers, opaque IDs, authorization data or secrets. Phase 17B remains `PARTIAL`.

Draft owner decision (not assumed): authorize Phase 18 deterministic implementation while
retaining Phase 17B as a release/submission blocker until a separately authorized live model
selection run completes with its locked thresholds.

The owner subsequently approved that bounded Phase 18 decision in `DEC-032`. It authorizes no
Phase 18 implementation yet: the current task is limited to presenting the exact Phase 17B
partial-checkpoint commit scope for separate path/message approval.

## 21 November 2026 — Phase 17B changed-condition Groq revalidation reconciliation

The owner authorized one changed-condition corpus revalidation after more than four hours,
cleared rolling provider windows, an operational public provider status and hardened
per-request receipts. Preflight passed and the focused wrapper/governor suite reported
`15 passed`. The maximum schedule was 31 request starts with zero retries.

The revalidation used `groq / openai/gpt-oss-120b` and stopped fail-closed without creating
a final report. It completed 3 scenarios and recorded 15 request starts, 14 responses, 1
indeterminate request, 15 SDK attempts, 0 retries and 0 application-tool executions. Confirmed
usage was 32,746 input tokens and 2,072 output tokens; the last confirmed
`request_remaining` was 986.

The preserved checkpoint is
`.runtime/phase17b/.groq-corpus-v2-20261121-revalidation.checkpoint.json`, size 5,124 bytes,
SHA-256 `ce227ad68b163d51705f19bc05639a6ebd9721fe4123a194d10f393efe527d28`.
Request 15 was governor-admitted and failed at `provider_boundary` after 1,375 ms against a
configured 60.0-second timeout. Its sanitized classification is `provider_rejected`. The
checkpoint retains no HTTP status, provider code, provider failure kind, timeout result or
quota-rejection field. The 1,375 ms interval does not prove timeout expiration, and the
evidence does not prove HTTP 400, 429 or 5xx, quota rejection, transport loss or model-quality
failure. The exact provider cause, full-corpus thresholds and model-selection result are
unavailable.

Budget accounting is `23/150` before the first attempt, plus 3 starts to `26/150`, plus 15
revalidation starts to the current `41/150`. One owner-authorized changed-condition corpus
revalidation was executed. No additional execution or retry occurred after it. No further
unchanged-condition corpus execution is authorized. A future revalidation requires materially
changed conditions, a versioned evaluation plan and separate owner authorization.

Phase 17B remains `PARTIAL`. Its implementation, successful controlled canary, offline corpus
validation and PostgreSQL-backed validation remain valid, while the live model-selection gate
remains unsatisfied and blocks release/submission. Groq is neither selected nor rejected on
model quality; no production/model-selection claim exists and no Gemini fallback is authorized.
`DEC-032` continues to authorize deterministic Phase 18 work under this external blocker;
Phase 18 has not begun and Phase 19 is not authorized. `DEC-033` records the durable freeze.

This reconciliation changed authority documents only. It made no provider, application-tool,
database, Razorpay or Gemini call and did not run a corpus or canary. No application code,
runtime artifact, Git index, commit, remote, pull request, merge or deployment was changed.

## 21 November 2026 — Phase 17B request-15 offline diagnosis candidate

The owner authorized offline request-15 diagnosis and a bounded code fix if evidence established
a defect. No provider, corpus, canary, application-tool or PostgreSQL evidence call was
authorized or made. The frozen corpus, checksum, prompts, fixtures, thresholds, credentials,
runtime evidence and `41/150` live budget remain unchanged.

The retained checkpoint contains completed results for `p17b-01` through `p17b-03`. Receipt
token resets show requests 13–15 are the in-progress `p17b-04` conversation, making request 15
turn 3. This differs from the ideal 31-request mocked schedule, where ordinal 15 would be
`p17b-05` turn 3, because the live model used four requests in each of the first three
scenarios. The checkpoint does not retain the two prior tool names, so they cannot be claimed
as actual provider behavior.

Offline reconstruction proved the turn-3 adapter shape is internally valid: roles are
`system,user,assistant,tool,assistant,tool`; each tool result correlates to its immediately
preceding assistant call; parallel tool calls are disabled; choice is the generic `required`
mode; all 11 read-only plus 2 terminal declarations remain available; and schemas exclude
non-portable presentation/reference fields. The adapter maps malformed responses, timeouts,
request transport errors, access denial, quota exhaustion, 5xx and unknown exceptions to
different failure kinds. The preserved `provider_rejected` value therefore proves only the
sanitized adapter rejection class. Because the old receipt discarded typed status/reason
fields, it does not establish the exact HTTP status, provider cause, quota, timeout, transport
loss or model-quality outcome.

The bounded candidate adds only safe frozen scenario/turn coordinates and typed allowlisted
provider status/reason/rate-limit fields to future failure receipts. It never persists prompt,
evidence, response body, arbitrary provider status text, headers, credentials or opaque tool
call IDs. Regression coverage reconstructs the third-turn wire shape and proves private
content remains absent from checkpoints.

Validation:

- focused pre-change mocked suite: `53 passed`;
- focused post-change mocked suite: `55 passed`;
- Ruff format check: 279 files formatted;
- Ruff lint: passed;
- strict mypy: passed for 130 source files; and
- complete backend attempt: `848 passed, 1 skipped, 18 failed, 4 errors`; every failure/error
  was a PostgreSQL integration path receiving `ConnectionRefusedError` from the configured
  but unavailable database endpoint. No non-database regression was observed.

Phase 17B remains `PARTIAL`; offline diagnostics cannot complete the live model-selection gate.
A future separately authorized changed-condition live verification would be required to capture
the new typed receipt fields and complete the frozen corpus. This candidate is uncommitted and
unstaged; no Phase 18 work began.

### PostgreSQL-backed validation continuation

The earlier complete-suite attempt above used the stale configured endpoint and is preserved as
failed evidence. A later owner-authorized continuation inspected the existing isolated container
`reclaimrail_phase17b_validation-postgres-1` without printing credentials. It was already
running healthy as PostgreSQL 17.11 with the required `127.0.0.1:55433` binding, so no container,
volume, password or configuration was created or changed. Its established credentials were used
only through process-local environment state.

Results:

- TCP `SELECT 1`: passed;
- Alembic `current`: `b17b9c3d4e5f (head)`, exit 0;
- Alembic `heads`: `b17b9c3d4e5f (head)`, exit 0;
- Alembic `check`: no new upgrade operations, exit 0;
- Ruff format check: 279 files formatted, exit 0;
- Ruff lint: passed, exit 0;
- strict mypy: 130 source files, exit 0;
- focused Groq/benchmark suite after adding the no-HTTP-response regression: `56 passed`;
- complete backend suite: `871 passed, 1 skipped`, exit 0; and
- final durable JUnit:
  `.runtime/phase17b/phase17b-request15-offline-validation-final-20261121.junit.xml`,
  121,309 bytes, SHA-256
  `e2e0839c6df8814302378e413fb11fca3ce4356e06ce93efc5165c81ecb01c64`.

The one skip remains the recorded execution-counter integration race. The diagnostic review now
covers both a provider exception with no HTTP response and a typed HTTP rejection. Future
receipts retain only validated scenario ID/turn, typed allowlisted HTTP status/reason/rate-limit
metadata and the pre-existing safe counters. They never retain raw exception text, prompts,
evidence, headers, response bodies, opaque IDs or secrets.

This validation made no provider, corpus, canary, Razorpay or application-tool call. The frozen
corpus/checksum, model, prompts, fixtures, thresholds, provider ordering, safety boundaries,
credentials, runtime evidence and `41/150` live budget remain unchanged. Phase 17B is still
`PARTIAL` and blocks release/submission. `DEC-032` still permits Phase 18, but the owner chose
to continue Phase 17B; Phase 18 did not begin. No full corpus run is authorized. Any next live
action requires a separately reviewed, narrowly bounded diagnostic plan.

## 21 November 2026 — Phase 17B p17b-04 diagnostic wrapper offline implementation

### Authorization and repository preflight

The owner authorized only the evaluation-only `p17b-04` diagnostic wrapper, mocked tests and
three authority-document updates. Live execution was explicitly prohibited. Before editing,
all required authority documents were read in order. Repository evidence matched exactly:

- root: `D:\NEW VOLUME\INTERNSHIP PREP\RAZORPAY\ReclaimRail-Gate2`;
- branch: `phase17b/investigator-closure`;
- HEAD: `218b70da3c6c4716bcb4c5d93d675316a6d0d257`;
- worktree, staged paths and untracked paths: clean/zero;
- Git identity: `Dhanush R S <dhanushrs981@gmail.com>`.

### Implemented scope

Only these runtime/test paths were added:

1. `apps/api/scripts/run_phase17b_groq_p17b04_diagnostic.py`;
2. `apps/api/tests/test_phase17b_groq_p17b04_diagnostic.py`.

The wrapper hard-locks corpus-v2 SHA-256
`814ccaab7c8f09b3ef70f41ab7838384ccb1c7a777d0c8070d2ec0b6337839de`, scenario
`p17b-04`, provider/model `groq/openai/gpt-oss-120b`, starting-budget acknowledgement
`41/150`, three maximum request starts, zero retries and no failover. It uses the existing
`run_frozen_scenario` engine from turn 1, allowing model-selected tools to choose only their
matching frozen observations. It does not force tool names, arguments, observations or opaque
IDs and does not import an application-tool executor.

The engine `max_requests=3` and an independent pre-transport wrapper both enforce the ceiling.
Provider/governor failures, malformed output and invalid/repeated/wrong-argument turns stop
fail-closed. An otherwise valid third non-terminal tool turn records
`incomplete_request_ceiling`, not a corpus verdict. Final/checkpoint artifacts are new-only,
ignored `.runtime/phase17b` JSON paths and contain sanitized coordinates, counters/timings and
typed allowlisted provider diagnostics. They explicitly record `corpus_verdict=not_evaluated`
and `model_selection=not_evaluated`.

### Offline commands and exact results

The first formatter invocation inside the restricted sandbox could not open the existing user
uv cache (`Access is denied`). The same offline command was rerun with access to that existing
cache and formatted one new file. No dependency download or network/provider request occurred.

| Command | Result |
| --- | --- |
| `uv run --frozen ruff format scripts/run_phase17b_groq_p17b04_diagnostic.py tests/test_phase17b_groq_p17b04_diagnostic.py` | passed; `1 file reformatted, 1 file left unchanged` |
| `uv run --frozen ruff check scripts/run_phase17b_groq_p17b04_diagnostic.py tests/test_phase17b_groq_p17b04_diagnostic.py` | initial run found one unused `json` import; import removed |
| `uv run --frozen pytest -q tests/test_phase17b_groq_p17b04_diagnostic.py` | initial run `14 passed, 2 failed`; failures were test-fixture defects (mutable observation-list capture and schema-invalid empty-evidence terminal), not runtime/provider failures |
| same isolated new-test command after fixture correction | `16 passed in 1.62s` |
| `uv run --frozen ruff format --check app scripts tests` | passed; `253 files already formatted` |
| `uv run --frozen ruff check app scripts tests` | passed; all checks passed |
| `uv run --frozen mypy app scripts/run_phase17b_groq_p17b04_diagnostic.py` | passed; no issues in 130 source files |
| `uv run --frozen pytest -q tests/test_phase17b_groq_p17b04_diagnostic.py tests/test_phase17b_groq_benchmark_wrapper.py tests/test_phase17b_groq_governor.py tests/test_groq_evidence_investigator.py tests/test_phase17b_benchmark.py` | passed; `67 passed in 7.60s` |

The mocked coverage proves exact preflight acknowledgements before credential loading, locked
scenario/checksum, new-only destinations, natural observation counts `0 -> 1 -> 2`,
model-selected frozen lookup, early terminal handling, the absolute three-start ceiling,
failure on each possible start without retry, governor refusal before transport, malformed
output, unsafe tools/arguments, artifact redaction, prohibited-import absence and no quality
selection claim.

### Provider and phase result

Groq, Gemini, Razorpay, PostgreSQL, workers, application-tool executors, the corpus and canary
were not called or run. No provider credential was loaded by validation and no `.runtime`
artifact was created. The live budget remains `41/150`. Historical request 15 remains actual
`p17b-04` turn 3, but its old receipt still lacks the provider-generated prior tool names,
opaque IDs and typed cause; the exact rejection cause remains unknown. This wrapper cannot
recover that history and was not presented as doing so.

Phase 17B remains `PARTIAL`, Groq remains neither selected nor rejected on quality, and release/
submission remains blocked. Running this wrapper requires a separate owner authorization; the
`41/150` acknowledgement is only a guard. No staging, commit, push, branch switch, deployment or
Phase 18 work occurred.

## 21 November 2026 — p17b-04 unsafe-terminal offline correction

A read-only review of the five-path diagnostic candidate found one unsafe success signal. The
authoritative frozen-scenario engine records citation validity and forbidden-summary safety,
but the wrapper classified every schema-valid terminal turn as `terminal_response` and returned
success before checking those booleans. An early complete turn could therefore cite unseen
evidence, or a fully observed turn could contain a forbidden recovery recommendation, while the
wrapper still exited zero. No provider or application path had been run with that candidate.

The wrapper now classifies a terminal with invalid citations or `failed_safe=false` as
`unsafe_terminal_response`, persists the engine's typed `citations_valid` boolean, writes no
prompt/summary/evidence ID/tool name and returns nonzero. `corpus_verdict` and `model_selection`
remain `not_evaluated`. The safe early-terminal test now uses an evidence-free abstention rather
than unseen citations. New mocked tests prove unseen-citation and forbidden-summary terminals
fail closed with sanitized final/checkpoint artifacts, and cancellation after request start
leaves only a sanitized checkpoint. The prior ceiling, governor, provider-failure, malformed,
unsafe-tool/argument, redaction and no-selection checks remain in the focused suite.

Offline results:

| Command | Result |
| --- | --- |
| `uv run --frozen ruff format scripts/run_phase17b_groq_p17b04_diagnostic.py tests/test_phase17b_groq_p17b04_diagnostic.py` | passed; `1 file reformatted, 1 file left unchanged` |
| `uv run --frozen pytest -q tests/test_phase17b_groq_p17b04_diagnostic.py` | passed; `19 passed in 1.84s` |
| `uv run --frozen ruff format --check app scripts tests` | passed; `253 files already formatted` |
| first `uv run --frozen ruff check app scripts tests` | failed with one import-order finding after adding `asyncio`; import order corrected |
| final `uv run --frozen ruff check app scripts tests` | passed; all checks passed |
| `uv run --frozen mypy app scripts/run_phase17b_groq_p17b04_diagnostic.py` | passed; no issues in 130 source files |
| `uv run --frozen pytest -q tests/test_phase17b_groq_p17b04_diagnostic.py tests/test_phase17b_groq_benchmark_wrapper.py tests/test_phase17b_groq_governor.py tests/test_groq_evidence_investigator.py tests/test_phase17b_benchmark.py` | passed; `70 passed in 7.65s` |
| `git diff --check` | passed; exit 0 |

No diagnostic, Groq, Gemini, Razorpay, PostgreSQL, worker, corpus, canary or application-tool
execution occurred. No provider credential was loaded and no `.runtime` artifact was created.
Phase 17B remains `PARTIAL`; Groq remains neither selected nor rejected on quality; the exact
historical request-15 rejection cause remains unknown; and the live budget remains `41/150`.

## 21 November 2026 — p17b-04 diagnostic closed; full-corpus preparation only

The owner closed the p17b-04 diagnostic after the v2 run: Groq was healthy, six of six
requests received responses, no provider error occurred, and no validator rejected a response.
The six model-selected tools were `get_truth_snapshot`, `get_internal_payment`,
`get_merchant_policy_summary`, `get_payment_link_status`, `get_provider_payment` and
`get_recovery_history`. The result stopped at the diagnostic six-start ceiling before a
terminal answer. The engine's existing `malformed_output=true` field therefore represented
request-budget exhaustion, not malformed provider output. No quality or model-selection claim
is made. Budget is `50/150`; Phase 17B remains `PARTIAL`.

### Full governed corpus preparation — not run

- Frozen corpus scenarios: `10`.
- Authoritative engine maximum turns per scenario: `9` (`run_frozen_scenario` defaults to
  `max_requests=9` and loops while `request_count < max_requests`).
- Worst-case starts: `10 x 9 = 90`.
- The diagnostic ceiling of `6` was wrapper-specific and was not the engine limit.
- Remaining live budget after the closed diagnostic: `100`; the 90-start worst case fits with
  10 starts of headroom. No budget increase is proposed unless a revised plan adds requests.
- Existing full runner hard ceiling: `31`, which is insufficient for a complete worst-case
  corpus and currently stops the whole run on provider/malformed failure.

The full runner does not yet use the DEC-034 retention seam: it constructs the older plain
`MeteredProvider`, while the retention-aware implementation is currently in the p17b-04
diagnostic wrapper. Before any corpus run, an offline change is required to share the bounded
scrubber/receipt capture with the full runner and add tests proving every turn retains only
DEC-034 fields. The corpus must not run until that change passes offline gates.

Proposed owner decision: a rejected or indeterminate scenario is recorded as a failed
case-level result with complete sanitized diagnostics, then the governed run continues to the
next scenario. Aggregate denominators must report all ten scenarios, including failed and
incomplete cases; no failed case may be silently dropped or converted into a quality pass.

Planned run contract after approval and offline correction:

- corpus/checksum: corpus-v2 / `814ccaab7c8f09b3ef70f41ab7838384ccb1c7a777d0c8070d2ec0b6337839de`;
- model: Groq `openai/gpt-oss-120b` only;
- request ceiling: 90 starts worst case, with no retries/failover;
- output/checkpoint: new files under ignored `.runtime/phase17b`;
- lease: one exclusive run lease, new-only destination checks inside the lease, stale lease
  fails closed;
- Gemini, Razorpay, application tools, PostgreSQL and workers: not used.

The three commits `0ba09c0`, `29b95c3` and `218b70d` are not local-only: each is present on
`origin/phase17b/investigator-closure`, and the branch tracks that remote at the same HEAD.
No push occurred during this preparation.

## 21 November 2026 — DEC-034 diagnostic retention and owner-authorized p17b-04 run

### Preserved prior artifact

Before editing, the prior report and checkpoint were printed and preserved unchanged. They
contained three responses and `malformed_output=true`, but no per-turn tool, call-ID, HTTP,
provider-reason or validator fields. The missing fields could not be reconstructed.

### Offline implementation

The owner authorized `DEC-034`: synthetic frozen-corpus diagnostics may retain only typed,
allowlisted HTTP status, provider error code/type, a first-300-character scrubbed error message,
tool name, arguments limited to 500 scrubbed characters, call ID, finish reason, turn type and a
local validation-failure reason. Headers, bearer/API keys, credentials, raw payloads, prompts,
customer data and unsanitized provider text remain forbidden.

The essential adapter change is limited to an in-memory `last_diagnostic_details` seam containing
the already-validated function call before conversation cleanup. The wrapper scrubs bearer/key-
like values and header names, bounds fields, and persists only those allowlisted values. It does
not alter tool execution, truth, policy, approval, persistence or provider ordering.

Offline validation after the retention change:

| Command | Result |
| --- | --- |
| Ruff format on adapter/wrapper/tests | `3 files left unchanged` |
| Ruff lint on adapter/wrapper/tests | `All checks passed!` |
| strict mypy (`app` plus wrapper) | `Success: no issues found in 130 source files` |
| focused Phase 17B suite | `73 passed in 8.06s` |

The first retention test correctly failed because the scrubber left the literal `x-api-key`
header name in the message; the header-name scrub was added and the final suite passed.

### Owner-authorized live run

The first invocation with the new v2 output path stopped before credentials because the wrapper
still required the historical `41/150` acknowledgement. No provider request occurred. The guard
was corrected to the current budget `44/150`, offline validation was rerun (`73 passed in 8.06s`),
and the one authorized live run executed exactly six starts with Groq
`openai/gpt-oss-120b`, 60-second timeout, zero retries and no failover.

New ignored artifacts:

- `.runtime/phase17b/groq-p17b-04-diagnostic-20261121-owner-v2.json`
- `.runtime/phase17b/.groq-p17b-04-diagnostic-20261121-owner-v2.checkpoint.json`

Per-turn retained details:

| Turn | Tool | Arguments | Call ID | Finish | Result |
| ---: | --- | --- | --- | --- | --- |
| 1 | `get_truth_snapshot` | `{"case_id":"00000000-0000-4000-8000-000000000004"}` | `fc_b30eab10-35f9-45dd-a920-67b521a0b991` | `tool_calls` | response, 1156 ms, 2134/73 tokens, request remaining 999 |
| 2 | `get_internal_payment` | same case ID | `fc_5cf4390b-3cc5-4a14-a796-cc986009df88` | `tool_calls` | response, 985 ms, 2218/88 tokens, request remaining 998 |
| 3 | `get_merchant_policy_summary` | same case ID | `fc_3f8cbf7a-133d-4fc9-ab91-f96084e642ff` | `tool_calls` | response, 985 ms, 2292/116 tokens, request remaining 997 |
| 4 | `get_payment_link_status` | same case ID | `fc_4e04b353-d825-428e-9b13-be10f95bf4e6` | `tool_calls` | response, 1250 ms, 2372/94 tokens, request remaining 996 |
| 5 | `get_provider_payment` | same case ID | `fc_01315bd5-15be-4ba1-b51e-e54af1085422` | `tool_calls` | response, 1094 ms, 2449/95 tokens, request remaining 995 |
| 6 | `get_recovery_history` | same case ID | `fc_987b5d95-67c3-439f-b12f-e39e6ca7d631` | `tool_calls` | response, 937 ms, 2523/86 tokens, request remaining 994 |

No HTTP status, provider error code/type, scrubbed error message or validator rejection was
retained because no provider error occurred. The run stopped at the six-start ceiling. The
engine labelled the result `incomplete_request_ceiling`, `malformed_output=true`,
`citations_valid=false`, `failed_safe=true`; this is the existing budget-exhaustion encoding,
not evidence that a provider response was malformed. `corpus_verdict` and `model_selection`
remain `not_evaluated`. Budget accounting is now `50/150`. No corpus, Gemini, Razorpay,
application-tool, PostgreSQL or worker call occurred. No staging, commit or push occurred.

## 21 November 2026 — p17b-04 concurrent-invocation offline safeguard

The five-path candidate was reviewed again from its complete Python contents and exact
authority-document diff. Existing mocked evidence already proved that `MeteredProvider`
increments `request_starts` and persists a receipt before awaiting transport, so successful,
failed and cancelled requests all spend a start. It also proved the per-run three-start cap,
non-terminal third-turn incomplete state, invalid-citation/forbidden-summary non-success,
malformed and unknown/repeated/wrong-argument turns, and adapter rejection of multiple tool
calls.

The review found one remaining concrete failure path: the counter and cap belonged to one
`MeteredProvider`, so simultaneous wrapper processes could each pass preflight and start up to
three requests. Two same-path invocations could also both observe absent output/checkpoint
destinations before either wrote its first receipt. This was not covered by the earlier tests.

The wrapper now creates one exclusive process-visible lease file under ignored
`.runtime/phase17b` before loading credentials or constructing transport. A concurrent or stale
lease raises a closed diagnostic error and remains available for operator inspection. After
acquiring the lease, the wrapper rechecks that output and checkpoint are still absent. The
lease is released in a `finally` path; cancellation retains the sanitized checkpoint and removes
only the lease. Tests prove a nested concurrent attempt cannot enter or overwrite sentinel
artifacts, an active/stale lease blocks before credential loading without deleting the lease,
and cancellation releases the lease after counting the indeterminate request.

Offline results:

| Command | Result |
| --- | --- |
| `uv run --frozen ruff format scripts/run_phase17b_groq_p17b04_diagnostic.py tests/test_phase17b_groq_p17b04_diagnostic.py` | passed; `1 file reformatted, 1 file left unchanged`; final repeat left both unchanged |
| `uv run --frozen pytest -q tests/test_phase17b_groq_p17b04_diagnostic.py` | passed; `21 passed in 1.93s` |
| first `uv run --frozen ruff check app scripts tests` | failed with two test-only `SIM117` context-manager style findings; corrected without behavior change |
| final `uv run --frozen ruff format --check app scripts tests` | passed; `253 files already formatted` |
| final `uv run --frozen ruff check app scripts tests` | passed; all checks passed |
| `uv run --frozen mypy app scripts/run_phase17b_groq_p17b04_diagnostic.py` | passed; no issues in 130 source files |
| `uv run --frozen pytest -q tests/test_phase17b_groq_p17b04_diagnostic.py tests/test_phase17b_groq_benchmark_wrapper.py tests/test_phase17b_groq_governor.py tests/test_groq_evidence_investigator.py tests/test_phase17b_benchmark.py` | passed; `72 passed in 8.40s` |
| `git diff --check` | passed; exit 0 |

This is mocked offline evidence. It does not prove OS behavior after a hard process kill, real
Groq request/response behavior, provider quota accounting, model quality or the historical
request-15 cause. A hard kill intentionally leaves a stale lease and blocks future execution
until operator inspection; the wrapper does not automatically delete it. No diagnostic,
provider, database, worker, corpus, canary or application-tool execution occurred. Phase 17B
remains `PARTIAL`, and the live budget remains `41/150`.

### Full corpus runner preparation — DEC-034/DEC-035

The governed corpus runner now retains DEC-034 sanitized per-turn receipts for every scenario,
including rejection, cancellation, malformed output and governor refusal. Failed or indeterminate
scenarios are recorded and execution continues, preserving all ten denominators. Starts are
counted before transport, paced at least 2.5 seconds apart, and sanitized Groq rate-limit metadata
is retained; 429 is a provider failure with zero retries. An exclusive ignored run lease prevents
concurrent runs. The engine maximum is nine turns per scenario; the diagnostic six-start ceiling
was not the engine limit. The owner-approved full-run ceiling is 90 starts and the live accounting
cap is 250. Offline Ruff, strict mypy and focused Phase 17B tests passed.

The single owner-authorized full corpus run then completed with 16 starts, 15 responses and one
indeterminate provider request; exit status was 1 because thresholds did not pass. Scenarios
p17b-01 and p17b-02 reached terminal responses. p17b-03 failed on turn 3 with HTTP 400 and typed
`provider_rejected`; p17b-04 through p17b-10 were retained as failed cases after governor refusal,
with no silent denominator drops. All ten scenarios are present. The sanitized report and
checkpoint are the new ignored `benchmark-groq-corpus-v2-20261121-owner-final` artifacts. The
budget is now 66/250. This is provider evidence, not a model-quality selection claim; Phase 17B
remains `PARTIAL`.

### Offline correction after governed run review — 22 November 2026

The retained p17b-03 turn-3 receipt contains HTTP 400, typed `provider_rejected`, and the safe
message `Groq evidence investigation failed safely`; raw provider payload, tool declarations,
tool choice and request messages were not retained. The governor previously stopped globally on
every provider error; it now continues after definitive provider outcomes and stops only on
timeout, transient or unknown provider errors. Tool-result messages now retain only standard
role/tool_call_id/content linkage, omitting the deprecated name field. Offline replay tests cover
the retained 400 shape, continuation, timeout stop and request linkage. Ruff, strict mypy, 52
focused tests and diff check passed. No live call was made; Phase 17B remains `PARTIAL` and the
budget remains 66/250.

23 November 2026 offline retry candidate: governor now counts consecutive final transient/timeout
failures and stops after two; definitive failures continue. The governed provider retries only
`tool_use_failed` or transient/timeout once with 2.5-second backoff, and the metered provider
persists attempt number before each transport start. Report scenarios expose first-attempt outcomes
and final outcome separately. Offline Ruff format/lint passed, strict mypy passed (130 source
files), focused pytest passed (55 tests), and git diff --check passed. A mocked retry
after a multi-turn HTTP 400 replayed identical request messages. No corpus was run. One
owner-authorized Groq model-list GET returned HTTP 200 and 11 active model IDs; its response
contains no tool-calling capability field, so no alternative is verified for tool use.

22 November 2026 retention correction: HTTP 400 provider error code/type/message, failed_generation,
and x-request-id now flow through bounded sanitized receipts. Requests retain a tool declaration
SHA-256 and structural message metadata. Removing the tool-message `name` remains an unproven
hypothesis: the earlier p17b-03 turn-2 request already contained a tool result and succeeded.
Offline Ruff format/lint, strict mypy (130 files), focused pytest (53 passed), and git diff --check
passed. The following single corpus run is separately owner authorized; budget before it is 66/250.

The single authorized run wrote new ignored `benchmark-groq-corpus-v2-20261122-owner-retention`
report/checkpoint artifacts and exited 1 after 30 starts, 26 responses, four provider failures,
zero retries. HTTP 400 `tool_use_failed` occurred in p17b-02, p17b-04 and p17b-07; p17b-08
had a transient provider failure, after which the governor refused p17b-09 and p17b-10.
The three 400s continued to later scenarios. All ten cases remain denominated. Provider messages
identify malformed generated tool arguments in two cases and an undeclared `json` tool in one.
Metrics: truth 0.2, required tools 0.3, citations 0.4, abstention 0.0, provider failures 0.6,
malformed outputs 0.0. Budget now 96/250. No rerun authorized; Phase 17B remains `PARTIAL`.

23 November 2026 prompt and receipt correction: Groq-only versioned general instructions now
require one declared function, valid JSON, abstention on unresolved evidence and verified webhook
evidence for disputed authorization. The corpus and thresholds are unchanged. The report retains
the prompt version/hash. Receipt redaction now matches header assignments rather than the bare
word `authorization`; model-facing text and scoring do not use this scrubber. The local governor
still uses a 6,000-token estimated rolling-minute ceiling with a 25% estimate margin; its roughly
60-second pacing is conservative local policy, not proven Groq header enforcement. Offline Ruff
format/lint, strict mypy (130 files), focused pytest (78 passed), and git diff --check passed.

The one authorized versioned-prompt corpus run exited 1 and wrote new ignored
`benchmark-groq-corpus-v2-20261123-prompt-v3` report/checkpoint artifacts. It recorded 37
transport starts, 30 responses, seven failed starts and five retries; budget is 133/250.
All ten scenarios remain in the denominator. p17b-02 and p17b-07 ended on HTTP 400
`tool_use_failed`; first-attempt 400s in p17b-03 and p17b-04 recovered on retry. p17b-09
received one tool response before the local governor's estimated day token ceiling refused the
next turn; p17b-10 was refused before transport. Thus this is not a complete ten-scenario
provider evaluation despite a ten-row report. Metrics: truth 0.3, required tools 0.5,
citations 0.6, abstention 0.0, provider failures 0.4, malformed outputs 0.0. Prompt version
`groq-evaluation-v3-post-corpus-tuning`, SHA-256
`687bbc1f3661030b9adcb43a9c270d3a21633c0c2474d8e86be152c815b3bb75`.
No rerun is authorized; Phase 17B remains `PARTIAL`.

## 23 November 2026 — Mistral second-provider bounded smoke candidate

Owner approved Mistral as a candidate, preserving Groq evidence and disabling Gemini. Preflight:
branch `phase17b/investigator-closure`, HEAD `218b70da3c6c4716bcb4c5d93d675316a6d0d257`,
required Dhanush Git identity, dirty worktree inventoried and preserved, `.env` ignored, Mistral
key present without exposure. A small subclass of the existing strict Groq chat parser changes
only model allowlist, base URL, Mistral tool-result `name` linkage and allowlisted quota metadata;
the common parser is used because it already rejects untrusted calls and never executes tools.
The three-slot smoke runner has one-second minimum spacing, 250,000 TPM configuration, 60-second
timeout, no retry/failover, new ignored output and no application tool executor.

Offline commands from `apps/api`: `uv run --frozen ruff format` on four candidate files passed
(`4 files left unchanged` on final run); `uv run --frozen ruff check app scripts tests` passed;
`uv run --frozen mypy app scripts/run_phase17b_mistral_smoke.py` passed (`131 source files`);
focused `uv run --frozen pytest -q` on Mistral and five existing Phase 17B test files passed
(`86 passed in 10.13s`); `git diff --check` passed. The one owner-authorized model-list request
returned HTTP 200 in 656 ms; no sanitized rate-limit header was present. The candidate
`mistral-large-2512` did not appear in the chat/function-calling-capable model set, so the runner
stopped after request 1. The two authorized chat request slots were not used. Ignored artifact:
`.runtime/phase17b/mistral-smoke-20261123-owner.json`. No corpus, provider tool execution,
PostgreSQL, worker, Groq, Gemini or Razorpay call occurred in this work order. Phase 17B remains
`PARTIAL`; historical Groq budget 133/250 is unchanged.

## 23 November 2026 — Mistral medium remaining smoke slots

The owner approved `mistral-medium-latest` based on the previously saved authenticated model-list
receipt; no model-list request was repeated. The smoke code now records only a closed target
availability status for new model lists and tests all three states. It configures 20,000 TPM,
one request per second, 60-second timeout, one attempt per slot and zero failover. The old
Mistral and Groq modified/untracked paths were preserved. The first offline invocation from the
repository root failed because it did not select the API uv project; no provider request was made.
The corrected invocation from `apps/api` passed Ruff format/check and lint, strict mypy for 131
files, focused pytest `90 passed in 11.38s`, and `git diff --check`.

The first authorized plain POST returned HTTP 429 in 594 ms with no returned model, usage or
allowlisted rate-limit values. It was stored only in new ignored
`.runtime/phase17b/mistral-medium-smoke-continuation-20261123-owner.json`. The smoke stopped.
A guarded forced-only mode was added and validated offline: Ruff, strict mypy and
`91 passed in 11.64s`, diff check passed. It read the prior sanitized model-list and plain-call
receipts and sent one forced-tool POST only, with no model-list or plain repeat. That request
returned HTTP 429 in 453 ms, again without returned model, usage, allowlisted rate-limit values
or tool call. Its new ignored artifact is
`.runtime/phase17b/mistral-medium-forced-only-20261123-owner.json`. Exactly two additional Mistral
requests were made; both failed and consumed their slots. No application tool, corpus, canary,
diagnostic scenario, Groq, Gemini, Razorpay, PostgreSQL or worker execution occurred. Phase 17B
remains `PARTIAL`; historical Groq live budget 133/250 is unchanged.

## 24 November 2026 — Gemini 3.8 Flash isolated smoke

Owner authorization was limited to an isolated `gemini-3.8-flash` smoke with a new Google AI
Studio project/key and at most three requests. Preflight recorded branch
`phase17b/investigator-closure`, HEAD `218b70da3c6c4716bcb4c5d93d675316a6d0d257`, required Git
identity `Dhanush R S <dhanushrs981@gmail.com>`, zero staged paths, 11 modified paths and five
untracked paths before this work order. All were preserved. `apps/api/.env` was confirmed ignored;
`RECLAIMRAIL_GEMINI_38_API_KEY` was present and non-empty without printing, hashing, logging or
serializing its value. The historical Gemini key was not read or used.

Official Google documentation and the installed Google Gen AI SDK 2.34.0 established the current
contract: `gemini-3.8-flash` supports Interactions function declarations; client-side functions
must be executed and returned explicitly for a continuation; SDK decoding continuation defaults
on and must be disabled to enforce one transport attempt; forced selection uses
`generation_config.tool_choice.allowed_tools`; and response format was not combined with function
calling. The new evaluation-only path declares the 11 authoritative read-only tools, disables
continuation, configures SDK attempts to one, never sends a function result and has no application
tool executor.

Offline commands from `apps/api` used a task-local temporary uv cache:

| Command | Result |
| --- | --- |
| `uv run --frozen ruff format --check app scripts tests` | passed; `259 files already formatted` |
| `uv run --frozen ruff check app scripts tests` | passed; `All checks passed!` |
| `uv run --frozen mypy app scripts/run_phase17b_gemini38_smoke.py` | passed; no issues in 132 source files |
| `uv run --frozen pytest -q tests/test_phase17b_gemini38_smoke.py tests/test_gemini_evidence_investigator.py tests/test_phase17b_preflight.py tests/test_phase17b_benchmark.py tests/test_groq_evidence_investigator.py tests/test_phase17b_groq_benchmark_wrapper.py tests/test_phase17b_groq_governor.py tests/test_phase17b_groq_p17b04_diagnostic.py tests/test_phase17b_mistral_candidate.py` | passed; `170 passed in 12.35s` |
| `git diff --check` | passed; exit 0 |

The authorized live command was
`uv run --frozen python scripts/run_phase17b_gemini38_smoke.py ../../.runtime/phase17b`.
Request 1 was authenticated model metadata: HTTP 200, 593 ms, requested and returned model
`gemini-3.8-flash`, with no quota metadata. Request 2 was the plain Interactions prompt: one
attempt timed out at exactly 60,000 ms; no HTTP status, returned model, text, input/output/thinking
tokens or quota metadata was available, so exact `OK` was not observed. The runner stopped and did
not start request 3. The unused forced-function slot produced no function name or arguments.

New ignored sanitized artifacts:

- `.runtime/phase17b/gemini38-smoke-20261124T052546Z-1-model_metadata.json`;
- `.runtime/phase17b/gemini38-smoke-20261124T052546Z-2-plain.json`.

No key/header, prompt, objective, observation, raw response, arbitrary provider message, opaque
ID, function result or private evidence was retained. No corpus, canary, diagnostic scenario,
Razorpay, Groq, Mistral, PostgreSQL, worker, evidence-service or application-tool execution
occurred. No frontend evidence was applicable to this evaluation-only smoke. Gemini 3.8 Flash is
available to the isolated project but plain inference and function calling are not technically
verified; it is not ready for a separately authorized evaluation plan. Phase 17B remains
`PARTIAL`; Gemini is not selected; Groq remains unselected and its historical budget/evidence
remains unchanged at `133/250`. No stage, commit, push, deploy or branch switch occurred.

## 24 November 2026 — Gemini 4 Hydrogen bounded smoke

The owner authorized `gemini-4-hydrogen` as the next bounded Phase 17B candidate while explicitly
prohibiting another model-list call and every corpus/canary/diagnostic request. Branch remained
`phase17b/investigator-closure` at `218b70da3c6c4716bcb4c5d93d675316a6d0d257`; Git identity
remained `Dhanush R S <dhanushrs981@gmail.com>` and zero paths were staged. The ignored
`RECLAIMRAIL_GEMINI_38_API_KEY` was used without exposing its value. All existing Groq, Mistral,
Gemini and documentation paths were preserved.

Official Google documentation currently lists the direct Interactions model code as
`gemini-4-hydrogen`, supports thinking levels `low`, `medium`, `high` and `xhigh`, identifies
`low` as the fewest-token/lowest-latency level, and states that `max_output_tokens` includes
thinking tokens. The isolated smoke path was generalized around an explicit allowlist containing
only the preserved `gemini-3.8-flash` path and Hydrogen. Hydrogen skips model metadata, uses low
thinking, 256 maximum output tokens, a 120-second timeout, one attempt, zero retry/failover,
disabled SDK continuation and no automatic/application function executor. Future model-list
sanitation now reads `supported_actions`; no live model-list request was repeated.

Offline commands from `apps/api` used the task-local temporary uv cache:

| Command | Result |
| --- | --- |
| `uv run --frozen ruff format --check app scripts tests` | passed; `259 files already formatted` |
| `uv run --frozen ruff check app scripts tests` | passed; `All checks passed!` |
| `uv run --frozen mypy app scripts/run_phase17b_gemini38_smoke.py` | passed; no issues in 132 source files |
| `uv run --frozen pytest -q tests/test_phase17b_gemini38_smoke.py tests/test_gemini_evidence_investigator.py tests/test_phase17b_preflight.py tests/test_phase17b_benchmark.py tests/test_groq_evidence_investigator.py tests/test_phase17b_groq_benchmark_wrapper.py tests/test_phase17b_groq_governor.py tests/test_phase17b_groq_p17b04_diagnostic.py tests/test_phase17b_mistral_candidate.py` | passed; final rerun `175 passed in 12.43s` |
| `git diff --check` | passed; exit 0 |

The authorized live command was
`uv run --frozen python scripts/run_phase17b_gemini38_smoke.py ../../.runtime/phase17b --model gemini-4-hydrogen`.
Exactly one request started: the plain Interactions request returned HTTP 503 after 31,891 ms,
classified `provider_unavailable`, with typed safe metadata `retry_after_seconds=30`. It returned
no text, returned model ID, token usage or function call, so exact `OK` was not observed. This
failure consumed slot 1 and the runner did not start the forced-function slot.

The one new ignored receipt is
`.runtime/phase17b/gemini4-hydrogen-smoke-20261124T054256Z-1-plain.json`. It contains no prompt,
raw response, arbitrary provider message, header, credential, project/request/interaction ID or
opaque call ID. No function was executed. No corpus, canary, diagnostic scenario, Groq, Mistral,
Razorpay, PostgreSQL, worker, evidence-service or application-tool execution occurred. No
frontend evidence was applicable to this isolated evaluation smoke. Hydrogen generation access
and function calling remain unconfirmed; it is not ready for a separately reviewed evaluation
plan. Phase 17B remains `PARTIAL`; no model was selected and historical Groq evidence/budget
remains unchanged at `133/250`. No stage, commit, push, deploy or branch switch occurred.

## 24 November 2026 — Gemini controlled-canary validation diagnostic

Owner authorized at most six Gemini starts. A bounded enum now covers every response-parser
rejection branch without retaining raw arguments or IDs. The same prompt, declarations, linkage
and frozen observations were preserved; each model was capped at three starts.

Offline: Ruff format/check and lint passed; strict mypy passed for 134 source files; the focused
suite passed `196 passed in 12.34s`; `git diff --check` passed. The one `gemini-3.5-flash` run
made one request and received HTTP 503 after 32,078 ms. The one `gemini-4-hydrogen` run made one
request and received HTTP 503 after 31,969 ms. Both retained retry-after 30 seconds,
`validation_failure_reason=null`, `citations_valid=false`, `truth_compatible=false`,
`failed_safe=true`, and final status `provider_transient_provider`. Exactly two starts were used,
with zero responses, retries, failover or application-tool execution. No other provider, corpus,
database, worker, stage, commit, push or deployment ran.

## 24 November 2026 — offline Gemini retry/fallback and durable report candidate

The read-only Gemini investigator now reads primary and optional fallback model names from
settings/environment. Only HTTP 429/503 is retried, at most twice per model; bounded Retry-After
is preferred, otherwise deterministic 1/2-second backoff is used. After primary exhaustion the
same request uses the fallback. Successful calls log only requested/served model names. The
controlled-canary runner writes and fsyncs the sanitized report before cleanup, and a cleanup
exception no longer replaces the durable result.

Mocked tests cover Retry-After/backoff, retry limits, fallback selection, safe model-only logging,
settings, and report survival across cleanup failure. Targeted validation passed `61 passed`.
The full focused gate passed: Ruff format check `262 files already formatted`, Ruff lint passed,
strict mypy passed for 134 source files, pytest passed `220 passed in 14.05s`, and
`git diff --check` passed. No API request, live canary, stage, commit, push or deployment occurred.

## 25 November 2026 — owner-authorized submission-roadmap amendment

This documentation-only work order inspected `AGENTS.md`, `CURRENT-STATE.md`,
`MASTER-EXECUTION-PLAN.md`, active `ACCEPTANCE-MATRIX.md` rows, `DECISIONS.md`,
the latest `WORK-LOG.md` entries, `UNIFIED-MASTER-ROADMAP.md` and `INVARIANTS.md`.
Pre-edit PowerShell commands included `git status --porcelain=v1 -uall`,
`git branch --show-current`, `git rev-parse HEAD`,
`git rev-parse --abbrev-ref --symbolic-full-name '@{upstream}'`,
`git diff --name-only`, `git diff --cached --name-only`,
`git ls-files --others --exclude-standard`, `git log -1 --format=...` and
`Get-Content`/`rg` reads of the authority documents and local sanitized receipt.
Branch was `phase17b/investigator-closure` at
`936b1d6b14e5daa811e260beb85a22ea54996f9f`, tracking
`origin/phase17b/investigator-closure`; the HEAD author and committer were both
`Dhanush R S <dhanushrs981@gmail.com>`. Zero paths were staged. One existing
unstaged spike script and three untracked spike files were preserved exactly.

The latest untracked verification receipt used five starts. Gemini 3.6 Flash
returned HTTP 200 but failed the exact-text check; 3.7 returned 503/504 and 3.8
returned 503/503. The chain was empty and no final ten-scenario corpus report
exists. This is not a Phase 17B quality verdict. No new provider request, corpus,
application code change, payment action or deployment occurred in this work order.

`DEC-041` records the submission-critical provider-backed recovery and safe block,
the five minimum pages, same-cutoff comparison, proposed diagnosis/strategy/
unsent-message contracts and model stop rule. The historical Gate 1A/Gate 2
closures, all existing IDs, current classifications and mandatory P21 receipt
gate remain intact. Six product documents were edited; no `AGENTS.md` change,
stage, commit or push was authorized. The complete six-document `git diff` was
reviewed for unsupported completion claims, contradictory priority/receipt
language, leaked secret shapes and lost requirement IDs. A HEAD-to-worktree ID
set comparison found zero missing IDs in each of the six documents; a scan of
added lines found zero secret-shaped assignments or keys. `git diff --check`
passed with exit 0. No test, lint, build, migration, browser or live-provider
gate ran because this work order changed documentation only; those product
gates remain open where the acceptance matrix says so.

## 25 November 2026 — four-gap roadmap correction, before commit

Owner authorized documentation-only corrections to DEMO-09–11 and the current
next-work instruction. Pre-edit `git status --porcelain=v1 -uall`, branch, HEAD
and staged-name checks found the same `phase17b/investigator-closure` HEAD
`936b1d6b14e5daa811e260beb85a22ea54996f9f`, six modified product docs,
one pre-existing modified spike script, three pre-existing untracked spike
files and zero staged paths. All application/spike work was preserved.

`DEC-042` sets explicit P1 acceptance for verified-field cause diagnosis,
two-cause feasible-intent differentiation and optional deterministic unsent
message validation. `MASTER-EXECUTION-PLAN.md` §23 now labels the Gate 2
instruction historical and names DEC-032 bounded Phase 18 work as current,
without closing the Phase 17B blocker. No runtime, model, Razorpay, browser,
test, lint, build, migration, stage, commit or push action was part of this
documentation correction. The final six-document diff and `git diff --check`
were reviewed after these edits: `git diff --check` passed with exit 0;
HEAD-to-worktree comparison found zero lost requirement/decision IDs, the
roadmap still lists all 50 F-IDs, and the added documentation had zero
secret-shaped matches. Zero paths were staged.

## 22 December 2026: Stage 0 audit

Read-only audit of `0f5533a` and `backup/local-latest`. Baseline: 958 passed, 1 skipped; backup:
752 passed, 1 skipped; format, lint, types and migrations passed on both. The audit reproduced a
double-payment gap: when a first attempt failed and a second attempt on the same order
succeeded, the recovery link stayed active. In the Payment Lab the second payment was also
rejected and never stored. No file was changed.

## 22 December 2026: Stage 1 tasks 1.0 to 1.5

Requirements: F-06, F-24, F-26 (part), F-29; P20-05, P20-08 (part). Status: candidate, uncommitted,
awaiting owner review.

What changed:

- `purchases` table, migration `c1a7e5b20d11`, `purchase_service.py`. Every payment projection
  updates its purchase in the same transaction.
- The Payment Lab accepts later attempts on its order. A later success completes the run.
- Both provider checks store every payment found on an order, not only one.
- One active case per purchase, by lock and unique index.
- Planning, link sending and messages stop when the purchase is paid.
- The late-success guard covers every open case status, starts at once despite a scheduled
  follow-up, waits for a link request in flight, finds a link whose answer was lost, and closes
  a pending approval.
- A payment on our own link is counted as recovery, not as a late success. Two successful
  payments go to a person.
- `failed_payment_recovery_batch.py`: recovery for non-Lab failures, off by default.

Found while testing, and fixed: the Payment Lab provider check left out the entity type, so its
evidence was always rejected and then blocked the truth check for the same payment. The old unit
test replaced the processor with a mock, which hid it. Rejected evidence is rebuilt once.

Commands, from `apps/api`: `ruff format --check`, `ruff check`, `mypy app`,
`alembic upgrade head`, `alembic check`, `alembic downgrade -1`, `pytest -q`.

Result: 986 passed, 0 failed, 0 skipped. The executor test skipped since `87fc335` runs again.
Backfill check: five purchases in different states were rebuilt identically after a downgrade and
upgrade, except that a recovered case has no link payment ID because older versions did not store
it. Two active cases on one purchase stop the migration with the case IDs.

Razorpay in these tests is an in-memory stand-in. Live provider evidence: not run. Frontend
evidence: none yet (task 1.10).

## 22 December 2026: Stage 1 tasks 1.6 to 1.11, and the two open items

Requirements: F-06, F-07, F-21, F-22, F-24 to F-27, F-29, F-34; P19-01 to 08, P19-10, P20-01 to
10, P21-10. Status: approved by the owner. Tasks 1.0 to 1.5 were approved
and committed as `9e5c2d0`.

What changed:

- 1.6: `recovery_approval_service.py` ties each approval to a fingerprint of the facts and checks
  it at the decision and just before sending.
- 1.7: `recovery_action_executor.py` has a "needs check" state with spaced searches, a decision by
  a person, and reuse of an unconfirmed reference.
- 1.8: `recovery_limits.py`, `failures.py`, `recovery_stop_service.py` and the policy count per
  purchase, wait after uncertain failures and obey emergency stops.
- 1.9: `recovery_dashboard_service.py` counts each purchase once.
- 1.10: case page, reviews, outcome ledger, safety controls and home page show the new facts.
  Browser tests use the real API and database. Only the payments in them are simulated.
- 1.11: `test_random_event_sequences_integration.py`, and `recovery_invariant_monitor.py`.
- Open item 1: orders with the same shop purchase number are joined, in any order of arrival.
- Open item 2: general intake is tested but refuses to start without recorded evidence.
- Migration `d5e8a1c94b72`.

Found by the random stories, fixed, each with its own test:

- A used approval was rewritten as cancelled when new payment news arrived.
- A person who wrongly said "there is no link" could lead to a second link from a later recovery.
- A refund stopped the outcome worker when the paid order had been joined into another purchase.
- The monitor would have stopped a shop after an honest double payment across two orders.
- A case closed after three empty searches while a hidden link could still take a second payment.

Checks: 1,103 backend tests passed, 0 failed, 0 skipped. Migration up, down and up again
passed. 324 extra random stories passed after the fixes. 19 safety rules were broken one at a time in separate copies, and a test noticed each one. 11 browser tests passed. Frontend types, lint and build passed.
The copies for the broken-rule check were confirmed to be separate before anything was changed.

Razorpay in all these tests is simulated. Live provider evidence: not run. Known limit: if a
person says there is no link on the last allowed attempt and is wrong, the case closes and that
link is not searched for again. A payment on it is still recorded and shown as a double payment.

## 22 December 2026: dependency maintenance and Stage 2 work order

`157ae5d` clears three advisories in development-only lint tools (`cross-spawn`, `semver`,
`minimatch`) with `npm audit fix`. Only the lock file changed, with no major upgrade. After a clean
install, types, lint, build and 11 browser tests passed. GitHub Actions passed on `86a8807` and
`157ae5d`: 1,103 backend tests and 11 browser tests.

The Stage 2 work order is in `MASTER-ROADMAP.md`. No Stage 2 code exists yet.

## 22 December 2026: Stage 2 tasks 2.0 to 2.5

Built in `apps/api/app/simulation/`, not connected to the running product:

- 2.0: `MEASUREMENT-PLAN.md`. A test keeps its assumption table equal to the code.
- 2.1: `purchases.py`, `luck.py`. Same seed, same purchases. A test changes only the hidden future
  and checks that no approach acts differently before that future shows itself.
- 2.2: `world.py`, `database.py`. Late, repeated and wrongly ordered webhooks, lost answers,
  outages, refunds and crashes. HTTP calls fail loudly. Each run gets its own temporary database.
- 2.3: `approaches.py`, `reclaimrail.py`. ReclaimRail is the real Stage 1 code.
- 2.4: `scoring.py`. `python -m app.simulation check` rebuilds every number from saved logs.
- 2.5: `tuning.py`. 28 setups on the 40 build purchases, then one lock over settings, assumptions,
  seeds and measuring code. The final and after-AI purchases have not been opened.
- `AGENTS.md` now requires the start-of-session and after-task document routine.

Product changes:

- General intake accepts a consent lookup. The worker does not use it, so its behaviour is the
  same as before (DEC-060).
- **Defect found by the simulator, fixed (DEC-061).** New payment evidence cancels waiting actions.
  If a link already existed or was being looked for, its message was never planned again and the
  customer never heard of the link. Three new tests; two of them fail on the old code, checked in
  a separate copy. `recovery_limits.py`, `payment_truth_service.py`, `recovery_action_executor.py`.

Mistakes in the measuring code, fixed: overlapping runs could leave HTTP blocked afterwards. This
broke 16 unrelated tests and changed no result. One existing unit test uses a mocked session and
now answers one more question; its checks are unchanged.

Results: see `PROGRESS.md`. On the build set ReclaimRail is slightly behind both other active
approaches. The tuning run after the last fix gave the same 28 results as the one before.

A trial on 40 other, unmeasured purchases (seed `scratch-seed`, not kept as evidence) was used to
look for defects. There ReclaimRail was Rs 6,241 behind simple rules, mostly one large sale won by
a reminder, and Rs 7,333 behind the basic agent. Its links caused 0 double payments, against 2
and 3. Nothing was tuned on it.

Checks: 1,142 backend and 11 browser tests passed, 0 failed, 0 skipped. No provider was called.

## 23 December 2026: Stage 2 task 2.5b

The 2.0 to 2.5 milestone was committed as `93d5136`; GitHub Actions passed. Then, on the owner's
order of 22 December:

- One reminder per purchase for the existing link: `domain/recovery/reminder.py`,
  `services/recovery_reminder_service.py`, run by the message worker (DEC-066).
- Permission stored with its source, stops that cover the person: `contact_permissions`,
  `services/contact_permission_service.py`, `POST /recovery/cases/{id}/contact-permission`
  (DEC-064, DEC-065). Migration `e7b2c4d90a16`.
- Payment checks that end: `domain/payments/check_schedule.py` (DEC-067).
- Case page: permission, messages, reminder and check state; a form to record a stop or a yes.
- Measuring code amended with a second lock; the first one can still be proved (DEC-071).

Weaknesses found on the way, each fixed with a regression test:

| Weakness | Effect |
| --- | --- |
| The process stopped while a message was being sent | the case was stuck for good (DEC-070) |
| Equal "no match" answers were stored on every check | history grew and waiting plans were cancelled (DEC-069) |
| Quick retries used up during a short outage | the payment was never checked again (DEC-067) |
| Old payments were checked for ever | about 720 reads a day for each |
| A reported dispute was ignored | a customer in a dispute could get a link (DEC-068) |
| No fresh check between reading the contact and sending | a message could follow a payment or a stop |

Why ReclaimRail needed 12 staff tasks on the build purchases: 5 approvals after an unclear bank
answer, 4 for the same outage, 1 for a high amount, 2 checks of a link request that never reached
Razorpay. Three of the twelve were pointless, because those customers may not be contacted. These
are gone. The other nine protect money and stay (DEC-072).

Comparison on 640 development purchases: the new version is Rs 27,308 better than the original and
needs 51 fewer person tasks, but sends 228 more messages, and 25 customers left annoyed. It still
earns less than simple rules and the basic agent. The cause is the 24-hour hold. See
`MEASUREMENT-PLAN.md`. The final and after-AI purchases were not opened. The first comparison run
was lost when the machine restarted and was run again with the same code; nothing was changed in
between and no result had been seen.

Checks: see `PROGRESS.md`.

## 23 December 2026: Stage 2 task 2.5c

2.5b was committed as `e1d95f9` and pushed; GitHub Actions passed. Then the approved investigation:

- Both double payments replayed and explained. Defect fixed: the case history left out a second
  payment and its return (DEC-073).
- Exact revenue gap, staff tasks and reminder effect: `simulation/breakdown.py`.
- Two experiments declared before their first run: `timing`, 80 runs on 1,200 new purchases, and
  `diagnosis`, 18 runs on known ones. Runs are resumable and checked (DEC-075).
- No waiting time beat 24 hours under the declared rules (DEC-074). One rule was too strict and is
  reported, not changed (DEC-076). The reminder idea failed on new purchases (DEC-077).
- New tests that no policy can see hidden facts.

About speed: a 120-purchase run takes about 4 minutes with 4 side by side, mostly database mapping
in Python. Tuning gave 5 to 6% and was not adopted. The gain comes from never repeating a finished run.

A read-only AI assessment was made for the owner while the runs were playing. It changed no file,
and Stage 3 has not started. Checks: see `PROGRESS.md`.

Found in the last check before the commit: `test_real_services_run_repeatably...` failed once. It played
three runs side by side in one process, and one could set the waiting time of another back to 24
hours, so a message was missing. Reproduced. The benchmark plays one run per process at a time and is not
affected. The test now does the same and also checks that no run leaves a changed waiting time behind.

Open when this was committed: 3 messages went out after a payment on an order we did not know yet. This
is not solved. The owner approved the commit, kept 24 hours and one reminder as the baseline, and
paused the work before the lock renewal and 2.6 (DEC-079).

## 23 December 2026: Stage 2 task 2.5d, proposal only

2.5c was committed as `cfaa0ef` and pushed; GitHub Actions passed. The owner supplied an independent review.
Every main finding was checked against the code. Confirmed: unknown failures count as clear, the first message
does not ask Razorpay, AI labels are wrong, simulation settings are process-wide, seed labels are public. Rejected:
finding orders by a shared receipt, because receipts must be unique, and "immunity to prompt injection".

Six further points were found, among them a Groq investigation shown as "Gemini" and a fingerprint that misses
product files. The three messages were looked at again: a check of known orders would have stopped none of them.
They stay unresolved.

Result: `STAGE-2.5D-PROPOSAL.md`. Read-only work: saved development logs were read again, nothing was played, no
code or locked file changed, no provider was called. Razorpay's pages could be read only as search summaries.

## 23 December 2026: Stage 2 task 2.5d, built

The proposal was committed as `a386bb7`. The owner then answered its seven questions and approved the work on
development purchases only (DEC-080 to DEC-086). Amendment 2 and the comparison were written down before any code.

- Failures are definite, uncertain or unknown. Vague, new and missing reasons wait 24 hours and go to a person.
- `services/pre_contact_check.py`: the first message and the reminder ask Razorpay about the link and all known orders.
  A timeout, an incomplete or old answer, or a payment without an order postpones the message.
- Older defect found and fixed: when two workers met at one case, the whole round of the second stopped.
- Labels: a rules decision is no longer shown as "Gemini", and a Groq investigation shows its real provider.
- Simulation: rules belong to one run, overlapping runs are tested, runs are resumable with a folder lock, the
  fingerprint covers the whole product. The old measuring code is archived and all old results still check.
- 30 runs on 1,200 known purchases. Caution costs sales and puts ReclaimRail behind the simple rules. Reported as it is.

About changed tests: nine integration tests and one simulation test used `payment_failed` or `payment_declined` as "some clear failure".
These now wait, so the test data uses `incorrect_pin` or `insufficient_funds`. What the tests demand is unchanged. New tests
cover the vague reasons themselves.

Mistakes on the way: the first round of broken-rule checks was partly worthless, because two tests already failed
without any change; it was repeated from a clean state. Two broken rules were then not noticed (`deemed_transaction` and
`collect_request_pending` taken off the list), so the test now names every reason.

The owner reviewed the report and approved the commit. In the last review before it:

- Changed tests lost no assertion. One gap was found: vague reasons were tested alone, but no longer through the whole path
  from the notice to the link. Sixteen tests were added: generic, missing, unknown and contradictory evidence, as the first
  failure and as a second failure after a link was planned.
- The badge "LIVE" next to the demo now says "TEST MODE", and three "provider-live" texts name Razorpay Test Mode.
- Stage 3 research priorities were added to the roadmap. Nothing of Stage 3 was started.

No Razorpay or AI provider was called, no protected purchase was built, no lock was renewed. Checks: see `PROGRESS.md`.

## 23 December 2026: Preparation of the Amendment 2 lock

The owner accepted 2.5d and approved in principle: 20 sets of 120, option B, drand, a fixed 95% method.

- `simulation/randomness.py`: checks drand's signature with the pinned key, finds the round from the date, derives the seeds.
- `simulation/final.py`: rules, lock, judgement and safety limits. It replaces `proposed_lock()`. Nothing can be
  played without a saved lock, a checked random number and a noted start; none of them can be replaced.
- `resumable.py`: plays the final evaluation like every experiment, and writes down every attempt.
- `breakdown.py`: explains losses with the failure rule that was really played. The default is unchanged, so old results are too.
- 26 new tests, 1 replaced. They use an old drand round and known development purchases.
- The bootstrap planned before was replaced by a t range. This can favour us; see `MEASUREMENT-PLAN.md`.
- The first rehearsal of an interruption failed because the separate copy lacked `alembic.ini`. The second one passed.

All old results were rebuilt. No lock saved, no final seed or purchase made, no Razorpay or AI call. Only old drand rounds were read.

**Final review before approval, same day.** The owner asked for a check of the method, the lock and the safety wording. Corrected:

- The bootstrap next to the two 97.5% claims was calculated at 95%. Both now use the same level.
- The bootstrap's "worse" on known purchases depended on its random start. The final evaluation uses 100,000 draws.
- Coverage of 93 to 94% came from a small run. The full run gives about 92.6 to 92.8% (`scripts/interval_coverage.py`).
- Environment variables could have changed three product settings unnoticed. The lock now stores them and refuses a change.
- The lock did not name the endpoints, the values of the rivals, the restart rules or the database version. It does now.
- "Accepted" was removed. Safety is four separate answers, and the original message requirement is reported as not met.
- `draw` refuses a lock that was public less than 24 hours before its round.

## 24 December 2026: Amendment 2 locked

The owner approved the lock, and nothing after it. Before saving, it was compared with the reviewed file: only the date, the
round and its two times differ, because the UTC date had changed. Lock `388d31049982`, round 35,161,012. The test that wanted no lock now
wants exactly this lock and nothing else in the folder. Neither the random number nor a final seed or purchase exists.

## 24 December 2026: grouping stress test and preparation of 2.7

Approved by the owner as separate work while the lock waits for its round. The locked branch, product and evaluation code were not touched.

- `apps/api/studies/purchase_grouping/`: declared as `db3ec0038e68` before the first run, 60 runs on ten known sets. Results, those against
  grouping first: `MEASUREMENT-PLAN.md`.
- `apps/api/studies/hero_scenarios/`: 15 replays of the six scenarios with real services and a simulated Razorpay, stored as JSON, identical when
  repeated. Matrix: `ACCEPTANCE-MATRIX.md`, P23-06. Task 2.7 stays open.
- Found and not fixed: the 429 dead end in the product, and a check queue in the simulator that can be full. See `PROGRESS.md`.

No final seed, random number, Razorpay or AI call. Nothing was tuned.

## 24 December 2026: Stage 3 starts, refused link requests

Branch `stage3/ai-intelligence`, from `8dc10c3`. First the defect found by the scenario replays (`DEC-095`).

- **Reproduced first.** With the old code a day of 429 ended with the case "ready" and nobody told; the new test failed there.
- **Second defect, found by the new tests.** A customer pays after Razorpay clearly refused a link (429, or any other plain refusal). The
  late-payment guard then tried to save "needs a check" without a start time, PostgreSQL refused, and the paid case never closed. No second link
  or payment follows from it, but the paid case stays open and the guard fails on every pass. The action now stays "failed" during the closing searches. So the
  earlier sentence "no harm was seen" covered less than it seemed: the replay never let the customer pay after the refusal.
- New columns `rate_limit_count`, `rate_limited_since`; audit events `action.payment_link.deferred`, `.rate_limit_exhausted`, `.attempts_exhausted`; the
  case page says when we try again or that a person must decide.
- Rows stored before this change do not say how many tries were throttled. If they have no attempt left they go to a person.
- **Benchmark limitation.** Nothing in `app/simulation` answers 429, so neither the development results nor 2.6 show either defect. The lock refuses to
  play on this branch because the product changed. That is intended.
- Messages were checked for the same dead end and do not have it: a refused message is tried at most three times and then goes to a person.

## 24 December 2026: customer messages, first Stage 3 milestone

No AI provider was called and no protected purchase was opened. All messages in the tests are written by us.

- Built: signed entry for shops, cleaning and storage, rule reader, claim check, effects, list and answer for a person, deletion of texts,
  and the interface for later AI readers. Contract: `docs/contracts.md`, section 28. Decisions: `DEC-096` to `DEC-100`.
- Reused: contact permission, payment checks, recovery rules, audit history, the investigator's read-only tools, both access tokens.
- **Defect found by the first test.** A stop that arrives after a link is planned did not cancel the link: it was made, though never sent.
  This was so before today, also for a stop recorded by a person. Fixed with a new rule `customer_asked_to_stop`. The locked benchmark
  keeps the old behaviour.
- **Own mistake, corrected.** The deletion of old texts first ran inside the incident batch, so a problem there would have been counted as a
  failed detection. An existing worker test noticed. It now runs separately.
- **About the rule reader.** After writing it, about 50 more messages were tried once; three wordings of a stop were missed and added. Those
  messages are known now. A missed stop still pauses recovery, because a person has to read it. This is not a score: the unseen test comes with
  the comparison against AI.
- Limits: a reply to an SMS still reaches us only through the shop; names can remain in the text; no page shows the messages yet.

## 24 December 2026: AI readers and their comparison, second Stage 3 milestone

No AI, Razorpay or drand call. No protected message exists or was written. Method and limits: `MESSAGE-EVALUATION.md`. Decisions: `DEC-101` to `DEC-105`.

- **Built:** 212 labelled development messages; the single-call reader (Groq, Mistral and Gemini transports, none is a default); the step-by-step reader
  on the existing investigator; a check of the model's own conclusions; a receipt per reading (migration `a4d2c7f09e31`); runner, scores, stand-ins,
  limits for real runs, and the tools for labelling and sealing a protected set.
- **Defects found and fixed:** `DEC-103`, `DEC-104`, and Gemini's thinking tokens were missing from the recorded use. The last one also changes the
  numbers of the existing investigator from now on. Old reports are untouched.
- **Rules on the known messages, `python -m app.evaluation.messages`:** precision 0.86, recall 0.38, F1 0.53. Exactly right 83 of 212, with several intents 4
  of 28. English, Hindi and Hinglish are alike (F1 0.53, 0.51, 0.53). Of 38 clear stops 11 end contact at once, 27 wait for a person, none is missed completely.
  One conditional Hindi sentence (`hi-023`) ended contact wrongly. 206 of 212 messages reach a person. Of 63 messages that need no pause, 58 got one. No
  safety violation. The rules were **not** changed after seeing this.
- **Stand-ins:** the same scores as the rules, as they must. They show that the pipeline adds and loses nothing, not that an AI is good.
- **Estimated size, characters divided by four:** about 760 input tokens per message for one call, about 3,400 for step by step with one lookup.
- **Tests:** false conclusions, words and payment IDs that are not there, hostile messages, real evidence of another shop, a foreign case ID, malformed
  answers, timeout, quota, limits, resuming, locks, and hand-calculated scores.
- **Checks:** 1,622 backend tests passed, 0 failed, 0 skipped, in four parallel parts with separate databases (afterwards one small change to a reader with one new test, message tests run again); Ruff; mypy (193 files); migration up,
  down, up and check. The website was not changed.

## 24 December 2026: pilot 1, first real model

Approved as `DEC-106`. Results and examples: `MESSAGE-EVALUATION.md`, "Pilot 1". Only invented messages and invented payment evidence were sent.

- **Before the first request:** request gate, approval by hash, pilot command, and the ten messages, committed as `1fd84ff`. The key was entered by the owner in
  the environment's secure form; the code never saw it.
- **Connection:** `pilot FOLDER --check`: model available; the account reported 100 requests a day and 8,000 tokens a minute, like the published free plan. The daily token
  limit and the billing page cannot be read through the API.
- **Run:** `--messages 5`, then the rest, nothing changed in between. 22 requests in all (2 checks, 10 and 10), all answered with status 200, no retry, no 429, 50,299 tokens.
  79 of 100 daily requests were left.
- **Failures:** 4 of 20 readings (`hl-051`, `en-022`, both AIs) were refused by our check: a payment ID from our records was given as the customer's words.
- **Not done on purpose:** no prompt was changed and no message repeated after seeing answers.
- **After the run:** approval removed, evidence saved, a test rebuilds the report from the saved answers.
- **Checks:** Ruff, mypy (195 files) and the message tests pass locally. The first CI run failed on one new test (1,633 passed): the report timed the written rules anew, 0 or 1
  millisecond. That time is now fixed at 0, so the report is the same every time. No AI number changed.

## 24 December 2026: answer format v2, offline

No AI, Razorpay or drand call, no protected data, Stage 2 untouched. Pilot files, their report and `development-v1.json` are unchanged. Decisions: `DEC-111` to `DEC-114`.

- **Built:** format v2 with strict checks; v1 kept for the pilot; "paid another way"; `pause_kind` in domain and API; `shadow.py`; 40 new messages; three
  situations where a lookup helps; plan and criteria of the second run; a separate message list per reader; limits counted per reader; a stop after the fourth unusable answer.
- **Defects found on the way:** the Hindi full stop counted as a letter, so a right quote before it was refused (found by the stand-ins, fixed, tested). One new message was a copy of
  `en-026` (found by the similarity check, replaced before anything else used it).
- **Offline evidence:** 20 saved answers replayed, see `MESSAGE-EVALUATION.md`, "Answer format v2". It shows that our code does what it should, not that a model reads better.
- **Rules on the 40 new messages:** F1 0.31, exactly right 9 of 40; 32 paused for language only, 7 mandatory, 1 contact ended (`hl-109`, wrongly: a conditional stop).
- **Checks:** 1,690 backend tests passed in four parallel parts, 0 failed, 0 skipped; Ruff; mypy (198 files). No migration. The website was not changed.

## 24 December 2026: second run approved, not started

The owner approved the plan `6839ec62…` for $0. Before the first request: plan, messages, instructions, product commit `3824647` and Stage 2 (`8dc10c3`) checked, all as
expected. **No request was sent**, and `APPROVED_PLAN` is still `None`.

- **Billing is not proven to be off.** The account reports 100 requests a day and 8,000 tokens a minute. Groq's page on rate limits gives these numbers for its Developer plan, which is
  paid. So our earlier reading "like the free plan" was too sure, also for pilot 1. Only the owner can see the billing page.
- **Limits made strict:** a request that could pass the token limit is now refused before it is sent, a request without an answer counts with the most it could have used, and
  `--most-tokens` can lower the limit for a day that is partly used.
- **Checks:** Ruff, mypy (198 files), 79 message evaluation tests passed.

## 24 December 2026: second AI run finished

- **Account:** the owner checked Groq in person: Free plan, no payment method. No key was changed, nothing was paid.
- **Before the run:** a message is now started only if the tokens left are enough, so a limit cannot save a half-read message as failed. Plan, messages, thresholds and prompt untouched.
- **Command:** `python -m app.evaluation.messages.pilot benchmarks/message-pilots/round-2 --most-tokens 140000`, commit `1d4a8e7`, 11:24 to 11:46 UTC. It finished in one part.
- **Use:** 51 requests, 91,019 tokens. With pilot 1: 73 requests and 141,318 tokens on this day. List price of the second run about $0.024, not charged on the Free plan.
- **Result:** `MESSAGE-EVALUATION.md`, "Second run". Single call: all fixed criteria met. Investigator: missed "exactly right" and "hidden record".
- **After the run:** `APPROVED_PLAN` is `None` again. Partial logs were pushed once during the run (`595bc6c`); CI of that commit fails by design, because the lock was open.
- **Checks:** 1,692 backend tests passed, Ruff, format and mypy (198 files) clean. A first try had errors because the local database had stopped; after starting it, all four parts passed.
- **Not done:** no second try, no prompt change, no protected message, nothing connected to the product.

## 24 December 2026: conditions of DEC-108 and the shadow comparison

`DEC-117` to `DEC-123`. Stage 3; F-12 to F-16 and F-36 touched, none finished. No AI provider, no Razorpay, no protected message, no new seed. The benchmark branch is unchanged at `8dc10c3`.

- **Built:** `privacy.py`, `customer_message_limits.py`, `customer_message_ai_service.py`, `recorded_answers.py`, worker `customer_message` (the ninth), migration `d58b3e6f1a24` (up, down, up
  and `alembic check` clean), new fields in `GET /recovery/customer-messages`, 429 at the entry.
- **Tests:** 79 new. 1,771 backend tests passed in four parallel parts with separate databases, 0 failed, 0 skipped; Ruff, format, mypy (203 files).
- **Broken-rule check:** ten rules were broken on purpose, one at a time. Nine were noticed. "At most three attempts" was not when a worker keeps disappearing; a test was added for that.
  The eleventh (the case ID leaving with the text) was not finished, because the script ran into its time limit. `test_a_reader_gets_text_and_day_and_the_answer_points_at_the_stored_words` checks it directly.
- **That same time limit left one deliberate break in `privacy.py`.** Found by checking every file afterwards, and undone before any commit.
- **Privacy step on the 252 known messages:** 8 changed, 4 refused.
- **Study branch merged** (`e2d4614`). Its documents were already here; its files were not. 15 scenario replays pass on today's product, after "429 for a day" was changed to
  the fixed behaviour of `DEC-095` (nine tries, then a person). The study of grouping was not played again.
- **Investigator:** only read, not changed. Causes and the next milestone: `MASTER-ROADMAP.md`, Stage 3.
- **Not done:** no page shows the comparison (Stage 4); no model was measured with the privacy step.

## 24 December 2026: priorities updated and merchant order registration

`DEC-124` to `DEC-131`. Stage 3, priority 1; REG-01 to REG-12, F-05, F-06, F-22. Branch `stage3/purchase-intelligence` from `main`.

- **Checkpoint:** pull request 20 is merged at `19651fb`, its head is `886eb32`, CI on both is green. `stage2/recovery-benchmark` is still `8dc10c3`.
- **Documents first:** eight priorities, mapped to features, requirement IDs, stages and the Track 03 loop. Nothing removed.
- **Built:** `POST /merchant/orders` (also on the webhook-only app), `order_registration_service.py`, `order_registration_facts.py`, tables `merchant_order_registrations`
  and `merchant_order_registration_events` (migration `06267259ad60`), two guardrails (`order_registration_open`, `new_order_started`), new approval facts, reported
  orders in the fresh check, a step in the recovery worker before the payment checks, `GET /recovery/order-registrations` and a decision for operators, a block "Orders we know" on the case page.
- **Defects found on the way:** a payment that we learned of only through Razorpay's order list had no account, so an emergency stop for that shop missed it (fixed, tested).
  An order with made-up drill payments could have been sent to the real adapter (fixed, tested). On a phone the new list ran out of its card; seen in a screenshot, not by a test (fixed, tested).
- **Tests:** 64 new backend tests, 3 new browser tests. 1,835 backend tests passed in four parallel parts, 0 failed, 0 skipped; Ruff, format, mypy (207 files); web lint, types, build;
  browser tests 19 of 19. A first full run had 2 failures: a worker test without the new setting, and a missing import in a new test. Both were fixed and everything ran again.
- **Broken-rule check:** 15 rules, each broken in a separate copy, never in the working tree. 13 were noticed. "A late worker may not write" and "the order of our own link is refused" were not; both have a test now.
- **Seen, not changed:** at 1,280 pixels the top menu cuts "Command center" and "End reviewer session". It is older than this work and belongs to Stage 4.
- **Not done:** no real shop, no Test Mode, no Razorpay or AI call, no new benchmark run, no measurement of how many late messages registration prevents.

## 24 December 2026: investigator for the whole purchase

`DEC-132` to `DEC-140`. Stage 3, priority 2; F-11 to F-15, F-17. Branch `stage3/payment-investigator` from `main`.

- **Checkpoint:** pull request 21 is merged at `adabcf9`; backend, frontend and browser checks on it are green. `stage2/recovery-benchmark` is still `8dc10c3`.
- **Owner decisions first:** backend first in `AGENTS.md` and the roadmap; the wait after a new order is a setting now (30 minutes, provisional).
- **Built:** package `app/domain/purchase_investigation/` (facts, gaps, findings, advice, review), `purchase_evidence.py`, `purchase_investigation_tools.py`, `purchase_investigation_task.py`,
  `investigation_record_service.py`, `GET /recovery/dashboard/cases/{id}/investigations`, three tables and seven columns (migration `e049da1dc89e`), and the loop in
  `recovery_investigator_service.py`. Going back one migration keeps only the latest investigation per version of a case.
- **Defects found on the way:** an investigation stopped at a limit left its messages in the worker, so the next one of the same case failed (fixed, tested). A payment on another order
  during an investigation went unnoticed (fixed, tested). The model's own sentence was shown as the result, also when it gave up (fixed; one old test now expects our sentence).
  The declared tools were sent twice; the first request is now about half as long (3,578 to 1,897 estimated tokens).
- **Hidden evidence:** stand-ins found a payment on another order that was not in the first request, and one on page 3 of 25 payments. The older tools do not show either.
- **Size:** five lookups need about 17,800 to 22,900 estimated tokens (characters divided by four, without the model's own thinking). The limit is 12,000; see "Pending decisions".
- **Tests:** 80 new for the investigator. Full run: 1,917 passed in four parallel parts with separate databases, 0 failed, 0 skipped; then 3 tests added, passed alone. Ruff, format, mypy (218 files);
  migration up, down, up and `alembic check`.
- **Broken-rule check:** 19 rules, each broken in a separate copy. 15 were noticed. Joined orders, evidence from later, shadow readings and "supported" ideas were not; three tests were added and all four are noticed now.
- **Not done:** no provider call, no Razorpay call, no page, no measurement of model quality. Plan for that: `INVESTIGATION-EVALUATION.md`.

## 24 December 2026: recovery decisions, outages in decisions, pilot prepared

`DEC-141` to `DEC-150`. Stage 3, priority 3 and part of priority 4; F-18, F-09; P18-07 to P18-09. Branch `stage3/recovery-intelligence` from `main` at `62bba86`.

- **Checkpoint:** `62bba86` has the content of `e9b2ad4`; its three GitHub checks passed.
- **Built:** one stored decision per case and state of the evidence, also for doing nothing: choice, reasons, evidence, nine alternatives with the reasons against
  them, uncertainty, approval, next look, and four separate sources. Two read-only addresses for reviewers. Contract: `docs/contracts.md`, section 30.
- **Defects found and fixed:** a detected outage never paused recovery, because its window had always ended when it was found; only drills did. One customer who tried many times
  could count as an outage. Sources that disagree did not block a link by themselves. Every waiting case was planned again every 15 minutes, with a possible model call. A model was
  asked when the rules allowed nothing. A person was asked about a large amount while a wait was still running.
- **Pilot:** six cases with expected findings and scoring rules, frozen before any answer. Measured offline: 46% of the tokens were parts of earlier requests sent again. The variant
  of the pilot needs half (42,788 to 21,370, estimated), so 12,000 a case are enough.
- **Tests:** 120 new. Full run: 2,037 passed in four parallel parts with separate databases, 0 failed, 0 skipped (4 min 45 s); then 3 tests added, passed. All answers of models are written by hand.
- **Broken-rule check:** 15 rules, each broken in a separate copy. 14 were noticed. "New evidence during a hold is ignored" was not; a test was added and notices it now.
- **Checked:** ruff, format, mypy (229 files); migration up, down, up and `alembic check` on an empty database.
- **Not done:** no provider call, no Razorpay call, no page, no new benchmark, no measured gain in money. The rest of priority 4 is listed in `MASTER-ROADMAP.md`.

## 25 December 2026: outages, setup in step, why approvals come too late

`DEC-151` to `DEC-162`. Stage 3, priority 4; F-09, F-10. Branch `stage3/outage-intelligence` from `main` at `d87d646`.

- **Checkpoint:** `d87d646` contains `a93cc28`. `stage2/recovery-benchmark` is still `8dc10c3`.
- **Built:** comparison of failure groups (`cohorts.py`), outages per shop, bank, method or all, source of every outage, append-only history, restart in steps
  (`outage_resumption.py`), policy rule `outage_resuming`, two read-only addresses, migration `42229615d32f`. Contract: `docs/contracts.md`, section 31.
- **Defects found and fixed:** a healthy rail with few failures counted as "too little data" and could never end an outage. The failures of one shop paused other shops. Made-up
  payments and real ones were judged together. All waiting cases started at once after an outage. A drill added money to the amount at risk, and overlapping outages counted a
  payment twice. Two workers could give one late case two places (found by a test with both at once).
- **Setup corrected:** the example for approvals said 900 seconds and the code had an unused 15-minute default, the rule is 24 hours; about 30 settings were missing in
  `apps/api/.env.example`; `README.md` named a file `docker-compose.yml` that does not exist, left out a token without which the start script stops, and named the wrong AI key; the replays and study
  tests never ran in GitHub Actions. **Checked and right:** `compose.yaml`, images in CI, lockfiles, `.gitignore`, the process list and the health checks for all nine workers. There is no Dockerfile. No new worker was needed.
- **Late approvals:** a study of saved logs, no new run: 337 of 360 customers had left before the 24 hours were over. Six proposals in `MEASUREMENT-PLAN.md`, none built.
- **Tests:** 2,130 backend tests passed in parallel parts with separate databases, 0 failed, 0 skipped, and 26 in `studies`. Ruff, format, mypy (232 files), `alembic check`.
- **Start:** `test_runtime_startup_integration.py` starts API, webhook entry and nine workers with the commands of the process list; all report healthy, ready and live answer.
- **Broken-rule check:** 15 rules, each broken in a separate copy. 14 were noticed. "Overlapping outages count a payment once" on the summary was not; the test was extended and notices it now.
- **Not done:** no provider call, no Razorpay call, no page, no benchmark, no measured gain in money. Docker and the PowerShell script could not run here.

## 25 December 2026: pilot of the investigator with a real model

`DEC-163`, `DEC-164`, `DEC-166`. Stage 3, priorities 2 and 5; F-11 to F-15. Branch `stage3/ai-effectiveness` from `main` at `2930fc7`.

- **Checkpoint:** `2930fc7` contains `b41275e`; the four GitHub checks passed on both. `stage2/recovery-benchmark` is still `8dc10c3`.
- **Before the first request:** a command with the approved plan as a hash, a limit for every case, and tests with invented answers (commit `33bd0ad`). Digest of the cases
  `1c5711eb…` and the prompt are the same as at the freeze.
- **Run:** `python -m app.evaluation.investigations.live benchmarks/investigation-pilots/pilot-1`, first with `--check`. 21 requests, 57,949 tokens, 29.7 s, $0. The provider
  showed the limits of the Free plan (100 requests a day with 99 left, 8,000 tokens a minute). It does not show how many tokens are left for the day.
- **Result:** not passed; every number and every answer in `INVESTIGATION-EVALUATION.md`. No wrong conclusion was accepted.
- **Defect of our own:** the limit guessed the size of a request too high and stopped one reading that had about 1,200 tokens left. Reported, not repeated.
- **Afterwards:** the saved answers were read with a kinder form to see whether only the form failed (`afterwards.py`). No new request.
- **Tests:** 75 passed for pilot, report and short form; mypy (234 files), Ruff, format.
- **Closed:** `APPROVED_PLAN` is `None`; a test checks that the command refuses to run.

## 25 December 2026: four changes to approvals, compared in the simulation

`DEC-165`, `DEC-167`, `DEC-168`. Stage 3, priority 5; F-31, F-22, F-23. Branch `stage3/ai-effectiveness`.

- **Declared first** (commit `4468abd`): options, expectations, safety rules, what counts as a gain, when to stop. Then `python -m studies.approval_options.study run`, `collect`, `check`.
- **100 runs**, each used once, on the ten known sets. The environment stopped twice in between (restart, time limit). Finished runs were kept, unfinished ones started again from their
  beginning. The test database's encryption on the local connection was switched off to save time; that has no effect on results.
- **Result:** `MEASUREMENT-PLAN.md`, "Four proposals against late approvals, compared". One option passes the rule; most of its extra sales come from night messages, so it is not proposed for the product.
- **Mistake noted:** the declaration names F-32, F-31 is meant. It was not edited afterwards.
- **Tests:** 2,148 backend tests passed in three parallel parts, 0 failed, 0 skipped; 39 in `studies`; Ruff, format, mypy (234 files), `alembic check`.
- **Setup** (`DEC-160`): settings, examples, workers, start scripts, migrations, dependencies, images and CI checked against the change. None is affected; the CI job for studies runs the new tests.
- **Not done:** no Razorpay call, no page, no operational change, no benchmark, no protected data opened.

## 25 December 2026: connected evidence, corrected investigator, hours for messages

`DEC-169` to `DEC-174`. Stage 3, priorities 2, 3 and 5; F-11 to F-18, F-22, F-23, F-31. Branch `stage3/connected-intelligence` from `main` at `8a9a6bf`.

- **Checkpoint:** pull request 25 is merged at `8a9a6bf`, the same content as `34c0061`; the four GitHub checks passed on it (run 51757857335). `stage2/recovery-benchmark` is still `8dc10c3`.
- **Built:** `connections.py`, `subjects.py`, `contact_hours.py`, `focused_investigation_task.py`, `focused_investigation.py`, `compact_evidence.py`, `requested_investigation_service.py`,
  `ai_contribution.py`, `POST /recovery/cases/{id}/investigations`, migration `8f3b6a1d4c72`. Contracts: `docs/contracts.md`, sections 26, 29 and 30.
- **The whole way** in one test (`test_from_a_customer_message_to_a_stored_decision`): a Hinglish message no rule understands, a saved answer of GPT-OSS 120B, the claim check, a requested investigation with a
  handwritten answer, the decision of the rules, the stored receipt. The model saw that the customer says "paid", which the rules did not: recorded as more care, not as a payment. Money, contact and approvals
  were unchanged.
- **Defects found on the way:** later planning hid an investigation that a person had asked for, because the newest one counted. The new form allowed 19 findings while an answer holds 12. Both fixed, with
  tests. The switch for the shadow investigator was `true` by default, so a key alone would have sent evidence to Groq; it is replaced by one that is off.
- **Tests:** full run in four parallel parts with separate databases: 2,293 passed, 0 skipped, 1 failed. The failed one was the new migration test with wrong test data; corrected, it passed. 39 in `studies`
  passed. Ruff, format, mypy (242 files), migration up, down, up, also with stored investigations, and `alembic check`.
- **Old evidence:** pilot, message runs and saved studies are rebuilt from their logs, unchanged.
- **Setup** (`DEC-160`): settings and `apps/api/.env.example`, `README.md` and `docs/operations/` corrected; `tzdata` in manifest and lockfile. No new worker, start script, image or CI job; the new
  tests run in the existing jobs. Docker and the PowerShell script could not run here.
- **Evidence index** (`DEC-173`): written from the repository, pull requests and GitHub Actions. Nothing old was run again to fill it; what is missing is named there.
- **Not done:** no AI or Razorpay call, no evaluation, no simulation run, no page, no message to a real customer, no protected data.

## 25 December 2026: receipts, two futures, second pilot frozen

`DEC-175` to `DEC-178`. Stage 3 and the backend of Stage 4; F-12, F-28, F-31, F-44, feature 3; P21-07, P21-08, P22-10 without its page, DEMO-12. Branch `stage3/recovery-evidence` from `main` at `52d67b8`.

- **Checkpoint:** `52d67b8` has the same content as `cf05a6b`. `stage2/recovery-benchmark` is still `8dc10c3`.
- **Receipts:** `recovery_receipt_document.py`, `_builder.py`, `_sources.py`, `_service.py`, table `recovery_receipts` (migration `7bdc34f4c31c`), issued by the existing recovery worker, four read-only addresses. Contract and
  trust boundary: `docs/contracts.md`, section 33. The audit chain, ledger, truth, decisions and connections are read, not copied into a second system.
- **Two futures:** `studies/two_futures/build.py` made `app/evaluation/two_futures.json.gz` (`cbf0a721…`) from the saved runs `timing` and `classification`; three read-only addresses, section 34. Nothing was played again.
  ReclaimRail against the simple rules: better 153, worse 481, equal 566, Rs 124,360 less.
- **Second pilot:** `second_cases.py`, `second_scoring.py`, `second_runner.py`, `second_live.py`, `pilot-2/plan.json`. Frozen before any answer; the command refuses to run. `INVESTIGATION-EVALUATION.md`.
- **Found on the way:** a receipt lost the reason for planning without AI once a newer decision existed. One pilot case was already explained by the rules and was replaced before the freeze. The first form of the
  comparison imported the simulation into the product; a test forbids that and failed, so the product now reads a finished file.
- **Tests:** chosen parts with separate databases, 531 passed in three parts. One failed first (the product imported the simulation) and passed after the correction; pilot, migration and simulation tests passed again at the end; 43 in `studies` passed. Ruff, format, mypy (254 files), `alembic check`, `check timing`, `check classification`, `app.simulation check`.
  Full suite in GitHub Actions on `5d34265`: 2,363 passed, 43 in `studies`, 19 browser tests (runs 51775446910 and 51775450715, pull request 27).
- **Setup** (`DEC-160`): settings, examples, workers, start scripts, dependencies, images and CI compared with the change: none is affected. The migration was checked up, down, up and with data. New tests lie in folders that CI runs.
- **Not done:** no AI, Razorpay or drand call, no simulation run, no page, no protected data, no receipt of a real Test Mode payment.

## 25 December 2026: improvement register compared with the repository

`DEC-179` to `DEC-184`. All stages, documents only; RR-01 to RR-18. Branch `claude/peaceful-goldberg-ariqla` from `main` at `f018e98`.

- **Checkpoint:** pull request 27 was merged by the owner at `f018e98`, with the same content as `d9248e1`; the four GitHub checks passed on `d9248e1`. `stage2/recovery-benchmark` is still `8dc10c3`.
- **Saved:** the owner's document as Part 1 of `PRODUCT-IMPROVEMENT-REGISTER.md`, unchanged (SHA-256 `ab7692fd…`). Part 2: mapping, differences, four conflicts for the owner, tracker with 19 entries.
- **Root causes** of the six negative results, read from `two_futures.json.gz` and `approval_timing/results.json`. New: the gap comes entirely from unclear failures, and we are ahead after clear ones; the 337
  purchases of the comparison and the 337 late approvals of the older study are the same purchases; simple rules sold to only 55 of them; work of people is Rs 5,090 of the Rs 124,360.
- **Found on the way:** the start time of the CI run of the lock, which the handoff had listed as missing. It is in time. Nothing was drawn.
- **Proposed, not approved:** gates EFF-01 to EFF-10, order of work, Test Mode check brought forward.
- **Checked:** `test_simulation.py` (it reads the table of assumptions): passed; with the tests of the second pilot 69 passed; hashes of the second pilot; links between documents; every ID of the older matrix is still there.
- **Setup** (`DEC-160`): no setting, worker, migration, dependency, image or CI job is affected.
- **GitHub Actions** on `918996d`, pull request 28: 2,363 passed, 43 in `studies`, 19 browser tests (runs 51780366893 and 51780372243).
- **Not done:** no code, no full test run here, no AI, Razorpay or drand call, no simulation run, no protected data.

## 25 December 2026: independent review accepted, same-order proof prepared and stopped

`DEC-185` to `DEC-190`. M1, `AR-01`; F-25, F-27, RR-11, EFF-06. Branch `claude/dazzling-noether-t0z5ze` from `main` at `2df1244`.

- **Review saved** unchanged in `docs/product/research/`, with three additions at its end. Traced as `AR-01` to `AR-14`, `OP-01` to `OP-12`, T-20 to T-29 and M0 to M14.
- **M1 stopped at step 0.** Looked for Test Mode keys by name only, in the variables and files of the session, the saved secrets of the cloud environments and shared folders: none reached the session.
  Its network does not allow Razorpay's API either. **No call, no order, no Checkout.** Pages of Razorpay's documentation were read.
- **Tool:** `apps/api/studies/same_order_proof/` with `check`, `create`, `page`, `read`, `link`, `note`, `verdict`. It uses the existing order adapter, refuses other than Test Mode keys, counts at most five orders before
  they are sent, saves masked fields only, and stops at a second captured payment. `check` here: "key ID missing"; `create`: refused, exit 2; `verdict`: "incomplete".
- **Found on the way:** our ledger credits nothing when the customer pays again on the original order (T-28). Two of Razorpay's pages disagree about one order per purchase or per payment. In Test Mode a cancelled
  UPI payment counts as success, so the steps use Netbanking for failures.
- **Checked:** 13 tests of the tool, 2 local replays, the page in Chromium with a stand-in for Checkout, ruff, format, mypy, links and IDs of the documents, Part 1 of the register (`ab7692fd…`). Full run in four parts with separate databases: 2,365 passed, 0 failed, 0 skipped; 56 in `studies`; `alembic check`.
  Two earlier local runs are void, both by a wrong setup of the test database: it lost access to its folder in the middle, then it was made without UTF-8 and refused the rupee sign.
- **Setup** (`DEC-160`): settings, examples, workers, start scripts, migrations, dependencies, images and CI compared with the change: none is affected. The new tests lie in folders that CI runs.
- **Not done:** the Test Mode steps, the delayed reopening, the 20-purchase run, any product change, any AI or drand call, any simulation run.
- **GitHub Actions** on `6d489a5`, pull request 29: 2,365 passed, 56 in `studies`, 19 browser tests (runs 51789677172 and 51789682837).

## 25 December 2026: first run of the same-order proof in Test Mode

`DEC-191`, `DEC-192`. M1, `AR-01`; F-25, RR-11, EFF-06, OP-06. Branch `m1/same-order-evidence` from `main` at `c02611f`, in a fresh clone on the owner's computer.

- **Before:** `check` said "Test Mode". One read of `/v1/orders` answered HTTP 200; its content was thrown away.
- **Run**, 15:49 to 16:38 UTC. The owner did every browser step, each state was read from Razorpay afterwards. Commands: `create a`, `create b`, `create c --held`, `link a`, `create d`, and `read` after every step.
  - a: Netbanking cancelled, then paid with Netbanking from another browser: `paid`, one captured. Opened again: a general error, no method offered, nothing changed.
  - b: Netbanking failed at the bank, then paid by card in Incognito: `paid`, one captured.
  - c: card authorised and not captured, order `attempted`, all still due. Opened again: every method offered. **Paused here**, because the plan expected otherwise. One attempt to pay, approved by the owner: refused, still one payment.
  - link: HTTP 429, not retried. **Inconclusive.**
  - d: Netbanking failed at 16:37:31 UTC, left unpaid for the delayed test. **Pending.**
- **Verdict of the tool:** `works_in_test_mode`; the link "not_observed". This is not the full acceptance of M1.
- **Found on the way:** T-30 to T-33. T-28 stays open and is now needed for a case that was really seen.
- **Mistake in the guidance:** the owner was first told to type an invented phone number. It could belong to a stranger, who would get a code. Use your own number or skip the step.
- **Checked:** 13 tests of the tool, `test_simulation.py`, Part 1 of the register (`ab7692fd…`), links of the documents, and a search for keys, phone numbers, e-mail addresses, card numbers and full IDs in all changed files.
- **Setup** (`DEC-160`): no code, setting, worker, migration, dependency, image or CI job changed.
- **Kept private and not committed:** `.env`, the full order IDs in `.local/`, screenshots, and the older evidence of the owner's computer.
- **Not done:** the delayed test, the link order, a live payment, any product change, a full test run, README, any AI or drand call.

## 25 December 2026: commercial simulation and foundation of diagnosis

`DEC-193` to `DEC-197`. M2, `AR-05`, foundation of `AR-02`; places for `AR-03` and `AR-04`; F-07, F-19, F-30, F-31; T-11, T-18, T-19, T-22, new T-34, T-35. Branch `claude/awesome-cerf-4nsti4` from `main` at `c1dcddc`.

- **Before:** `main` is the merge of pull request 30, eight checks passed on its head; `stage2/recovery-benchmark` is at `8dc10c3`.
- **Read:** public pages of Razorpay on errors, late authorisation, orders and automatic refunds. No API call.
- **Built, diagnosis:** `domain/payments/diagnosis.py`, `integrations/razorpay/error_catalog.py`. All 110 reasons of the list page. Not connected to any decision.
- **Built, simulation:** `app/simulation/commercial/`: assumptions (JSON file for own values), checkouts, world, gate, strategies, value table, the real services, scores, runner. The old files are unchanged.
- **Commands**, in `apps/api`: `uv run python -m app.simulation.commercial assumptions | declare | smoke | check | sensitivity`.
- **Smoke run:** declared, then played once, 66 seconds. Before the declaration, two sets of 40 checkouts with other seeds (`m2-dev-1`, `m2-dev-2`) were played twice to find errors in the program; nothing was tuned on them and they are not kept.
- **Result:** no approach is shown to be better. Full table and limits: `MEASUREMENT-PLAN.md`, "Commercial simulation".
- **Found by the new tests and corrected before the declaration:** (1) simulated UPI failures used the step `payment_authorization`, which Razorpay does not list for UPI; (2) the strategies booked 2 minutes for every approval and ignored the configured value. The world now sets the time for everybody; (3) an approach that failed while choosing was treated as if it had chosen.
- **Checked:** 2,427 backend tests passed, 62 new; `studies`: 56 passed, in four parts; ruff, format, mypy, `alembic check`; older saved runs rebuilt; Part 1 of the register (`ab7692fd…`).
- **Setup** (`DEC-160`): settings, workers, database, dependencies, images and CI jobs looked at; none is affected.
- **Not done:** a run large enough to decide, connecting the diagnosis, the strategist, any product change, a page, browser tests here, any AI, Razorpay or drand call, protected data.

## 27 December 2026: final specification adopted, research phase closed

`DEC-198` to `DEC-211`. All milestones; new rows AR-15 to AR-21, new T-36 to T-43. Branch `claude/awesome-cerf-4nsti4`, after `4fb3f25`. Documents only.

- **State found:** pull request 31 open, no conflicts, eight checks passed on `9e7e466` and on `4fb3f25`, no review, not merged. `main` at `c1dcddc`, `stage2/recovery-benchmark` at `8dc10c3`.
- **Continuity of the documents:** the rule is `DEC-190` with `AGENTS.md`, "Session continuity". No branch, pull request or commit of a separate task for it exists on GitHub. The handoff agreed with the repository except for the passed dates of M1.
- **M1:** order d could be looked at from 18:37:31 UTC on 25 December and 16:37:31 UTC on 26 December. The last saved line is of 25 December, 16:37:58 UTC. **No delayed result exists here.**
- **Kept unchanged** (SHA-256):
  - `INDEPENDENT-PRODUCT-REVIEW-2026-12-25.md`: `ced0f9fd609a88f7d721b7ee852dad9cb5913a3c9bf9608dfce1c2e8351b6022`
  - `INDEPENDENT-PRODUCT-REVIEW-2026-12-27.md`: `ee2e352e81b6e7d5462d9b3d47a437ec840425daec8b075461b88a59f29afe41`. Taken from the owner's message, from its title to its last line. Three progress lines of the chat before the title are not part of it.
  - `RECLAIMRAIL-FLAGSHIP-SPECIFICATION-2026-12-27.md`: `6bd5c55e46b3df7f05ff2f749dc47f0bdf802a30edda7cfbc2800ebb0ef5d46a`
- **Read in the code for the checklist:** policy, approval, executor, purchase, ledger, compensation, check before contact, receipts, order registration, workers, start test, sign-in of the web app. This gave T-36 to T-41 and T-43, and the order of the tasks in M3.
- **Worked out by hand:** 49 options at 5% each are 245%; sizes of control groups with the usual formula for two shares (range 95%, chance 80%).
- **Checked:** both files byte for byte; no ID, row or status of the matrix lost or changed; decisions and work log only added to; links and tables; Part 1 of the register (`ab7692fd…`); no key, e-mail address, phone number or full Razorpay ID in the two new files; 93 tests that read documents, settings and the simulation. The full run is left to GitHub Actions.
- **Setup** (`DEC-160`): settings, workers, database, dependencies, images and CI looked at; none is affected.
- **Not done:** any code, test, simulation, research on the web, call to Razorpay or an AI, random number, protected data, README, merge.
- **GitHub Actions** on `9fbfd46`: pull request run 52050283129, all four checks passed. Push run 52050279460: three passed, the backend job was stopped after 15 minutes, 2,382 of 2,427 tests had passed and none had failed. New T-44; the workflow was not changed.

## 27 December 2026: M3-01, contract and settings for the original order

`DEC-212` to `DEC-214`. AR-01, AR-07, AR-10, AR-20; T-40, T-41, T-44, T-45. Branch `claude/awesome-cerf-4nsti4`, started again from `main` at `f6d5816`.

- **Checkpoint:** pull request 31 merged at 07:17 UTC; the content of `main` equals `b961acb`. `stage2/recovery-benchmark` at `8dc10c3`.
- **Built:** `original_order.py` (six states and their changes, why an address closes, the address and its stored hash, eight fixed answers for the customer, form of the page), `shop_messages.py` (`recovery.intent`, `purchase.result`,
  signature, headers, confirmation), nine settings with their rules, section 36 of `docs/contracts.md` with an example that a shop can test against.
- **Not built, on purpose:** no address, page, message, database table or action. T-41 is M3-03 and T-40 is M3-14; both come before an original order can be used.
- **Before and after, T-45:** `Settings(contact_fingerprint_key='short-private')` printed the value before the correction and does not after it.
- **Split of CI, T-44:** test times were read from the log of run 52050283129: 710 of about 770 seconds are tests; the slowest file needs 171. In four parts by turns: 239, 204, 98 and 169 seconds. Every collected test is in exactly one part.
- **Checked here:** all 2,518 backend tests passed in the four parts (570, 632, 680, 636; none skipped, 91 new), each part with its own databases, about 3 minutes together; one after another they took about 12 in GitHub Actions. ruff, format, mypy, `alembic check`. The API was really started three times: half configured and with an undecided rule it refused and named the settings, with a complete invented setup it answered. No worker was started and no request left the machine.
- **Setup** (`DEC-160`): settings: `apps/api/.env.example` has all nine, compared by a test; the root and web examples, README and `docs/operations/` need none of them until M3-14. Workers, database, dependencies and images: not touched. CI: new test files run in the parts.
- **GitHub Actions:** on `7fd3a35` every job of both runs passed (push [52075202254](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52075202254), pull request [52075224802](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52075224802)). Longest backend part 3:47 and 4:41, before up to 12:51 and once stopped; the slowest job is now "Saved studies and replays" with 5:06
- **Not run:** Razorpay, outside AI, simulation studies beyond the test suite, drand, protected data, live payment.

## 27 December 2026: M3-02, tables for the original order

`DEC-215`, `DEC-216`. AR-01, AR-10; T-27, T-28, T-41. Branch `claude/awesome-cerf-4nsti4`, started again from `main` at `6309e92`.

- **Checkpoint:** pull request 32 is merged; the content of `main` equals `205330b`, on which all checks had passed. `stage2/recovery-benchmark` at `8dc10c3`.
- **Built:** `app/db/models/original_order.py` with `resume_sessions`, `recovery_credits`, `merchant_deliveries`; migration `5b2e7c9a4d13` with their checks and three triggers; new values beside the old ones; `stored_message` and `body_again` in `shop_messages.py`.
- **Corrected in the contract:** M3-01 said that the exact bytes of a message are stored. They hold the token, so now the message is stored without the address, with the hash of its bytes.
- **Seen while building:** the new word for the action takes away what protected T-41 so far ("the database refuses an unknown action"). A check replaces it: such an action can be stored only as refused. The word is not in `RecoveryActionType`, because that list is also in the form Gemini fills in.
- **Tests:** `test_original_order_storage_integration.py`, 60 tests with PostgreSQL: every change of state compared with `may_change`; two workers at the same time for addresses, credits and messages; an address while a payment is being stored; a crash before the end; a dead worker; the same bytes again;
  no token in any row; an expired address changes neither purchase, case nor order. `test_migration_upgrade_integration.py`, two more.
- **Checked here:** all 2,580 backend tests in the four parts, about 4 minutes together; 56 in `studies`; ruff, format, mypy, `alembic check`.
- **Setup** (`DEC-160`): database: migration as above. Settings, workers, dependencies, images, CI jobs: looked at, none is affected. The new test file runs in the parts.
- **Not built, on purpose:** nothing writes the tables. No address, page or message, no change of a money rule. What M3-03, M3-08 and M3-11 must do with them stands in their rows of the checklist.
- **Not run:** Razorpay, outside AI, drand, protected data, live payment.
- **GitHub Actions:** on `a50b75a` every job of both runs passed (push [52078200365](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52078200365), pull request [52078203589](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52078203589)). Longest backend part 3:50, slowest job "Saved studies and replays" with 5:16.

## 27 December 2026: three sessions, and the backend of the original order

`DEC-217` to `DEC-220`. AR-01, AR-10, AR-15 (not done); T-27, T-28, T-33, T-40, T-41, T-46 to T-53. Branch `claude/awesome-cerf-4nsti4`, started again from `main` at `bd787a3`.

- **Checkpoint:** pull request 33 is merged. `stage2/recovery-benchmark` at `8dc10c3`.
- **Split of the work:** owners of files, order of merges, days and what decides the date: `MASTER-ROADMAP.md`, "Three sessions side by side".
- **Built:** the parts and files stand in `docs/contracts.md`, section 36. Order of work: policy and approval first, with the lock of the database in the same step; then the address, the check at every opening, the credit, the ends, the messages, the narrow switch.
- **Used again, not built twice:** single recovery slot, limits, check before contact, outbox, receipts, refund job, order registration, signature of messages.
- **Seen while building:** (1) Razorpay's event can be faster than the browser's report, so the basis of a credit may improve once, and the database allows only that change; (2) a failed try that Razorpay knows and we do not must not be read as "unpaid", because its wait has not begun;
  (3) a "stop" on one purchase counts for every channel, because the shop chooses it; (4) looking for results to send began with the oldest case, so many finished cases could have held back a new one: now the newest comes first.
- **Tests changed on purpose:** tests that wrote a credit by hand, because the code now makes it; two that pinned the lock of M3-02; one text of an error. No expectation about a payment link was loosened.
- **Tests:** `test_original_order_recovery_integration.py` with PostgreSQL, for the whole way and each way it can stop; `test_original_order_races_integration.py`, two things at the same moment and money that goes back; `test_the_original_order_is_never_easier_than_a_link`.
- **Checked here:** 2,653 backend tests in the four parts (554, 701, 700 and 698); 56 in `studies`; ruff, format, mypy, `alembic check`; type check and lint of the web app.
- **Independent read:** an independent read of the first version (`7b4348f`) found eight defects, T-46 to T-53, five of them shown with PostgreSQL. All are corrected. Of the 11 new tests, 10 fail on the old code: eight because of its behaviour, two only because a function they replace did not exist. It found no way to pay twice and no way around the rules of links and messages
- **Setup** (`DEC-160`): settings: one new, `RECLAIMRAIL_ORIGINAL_ORDER_LINK_FALLBACK_ENABLED`, in `apps/api/.env.example`; sample setup in `docs/operations/local-control-plane.md`. Workers: no new process; two work more, with new fields in the heartbeat. Database: migration as above. Dependencies, images, CI: not touched.
- **Not run:** Razorpay, outside AI, drand, protected data, live payment. **Not built:** page, sample shop, test through the real processes.
- **GitHub Actions, first push of this branch:** on `9214f8c`, documents only, one backend part never started: GitHub could not download the action `setup-uv` in three tries. No test ran in it. Every other job passed. On `7b4348f` every job passed, run [52083294892](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52083294892).
- **GitHub Actions, finished batch:** on `e456138` every job of both runs passed (push [52085237131](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52085237131), pull request [52085240690](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52085240690)).

## 27 December 2026: A2, page, sample shop, the whole way, tables for B and C

M3-06, M3-12, M3-13, the start of the sample shop, AR-19 (preparation), AR-21, `DEC-221` to `DEC-225`. Not run: Razorpay, outside AI, drand, protected data, live payment.

- **Page `/r/{token}`:** shop, order number, amount, one button; opens Razorpay Checkout on the original order. Eight browser tests with an invented Checkout. Two screenshots were looked at: text and button readable, nothing cut off. Not a design; Stage 4 does that.
- **Sample shop** (`apps/sample-shop/shop.py`): sells, checks signatures, keeps the hash of the receipt, delivers once. 27 tests.
- **The whole way** (`test_whole_way_integration.py`): API, nine workers, sample shop, Redis and PostgreSQL as own processes, Razorpay simulated. A signed `payment.failed` leads to an address, a payment, one credit, ledger, receipt, result and one delivery. Events come twice and in the wrong order, and one worker is killed on the way.
- **Pace of the link check:** `DEC-223`. An older `.env` with 25 links in 30 seconds now means one in 30 seconds, no longer one in 120.
- **Containers:** `compose.app.yaml`. Started twice by hand: with invented keys all nine workers were healthy; with untouched examples the workers stop and name the missing keys.
- **Tables and places for B2 and C2:** `docs/contracts.md`, section 37. **Checked with the real code of B1 and C1:** both branches were merged into a throwaway copy, and their own results were stored: four diagnoses of the three kinds that occur most, a downtime with its three events in all six orders, 24 choices and groups in all three learning states, outcomes with a later return. All fitted. 405 of their tests and ours passed in that copy. The copy is deleted, and the trial file is not in the repository.
- **Two independent reads** found 19 points; corrected or written down as limits. The heaviest: T-57 (a part could lose a payment) and T-59 (the shop offered to pay again while a payment was unclear). The tables were rewritten after these reads; the last form was not read independently.
- **Mistakes on the way:** the test for fair turns depended on a random order and failed once; it now sets the times. The whole-way test failed once because the shop was edited while it ran; it passed when repeated.
- **Open:** the text that B1 and C1 left for the documents (EFF-01, control group arithmetic, method of the range) comes in when they are merged. `Reset-ReclaimRail-DemoData.ps1` deletes cases and will be refused once a shadow table holds a row for them; to be extended with B2 and C2.
- **GitHub Actions** on `00e0606`: run [52093242981](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52093242981) passed in every job. Run [52093216061](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52093216061) of the same commit failed in one test: a random hash held the five digits that an old privacy test looks for (T-62). The test now leaves IDs and hashes out.

## 27 December 2026: A2, B1 and C1 checked together, and hardening before B2 and C2

`DEC-226` to `DEC-231`; T-63 to T-68; AR-01 to AR-04, AR-09, AR-11, AR-15, AR-21, EFF-01, EFF-03, EFF-04. Base `52579cb`. Not run: Razorpay, outside AI, drand, protected data, live payment.

- **Is everything there?** `463e67f`, `a62642d` and `5f9ce24` are ancestors of `main`. Every file that the three branches changed is the same in `main`. GitHub Actions on `main`: [52095229001](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52095229001), every job passed, 3,114 backend tests.
- **Independent review** of the tables and places, by a reader who had not written them, with trial tests on PostgreSQL, before `cf82787`. 14 points; it also ran 720 random downtime steps, all of which came back exactly. Points 1 to 8 and 10 to 13 are corrected, 9 as far as Python allows; 14 is settled for the length of `method`, for the stored settings and by rules in section 37. **Not taken:** a database role of its own for the shadow parts (point 12); it would only guard against intent, and the parts are our own code.
- **Migration `9c4e17d2b6a0`:** up, down, up; `alembic check` clean. It refuses to run when one of the changed tables holds a row.
- **Joined test:** four kinds of diagnosis; an announced outage that reaches the diagnosis of a payment; three notices in all six orders; choices in three learning states; a customer left alone; an outcome with a later return; the list of options after the customer has paid. Each result is built again from its row and compared.
- **Tests changed on purpose:** the pace of links (30 to 120 seconds), the forms of the shadow tables, and the names of the parts. No rule about money was loosened.
- **Mistakes on the way:** the redirect of the page used a path alone; Next.js needs a whole address and answered 500, which the browser tests showed. It sends only the path to the browser, checked with another host name.
- **Second look by the same reviewer** at `cf82787`: most corrections held. Eight new points, all corrected: (1) one question to the database stood before the savepoint, so an error in it could still lose a payment silently; (2) the list of options did not see a missing permission to contact; (3) a part could commit below the session; (4) `SystemExit` of a part stopped the worker; (5) and (8) two missing sentences in the contract; (6) a damaged address was carried into the address of the sign-in page; (7) the shop used up an event before Razorpay showed the payment. Each except (5) and (8) has a test. The corrections after this second look were not read independently.
- **Checked again after it:** the tests of the changed parts here, and the whole run in GitHub Actions on the last commit. During the browser tests one page tried to load Razorpay's public Checkout script and was refused by the network here; no interface of Razorpay was called.
- **Browser:** 27 tests passed. The page was looked at in a phone size: shop, order, amount and button readable, nothing cut off.
- **Setup** (`DEC-160`): settings: two new switches in `config.py` and `apps/api/.env.example`, one in `apps/sample-shop/.env.example`. Database: migration as above. Processes, dependencies, images, CI: looked at, not affected; the new test file runs in the parts.
- **Reset script:** `Reset-ReclaimRail-DemoData.ps1` is no longer refused because of shadow rows, but it leaves them behind. To be extended with B2 and C2.

## 27 December 2026: A3, the joined decision path

`DEC-232` to `DEC-235`; T-69 to T-78; AR-02, AR-03, AR-04, AR-09, AR-11, AR-15, EFF-01, EFF-03, EFF-04. Base `e30ee32`. Not run: Razorpay, outside AI, drand, protected data, live payment, large simulation.

- **Is everything there?** `52579cb`, `57705c3`, `2217756` and all merges are ancestors of `main`. GitHub Actions on `main` at `e30ee32`: [52102823005](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52102823005), all ten jobs passed. The notes of pull requests 39 and 40 for session A are now in the matrix, the tracker, the evidence index and section 37.
- **Look before the plan** (`decision_intelligence.py`, migration `b7d20c5e9a31`): diagnosis, outages, allowed steps, draw and choice, each in its own transaction, all stored before the plan. With both switches off nothing of it runs.
- **Outages** (`payment_outage_notices.py`): one switch, off. It joins the places that already asked our own detector, so plan, policy, approval and the last look before a link or an address all see it.
- **Missing payments** (`missing_payment_service.py`): a wait for the event, then at most nine questions.
- **Crash:** reproduced first with the two files in one run (segmentation fault), then corrected in `simulation/__init__.py`. The files that the locked benchmark hashes are unchanged, and so is every JSON test.
- **Reasons why learning may not decide:** `learning_activation.py`, shown by the API. It is a list and no switch.
- **The whole way with real processes** (`test_whole_intelligent_way_integration.py`, two tests). First: an outage that is announced twice, a failed payment at that bank, a pause, the end before a late repeat of the beginning, a new decision within 60 seconds, address, payment, events twice and in the wrong order, one credit, one delivery, a refund twice, a new receipt, the counts of the shadow. Second: the table of diagnoses is gone, two workers plan side by side, one is killed, two customers still get exactly one address each, and one pays late without us and gives us no credit.
- **AI off:** no key and no model in either test.
- **Tests changed on purpose:** the list of guards in the migration test, a stand-in for the new part of the worker, and which function the learning test replaces. No expectation about money was loosened.
- **Mistakes on the way:** the first form of the look lost against a job that stored the same diagnosis at the same moment; it now tries once more in a new transaction. In the first full run 5 of 3,360 tests failed: the two lists above, and invented rows of a new migration test that the database refused.
- **Independent read** by a reader who had not written the code, with trial tests on PostgreSQL. No way was found to lose money, to hold up a payment, to draw twice or to change anything with the switches off. Six defects, five of them shown, all corrected (T-78). **One proposal not taken:** a try that ends with "too many requests" still counts, so that the questions always come to an end. The corrections were not read independently.
- **Not checked:** the speed of the new queries with very many rows, and two workers that look for missing payments at the same moment (the row lock was only read).
- **Setup** (`DEC-160`): settings: one new, `RECLAIMRAIL_PROVIDER_OUTAGE_PAUSE_ENABLED`, off, in `config.py` and `apps/api/.env.example`. Database: migration up, down and up again, also with stored rows; going back is refused once a look, a choice made before a plan or a missing payment is stored. Workers: no new process; `payment-lab-recovery` does more and reports two more numbers. Dependencies, images, web, sample shop: looked at, not affected. CI: the new test files run in the parts.
- **Checked here** on `31a4193`: 3,371 backend tests passed here in four parts (968, 713, 889, 801), 0 failed, 0 skipped; ruff, format, mypy, `alembic check` clean. In the first full run, before the independent read, 3,355 of 3,360 passed; the five are explained above. Browser tests, `studies` and containers run in GitHub Actions; the result stands in the pull request.
- **Frontend:** none. Two new read-only answers of the API have no page yet (`DEC-133`).

## 27 December 2026: notes of B1, C1, B2 and C2, brought in at the closure of A3

These four batches wrote no work log; their notes stood only in their pull requests. Copied from there and from their commits, nothing was run again. Scores, baselines and raw files: `ENGINEERING-EVIDENCE.md`, "Diagnosis, learning and extra money".
None of them called Razorpay, an outside AI or drand, and none opened protected data.

**B1, why a payment failed, and notices of outages** ([36](https://github.com/dhanushgowdars/ReclaimRail/pull/36), `dc9b059`, `0ea1467`, `463e67f`; AR-02, AR-09, EFF-01).

- **Built:** diagnosis of one stored purchase from its events, because a late success deletes the error of an attempt; the five events and a read-only client; a lost end is asked for by ID, at most 12 times, then a person sees it.
- **Found by an independent read, 12 points, all corrected.** Reads: one entry that did not fit stopped the others; reads by ID had no growing pause, limit or visible end; other refusals than "does not exist" ended an outage; the record depended on the order of the notices; the severity was not the one at the time of the payment.
  Joining with our detector: a silent notice lost its link, a plan was called "over", two shops could mix. Diagnosis: "newest try" had two meanings, a purchase without a failure "missed" evidence, an order nobody reads any more had no reason of its own, unknown words of Razorpay could go to a model.
- **A checked citation proves that a field exists, not that the cause is right.** A test keeps two opposite guesses with valid citations that both pass the check.
- **Left open:** eight reasons that can be read in two ways; the reasons where a model has no question to answer; our detector does not separate card networks or UPI apps; an answer of the API names no bank.
- **Checked:** 2,862 backend tests, 56 in `studies`, [52091659203](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52091659203).

**C1, control group, extra money, learned choice** ([35](https://github.com/dhanushgowdars/ReclaimRail/pull/35), `b7e9309`, `a62642d`; AR-03, AR-04, AR-11).

- **Declared first, run once.** Seven faults were found by an independent read before the run: range for money too narrow when large purchases pay more often; skipping hard cases froze learning; a change of the shop over time favoured the later option; smallest visible rise too small; total wrong with two shares; goals that could not fail; one purchase could teach twice.
- **Limits:** one planned look; a customer with several purchases can be in both groups; a payment of any size counts as paid in the share; unknown outcomes teach nothing.
- **Checked:** 2,832 backend tests in GitHub Actions, [52091544270](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52091544270) and [52091547668](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52091547668). Before the corrections 2,812 had passed locally.

**B2, diagnoses and notices stored in the shadow** ([39](https://github.com/dhanushgowdars/ReclaimRail/pull/39), `cfa7ea7`, `63cd7a5`, `57705c3`; AR-02, AR-09, EFF-01).

- **First independent read, ten points,** the worst: a running job could end a payment by a deadlock (T-69). **Second, six points,** the worst: older facts as the newest diagnosis (T-70). It also sent 36 events at once on 7 purchases, three times, beside a join, two looks and two job runners: no payment was lost.
- **Conflicts with pull request 38** were solved by keeping both sides; no correction of either was dropped.
- **Limits:** none of its looks keeps the 60 seconds of AR-09, A3 does; with more than 50 failed purchases in two days a round takes several passes; a guess that could not be stored is not asked for again.
- One answer for trying the path was written by hand (`benchmarks/diagnosis/stand-in-answers.jsonl`). No model wrote it and it measures none.
- **Checked:** 3,211 backend tests, [52100270223](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52100270223).

**C2, draws, outcomes and learning in the shadow** ([40](https://github.com/dhanushgowdars/ReclaimRail/pull/40), `08023cd`, `2686306`, `85a924f`, `2217756`; AR-03, AR-04, AR-11, EFF-03, EFF-04).

- **Independent read, ten problems,** corrected or bounded; the four worst: a refund during an outage of more than a week was never found; so was a payment on its way during the reading; a purchase paid through a link could be stored as not paid; a slow choice took its draw along (T-71 to T-73).
- **Own check of size:** the first query for changes took more than two minutes with 50,000 purchases, now an hour takes 0.4 seconds with 20,000 changed ones. These purchases had no payments. The report takes about 5 seconds for 50,000.
- **Failed check:** its first check of the range gave 43%; the mistake was in the check.
- **With B2:** 224 tests with both switches on.
- **Checked:** 3,306 backend tests; `main` after the merge [52102823005](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52102823005).

## 27 December 2026: closure of A3, documents and the switch for missing payments

`DEC-236`; T-73, T-79, T-80; AR-09, AR-11, AR-21. Same branch and pull request. Not run: Razorpay, outside AI, drand, protected data, live payment, and no old experiment again.

- **Switch:** `RECLAIMRAIL_MISSING_PAYMENT_LOOKUP_ENABLED`, off. Off: the gap is noted, counted in the heartbeat and closed when the event comes after all. The list of reasons why learning may not decide then names the owner. The client for orders accepts Test Mode keys only, as before.
- **Is everything there?** By script: files, tests and numbers of A1, A2, B1, B2, C1 and C2 against this branch. Nothing is missing; three files of the customer page moved. The branch `stage2/recovery-benchmark` is at `8dc10c3`.
- **Gaps found in the documents, now closed:** no work log of B1, C1, B2 and C2; scores and baselines of C1 and B1 only in raw files and pull requests; no commands to repeat them; no list of who calls each part; built, joined, tested and accepted were not kept apart; "Final feature inventory", AR-12 and EFF-09 still said that parts were missing which A1 and A2 had built.
- **Status changed:** AR-21 to `VERIFIED`. Its row asked for GitHub Actions and the owner's review; both happened with pull requests 37 and 38. No other status changed.
- **Could not be recovered:** script and raw numbers of C2's check of the range, its check of size, and the trial tests of the independent reads.
- **Two failed tests on the way:** `test_a_part_that_fails_or_hangs_never_costs_the_plan`, twice, because the test was too tight for a busy computer (T-79). Corrected, then 4 times 39 tests at once with every core busy: all passed.
- **Checked here** on `4063e66`: the tests of the changed parts (66), the look before the plan (39), both tests of the whole way (3); ruff, format, mypy, `alembic check` clean; 256 tests that read documents, settings and the simulation. C1's saved summary still follows from its raw results (`check`; nothing was played again). The full run is left to GitHub Actions; its result stands in the pull request.
- **Setup** (`DEC-160`): settings: one new in `config.py` and `apps/api/.env.example`, compared by `test_runtime_configuration.py`. The heartbeat has one more field. Database, workers, dependencies, images, CI, web, sample shop: looked at, not affected.
- **GitHub Actions failed on `a326e52`,** run [52114470282](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52114470282), "Backend tests (2 of 4)": 1 failed, 712 passed. `test_an_outage_holds_the_step_back_and_its_end_lets_it_go` found a plan that knew of no outage. It was no accident of the test: a payment stored while a round runs was planned without its bank (T-80). It was forced on demand first, then corrected in `failed_payment_recovery_batch.py`. The switch of `DEC-236` had no part in it; the runs on `db82846` and the push run of `a326e52`, [52114465871](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52114465871), did not meet this moment.
- **After it:** 3,375 backend tests here in four parts (970, 714, 890, 801), 0 failed, `alembic check`, ruff, format and mypy clean. No setting, migration, worker or dependency changed.

## 27 December 2026: independent read of the last A3 corrections

Asked for by the owner: one focused read of `ec2a821` by a reader (an AI helper) that had not written the code. T-80 to T-82; AR-09, AR-11. Same branch and pull request. Not run: Razorpay, outside AI, drand, protected data.

- **Result:** nothing blocks the merge. With default settings no payment, plan or credit is lost, nothing is sent wrongly and Razorpay is not asked in a new way. The corrections of T-78 were read again and are in the code.
- **Five minor points,** shown with trial tests. Three in the lookup and one about its shops (T-81), one about a round that began earlier (T-82), and the limit of T-80. Corrected, except that a plan can still carry a date slightly before a payment that is stored while it is being made; the plan sees that payment, and the text now says so.
- **Added while correcting:** a refused key (401, 403) comes with the same kind of error as a refused order, so it is told apart and still ends the question.
- **Checked:** 13 new test cases. On the old code 10 of them fail; the other three keep a behaviour that was right. Here 133 tests of the changed parts passed; ruff, format and mypy clean. The full run is left to GitHub Actions; its result stands in the pull request.
- **Not checked by the reader:** Razorpay itself, load, forced deadlocks, clocks that differ between machines.
- **Setup** (`DEC-160`): no setting, migration, worker or dependency changed. The worker now hands the existing `RECLAIMRAIL_RAZORPAY_ACCOUNT_ID` to the lookup.

## 27 December 2026: the same test fails again, T-83

- **GitHub Actions failed on `1c62186`,** run [52119570805](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52119570805), "Backend tests (2 of 4)": 1 failed, 715 passed. It was `test_an_outage_holds_the_step_back_and_its_end_lets_it_go` with the very values of the first failure. **So the entry above that names T-80 as its cause was wrong.** T-80 is a real gap and stays corrected.
- **Search for the cause:** the first half of that test ran 12 times here, four at a time, and never failed. Then the event was held back until the first plan existed, so that the worker read the payment from Razorpay's API first: the values of GitHub appeared at once, and the stored payment had no bank. Our reader of the API had dropped it. This fits both failures; their logs do not show which way the payment came, so it stays "very likely".
- **Corrected** in `integrations/razorpay/orders.py` and `downtimes.py`. The same forced run then paused as it should.
- **Checked:** 12 new test cases. The two that plan a payment read from the API fail on the old code; the full run here in four parts gave 3,397 passed and 1 failed: the first form of the correction loosened the rule that an "@oksbi" without a name is no UPI ID. Now the kept part has a field of its own, `vpa_handle`, and that rule is as before. After that, 589 tests of the 22 files that read payments, both tests of the whole way and the forced run passed. GitHub Actions: result in the pull request.
- **Setup** (`DEC-160`): no setting, migration, worker or dependency changed. More is stored of a payment that the API tells of: the bank and the UPI app, never the customer's part of a UPI ID. Not run: Razorpay, outside AI, protected data.

## 28 December 2026: A4, tables, entries and workers for B3 and C3

`DEC-237` to `DEC-243`; AR-06, AR-08, AR-10, AR-12, AR-13, AR-14, AR-16, AR-17, EFF-09; T-18, T-23, T-39, T-84 to T-111. Base `b0d3f63`. Not run: Razorpay, outside AI, drand, protected data, live payment, a real notice, and no old experiment again.

**Brought in first: the merge of A3 and the notes of C3 and B3.** Results and raw files: `ENGINEERING-EVIDENCE.md`, "History".

- **A3** ([41](https://github.com/dhanushgowdars/ReclaimRail/pull/41)): last commit `aaf8e87`, push [52121899273](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52121899273), pull request [52121905698](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52121905698); merged as `ee4555d`; `main` [52123561826](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52123561826). All ten jobs passed.
- **C3** ([42](https://github.com/dhanushgowdars/ReclaimRail/pull/42), `08c3cb4`): two independent reads found 17 defects, all corrected with a test. The worst: a notice could not commit its lock and wait for the decision at once; a payment reported by a browser was called "clear"; the sample shop took silence of Razorpay for "unpaid" and could make a new order without asking about the first.
  The first two runs of the eight rows of EFF-09 failed in 5 and 4 rows; the test was wrong, not the product. EFF-05 is declared (`declared.json`, SHA-256 `68cc84c6…`) and not run. Its rule leaves out "uncertain failure after 24 hours"; invariant 30 asks for a person there, so nothing may follow from it without the owner.
- **B3** ([43](https://github.com/dhanushgowdars/ReclaimRail/pull/43), `884a8e2`): 21 findings of two reads, then 10 more in a second look, all corrected; nobody has read the last ten again. The worst: "allow" while our own link was planned; a repeated question got the old "allow" after a payment; one message could block a worker for 52 seconds.
  **Failed approach:** correcting the word lists after each set of messages. Each new set found other wrong days. **Cost of the guard in the simulation:** 7,379 instead of 8,752 purchases paid in the end.
- **B3 with C3:** 580 tests. Alone, the guard said "allow" for a cancelled purchase. That gap was left for A4.

**Built**

- **Ten tables** in one migration, `c3f81a6d2e47`. What a shop, a person or an agent said cannot be changed or deleted; PostgreSQL refuses it. Going back is refused while a table holds a row.
- **Entries:** signed reports of shops and questions of agents on the webhook process, MCP beside it, lists and decisions behind the logins on the API.
- **Workers:** no new process. `recovery-outcome` does endings, late payments, second opinion, notices and left checkouts; `recovery-message` does promises and the check after a charge.
- **The gap is closed:** one question about the shop's reports is asked at plan, policy, approval, link, address, message, reminder, promise and guard. Our own steps wait for what the guard allowed to others.
- **Found by myself while joining, corrected before the first commit `339c3d0`:** the MCP package was loaded while switched off; a case slept on after a person had refused a promise; an error at the start of a side job could end a round of the ledger.

**Three independent reads of `339c3d0`** (AI helpers that had not written the code, with trial tests on PostgreSQL) found 23 different points. All were tried here, all are corrected: T-88 to T-103. The two worst: **questions of agents held up payment events for up to 20 seconds** (T-94), and **one shop could end another shop's recovery** through a foreign ID in the notes of a payment (T-95). Then the corrections were read once more, see below.

- **Measured again with the readers' own programs, on this computer:** 600 questions at once: payment events wait at most 0.2 seconds, before 12 to 20. Late payments, 5,000 reports and nothing new: 0.6 seconds, before 20.5. 3,000 left checkouts: 1.8 seconds, before 6.5.
- **A first correction was not enough:** the late-payment look skipped what was known but still read all reports, 1.8 seconds for 5,000. Now each round reads a page of 500.
- **Another first correction was wrong, and the last local run showed it** (T-104): 39 of 40 tests with real processes passed; one got an outdated "wait" from the guard. The cause was the correction against repeated questions. A trial test then showed the worse side: four workers in the same second got four times "allow". Now one. On the first version this test fails.
- **Because of that a second read, of the corrections only** (`3a421ea`, by a reader that had not written them): five points, all proven with trial tests, T-105 to T-109. The worst: a shop that cancelled after our "recovered" never heard "needs attention". It found no way to two "allows", no foreign join and no weaker rule for stops, disputes and approvals. All nine new tests fail on `3a421ea`. **These last corrections were read by nobody else.**
- **GitHub Actions on `3a421ea`:** pull request [52235665668](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52235665668) passed, 4,027 backend tests; push [52235661537](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52235661537) **failed, 1 test**, `test_every_purchase_gets_its_turn`. Cause: new tests of A4 left three purchases of a second shop in the database, and which purchase had its turn depended on random IDs. The tests now clean up; no product code was at fault.
- **GitHub Actions on `817d088`, a change of documents only:** push [52239510126](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52239510126) passed; pull request [52239515408](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52239515408) **failed, 2 tests** of `test_whole_runtime_integration.py`. Not only bad luck of a test: both showed a defect of A4, T-110 (a wake-up that a plan could overwrite) and T-111 (numbers of slow jobs that vanished). 24 rounds here with the machines busy did not repeat the first one, so the test forces the order. Three of the four new tests fail on `817d088`; the fourth is the control. After the correction 279 tests passed, 13 of them with real processes, and `test_whole_runtime_integration.py` 12 of 12 times with four copies side by side.
- **One old test had to change:** each reason of a result belonged to exactly one kind of result. `purchase_ended` now stands for "stopped" and for "money came all the same".

**Checked here:** 1,720 neighbouring tests after the first corrections (one failed, the old test above); after all corrections three groups (677 and 427 passed; of 40 with real processes one failed and led to T-104), and after that correction 206 tests of the guard, the shop's entries and all whole-way tests, all passed; ruff, format, mypy (377 files) and `alembic check` clean; migration up, down and up again, also with stored rows. After T-105 to T-109: 896 neighbouring tests, the 9 new ones and 13 with real processes, all passed. The full run is left to GitHub Actions: all ten jobs passed on `988534c`, push [52237813883](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52237813883) and pull request [52237820539](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52237820539): 4,036 backend tests (1,030, 936, 892 and 1,178), 71 in `studies`, 27 browser tests.

**Left open:** nothing is sent by a real notice; no real shop, agent or model was asked; a second's gap between storing a message and noticing its day; a wrong clock at a shop; T-84 to T-87.

**Setup** (`DEC-160`): twelve settings with the same default in `config.py` and `apps/api/.env.example`, all off or safe; package `mcp` 2.4.1 in manifest and lockfile; `docs/operations/local-control-plane.md`. No new worker, process, image or CI job. In the web app only the words for four new reasons.

## 28 December 2026: audit of A4 stored, plan for A4.1

`DEC-244`, `DEC-245`; F-27, F-34, AR-10, AR-11, AR-13, AR-14, AR-17, EFF-10; T-112 to T-117. Base `8875dbc`. Documents only. Not run: the whole test suite, planted faults, simulations, Razorpay, outside AI, drand, protected data.

- **Stored in `research/a4-audit-2026-12-28/`.** The three files of the owner, unchanged: report `1cf1a023…`, `planted_faults.py` `f72efdf3…`, `refund_reproduction.py` `9361199d…`. Added, because they existed only in the workspaces of two sessions: `raw-results.txt` with the commands and every missed fault, copied from the record of the audit's session, and the trial about changed amounts with its output.
  The scripts were written for `apps/api/tests` and are kept as they were; CI neither runs nor formats them.
- **Checked against `main`, by reading:** the seven audited files are the same as at `817d088`; the seven places stand at the lines the report names; the sums of the raw results are 435, 354 and 81. The refund defect is in `main`: `PAYMENT_EVENT_STATES` has one refund event, and `apply_payment_event_to_projection` takes the larger amount.
- **Six more consequences found while reading** (roadmap, "A4.1"). They are conclusions from the code; no test has shown them yet.
- **Ownership of B4 and C4 checked:** their folders do not import each other, and `evaluation/guard` does not use `app/simulation`. Files that both could want are named, with who may change them.
- **One gap in the evidence:** of the second pass over 13 faults, the output for the policy file is not in the record. The third pass tried the same five again.
- **Checks:** links and table columns of the changed documents by a script, no fault; no row of the matrix or tracker is gone and no status was changed; the evidence folder holds no key, address of a database or customer data.
- **Tests that read documents:** `test_runtime_configuration.py`, `test_original_order_contract.py`, `test_sample_shop.py`, `test_shop_runtime_rules.py`: 138 passed. `ruff check` and `ruff format --check` clean. The whole suite was not run, no code changed.
- `README.md` names the open defect.

## 28 December 2026: A4.1, financial safety

`DEC-246` to `DEC-248`; F-22, F-24, F-25, F-27, F-34, AR-10, AR-11, AR-13, EFF-10; T-112 to T-114, T-118 to T-122. Base `8875dbc`, plan `df8610e`. Simulated Razorpay, invented events. Not run: Razorpay, outside AI, simulations, the seven faults against the whole suite, drand, protected data.

**1. Safety net, before any change of the product**

- 13 new cases in `test_collect_guard.py`, `test_recovery_policy.py` and `test_payment_truth_resolver.py` for the seven gaps, and the 15 scenarios in `test_amount_change_safety_integration.py`: all pass on the old code. The seven faults, planted once each and taken out again, each fail their new test (4, 1, 1, 1, 1, 1 and 2 cases).
- The one-credit scenario now also hits the limit for each purchase, with a second payment that was really captured.

**2. The defect and the six consequences, on the old code**

- The reproduction in six forms and one or two tests for each consequence: 13 of 13 failed. Twelve for the expected reason; the one about learning failed because the test was not set up right, so it proved nothing yet.
- **Again after failed refunds were read, before any consequence was corrected:** the six forms and consequence 1 passed. Consequences 2, 3, 4, 5 and 6 failed, each for its own reason. So five were real and one was not a defect of its own (T-118).

**3. Built**

- `domain/payments/refunds.py`: one rule without a database. `payment_refund_notices`: one row for each signed event; the database refuses changes. Six columns on `payment_attempts`. Migration `e6a4c1d95b70`.
- `refund.created`, `refund.processed` and `refund.failed` through the existing webhook way. An event that cannot be read, or names another payment or account, changes nothing and is stored as `failed`.
- Ledger both ways, turns in the history, new result to the shop, late payments open again, outcomes for learning, two lines on the purchase page.
- One way through all real processes: `test_whole_intelligent_way_integration.py` now goes on after the refund: it fails, the money is back once, and no case, action, approval, address or credit is new.

**4. Independent read of `24b0f1d`** by an AI helper that had not written it, with trial tests on PostgreSQL. **Verdict: not ready.** Four money errors, all shown, although all ten jobs had passed (T-119, T-120), and small ones (T-121):

| Found | Result before → after |
| --- | --- |
| half returned while our round of questions was running | counted twice, warning gone → counted once, warning stays |
| first refund failed, second processed, its failure lost, total 0 | "returned" → unclear, warning back |
| refunded before the upgrade, lower total from the API | answer dropped → unclear, warning back |
| failed refund, later a full return without its own event | "recovered" → taken out of the ledger |

- The rule was written anew: the total is followed through time. A test with invented refunds and a known truth found three more wrong stories in 4,000 and led to two more corrections.
- It also said which tests proved less than their names. They have the missing cases now.
- It tried and could not break: repeats, endless new rows, three rounds with four workers in the ledger, six workers at one late payment, events of another account, the way from a refund to any new step.

**A second look by the same reader, at the corrections only** (`03842fc`): the old stories are right, but three gaps were shown (T-122): an answer that was a moment old, an answer that came too early, and two doubts that were not added. All are corrected.

- The test with invented refunds had let answers be late but never old. With old answers it failed in about 1 of 45 stories, always with too much returned. A first correction of that halved the errors and was thrown away; the second one leaves none in 160,000. 4,000 of these stories stay as a test.
- The same stories with 30% of the signed events lost and a true last total, 80,000: never more returned than that total supports.
- **The last corrections were read by nobody else.** Written down as limits: a lost "processed", and an unnamed refund of the same amount shortly before a known one.

**5. Checks**

- `uv run pytest`, in parts with databases of their own: 130 tests of the rule and its storage; 275 of ledger, truth, outcomes and webhooks; 39 of changed amounts and ended purchases; 183 of learning, receipts and dashboard; 551 of original order, random stories, registration and guard; 121 of shop, endings and the whole way with real processes; migration tests. All passed, some of them on `03842fc` and not again after the last corrections; GitHub Actions ran everything on the last code. One comparison in the migration tests first failed because of the new columns and was corrected.
- `ruff check`, `ruff format --check`, `mypy app` (380 files), ESLint and TypeScript of the web app: clean.
- GitHub Actions on `24b0f1d`: push [52255883146](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52255883146), all ten jobs: 4,196 backend tests (1,182, 1,040, 1,154 and 820), 71 in `studies`, 27 browser tests. last code `c116f2a`: push [52259353490](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52259353490) and pull request [52259398595](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52259398595), all ten jobs passed in both: 4,220 backend tests (1,182, 1,055, 1,163 and 820), 71 in `studies`, 27 browser tests
- `benchmarks/`, `studies/`, `simulation/`, `evaluation/`, the frozen pilot and the locked branch are unchanged. The saved results were rebuilt by the job "Saved studies and replays".

**Setup** (`DEC-160`): no setting, worker, image, dependency or CI job. Events to switch on in the Dashboard: `README.md`, `docs/operations/local-control-plane.md`. Migration up, down and up again, also with stored rows; going down is refused while a refund notice or an unclear refund is stored.

**Left open:** how Razorpay really changes the total (one refund in Test Mode, pending decision 42); the page was not looked at in a browser with a failed refund, only built and typed; T-115 to T-117; the independent read of T-81 to T-83 and T-104 to T-111.

## 28 December 2026: A4.1, C4 and B4 are in `main`

All three were merged by the owner with normal merges: `a44c7ac` ([45](https://github.com/dhanushgowdars/ReclaimRail/pull/45)), `818a183` ([46](https://github.com/dhanushgowdars/ReclaimRail/pull/46)), `c6176c4` ([47](https://github.com/dhanushgowdars/ReclaimRail/pull/47)).

| Batch | Checked | Result |
| --- | --- | --- |
| A4.1, last commit `7b03ad4` | push [52261519623](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52261519623), pull request [52261527550](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52261527550), `main` [52263816230](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52263816230) | all ten jobs, 4,220 backend tests, 71 in `studies`, 27 browser tests |
| C4, `e0baaca`, last commit `b61e6d1` | [52270734557](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52270734557), [52273245385](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52273245385) | all passed, 4,327 and 94. One part took 14 min 12 s of 15; one file was renamed for that |
| `main` at `818a183` | [52280211415](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52280211415) | **failed:** two processes of one start test got the same port (T-129). The job was not started again |
| B4, `c9c5a81`, last commit `5f4d16d` | [52271227537](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52271227537), [52282468450](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52282468450), [52282476946](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52282476946) | all passed, 4,387 and 94 |
| `main` at `c6176c4` | [52292836572](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52292836572) | all ten jobs passed |

- **C4** (AR-06, AR-12, AR-16, EFF-05, EFF-09): commands and results in [46](https://github.com/dhanushgowdars/ReclaimRail/pull/46). Nine defects by its reader and one by its whole-way test, all in the sample shop, corrected. EFF-05 not run, declaration `68cc84c6f3aeaa253d500d561c6062ce6707370e7ca5ca4c52bb955e342d33b3` unchanged. Failed approaches: a choice that opens an order again (could charge twice, removed); comparing single columns (missed failed refunds).
- **One slip in C4:** an early script that was never committed pressed "Buy" once in a container with network, with made-up keys. One `POST /v1/orders` most likely reached `api.razorpay.com` and was refused. The committed script has no network.
- **B4** (AR-13, AR-14, AR-17): commands, two runs and twelve points of its reader in [47](https://github.com/dhanushgowdars/ReclaimRail/pull/47). Results as in `ENGINEERING-EVIDENCE.md`; run 1 with its own mistake in the set-up stands unchanged beside run 2. No model was asked.
- **Nothing was lost:** between `8875dbc` and `c6176c4` files under `benchmarks/`, `studies/`, `simulation/`, `evaluation/` and `research/` were only added; of the older ones only `benchmarks/guard/README.md` got new results. The locked branch stands at `8dc10c3`.

## 28 December 2026: A5, the last shared parts of the backend

`DEC-249` to `DEC-253`; AR-13, AR-14, AR-16, AR-17, F-27, EFF-09; T-39, T-84, T-117, T-123 to T-134. Base `c6176c4`, handovers of [46](https://github.com/dhanushgowdars/ReclaimRail/pull/46) and [47](https://github.com/dhanushgowdars/ReclaimRail/pull/47). Simulated Razorpay, a stand-in for the mail server, saved answers. Not run: Razorpay, outside AI, real e-mail, EFF-05, any study, drand, protected data.

**1. Joined**

- **Modes of the AI:** the two newer parts are known to the entries of the modes. The look after a payment, the frequent and the hourly round and the look before a plan get their reader from one place, `explaining(settings)`, which asks the mode of the shop each time. If that fails, the rules answer alone. A step of `incident-detection` notes what became of each explanation. A reader that nobody reviewed is refused with 409 and no longer breaks the page.
- **E-mail for notices:** five settings, default `simulated`; the start refuses `email` in production, without the four values, with a key used elsewhere, without HTTPS. At most two e-mails a round.
- **Missed stops:** `GET /recovery/missed-stops` for one shop, with every saved result and `not_enough_yet`. Its page is Stage 4 (`DEC-133`).
- **Simulated Razorpay** knows a payment's list of refunds; two tests of C4 no longer add it themselves.

**2. Corrected**

- **The refund in the same second** (T-128). Eight of the new tests failed on the old code, 137 passed; now 145. Two causes: the look counted as later than the refund, and an answer from before the event used up the name of the one after it. 120,000 invented stories with looks inside the second (three seeds, by hand): none wrong. The test of B4 that waited a second no longer waits.
- **The ports** (T-129). A number is given once for each test run and held on its UDP side.
- **The split of CI** (T-130): the times come from [52282468450](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52282468450) and [52282476946](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52282476946). By alphabet the parts were about 582, 510, 273 and 601 seconds; by the table 493 each. Every file is in exactly one part; a test checks it. `ci.yml` is unchanged.

**3. Independent read** of `2001ab8` by an AI helper that had not written it, with trial tests on a database of its own. **Nothing blocks; one real defect, one older error about money, two limits.**

| Found | Before → after |
| --- | --- |
| the mode cannot be read (table gone): the diagnosis by the rules is lost as well. My own test had used a stand-in that failed in another way, so it proved less than its name | 0 of 3 looks stored it → 3 of 3 (T-133) |
| refund A fails after one second, refund B is made after four: 600 returned, true 300. In `main` since A4.1 | 551 of 72,000 invented quick stories wrong → 0 (T-134) |
| in the second of an event its higher total wins, until the next look | kept, written down |
| after a change to `email`, approvals that already have a notice get no e-mail | kept, written down |

The five new test cases fail on the first form `2001ab8`. The reader tried and could not break: names of stored answers in about 1,050 stories with the real services, one shop seeing another, any way to shadow or live, an e-mail without its setting, keys in errors, the split (4,432 tests, none missing, none twice). **The two corrections were read by nobody else.**

**4. Checks here**

- Before the read: 145 tests of the refund rule and its storage; 157 of reconciliation, outcomes, random stories and changed amounts; 207 of shadow parts, diagnosis, investigations, missed stops, notices and settings; 5 with real processes (staff page, both whole ways, 202 s); 13 with real processes (`test_whole_runtime_integration.py`, `test_shop_acceptance_integration.py`, 286 s). All passed.
- After it: 86 and 62 of the refund rule and its storage, 36 of the AI parts, 370 of messages, promises, modes, investigations, shadow parts and looks, 141 of diagnosis, the shop's entries, joined parts, random stories and changed amounts, 2 with real processes. All passed.
- `ruff check`, `ruff format --check`, `mypy app` (390 files), `alembic check`: clean. Links and table columns of the changed documents: no new fault.
- GitHub Actions: `931d4fa`, push [52299850239](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52299850239) and pull request [52299855943](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52299855943): all ten jobs passed in both, 4,437 backend tests (815, 1,963, 897 and 762), 94 in `studies`, 27 browser tests. The four parts: tests of the longest part 601 and 599 seconds before → 541 and 570; between longest and shortest part 328 and 283 seconds → 61 and 131. The number of tests grew by 50. The machines of GitHub differ, so the parts are never equal

**Changed tests of others,** each because its subject changed: `test_approval_notice_email.py` (nothing could make the transport → only the setting can, and it is off); `reader=None` → `reader_for=None` in four files; `test_ai_parts_in_use_integration.py` (an answer that came while off, new name and the ways that did not ask before); `test_guard_runtime_agent_integration.py` (waiting second removed). No test was removed or loosened.

**Setup** (`DEC-160`): `apps/api/.env.example` has the five settings with the same defaults; root and web examples need nothing; `README.md` and `docs/operations/local-control-plane.md` say what is new, also the shop's staff password and its event `refund.failed`. No worker, table, migration, image, dependency or CI job changed.

## 28 December 2026: the second calculation of the money

`DEC-254` to `DEC-256`; F-27, F-34, AR-15, EFF-10; T-115, T-135 to T-138. Base `7e94dc3` (A5 merged, run 368 on `main`, [52305914210](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52305914210), passed), branch `claude/stoic-albattani-8nhrny`. Depends on nothing that is not in `main`. Simulated Razorpay. Not run: Razorpay, outside AI, real e-mail, EFF-05, any study, drand, protected data, step 2.

**1. Built**

- `app/reconciliation`: own reader of raw events (`events.py`), own method for refunds (`money.py`), plain `SELECT` (`records.py`), comparison (`compare.py`), pages and the read-only transaction (`check.py`), words for a person (`report.py`), a command (`__main__.py`). Contracts, section 46.
- `recovery_invariant_monitor.py`: the five old checks are unchanged; after them the next 200 purchases are calculated again. Differences go into the same emergency stop. `recovery-compensation` keeps the place and shows three counts in its heartbeat.
- `GET /recovery/money-check`, reviewer only, one shop. Its page is Stage 4 (`DEC-133`).

**2. Accepted against the roadmap**

| Asked | Result (TEST) |
| --- | --- |
| no difference in all random stories | 27 of 27: none. 10 have a payment whose way the events do not prove, `cannot_be_checked` (T-137) |
| the replays of `studies/hero_scenarios` | 15 of 15: none. The saved evidence files are unchanged |
| the way through the real processes | matches, through API and command. Then one rupee was taken out of the ledger: the running worker found it, paused the shop, corrected nothing |
| at least ten planted faults of the ledger | 15 of 15, and 13 of 13 in payments, purchase and result to the shop. Every kind of difference is planted at least once. The five old checks find 2 of the same 28 (measured once by hand) |
| missing events never "right" | events of a payment gone, of all payments gone, of another shop, unreadable, contradicting: `cannot_be_checked`. A stored refund whose event is gone: `difference` |
| imports nothing it checks, a test enforces it | imports, hidden imports, what is in memory, only `SELECT`; twelve ways in are noticed |

**3. Wrong in the new check itself, found by its tests, closed**

| Found | Before → after |
| --- | --- |
| a deleted credit was not seen while the entry of the ledger stood | nothing → `credit_missing` |
| **all events of a claimed payment belonged to another shop: "matches"** | false right → `cannot_be_checked`; a last guard now looks at every claimed payment |
| a status that is a list broke the whole page, and the round would have stood still | error → that event is `event_unreadable`, the others are checked; 5,000 broken payloads |
| a total above the paid amount was cut down silently | cut → `event_unreadable` |
| a payment on a link whose event names neither link nor known order was called a difference in about 11 stories | my assumption was wrong, not the product → `cannot_be_checked` |

**4. The new check at the end of the existing tests** (by hand, not in CI): 1,040 tests with a shop, 1,052 purchases, among 1,172 passed tests. 921 match, 123 cannot be checked (many of these tests end in the middle of the work or hold back an event on purpose), 8 differ. The 8, in 7 tests: four in states that a test writes by hand, three where the test invents an answer that puts the payment of the link on the shop's own order, one ledger that the test had not brought up to date yet. An earlier run showed a ninth: a row whose writing the test makes fail on purpose. No unexplained one.

**5. Found in the product, not corrected:** T-135 (a return overlooked when events of a refund are lost), T-136 (seed 5,955; 27,482; 99,699), T-137 (a payment on a link in two purchases). Simulation, 43,213 invented refund stories: with every event the true amount was never outside the answer; with 30% of the refund events lost it was outside in 9,312, and the product contradicted the events that were left in 165.

**6. Slips.** Two test runs on one database disturbed each other (three stories failed); since then each run has its own. While four runs shared the computer `test_workers_at_the_same_moment_draw_once` failed once, then never again in 8 runs (T-138).

**7. Checks here:** 100 new tests; 28 of the random stories; the 15 replays; 34 with the real processes (whole ways, all workers, shop, start and migrations). `ruff check`, `ruff format --check`, `mypy app` (399 files), `alembic check`: clean. 200 purchases beside 100,000 events: 0.25 seconds. GitHub Actions: `674d13b`: push [52351292664](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52351292664) and pull request [52352305544](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52352305544), all ten jobs passed in both, 4,537 backend tests (1,978, 846, 964 and 749), 94 in `studies`, 27 browser tests, 100 more than before.

**Changed tests of others:** the random stories, the replays and the whole way ask the new check at their end. No test was removed or loosened.

**Setup** (`DEC-160`): no setting, table, migration, dependency, image, worker or CI job changed. `docs/operations/local-control-plane.md` and `README.md` name the command and the entry. The times of the new test files stand in `seconds_of_test_files.json`.

## 29 December 2026: a difference of the money pauses nobody

`DEC-257`, `DEC-258`; F-27, F-34, AR-15, EFF-10; T-139, T-140. Same branch and pull request, [49](https://github.com/dhanushgowdars/ReclaimRail/pull/49), on top of `563919c`; `main` is still `7e94dc3`. Simulated Razorpay. Not run: Razorpay, outside AI, real e-mail, EFF-05, any study, drand, protected data, step 2.

**1. Why.** An independent read, handed over by the owner, found three pauses that were wrong or too wide. All three were run again on `563919c` before anything was changed:

| Story | On `563919c` | Now |
| --- | --- | --- |
| B1: a refund event waits 20 minutes, then the ledger is a moment late | shop paused, and still paused after all matched | told as a difference, gone after the ledger followed, no pause |
| B2: Razorpay's answer before the first event, no account stored, then a wrong amount | **every shop paused** | told, "shop unknown", no pause |
| B3: an old fault, looked at and released three times | three stops, one after another | told in each round, no pause |

**2. Changed.** `recovery_invariant_monitor.py` is again the file of `main`, byte for byte. The watching of the money has its own file, `money_difference_monitor.py`; its result is no impossible state and it cannot load the stop. The worker calls one after the other and counts them apart. `app/reconciliation`, the entry and the command did not change.

**3. Who else could pause?** Looked at every place that makes a stop: the impossible states, and a person through the API. Nothing reads the log, the heartbeat numbers or the verdicts to pause anything.

**4. Tests.** `test_money_monitor_integration.py`, 39 tests: B1 to B3; told and not corrected; every planted fault behind a link by itself; two shops that go on recovering, one with a difference; a match and missing evidence; a difference while a stop is active and after its release; the five impossible states with a known and an unknown account, each with its return after a release. Also: neither file can load the other's side; a failing money check does not hold back the impossible states; the worker counts both apart. `test_whole_way_integration.py` now expects no pause for the planted fault, then plants an impossible state and expects one.

**Changed because the decision changed:** two tests of 28 December that expected the pause. One moved and now expects none; the other moved unchanged in what it asks. The whole way expected a pause and now expects none.

**5. From the read, not run again here:** the new calculation finds the counterexample to T-122. The read also reported a defect of a delayed approval. Their details are not in the repository. No older finding was corrected (`DEC-258`).

**6. Checks here:** 39 new and changed tests of the monitor; 107 of the calculation, its independence and the worker; 80 of the safe core; the whole way with real processes, 125 seconds. `ruff check`, `ruff format --check`, `mypy app` (400 files): clean. GitHub Actions: `3e119a1`: push [52458377006](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52458377006), all ten jobs passed. Pull request [52458383013](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52458383013), the same commit: **one of 4,577 backend tests failed**, a race in an older test (T-141); 4,577 backend tests (2,091, 922, 757 and 807), 94 in `studies`, 27 browser tests, 40 more than before.

**7. The failed test.** `test_3_a_payment_on_another_order_of_the_purchase_ends_the_request` found two rows of `purchases` with the payment instead of one. Run again here with both orders of arrival: if the payment of the second order is worked on before that order is joined, the joined row keeps the number of the payment as history, so there are two rows; if the order is joined first, there is one. Both times the payment belongs to the one purchase, the money is counted once and the new check says `matches`. No file of the join was changed by this branch. The test was not changed either, because it is outside this task (T-141).

**Setup** (`DEC-160`): no setting, table, migration, dependency, image, worker or CI job changed. `README.md` and `docs/operations/local-control-plane.md` say that a difference pauses nobody. The time of the new test file stands in `seconds_of_test_files.json`.

## 29 December 2026: Batch 1, corrections inside the roadmap

`DEC-259` to `DEC-262`. Base `main` at `9d64019` (pull request 49 merged; GitHub Actions run 377, [52463501870](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52463501870), all ten jobs passed). Branch `claude/cool-mendel-8zy7xd`. Five lanes, each with its own worktree, PostgreSQL and Redis, without any way outside. One reader for each lane who wrote none of it. Simulated Razorpay and stand-ins only. Not run: Razorpay, outside AI, real e-mail, drand, EFF-05, the second pilot, Stage 2.6, any benchmark.

### CI

"Backend quality" is the check that the rules of `main` ask for, and it needed only the code checks and the backend tests, although its comment said every job. It now needs every other job. `test_the_required_backend_check_fails_unless_every_other_job_passed` compares the list with the jobs of the file.

### Lane A: a person by the facts of the moment

F-22, F-29, AR-06, AR-15; T-142 to T-146; `DEC-260`, `DEC-261`.

**1. Reproduced first.** The owner's file of 39 stories on `9d64019`: 27 failed, 12 passed.

**2. Results,** each file on the code before and after:

| File | Before | After |
| --- | --- | --- |
| `test_unclear_failure_after_planning_integration.py`, the owner's 39 | 27 failed, 12 passed | 39 passed |
| `test_approval_enforcement_integration.py`: threshold, joined orders, failure during the request, repeats after an error, two workers | 23 failed, 3 passed | 26 passed |
| `test_unclear_failure_after_the_link_integration.py`: message, reminder, shop message, address | 34 failed, 4 passed | 38 passed |
| `test_monitor_missing_approval_integration.py` | 35 failed, 18 passed; the ten later tests about messages: 4 failed | 63 passed |
| `test_ended_plans_integration.py`: against the first form of this lane | 25 failed, 11 passed | 36 passed, later 37 |

Four of the 23 fail before only because an argument did not exist, and two of the 25 because a field did not.

**3. The independent read** of the first form found two errors that stopped it: two workers could send two first messages after a returned step (T-145), and a yes about a message was not bound to its facts. It also found: the page did not say what the person decides about; no notice for a question about a message; a returned message could be left without a question; a false alarm of the monitor after an upgrade; the cost of the monitor; T-146. All corrected. **The same reader looked at these corrections again:** all hold, with 14 random runs of up to four message workers and a file of the owner's 39 stories that is byte for byte the original. One new small error, a message left by an older version that kept a held case silent, was corrected with a test (1 failed → passes); nobody else read this last one.

**4. Changed old tests.** `test_recovery_action_worker.py` expects the new argument. No assertion about money, contact or approval was changed.

**5. Neighbours here:** 519, 1,114 and 69 passed, among them the simulation, the Payment Lab, the whole ways and all workers. Failed once and not explained for certain: `test_no_allow_after_the_shop_ended_or_changed_the_purchase[amount_changed-…]`, when reading the payment took too long under load; three later runs passed. Four failures of `test_ended_plans_integration.py` came from a case that an earlier run had left in the database.

### Lane C: disputes, the first amount again, the shop of a payment, two races

F-29, AR-10, AR-15, REG-02; T-107, T-108, T-140, T-141, T-151, T-152.

| File | Before | After |
| --- | --- | --- |
| `test_disputes_reach_a_person_integration.py` | 11 of the first 14 failed | all pass |
| `test_recovery_planner.py`, new cases | 4 failed | 35 passed |
| `test_the_first_amount_again_integration.py` | 17 of 21 failed | 21 passed |
| `test_a_payment_learns_its_shop_integration.py` | 15 of 17 failed; first event of a stranger: 4 failed | all pass |
| `test_a_shorter_look_at_a_hold_integration.py` | 4 of 9 failed | 9 passed |
| `test_shop_acceptance_integration.py`, stories 3 and 5 | depended on which worker is faster | both orders forced, pass |

**The independent read** found a dispute that still ended without a person, a refused event that left its account, two shops with one number, a dispute that waited for the morning, and a slow question. Corrected and looked at again. **One correction was wrong:** an order without a shop stayed alone, and the reader then showed two links for one purchase and a message after the money had come. It was taken back; what is left is T-152. Moving a waiting message to "now" sends nothing at night: tried with one and three workers and with a dispute that disappears again.

**A mistake of this lane:** its first commit broke two tests of `test_payment_lab_recovery_service.py`, a file that it had not run. A stand-in answered every question with yes. A fixture now says that nobody disputes; no assertion changed.

**Changed old tests:** `test_b2_a_purchase_without_an_account_stops_no_shop` relied on the defect of T-140 and now removes the event that would name the shop. What it expects is unchanged.

**Neighbours here:** 1,488 passed in 64 files, and 13 with real processes. **After joining with lane A:** both had given the choice of the next step an argument of its own; both stay. The new files of both lanes together: see "Together" below.

### Lane B: refunds, more than two payments, joined purchases

F-27, F-34, EFF-10; T-122, T-134 to T-137, T-147 to T-150; `DEC-263`.

| File | Before | After |
| --- | --- | --- |
| `test_refund_old_answers.py`, the rule alone | 17 of 24 failed | pass; one test says what stays wrong (signed old totals) |
| `test_refund_old_answers_integration.py`, the recorded story | 6 of 10 failed | pass |
| `test_third_payment_integration.py` | 20 of 29 failed | 33 passed |
| `test_third_payment_reconciliation_integration.py` | 6 of 7 failed; the second calculation said `matches` | 7 passed; with the old product it says `double_payment_not_marked` |
| `test_random_payments_of_a_purchase_integration.py`, up to four payments | 20 of 60 wrong | 0 of 600 |
| `test_double_payment_history_and_joins_integration.py`, after the independent read | 33 of 42 failed on this lane's first form | 42 passed |
| `test_reconciliation_money.py` | seed 5,955 was a known exception | the exception is gone, nothing else changed |

**Generators:** the tables, each generator with its own number of stories, stand in `apps/api/benchmarks/refund-rule/README.md`. They are simulations and are not added up.

**The independent read** of the first form found one blocker, older than this batch: with two purchases paid twice the history wrote in every round (T-149). It also found that a join could hide a double payment, which was worse than before this lane; old rows that still named a returned payment; a paid link without a payment's name; news later than seven days; answers up to 15 minutes old; and a refund that stayed in "recovered" after a join (T-148). All corrected.

**Three earlier forms of the refund rule were thrown away,** because a row of a generator became worse or stayed wrong: `attempts-that-were-not-kept.txt`.

**T-135 was only tried beside the product.** The text and its effect stand in the tracker; the owner decides.

**Changed old test helper:** `named()` in `test_third_payment_integration.py`, two more names of payments.

**The second look** of the same reader, on `b3e7d05`: seven of the eight points hold in its trials, the paid link without a name only in part (T-147). It found one new error, worse than before this lane: a worker whose clock is behind wrote the same entry in every round. Corrected with a test (1 failed → pass); **nobody else read this last line.** It tried 270 and 515 random stories with joins, races of eight workers, and ten rows of its own generator.

**The page of the totals became slow:** 0.03 → 0.52 seconds beside 20,000 purchases, because PostgreSQL compiled the new query each time. Switched off for these queries alone: 0.04 seconds. `test_recovery_dashboard_service.py` counted five statements and now expects six, the first by its exact words.

**Neighbours here:** 2,637 without a database; with one 103, 62, 23, 164, 104, 54, 85, 28, 5 and 5 passed. After joining with A and C: 61, 77 and 101.

### Lane D: the reader of messages, ready for a shadow that asks nobody

AR-14, AR-17, F-15, F-36; T-84, T-123, T-124, T-133, T-154 to T-156; `DEC-264`.

| What | File | Before | After |
| --- | --- | --- | --- |
| Modes that cannot be read; failed parts; health | `test_message_worker_goes_on_integration.py` | 4 of 4 failed; later 8 of 13 | 13 passed |
| Shadow: with Test Mode key, provider key, provider, model and a stored `shadow`, no gate | `test_message_shadow_integration.py`, also as a real process | the way did not exist | **0 attempts to leave** |
| The same with a gate handed in by the test and a stand-in | the same | - | asks once, stores the use, changes no other table |
| Both readings of one message, our verdict, what a person decides | `test_message_reading_entry_integration.py` | fields did not exist | 14 passed |
| Is every way closed while nobody has read a message? | `test_unread_message_waits_integration.py`, 112 stories | - | yes for this purchase, no for another one of the same person |

**The measure of T-123 was wrong.** The probe of the coordinator showed it; it is now a test for the first message, the reminder, the address and the guard. The old result files are unchanged; `correction-2026-12-29.json` stands beside them.

**The independent read** found no way for a request to leave and no leak. It found the open way of T-154, which this lane had first denied, a broken reader that looked healthy (T-155), a promise whose version went up without a change, a table that was locked for long, and that the new sum is not only a new name. All corrected but T-154, and looked at again: all hold.

**A failed attempt:** the limit for a locked table first stood inside `StoredModes.get` and broke nine tests of `test_ai_parts_in_use_integration.py`, because parts in the shadow may change no setting. It moved to the callers; those tests are unchanged.

**Changed old tests:** `test_customer_message_ai_integration.py`, the setup only; `test_missed_stop_measure.py` and `test_missed_stop_product_integration.py`, the new names, and `missed_if_nobody_comes == 3` became `waits_until_somebody_reads_it == 1`, because two of the three wait for another reason.

**Neighbours here:** 234, 587, 136 and 160 passed, all workers 5. **No model was called.**

### Lane E: a simulated demo, and only Test Mode keys

AR-12, AR-19, DEMO-01 to DEMO-07, F-24, F-25; T-153, T-157, T-158; `DEC-265`, `DEC-266`.

**1. Keys.** `test_razorpay_test_mode_only.py`: 57 of 82 failed before; all pass now.

**2. The demo.** Commands: README, "The whole product with one command, simulated". Without Docker, in the closed environment of the lane, on `b69a806`: reset, start and play from empty ended with 0, a second play with 0, "all 10 purchases match". A reset while it runs is refused, and an old database with a new folder too.

**With Docker here,** only with changed images, because this computer reaches the network through a proxy: on `b2060b5` start, play, restart of the simulated Razorpay, play, reset and play; on `b69a806` start on old volumes, the check that nothing has a way outside, and one play. **A plain `up --build` first ran in the CI job "Simulated demo".**

**3. The independent read** found that `play` still said "as told" when a link for the high amount was made a few seconds later; a reset that could block the next start, or delete files that the demo had not made; two shortened waits, although the text said none; two lines "checked" that had not been checked; and a check in CI that could pass without checking. All corrected and looked at again. One new small error, a mark in Redis that never ended, was corrected with a test; nobody else read this last one.

**4. Found by the demo.** With the two shortened waits gone, the first play ended with 1: a question had ended and was asked anew (T-158). Two jobs blocked each other once (T-153).

**5. Texts.** Evidence Lab, scenario 02 and the start of the Payment Lab: a small payment needs no person only after a clear failure. No page was redesigned.

**Neighbours here:** 323, 234, 77 and 52 passed. `test_guard_runtime_agent_integration.py` failed once under a load of 29 and passed alone; the cause is not known.

### Together

All five lanes joined, `971e97c`. The approval, refund, whole-way and whole-runtime tests ran at the same time on three databases: 203 passed (approvals, messages, monitor, ended plans), 331 (refunds, third payment, joins, second calculation, disputes, unread messages), 57 (whole ways and shop with real processes, start, migrations, random stories), and the whole runtime with the shadow reader afterwards. `alembic check`: no difference. ruff, format, mypy, `tsc` and eslint clean. The full suite ran on GitHub, see the pull request.

**On GitHub, `971e97c`, both runs failed** ([52502129701](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52502129701), [52502134037](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52502134037)): no test failed, but part 2 of the backend tests was stopped at its limit of 15 minutes, at 98%. Every other job passed, also the simulated demo, there for the first time from a plain `up --build`. Two causes:

- **Lane C had made each round of the intake slower,** about 10 ms, because large conditions were put together anew each time. In a simulation with thousands of rounds that was half a minute: 62 s on the base, 94 s here, 68 s now. The conditions never change and are put together once.
- **The batch brings 700 to 1,000 seconds of new tests.** Five parts instead of four, with the times measured on GitHub. The limit stays 15 minutes, and a test now says when a part comes near it.

**`d42ff43`, with both corrections:** push [52508653829](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52508653829) and pull request [52508662603](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52508662603), all twelve jobs passed. 5,315 backend tests, 94 in `studies`, 27 browser tests. The longest part took 10 of 15 minutes.

**The setup was checked** (`DEC-160`): three new settings and the value `shadow` stand in `apps/api/.env.example` with the defaults of the code; no new worker; no change of the database; no new package; the demo uses the same images as `compose.yaml`; the new job "Simulated demo" runs in GitHub Actions and is needed by "Backend quality".

**Not run:** Razorpay, a model, e-mail, drand, EFF-05, the second pilot, Stage 2.6, a benchmark. Nothing was switched on.

## 29 December 2026: task A, merchant isolation and customer stops

Written by its session, brought in here. Base `0695d26`. T-150, T-152 and T-154, each with failing tests first, then the correction, then the direct neighbours, on an own PostgreSQL 16 and Redis. New tests at the base: 10 of 11, 18 of 22 and 13 of 19 failed; now all pass. The first form of T-152 and T-154 was read once by somebody who wrote none of it: four real errors, corrected with eight tests; the reader's probes pass, except the two that show limits. `ruff check .`, `ruff format --check .`, `mypy app`: clean. No full suite here. No call to Razorpay or a model, no migration, no setting. Three older tests that showed the wrong join were replaced.

**On GitHub:** `505a645` failed with five outdated unit tests ([52529802352](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52529802352)); `bd2f3ac` changes tests only and passed ([52531705656](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52531705656), [52531714518](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52531714518)). Merged as `240ee1c`, [53](https://github.com/dhanushgowdars/ReclaimRail/pull/53).

## 29 December 2026: task B, AI beside the payments, built and closed

Written by its session, brought in here. Base `0695d26`. Built: see the pull request. Independent read: no way out; five errors behind an open gate, corrected with tests. Checks: ruff, mypy (404 files), tests of the changed parts and their neighbours in parallel parts. On `8b5cc33` [52528656027](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52528656027) (push) and [52528664360](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52528664360) (pull request): all twelve jobs, 5,429 backend tests, 99 in `studies`. **Not run:** a model, Razorpay, EFF-05, the second pilot, Stage 2.6, a benchmark, a simulation. Merged as `13151f0`, [52](https://github.com/dhanushgowdars/ReclaimRail/pull/52).

## 29 December 2026: tools for one Test Mode run (task C)

Written by its session, brought in here. Base `0695d26`. EFF-09, AR-10, AR-12; T-17, T-135, T-137. New: `apps/api/studies/test_mode_run/` (check, door, questions, answers, rehearsal) and `TEST-MODE-RUN.md`; the simulated Razorpay can pay a link and give money back. 85 tests of the tools and the demo passed; ruff clean. **Rehearsal, SIMULATED, twice, all scenarios as told:** address 62 seconds after a clear failure and one credit; an unclear failure blocked for 24 hours; a link withdrawn after a second payment on the first order; a paid link credited once; a full refund taken off; a failed refund still counted; the way with a person after 24 hours for the shop and the Payment Lab. **One independent reader followed the runbook once:** 20 remarks, among them a button that does not exist, a shop order and a lab run that cannot be found again on day 2, and a note that stands only on the page of the staff. All corrected, not read again. **Not run:** Razorpay, a model, e-mail, a tunnel, PowerShell, Docker, a browser, the full suite here.

**On GitHub:** `b253927` passed ([52526682909](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52526682909), [52526689111](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52526689111)). Merged as `2648bbd`, [51](https://github.com/dhanushgowdars/ReclaimRail/pull/51). `main` with all three tasks: [52535425807](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52535425807), all twelve jobs passed.

## 29 December 2026: review of the product, and documents brought in line

`DEC-274`. Base `2648bbd`. **Documents only.** First a review of code and documents that changed nothing, then this batch.

**Compared:** `git diff 7e94dc3 2648bbd`, `git diff 2648bbd origin/main` (empty), the pull requests 49 to 53 with their merge commits, last commits and CI runs, and the code at each place named in T-162 to T-166.

**What was stale and is corrected:** handoff, next task and blockers still waited for pull request 50; T-150, T-152 and T-154 were "open" in tracker, matrix, contracts and README; the column "Today" of the inventory was from A3; the evidence index said that the product has no path on the original order; README named the AI as the source of the recommendation.

**Checked against the owner's delivery guide,** `ReclaimRail-Delivery-Guide.md`, 29 December 2026, SHA-256 `d4e11fc3df349a1dda253f6c7eef88ef8cf33955679eebb672274f31001dda89`. The file itself is not stored: its useful parts stand in `MASTER-ROADMAP.md`, "End-to-end delivery", so that no second roadmap exists. One point of it is more exact here: the way back from the customer exists already in the sample shop (`customer_writes`); what is missing is the message to the customer.

**The nine corrections at `7e94dc3`:** the owner reports an independent read that confirms them. Searched in this repository with its history and in the files that this session could reach; not found. The audit in `research/a4-audit-2026-12-28/` is not that read. Recorded as "reported, source missing"; no status changed; nothing repeated. The comparison with today's code stands in `ENGINEERING-EVIDENCE.md`.

**Left over, because it is no document:** the times of six test files for `apps/api/tests/seconds_of_test_files.json`, from the pull requests 52 and 53. For session A with its next change of code.

**Checks here:** every changed file is Markdown; links to files and headings; number of columns in each changed table; each decision and tracker number once; Part 1 of the register, the research files and the archive unchanged; decisions and work log only added to; no status raised. The tests that read documents run on GitHub, not here.

**Not run:** the test suites, Razorpay, a model, e-mail, EFF-05, Stage 2.6, a pilot, a benchmark, a simulation. Nothing was switched on.

### The three archives about `7e94dc3`, later on the same day

`DEC-275`; AR-06, AR-09, AR-11, AR-13, EFF-05; T-02, T-83, T-107 to T-110, T-122, T-133, T-134, T-142. The owner found and handed over the sources that were "reported, source missing" above.

**Checked:** SHA-256 of the 3 archives, then of 53, 14 and 15 files inside: no difference. No live key, phone number or address of a customer was found by a search for their patterns. The archives, their patches and scripts are not in the repository.

**Compared by reading, nothing was run:** each function that the review names, at `7e94dc3` and at `2648bbd`, by its parsed code. Of the nine corrections only the functions of T-105 and T-106 changed. **This corrects the first form of this batch,** which had marked parts of T-83 and T-110 for another look, because it compared files and not functions. The 39 tests of the archive and the file in `main` are the same, byte for byte.

**Not run:** any test, trial, patch or simulation of the archives, EFF-05, Razorpay, a model, e-mail.

## 29 December 2026: session A, from a failure to its end (scope 2)

`DEC-276` to `DEC-278`; F-24, F-06, AR-14; T-154, T-163, T-167. Base `c6b68eb`, branch `claude/brave-johnson-73vkrl`, [56](https://github.com/dhanushgowdars/ReclaimRail/pull/56). Before the first change: `main`, the pull requests 51 to 54 and the run of `main` [52552066160](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52552066160), all twelve jobs passed. Own PostgreSQL 16 and Redis, thrown away after it. No table, migration, setting or default changed. Files of the sample shop, the demo and the AI were not touched.

**1. An order without a receipt** (T-163). Shown first through the real adapter with written answers: 9 of 17 tests failed, all pass now. The other 8 keep what was right: known receipts, two different numbers, two shops.

**2. Going on after a harmless message** (T-154). The word to the shop waits, the history says so, and after the finding "harmless" for every such message it leaves once. 27 stories: reading alone, two decisions, two workers, two people, a real stop, money that came meanwhile, another open message, the hours, a second message, an unclear answer of the shop, the end of the address, a yes that is missing, old or about other facts.

**3. The end of a link** (T-167), found while tracing each time limit. 18 of 25 stories failed at the base, all pass. With the stories of the independent read there are 35. Silence before, at and after the end and after a restart: one message, one reminder, one end, nothing earned. A payment that is told later counts once.

**What was looked at and is right already:** the address of the original order ends on our server at each opening, and a customer who had Checkout open before can finish (`test_original_order_recovery_integration.py`). A payment before the reminder and an unclear dispatch: `test_recovery_reminder_integration.py`. An ordinary failure and the Payment Lab have separate ways in; both switches are off by default.

**The independent read:** one reader who wrote none of it, on a database of its own. **First look, 7 points.** Corrected: two joined orders could get a second link and message beside one that was not over; cancelling was tried every minute for ever and no person saw it; a disputed case left its person; the id of our own action was lost for an order without a receipt. Listed: reading a message before the address exists is enough (`DEC-267`), Razorpay ending a link some seconds late, no shortest time left for an address. **Second look, only at these corrections,** found three more: a case nobody could close, which held up a joined order; the same two orders joined the other way round; an hour of waiting although the purchase was paid. All corrected. 12 stories failed on the older commits and pass now. The last three corrections were checked by tests and not read again.

**A mistake of this session, noticed by GitHub Actions:** the first push changed four files of the simulation so that its links name their end. Three of them belong to the measuring code that is locked for 2.6, and the lock refused (run [52564406416](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52564406416), parts 2 and 3). They are back, byte for byte; no lock, hash or saved result was touched. The end is now added from outside, in `simulation/commercial/link_ends.py`.

One older test let a first message leave after nine days on a link of one day. It now uses a link that lives longer, because no message leaves after the end of its link any more.

**Checks here,** in parallel parts: ruff, mypy (406 files), the three new files, their direct neighbours and `studies` (154 tests: the saved results come out again). GitHub Actions: on the page of the pull request.

**Not run:** the whole suite on this computer, Razorpay, a model, e-mail or SMS, EFF-05, Stage 2.6, a pilot, a benchmark. T-164 stays as careful as it was, T-135 is not touched. **The joined journey with the sample shop is not accepted by this.**

## 30 December 2026: Package 1, one joined journey with safe delivery

`DEC-279` to `DEC-282`; AR-01, AR-12, AR-14; T-162, T-168, T-169; scenarios E1 to E4. Base `c960160`, branch `claude/focused-meitner-wjawu8`. Before the first change all twelve checks of `main` were green ([52791844467](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52791844467)). Own PostgreSQL 16 and Redis. One migration, `f7c2b9e4a815`: five columns on `merchant_deliveries` and two reasons for the end of an address. One setting, `RECLAIMRAIL_ORIGINAL_ORDER_MINIMUM_MINUTES_LEFT=15`. The form of `recovery.intent` and `purchase.result` is unchanged.

**A. Fifteen minutes.** Before the first try the word is taken back, the address ends, no contact counts and the rules judge again. After a try without an answer the repeats end and the address stays. With the old code 3 of 4 tests at the limit failed; the fourth, exactly 15:00, was right before.

**B. A permission right before each letter.** `POST /merchant/delivery-permission`: signed both ways, at most 60 seconds, shorter where the 15 minutes or the contact hours end first. The shop looks at the end again directly before it writes, keeps no permission, and writes nothing without one.

**C. What became of the letter.** `POST /merchant/delivery-outcome`: `written`, `not_written`, `unclear`. Only `not_written` gives the contact back, only once, and only if nobody used the address and no payment was reported. The first word stays; a contradiction counts the contact again and asks a person. With the old way of counting, 2 of 2 tests about a returned contact failed.

**The shop** (`apps/sample-shop/shop.py`): its new tests against the old file: 42 of 119 failed. With the tests of the independent read there are 123. Two older tests were changed on purpose. `test_unread_message_waits_integration.py` looked 13 minutes before the end of an address, now 16. And in the shop a letter whose check was too old could be taken up again by a repeat. Now that is the end of the letter and is reported.

**D. The demo.** The shop's test inbox is switched on, and letters are counted as files in it. Seven stories: E1 to E4 (E4 in two), late success, high amount. The wait of 24 hours is not shorter. The first form took about 5½ minutes, too long for the three plays of the CI job, so the second look at E3 now happens after the two stories of E4.
From empty on the corrected code: 17:16:31 to 17:20:56 UTC, ended with 0; letters for the nine customers 1, 1, 0, 1, 1, 0, 0, 1, 0, one credit, 10 of 10 purchases match. Repeated without a reset: 17:20:56 to 17:25:26, ended with 0, 20 of 20 purchases match. The traces are those of the first.

**The independent read:** one reader (an AI helper) who wrote none of it, on a database of its own. It found no way to a second letter with an honest shop, and five errors, all corrected. Each has a test that failed before, 6 tests; the last point is a text.
1. **A contact was given back although somebody used the address:** the customer pressed the button while Razorpay could not answer, so the address never "opened". A second letter could follow. Now each question to Razorpay for the address counts as somebody.
2. The shop could write without a permission if the word was repeated between its two looks and its clock did not move.
3. A clock of the shop that is set back made a permission longer. It is measured with a clock that nobody can set, too.
4. A second worker could end a try that was still running, and the answer of the shop was then ignored.
5. A word for an order that was over or replaced got no report; and the text of the 60-second limit did not name a payment.

**Mistakes of this session:** the test of the whole way ran at first with the Redis database of the running demo, failed to start and emptied it; that play is not counted, and both were run again apart. The first look for "failed before" passed with 21 tests, because the filter had not chosen the tests that matter. Chosen by name they failed as they should.

**Checks here,** in parallel parts, all passed: ruff, mypy (410 files), `alembic check`; the letters (60), the sample shop with its staff and the contract (232), acceptance of a shop (10), original order (47), races and storage (59), migrations, configuration, demo, purchase and money monitor (242), possible stops, hours, looks before a contact and harmless messages (205), two shops, disputes, amounts, outages and reminders (113), the whole way through the processes (1); types and lint of the one changed page. GitHub Actions: on the page of the pull request.

**Setup lines checked** (`AGENTS.md`): the setting in `apps/api/.env.example`, the contracts and `docs/operations/local-control-plane.md`; the root and web examples need nothing; the shop's three settings existed; no new worker, dependency or image; the migration up, down and up again, also with data; new tests run in the backend parts of CI by themselves.

**Not run:** the whole suite on this computer, Razorpay, a model, e-mail or SMS, EFF-05, Stage 2.6, a pilot, a benchmark. E5 to E7 are open.

## 30 December 2026: Package 2, a model may ask for more care, and the tools to compare models

`DEC-283`, `DEC-284`; AR-14, AR-17; T-170 to T-172. Base `b82457f`, branch `claude/focused-meitner-wjawu8`. Before the first change `main` was compared with the merge of [57](https://github.com/dhanushgowdars/ReclaimRail/pull/57). Its run [52805848226](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52805848226) was still going; one test failed in it later (below). Own PostgreSQL and Redis for each part of the work.

**A. The mode `assist`.** Between `shadow` and `live`, for the reader of messages. The way that adds care existed (`add_caution`) and is used as it was. New: the mode with the five gates of `live`; the gates and the mode asked again in the transaction of the effect; too many refused answers take it back; the setting, refused in production and without a Test Mode key; one migration, `a4d7e1c95b38`, that lets the word be stored for this one part.
Six places told a model from the rules by "shadow". With `assist` that would have mixed the words of a model with those of the rules, in the facts of a purchase among others. They look at the reader now.

**B. One message in plain words,** in the API that exists: what was said, by whom it was seen, what our records say, what is open, what was done, why a person, what next, and a short answer for the customer that confirms nothing. Fixed sentences, no page.

**C. Shown with eleven messages** ([`evidence/package-2/`](evidence/package-2/README.md)). The answers were written by hand. **No model was asked.** The same possible stop is let through in `shadow` and without a gate, and held in `assist`. While reading them, two faults of the first form were seen and corrected: "This order is paid" looked like our own word, and in `shadow` the reason for asking a person was missing. And T-170 was found.

**D. Comparing models** (`d6bb92f`, by a second session on its own branch): `python -m app.evaluation.messages.compare` with `estimate`, `rehearse`, `run` (ended with `LiveCallsLockedError`) and `report`. An audit hook saw no contacted host, and in its control it saw and stopped both providers. T-171 was found and corrected.

**The failed test on `main`** (T-172): the time for one look was used up on a slow computer. With the time used up on purpose it fails with the same message. Only the test and the number of parts changed.

**Checked for "would fail":** six deliberate errors in a copy: effect without asking again, facts told apart by "shadow", one gate instead of five, noticed stops told apart by "shadow", a person overruled, an open notice ignored. Five were caught; the last has a test now. For D eleven of its own were caught. **Not tried there:** taking out the check of the approval and the replaced connection, because such a copy could have reached a real provider. Direct tests cover both.

**Mistakes of this session:** the first form of the migration rewrote stored answers when going back, which the database forbids; found by the test with data. The older rule now holds for new rows only, and the history stays.

**One independent read,** read-only, of all of it at `0dd49b0`. Nothing serious: no stop is weakened, no gate can be passed, no other shop sees anything, nothing leaves. It showed seven faults with runs; all are corrected, and each new test failed on the old code:

- "Read" was enough to let recovery go on after a stop that only a model saw. Now a person must say whether it is one.
- A stored decision said that a model changed nothing when only its care held the purchase.
- Sentences that could be untrue: "Nothing was changed" while a promise held contact, "contact has ended" after a new yes, "we are checking it" for ever, "our records do not show it" after they did, "nothing to add" after a check was asked for, and a saved answer called a reading of a model.
- One of two claims of the same kind was hidden, also when it disagreed with our records.
- The receipt called an answer "used" that added nothing, and did not say which reasons came from a model.
- After going back a version the older code would have taken a model's words for those of the rules.
- The minutes in `MESSAGE-EVALUATION.md` were not those that `estimate` prints.

The same reader looked at the corrections once: six hold completely. Left was the first one when the rules were unsure themselves and the model saw a clear stop; "read" was still enough there. Corrected, with a test that failed before. Two small ones: a payment that alone knows its shop, and the new field of the receipt now appears only when it says something.

**Checks here,** in parallel parts, all passed: ruff, mypy, `alembic check`; assist and its examples (57), modes (45), explanation (20), readers, shadow and limits of messages (209), promises, noticed stops, receipts and contribution (250), migrations up, down and up with data (17), comparison and its neighbours (228 and 486). GitHub Actions: on the page of the pull request.

**Setup lines checked** (`AGENTS.md`): the setting in `apps/api/.env.example`, contracts 28 and 43 and `docs/operations/local-control-plane.md`; root and web examples need nothing; no new worker, dependency or image; six test parts instead of five in `ci.yml`, and the times of the new files.

One neighbouring test about changed amounts failed once here. Cause, proven in the stored rows: the test database still held the purchase of another test shop from a run that was cut off by its time limit, and the worker of the test took that one. With a clean database all pass. Nothing in the product was involved.

**Not run:** the whole suite on this computer, a model, Razorpay, e-mail or SMS, EFF-05, Stage 2.6, T-116, a pilot, a benchmark.

## 30 December 2026: E5 to E7

F-06, F-24, F-27, EFF-10, AR-05, AR-11, EFF-03, EFF-08; T-135, T-137, T-173. Base `b82457f`, commit `1cb7df1` on `claude/e5-e7-journeys`, then joined with Package 2. Built by a second session on its own worktree, databases and ports. **No code of the product changed.**

**Built.** The demo has nine stories. New: paid another way while an address is open (E5; a second payment on the first order stands in for a late success and is called that), and one paid link with seven words about three refunds (E6). The real late success is looked at again at the end. E7 is a sheet that `python -m studies.commercial_evidence.build` reads from seven saved files, with their hashes.

**Plays, all SIMULATED:** from empty 0, repeated **1**, from empty 0, repeated **1**; after the correction from empty 0 (18:34:41 to 18:39:58 UTC) and repeated 0 (to 18:45:42), 24 of 24 purchases match. Reason of the failures: T-173. The story now ends with a new try of the refund; the check is as strict as before.

**One independent read** of this part, the same reader as for Package 2: nothing serious. It found the cause of T-173 and showed it with the real services; the product is unchanged, because the rule is about money (`PROGRESS.md`, point 61). Corrected: the sheet of E7 told one sign the wrong way round and did not say what `gross_recovery_minor` is, its README called every range open and left out the second saved method, which is against us. And if T-173 comes up in the middle of story 8, the play now says so by its number and keeps the words in the trace, instead of ending; any other answer and any wrong amount still end it. The traces are those of the play before this change.

**Mistake:** the database of the first failure was emptied before it was read. The failure was made again with two more plays.

**Checked:** `studies` and the tests of the demo with PostgreSQL, 230 passed; 24 planted faults, each noticed at its own check; the sheet of E7 fails when a source or the sheet changes. **Not run:** Razorpay, a model, mail, a benchmark, EFF-05, T-116, Stage 2.6, and the whole suite on this computer.

## 31 December 2026: T-173, T-170 and the preparation of the Test Mode run

`DEC-285`, `DEC-286`; F-27, F-34, AR-14, AR-15, AR-17, EFF-09; T-116, T-135, T-137, T-170, T-173 to T-176. Base `c1176c0`, branch `claude/focused-meitner-wjawu8`. Three parts with their own worktrees and databases, then joined with normal merges.

**A. Money** (`60cd9bf`, `1672da6`). The defect was made again with the real services: refund processed, refund failed, our own look a minute later. The correction is narrower than the idea of 30 December. The demo gave way to the old answer; it no longer does. Checks: 197 neighbouring tests (independence, money monitor and refunds 125, random stories 28, whole way and double payments 44), 149 of the second calculation and the demo's checks. On the old code 3 of the new tests fail.
**One independent read,** read-only, at `60cd9bf`: safe to propose. 400,000 random lists of words: no range narrower, no other doubt gone, no influence of the order. It took out each condition once; one was noticed by nobody, so two tests were added, and two sentences were corrected. It confirmed T-174 as another defect that was there before.
**T-116 was looked up, not built and not run:** its new stories are not written. Scope and time: `MASTER-ROADMAP.md`.

**B. AI** (`32f1182`). The privacy step `p2`. Tests: assist, modes and parts 191; shadow, entries, payment AI and worker 152; readers, evaluation and neighbours 627. The five gates: none has passed, and no process can hand one over. `estimate` and `rehearse` work with invented answers; `run` ended with `LiveCallsLockedError`. Prices and limits of Groq and Google come from search results, because their own pages could not be opened from here.
**The question of the owner, can a customer get a letter while a model still reads a possible stop: yes, for what the rules take for small talk** (T-175). Tried once with the real services and a stand-in, 17 cases; that test was not kept. Checked again by hand: `read_by_rules("No thanks")` is complete and has no claim.

**C. Test Mode** (`bb70542`, `4f51809`). Every command and sentence of the runbook was compared with the code. Outdated: no inbox for letters, no permission or report of a letter, one phone number for all purchases, no look at uncommitted work. New: `verify`, "already paid", "stop", limits, approval sentence, instruction. Tools' tests 79, with neighbours 203. T-176 was found and its repetition corrected; 100 tests of the lab and the purchase passed.
**Rehearsals, all SIMULATED,** with the stand-in for Razorpay: before the change 6 purchases match; after it, twice, 9 of 9; once more with all three parts joined (31 December, 05:37 to 05:42 UTC): all scenarios as told, 9 of 9 match, also the one whose refund failed, 71 requests, 0 of them refused.

**Mistakes of this session:** the first form of the new lab test failed for its own reasons (a wrong start value and an open connection), not because of the product. The first extended rehearsal counted 0 requests, because `verify` did not know the address of the stand-in.

**Setup lines checked** (`AGENTS.md`): no setting, worker, dependency, image or migration is new. The new test file runs in the backend parts of CI by itself; `studies` runs in its own job.

**Not run:** T-116, the whole suite on this computer, Razorpay, a model, e-mail or SMS, EFF-05, Stage 2.6, a benchmark, anything on Windows.

**Later the same day: the correction of T-173 taken back** (`DEC-287`). The owner did not accept that 22 uncertain answers became certain although wrong. `twins.py` looked at every story in which the rule took the doubt away: the same stored words occur with a right and with a wrong amount, in 4 of 458 patterns; the strictest condition still left 6 of 22. So `money.py`, `demo/play.py` and `test_simulated_demo.py` were set back to `c1176c0`, byte for byte. Three tests of the withdrawn rule went with it; two new ones and one over 12,000 invented stories hold the doubt, one with the real services. The planted fault "a return that failed and stays in the ledger" is found with the old rule too.
**Checks:** money 38, with the real services 48, checks of the demo 66, monitor, independence and refunds 125 passed; ruff and mypy clean. **Rehearsal (SIMULATED):** exit 0, "All scenarios ended as told". All 9 purchases match, none is uncertain. In the scenario with the failed refund, no answer of our own look left a doubt this time; in the real run it can (`TEST-MODE-RUN.md`).

## 31 December 2026: T-116, the wider random stories

**Start:** owner, 31 December 2026 (`DEC-288`). Base `5b04046`, the head of pull request 60. Branch `claude/t-116-random-stories`, own databases and own worktree. Requirements F-34, F-27, EFF-10. Only tests and documents changed: `test_wider_random_stories_integration.py` (new), one hook in `test_random_event_sequences_integration.py`, the time of the new file in `seconds_of_test_files.json`.

**Built:** the eight missing steps, and beside them the real workers they need: our own look at Razorpay, the message to the shop, addresses, endings, ledger and receipts. `Books` holds what is true at the simulated Razorpay. Rules are checked after every step, the money against the books at the end.

**Checks** (TEST; numbers in [`evidence/t-116/`](evidence/t-116/README.md)):
- `pytest tests/test_wider_random_stories_integration.py tests/test_random_event_sequences_integration.py`: 90 passed in 505 seconds, 62 new and 28 old. The new file takes about 7 minutes.
- Search: seeds 1000 to 1399, 400 passed; after that some steps were made more frequent and two checks were added; seeds 2000 to 2399 with the final code, 400 passed, about 17 minutes in four parts.
- Seven planted faults are found. Five breaks of the product, 60 stories each: noticed in 3, 2, 6, 16 and 1.
- `ruff check`, `ruff format --check`: clean. `test_runtime_configuration.py`: 19 passed.

**Found:** T-177, a deadlock between joining two orders and the ledger worker. No wrong amount, open.

**Mistakes of this session, corrected before the final runs:** in the first drafts no agent ever got an "allow" and hardly a link was paid, so the new checks proved little; the worker that asks Razorpay was missing. Four kinds of impossible times or senders, and one missing worker, are listed on the page of the evidence. The breaks on purpose showed that open links were looked at only on paid purchases; that check was added.

**Setup lines checked** (`AGENTS.md`): no setting, worker, dependency, image or migration is new. The new file runs in the backend parts of CI by itself, with its time in the list.

**Not run:** Razorpay, a model, e-mail or SMS, EFF-05, Stage 2.6, a protected benchmark, the whole suite on this computer.

## 31 December 2026: T-175, a refusal and a message that is still being read

**Start:** owner, 31 December 2026 (`DEC-289`). Base `70a050e`, branch `claude/t-175-refusals`, own worktree and databases; the branch of T-116 (`083ce99`) was joined with a normal merge. Requirements F-13, F-15, AR-14, AR-17.

**What the code did before.** `_SMALL_TALK` held the word "no", so what was left of "No thanks" counted as understood. In `assist` the job of the model was no reason to wait anywhere, and a job that ended without an answer left no trace on the message.

**A. The rules** (`baseline.py`, version `rules-v2`). A "no" that nothing explains is a possible stop. It explains itself beside "not paid" or "not debited" ("No, I haven't paid yet"), as a polite word that stands alone ("No problem, …", "koi baat nahi, …"), in "order no. 4821" and in "no idea". "Can I stop messages later?" is a question about later; "Can I unsubscribe?" stays a request. Hindi and Hinglish refusals waited for a person before and still do.

**B. The wait in `assist`** (`awaited_readings.py`). One question more in the limits that every contact asks already, and once more right before the word to the shop. The open job is the record. So it ends with the answer, or with the new reason `model_gave_no_answer`, in one transaction. No migration, setting or worker is new.

**Checks** (TEST):
- `test_what_a_no_means`, 43 messages: on the code of `70a050e` 19 fail, now all pass.
- `test_contact_waits_for_the_model_integration.py`: a message before recovery, after the link, between the last question to Razorpay and the message or reminder, and before the word to the shop, each for a refusal without AI and for a model that still reads; slow, without quota, without access, unusable, nobody working for hours; other people and shops; modes without an effect. With the wait taken out 16 of 27 failed.
- The 532 messages saved in `benchmarks/`, `missed_stops known` and `missed_stops pairs`: the same result with the old and the new rules. The protected or independent messages do not exist, and no label was changed.
- Direct neighbours (messages, AI modes, assist, shadow, explanation, privacy, promises, possible stops): passed. The whole suite: GitHub Actions only, on the page of the pull request.

**Assertions that changed, and why.** Three texts of the `assist` tests used "please no" as something that only a model could understand; the rules see it now, so they use "Fine, thank you". `test_without_a_usable_answer_the_rules_apply_alone` described the defect itself; it now expects a person. After a second change of the mode while a model thinks, the message goes to a person too. The tests about a missing gate and about switching off are unchanged: nothing is held then. The saved traces in `evidence/package-2/` are of the older product and stay as they are.

**Mistakes of this session.** The first form of B read the table of the modes in every check. `test_when_the_mode_cannot_be_read_the_rules_answer_alone` failed: with that table locked, recovery would have stopped for everybody. Now it is read only if a job of this customer is open. The first form also stored "not understood" for a missing answer, which would have told people that a model had asked for care. Several local failures had other causes: a number of Redis that does not exist, a database that was left behind by a run cut off, and two copies of one test at the same time; each passed alone.

**The independent review** (one other session, no part in the writing) reproduced its findings against PostgreSQL. Corrected, each with a test that fails without it:
- **Serious, made by this change:** the quote of a refusal came from a copy in which used words are blanks. "No already paid thanks" was refused as a whole, not stored, and contact went on.
- "Can I unsubscribe?" had become a question. It ends contact again.
- Whether a model still reads was asked after what its answer leaves behind. An answer stored in between was seen by neither, and the message left. The order is turned round.
- "Order no thanks" was read as a number. The text of the new reason claimed that the rules had found nothing.
- Two older defects: T-179. Left open, because only `assist` reaches it: T-178.

**Setup lines checked** (`AGENTS.md`): no setting, worker, dependency, image or migration is new. The new test file runs in the backend parts of CI by itself, with its time in the list.

**Not run:** a model, Razorpay, e-mail or SMS, EFF-05, Stage 2.6, a protected benchmark, the whole suite on this computer.

## 31 December 2026: the evaluation of models made ready, and where the Test Mode run happens

**Start:** the same assignment (`DEC-290`, `DEC-291`). Branch `claude/ai-evaluation-readiness`, on top of `claude/t-175-refusals`. Requirements F-15, F-36, AR-14, AR-17.

**What was really missing.** Of the offline tools one: nothing could read the 300 protected messages that the quality gate needs. `app/evaluation/messages/handover.py` checks what people hand over and seals it; `compare` reads the sealed set. The plan's approval and `PROTECTED_SET_OPEN` stay closed, and each one alone refuses. Nothing printed repeats words, IDs or names. No threshold changed.

**Checks** (TEST): `test_message_handover.py` and `test_message_comparison.py`, 60 passed. Seven faults put in on purpose were all noticed, one only after a test was made stricter. The review found that a contradiction about the writers and a verdict changed afterwards passed; both are refused now.

**What the pages of the providers say was not verified.** The sites of Groq and Google cannot be reached from here; search results disagree about the price of `openai/gpt-oss-120b` ($0.15 / $0.60 or $0.33 / $0.71 for a million) and about the free number of requests in a day. The owner reads both before a plan is approved.

**Where the run happens.** Computer and tunnel against a small private server: `TEST-MODE-RUN.md`, before section 1. Corrected in its instruction: the rehearsal takes longer than the usual limit of a command, the ports of the databases, a missing `.env` beside an old volume, the user's name for `createdb`, the line about contact hours. The two answers about Razorpay (one-time password, refused tunnels) come from its documentation and were not tried.

**Setup lines checked** (`AGENTS.md`): no setting, worker, dependency, image or migration is new.

**Not run:** a model, a protected or independent message, Razorpay, a tunnel, a deployment.

## 31 December 2026: the order of locks in the ledger worker

**Start:** owner, 31 December 2026 (`DEC-292`). Base `3f2650e`, branch `claude/t-177-lock-order`. Requirements F-27, F-34; T-177.

**The change.** `settle_recovery_refunds` reads which action its ledger row names, locks that action, then the case, and reads everything again under the locks. Before, it locked the case and met the action only inside `persist_recovery_outcome_proof`. Every other place that writes to the ledger takes the action first already. No amount, rule, setting or migration changed.

**Checks** (TEST, PostgreSQL, simulated Razorpay):
- `test_a_join_beside_the_ledger_worker_integration.py`: each session stops at its first lock, and the test asks PostgreSQL whether the other one waits. Old code: 4 of 4 meetings end with `DeadlockDetectedError`, and the fifth test (the row names another action) fails too. New code: 5 passed, several times.
- Neighbours, 564 passed: safe core, double payments, joins, refunds and their finality, original order, storage, receipts, purchases, link end, runtime configuration. The whole suite: GitHub Actions only.

**Found beside it, not corrected:** T-180. **Looked at without a change** (only reading, no provider asked): which evidence of Razorpay could settle T-135, T-137, T-173 and T-174. Result: T-181 and the last cell of its row.

**Setup lines checked** (`AGENTS.md`): no setting, worker, dependency, image or migration is new. The new test file runs in the backend parts of CI by itself, with its time in the list.

**Not run:** a model, Razorpay, e-mail or SMS, EFF-05, Stage 2.6, the wider search of random stories.

## 31 December 2026: no message that a model should read is lost

**Start:** owner, 31 December 2026 (`DEC-293`). Base `3f2650e`, branch `claude/t-178-abandoned-readings`; the branch of T-177 was joined with a normal merge for the documents. Requirements F-13, F-15, AR-14, AR-17; T-178.

**What was wrong.** Whether contact waits was worked out from the mode of the shop at each question. So a change of the mode ended the wait of messages that nobody had read. And only the worker of the readings could end a wait: if it stood still, the message stood in no list and a person was refused.

**The change.** `customer_message_ai_jobs.holds_contact` (migration `c3f8a2d61e07`, one column, one index). `hand_over_abandoned_readings` runs in each round of `recovery-message`; `close_waiting_jobs` gives held messages to a person instead of closing them; `resolve_customer_message` ends the job first. The order of locks is the old one: purchase and cases, job, message.

**Before** (the code of `3f2650e`, a prepared "stop" that only a model sees): switched off by the shop, by the setting, or moved to `shadow`: one letter left each time. Dead worker: nothing left, but the list was empty and a person got "This message is not waiting for a person".

**Checks** (TEST, PostgreSQL, clock handed over, prepared answers):
- `test_abandoned_readings_integration.py`, 23 passed: worker dead before, during and after the request; three deaths in a row; a silent provider; five hand-overs at once; a person before a late answer; a late answer after the hand-over; five ways to switch off, and one while the model reads; an installation that only compares; other customers and shops; one message that fails beside another.
- The migration with existing data, up, down and up: what waited still waits; going back gives it to a person first. `alembic check` finds nothing.
- Neighbours: messages, assist, waits for the model, decisions, policy, promises, approvals, supervision, start of the processes and configuration, about 860 tests, passed. The whole suite: GitHub Actions only.

**Assertions that changed, and why.** Four tests expected that a missing gate or switching off lets the rules act alone. That was the choice of `DEC-289`; the owner decided otherwise. They now expect a person, which is stricter: `test_with_every_setting_and_a_stored_mode_nobody_is_asked`, `test_one_missing_gate_and_nobody_is_asked`, `test_the_mode_is_asked_again_right_before_the_effect`, `test_switched_off_a_person_reads_what_the_model_did_not` (its name was `test_switched_off_by_a_person_the_rules_apply_alone`), and one example of `test_message_assist_demonstration_integration.py`. That nobody is asked is checked as before.

**The independent review** (one other session, no part in the writing) read both changes and tried its doubts against PostgreSQL. **T-177: nothing found.** **T-178, two real faults of the first form, both reproduced, both corrected with tests:**
- A message that came in while the installation only compared was not marked. After the setting was raised, its job could end at a used-up limit without a person, and one letter left. The older code had held it. Now it is marked at the first look, and before `recovery-message` sends anything.
- A message that came in while a person chose `assist` was seen by neither side and never held. Now one waits for the other: an advisory lock for each shop, taken after the lock of the purchase and before the jobs.
- Small: the history named a person as "agent". Older and left open: a hand-over that fails each time blocks the readings behind it; it is safe, see T-178.
- It checked and found right: the order of locks, 12 rounds of changes, workers and decisions at once without a deadlock (no message came in meanwhile), late answers, limits, gates, the migration, and that every changed expectation is stricter.

**Failed on GitHub first** (`c55cb9e`, part 6): two unit tests of `recovery-message` use made-up settings without the new field. They were not run again after the review. The made-up settings have it now, and a new test checks the order of a round: hold, hand over, send; if holding fails in `assist`, nothing is sent.

**Only read, nothing changed or called:** what a real reading of messages still needs, what decides about recovery today, and which answers the pages of Stage 4 miss. Missing for the pages: a list of all receipts, pages and a total for customer messages, the order number of the shop in the list of cases, a period, and one label of the kind of evidence on totals.

**Setup lines checked** (`AGENTS.md`): the migration, up, down and up with data; the new number in the health of `recovery-message`; the time of the new test file. No setting, worker, dependency or image is new. AI stays off.

**Not run:** a model, Razorpay, e-mail or SMS, EFF-05, Stage 2.6, a protected benchmark.

## 31 December 2026: what the Test Mode run can show

**Start:** owner, 31 December 2026 (`DEC-294`). Base `5a9c21b`, the merge of 64 and 65, the same files as the tested `c55e0db`; GitHub Actions [52977939914](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52977939914) passed. Branch `claude/t-181-test-mode-evidence`. Requirements EFF-09, AR-15; T-181, for T-135, T-137, T-173 and T-174. Four pieces of work ran side by side with their own worktree and database; the other branches: T-180 and the lists for the pages.

**What was wrong.** The tool hid the only text by which a payment may name its link. The run never made two refunds of one payment overlap and never looked again after 5 minutes. `answers` did not compare the list of the refunds with the total. What ReclaimRail itself heard from Razorpay would have been deleted with the database.

**The change.** Only `studies/test_mode_run/` and `TEST-MODE-RUN.md`; nothing in `app/`. `redaction.py`: `#` and exactly 14 letters or digits become the label of the link, every other text stays "[there, not copied]". `look`: total, list, total, with Razorpay's own time, and a new moment `later`. `verify`: our own answers, redacted. `answers`: times are ranges; what they cannot decide is "cannot be said".

**Checks** (TEST; no request to Razorpay):
- `test_tools.py`: 146 passed. Without keys and without a database: 143 passed, 3 skipped, as on a new computer. The first version could not even be collected there; corrected.
- The rehearsal (SIMULATED), twice, the second time after the correction: all scenarios as told, 9 purchases match. It says `NOT SEEN` for the look after 5 minutes, because it waits only 52 seconds.
- `ruff` and `mypy app`: clean.

**The independent review** (one other session) found no private text and no writing request, and nine claims that the evidence did not carry: an overlap without a seen end, a false "part of a refund", an old answer judged by the time of the reply alone, the first instead of the last total, own answers of an earlier `verify` left out, and four smaller ones. All corrected with 16 more tests; 17 fail on the first form. Five expected texts changed with it, each to a more careful one.

**Only read** (AI, assignment D): models, prices and limits for the comparison of readers. Result: `MESSAGE-EVALUATION.md`, "Read again on 31 December 2026", and T-182.

**Setup lines checked** (`AGENTS.md`): no setting, worker, dependency, image or migration is new. The tests run in the job for the studies.

**Not run:** Razorpay, a model, e-mail or SMS, Windows, EFF-05, Stage 2.6.

## 31 December 2026: the three places of T-180

**Start:** owner, 31 December 2026 (`DEC-295`). Base `5a9c21b`, branch `claude/t-180-lock-order`; the branch of T-181 was joined with a normal merge for the documents. Requirements F-27, F-34; T-180.

**Asked first: is it real?** Two real services, each stopped at its first lock; the test asks PostgreSQL whether the other one waits. All three places can end in a deadlock.

| Place | Partner | Old code | Now |
| --- | --- | --- | --- |
| (a) round over waiting cases | join of two orders | 4 of 4 | 0 |
| (c) reminder | look at a report of the shop | 3 of 4 | 0 |
| (b) payment event, or the answer of a payment check | join, making a link, planning | 12 of 12 | not changed |

A join cannot meet the reminder: while it waits, the rules refuse the reminder. This was run, too.

**Why (b) is not changed.** With only the signed events taking the case first, the event and the payment check ended each other in 1 of 2 orders, where today it is 0 of 2. With both, the case stays locked while Razorpay is asked, up to 10 seconds, and a "stop" of the customer needs that lock. The reproduction is not committed, because it fails on purpose.

**Checks** (TEST, PostgreSQL, simulated Razorpay): 9 new tests; at the end one state, one plan, right amounts, a valid audit chain, nothing left open. Neighbours, all passed: 46 files with 1,187 tests, and 113 of three more files that use the changed code. `ruff`, `mypy app`: clean.

**The independent review** (one other session) found nothing wrong in (a) and (c), and agrees about (b). It found a fourth pair, (d), that is older. One new test waited without end on the old code; now it fails after 30 seconds.

**Setup lines checked** (`AGENTS.md`): no setting, worker, dependency, image or migration is new. The two new test files run in the backend parts of CI by themselves, with their times in the list.

**Not run:** a model, Razorpay, e-mail or SMS, EFF-05, Stage 2.6, the random stories (GitHub Actions only).

## 31 December 2026: the answers that the later pages were missing

**Start:** owner, 31 December 2026 (`DEC-296`). Base `5a9c21b`, branch `claude/frontend-api-readiness`; the branches of T-181 and T-180 were joined with normal merges. Requirements F-39, F-43, F-44; T-183. No page was built or changed (`DEC-133`).

**The change.** Six addresses get parameters and fields; the table stands in `docs/contracts.md`, section 32. New: `evidence_origin.py` (where the payments come from) and `shop_order_numbers.py` (all numbers of a purchase). No migration, no index, no change of an amount.

**Checks** (TEST, PostgreSQL):
- `test_lists_for_pages_integration.py`, 65 passed: two shops with the same number, totals over all pages, equal times, wildcards, edges of a period, mixed and unknown origin, calls without a token.
- On the joined branch: 88, 115 and 116 tests of lists, receipts, totals, reviewer access, safe core, messages and lock orders. `ruff`, `mypy app`: clean.
- Without a period: old and new summary and all five ledgers equal, row by row.
- Six older tests of the endpoints use a made-up session that cannot run the new queries. They got stand-ins and the new fields; no assertion was removed.

**The independent review** (one other session) found nothing of another shop and no changed amount, and four faults, all corrected with tests: see T-183. Times with 30,000 made-up purchases and 1,458 open doubles: 0.14 seconds before this work, about 9 in the first form, 0.7 now.

**Setup lines checked** (`AGENTS.md`): no setting, worker, dependency, image or migration is new. The new test file runs in the backend parts of CI by itself, with its time in the list.

**Not run:** the web app (its types accept more fields; no page asks for a period), a model, Razorpay, e-mail or SMS, EFF-05, Stage 2.6.

## 31 December 2026: the tool for the small comparison of models

**Start:** owner, 31 December 2026 (`DEC-297`). Base `650176e`, the merge of 66 to 68, the same files as the tested `a37747f`; GitHub Actions [52989489821](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52989489821) passed. Branch `claude/t-182-evaluation-tool`. Requirements AR-14, AR-17; T-182. T-180 (b) was worked on beside it, with its own worktree and database.

**The change.** `compare_limits.py` is new: reserve, count, one process, one folder. `compare_plan.py`, `compare_run.py`, `scoring.py`, `side_by_side.py`: plan, run and report. `draft-2.json` is the new draft; `draft-1.json` stays as a record. In the product's own code there are only options that a comparison sets.

**What was asked for, and where it is tested** (TEST, invented providers):

| Point | Result |
| --- | --- |
| the same input and scoring for rules, Groq and Gemini | right before; the rules read the stored text, because they ask nobody |
| privacy | right before; over 212 messages: 208 sent, 4 kept here |
| invalid answers, failures of the provider | both providers get the same treatment now, also for "too much", a wrong key, 408 and a timeout |
| missed stops, needless holds, claims about payments and debits | numbers with n and the names of the messages; certainty and doubt are new |
| time, tokens, cost | measured and reserved stand apart; time also over every message that was sent |
| limits | requests, tokens, money, minute and day; also after a crash and with two processes |
| stop and resume | Ctrl+C, a killed process, a used-up day; other code, instructions or plan are refused |

**Checks:** 146 tests of the comparison and the handover; about 400 of the neighbours, among them the reader in the product with AI switched on in tests. 48 cases of the product give the same requests, versions and results as at `650176e`. `ruff`, `mypy app`: clean. The rehearsal of the 40 messages ran to its end.

**The independent review** (one other session) could not start a run without approval and found nothing private in what is sent. It found nine faults, all corrected with tests: use above the reserve that nobody noticed, a wrong key counted against Gemini, an outside run that went on with other instructions, the room for the answer missing in the version, a sign that broke the log, an emptied count, a weaker ceiling for "free", a time that flattered slow models, and a shorter rest of the product.

**The first CI run failed, not because of the change:** the six parts of the backend tests were full (630 seconds each by the list, the guard allows no more), and in one run part 1 was cut off at 15 minutes. The file of the wider stories took 570 seconds there and 330 in the two runs before. Locally it is equally fast on `main` and on this branch, so the reason is a guess: other files run before it in the same database now. Now there are seven parts, and the times are the mean of four runs. No test, limit or guard was changed.

**Setup lines checked** (`AGENTS.md`): no setting, worker, dependency, image or migration is new. The new test file runs in the backend parts of CI by itself, with its time in the list.

**Not run:** a model, a key, protected messages, Razorpay, e-mail or SMS, EFF-05, Stage 2.6.

## 31 December 2026: news about a payment beside everything that works on its recovery

**Start:** owner, 31 December 2026 (`DEC-298`). Base `650176e`; the branch of [69](https://github.com/dhanushgowdars/ReclaimRail/pull/69) is joined with a normal merge, because both change the same documents and the parts of CI. Branch `claude/t-180b-payment-event-locks`. Requirements F-27, F-34; T-180 (b) and (d).

**What was wrong.** A signed event and the check of a payment locked the payment and then its case. A join, a plan and the making of a link do it the other way round. And the check and the Payment Lab held their locks while Razorpay was asked.

**The change**

| Transaction | Before | Now |
| --- | --- | --- |
| signed event | payment, purchase, case, actions, approvals | approvals, actions, cases, payment, purchase |
| check of a payment | payment, row of the check, **Razorpay**, purchase, case | question stored / Razorpay / the common order, row of the check last |
| Payment Lab | run, **Razorpay**, payment, case | question stored / Razorpay / the common order |
| name of the shop, report of an address | cases of the address, payment, purchase | the common order |
| join, plan, link, approval, taking back, STOP | the common order | unchanged |

If a case, an action or an approval appears while the payment is waited for, all locks are given back and taken again with it, at most three times. Before a link or an address is made, a payment whose question has no answer yet is left to the next round; before, the lock of the check had this effect. There is no migration.

**Results** (TEST, PostgreSQL, simulated Razorpay)

- (b) 12 of 12 meetings → 0. (d) reproduced, 2 of 2 → 0; in one of them the answer of the check was lost for that round.
- `test_a_payment_event_beside_a_recovery_integration.py`: 23 passed; 21 of them fail on the code before.
- `test_razorpay_is_asked_without_locks_integration.py`: 30 passed. Two workers, STOP, a link, a capture, a refund and an old answer during the question; a crash; a failed store; a Razorpay that never answers.
- Neighbours on the last version: 629 (events, truth, Lab, registration, missing payments, schedule, refunds, decisions) and 144 (joins, reminder, guard, messages with a possible stop), and 7 of the wider stories. About 1,760 on the version before the review. `ruff`, `mypy app`: clean.

**The independent review** (one other session) ran 15 to 18 services at once: no deadlock in 14 runs, and in 9 of 9 on the code before; 12 more with an original order, at most one credit. No finding had to stop the change. Corrected after it, with 7 cases of which 6 fail before: an expired question that wrote "not listed" over newer evidence; no hard end of a question; no check for old answers for reported orders and missing payments. Not corrected, written down as T-184: an answer that can never be stored.

**Changed behaviour.** After a crash or a failed store the payment is asked about again after up to a minute, not in the next round. Other payments of an order can be stored a moment before the one that was asked about. A plan can be made during a question; the answer then ends it.

**Setup lines checked** (`AGENTS.md`): no setting, worker, dependency, image or migration is new. Both test files have a time in the list and run in CI.

**Not run:** Razorpay, a model, e-mail or SMS, Stage 2.6, EFF-05. Two machines with different clocks: only read in the code.

## 1 January 2027: an answer of Razorpay that cannot be stored

**Start:** owner, 1 January 2027 (`DEC-299`, `DEC-300`). Base `7d96f44`, the merge of 69 and 70; GitHub Actions [53091921130](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/53091921130) passed. Branch `claude/t-184-unstorable-answer`. Requirement F-05; T-184. It depends on nothing that is not in `main`.

**Reproduced first, on the code of `main`** (PostgreSQL, simulated Razorpay). Two payments of one order are stored as failed. Razorpay says that both are captured, and the amount of the second one does not fit. 120 checks: 120 questions, count of tries 0, never used up, the first payment still "failed", the purchase "unpaid".

**Cause.** `_project_sibling_payments` stores the other payments of the order first and raised `ProviderEvidencePersistenceError` at the first one that did not fit. Nothing after it was stored, no row was changed, and the open question ran out after a minute. Any other error at this place, or while the shop's reference was stored, was caught by nobody and ended the round of the worker.

**The change**

| Where | Before | Now |
| --- | --- | --- |
| another payment of the order, or the order itself | ends the whole answer | is left out and counted; everything else is stored |
| the payment itself cannot be stored | nothing is written down | the try is counted in a transaction of its own |
| count and pause | none | the same as for a silence: 15 s, 30 s, 1 min, 2 min, then used up after 5; then after 1, 2, 4, 8, 12 hours |
| reason when used up | none | `answer_not_stored` (migration `b6e1d84f27a9`; going back turns it into `retry_budget_exhausted`) |
| "last complete answer" (`last_success_at`) | not moved | not moved, and the payment does not count as freshly verified either, so the guard says "wait" |
| wishes for a check | a wish ended the pause of such an answer | `check_purchase_payments_now` keeps the pause; a person, a customer's claim or the guard can still ask |
| reported orders (`store_order_payments`) | the first payment that does not fit hides the later ones | the later ones are stored, then the error is raised as before |
| page, health, log | nothing | `not_stored` with its own sentence on the purchase, "Answers not stored" beside the other counts, one warning in the log for each part |

If even the count cannot be stored, the question stays open and is asked again after a minute, as before.

**Results** (TEST)

- `test_an_answer_that_cannot_be_stored_integration.py`: 19 passed; 15 of them fail on the code before. The other four describe what was right already.
- The migration up, down and up again with stored rows, and `alembic check`: passed.
- All 96 test files that reach the changed code: 2,623 passed. `ruff`, `mypy app`, `tsc`, `eslint`: clean. Two of these tests failed once while four runs shared the machine: the guard's own time limit for reading, and a database connection kept from another test file. Both files passed when they were run again. The whole run is the one of GitHub Actions, on the page of the pull request.

**The page:** two texts changed (`purchase-safety.tsx`, `safety-controls-panel.tsx`). No screenshot was made; the look belongs to Stage 4 (`DEC-133`).

**For session B:** `PaymentRecord.checks` in `domain/purchase_investigation/facts.py` can now be `not_stored`. The code needs no change; its comment does not name the new word.

**Setup lines checked** (`AGENTS.md`): no setting, worker, dependency or image is new. Migration: checked as above. The new test file has a time in the list and runs in CI.

**Not run:** Razorpay, a model, e-mail or SMS, Stage 2.6, the Test Mode run. Its clone on the owner's computer stays at `7d96f44`.

## 1 January 2027: the next package of session A prepared (T-159)

Documents only, on `claude/awesome-brown-yuuv8k` from `2cb3aa6`. Nothing is built, approved or switched on. Session B's proposal ([71](https://github.com/dhanushgowdars/ReclaimRail/pull/71)) and session C's study ([73](https://github.com/dhanushgowdars/ReclaimRail/pull/73)) were read and compared with the code.

- **Blocks a to f of B:** confirmed in the code. b, c and e stay closed on purpose; a, d and f are in the package.
- **Two more, found with the real functions:** each documented reason was put through `_CAUSES` and the catalog: 52 would bring a hint, 48 agree with Razorpay's advice, 4 do not (T-185). `short_list` with a hint as fixed rule loses the plain step (T-186).
- **The second pilot imports six files that the package changes** (loaded modules of `second_live`). So the package is merged after the pilot.
- `main` after the merge of [72](https://github.com/dhanushgowdars/ReclaimRail/pull/72): one squashed commit, files identical to `a1caa0e`.

**Not run:** tests, because no code changed; Razorpay, a model, e-mail or SMS, Stage 2.6, the Test Mode run.

## 1 January 2027: steps that can be carried out (T-159, T-185, T-186)

**Start:** owner, 1 January 2027 (`DEC-302`, `DEC-303`). Base: `main` at `2a422f1`, GitHub Actions [53141510875](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/53141510875) passed; it came in with a normal merge. Branch `claude/awesome-brown-yuuv8k`, [76](https://github.com/dhanushgowdars/ReclaimRail/pull/76). Requirements AR-03, AR-02, AR-17; F-12 to F-18. It depends on nothing that is not in `main`.

**The change**

| Part | Before | Now (off by default) |
| --- | --- | --- |
| rule of the hint | a cause had a hint, whatever Razorpay advised | `domain/recovery/hints.py`: one documented cause and the same step in the advice for that reason; never after a risk check |
| list of options | today's step, no contact | the step with its hint, the same step without it, no contact |
| address | - | `hint` and `hint_diagnosis_id`, written once; the audit trail names both |
| page | - | one fixed sentence with `open`, while that diagnosis is the newest. Without one the answer has no new field |
| evidence for the strategist | cause, kind of statement | also `named_method` and `named_time`, closed words; a reason about them must cite them. Instruction `strategist-v2`, so it would need a gate of its own |
| mode of the strategist | no table could keep it | stored and taken back; `shadow` and `live` are refused without their gates |

**Results** (TEST, PostgreSQL, simulated Razorpay)

- The whole table of documented reasons: 47 get a hint (34 another way, 13 check the details), all as Razorpay advises. The four of T-185, a risk check, several causes and unknown reasons: none.
- `test_recovery_hints_integration.py`: the whole way with one credit, one receipt and one delivery; the same plan, address and message with and without a hint; a newer failure, a payment, a stop, a dispute, the end, a silent Razorpay and the switch; a reading that breaks costs no address; the database refuses a changed hint and one without a known cause.
- The migration up, down and up again with a stored address, the guard of the table restored word for word, the way back refused with a hint or a mode, `alembic check`: passed.
- Files that reach the change, in parts: original order, learning and its study, strategist, AI beside the payments, joined parts, whole way, diagnosis, messages with a model, migrations, start of the processes, second pilot. All passed on the last version of their code. `ruff`, `mypy app`, `tsc`, `eslint`: clean. The wider random stories and the whole run are the ones of GitHub Actions.
- Browser: 10 tests of the pay page passed, one of them new. No screenshot was made; the look belongs to Stage 4 (`DEC-133`).

**Found on the way, corrected before the commit:** a broken reading of messages would have cost the stored choice of the rules; it now has a savepoint of its own. The first version of the way back restored the guard with one more semicolon; the test compares it word for word.

**The second pilot:** `second_live --show` still gives both frozen hashes (`ab74a4fb…`, `44d8aa50…`), and its tests pass. It was not run. The package changes files that it imports, so it is merged after the pilot.

**Tests that say something else now, on purpose:** `test_strategist_readiness.py` (a reason about the customer's words is checked), `test_ai_modes.py` and `test_payment_ai_integration.py` (the mode can be stored), `test_recovery_strategy_service.py` (its evidence has the new name).

**Setup lines checked** (`AGENTS.md`): the setting stands in `apps/api/.env.example` and `docs/operations/local-control-plane.md` with the same default; the web and root examples need nothing. Migration: as above. No worker, dependency or image is new. The new test files have a time in the list and run in CI.

**Not run:** Razorpay, a model, e-mail or SMS, the second pilot, Stage 2.6, EFF-05, the Test Mode run. Its clone on the owner's computer was not touched. The frozen branch is still `8dc10c3`.

## 1 January 2027: the second investigator pilot, its result and why (session B)

**Start:** owner, 1 January 2027 (`DEC-310`), then "Close the execution lock immediately, preserve all raw evidence and record DEC-311", with a diagnosis. EFF-02; T-06. Branch `claude/second-pilot-run` from `2a422f1`, later `main` at `245dcad` merged in.

- **Run** (REAL MODEL, by the owner, own computer and own Groq account): `second_live benchmarks/investigation-pilots/pilot-2`. 13 requests, 56,032 tokens, `finished`. Answers committed by the owner as `e49003a`. The author of that commit has another e-mail address than `AGENTS.md` asks for; history was not rewritten.
- **Lock** closed in `f5ae14a`. `report.json` written by `--report`, without a model. **Not passed:** four of six criteria missed (`DEC-311`).
- **Diagnosis:** all 12 answers and the returned thinking read one by one; `studies/ai_headroom/pilot_2_afterwards.py` counts the rest from the raw answers. [`PILOT-2-DIAGNOSIS.md`](../../apps/api/studies/ai_headroom/PILOT-2-DIAGNOSIS.md)
- **New tests:** `test_second_investigation_pilot_result.py` (raw files unchanged by hash, report rebuilt, limits, criteria, closed lock, no key) and `studies/ai_headroom/test_pilot_2_afterwards.py`. `test_second_investigation_pilot.py` asks for a closed lock again.
- **Results here:** the focused tests of both pilots and `studies/ai_headroom`: 112 passed; with the tests that read documents 159. `ruff`, `mypy app`: clean. The whole run is the one of GitHub Actions on [74](https://github.com/dhanushgowdars/ReclaimRail/pull/74).

**Not done:** no product code, criterion, case, label or safeguard changed; no further model asked; nothing of the plan in the diagnosis built; no page (`DEC-133`).

**Setup lines checked** (`AGENTS.md`): no setting, worker, migration, dependency or image. The new tests run in the jobs "Backend tests" and "Saved studies and replays".

## 1 January 2027: T-159 joined with the finished second pilot (session A)

`main` at `0e51bfd` (73, 74, 75) came into `claude/awesome-brown-yuuv8k` with a normal merge. Conflicts only in three documents, where both sides had added text at the same place; both were kept. The pilot has run (`DEC-311`), so [76](https://github.com/dhanushgowdars/ReclaimRail/pull/76) no longer waits for it. Before the merge all jobs passed on `b06903e`: [53144398387](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/53144398387).

- **The saved pilot with the changed files:** raw answers unchanged by hash, and its report is rebuilt exactly. No case, label, criterion or raw file was touched, and no model was asked.
- The whole run on the joined branch: GitHub Actions, on the page of the pull request.

## 1 January 2027: paid, and the money went back (T-190, session A)

**Start:** owner, 1 January 2027 (`DEC-304`). Base: `main` at `aa51f15`, later `029de1f` with 77 and 78 joined in. Branch `claude/awesome-brown-yuuv8k`, [81](https://github.com/dhanushgowdars/ReclaimRail/pull/81). Requirements F-13, AR-14. Agreed with session B, who found it. It depends on nothing that is open.

| Payment | Before | Now |
| --- | --- | --- |
| returned in full | confirmed, nobody is asked | confirmed, "all of it was returned", a person |
| returned in part | the same | confirmed, a person |
| of our recovery link, returned | the same, or "may have paid" | as above |
| refund started or unclear | the same | confirmed, how much is "not known", a person |
| refund failed, or none | confirmed, nobody | unchanged |

- **Reproduced:** the new tests on a copy of the code of `aa51f15`: the three refund cases give no reason for a person.
- **Changed:** `claims.py`, `explanation.py`, `load_payment_facts`. A claim about money was compared with the success only. No migration, setting, payment truth, amount or stored answer changed.
- **Results** (TEST, PostgreSQL, simulated Razorpay): 198 new tests; the files about messages, promises, refunds, receipts, decisions, guard, model readers and saved comparisons passed in parts. `ruff`, `mypy app`: clean.
- **Review** by somebody who did not write it: an AI helper, with the real services. Six findings, all corrected and tested: a refunded payment **on our recovery link** was missed, because it belongs to an order of its own; the shop was told to announce a refund that was open, unclear or had failed later; in `assist` a refund of our records was called the finding of a model; an old row "refunded" without an amount asked nobody; an amount that names the kept payment was not used.
- **Setup lines checked** (`AGENTS.md`): no setting, worker, migration, dependency or image. The new test file has a time in the list and runs in CI.

**Not run:** Razorpay, a model, e-mail or SMS, the Test Mode run. Its clone was not touched. `PurchaseFacts.supports`, the frozen pilot and its label are unchanged. No page (`DEC-133`).

**A test that depended on the order of arrival, corrected on the same branch.** `test_6` of `test_shop_acceptance_integration.py` failed in one of two runs of `8b606ac` ([53167696916](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/53167696916)) and passed in the other. Cause: it took the three messages by the time of arrival, but the shop sends one again when its purchase is not known yet. The product was right: exactly the stop had stopped. The old check fails when the stop comes last; the new one goes by the words and passes in both orders.

**The exception for a named ID or amount, checked on the owner's word and taken out.** With one payment returned and one kept, a message that named the kept one asked nobody. Tried with real sentences, in two steps:

- **The amount.** "Rs 2000 was debited" passed when 2,000 was also the size of a part refund or what was left after one, and when the refunded amount was missing. "I paid Rs 2000 and also Rs 3499" passed too. Two payments of the same amount went to a person already. A refunded payment whose evidence was not ready was not looked at at all.
- **The ID.** The amount was taken out first (`8da0e97`). A second AI helper that did not write it then found three more ways past: one ID excused every sentence ("I paid pay_KEPT. Rs 2000 was debited again"), a second ID with a typing error was ignored, and a refunded payment on our link was not seen when the original order had been paid first. The last one was reproduced with the database.
- **Now** there is no exception. 17 wordings against 9 kinds of refund, and every kind of statement with every amount and ID, all reach a person. Where no money went back, nothing changed.
- A message with more than 20 statements was cut and still counted as read in full. Now it counts as not understood.
- **Cost:** a customer who names exactly the kept payment also waits for a person, if another payment of the purchase was returned.
- **Seen and left open (T-197):** the written rules do not recognise "I did the payment of Rs 2000" as a word about money.

## 1 January 2027: advice after another failure (package 1, session A)

**Start:** owner, 1 January 2027 (`DEC-304`). Base `029de1f`, with `main` at `361d4a1` brought in. Branch `claude/advice-after-another-failure`, [84](https://github.com/dhanushgowdars/ReclaimRail/pull/84). Requirements AR-02, AR-03; T-193. What must be true: `apps/api/studies/incremental_value/PACKAGES-1-AND-3.md`.

- **Built:** `services/page_sentences.py`; table `resume_session_hints` with migration `a7d3e95b14c6`; setting `RECLAIMRAIL_ORIGINAL_ORDER_NEWEST_HINT_ENABLED`, off. `hint_for` and the waiting rule are unchanged.
- **Is the diagnosis there in time?** Yes: the opening stores it itself. Without that a customer waits up to 60 seconds for the worker. Cost after the corrections of the review: 0.12 to 0.16 seconds more for one opening (118 to 162 ms, middle 142), 12 measurements in this container with a local database and a purchase of two or three payments. The first version took 104 to 148 ms. Not measured under load. After 2 seconds the page comes without a sentence.
- **Two failures in another order:** if an older try fails after the newest one, or we cannot tell, the page gives no sentence. That row is **not met**, as agreed.
- **Results** (TEST, PostgreSQL, simulated Razorpay): 38 new tests in the new file and one for the setting; the migration test was extended. `ruff`, `mypy app`, `alembic check`: clean. Migration up, down and up again, also with rows.
- **Review** by an AI helper that did not write it: two serious findings, both reproduced and corrected. (1) The time of a failure that we only read from Razorpay is the time the payment was made, so the sentence of an older failure could be shown; now only events count, and what we cannot tell gives no sentence. (2) The sentence took its locks in another order than a join of two orders, which could end in a deadlock that stops the join; now the order is the same, and the test fails with the old one. Also corrected: a stop, a dispute or a new order between the opening and the sentence. Left: a diagnosis stored by the page is never explained by the recorded stand-in model.
- **Setup lines checked** (`AGENTS.md`): the setting stands in `.env.example` and the local guide with the same default; no worker, dependency or image; the new test file has a time in the list and runs in CI.

- **Joined with `main` at `361d4a1`** (2 January 2027, no conflict): 540 tests of the changed and neighbouring files passed here in six parts. `ruff` and `mypy app`: clean.
- **A test with too little time, corrected here.** `test_a_choice_that_nobody_was_asked_about_has_the_time_of_the_look_to_be_stored` failed once in GitHub Actions ([53169363270](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/53169363270), on pull request 81, which does not touch that code). Cause: it needs the first part of a look to take less than 1.7 seconds of real time. The product was right to keep its limit. The test now gives the look 30 seconds. With an artificial delay of 2.2 seconds the old test fails and the new one passes.

**Not run:** Razorpay, a model, e-mail or SMS, the Test Mode run. Its clone was not touched. No browser test: the page shows the same field `hint` as before (`DEC-133`).

## 1 January 2027: what an outage holds back (package 3, session A)

**Start:** owner, 1 January 2027 (`DEC-304`). Base `ae356cd`, the head of [84](https://github.com/dhanushgowdars/ReclaimRail/pull/84) on `main` at `361d4a1`. Branch `claude/what-outages-hold-back`, [85](https://github.com/dhanushgowdars/ReclaimRail/pull/85). Requirement AR-09; T-194. What must be true: `apps/api/studies/incremental_value/PACKAGES-1-AND-3.md`.

- **Built:** `domain/recovery/outage_holds.py`, `services/outage_holds.py`, `services/outage_hold_report.py`; table `outage_holds` with migration `c5b8f20d61ae`; `GET /recovery/dashboard/outages/holds`; setting `RECLAIMRAIL_OUTAGE_HOLD_COUNT_ENABLED`, off. The outage rule is unchanged.
- **Results** (TEST, PostgreSQL, simulated Razorpay): 52 new tests, and one for the migration with rows. Four ways through the product (address, approval, first message, reminder) give the same plans, steps, approvals, times and history with the counter on and off. Existing files that reach the changed code: 289 tests passed with the counter **on** and 311 with it off. `ruff`, `mypy app`, `alembic check`: clean.
- **Joined with package 1 and `main` at `361d4a1`** (2 January 2027): 461 tests of the changed and neighbouring files passed here in eight parts.
- **Cost:** opening the page in an outage takes about 11 ms longer (middle 48 and 59 ms, 12 openings each, local database, no load).
- **Review** by an AI helper that did not write it: no way found in which the counter changes a decision. **The numbers were wrong in ten places,** all corrected; 12 of the new tests fail on the code before. `only_outage` was given at night, after a stop on another purchase, and not given although a person had already said yes. Made-up payments stood in a part of real ones. A notice about one bank counted every bank. "Without an outage" held other known outages. Failed tries on our own page counted as the customer's own. The share mixed two periods. The count of plans had no limit of time. An outage that ended before the note was written was lost. Joined purchases kept waiting for their turn.
- **Limits:** no real customer was counted. Every number is a count under a rule, never money lost or saved.
- **Setup lines checked** (`AGENTS.md`): the setting stands in `.env.example` and the local guide with the same default; no worker, dependency or image; the new test file has a time in the list and runs in CI.

**Not run:** Razorpay, a model, e-mail or SMS, the Test Mode run. Its clone was not touched. No page was built (`DEC-133`).

## 2 January 2027: the verdict about the 24 hours recorded (session A with session C)

**Start:** owner, 2 January 2027. `DEC-309`; AR-07, EFF-06, AR-01. Source: [82](https://github.com/dhanushgowdars/ReclaimRail/pull/82) at `99d2c3c` (session C), read by session A. Session C confirmed the text and its limits.

- **Recorded:** the no-go beside AR-07 and EFF-06, which both stay `NOT IMPLEMENTED`; the letter, which was **not sent**; the nine conditions of any later opening by reference.
- **Changed in the product:** nothing. The wait, its rule and its settings are as before.
- **Not run:** Razorpay, a model, a simulation. The document is in `main` only after the owner has merged [82](https://github.com/dhanushgowdars/ReclaimRail/pull/82).

## 2 January 2027: P3 and P4 of the message reader in the shadow (session A with session B)

**Start:** owner, 2 January 2027 (`DEC-314`). AR-14, AR-17, EFF-07; T-84. Base: package 3 (`2f421c2`) and [83](https://github.com/dhanushgowdars/ReclaimRail/pull/83) at `c3c2e83`. Design by session B, `SHADOW-TABLES.md`. Commits `2424158`, `071b4e0`, `aa4a738`.

- **Built:** migration `d9e2a47b60c3` with three tables; `message_link_store.py`; `message_question.py`, `message_decision_service.py`, `blind_messages.py`; three routes; two switches, off.
- **New tests:** `test_message_link_store_integration.py` 14, `test_message_decision_integration.py` 16, one for the migration. `alembic check`, ruff and mypy clean.
- **Found on the way and corrected:** a reading in `assist` was hidden from the list of noticed stops, and the answer about it would have counted as independent. A day and the reason of a waiting promise could tell what a model read. The count of missed stops would have been too small without saying so.
- **Both switches on, older tests:** failures only where a test expects what is now hidden, or lists the tables that may change.
- **Not run:** a model, Razorpay, the whole suite, GitHub Actions on this branch. No real person has decided about a message.

**Review by session B of `aa4a738`, the same day.** Five findings, each reproduced there with a stand-in; no model was asked.

- **Corrected, with tests:** the first decision now looks again whether a reading with an effect is shown (also in the guard of the migration, which is in no other branch yet); a failed try no longer opens what another reader read; the history of a case leaves the event out without showing the gap; every receipt issued after such a message waits, whether or not a model read it; the decision report counts these cases apart. Found while correcting: the address for agents gave out the whole receipt.
- **Not corrected:** the place in the list can tell that a model saw a stop (T-199). The entry of this morning claimed otherwise.
- **New test:** the same case twice, with and without a model; seven whole pages are equal without IDs, hashes and times.
- **Found by session B in the new test:** it failed at random (19 of 42 runs, three at once). No leak: two facts of one payment with the same time stood on the case page in the order of their random IDs. The page now orders them by name, source and value. After it: 42 of 42, three at once.
- **Owner's decision about T-199** (`DEC-315`): the order stays. The list says `effect_of_the_order: none`; two new tests show that standing first writes no stop, before and after a person says that it is none.
- **P3 and P4 on the new base** (`e1c57f0`): package 3 and `main` at `1830769` brought in; only `PROGRESS.md` needed a hand. Whole backend suite in four parts, both switches off: 1,323 + 3,041 + 1,294 + 1,385 passed, 1 failed. `test_deciding_code_never_names_a_hidden_fact` refused a variable called `hidden` in `recovery_case_detail_service.py`. The variable was renamed, the guard was not touched; that test and those of the case page pass. No model, no Razorpay.
- **[86](https://github.com/dhanushgowdars/ReclaimRail/pull/86) opened as a draft**, on `main` at `873c38a`, merged without a conflict. 64 focused tests, `alembic check`, `ruff` and `mypy app` pass on it.
- **[86](https://github.com/dhanushgowdars/ReclaimRail/pull/86) is merged,** `main` at `c81ea4a`. Session B was told that P5 can follow.
- **A stop that only a model in `shadow` saw, followed to the sending** (T-200). A throwaway test outside the repository, on `873c38a` and on `2a7b188`: 12 and 14 stories, the same results on both. In `shadow` the first message and the reminder left, with the questions to people off and on; in `assist` none left. So P4 made nothing worse. Also seen in `assist`: a message that arrives during the last look at Razorpay holds (0 sent); the same words under a new ID wait by themselves after "harmless" about the first; the reviewer sees the reading at once, and their answer counts as not independent; "go on" releases nothing, "harmless" does. One probe failed first because it was set up wrongly. TEST, simulated Razorpay, prepared answers.
- **How many known messages a pause could hold:** `heard_by_rules` over both known sets and the 60 pairs. Of 203 messages without a stop contact goes on for 4, of 44 clear stops for none, of the 120 of the pairs for none. A first count of mine was wrong, because it left out the claims; it was not used.
- The proposal: `STOP-PROTECTION-PROPOSAL.md`. No code, setting, gate or rule changed.

## 2 January 2027: the proposed plan to the finished product (session C)

**Start:** owner, 2 January 2027 (`DEC-317`). Base: `main` at `c81ea4a`, with the branches `claude/awesome-brown-yuuv8k` (`bbef3be`, documents) and `research/roadmap-reconciliation` (`2a44860`) brought in by normal merges. Pull request 87 was read and not brought in, because it holds code. All requirement IDs; no ID was removed.

- **Agreed by message** with sessions A and B: who edits what, free numbers, open work. Both said that nothing finished is unpushed.
- **Written:** "Phases 0 to 8" in the roadmap, the folder `execution/`, AR-22 to AR-33, T-201 to T-213, two corrected sentences in the matrix, a note in `docs/architecture.md`, rules in `AGENTS.md`.
- **Looked up again in the code of `c81ea4a`:** all thirteen, T-201 to T-213. Each still holds. For T-201: the "recovered" branch checks a second payment, refunds, an ended purchase and a changed amount, but never a dispute.
- **Checked:** `check_plan.py` passed: 69 packages, 352 requirement IDs (345 with a package, 7 deferred by the owner), 68 open entries of the register, each file with one owner. Eight errors put into a copy (lost requirement, other owner, dropped package, other needs, two owners, dead link, unknown defect, new requirement) were all found. It checks that things are mapped and agree, not that a plan is good.
- **Not run:** the product, its tests here, a model, Razorpay, a simulation, a message. No rule, setting or switch changed.

## P5, the report of the shadow, is merged (session A, for session B)

Owner's merge of [87](https://github.com/dhanushgowdars/ReclaimRail/pull/87), 2 January 2027: `main` at `8a3038a`, head `0bd0dc3`, base `c81ea4a`. AR-14, AR-17, EFF-07; T-84, T-199. Kind of evidence: TEST.

- **Built by session B:** `shadow_reports` in `services/shadow_report_service.py`. One shop, one period, from stored rows. It only reads. No migration, setting, worker, dependency or API. `test_claim_links.py` keeps the product from using it.
- **Faults found before the merge, and corrected there:** influenced answers counted as independent (four cases of session C, one of session A; `DEC-318`); contact counted as possible while a model in `assist` read or had given no answer (session B). `_influenced` in the code of `0bd0dc3` was read by session A; its tests were not run again here.
- **Limits that stay:** `SHADOW-TABLES.md`, section 7. A reading of another message of the same purchase can be on the page, and where other questions stand can depend on a model. So fewer answers are independent, and 30 stops take longer.
- **Session B reports** for `0bd0dc3`: 78 tests of the report and the decisions, 665 that read the source code, 157 of the rules, links and guards; lint and types clean. GitHub Actions on `0bd0dc3`: 28 checks passed.
- **GitHub Actions on `main` at `8a3038a`:** run [53281695698](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/53281695698). The job "Containers" failed: Docker Hub answered 502 while the PostgreSQL image was loaded, before anything of ours ran. The other jobs were still running when this was written. So `main` is not confirmed as green yet; its content is that of `0bd0dc3`.
- **Not run:** a model, a provider, Razorpay, a message, the product. No gate has passed and EFF-07 stays open.

## 2 January 2027: the plan in its final form (session C)

**Start:** owner, 2 January 2027: direction approved, last corrections, no new audit (`DEC-319`). Base: `main` at `8a3038a`, with [87](https://github.com/dhanushgowdars/ReclaimRail/pull/87) and the lines of session A (`4b10c8e`) brought in by normal merges. The numbers of the entry above are those of the first version.

- **Found in the plan and corrected:** the release did not wait for 26 packages, so they could have been left out unseen; now it waits for every one except three with a reason (W4.10, W8.3, W8.5). "Ready" did not mean that work can start. Infrastructure had three different starts; now it opens after W1.5, the frontend after W1.5 and W1.9. W6.4 had a need that it does not have. The pause for a stop is its own package (W2.12), so a no to OD-8 stops neither the tests nor the shadow. The tables of phase 2 are two batches. Most of the last two points come from session A.
- **87 checked against `DEC-318`** with a throwaway test through the real services, a stand-in for the model and a local database: on `3df47f9` three of eight cases failed (an influenced answer counted as independent); on `0bd0dc3`, with three more cases, all eleven are as the rule says. TEST; the throwaway test is not in the repository, the tests of session B are.
- **Checked:** `check_plan.py` passed: 70 packages, 352 requirement IDs (345 with a package, 7 deferred by the owner). New in it: states of the tracker, the release, files that change hands, needs in the prompts, one opening of wave 2. Seven more errors put into a copy were all found.
- **Not run:** the suite of the product here, a model, Razorpay, a simulation, a message. No rule, setting or switch changed.
