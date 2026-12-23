# ReclaimRail progress

Updated after every completed task. Plan: [`MASTER-ROADMAP.md`](MASTER-ROADMAP.md).

- Current stage: **2, Proof**. Tasks 2.0 to 2.5b are done; 2.5c is next, then owner review before 2.6
- Last updated: 23 December 2026

## Current session handoff

| Item | State |
| --- | --- |
| Branch | `stage2/recovery-benchmark` |
| Latest verified commit | this file's own commit holds task 2.5b, approved by the owner on 23 December 2026; before it `93d5136`, GitHub Actions passed |
| Completed task | 2.5b: one reminder, stored permission, payment checks that end, staff-task analysis, comparison on development purchases |
| Next exact task | 2.5c, approved on 23 December 2026: double payments, revenue gap, adaptive waiting times, staff work, reminders. Then owner review. 2.6 needs a separate approval |
| Blockers | none for 2.5c |
| Test results | see "Latest checks" |
| Uncommitted work | none at this commit |

Pending decisions for the owner:

1. **The 24-hour hold after an unclear bank answer costs sales.** On 640 development purchases
   the new version earned Rs 25,358 less than simple rules, and the hold explains it: customers
   leave before our first message. The hold also prevents double payments. Keep it (the current
   default), or approve a separate study of a shorter hold on new development purchases. A change
   after the final purchases are opened would need new ones.
2. **Approvals after the hold.** 91 of 109 approvals are ordinary amounts after an unclear answer or
   an outage. Reviewing all cases of one outage together would save time without dropping a check.
   It is not built, because it changes how an approval is tied to one set of facts.
3. **Trying again after a link request that never arrived.** Safe only if Razorpay refuses a
   reference that was already used. Needs Test Mode proof.
4. **Permission for real shops.** A shop must send the order note and offer customers a way to
   stop. Legal points to settle are in `docs/contracts.md`, section 26.

## Stages

| Stage | Status |
| --- | --- |
| 0 Reconciliation | done, except a check of files that exist only on the owner's PC |
| 1 Safe core | done with a simulated Razorpay; provider-backed verification pending |
| 2 Proof | in progress, see below |
| 3 AI | not started |
| 4 Experience | not started |
| 5 Real run | not started |
| 6 Submission | not started |

## Stage 2 tasks

"Done" means measured in simulation. No Razorpay or AI provider was called.

| Task | Status | Notes |
| --- | --- | --- |
| 2.0 Measurement plan | done | [`MEASUREMENT-PLAN.md`](MEASUREMENT-PLAN.md), written before the first run; later changes are listed in it |
| 2.1 Purchase generator | done | hidden facts cannot be read by an approach; final purchases locked in code |
| 2.2 Simulated Razorpay and clock | done | network blocked, throwaway databases |
| 2.3 Four approaches | done | ReclaimRail runs the real services, AI off |
| 2.4 Scoring | done | every case saved, totals rebuilt from logs |
| 2.5 Tuning, then freeze | done, `93d5136` | 28 setups on 40 purchases, run twice with identical results |
| 2.5b Improvements before the final test | done | DEC-064 to DEC-072 |
| 2.6 Final test and stress test | not started | needs approval |
| 2.7 Six key scenarios | not started | |
| 2.8 One command and results page | not started | the page still shows the old scripted totals |
| 2.9 Exit gate | not started | |

Development results (simulation, 640 purchases, not the final result). Details, losses first:
`MEASUREMENT-PLAN.md`, Amendment 1.

| Approach | Paid | Better than doing nothing | Messages | Messages after payment | Person tasks | Double payments caused |
| --- | --- | --- | --- | --- | --- | --- |
| Simple rules | 280 | Rs 206,790 | 627 | 50 | 12 | 5 |
| Basic agent | 314 | Rs 280,287 | 1,186 | 225 | 25 | 18 |
| Original ReclaimRail | 278 | Rs 154,124 | 378 | 0 | 183 | 2 |
| New ReclaimRail, with reminder | 286 | Rs 181,432 | 606 | 0 | 132 | 2 |

Original build results of 2.5 (simulation, 40 purchases, used for choosing settings and **not proof of anything**):

| Approach | Paid | Better than doing nothing | Messages | Messages after payment | Person tasks | Double payments |
| --- | --- | --- | --- | --- | --- | --- |
| Do nothing | 10 | Rs 0 | 0 | 0 | 0 | 0 |
| Simple rules, 180 minutes | 16 | Rs 15,851 | 43 | 4 | 0 | 0 |
| Basic agent | 17 | Rs 15,795 | 83 | 13 | 0 | 0 |
| ReclaimRail, chosen and today's settings alike | 16 | Rs 15,706 | 26 | 0 | 12 | 0 |

By the written definition **ReclaimRail loses here**, by Rs 145 to simple rules and Rs 89 to the
basic agent: the cost of person time. No double payment happened in this set, so it cannot show
the safety difference either way.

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

Run on 23 December 2026 on the 2.5b work before it was committed, Linux, PostgreSQL 16, Redis.

| Check | Result |
| --- | --- |
| Backend tests | 1,250 passed, 0 failed, 0 skipped (includes 27 random stories) |
| Saved results rebuilt from their logs | 28 of 28 original runs, lock `cc9b67555896`; 48 of 48 comparison runs, lock `613d6b60ad74` |
| Ruff format and lint, mypy (165 files), migration check, migration up, down, up | passed |
| Browser tests, frontend types, lint and build | 14 passed; passed; passed; passed |
| Broken-rule check for the new rules | 17 of 17 noticed, in separate copies |
| GitHub Actions | passed on `93d5136`; runs again on every push |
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
