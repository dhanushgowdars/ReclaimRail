# ReclaimRail progress

Updated after every completed task. Plan: [`MASTER-ROADMAP.md`](MASTER-ROADMAP.md).

- Current stage: **1, Safe core**
- Branch: `stage1/safe-core`, from `0f5533a`
- Last updated: 22 December 2026

## Stages

| Stage | Status |
| --- | --- |
| 0 Reconciliation | done, except a check of files that exist only on the owner's PC |
| 1 Safe core | in progress |
| 2 Proof | not started |
| 3 AI | not started |
| 4 Experience | not started |
| 5 Real run | not started |
| 6 Submission | not started |

## Stage 1 tasks

| Task | Status | Notes |
| --- | --- | --- |
| 1.0 Documents and branch | awaiting owner review | |
| 1.1 Record every payment on an order | awaiting owner review | also fixed a Payment Lab backup check that rejected its own evidence |
| 1.2 Purchase record | **incomplete** | works within one Razorpay order; cross-order purchase mapping is not built (open item 1) |
| 1.3 One active recovery per purchase | awaiting owner review | |
| 1.4 Recovery for any failed payment | **incomplete** | built and tested, but switched off (open item 2, DEC-049) |
| 1.5 Purchase-wide late-success guard | awaiting owner review | |
| 1.6 Approvals bound to facts | not started | |
| 1.7 Crash-safe link creation | not started | the guard already handles a lost answer when the purchase is paid |
| 1.8 Limits and emergency stop | not started | includes waiting on uncertain failures |
| 1.9 Ledger | not started | |
| 1.10 Frontend | not started | none of the new behaviour is visible in the product yet |
| 1.11 Exit gate | not started | |

## Latest checks

Run on 22 December 2026 on the uncommitted candidate, Linux, PostgreSQL 16, Redis.

| Check | Result |
| --- | --- |
| Backend tests | 986 passed, 0 failed, 0 skipped |
| Ruff format and lint, mypy (135 files) | passed |
| Migration `c1a7e5b20d11` | upgrade, downgrade, re-upgrade and schema check passed |
| Frontend | not changed, not run |
| Razorpay and AI providers | not called |

## Incomplete items that keep Stage 1 open

1. **Cross-order purchase mapping.** If a shop starts a new Razorpay order for the same purchase,
   ReclaimRail sees two purchases and could open two recoveries. Failed tries on a recovery link
   that has its own order are also not tied to the original purchase. Fix: read the shop's
   purchase number from the order, and save the link's order ID.
2. **Recovery outside the Payment Lab is disabled.** `RECLAIMRAIL_RECOVERY_GENERAL_INTAKE_ENABLED`
   stays `false` until Test Mode shows how Razorpay marks failed payments on our own links, and
   the result is recorded in `DECISIONS.md`.

## Open points

| Point | Needed for |
| --- | --- |
| Test Mode keys, then the original-order versus recovery-link order experiment | turning on 1.4, the double-payment pitch |
| Files that may exist only on the owner's PC | before Stage 3 |
| AI provider key | Stage 3 |
| Hosting account | Stage 5 |
