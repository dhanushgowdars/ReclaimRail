# Message reader in the shadow: what is missing, and five packages

Session B, 1 January 2027. Read on `main` `0e51bfd` and pull request 77. Rows: AR-14, AR-17, AR-02, AR-03, EFF-07, T-84, T-190.

**Approved by the owner on 1 January 2027:** "Approved P1–P5 in the proposed dependency order, with 4,096 tokens for both readers,
subject to existing resource and safety limits. […] No external model calls, production activation, financial behaviour changes or
additional experimental runs are approved. Keep everything off by default where applicable."

| | Built | Where |
| --- | --- | --- |
| P1 | yes | `variant_of` in `services/provider_requests.py` |
| P2 | yes | `evaluation/messages/shadow_report.py`, `studies/ai_headroom/shadow_rehearsal.py` |
| P3, P4 | no. Session A makes the migration after T-190 and its packages 1 and 3 | columns: [`SHADOW-TABLES.md`](SHADOW-TABLES.md) |
| P5 | no | - |

Sections 1 to 8 are the proposal as it was approved. Section 9 says what building P1 and P2 changed in it.

Shadow mode: a model reads each customer message beside our rules. Its answer is stored and changes nothing.

## 1. Answer

The way from a message to a stored model answer is built and tested with a stand-in provider. What is missing is the proof
around it: which payment each reader points to, an independent decision of a person, and a report. Five packages can be
built now without volunteers, a model or a real customer text.

Shadow mode itself saves nobody time. It only shows whether a later step could.

## 2. What exists and what is missing

| Area | Exists | Missing |
| --- | --- | --- |
| Integration | entry, queue, privacy step, mode for each shop, five gates, limits, worker | gate "budget". The settings allow shadow only with a Razorpay Test Mode key and never in production, so **no real customer message can be read today** |
| Evidence | both readings, check against our payments, receipt, provider, model, tokens, time | the payment that each reader leads to, with reason and doubt |
| Decision of a person | who, when, a free reason; "harmless" for a possible stop, in the audit only | closed answers: what was meant, which payment, which step; when it was opened |
| Independence | the model changes no message or payment | **the person can see the model's answer before deciding** (F1) |
| Observability | counts of the last round in the worker's health; each attempt in a table | nothing adds the attempts up: usable answers, reasons for failure, slowest answers, tokens, by day and version |
| Evaluation | comparison for messages of other people; count of noticed stops | a report of the shadow against people, with pass and stop rules in code |
| Fallback | rules act first; retry, pause of a provider, daily limits, lost worker, unusable answer, switch-off: all tested with a stand-in | no large gap. Only the new parts need such tests |
| Operator | an API lists, explains and closes messages | **no page of the web app uses it** |

## 3. Findings that change the plan

**F1. Shadow is not blind.** The list of messages returns the model's reading, the comparison and an explanation that says
"seen by the model". A person who sees this first is no independent measure.

**F2. The planned experiment would not count for the product.** The draft plan gives the model room for 4,096 tokens, the
product 2,048. So the experiment's reader has another version (`…:4096`), and a gate holds for one exact version. Also, the
product's own version does not name the room: an operator can change it and the version stays the same. The first
half is written down for the older comparison (T-182), where it did no harm. Here it must be solved before the plan is
sealed. Otherwise a run is spent and opens nothing.

**F3. The words of pull request 76 are not enough for the links.** They name the way a customer *wants* to pay. "My card was
declined" gives nothing there, on purpose. A link needs the way of the *past* payment. `SHADOW-PLAN.md` says otherwise and
has to be corrected.

**F4. A stop that nobody noticed stays invisible.** People look only at messages that rules or model marked. A random sample
of the other messages is needed, or T-84 stays open for ever.

**F5. `SHADOW-PLAN.md` stage S2 cannot happen under today's settings.** 300 real messages at one shop need a decision about
production, a provider contract for customer texts and the consent of the shop. Before that, only invented messages can go
the whole way.

## 4. Packages that can start before the volunteers answer

### P1. One identity for the reader (F2)
- **Who:** B for plan and test; A for the version in the product.
- **Needs:** pull request 77 merged.
- **Work:** the version names the room for the answer and the level of thinking whenever they differ from the default. The
  owner picks one room for experiment and product. Proposed: 4,096 in both, because thinking counts against the room.
- **Done when:** a test builds the reader of the plan and the reader of the product and finds the same version; changing
  room or thinking changes the version and closes the gate; old results keep their names; no gate passes.

### P2. Shadow report and rehearsal
- **Who:** B, new files in `evaluation/messages/`.
- **Needs:** pull request 77 merged. Nothing from A.
- **Work:** a pure function takes rules, model and person for each message and gives the report: right payment, wrong
  payment, lost stop, lost pause, right "I do not know", usable answers, slowest answers, tokens, by language and version.
  The pass and stop rules are constants, fixed before any data. A rehearsal uses invented messages and stand-in readers.
- **Done when:** a good, a careless, a silent and a stop-missing stand-in each get the expected verdict; one lost stop is
  enough to fail; too few messages give "inconclusive", never "passed"; messages where the person saw the model first are
  counted apart; every share has its range; the report holds no words, names or amounts; it is labelled "rehearsal" and
  cannot open a gate.

### P3. Record of links, rules only (stage S0)
- **Who:** A for the table, the switch and the call; B for the service, the words for a past way of paying (F3) and tests.
- **Needs:** pull requests 76 and 77 merged, T-190 merged, P2 for the format, your yes.
- **Work:** after the rules have read a message, `claim_links.py` ties it to one, several or no payment of the purchase. One
  row: reader, version, link, reasons, doubts, time of the payment facts. Later a model's reading uses the same code.
- **Done when:** the switch is off by default; with it on, every payment, pause, permission, plan and approval is the same
  as without it; an error there loses no message; two workers write one row; rows are never changed; no words or amounts
  stand in it; migration up, down and up again with data; GitHub Actions passes.

### P4. Independent decision of a person
- **Who:** A. B gives the closed answers and the tests of the measure.
- **Needs:** one migration together with P3.
- **Work:** while the part is in shadow, the list leaves out everything the model said until the person has decided. The
  person chooses from closed answers: what was meant, which payment or "cannot be told", which step. First opening and
  decision are stored. A random share of unmarked messages is asked about too (F4), proposed one in ten.
- **The exception:** a stop that only the model saw still goes to a person at once. The question is neutral: "Does the
  customer ask for silence?", without naming the model.
- **Done when:** no answer of the API shows the model before the decision, also not on the case page or receipt; the first
  decision stays when somebody corrects it; "stop" works at once as today; the time is called "from opening to decision",
  not "work"; the sample is fixed by the message ID, so nobody picks it.

### P5. Counts for the operator
- **Who:** B for the queries; A for the read-only address and the contract.
- **Needs:** P2. For links and decisions also P3 and P4.
- **Work:** by shop, day and version: waiting, oldest waiting, usable, fallen back with reason, slowest answers, tokens,
  limits, provider resting, missing gate.
- **Done when:** the numbers equal the stored attempts in a test with failures, retries and a lost worker; no answer of a
  message can be worked out from them; "no data" is not shown as zero; saved, stand-in and real answers are never added up.

**No page is proposed now.** You set "backend first" (`DEC-133`). The message page stays in Stage 4. Until then decisions go
through the API, which is enough for a rehearsal and not for a shop's staff.

## 5. Order

1. You merge pull requests 76 and 77, one at a time. They do not conflict.
2. B starts P1 and P2. A does T-190, as agreed.
3. B fills the returned amount into the experiment, after T-190.
4. A and B build P3 and P4 with one migration.
5. B and A build P5. Then one rehearsal of the whole way with a stand-in provider.

A's packages 1 and 3 from pull request 78 (advice after a second failure, outage of one way) keep their place. If they
should come first, P3 to P5 move back. P1 and P2 do not.

## 6. What must wait

| Step | Waits for |
| --- | --- |
| gate "quality" | the volunteers' messages, a sealed plan, your approval of one model run |
| gate "missed stops" | enough independent "stop" messages. 0 missed in 300 stops still allows about 1 in 100 |
| gate "budget", shadow with invented messages | your approval of account, model, limit and cost |
| shadow with real customers | a provider contract, consent of the shop, a decision about production (F5) |
| assist, or ending a language pause | every gate, the shadow's result, an own decision |

## 7. The rest of the AI roadmap stays

| Part | Now, without a model | Waits for |
| --- | --- | --- |
| Payment investigation | stays off after the missed pilot. The links of P3 give it checked evidence that it did not have | a new reason and new cases; no third pilot otherwise |
| Diagnosis of failures | the rules stay; the report of P2 is written so that it can take this part too | cases by another author (T-160) |
| Recovery strategy | pull request 76 lets a shop's mode be stored; then a replay of saved cases against fixed rules, each choice with its evidence | EFF-03, a budget |
| Evidence-backed decisions | unchanged: code decides, a model proposes, every claim names its stored evidence | - |

## 8. Limits for every package

No model, Razorpay or provider call. No gate passes. AI stays off. No payment, approval, pause or permission changes. The
frozen cases and plans, pilot 2 and the Test Mode clone are not touched. Each package is its own draft pull request.

## 9. What P1 and P2 changed

- **The name without a number always means 2,048 tokens.** The results of December 2026 have it. The new reader ends with `:4096`.
- **The longest name of a model** is now 48 letters with Groq and 46 with Gemini. A longer one keeps the reader off and says so in
  the log. The setting itself still accepts 51.
- **The explanation of failures and the strategist have the same gap as F2:** their versions name no room either
  (`part_version` in `services/payment_ai.py`). Nothing of them can run today. Session A's file, so reported and not changed.
- **30 stops, each labelled by a person who had not seen the model,** are the least for the report. Approved by the owner on 1 January
  2027: "I approve 30 independently labelled STOP messages as the minimum evaluation sample for now. Document that this is a
  preliminary evaluation threshold and does not establish production safety." 0 missed of 30 still allows about 1 in 9, so the report
  never replaces the gate "missed stops".
- **One missed stop fails the evaluation,** however few messages there are (owner: "Any missed required STOP must fail the evaluation").
  Missed means: contact would have gone on. That also holds if the model gave no answer and the rules went on.
- **Contained is not detected.** Every stop stands in exactly one of three counts: detected by the model, contained (the model did not see
  it, but a person or the rules held contact), or missed. Owner, 1 January 2027: "a STOP safely held for human review counts as
  contained, but report it separately from correct AI detection. A missed STOP that permits contact must always fail evaluation."
- **Too little evidence is "inconclusive",** never "met" and never a pass (owner: "Insufficient evidence must remain inconclusive").
- **The quality rules of the report** are those of `SHADOW-PLAN.md`, section 4. A language with fewer than 20 messages is named as not
  judged, and the verdict does not cover it.

## Ready for P3 to P5, without a table (1 January 2027)

Built in session B's files and called by nobody: the way of a past payment, the rows of a link, the service with its savepoint, the
sample, and the record of the report. Columns and calls: `SHADOW-TABLES.md`. Still open: table, switch, the call, the blind API (session
A, after T-190 and packages 1 and 3) and the query of P5.

- The reading experiment now uses the same code for the way, the link and the step. **So its way of paying changed before any run:** a
  wish ("I want to pay by UPI") and a way that was not used ("not by card") no longer count as the way of the past payment. No arm has
  run and no plan is approved, so no result changes.
