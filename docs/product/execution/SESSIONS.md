# Sessions, files and order

Proposed until merged (OD-1, OD-2). After that it replaces the owners of files in `DEC-217` and `DEC-300`. The rules for joining of `DEC-230` stay, with one change: each session edits its own rows in `TRACKER.md` and its own log.

## Who does what

| Session | Work | Phases | In short | Packages (order: in the prompt) |
| --- | --- | --- | --- | --- |
| **A** | backend, tables, joining | 1, parts of 4, 7 and 8 | money rules, all tables, contracts, settings, decisions; brings the work of the others together | W0.2, W0.3, W1.1, W1.2, W1.3, W1.4, W1.5, W1.8, W1.9, W1.10, W4.3, W4.10, W7.3, W7.4, W8.1, W8.2 |
| **B** | AI | 3, parts of 4 | one gate, reader, investigation, diagnosis, strategist, brief | W3.1, W3.2, W3.3, W3.4, W3.5, W3.6, W3.7, W4.5, W4.8 |
| **C** | effect | 4, parts of 1 | outages, table for the step, results, measurement, guard, left checkouts; looks after the files of I until I starts | W1.6, W1.7, W4.1, W4.2, W4.4, W4.6, W4.7, W4.9 |
| **D** | messages and customers | 2 | life of a message, answers, STOP, desk, promises, texts | W2.1, W2.2, W2.3, W2.4, W2.5, W2.6, W2.7, W2.8, W2.9, W2.10, W2.11 |
| **L** | Razorpay, on the owner's computer | 5 | the frozen campaign, then today's version | W5.1, W5.2, W5.3, W5.4 |
| **F** | frontend, from wave 2 | 6 | every page | W6.1, W6.2, W6.3, W6.4, W6.5, W6.6, W6.7, W6.8, W6.9, W6.10 |
| **I** | infrastructure, from wave 2 | 7 | clean data, safe entry, alarms, host, clean computer | W7.1, W7.2, W7.5, W7.6, W7.7 |
| **V** | independent reader, a fresh session each time | parts of 5 and 8 | reads and tests what others wrote, corrects nothing | W5.6, W8.4 |

**Why D is its own session:** messages were the weakest part of the backend, and they are half of the product for a customer. **Why A gets two packages less than in the audit:** the guard and the left checkout go to C, because A's chain of tables sets the pace for everybody.

**Conflicts with older decisions, solved here:**

| Older | Said | Now |
| --- | --- | --- |
| `DEC-300` | A owns everything that is not named; B and C change no document | the list below names every file; own rows and own log are allowed |
| `DEC-300` | `studies/` belongs to C, except two folders | the same; `spikes/` goes to the Local session |
| `DEC-302` | `domain/strategy/` lent to A until T-159 is merged | merged as pull request 76, back to B |
| agreement of A and B, 2 January 2027 | `message_payment_links.py` and `shadow_report_service.py` are B's; the other message services A's | the first two stay with B; the others go from A to D |
| `DEC-217` | A owns the start of processes, CI, container files | I, from wave 2; until then C, and A reads each change |
| `DEC-133` | no pages before the backend is finished | stays; W6.1 and W6.2 first, if OD-4 says yes |

## Waves

```
Wave 1  after this plan is merged                         A  B  C  D  Local
Wave 2  after W1.5 and W1.9 are merged                    + F  + I
Wave 3  after W1.1, W1.2, W1.3, W1.10 and W5.1            Local: W5.3    V: W5.6 (after W2.6)
Wave 4  after W5.3 and the pages of phase 6               W7.5, W7.6, W8.1, then the release
```

**Longest chain of packages, counted from "Needs":** W0.1 → W0.3 → W2.1 → W2.4 → W2.5 → W4.3 → W4.4 → W4.6 → W6.4 → W6.10 → W8.1 → W8.2 → W8.3. More sessions do not make this chain shorter. So A begins with the contracts and the tables, and F never waits for a page that can be built against a stand-in.

No dates are given: nobody has measured how long such packages take, and a guess would be read as a promise.

### First assignments, side by side

| Session | Starts with | Then | Why it meets nobody |
| --- | --- | --- | --- |
| A | W0.2, W0.3 | W1.1, W1.5; table M-2 as soon as D's contract is there | own files |
| B | W3.1, W3.7 | prototype of W3.4 with saved answers, no model | own files; no table at first |
| C | W4.1, W4.2 | W1.7, W4.9, then W1.6 | own files; table only for W1.6 |
| D | the contract for M-2; W2.10; the missing tests of W2.7 (P-5) | W2.1 against a stand-in, then with the table | new files, and message files that A gives over |
| Local | W5.1 | W5.2 if allowed; stop and hand over | own clone, own computer |
| owner | OD-9, OD-14, OD-11 | read pull requests | outside the code |

## Tables: one chain, one writer

Only A writes migrations, models in `db/models/` and settings in `core/config.py`. The chain goes on from `d9e2a47b60c3`.

| Batch | Holds | For | Contract by |
| --- | --- | --- | --- |
| M-1 | disputes, part refunds | W1.1, W1.2 | A |
| M-2 | states of a message, record of both directions, preferences, answers on the page, beginning and end of a pause | W2.1, W2.4 to W2.7 | D |
| M-3 | operators, roles, security events; who replayed | W1.5, W1.4 | A |
| M-4 | versions of limits; own kind of case for a left checkout | W1.8, W1.6 | A, C |
| M-5 | setup of AI parts; brief with its sources; only if needed | W3.1, W3.4 | B |
| M-6 | steps carried out, row of the table, source of an outage; only if needed | W4.2 to W4.4 | C, A |
| M-7 | end of contact data in raw events | W7.1 | I |
| M-8 | shops, keys, routing | W7.4 | A |

- The session that needs a table writes the contract (fields, states, who writes, who reads, how long it is kept). A answers with the migration in a pull request of its own.
- Until then the session works against a stand-in with the same names.
- **Ready first goes first.** M-2 does not wait for M-3. Two migrations are never open at the same time.
- Each one: up, down, up again, also with existing rows; `alembic check`; old code still runs after "up".

## Files

Every file under version control has one owner. The longest matching line counts; `-` means: frozen, nobody. A test belongs to the owner of the file it tests. `check_plan.py` checks the list.

```ownership
apps/api/ A
apps/sample-shop/ A
apps/api/app/domain/strategy/ B
apps/api/app/domain/purchase_investigation/ B
apps/api/app/domain/customer_messages/ B
apps/api/app/domain/payments/diagnosis.py B
apps/api/app/domain/payments/sequence.py B
apps/api/app/evaluation/ B
apps/api/app/integrations/gemini/ B
apps/api/app/integrations/groq/ B
apps/api/app/integrations/mistral/ B
apps/api/app/integrations/investigator.py B
apps/api/app/integrations/focused_investigation_task.py B
apps/api/app/integrations/purchase_investigation_task.py B
apps/api/app/integrations/recorded_answers.py B
apps/api/app/integrations/sequence_diagnosis_task.py B
apps/api/app/integrations/strategist_task.py B
apps/api/app/integrations/structured_output.py B
apps/api/app/integrations/razorpay/error_catalog.py B
apps/api/app/services/ai_contribution.py B
apps/api/app/services/ai_part_runtime.py B
apps/api/app/services/compact_evidence.py B
apps/api/app/services/customer_message_ai_modes.py B
apps/api/app/services/customer_message_ai_service.py B
apps/api/app/services/customer_message_readers.py B
apps/api/app/services/focused_investigation.py B
apps/api/app/services/investigation_record_service.py B
apps/api/app/services/message_payment_links.py B
apps/api/app/services/payment_ai.py B
apps/api/app/services/payment_diagnosis_service.py B
apps/api/app/services/payment_intelligence.py B
apps/api/app/services/purchase_investigation_tools.py B
apps/api/app/services/recovery_agent_service.py B
apps/api/app/services/recovery_ai_trace.py B
apps/api/app/services/recovery_investigation_tools.py B
apps/api/app/services/recovery_investigator_service.py B
apps/api/app/services/recovery_strategy_service.py B
apps/api/app/services/requested_investigation_service.py B
apps/api/app/services/shadow_diagnosis.py B
apps/api/app/services/shadow_parts.py B
apps/api/app/services/shadow_report_service.py B
apps/api/app/api/routes/recovery_investigations.py B
apps/api/benchmarks/ B
apps/api/studies/ai_headroom/ B
apps/api/app/simulation/ -
apps/api/app/simulation/commercial/ C
apps/api/app/domain/experiments/ C
apps/api/app/domain/incidents/ C
apps/api/app/domain/guard/ C
apps/api/app/domain/abandoned/ C
apps/api/app/domain/recovery/outage_holds.py C
apps/api/app/evaluation/guard/ C
apps/api/benchmarks/guard/ C
apps/api/app/integrations/razorpay/downtimes.py C
apps/api/app/services/abandoned_checkout_service.py C
apps/api/app/services/assigned_purchases.py C
apps/api/app/services/collect_guard_service.py C
apps/api/app/services/commercial_measurement_service.py C
apps/api/app/services/evaluation_service.py C
apps/api/app/services/guard_query_store.py C
apps/api/app/services/guard_runtime.py C
apps/api/app/services/incident_* C
apps/api/app/services/learning_activation.py C
apps/api/app/services/outage_* C
apps/api/app/services/outside_collection.py C
apps/api/app/services/payment_outage_notices.py C
apps/api/app/services/provider_downtime_* C
apps/api/app/services/recovery_incident_* C
apps/api/app/services/shadow_learning.py C
apps/api/app/api/guard_mcp.py C
apps/api/app/mcp_guard.py C
apps/api/app/api/routes/collect_guard.py C
apps/api/app/api/routes/evaluations.py C
apps/api/app/api/routes/recovery_incidents.py C
apps/api/app/api/routes/recovery_intelligence.py C
apps/api/app/api/routes/recovery_outages.py C
apps/api/app/api/routes/two_futures.py C
apps/api/app/workers/incident_detection_worker.py C
apps/api/studies/ C
apps/api/studies/test_mode_run/ L
apps/api/spikes/ L
apps/api/app/integrations/resend/ D
apps/api/app/integrations/shop_messages.py D
apps/api/app/domain/promises/ D
apps/api/app/domain/recovery/contact_hours.py D
apps/api/app/domain/recovery/contact_permission.py D
apps/api/app/domain/recovery/reminder.py D
apps/api/app/domain/recovery/shop_letters.py D
apps/api/app/domain/recovery/shop_messages.py D
apps/api/app/services/approval_notice_* D
apps/api/app/services/awaited_readings.py D
apps/api/app/services/blind_messages.py D
apps/api/app/services/contact_permission_service.py D
apps/api/app/services/customer_message_limits.py D
apps/api/app/services/customer_message_service.py D
apps/api/app/services/message_decision_service.py D
apps/api/app/services/message_link_store.py D
apps/api/app/services/message_question.py D
apps/api/app/services/noticed_stop_service.py D
apps/api/app/services/page_sentences.py D
apps/api/app/services/payment_promise_* D
apps/api/app/services/possible_stop_hold.py D
apps/api/app/services/promise_runtime.py D
apps/api/app/services/recovery_message_* D
apps/api/app/services/recovery_reminder_service.py D
apps/api/app/services/shop_letter_service.py D
apps/api/app/services/shop_order_numbers.py D
apps/api/app/api/routes/approval_notices.py D
apps/api/app/api/routes/customer_messages.py D
apps/api/app/api/routes/promises.py D
apps/api/app/api/routes/shop_letters.py D
apps/api/app/workers/customer_message_worker.py D
apps/api/app/workers/recovery_message_worker.py D
apps/web/ F
.github/ I
compose.yaml I
compose.app.yaml I
compose.demo.yaml I
apps/api/Dockerfile I
apps/api/Dockerfile.dockerignore I
apps/web/Dockerfile I
apps/web/Dockerfile.dockerignore I
apps/sample-shop/Dockerfile I
apps/api/app/workers/all_workers.py I
demo/ I
ops/ I
scripts/ I
docs/ A
docs/operations/ I
docs/product/execution/log-B.md B
docs/product/execution/log-C.md C
docs/product/execution/log-D.md D
docs/product/execution/log-F.md F
docs/product/execution/log-I.md I
docs/product/execution/log-L.md L
docs/product/execution/log-V.md V
apps/api/app/domain/customer_messages/baseline.py B
```

- **Read by everybody, changed by nobody without the owner:** `docs/INVARIANTS.md`, everything under `docs/product/research/`, the protected sets, `app/simulation/` outside `commercial/`, the branch `stage2/recovery-benchmark` at `8dc10c3`, the clone at `7d96f44`.
- `baseline.py` of the messages: its content is part of a saved comparison. B changes it only together with a new run of that comparison (T-197).
- **Borrowing:** the borrower asks in the tracker row of the package ("borrows `pay-page.tsx` from F"), the owner of the file does not touch it until the merge. Already known: A borrows `razorpay-checkout.ts` and `pay-page.tsx` for W4.3, and `operator-proxy.ts` for W1.5. B borrows `recovery_decision_service.py` for W3.6: reasons only, never the choice; A reads the change.
- `tests/seconds_of_test_files.json`, `tests/test_claim_links.py`: everybody adds lines; on a conflict both stay.
- **Shared between sessions, changed only by a contract:** `docs/contracts.md`, `db/models/`, `domain/recovery/contracts.py`, the answers of the API, names of events.

## Numbers

So that two sessions never take the same one. A number that is not used stays free.

| Session | DEC | Tracker T |
| --- | --- | --- |
| A | 320 to 349 | 220 to 249 |
| B | 350 to 364 | 250 to 264 |
| C | 365 to 379 | 265 to 279 |
| D | 380 to 394 | 280 to 294 |
| F, I, V, Local | 395 to 419, five each in this order, then ask A | 295 to 319, in the same way |

A session writes a proposed row for the register or the decisions into its own log. A copies it in when the pull request is joined. New requirement IDs are given by A only.

## How sessions talk

1. **In writing, in the repository.** Tracker row, log, pull request. A chat message is a hint, no record.
2. A question to another session names package, file, and what is needed by when. Work goes on with the next package meanwhile.
3. A message of another session is information. It is no approval. Only the owner approves.
4. If two sessions disagree about a contract, A decides; about safety, `docs/INVARIANTS.md` decides; about money rules, the owner.

## When a session asks the owner, and when not

**Not:** the next package in its list, how something is built, a test, a branch, a push, a draft pull request, a correction inside its files.
**Yes:** a merge; anything under "Always its own yes" in the roadmap; an invariant; a requirement that cannot be met; a file of somebody else who does not answer; results that speak against the plan. Questions are collected, with a recommendation, and asked together.

## Git

- One branch for one package or one clear part of it, for example `claude/w1-1-disputes`. The pull request names base commit, needs, requirement IDs, files, and "For session A".
- Commit small, push after every finished step, at the latest before a long test run or a pause. Nothing valuable lives only in a temporary place.
- Several branches at once: one `git worktree` each, with its own PostgreSQL database and Redis number.
- Before joining: newest `main` comes in with a normal merge; conflicts keep both sides; the checks run again on the result.
- Dependent pull requests are joined one at a time; after each, `main` is checked. Nobody merges except the owner.
- **Never:** force push, rebase of shared work, squash, deleting a branch, an empty commit to start CI, a test that is skipped to get green.

## If a session breaks off

After an interruption, a summary of the chat or a new machine, in this order:

1. `git fetch`; look at `main`, at the open pull requests, and at branches with the package's number.
2. Read `AGENTS.md`, `TRACKER.md`, the own log, then the package in the roadmap.
3. `git status` and `git worktree list`: is there work that is not pushed? Commit it as "work in progress" on its own branch and push it, before anything else.
4. Compare the tracker with the repository. **The repository is right;** correct the row.
5. Run the tests of the package. Go on at "Next".

Lost work that was never pushed is written into the log as lost. It is not rebuilt from memory and called tested.

## Handoff

Goes to the end of the own log after each package, and into the pull request.

```
Package and state:
Branch, last commit, pull request, CI run:
Base commit of main:
What works now, and how that was checked (kind of evidence):
What does not work, or was not checked:
Switches and their defaults:
Tables and contracts that others can use:
New decisions, defects, requirements (own numbers):
Files borrowed or given back:
Waits for:
Next step, exact enough for somebody who knows nothing:
```
