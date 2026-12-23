# ReclaimRail progress

Updated after every completed task. Plan: [`MASTER-ROADMAP.md`](MASTER-ROADMAP.md).

- Current stage: **2, Proof**. Tasks 2.0 to 2.5c are done, with one open safety finding. The 2.5d proposal
  waits for the owner; paused before 2.6
- Last updated: 23 December 2026

## Current session handoff

| Item | State |
| --- | --- |
| Branch | `stage2/recovery-benchmark` |
| Latest verified commit | this file's own commit holds only the 2.5d documents, approved for saving by the owner on 23 December 2026; before it `cfaa0ef` (2.5c), GitHub Actions passed |
| Completed task | 2.5c: double payments, revenue gap, waiting times, staff work, reminders. Report: [`RECOVERY-INVESTIGATION-2.5C.md`](RECOVERY-INVESTIGATION-2.5C.md) |
| Current task | 2.5d, documents only: the independent review checked against the code, with a proposal: [`STAGE-2.5D-PROPOSAL.md`](STAGE-2.5D-PROPOSAL.md) |
| Next exact task | **wait for the owner's decisions on the proposal**, section 12. Not approved yet: any 2.5d code, Amendment 2, renewing the lock, new seeds, opening the final purchases, 2.6, Stage 3, any provider call or paid use |
| Retained baseline | 24-hour wait after an uncertain failure and one reminder. No other policy change |
| Open safety finding | 3 messages were sent after a payment on the new purchases. **Not resolved.** See "Open points" |
| Blockers | none |
| Test results | see "Latest checks" |
| Uncommitted work | none at this commit. The proposal itself is still waiting for review; no code changed |

Pending decisions for the owner:

1. **Waiting time: settled for now, 24 hours are kept.** 48 hours lost money, 6 hours broke the risk limit,
   and a wait by failure reason was not proven. The hold is the largest cause of lost sales but not
   the only one; approval of high amounts comes second.
2. **Approvals after the hold.** Most ordinary approvals after an uncertain failure come when the
   customer has already left. Reviewing all cases of one outage together would save time without
   dropping a check. It is not built, because it changes how an approval is tied to one set of facts.
3. **Trying again after a link request that never arrived.** Safe only if Razorpay refuses a
   reference that was already used. Needs Test Mode proof.
4. **Permission for real shops.** A shop must send the order note and offer customers a way to
   stop. Legal points to settle are in `docs/contracts.md`, section 26.
5. **2.5d, seven questions** (proposal, section 12): generic declines; contact when only known orders
   can be checked; Amendment 2 and its implementation; seed method and number of final sets; order
   registration and search; same-order recovery only as a Test Mode check; correct labels now.
6. **Stage 3, four questions** from the AI assessment, not needed for 2.5d: a way in for customer messages,
   AI may only add caution, a paid plan with a limit, a separate simulator version with messages.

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
| 2.5b Improvements before the final test | done, `e1d95f9` | DEC-064 to DEC-072 |
| 2.5c Recovery investigation | done, one finding open | DEC-073 to DEC-079; messages after a payment are not solved |
| 2.5d Independent review | proposal written, **not approved** | no code changed |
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

Run on 23 December 2026 on the 2.5c work before it was committed, Linux, PostgreSQL 16, Redis.

| Check | Result |
| --- | --- |
| Backend tests | 1,277 passed, 0 failed, 0 skipped (includes the random stories) |
| Saved results rebuilt from their logs | 28 of 28 original runs, lock `cc9b67555896`; 48 of 48 comparison runs, lock `613d6b60ad74`; 80 timing runs, declaration `7c4095e9efa6`; 18 diagnosis runs, `13dee371460d` |
| Ruff format and lint, mypy (168 files), migration check | passed; no new migration |
| Browser tests, frontend types, lint and build | 14 passed; passed; passed; passed |
| Broken-rule check for the new rules | 10 of 10 noticed, in separate copies |
| GitHub Actions | passed on `e1d95f9`; runs again on every push |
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
| **Unresolved: messages after a payment.** 3 of 1,208 messages on the new development purchases went out after the customer had paid on a new order that was not known yet. The rule "no message after a payment" is **not fully met**. The links were withdrawn within a minute and nobody paid twice | a full claim that customers are never asked after paying |
| **Unknown failure reasons count as clear**, and so does a failure without code and reason. Confirmed, not fixed. Proposal, section 3 | before 2.6 |
| **The first message does not ask Razorpay** whether a known order was paid; the reminder does. Confirmed, not fixed. This alone would not have stopped the three messages. Proposal, section 4 | before 2.6 |
| **Screens and some API texts credit an AI with decisions made by rules.** Confirmed, not fixed. Proposal, section 8 | before any demo |
| Test Mode keys, then the original-order versus recovery-link order experiment | turning on 1.4, the double-payment pitch |
| How Razorpay words "this reference is already used", and whether search shows a new link at once | confirming 1.7 against the real service |
| Files that may exist only on the owner's PC | before Stage 3 |
| AI provider key | Stage 3 |
| Hosting account | Stage 5 |
