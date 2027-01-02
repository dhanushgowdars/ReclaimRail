# The plan and its files

Made on 2 January 2027 on the owner's request, from the audit in [`../research/roadmap-reconciliation-2027-01-02/`](../research/roadmap-reconciliation-2027-01-02/README.md). **Proposed.** Merging the pull request that brought it approves OD-1 (order and sessions) and OD-2 (who edits what), and nothing else. It starts no provider, no model, no message and no experiment.

| Wanted | Stands in |
| --- | --- |
| 1 the roadmap | [`../MASTER-ROADMAP.md`](../MASTER-ROADMAP.md), "Phases 0 to 8" |
| 2 original to current, 3 coverage | [`TRACEABILITY.md`](TRACEABILITY.md) |
| 4 missing and disconnected | [`GAPS.md`](GAPS.md) |
| 5 feasibility and needs | [`FEASIBILITY.md`](FEASIBILITY.md); "Needs" in the roadmap |
| 6 order in waves, 7 owners of files, 13 recovery and handoff, 14 first assignments | [`SESSIONS.md`](SESSIONS.md) |
| 8 tracker | [`TRACKER.md`](TRACKER.md) |
| 9 tests and joining | [`TESTING.md`](TESTING.md) |
| 10 release | [`RELEASE-CHECKLIST.md`](RELEASE-CHECKLIST.md) |
| 11 decisions, 15 help from outside | [`OWNER-DECISIONS.md`](OWNER-DECISIONS.md) |
| 12 prompts | [`KICKOFF-PROMPTS.md`](KICKOFF-PROMPTS.md) |
| Razorpay: seen, not seen | [`RAZORPAY.md`](RAZORPAY.md) |
| check of all this | `python docs/product/execution/check_plan.py` |

## One fact, one place

| Fact | Only in |
| --- | --- |
| what is built next, and when it is accepted | roadmap |
| state of a package | tracker |
| status and evidence of a requirement | acceptance matrix |
| text, cause and state of a defect | register |
| what the owner decided | `DECISIONS.md` |
| results, also the bad ones | `ENGINEERING-EVIDENCE.md` |
| open questions in full, last handoff of session A | `PROGRESS.md` |
| what was done and run | `WORK-LOG.md` (A), `log-B.md`, `log-C.md` and so on (the others; each is made with its first entry) |

If two disagree: `INVARIANTS.md` on safety, the repository on state, the newest decision on scope, the matrix on status.

## Contradictions that stay open

| What | Solved by |
| --- | --- |
| eight pages (`DEC-198`) or five (Stage 4) | OD-3 |
| several shops: named as scope on 2 January 2027, and deferred in `FUTURE-FEATURES.md` | OD-19 |
| a stop seen only by a model: contact goes on in shadow, by decision | OD-8, package W2.12; until then as decided |
| Groq's own pages name different limits | look in the owner's console before W3.2 |
| `AGENTS.md` forbids an AI as co-author; some tools add one by default | `AGENTS.md` wins |
| the reported recovery of Rs 499 is not in the repository | handoff of W5.1 |
