# Requirements for session A: packages 1 and 3

Approved by the owner on 1 January 2027: "Session A may implement packages 1 and 3 after PR #76 is merged", and "Ensure package 3 measures the actual impact of outage
restrictions without changing them." Session C wrote this from the code of `main` at `0e51bfd` and of [76](https://github.com/dhanushgowdars/ReclaimRail/pull/76) at `69601b4`. **Nothing is built yet.**
Session A owns the design. What stands here is what has to be true at the end. Names are proposals.

**Order:** 76 merged, then package 1, then package 3. Two branches, two pull requests, one migration each. Both off by default.

## Read this first: rule 30 comes before every advice

Only two exact reasons count as over today: `incorrect_pin` and `insufficient_funds` (`DEFINITE_ERROR_REASONS`). 76 has a sentence for 47 entries of Razorpay's tables. After every other reason the page says `wait` for 24 hours,
and then a person decides. **Advice never shortens that.** In the saved simulation:

| First failure, with permission to write | Customers | Over at once by our rule |
| --- | --- | --- |
| all | 1,358 | 269 |
| came back to the best reminder's page and could not pay | 94 | **24** |
| hit by an outage and in need of help | 92 | **0** |

## Package 1: advice after another failure (AR-02, AR-03)

| # | Must be true |
| --- | --- |
| 1 | The page shows the sentence of the **newest** failure, by the unchanged `hint_for`, or none. Never the one of an older failure |
| 2 | Each sentence is a new stored row beside the address, with its diagnosis and time. The address, its order, amount, end and first hint never change |
| 3 | The audit trail says which sentence was shown, and when |
| 4 | Only with the answer `open`. Nothing turns `wait`, `closed` or `cannot_check` into `open` |
| 5 | No new message, approval, address or try. No new question to Razorpay |
| 6 | An error while the sentence is worked out costs the sentence and nothing else |
| 7 | Switch off: the same answers as 76, byte for byte |

**Open point for A: is the new diagnosis there in time?** Diagnoses are stored by a worker that looks every 60 seconds (default of `incident_poll_interval_seconds`). A customer presses "Check again" within seconds. If the page comes first, there is no sentence. Either the
opening works it out itself by the written rules (no model), or the gap is measured and accepted. Say in the pull request which one, with the measured seconds in the tests.

**Tests that must exist**

| First, then second failure | Page after the second |
| --- | --- |
| `incorrect_pin`, then `insufficient_funds` | open, "You can also pay in another way." |
| `insufficient_funds`, then `incorrect_pin` | open, "Please check the details you enter." |
| the same reason twice | open, the same sentence, on the newest diagnosis |
| a clear one, then `transaction_daily_limit_exceeded` | `wait`, no sentence. After 24 hours and a person's yes: the other way |
| a clear one, then a vague reason, a risk check or none | `wait`, no sentence |
| a clear one, then paid, stop, dispute, new order or end of the address | as today, no sentence |

Also: two openings at once make one row; a diagnosis that arrives between the question to Razorpay and the answer; going back with rows is refused, as in 76; `test_a_newer_failure_takes_the_sentence_away` stays for the switch off.

## Package 3: what the outage rule really holds back (AR-09)

**It measures and changes nothing.** The answers, plans, messages, times and approvals are the same with the switch on or off.

### What is counted

Wherever the outage rule refuses a step, the same policy is asked a **second time with the same facts and the same moment, only without the outage**. Its answer is stored and used for nothing.

| Class | The second answer | Meaning |
| --- | --- | --- |
| **A** | the step would have been allowed, without a person | **only the outage held it: the actual impact** |
| **B** | allowed, but a person would have been asked first | outage and approval |
| **C** | still refused | the outage changed nothing at this moment. The other reasons are stored |

- **Places:** plan, approval, making the address or link, letter and message, reminder, **opening of the page by the customer**, and the turn after an outage (`outage_resuming`). Each place is its own number.
- For the page the second question also needs `unclear_failure_without_a_yes`. For a plan it needs permission, contact hours and everything else that holds the product back, not the policy alone. Otherwise A is too large.
- The class can change while the outage lasts, for example when the 24 hours end. So the **first and last moment in class A** are stored.

### One row for each purchase, outage and place

First and last refusal, number of refusals, class at the first and the last one, first and last moment in A, other reasons, method, severity, the source (`provider_events`, `simulated_events`, `drill`, `unverified`, notice of
Razorpay in Test Mode or replay), how sure the match is, and for the other ways to pay one of two words: `outage_known` or `no_outage_known`. **Never "healthy":** we only know of outages.
No name, number, address, token, card or account of a customer.

### What is shown

| Number | How |
| --- | --- |
| Customers held, by class and place | each purchase once for each place, and once over all places |
| Share of A | A divided by all purchases that failed in that period. Without a denominator: not available |
| Time held only by the outage | from the first moment in A to the first of: allowed, paid, ended. Middle and slowest tenth. Still going on: counted apart |
| Openings refused in A | the clearest sign of a customer who wanted to pay then |
| What happened after 7 days | paid with the same way, with another way, not paid, ended. Refunds taken off |
| **What the rule may have saved** | payments that customers of the shop tried by themselves on the same way during the outage: how many failed or stayed undecided, beside the same share without an outage |

**Read with care.** There is no group without the rule, so none of these numbers is money lost or saved by it. Made-up, drill, Test Mode and real payments are never added together. None seen among *n* is not "never": the
true share can still be up to about 3 divided by *n*.

### Must be true, each with a test

| # | |
| --- | --- |
| 1 | Switch on and off: the same page, plan, message, approval, time and audit trail of the product, over all places |
| 2 | Writing fails, is slow or is locked: the customer's answer is the same |
| 3 | No question to Razorpay is added. The limit of 30 for each address is used up as before |
| 4 | A clear failure and a serious outage of its way: A. A large amount: B. `bank_not_available` in its first 24 hours: C, with that reason. The outage lasts longer than the 24 hours: B, because a person must still agree |
| 5 | A small outage that pauses nobody: no row. A notice that is not sure: no row in A |
| 6 | Ten reloads: one row, ten refusals. Two workers at once: one row |
| 7 | A payment, stop, dispute or cancellation in the outage ends the time held |
| 8 | Deleting the shop's data removes the rows as elsewhere. Migration up, down and up again with rows; `alembic check` |

### When is there enough evidence to look at package 4?

**Proposal for the owner, to be fixed before the first number is read:** only payments of real customers count, at least 300 purchases whose way had a serious outage, and the whole report is shown. Test Mode, drills and simulations prove
only that the counter works. No real customers exist today, so **this evidence cannot come before a pilot shop**, and package 4 stays unapproved until then.

## Agreed with session A on 1 January 2027

Session A read this page against the code, ran nothing, and takes it as its acceptance list. Made precise:

1. **Package 1, time:** the opening stores the diagnosis itself by the written rules, in a savepoint of its own, without a model or a question to Razorpay. If that costs too much or meets the worker, the gap is measured and named.
2. **Package 1, order of two failures:** a diagnosis names the failure it is about. If that is not the newest one, the page shows no sentence, and that row of the table is reported as **not met**. `hint_for` is not changed for it.
3. **Package 3, an outage longer than 24 hours:** class **B**, because a person is needed. Never A.
4. **Package 3, end of the time held:** it is seen only when somebody asks again. So the end of the outage is stored too, and the time is called an **upper limit**.
5. **Package 3, the report** reads what happened after 7 days, and what the rule may have saved, from the stored payments. They are not stored with the refusal.
6. **Package 3, the turn after an outage** is a place of its own. "Without the outage" means there "without that turn".

## Both packages

- Session C does not touch `app/`, migrations or documents. It reads each pull request against this page when A or the owner asks.
- Files that both packages touch (`original_order_address.py`) are another reason for one after the other.
- The clone of the Test Mode run stays at `7d96f44`. No Razorpay, model, e-mail or SMS. Rules 1 and 2 stay off.
- No page is built for package 3 now (`DEC-133`); what a later page can read goes into section 32 of the contracts.
- Not claimed by either: more sales.
