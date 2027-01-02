# ReclaimRail repository operating contract

This file governs every future change to this repository. Read it before planning,
editing, testing, committing or making a completion claim.

## Authority and identity

- Product owner: Dhanush R S.
- Required Git author and committer: `Dhanush R S <dhanushrs981@gmail.com>`.
- Never add Codex, ChatGPT, OpenAI or another AI as author, committer or co-author.
- Never rewrite history, delete branches, discard local work or remove promised scope
  without an explicit owner decision.
- The deterministic payment-truth resolver, deterministic policy engine, state-bound
  approval and provider reconciliation are authoritative. An AI model, from any provider,
  may investigate and propose; it may not establish financial truth, authorize or execute
  a money action.

## Evidence classifications

Use exactly these labels in status documents:

- `VERIFIED`: the current code path exists and its applicable automated/runtime gate
  has passed with recorded evidence.
- `PARTIAL`: useful implementation exists, but one or more mandatory acceptance gates
  are absent, stale or unverified.
- `BROKEN`: a current required gate reproducibly fails or the implementation contradicts
  its contract.
- `OBSOLETE`: retained material has been superseded or no longer describes the current
  product/runtime.
- `NOT IMPLEMENTED`: no acceptable runtime path exists for the requirement.
- `NEEDS INSPECTION`: current repository/runtime evidence is insufficient to classify the
  requirement safely. This is a temporary audit state, not a completion claim.

Never convert `PARTIAL`, `BROKEN` or `NOT IMPLEMENTED` to `VERIFIED` from file presence,
a mocked happy path, a screenshot, an old CI run or an earlier chat statement.

## Document authority and navigation

Each document has one job. Do not record the same fact in two of them.

| Document | The only place for |
| --- | --- |
| `docs/INVARIANTS.md` | the 31 financial, AI and customer-contact safety rules |
| `docs/product/MASTER-ROADMAP.md` | vision, architecture summary, the 17 features, Stages 0-6 and their acceptance criteria |
| `docs/product/PROGRESS.md` | current stage and task status, blockers, latest test results and commits |
| `docs/product/ACCEPTANCE-MATRIX.md` | status and evidence of every requirement ID (F, P, G, DEMO, REG and BASE), and the effectiveness gates EFF |
| `docs/product/DECISIONS.md` | owner decisions, append-only |
| `docs/product/WORK-LOG.md` | commands, results and evidence, append-only |
| `docs/product/FUTURE-FEATURES.md` | deferred and excluded features, with the reason and original requirement ID |
| `docs/product/MEASUREMENT-PLAN.md` | how the four approaches are compared: definitions, assumptions and scoring |
| `docs/product/INVESTIGATION-EVALUATION.md` | how investigations of payment cases are compared with a summary made by rules |
| `apps/api/benchmarks/missed-stops/README.md` | how missed "stop" messages are counted, how messages of other people are handed over, and the results |
| `docs/product/MESSAGE-EVALUATION.md` | how readers of customer messages are compared: messages, labels, scores and the protected set |
| `docs/product/PRODUCT-IMPROVEMENT-REGISTER.md` | the owner's improvement list RR-01 to RR-18 (Part 1, never edited), its mapping, and the tracker of weaknesses and failed experiments. It decides no status of a requirement and no order |
| `docs/product/research/INDEPENDENT-PRODUCT-REVIEW-2026-12-25.md` | the independent review the direction comes from. Never edited; additions stand at its end. It approves nothing |
| `docs/product/research/INDEPENDENT-PRODUCT-REVIEW-2026-12-27.md` | the second independent review. Never edited. It approves nothing |
| `docs/product/research/RECLAIMRAIL-FLAGSHIP-SPECIFICATION-2026-12-27.md` | the final specification, adopted as reference for implementation (`DEC-198`). Never edited. **Always read it with its corrections `DEC-200` to `DEC-209`, which win** |
| `docs/product/research/a4-audit-2026-12-28/` | the audit of A4 with its scripts and raw results, and the trial about changed amounts. Never edited. It approves nothing (`DEC-245`) |
| `docs/product/TEST-MODE-RUN.md` | the runbook for one Razorpay Test Mode run: steps, what is certain, what must be observed, fallbacks. It records no result |
| `docs/product/execution/TRACKER.md` | **read it right after this file:** the state of each package of the plan, its owner, branch, blocker and next step |
| `docs/product/execution/` | the rest of the plan: mapping of every requirement, gaps, feasibility, sessions and owners of files, tests, release, questions for the owner, prompts. Its `README.md` says which fact stands where |
| `docs/product/research/roadmap-reconciliation-2027-01-02/` | the audit behind the plan. Never edited. It approves nothing |
| `docs/product/STOP-PROTECTION-PROPOSAL.md` | a proposal, not approved: a pause for a stop that only an AI saw (T-200). It approves nothing |
| `docs/product/SAME-ORDER-PROOF.md` | plan, limits and result of the same-order proof (M1), and the open questions for Razorpay |
| `docs/product/ENGINEERING-EVIDENCE.md` | the index of all evidence since Phase 1: results, failed experiments, commits, pull requests, CI runs, raw files. It plans nothing and decides no status |

Read `AGENTS.md`, `docs/INVARIANTS.md`, `PROGRESS.md`, the active stage in
`MASTER-ROADMAP.md`, its rows in `ACCEPTANCE-MATRIX.md`, `DECISIONS.md`, then the latest
`WORK-LOG.md` entries. If documents conflict, `INVARIANTS.md` wins on safety, repository
evidence wins on status, and the newest owner decision wins on scope and order.

Stages 0-6 replace the Gate and Phase 17B-23 execution order. They do not delete any
requirement: every F, P, G, DEMO, REG and BASE identifier keeps its row and is mapped to a
stage or to `FUTURE-FEATURES.md`. Files in `docs/archive/` are history. They explain past
work and never authorize new work.

Gate 1A and Gate 2 stay `VERIFIED` and closed; do not rerun their evidence unless new
repository evidence invalidates it. `DEC-029` still governs the dev-only dependency risk.
Phase 17B stays `PARTIAL`, and its unmet model-quality thresholds move to Stage 3.

The order of the open work is the list "Remaining priorities" in `MASTER-ROADMAP.md` (`DEC-125`). It maps
each priority to its features, requirement IDs and stage. It removes nothing. Inside it,
"Execution plan M0 to M14" (`DEC-186`) names the milestones and "Final order: four passes" (`DEC-199`) is the current order.

**From the merge of the plan of 2 January 2027 on** (`DEC-317`, `DEC-319`; OD-1 and OD-2 are given by that merge), these rules come before the older ones about order and ownership:

- The order of work is "Phases 0 to 8" in `MASTER-ROADMAP.md`. The lists named above stay as history and as the source of conditions.
- Every session reads this file and `execution/TRACKER.md` first, then its packages. `execution/SESSIONS.md` says who owns which file, who writes tables, which numbers are free, and what to do after an interruption.
- A package whose row names no own yes may start when its "Needs" are merged. Do not ask again for what is allowed. Each session edits its own rows in the tracker and its own log `execution/log-<session>.md`; every other governing document stays with session A.
- "One approved stage only" and "stop for owner review before beginning another stage" (Required workflow, 3 and 12) then mean: one package at a time, and the owner reviews and merges each pull request. No session waits between two packages.
- **This file is the one set of instructions for every coding agent, Claude Code and Codex alike.** The prompts in `execution/KICKOFF-PROMPTS.md` add the part of each session and replace nothing here.
- Work on without stopping for routine engineering decisions. While CI runs or another session works, take the next independent part. During work run the focused tests; at a milestone the regression of everything joined; before a merge the full CI is green. No test is removed, skipped or made weaker to get there.
- Commit and push every finished step, so that an ended session loses nothing. Pull requests have a size that one person can read. Say in writing, before you do it, what you change that others use.
- **Eight steps are never mixed:** designed, built, joined, tested, seen end to end, active, judged independently, in production (`DEC-319`; words in `execution/TRACKER.md`). A specification, a function that is switched off, a test with stand-ins only, or a reading in shadow is no delivered feature.
- No second audit and no second plan. A missing detail is decided in the package, and written down.
- The plan changes only through a shown blocker, new verified evidence, a decision of the owner, or an original requirement that was missing; always with a row in `DECISIONS.md`.
- **Always its own yes of the owner:** a merge, a rule about money, a request to a model, a call to Razorpay, a real message, a host or a cost, a run on protected purchases, and every switch that acts for real customers.
- Run `python docs/product/execution/check_plan.py` after every change of the plan, the tracker or the matrix.

**The research phase is closed** (`DEC-198`). Follow the adopted specification and the roadmap. Investigate only a concrete blocker of the task in hand; never
reopen the whole product, and never write another roadmap.

**Several sessions work at once** (`DEC-217`): `MASTER-ROADMAP.md`, "Three sessions side by side", says who owns which files. Sessions B and C change no document, migration, setting or
contract; the documents asked for below stand in their pull request under "For session A", and A brings them in.

**Permanent rules for joining the work** (`DEC-230`, set by the owner):

- Session A alone changes shared migrations, database models, configuration, webhook routing, decision services and the governing documents (from the merge of the plan on: except a session's own rows in the tracker and its own log). Every session stays on its own branch and files.
- Every batch records its base commit, dependencies, requirement IDs and changed files.
- Before a batch is joined, bring in the newest `main` with a normal merge and keep all commits. Solve a conflict by bringing both implementations together, never by taking one side blindly.
- Compare the shared interfaces and run the required checks on the updated branch. Results of separate branches do not prove that they work together.
- Join one dependent pull request at a time and check the resulting `main`. Then bring status and evidence in line.
- Never delete an open branch or throw away unmerged work. No force push, rebase, squash merge, or merge without the owner.
- A3 checks B2 and C2 together after both are merged. Done on 27 December 2026 (`DEC-232`).

The branch `stage2/recovery-benchmark` is frozen at `8dc10c3`: never commit to it, merge into it or move it.

## Session continuity

These documents are the project's memory. Chat history is not.

At the start of every session, before any change:

1. Read `AGENTS.md`, `docs/INVARIANTS.md`, the final specification in `docs/product/research/`
   with its corrections (`DEC-198` to `DEC-211`), the two independent reviews beside it where the task touches them,
   `PRODUCT-IMPROVEMENT-REGISTER.md` with its tracker of unresolved defects, `MASTER-ROADMAP.md`,
   `PROGRESS.md`, the affected rows of `ACCEPTANCE-MATRIX.md`, `DECISIONS.md` and the latest
   `WORK-LOG.md` entries.
2. Compare the "Current session handoff" in `PROGRESS.md` with `git status`, the branch and the
   latest commit. If they differ, the repository is right: correct the handoff first.

After every completed task:

1. `PROGRESS.md`: task status and the whole "Current session handoff" section (branch, latest
   verified commit, completed task, next exact task, blockers, pending decisions, test results,
   uncommitted work).
2. `ACCEPTANCE-MATRIX.md`: every affected requirement.
3. `WORK-LOG.md`: what was built and how it was checked.
4. `DECISIONS.md`: every significant decision.
5. `FUTURE-FEATURES.md`: anything deferred. `MASTER-ROADMAP.md`: only to match approved scope.
6. `ENGINEERING-EVIDENCE.md`: every new result. See "Evidence is kept" below.
7. `PRODUCT-IMPROVEMENT-REGISTER.md`: every defect or failed experiment, in its tracker. See "Defects and failed
   experiments are tracked" below.
8. The setup, for everything the task touched. See "Setup stays in step" below.

9. The exact next task, and its place in "Final order: four passes".

**Nothing is forgotten between sessions** (`DEC-190`). Every research finding, proposed feature,
architectural correction and accepted improvement has a requirement ID, priority, dependencies, status,
acceptance criteria and evidence location. They stand in `ACCEPTANCE-MATRIX.md`; a new one gets its row in
the same milestone. Keep the four kinds apart: **approved**, **feasibility first** (only the proof may be
built), **optional** and **deferred**. The newest approved decision about the architecture governs new work.
Older decisions and results stay readable and are never deleted.

All 17 features and every requirement ID stay. Never remove, downgrade, defer or replace an
approved feature silently. Write the proposed change under "Pending decisions" in `PROGRESS.md`
and wait for the owner.

## Evidence is kept

Set by the owner on 25 December 2026 (`DEC-173`). It is mandatory for every milestone.

- A milestone is done only when `ENGINEERING-EVIDENCE.md` has its row: what was tried, the result, commit, pull request, CI run and raw files.
- Failed runs, missed criteria and results that speak against us stay. Never delete, shorten away or reword them into a success. A correction is added beside them.
- Raw answers of a model and raw logs of a study are committed, unless they hold secrets, customer data or private provider payloads. Then the index says so.
- Every number names its kind: automated test, simulation, real model or Razorpay Test Mode. They are never added together or shown as one another.
- What is missing is called missing. Never invent a result, and never repeat an old experiment only to fill a gap.
- `README.md` holds a short summary of verified results only. It changes together with the index.

## Defects and failed experiments are tracked

Set by the owner on 25 December 2026 (`DEC-181`). It is permanent. Every defect that is found and every experiment
that misses its goal gets an entry in the tracker of `PRODUCT-IMPROVEMENT-REGISTER.md`, in the same milestone, with
all of these. An empty one says "none" or "not measured":

1. the problem and its root cause; a guess is called a guess;
2. the proposed correction;
3. the status: open, corrected, verified, effective, limit or failed, as defined there;
4. the result before and after, on the same purchases or cases;
5. the regression tests;
6. where the evidence is;
7. commit and pull request;
8. what stays unsolved.

- Nothing is called resolved because it is written down, planned or explained. **Verified** needs a correction in the
  code and its passing tests. **Effective** needs a measured improvement of the result it was made for.
- These six words are for the tracker only. Requirements keep the labels under "Evidence classifications".
- A small defect that is found and fixed inside the same milestone may stay in "Defects found and corrected" of
  `ENGINEERING-EVIDENCE.md`, with its test in the work log.
- Whether a feature helps is decided by its EFF gate in the matrix, not by the number of tests. A gate is approved
  before the run and never lowered after it.

## Setup stays in step

Set by the owner on 25 December 2026 (`DEC-160`). Before a milestone is called done, check each line that the
change affects, and say in the completion report which ones were checked:

| Changed | Check and correct |
| --- | --- |
| a setting | `apps/api/.env.example` with the same default, `apps/web/.env.example`, the root `.env.example`, the setup text in `README.md` and `docs/operations/` |
| a worker or service | `WorkerName`, `ops/local-processes.json`, `scripts/ReclaimRail-Local.ps1`, its health and heartbeat |
| the database | the migration up, down and up again, also with existing data; `alembic check` |
| a dependency or image | manifest and lockfile together; `compose.yaml` and `.github/workflows/ci.yml` name the same images; the `Dockerfile`s of `apps/` use the same versions of Python and Node |
| a new test folder or module | GitHub Actions really runs it |

`test_runtime_configuration.py`, `test_runtime_startup_integration.py` and `test_migration_upgrade_integration.py` notice most of
this. Extend them instead of checking by hand. Change a file only for a real difference, never because it is old. Never put a
credential into an example. Outside AI stays off by default.

## Quality directive

Set by the owner in December 2026 (`DEC-063`). It applies to every session, also after context
compaction or in a new chat.

- There is no limit on development time or AI usage. Correctness, completeness, technical depth
  and product differentiation come first. Never cut functionality, tests, research, validation
  or frontend quality to finish faster.
- Keep every approved feature and stand-out capability.
- For every real weakness found: find the root cause, explain what it means in practice, fix it
  within the approved scope, add regression tests, measure the improvement where that is
  possible, and update the documents.
- Never manipulate benchmark results, weaken a safety rule, or tune repeatedly against held-out
  evaluation data.
- Use extra testing, independent validation, realistic simulation and failure scenarios where
  they really improve the project. Avoid needless complexity and repeated work without
  measurable value.
- Paid external APIs, live payment operations and anything outside the approved scope still need
  separate approval.

The goal is an exceptional, technically defensible, fully demonstrable Razorpay Track 03 project
that also works as a flagship portfolio project.

## Backend first

Set by the owner on 24 December 2026 (`DEC-133`). It holds until the core backend and the AI work of
Stage 3 are finished.

- First: backend intelligence, payment truth, financial safety, API contracts, integration tests and
  commercial effect.
- Moved to Stage 4: redesign, navigation, styling, polishing for small screens, animations and dashboard
  improvements.
- A small functional change to a page is allowed only when it is needed for compatibility, for correct
  financial information, or to verify an integration.
- The rules about frontend evidence below stay. They are checked at the gates of Stage 4 and must not force
  early polishing. A row that still needs a page stays `PARTIAL` until then. Work that has no page yet says so.
- No page that exists is deleted, and no requirement is lowered.

## Required workflow

1. Start from a clean branch based on the approved baseline.
2. Read the documents in the order given above.
3. Implement one approved stage only, one task at a time, in task order. Do not mix
   cleanup, dependency upgrades and feature work unless the task explicitly contains them.
   Extend existing working code; do not rebuild it.
4. Implement in this order: contract, persistence, deterministic domain behavior,
   adapters/services, workers/API, negative/race tests, frontend evidence, docs.
5. Run focused deterministic tests before any live-provider test.
6. Do not repeatedly run a frozen AI corpus against a live provider. A live run requires a
   documented reason, fixed corpus, model list, request budget and output path. Keep the
   single-call and multi-step approaches until fresh results select one. Rerun the Stage 2
   benchmark after Stage 3 and before final submission.
7. Every provider-read loop requires a persisted retry budget, cooldown/backoff and a
   terminal or operator-visible state. A timestamp must not make identical failure
   evidence unique on every poll. Stop the runtime if provider calls, evidence rows or
   truth versions amplify without new external information.
8. Controlled synthetic provider identifiers must not be sent to a live provider adapter.
   Synthetic, replay and provider-emitted Test Mode evidence must remain separately
   labelled in commands, logs, persistence and completion claims.
9. All judge-relevant backend behavior must have a truthful, understandable frontend
   representation using persisted backend evidence.
10. Append the commands and results to `docs/product/WORK-LOG.md`.
11. After each completed task, update `PROGRESS.md` and the affected acceptance rows.
12. Commit a milestone only after owner review. Stop for owner review before beginning
    another stage.
13. Browser evidence must be inspected visually after capture. Record clipped navigation,
    horizontal-scroll-only columns, loading/animation washout and any state that is present
    in JSON or the DOM but not legible in the screenshot; do not promote it to clean visual
    proof from an automated assertion alone.

## Completion claim contract

Every stage completion claim must state:

- stage, task and requirement IDs;
- changed files;
- commands run;
- exact test/lint/build/migration/security results;
- frontend evidence and how it was obtained;
- live-provider evidence, or an explicit `not run`;
- remaining limitations, skipped tests and environmental blockers;
- branch, commit and author/committer identity.

A stage is not complete while a mandatory check is failing, skipped without an approved
reason, supported only by ignored local artifacts, or invisible in the frontend.
An uncommitted candidate may satisfy individual acceptance rows, but the stage remains
`PARTIAL` until its required end-to-end rerun, documentation and owner-reviewed commit gate
are complete.

## Safety and repository hygiene

- Preserve uncommitted and untracked work until it is inventoried and the owner chooses
  whether to keep, split or discard it.
- Never commit `.env`, provider credentials, customer data, database files or raw private
  provider payloads.
- Use integer minor units plus explicit currency for money.
- Keep Test Mode, replay, controlled synthetic and production evidence visibly separate.
- Do not claim that no provider call occurred merely because the initiating command did
  not call the provider; account for every enabled background worker before making that
  claim.
- A created Payment Link is not recovered revenue. Only verified provider evidence may
  change the Outcome Ledger to recovered.
- Provider ambiguity requires reconciliation before retry.
- Use Windows PowerShell for commands intended for the owner.
- Do not modify application code during an audit-only stage.
