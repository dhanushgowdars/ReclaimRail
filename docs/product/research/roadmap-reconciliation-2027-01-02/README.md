# Roadmap reconciliation of 2 January 2027

**For review by the owner. Nothing in this folder is approved, and it changes no requirement, status or order.** The official roadmap, all governing documents, product code and frozen evidence are untouched. This branch only adds this folder.

Base: `main` at `873c38a`. Made by Session C.

| File | What it is |
| --- | --- |
| [`RECLAIMRAIL-FULL-ROADMAP-RECONCILIATION.md`](RECLAIMRAIL-FULL-ROADMAP-RECONCILIATION.md) | **the report.** Start with parts 1, 11 and 12 |
| [`appendix/A-code-trace-money.md`](appendix/A-code-trace-money.md) | raw code trace: webhook to ledger, refunds, disputes, shops, security |
| [`appendix/B-code-trace-ai-messages.md`](appendix/B-code-trace-ai-messages.md) | raw code trace: AI, messages, promises, outages, learning, guard |
| [`appendix/C-code-trace-pages-deployment.md`](appendix/C-code-trace-pages-deployment.md) | raw code trace: pages, addresses without a page, deployment |
| [`appendix/D-razorpay-documentation-1.md`](appendix/D-razorpay-documentation-1.md), [`appendix/E-razorpay-documentation-2.md`](appendix/E-razorpay-documentation-2.md) | what Razorpay's own pages say, with quotes and links |
| [`appendix/F-other-services.md`](appendix/F-other-services.md) | Groq, Resend, Render, SMS rules, dates of the Buildathon |
| [`appendix/rows.py`](appendix/rows.py) | the data behind the tables of part 4 |
| [`appendix/count_statuses.py`](appendix/count_statuses.py), [result](appendix/count_statuses_result.txt) | the counts of part 3 |
| [`appendix/import_graph.py`](appendix/import_graph.py), [result](appendix/import_graph_result.txt) | which modules the running services can reach. Run it in `apps/api`. First line: all modules, reachable modules; then each module that is not reached |

## Corrections to the raw notes

The raw notes stay as they came. The report holds what was checked afterwards.

| Note | Says | Right |
| --- | --- | --- |
| A, part 8 | the free-text name of the approver is at `recovery_approvals.py:71-73` | the field is line 73 |
| D, part 2 | a test of disputes in Test Mode is not stated | it is, on another page: see E, part 1 |
| D, parts 9 to 12 | Groq, Resend, Render and hosts could not be read | see F |
| A, B, C | "inference" stands at some points | these were not proven. The report uses them only where it says so or where the code confirmed them |

## Evidence that stays where it is

Not copied, so that there is one version of each: `ENGINEERING-EVIDENCE.md`, `ACCEPTANCE-MATRIX.md`, `MASTER-ROADMAP.md`, `PRODUCT-IMPROVEMENT-REGISTER.md`, `MEASUREMENT-PLAN.md`, `MESSAGE-EVALUATION.md`, `INVESTIGATION-EVALUATION.md` and `SAME-ORDER-PROOF.md` in `docs/product/`; the study of the 24 hours, `apps/api/studies/incremental_value/HOLD-24-HOURS.md`; the archived plans in `docs/archive/`.

**Kind of evidence:** reading code and documents. No test, simulation, model or Razorpay call was run for it.
