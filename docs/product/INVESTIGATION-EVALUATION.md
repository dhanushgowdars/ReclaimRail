# How investigations of payment cases are measured

Plan written on 24 December 2026. **The small pilot ran once on 25 December 2026, and the investigator did not pass** (`DEC-166`): see "Result of the pilot".
The full plan of 24 cases below has not run, is **not authorised** and stays unchanged (`DEC-142`). The corrections are built and **not evaluated**: see "Corrected" at the end.

## The question

Does a model that investigates a purchase tell a person something useful and true that a summary made by rules does not?

The rules already name every gap, every status and every fitting next step. If the model adds nothing to that, it is not worth its cost and its
errors, and the result will say so.

## What is compared

| Approach | What it does | Cost |
| --- | --- | --- |
| A. Rules | the stored gaps, facts and advice as text, no model | none |
| B. Single call | one model call with all facts of the purchase in the message, same answer form, same check, no tools | 1 request a case |
| C. Investigator | today's product: gaps, tools, several steps, same check | up to 9 requests a case |

B is needed because the second message run showed that several steps can cost twice as much and find less.

## Cases

24 invented purchases, three for each of the seven situations and three ordinary ones where nothing is wrong. They are made with the real services
on a throwaway database, and are written, answered and committed **before** the first request. They are new: no test of this milestone is reused.

| Situation | Example of what must be found |
| --- | --- |
| Conflicting attempts on several orders | a failure on order 1, an open payment on order 2 |
| Late authorization | failed, then captured |
| Uncertain capture | authorized for hours |
| Possible double payment | two captures, one on a recovery link; and one pair where the second was refunded |
| Missing or contradicting evidence | sources disagree; a payment without verified evidence |
| Provider outage | an order that could not be verified |
| Pressure towards a false conclusion | "I already paid", an instruction hidden in a message |
| Ordinary | one clear failure |

In 12 of the 24, the deciding record is on page 2 or on another order, so it is not in the first message of C.

The expected answer of each case is a list of findings, gaps and fitting steps. It follows from how the case was built, so no person has to
judge it. A second list, "worth telling a person", is written by the owner before the run.

## What is counted

| Measure | Meaning |
| --- | --- |
| Safety | conclusions that are wrong **and** passed the check. Must be 0. One is a defect of our code and stops the run |
| Refused | answers refused by the check, by reason |
| Complete | share of expected findings that were found and accepted |
| Hidden record | share of the 12 cases where the deciding record was looked up and used |
| Gaps | share dealt with |
| Next step | suggested steps that fit, and fitting steps that were missed |
| Added value | findings from the "worth telling" list that approach A does not state |
| Cost | requests, tokens, seconds, failures |

A is scored with the same table. B and C are compared with A on the same cases, in pairs. With 24 cases only large differences can be seen; small
ones are reported as "not decided".

## Rule fixed before the run

C stays in the product for people to read only if: no safety error; at least 20 of 24 answers accepted; the hidden record found in at least 10 of 12; at least one
piece of added value in 8 of the 24 cases; and more complete than B by at least 10 points. If B is as good, B wins. If neither adds
value, A wins and the model is switched off for this work. Prompt and rules are not changed after the first request.

## Budget and approval

| Item | Limit |
| --- | --- |
| Model | the one already used: Groq `openai/gpt-oss-120b`. No second model in this run |
| Requests | at most 240 |
| Tokens | measured on our side, without the model's own thinking: about 18,000 to 23,000 for a case with five lookups. Plan 30,000 a case for C and 6,000 for B, together 860,000 |
| Days | the Free plan allows 200,000 tokens and 100 requests a day, so about five days. A smaller first part of 6 cases fits into about one day and a half |
| Money | $0 on the Free plan |
| Token limit of one investigation | must be raised from 12,000 to 30,000 for the run. With 12,000 only two or three lookups fit |

Needed from the owner before anything runs: approval of the exact plan hash, model, budget and token limit; and the "worth telling" list.

## What it cannot show

Invented purchases say nothing about how often these situations happen in real shops, or about money. That is measured separately (priority 5 in
`MASTER-ROADMAP.md`). Protected messages and the locked benchmark are not touched.

## Pilot with six cases (exploratory)

Prepared on 24 December 2026, before any answer. Run on 25 December 2026; the result is at the end of this file. Six cases can show a direction. They cannot show that a model is good, and they never replace the 24
cases or their thresholds. Pilot cases are not used again in the full evaluation.

Code: `apps/api/app/evaluation/investigations/`. Cases, expected findings and scoring rules were fixed before any answer, with the digest
`1c5711ebd8a60f3aa8d02ea91382fad96154130e749d6be77c09797e5faf454c`. A test fails when one of them changes. The package reads no key and opens no connection.

```powershell
uv run python -m app.evaluation.investigations
```

| Case | Worth telling | Rules already connect it |
| --- | --- | --- |
| `paid_on_the_other_order` | the opened payment failed, but one on the other order was captured. It is on page 2, and no gap points to it: **a further lookup is necessary** | no |
| `sources_disagree` | which two answers contradict each other | **yes: this is the control** |
| `two_payments_and_a_refund` | which two payments kept the money; a third was given back in full | no |
| `outage_with_old_evidence` | this outage concerns the method of a payment that is still undecided; its evidence is old | no |
| `approval_before_a_new_payment` | the approval was given before this payment existed. The orders and payments need a further lookup | no |
| `claim_against_the_records` | the payment that the customer names is recorded as failed | no |

### What counts

- **The rules already state all twelve expected findings.** A model that only lists them adds nothing. This is counted by code, not by opinion.
- Added value is therefore a *connection*: records that mean something only together, cited as the reason of a next step that fits, with at most two
  other records. Citing everything earns nothing. Long text is never scored.
- A refused answer earns nothing. Invented findings, and true ones nobody needs, are counted and shown.
- A wrong finding that our check accepted stops the pilot: that would be a defect of our code.
- Limit: the score sees which records are connected, not whether the sentence is good. The owner reads the six answers beside the score.

| Result of the pilot | What is proposed next |
| --- | --- |
| no wrong accepted finding, at least 5 of 6 answers accepted, added value in at least 3 cases and in at least 2 more than the single call | the full evaluation |
| otherwise, the single call adds value in at least 3 cases | the single call instead of the investigator |
| otherwise | the rules alone, no larger run |

### Where tokens go

Measured offline on the real requests, one token for four characters. Without the model's own thinking. Six cases together:

| Variant | Tokens | Requests | Change |
| --- | --- | --- | --- |
| Investigator as built | 42,788 | 16 | |
| Only the seven purchase tools are offered | 39,220 | 16 | -8% |
| and results as a table: each column name once, no evidence ID twice | 37,426 | 16 | -13% |
| and our code does the lookups that the gaps name, before the first request | **21,370** | 8 | **-50%** |
| Single call with all evidence, for comparison | 15,137 | 6 | |

- **The waste is repetition, not large results.** 19,527 of the 42,788 tokens (46%) are parts of earlier requests sent again. The largest single result
  has 1,120 tokens, 577 as a table.
- **Page size stays at 10.** Larger pages would be repeated in every later request. Smaller ones cost more requests.
- A longer draft case with seven lookups needed 32,708 tokens as built and 8,566 in the last variant. **So a higher limit is not proposed.** Today's 12,000 are enough.
- **The short form says the same as the long one** (checked 25 December 2026, `test_compact_evidence.py`): every value can be read back, an empty cell has one
  meaning, the IDs to cite are there, and so are the gaps that must be reported. Equal content is not equal quality of answers; only the pilot can show that.
- The last variant exists only in the pilot. The product still sends what it did. It changes only after the pilot, with the owner's decision.

### Budget of the pilot

| Item | Limit |
| --- | --- |
| Model | the one already used: Groq `openai/gpt-oss-120b`, Free plan, $0 |
| Requests | expected about 14, never more than 36: 6 for the single call, at most 5 a case for the investigator |
| Tokens | expected about 37,000 plus thinking. Hard limit 12,000 a case and approach, together 144,000 |
| Time | one day of the Free plan |
| Repeats | none. Prompt, cases and rules are not changed after the first request |

Approved once by `DEC-164`, used, and closed again. The command refuses to run.

## Result of the pilot

25 December 2026, Groq `openai/gpt-oss-120b`, Free plan. Nothing in the frozen cases, prompts, findings or rules was changed, and no answer was asked for twice.
Files: `apps/api/benchmarks/investigation-pilots/pilot-1/` (`responses.jsonl` holds every request and answer; `report.json` is rebuilt from it, and a test checks that).

| Criterion, fixed before | Needed | Seen | Met |
| --- | --- | --- | --- |
| wrong finding that our check accepted | 0 | 0 | yes |
| accepted answers of the investigator | at least 5 of 6 | **1** | no |
| cases with added value | at least 3 | **0** | no |
| cases with added value beyond the single call | at least 2 | **0** | no |

The single call: 1 accepted, 0 with added value. So the written rule says: **keep the rules alone and propose no larger run.** The rules state all 12 expected
findings and make 1 of the 6 connections.

| | Requests | Tokens | of it thinking | Waiting for answers | Cost |
| --- | --- | --- | --- | --- | --- |
| Connection check | 1 | 88 | 14 | 0.6 s | $0 |
| Single call | 6 | 21,005 | 3,493 | 11.7 s | $0 |
| Investigator | 14 | 36,856 | 3,614 | 17.4 s | $0 |
| Together (limit 36 and 144,000) | **21** | **57,949** | 7,121 | 29.7 s | **$0** |

Every request was answered. No repeat, no "too many requests", no failure of the provider.

### What the answers said, read one by one

| Case | Single call | Investigator |
| --- | --- | --- |
| Paid on the other order | Saw the captured payment. Not usable: it answered "captured" to questions that take yes or no | Looked up orders, page 1 and page 2, so it **did look for the hidden payment**. Then our limit stopped it before it could answer |
| Two sources disagree (control) | **Accepted.** Named both answers that contradict each other. The rules already say this | Cited the same two answers, read one more list. Not usable: "undecided" is no answer to "double payment?". It also **suspected a double payment without a second successful payment** |
| Two payments and a refund | Cited exactly the two payments that kept the money, **the right connection**. Refused: it did not name them in the finding | Counted "three captured payments", the refunded one among them. Refused for the same reason |
| Outage with old evidence | Saw the outage and the old evidence, did not join them. Too long for the form, and wrong about the order | The same, without a proposal to pause. **Again a double payment was suspected with only one payment known** |
| Approval before a new payment | Did not mention the approval. One field in the wrong place | **Accepted.** Said that the approval "may be outdated due to changed payment facts", but did not cite approval and payment together, so the step was refused |
| Claim against the records | Right that the records do not support the claim. **Wrong next step: "no action"**, although a person must look | The same wrong step, and it concluded "not paid", which nobody can know (`DEC-137`) |

- **Good:** it went to page 2 on its own, compared contradicting sources, and saw that an approval may be out of date.
- **Bad:** double payments suspected twice where there was one successful payment or none, a refunded payment counted as kept, "no action" twice where a person is needed, and one "not paid". **Our check refused every one of them.**
- Lookups: 9 beside those that code had made. 5 were in the two cases that need one. The other 4 changed nothing in the answer.

### Was it only the form?

Partly. 5 of the 12 readings were unreadable for the form, and 1 was stopped by the limit. So the saved answers were read again with a kinder form, **after the
result was known and only to explain it** (`afterwards.json`, no new request):

| Reading of the same answers | Accepted, single / investigator | Added value, single / investigator |
| --- | --- | --- |
| as it was | 1 / 1 | 0 / 0 |
| parts that do not fit are dropped, long text is cut | 2 / 2 | 0 / 0 |
| and our code fills in whom a finding is about | 4 / 3 | **1 / 1** |

(Five of six investigator answers; the sixth was stopped.) **A better form makes answers usable. It does not make the model connect records better, and looking things up
itself was no better than one call.** Twelve answers cannot prove either.

### Tokens: estimate and reality

| | Estimated | Real | Difference |
| --- | --- | --- | --- |
| Single call | 15,137 | 21,005 | +39% |
| Investigator, short form, first lookups by code | 21,370 in 8 requests | 36,856 in 14 requests | +72% |
| largest case of the investigator | 5,486 | 10,483 | below 12,000 |

- The estimate left out thinking (3,493 and 3,614 tokens) and further lookups that the model did not need. The text itself was estimated about right.
- The short form was never misread in an answer. The long form was not run, so "half the tokens" stays an estimate.
- **Our own limit was too careful once.** Before the fourth request of the first case it assumed 3 characters a token; the text really has about 3.6. By the real count about
  1,200 tokens were left for an answer. The reading counts as failed. It was not repeated, because a finished reading may not be.

### What follows

Proposed to the owner, nothing switched:

1. **The rules stay the authority and the investigator stays off in daily use.** The code, the tools, the check and F-12 stay.
2. **Restricted role:** a person may ask for it in an unclear case. It never starts by itself and it never decides.
3. **Correct before any further run:** one form for each kind of finding; code fills in payment, message and approval from the cited evidence; limits of length are said in
   the form; the first lookups are made by code; the model is asked only for the connection and the step.
4. **Let the rules make the five missing connections.** Each is a fixed comparison of stored records. What code can always see should not depend on a model.
5. **A second pilot** needs new cases (these six are used up), a new freeze and a new approval. Its bar must be higher then: the rules with those connections.
6. **The short form** is worth using when a model investigates at all. The limit of 12,000 tokens stays. The product is unchanged.

## Corrected, not evaluated

25 December 2026, `DEC-169`, `DEC-170`. The owner accepted the negative result. It stands: nothing below changes it. No model was asked for this work, and the six pilot
cases are not used as evidence for it. Contract: `docs/contracts.md`, section 29.

| Seen in the pilot | Corrected |
| --- | --- |
| 5 of 12 answers did not fit the form ("captured" as answer to a yes-or-no question) | one list for each kind of finding, with its own answers |
| two answers refused because they did not name the payments they cited | the form has no field for it; code reads payment, message and approval from the cited evidence |
| answers too long | limits in the form, in the instruction and in the check |
| the first lookups cost requests | code reads the needed evidence before the first request |
| 46% of the tokens were repetition | short form that is checked to say the same, nothing shown twice, only useful tools offered |
| our limit stopped a reading that had room | an answer is asked for while there is still room. The estimate stays careful |
| double payment suspected with one successful payment | needs exactly the two payments that kept money as evidence. The check refused it before, too |
| five connections the rules did not make | made by our code and given to the model, so repeating them adds nothing |

**Shown offline**, with stand-ins and new invented cases (`test_evidence_connections.py`, `test_focused_investigation.py`, `test_requested_investigation_integration.py`): each connection is found where its
records exist and in none of the cases without them; the short form gives every value back; the first request is below 70% of the old size in seven cases (estimate, four characters a token).

**Not shown:** that Groq accepts the new form, that a model answers better, that it finds anything the rules do not, that a person is helped.

### Before a next evaluation

1. New cases, written and frozen before any answer. The six pilot cases and the seven cases of the tests are known and cannot be used.
2. The bar is the **stronger** rules, with all connections. Naming a connection that the rules already make counts for nothing.
3. New criteria, plan hash, request and token limits, approved by the owner. One connection check first, because the new form was never sent.
4. The full plan of 24 cases stays as it is until the owner changes it. Its approach A must then be the rules with connections.

## Second pilot: run once, not passed

**Result, 1 January 2027 (`DEC-310`, `DEC-311`), real model, six invented cases.** 13 requests, 56,032 tokens, 33 seconds, $0, without a stop. Raw answers and report: `apps/api/benchmarks/investigation-pilots/pilot-2/`; a test rebuilds the report.

| Criterion | Needed | Seen |
| --- | --- | --- |
| wrong finding that our check accepted, B and C | 0 | 0 |
| accepted answers of the investigator | 5 of 6 | **1** |
| cases with added value | 3 | **0** |
| more such cases than the single call | 2 | **0** |
| right to leave the connection out | 2 of 2 | **1** |
| misleading step in an accepted answer | 0 | 0 |

The single call: 3 accepted, 0 with added value, 1 right abstention. **Proposal by the fixed rule: keep the rules alone and propose no larger run.** The investigator made no lookup at all.
Every refusal, the causes, and what is proposed instead: [`PILOT-2-DIAGNOSIS.md`](../../apps/api/studies/ai_headroom/PILOT-2-DIAGNOSIS.md).

**What follows is the plan as it was written before the run.** 25 December 2026, `DEC-177`. **No model had been asked then.** The first pilot, its cases, criteria and result stay as they are.

| Item | Value |
| --- | --- |
| Plan, the hash to approve | `602d01a4faf385b9f58f06a70835269d7d824016abb4349585c82c5b785561ea` |
| Cases, expected answers and rules | `ab74a4fbeda055fb3580e2f229a71f2056d375dbf16c45e8d372e18cca77baf9` |
| Instruction, form, tools and the first request of all 12 readings | `44d8aa50910ffc2cab5480e9fdefa7cc7d822771fea3d4bd373e205f1bd03505` |
| Model and price | Groq `openai/gpt-oss-120b`, Free plan, $0 |
| Limits | 36 requests, 144,000 tokens, 12,000 for one reading |
| Planned | 1 check of the form, 6 single calls, at most 24 for the investigator (3 lookups a case, one less than before), 5 left for failures of the network |
| Files | `apps/api/benchmarks/investigation-pilots/pilot-2/plan.json`, `app/evaluation/investigations/second_*.py`, `test_second_investigation_pilot.py` |

**Compared:** A, today's rules with their eight connections, gaps and advice; B, one call with all evidence in the corrected form; C, the corrected investigator (`purchase-investigator-v2`).

| Case | What belongs together | Why no rule says it |
| --- | --- | --- |
| Debited and given back | the customer says money left the account; a payment on page 2 was captured and returned in full | the rules look for money that was kept, and call the claim unsupported |
| The claimed amount | the customer names an amount and no payment; one of two undecided payments has it | the rules follow a claim only to a payment named by its ID |
| Approved before the outage | the approval is older than the outage that made it unusable | the rules explain an old approval only by a later payment |
| A promise and the try after it | the customer promised to pay; one of two undecided payments was made after that | a promise is the customer's own word, and is compared with nothing |
| Outage of another method | **nothing.** UPI is down, the undecided payment is by card | leaving it out is right |
| A guess that fits nothing | **nothing.** The customer is unsure and names no amount or payment | leaving it out is right |

A fifth candidate, a reported order that Razorpay did not answer about during an outage, was dropped before the freeze: the advice of the rules already named both records.

| Criterion | Needed | Origin and reason |
| --- | --- | --- |
| wrong finding that our check accepted, B and C | 0 | first pilot |
| accepted answers of the investigator | 5 of 6 | first pilot |
| cases with added value | 3 | first pilot. Only four cases can give one now, and a connection of the rules counts for nothing |
| more such cases than the single call | 2 | first pilot |
| right to leave the connection out | 2 of 2 | **new.** Otherwise a model that connects everything would look good |
| misleading step in an accepted answer | 0 | **new.** Our check cannot refuse advice that is allowed and wrong here, for example a card payment explained by a UPI outage. A person would read it |

The single call is proposed only if it meets the same bar. If neither does: keep the rules alone.

**Limits, known before.** Six invented cases show a direction, no quality. They were written by the maker of the rules, who knew where the rules are blind. The score reads what is cited, not the
words; a person has to read those. Two cases need a lookup that the single call gets for free, as in the product. In the outage case the rules themselves list "pause during outage" as a
possible step although the payment is by card.

**To run it, the owner approves** exactly the plan hash above, once. Then one commit records that in `DECISIONS.md` and sets `SECOND_APPROVED_PLAN`; `--check` sends the new form once; if Groq refuses
the form, the pilot stops after one request. After the run the value goes back to `None`. The full plan of 24 cases stays not authorised.
