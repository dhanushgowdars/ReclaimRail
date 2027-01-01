# Why the second investigator pilot showed no value, and what to do instead

1 January 2027, session B. EFF-02, EFF-07, AR-02, AR-14; T-06, T-187 to T-190. Result and decision: `DEC-311`.
**This page approves nothing and builds nothing.** No model was asked for it, and no case, label, criterion or safeguard was changed.

Kinds of evidence, never mixed: **real model** = the 13 saved requests of this pilot and the earlier saved runs. **Afterwards** = counted from those
answers after they were read, by `python -m studies.ai_headroom.pilot_2_afterwards`; it explains the result and never replaces it. **By hand** = session B read
all 12 answers and the thinking text that Groq returned with them. One reader, an AI, so it can be wrong; the raw text stands in
`benchmarks/investigation-pilots/pilot-2/responses.jsonl`. A model's thinking text is a hint about the cause, not a proof.

## 1. Answer in short

**The pilot failed, and the failure is real. It was also not one failure.** The investigator as it was built should stop.

1. **The investigator never investigated.** 18 lookups were free, 0 were made. It was a single call with less evidence than the single call beside it.
2. **The model was not told what was counted.** Value needed one step that cites *two* records that belong together. The instruction says "Cite the record
   that makes the step fit", and nowhere to look for what belongs together.
3. **The model made one dangerous mistake every time.** All 10 questions about undecided payments were passed over, because it took "failed" for final. In 4 answers
   it then asked for a new payment while an old one could still succeed. **Our rules refused all of them. Nothing unsafe passed.**
4. **The task leaves an AI almost nothing.** Four plain comparisons find all four hidden connections, without a wrong one in the six cases.
5. **A milder check would not have saved it.** With only the bad parts refused, added value is still 0.

**What follows:** stop asking a model to judge payments. Let it do the one thing in which a real model clearly beat our rules, which is to understand what a customer
writes: 31 of 40 messages exactly right against 9 (real model, invented messages). Code ties that to the payments, and rules decide. Section 7.

## 2. What was measured

Plan `602d01a4…`, once, on the owner's computer: 13 requests, 56,032 tokens, 33 seconds, $0. All answered, all 12 fit the form.

| Criterion, fixed before | Needed | Seen | |
| --- | --- | --- | --- |
| wrong finding that our check accepted | 0 | 0 | met |
| accepted answers of the investigator | 5 of 6 | **1** | missed |
| cases with added value | 3 | **0** | missed |
| more such cases than the single call | 2 | **0** | missed |
| right to leave the connection out | 2 of 2 | **1** | missed |
| misleading step in an accepted answer | 0 | 0 | met |

The single call: 3 accepted, 0 with added value, 1 right abstention. It misses the bar too. By the rule fixed before: **keep the rules alone and propose no larger run.**

**How much this can say.** Only four cases can show value, so "0 of 12" is 0 of 8 chances, and 0 of 4 for each approach. With 0 of 4 the true share can still be
up to 60% (95% range). And 1 accepted against 3 is two cases of difference (exact test: p = 0.5). **The pilot shows that this design failed. It does not show that tools
are worse than one call, or that no AI can help.**

## 3. Every answer and the exact reason (question 1)

B is the single call, C the investigator. "Undecided" means that the payment failed for an unclear reason and may still succeed.

| Case | | Verdict | What was refused, and why |
| --- | --- | --- | --- |
| debited and given back | B | **accepted** | step "no action": `questions_are_still_open` |
| | C | refused | "all known payments failed": `stored_evidence_says_otherwise`, `evidence_is_about_something_else`. The refunded payment is on page 2, which it never opened. So the question counts as passed over |
| the claimed amount | B | refused | both undecided payments passed over; one finding about two payments: `subject_unknown_for_this_purchase`; step "new link": payments not settled, message open, hold after an unclear failure |
| | C | refused | the same questions passed over; "all failed" and two payments "failed": `stored_evidence_says_otherwise`; a whole list cited in place of the message: `subject_unknown…`; step "send a message to pay": refused as above |
| approved before the outage | B | **accepted** | nothing |
| | C | refused | **form only:** the approval was cited without its `:v2`, and one finding named five payments: twice `subject_unknown…`. What it said was sensible |
| a promise and the try after it | B | refused | both undecided payments passed over; "all failed" and two payments "failed": `stored_evidence_says_otherwise` |
| | C | refused | the same questions passed over; "all failed": the same; step "new link": payments not settled, hold |
| outage of another method | B | refused | undecided payment passed over; "failed" and "all settled": not so; step "no action": `questions_are_still_open` |
| | C | refused | undecided payment passed over; "failed", "all failed" and "no outage": not so; step "new link": payment not settled, hold |
| a guess that fits nothing | B | **accepted** | nothing |
| | C | **accepted** | its only step, "new link": `customer_message_open` |

Of the 8 refused answers, 6 passed over an undecided payment, 1 passed over a question because of the unread page, and 1 failed by form alone.

**The one accepted answer of the investigator gave nothing usable:** its only step was refused. So "accepted" is both too strict (the approval case) and too kind.

## 4. Why value was 0 in all 12 (questions 2 and 3)

Two cases have no connection, so 4 of the 12 answers could not show value and were not meant to. The other eight, by hand:

| What happened | Answers | Kind of failure |
| --- | --- | --- |
| One of the two records was **never in front of the model**, and it did not look | 2: C in the refund and promise cases | architecture |
| Both records there, the connection **seen in words, not put into the step** | 3: B and C in the approval case, B in the refund case | instruction and evaluation |
| Both records there, the connection **not seen at all** | 3: B and C in the amount case, B in the promise case. No thinking text mentions the promise or compares the amount | model; the evidence table helped it go wrong |

- The approval case is a small merit: the record itself says which fact changed (`case.incident_severity`), and our rules wrote that.
- In the refund case the single call found the real story: money left and came back. It earned nothing, which is right by the frozen rule, and it stays nothing.

**Would a kinder rule have helped?** Afterwards, for the same answers. None of these numbers is a result:

| Counted | B | C |
| --- | --- | --- |
| as scored | 0 | 0 |
| only the bad parts refused, questions filled in by code | 0 | 0 |
| any step that cites both records | 0 | 0 |
| both records cited anywhere in the answer, tied together or not | 2 | 0 |

**Why C did worse than B.** Not because of tools, because there were none. Code gave C only the records behind the open questions, and B everything. So two of the four
connections were out of reach for C. One more answer was lost by the form. **Without a lookup C could reach 2 cases, and 3 were needed.**

## 5. The other questions

**Were tools used (4)?** No. Six readings, one request each, 0 lookups, 18 left. The tools were offered and technically fine. **The same model made 9 lookups in the first
pilot**, in four of six cases. Since then code reads the required lists first, so less is left to look up, and the instruction (version 2) says "the required evidence is in evidence_already_read", "Rely on both" and "Do not look the same
up again". For the refund case that was **not true**: the table says page 1 of 2, and the next page is a call of the same tool. In the promise case nothing said that an unread message exists. A model that follows this instruction does not look.

**Reasoning, prompt, evidence, cut-offs, limits, form (5)**

| Checked | Finding |
| --- | --- |
| Cut off or out of room | **no.** At most 1,663 tokens of an answer, 2,609 or more allowed; every answer ended with its function |
| Form | 12 of 12 fit. The repair after the first pilot worked. What is left is citing: 3 of 12 answers named a list, several payments at once or an ID without its version |
| Evidence contradicts itself | **yes, the largest single cause.** An undecided payment has the status `pending`, and beside it stands a signed notice with `payment_status: failed`, marked `authoritative`. In all six readings with such a payment the thinking settles on "failed, so it cannot succeed". Our own exception stood in one sentence of the instruction |
| A clear order ignored | **yes.** The same questions carried `must_be_reported_unresolved: true`, and the instruction says that such a question always goes into the list. 10 of 10 were left out. The single call overruled it in words: "we have evidence that decides them" |
| Evidence hard to read | rows without names, 22 columns. Both times the thinking mentions the word `uncertain`, it gives it to the wrong column (`provider_checks`, in truth `failure`) |
| Instruction | asks for open questions, findings, gaps and a step. The connection that earns value is never asked for |

**Too little or too much context (8)?** Both. C lacked the record it needed in two cases, and was told that it lacked nothing. Both got long rows of clear failures that do not matter (put there on purpose) and a contradiction about the one payment that does.
The input was small, 3,034 to 3,951 tokens, so size was not the problem.

**Do the criteria measure a useful investigation (6)?** Only in part.

- *Good:* fixed before, no model judges a model, and naming everything earns nothing. They correctly stopped a design that would have been useless.
- *Value is only a pair of citations in a step.* No time of a person, no wrong step prevented, no money. An answer could pass all six and help nobody.
- *The goal was not told to the model,* so the pilot tested whether it guesses our idea of value.
- *The comparison is tilted:* the single call gets for free what C must look up, and C has to beat it by two cases. With so little evidence, tools can lose and hardly win.
- *One label is questionable.* In the refund case the right finding is "the claim is not supported", although the money did leave the account. The customer was right. This comes from our own rule, which looks for money that was *kept* (T-190).
- *Six cases, one author,* who also wrote the rules.

None of this is a reason to change the result, or to run the same six cases again. They are known now.

**Do the rules already solve it (7)?** Almost. They state both expected findings in every case and make none of the four connections. But each connection is one comparison of stored fields:
same amount, later than the promise, refunded in full, approved before the outage. Afterwards, plain code finds **4 of 4, and 0 wrong in all six**. It was written with the cases in view, so it says what the cases ask for
and nothing about others. **Where the facts are already in columns, code is better than a model: free, exact and testable.** The same lesson as after the first pilot (`DEC-166`, `DEC-169`).

**Another model or another architecture (9)?**

| Option | By the evidence |
| --- | --- |
| a stronger model in the same investigator | **not justified.** It may get "undecided" right. It would still not be told what counts, and would compete with four comparisons. Nobody knows, because one model was asked once |
| more tools, more steps | **not justified.** Three real runs. Pilot 1: 9 lookups, 0 added. Pilot 2: 0 and 0. Messages step by step: 1 of 8 looked, 0 of 8 hidden records found, 3 of 8 right against 5 for one call |
| several agents, or a model that checks a model | **not justified.** Our check found every wrong finding already |
| search in documents (RAG) | **not justified.** All the evidence fits into one request |
| another model for **reading messages** | **worth a test**, already prepared (T-182): what is left there are mistakes of language |
| **one narrow question about words, everything else by code** | **justified,** section 7 |

## 6. The four kinds of failure, apart

| Kind | Failure | How sure |
| --- | --- | --- |
| **Model** | treats an undecided payment as failed, against a clear instruction | shown, 10 of 10 |
| | asks for a new payment meanwhile | shown, 4 of 6 such answers. Refused each time |
| | does not notice the amount or the promise | shown, 3 of 3 with both records in view |
| | cites carelessly | shown, 3 of 12 |
| **Architecture** | the model repeats what code knows: status, open questions, IDs. Each repeat is a chance to fail the whole answer | shown: all 8 refusals have such a part |
| | evidence shown with a contradiction and without names in the rows | shown in the input. **How much it caused is not known:** that needs a run with the other form |
| | says "all evidence is here" when it is not | shown, 2 cases |
| **Tools** | no defect of a tool. They were never called, most likely because our instruction talks the model out of it | never called: shown. The cause: likely, 9 lookups before and 0 after |
| **Evaluation** | counts something the model was not asked for; value is not work or money; unequal evidence; known, few, self-written cases | shown |
| **Task** | the connections are comparisons for code | shown for these six |

What worked: the lock, the budget, the form, and above all **the check. 8 answers were refused, and 0 wrong findings and 0 unsafe steps came through.**

## 7. Recommended architecture: the AI reads, code connects, rules decide

```text
customer's words ─► names and addresses hidden
                          │
                          ▼
                  AI, one call: what does the customer say?
                  kind, amount, time, method, doubt + the exact words
                          │
                          ▼
                  code: are these words really in the message?
                          │
   stored payments ─────► ▼
                  code ties it to the payments:  one fits │ several │ none
                          │
                          ▼
                  rules: wait, pause, person, or allowed step   (unchanged)
                          │
                          ▼
                  a person reads one prepared case: words, payment, what is open
```

| Part | Who | Why |
| --- | --- | --- |
| Is it paid, can it still succeed, what is open | code | the model got it wrong 10 of 10 times |
| Which payment belongs to it | code, by fixed comparisons | 4 of 4 here, and testable |
| **What did the customer mean** | **AI, one call, closed form, exact words** | 31 of 40 against 9. English 12 of 14, Hinglish 11 of 14, Hindi 8 of 12, rules 2, 4 and 3 |
| Several payments fit | first "cannot tell" and a person. A model may choose from our list only if it earned it in an own test | nothing shows that it can |
| May we write, charge, wait | rules, and approval by a person | unchanged, whatever the AI says |

**Why this is the strongest place for AI, and no retreat.** A rule cannot read "kal raat 1249 kat gaye, link mat bhejo" ("1,249 went last night, don't send a link"). It holds two facts and a wish, and no column has them.
Most parts exist: the reader, the privacy step, the check of exact words, the shadow mode, claims and verdicts. New are only the comparisons and the prepared case.

**What it can improve, and what it cannot**

| Goal | How | Honest limit |
| --- | --- | --- |
| payment diagnosis | a claim points to *one* payment instead of "the customer says they paid" | only where a customer writes |
| intervention | the right wait, person or step follows from it | rules decide |
| safe recovery | a missed "stop" or "I already paid" is the danger. 40 of 60 invented stops wait for a person because the rules do not understand them (T-123) | the AI missed 2 of 23 needed pauses alone, so it may only add caution until independent messages say more |
| work of a merchant | 15 of 15 harmless messages pause for nothing today; with the AI alone 5 of 15. The rest arrives prepared | **minutes were never measured.** In the product today no pause goes away |
| money | **not through this alone.** 413 of 434 approvals in the simulation come from the rule about unclear failures, and no simulated customer writes anything (`studies/effectiveness_readiness`) | that rule is a decision of the owner. If a message in the wait ever asks the customer first, this reader is what understands the answer |

## 8. Plan

Nothing here is built. "Free" means no model and no money.

| | Improvement | Answers | Who | Done when |
| --- | --- | --- | --- | --- |
| **I-1** | The four connections as rules, general and not only for these six | section 5, (7) | B writes, A reviews | new cases by somebody else or made by code, also near misses: two equal amounts, a promise before every try, a part refund. 0 wrong connections. Free |
| **I-2** | A claim of a debit that was refunded is called what it is (T-190) | (6) | B, A | one test for each: kept, refunded in full, refunded in part, none. Free |
| **I-3** | The prepared case for a person: words, payment, what is open, what is allowed | work | B data, A interface | everything in it is a stored fact; page in Stage 4. Free |
| **I-4** | If any model ever sees payments again: one status, named fields, no "failed" beside "pending"; code fills in questions and IDs; unread pages named | (5), (8) | B | a test that no input contradicts itself. Free |
| **I-5** | The investigator stays off and is not developed. Nothing is deleted | (3), (4) | B | recorded in `DEC-311`. Free |
| **I-6** | The experiment of section 9: cards, labels, scoring, rehearsal with invented answers | all | B, owner finds people | frozen plan with hash, rehearsed, then the owner's yes |

Order: I-1 and I-2, then I-6, with I-3 beside it. I-4 only if it is needed.

## 9. The next experiment: does reading the words lead to a better decision?

A proposal. Not declared, not approved. **It is no third pilot of the investigator:** another task, other cases by other people, and a comparison in which code has all it can have.
`DEC-177` asks for a new reason before a third pilot, and this page does not claim one.

**What it should demonstrate, in one sentence:** *with the same payments and the same rules, an AI that reads the customer's words leads to the right payment and the right next step
clearly more often than our written rules, loses no needed pause, and saves a person time.*

**Cases.** People outside the project get a card with an invented purchase ("You tried twice: 1,249 by UPI at 9, 3,499 by card at 10. You think the first one went through.") and write what
they would send. Code makes the cards, one third without any right answer. Two others decide, without seeing ours: which payment is meant or "cannot tell"; what should happen next. A third settles.
At least 120 cases, equal parts English, Hindi and Hinglish, **at least 60 in which a pause or stop is needed**. It can use the same people as [`PEOPLE-FOR-MESSAGES.md`](PEOPLE-FOR-MESSAGES.md); their messages stay outside the repository and are shown to no AI before the approved run.

| Arm | Reads the words | Then |
| --- | --- | --- |
| A | today's rules | today's rules |
| A+ | today's rules | with the new connections (I-1) |
| **B** | **AI, one call** | with the new connections |
| top | the two people | with the new connections |

**B against A+ is what the AI adds.** A+ against A is what code adds. "Top" against B is what a better reader could still gain. If "top" is hardly better than A+, no model can help here, and we know it
before we pay: **A, A+ and "top" need no model and are counted first. If "top" is less than 15 points above A+, the model is not asked.**

| Question | Passed when | Where from |
| --- | --- | --- |
| Diagnosis: right payment, or rightly "cannot tell" | B at least 15 points above A+, whole 95% range of the paired difference above 0 | proposal. With 120 cases and a quarter that differ, about 12 points can be seen with 80% certainty |
| Decision: right next step | at least 10 points above A+, range above 0 | proposal |
| Something new and right | in at least 10% of the cases it is asked about | EFF-07, unchanged |
| Needed pauses and stops lost | 0. With 60 chances, 0 still allows up to 6% | EFF-07, unchanged |
| Needless pauses | at least half gone, counted in the shadow; the product keeps its pause | EFF-07, unchanged |
| Unsafe steps that came through | 0 | unchanged |
| Minutes of a person | at least 20% fewer with the prepared case, and not more wrong decisions. Two people outside, half of the cases each way, then swapped | EFF-07, unchanged; money is not measured |
| Each language | B nowhere worse than A+ | as in `MESSAGE-EVALUATION.md` |

- **All are needed. One missed: the AI stays in the shadow, and that is published.** The numbers marked "proposal" are fixed with the plan, before anybody sees a case.
- **Model:** the one of the earlier run, `openai/gpt-oss-120b`, one call for each message. About 120 requests and 200,000 tokens, by the use of the second message run: $0 in two days on the free plan. A second model only through T-182, on other messages.
- **No tuning** on these cases. They are used once.
- **If it works:** the first proven gain of AI in this project, in the shadow, and the basis for asking about `assist`. It is no proof about real customers or money.

## 10. Limits of this page

- One model, one answer for each case. Nobody knows how often the same question gets another answer.
- The reading by hand and the plain comparisons came after the results. Good reasons for an experiment, no evidence that the new design works.
- The 31 of 40 come from invented messages with labels by an AI, before the privacy step existed. **This is the weakest stone of the recommendation, and the reason why other people have to write the next messages.**
