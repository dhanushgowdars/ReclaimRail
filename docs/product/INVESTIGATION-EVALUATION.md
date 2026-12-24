# How investigations of payment cases are measured

Plan only, written on 24 December 2026. **Nothing here is approved or run.** No model has investigated a whole purchase yet. The tests of this
milestone use investigators written by hand: they prove that the tools find the evidence and that wrong answers are refused, not that a model is good.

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
