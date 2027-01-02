# Missing and disconnected functions

What was promised or built and cannot be used today. Checked in the code of `main` at `c81ea4a`. The defect itself, its cause and its state stand in the tracker of [`../PRODUCT-IMPROVEMENT-REGISTER.md`](../PRODUCT-IMPROVEMENT-REGISTER.md); this file only says what kind of gap it is and who closes it.

## Built, but nothing calls it

| Function | Requirement | Entry | Package |
| --- | --- | --- | --- |
| replay of a dead event | P16-10, AR-29 | T-203 | W1.4 |
| receipt check for a shop, from outside | F-28, F-44 | T-204 | W1.3 |
| receipt check on a page | P22-10, DEMO-12 | - | W6.8 |
| two futures | F-32 | - | W6.9 |
| seven classes in `domain/recovery/contracts.py` | P14 | - | W0.3: used or named as history |
| investigator code of older providers | P17B | T-212 | W3.1: behind the gate or named as history |
| step-by-step reader of messages | F-36 | T-08 | stays out of use; failed test is kept |
| the report of the shadow (pull request 87) | AR-17 | - | W3.3; by design nothing in the product calls it |

## Works in the backend, but no page

Messages and their questions, possible stops, missed stops, promises, late payments, exceptions, outages and holds, approval notices, receipts, abandoned checkouts, guard questions, commercial measurement, decision report, money check, decisions and looks of a case, AI modes, queues. Packages W6.2 to W6.6 and W6.8; each page package starts with the list of its addresses.

## The way breaks

| Where | Entry | Package |
| --- | --- | --- |
| dispute after a recovery | T-201 | W1.1 |
| part refund in the result | T-207 | W1.2 |
| result to a shop that uses links | T-202 | W1.3 |
| link in the notice about an approval | T-205 | W6.2 |
| who approved | T-206 | W1.5 |
| delivered, bounced | T-208 | W2.1 |
| words for the original order | T-211 | W6.1 |
| limits for callers, trace number | T-213 | W7.1, W7.2 |
| stop that only a model in the shadow saw | T-200 | W2.12, if approved |

## Lost from view, now restored

| Function | First written | Now | Package |
| --- | --- | --- | --- |
| real SMS | R07 | AR-22, T-209 | W2.3 |
| delivery states | R08 | AR-22, T-208 | W2.1 |
| one record of messages | R13 | AR-23, T-210 | W2.4 |
| drafting with AI | F-16, DEMO-11 | F-16 | W4.8 |
| answers of the customer on the page | specification 7.3 | AR-25 | W2.6, W6.7 |
| what a customer prefers | named by the owner | AR-24 | W2.5 |
| abandoned checkout as a case | M8, AR-08 | AR-08 | W1.6 |
| expected value | F-19 | AR-04 | W4.6 |
| countdown, follow live, replay from the start page, chosen way first | `frontend-judge-experience-contract.md` | F-38, F-45 | W6.9 |
| two page parts of `backup/local-latest` | seven commits, `5136b19` | F-40 | W6.3, OD-26 |
| connection check, several shops | OP-07, F-46 | AR-30 | W7.3, W7.4 |

## Sentences that were behind the code

| Where | Was | Now |
| --- | --- | --- |
| DEMO-08 in the matrix | the page shows old totals | corrected: it shows a fixed list and no result |
| F-45 in the matrix | no replay | corrected: an address and a small part inside a run exist |
| P16-10 in the archive | complete | the archive stays as it is; AR-29 says what is missing |
| `docs/architecture.md` | an AI planner decides in the normal way; correlation numbers exist | a note at its top; rewritten in W8.2 |
