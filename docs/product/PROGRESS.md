# ReclaimRail progress

Updated after every completed task. Plan: [`MASTER-ROADMAP.md`](MASTER-ROADMAP.md).

- Current stage: **1, Safe core**, finished. Stage 2 waits for the owner
- Branch: `stage1/safe-core`, from `0f5533a`
- Last updated: 22 December 2026

## Stages

| Stage | Status |
| --- | --- |
| 0 Reconciliation | done, except a check of files that exist only on the owner's PC |
| 1 Safe core | done with a simulated Razorpay; provider-backed verification pending |
| 2 Proof | not started |
| 3 AI | not started |
| 4 Experience | not started |
| 5 Real run | not started |
| 6 Submission | not started |

## Stage 1 tasks

First milestone (1.0 to 1.5): commit `9e5c2d0`. Second milestone (everything else in this table):
approved by the owner on 22 December 2026 and committed together with this file. "Done" means
proved with a simulated Razorpay. Provider-backed verification is still pending.

| Task | Status | Notes |
| --- | --- | --- |
| 1.0 Documents and branch | done, `9e5c2d0` | |
| 1.1 Record every payment on an order | done, `9e5c2d0` | |
| 1.2 Purchase record | done | several Razorpay orders for one shop purchase now share one recovery (DEC-052) |
| 1.3 One active recovery per purchase | done, `9e5c2d0` | |
| 1.4 Recovery for any failed payment | done, **kept off** | cannot be switched on without recorded Test Mode evidence (DEC-054) |
| 1.5 Purchase-wide late-success guard | done, `9e5c2d0` | extended for joined orders and links nobody can find |
| 1.6 Approvals bound to facts | done | DEC-050 |
| 1.7 Crash-safe link creation | done | DEC-051 |
| 1.8 Limits and emergency stop | done | DEC-053, DEC-055 |
| 1.9 Ledger | done | DEC-056 |
| 1.10 Frontend | done | browser tests added to CI |
| 1.11 Exit gate | done | DEC-057, DEC-058 |

## Latest checks

Run on 22 December 2026 before the second milestone was committed, Linux, PostgreSQL 16, Redis.

| Check | Result |
| --- | --- |
| Backend tests | 1,103 passed, 0 failed, 0 skipped (includes 27 random stories) |
| Extra random stories, one-off | 324 passed after the fixes |
| Broken-rule check in isolated copies | 19 rules broken one at a time, all 19 noticed by a test |
| Ruff format and lint, mypy (143 files) | passed |
| Migration `d5e8a1c94b72` | upgrade, downgrade, re-upgrade and schema check passed |
| Frontend types, lint, build | passed |
| Browser tests | 11 passed |
| Razorpay and AI providers | not called |

## The two items that kept Stage 1 open

1. **Several orders for one purchase: solved in code.** The shop's purchase number is read from the
   order's notes. The order behind our own link is tied to the purchase too. A shop that sends no
   purchase number still gets one recovery per order.
2. **Recovery outside the Payment Lab: validated in simulation, still off.** The setting is refused
   without a reference to recorded Test Mode evidence. That evidence does not exist yet, because
   it needs Test Mode keys and the owner's approval for live calls.

## Open points

| Point | Needed for |
| --- | --- |
| Test Mode keys, then the original-order versus recovery-link order experiment | turning on 1.4, the double-payment pitch |
| How Razorpay words "this reference is already used", and whether search shows a new link at once | confirming 1.7 against the real service |
| Files that may exist only on the owner's PC | before Stage 3 |
| AI provider key | Stage 3 |
| Hosting account | Stage 5 |
| `npm audit` reports three advisories in development-only lint tools (one critical, `cross-spawn`) | before submission; they are not part of the running app |
