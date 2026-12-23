# Stage 2.5d proposal: check of the independent review, and what to fix before the final test

- Status: **answered by the owner on 23 December 2026 built, and reviewed by the owner on 23 December 2026.** See section 0.
  The sections after it are the proposal as it was written and are not updated.
- Written: 23 December 2026, on `stage2/recovery-benchmark` at `cfaa0ef`.
- Input: `ReclaimRail_Independent_Research_Review.md` ("the review"). Its points are quoted by its own numbers (W, R, S, T).
- This file does not replace [`MASTER-ROADMAP.md`](MASTER-ROADMAP.md). Approved parts move into the existing documents.
- No code, locked file, saved result or protected purchase was changed or opened. No AI provider or Razorpay was called.

**How sources are marked.** *Code*: read in this repository. *Docs*: Razorpay's documentation, read only
as search summaries, because this workspace cannot open razorpay.com. *SDK*: Razorpay's own public
code samples, read directly. Anything only in *Docs* must be read on the real page, and tested where
possible, before we rely on it. Code paths start at `apps/api/app/` unless they start with `apps/web/`.

## 0. The owner's decisions, and what was built

Where this table and a later section differ, the table is right.

| Question | Decision | Result |
| --- | --- | --- |
| 1 Failure classes | definite, uncertain, unknown; compare A, B and C for the vague reasons (section 3.3 had recommended A) | built. B is the provisional default, C is built and off. `DEC-080`, `DEC-087` |
| 2 Check before contact | one shared fresh check; strict count unchanged; three groups next to it | built. `DEC-081`. Recovery outside the Payment Lab stays off |
| 3 Amendment 2 | approved | written before the code: `MEASUREMENT-PLAN.md`. `DEC-082` |
| 4 Final evaluation | plan 20 sets of 120; no seed and no new lock yet | plan and proposed lock change: `MEASUREMENT-PLAN.md`. `DEC-083` |
| 5 Finding orders | no shared receipts; check known orders now; design the registration | `docs/contracts.md`, section 27. No search was built. `DEC-084` |
| 6 Resume this order | Test Mode investigation only | section 9 stays the plan; roadmap Stage 5. `DEC-085` |
| 7 Labels | minimal corrections | built. `DEC-086`. After the owner's review the top bar says "Demo" with a "TEST MODE" badge instead of "LIVE" |

Result: caution costs Rs 161,649 on the known development purchases and puts ReclaimRail behind the simple rules in money.
Two of the three messages after a payment remain. Numbers: `MEASUREMENT-PLAN.md`, Amendment 2.

## 1. Summary

| | |
| --- | --- |
| Right and important | An unknown failure reason counts as safe. The first message does not ask Razorpay. The screens credit an AI that decides nothing. Simulation settings are changed for the whole process. The seed labels are public |
| Wrong | Finding a second order by a shared `receipt`: Razorpay says receipts must be unique. "Immunity to prompt injection". `payment_declined` missing from Razorpay's list. "Removes the race" for same-order recovery |
| Also found here | A real Groq investigation would be shown as "Gemini". A planner that was never asked is reported as "Gemini did not return a usable plan". The code fingerprint misses product files. Our own receipt setting has the same flaw as the review's idea. Changing measuring code would break the check of the 2.5c results |
| Recommended now | Sections 3, 4, 5, 7 and 8, under the amendment in section 6 |
| Recommended later | Same-order recovery (section 9), only after a Test Mode check |

**The three messages after a payment stay unresolved.** Asking about known orders, which is worth
doing, would have stopped none of the three. Only finding the unknown order could.

## 2. Findings checked against the code

| ID | Finding | Verdict | Evidence and notes |
| --- | --- | --- | --- |
| W1 | Unknown failure reasons count as clear | **Confirmed** | `domain/payments/failures.py:44-53`. Any reason not on the uncertain list is clear, even with `GATEWAY_ERROR`. No code and no reason is also clear, which the review did not mention. No test covers an unlisted reason. The two double payments of 2.5c followed `payment_declined` and `payment_failed`, which are listed reasons: fixing only unknown ones would not have stopped them |
| W2a | The first message uses stored facts only | **Confirmed** | `services/recovery_message_executor.py:173-335` and `:746`. The only Razorpay read before sending is for the contact. The reminder reads the link and every known order: `services/recovery_reminder_service.py:281-317` |
| W2b | Neither finds unknown orders | **Confirmed** | Known orders come from stored attempts and our own link: `recovery_reminder_service.py:250-273` |
| W2c | A shared `receipt` finds the other orders | **Incorrect** | Razorpay says a receipt [must be unique](https://razorpay.com/docs/api/orders/create/). See section 4.3 |
| W3 | AI changes nothing, but the screens say it recommends | **Confirmed**, and wider | `services/recovery_agent_service.py:71-104`, `workers/payment_lab_recovery_worker.py:71-74`. Full list in section 8 |
| W4 | Final seed labels are public | **Confirmed** | `simulation/purchases.py:52-56`. The measurement plan already said so. The code refuses to build them (`simulation/experiments.py:161`), but nobody outside can verify that they were never played |
| W5 | Settings are changed for the whole process | **Confirmed; saved results not affected** | `simulation/reclaimrail.py:109-118`, `simulation/experiments.py:149-155`. Every benchmark run had its own process: `simulation/runner.py:145-165`, `simulation/resumable.py` |
| W6 | The score prices harm low | **Confirmed as a limit, not a defect** | `simulation/scoring.py:63-91`, `simulation/assumptions.py`. Changing the score now would favour us. Add tables instead, section 7 |
| W7 | Product and simulator share the same beliefs about Razorpay | **Confirmed; needs provider verification** | For example link notes copied to the payment, `simulation/world.py:235-239` |
| W8 | The simulated reviewer always approves | **Confirmed** | `simulation/reclaimrail.py:531`. Approvals show their cost, never their benefit. Say so next to the numbers |
| W9 | The history chain has no outside anchor | **Confirmed; deferred** | `services/recovery_audit.py:192-330`. Finds accidental and partial changes, not a full rewrite by someone with database access |
| W10 | "Was protected after provider confirmation" claims too much | **Confirmed** | `apps/web/src/components/live-recovery-command.tsx:142`. A withdrawn link does not prove that a second payment would have happened |
| W11 | Evidence Lab shows scripted totals | **Already addressed in the plan** (2.8), still visible today | `services/evaluation_service.py:76`, `:302` |
| W12 | The simulator does not use the real outage detector | **Confirmed; deferred** | `simulation/reclaimrail.py:406-440`. Disclosed in the measurement plan. Stage 3 feature 6 must test the detector itself |
| S8 | A payment that arrives after the link was cancelled | **Partially confirmed** | "Paid" found while cancelling is escalated: `services/recovery_compensation_service.py:664-745`. A later payment is flagged through its own webhook if the link's notes reach the payment: `services/purchase_service.py:74-131`. A finished link is not asked about again: `services/recovery_outcome_batch.py:134-137`. The notes need Test Mode |
| R3 | Recover on the original order | **Requires provider verification** | Section 9 |
| – | "`payment_declined` is not on Razorpay's list" | **Incorrect** | It is [listed](https://razorpay.com/docs/errors/payments/list), with an unclear meaning |
| – | "Immunity to prompt injection by construction" | **Incorrect** | Section 10 |
| – | Actions run 51283634127 belongs to `e1d95f9` | **Incorrect** | It is the run for `cfaa0ef`. No effect |

### Found during this check

| ID | Finding | Where | Proposed |
| --- | --- | --- | --- |
| N1 | Every investigation by a real AI is headed "Gemini", although the worker uses Groq | `apps/web/src/app/cases/[caseId]/page.tsx:36-75` | Show the stored provider |
| N2 | When the planner was never asked, the live page says "Gemini did not return a usable plan (not configured)" | `services/payment_lab_live_run_service.py:569-580` | "Decided by rules. No AI was asked" |
| N3 | The product fingerprint covers only `domain/payments`, `domain/recovery` and `services`. It misses settings, Razorpay adapters and database models, which can change behaviour | `simulation/tuning.py:39`, `:116-119` | Add a second, wider fingerprint. Keep the old one for the old locks |
| N4 | `merchant_purchase_from_receipt` expects a shop to repeat a receipt | `core/config.py:167-170`, `integrations/razorpay/references.py:53-57` | It is off by default. Keep it off and mark it "not usable for several orders" |
| N5 | `resumable check` refuses once any measuring file changes, so an amendment would make the 2.5c results uncheckable | `simulation/resumable.py`, `check` | Archive today's measuring files first, section 6 |
| N6 | The last look before a message uses the time at which the batch started, not the real time | `services/recovery_message_executor.py:784-790` | The new freshness limit needs a real clock |

## 3. Failure classification

### 3.1 What the documentation says

| Reason | Documented meaning | What it proves |
| --- | --- | --- |
| `deemed_transaction` | "The transaction is deemed and cannot be processed", [contact Razorpay](https://razorpay.com/docs/errors/payments/list). Razorpay does not explain "deemed". In NPCI's [UPI rules](https://www.npci.org.in/PDF/npci/upi/circular/2017/Circular-17-Debit-Reversals-and-Deemed-Approval_0.pdf) (2017), a "deemed approved" payment is one where the receiving bank never answered. It counts as successful and the debit is not reversed automatically | The customer **may well have been debited**. That Razorpay means the same thing is likely, not confirmed |
| `collect_request_pending` | A request is already open; [wait or retry later](https://razorpay.com/docs/errors/payments/list) | Not finished. The customer can still approve it |
| `payment_pending` | Not completed; [wait or retry](https://razorpay.com/docs/errors/payments/list) | Not finished |
| `payment_failed` | Processing failed because of an [error at the bank or wallet gateway](https://razorpay.com/docs/errors/payments/list) | **Nothing** about the debit |
| `payment_declined` | Declined for ["business or technical reasons"](https://razorpay.com/docs/errors/payments/list) | Usually no debit. The [UPI page](https://razorpay.com/docs/errors/payments/upi/?preferred-country=IN) also mentions a decline after a debit, with the money returned in 5 to 7 working days |
| `insufficient_funds`, `incorrect_pin` | The customer lacks the balance, or typed a wrong PIN | A strong sign of no debit |
| `payment_cancelled` | The customer cancelled or went back | Unclear for UPI: the app may already have been approved |
| `capture_failed` | Capturing failed | The money was already authorised |
| `verification_failed` | The status check failed for now | Unknown |

One reason can come with different broad codes. `authentication_failed` and `card_declined` are listed
under gateway errors, so `GATEWAY_ERROR` alone does not mean "uncertain", and `BAD_REQUEST_ERROR`
alone does not mean "safe".

### 3.2 Proposed classes

**"Definite" means: enough evidence that this attempt is over, so no waiting time is added. It never
means "the customer was not debited".** Every class still gets the fresh check in section 4 and the
late-payment guard.

| Class | Members | Treatment |
| --- | --- | --- |
| **Definite** | `insufficient_funds`, `incorrect_pin`; and after a reading of the real page: `authentication_failed`, `card_declined`, `payment_risk_check_failed`, `transaction_daily_limit_exceeded`, and `payment_cancelled` for cards and netbanking | No added wait, as today |
| **Uncertain** | today's eleven, plus `deemed_transaction`, `collect_request_pending`, `payment_collect_request_expired`, `capture_failed`, `verification_failed`, and `payment_cancelled` for UPI until tested | 24-hour hold, then a person decides. Both exist today |
| **Unknown** | every other reason; a missing reason with a missing or new code | Same hold and same person as uncertain. Shown as "reason not recognised, treated with caution" |
| **Declined, not proven** | `payment_declined`; and `payment_failed`, empty, `na` or `null` **with** `BAD_REQUEST_ERROR` | **Owner decision 1** |

With `GATEWAY_ERROR` or `SERVER_ERROR`, a generic reason stays uncertain, as today. A code never makes a
listed uncertain or unknown reason safe. `error_source` is stored (`db/models/payment.py:165`) but must
not decide anything until real payloads show how it is filled.

**Consequence to accept:** definite reasons that Razorpay lists and we have not entered yet will wait 24
hours. A checked-in copy of Razorpay's full list, made by a person from the real page with its date, keeps
that small. Unrecognised reasons should be counted and shown so the list can be completed.

### 3.3 The generic declines

They are 400 of the 780 clear failures on the ten new sets, so this choice matters. These figures come from
saved development runs.

| Reason | Failures | Paid late | Link sales today | Of these, the customer's patience ended within 24 h |
| --- | --- | --- | --- | --- |
| `payment_declined` | 198 | 1 | 43, Rs 190,867 | 32, Rs 143,057 |
| `payment_failed` (clear) | 202 | 0 | 36, Rs 60,100 | 30, Rs 49,816 |

The last column is an upper estimate of what a 24-hour hold would lose. The low late-payment count proves
nothing about real life: **1% is a number we typed into the simulator.** The whole lead over simple rules on
these sets is Rs 37,289.

| Option | Effect |
| --- | --- |
| **A. Keep today's treatment, name it as an accepted risk** (recommended now) | Benchmark behaviour unchanged. The product stops calling these failures "clear" |
| B. Hold them for 24 hours | Safest. Would very likely put ReclaimRail behind simple rules |
| C. A shorter hold | Needs its own declared experiment, and real evidence for the time |

Recommendation: A, with the class visible on the case. B stays ready as a declared candidate on
development purchases. Revisit it with real payloads. If the owner prefers strict caution over sales, B is
defensible, and the result must be reported as it falls.

### 3.4 Tests

1. A table test for every reason in the checked-in list, for each code and for UPI, card and netbanking.
2. Unseen, misspelled and oddly spaced reasons with every code give **unknown**, then a hold.
3. No code and no reason gives a hold. This changes today's behaviour. Existing tests that relied on it get
   a realistic reason, never a weaker check.
4. `insufficient_funds` with `GATEWAY_ERROR` stays definite; `deemed_transaction` with `BAD_REQUEST_ERROR` stays uncertain.
5. A second failure can never shorten an earlier hold (exists, extended to unknown).
6. Approval screen and case page name the class.
7. The simulator's nine code and reason pairs behave as before under option A.

## 4. One fresh check before every message

### 4.1 Design

A new `services/pre_contact_check.py` takes over what the reminder does today. The first message and the
reminder both call it. The existing batches, locks, limits and history stay.

1. Claim the message and read the contact, as today.
2. Outside any database lock, ask Razorpay for our link and for **every known order's** payments. If the shop
   supports it, look for unknown orders (4.3).
3. Lock the case and the purchase, read our own facts again and compare them with those used in step 2. If an
   order, payment, link, stop or permission changed, discard the answer.
4. Save the result and the intention to send in one transaction. Then send.

| Situation | Behaviour |
| --- | --- |
| Link paid or partly paid | No message. Reconciliation handles the money |
| Link expired or cancelled | No message, final |
| A payment is authorised, captured, refunded or in an unknown state | No message. The purchase is checked at once through `check_purchase_payments_now` |
| Razorpay times out, limits us, or answers in an unreadable way | Postpone. Never read silence as "not paid" |
| Evidence older than 10 seconds when the intention is saved | Ask once more, then postpone. The limit is a starting value, measured with a real clock (N6) |
| Our facts changed during the check | Discard and start again at the next turn |
| Still unavailable shortly before the link ends | No message. Close with a visible reason |
| Purchase number missing, or search incomplete | See visibility, 4.4 |

A postponed first message is not a sending attempt and must not use up the attempt limit. The existing
"scheduled" state with a new time can carry this. Whether a migration is needed is settled in the first
implementation step.

**What remains.** A customer can pay between our last question and the message, and a started payment need not
be visible yet. The check makes the window small. It cannot close it.

### 4.2 The three messages

| Set and purchase | Paid before the message | Razorpay's notice arrived after the message | Known orders |
| --- | --- | --- | --- |
| `timing-2026-12-02`, 86 | 0.01 min | 0.18 min | nothing to see |
| `timing-2026-12-08`, 108 | 0.05 min | 0.14 min | nothing to see |
| `timing-2026-12-09`, 74 | 4.34 min | 0.84 min | nothing to see |

All three customers retried on a **new** order we had never heard of. The links were withdrawn when the
notice arrived and nobody paid twice.

Diagnostic groups. They split the strict count and never replace it:

| Group | Definition, judged at the moment of sending |
| --- | --- |
| **Known paid before contact** | our database already held a successful payment for the purchase. Any such case is a defect |
| **Discoverable payment before contact** | not known, but the check available to this shop would have returned the payment at that moment |
| **Payment unobservable at contact time** | the customer had paid, but no available check could show it |

Today: **known 0, discoverable 0 with today's tools, unobservable 3.** With order search the split depends on
how fast Razorpay shows a new payment in a search, which nobody here has measured:

| Assumed delay of the search | Would be found | Still unobservable |
| --- | --- | --- |
| none | 3 | 0 |
| 1 minute | 1 | 2 |
| 5 minutes | 0 | 3 |

So "0 discoverable" may never be written without the assumed delay beside it. The strict result stays
**3 of 1,208**.

### 4.3 Finding an order we do not know

**The review's receipt idea does not work.** Razorpay documents the receipt as
[unique](https://razorpay.com/docs/api/orders/create/), at most 40 characters. If that is enforced, a second
order with the same receipt is refused. A search then returns only the first order, which we already know.
If it is not enforced, we would build on behaviour that contradicts the documentation. The filter itself
[exists](https://razorpay.com/docs/api/orders/fetch-all). The simulator already gives every order its own
receipt (`simulation/reclaimrail.py`, `fetch_order`).

| Option | Works when | Weak point | Verdict |
| --- | --- | --- | --- |
| **Purchase number in the order's notes** (exists, DEC-052) | the shop writes `notes.purchase_id` on every order | we learn of an order only when something about it arrives | **Keep as the base** |
| **The shop registers each new order with us before opening checkout** | the shop makes one signed call | new work for the shop. If the call fails, checkout must continue and visibility becomes partial | **Best solution. Specify now, build in Stage 5 or sooner if approved** |
| **Reading recent orders and matching the notes** | the list shows notes and new payments quickly. [SDK samples](https://github.com/razorpay/razorpay-python/blob/master/documents/order.md) show `notes` in the list, `from`/`to`, and payments expanded | at most 100 orders per page, request limits, unknown delay, busy shops | **Build behind a switch, off until Test Mode confirms it** |
| Unique receipts with a purchase part, such as `P123-1`, `P123-2` | the shop follows the pattern exactly | guessing numbers; a gap hides orders. Whether the filter matches parts of a receipt is not known | Not recommended |
| Asking the shop "is this purchase paid?" | the shop has a fast, correct answer | the shop also learns from webhooks, so it can be equally late | Useful extra, later |
| Retrying on the same order | the shop reuses its order | not every shop does | Recommend to shops; section 9 |

Rules for the search: exact match on account and purchase number, never on phone, amount or time alone. Only
notes written on the **order** count. A limited time window and at most three pages. A match joins the purchase
through the existing path, with its checks.

**A longer pause before the first message** (the review suggests 5 minutes) would have caught two of the
three, because their notices arrived within 1.4 minutes of the failure; the third took 7.3. It is a policy
change, and the owner has frozen those. In the simulator it is also nearly free, because no customer gives up
in under 15 minutes, which is our assumption. **Do not adopt it; keep it as a possible declared candidate.**

### 4.4 Visibility

Every check stores what it could see:

- **registered**: the shop registers its orders and no call is known to be missing;
- **searched**: the search window was read completely;
- **known orders only**: no way to look further, or the search was incomplete.

"Known orders only" does not block messages, because that would stop recovery for every shop without
an integration. It is shown on the case and counted. It must never be worded as "we confirmed that the
customer has not paid". Whether to allow contact at this level is **owner decision 2**.

### 4.5 Tests

- A payment on a known second order without a webhook stops the first message and the reminder.
- Timeout, rate limit, unreadable answer, wrong order in the answer, unknown state: nothing is sent.
- A payment, stop or new order stored between check and send: nothing is sent.
- A late answer beyond the age limit is not used. A postponed message keeps its attempts.
- An unknown order: found with search on; reported as unobservable with search off, never as "not paid".
- A cut-off or paged search is marked incomplete.
- A crash at each step sends at most one message.
- Two workers at the same time send at most one message.

## 5. Simulation and benchmark integrity

| Topic | Today | Proposal |
| --- | --- | --- |
| Hold as a setting | replaced for the whole process | An unchangeable `FailurePolicy` (checks, hold, hold by reason) in `domain/payments/failures.py`. Its default equals today's values. It is passed through `load_purchase_recovery_limits` (7 callers), the re-check time (3 callers) and the planner. The product offers no setting for it |
| Overlapping runs | wrong in one process | With explicit settings, overlap is harmless. A test runs 6 h and 24 h side by side and compares them with separate runs. Each run keeps its own process and throwaway database |
| Two people writing to one result folder | no guard found | An operating-system file lock on the folder; the second start stops with a clear message |
| Network block | shared, counted per user | Keep. Its overlap behaviour is already safe |
| Order within one minute | depends on random row numbers | Keep random numbers in the product. Before saving, sort log entries by minute, purchase and their order within that purchase |
| Fingerprint | product and measuring code | Add: exact settings, Python version, dependency lock, and the wider product files (N3) |
| Resuming | whole-file writes, damage check, version check | Keep. A saved run is reused only if the full fingerprint matches |

**Two different promises:**

1. **Same outcomes:** the same events for each purchase at the same minutes, and the same scores. `order_free`
   in `simulation/resumable.py` measures this today. This is the promise we need.
2. **Same bytes:** the same file, character by character. Sorted logs may give this, but a database or library
   update can break it without changing one result.

Require the first. Report the second when it holds. Never call a byte difference a failed reproduction
without comparing outcomes.

Acceptance: no `patch` of product rules left in `simulation/`; product default unchanged; overlapping and
separate runs agree; a rerun of known development sets has the same `order_free` value as the saved run
wherever behaviour was not meant to change; all old results still rebuild.

## 6. Amendment 2 (draft)

> **Draft text. It moves to `MEASUREMENT-PLAN.md` only after approval, and before the first code change.**

**Why.** The product becomes more careful with unknown failures and asks Razorpay before the first message.
The measuring code must stop changing product settings for the whole process and must be able to model order search.

**What stays.** Purchases, luck, the assumptions already used, scoring, the other approaches, the tuning rule,
the primary setup (24 h, 1 min, one reminder), its two declared alternatives, and the comparison rules.

| File | Locked? | Change | Expected difference |
| --- | --- | --- | --- |
| `domain/payments/failures.py` | product hash | classes and `FailurePolicy` | none for the simulator's reasons under option A |
| `services/pre_contact_check.py` (new) | product hash | the shared check | below |
| `services/recovery_message_executor.py`, `recovery_message_batch.py`, `recovery_reminder_service.py` | product hash | use the shared check | a payment on a known order with a late notice now stops the first message |
| `services/recovery_limits.py`, `recovery_plan_service.py`, `recovery_action_executor.py`, `recovery_approval_service.py`, `recovery_purchase_view.py`, `domain/recovery/planner.py` | product hash | pass the policy on, show the class | none |
| `services/payment_lab_live_run_service.py` | product hash | wording, section 8 | none |
| `simulation/reclaimrail.py` | **yes** | explicit policy, gives the check its providers, search adapter | as above |
| `simulation/runner.py` | **yes** | passes settings, sorts the log | order of entries only |
| `simulation/tools.py`, `simulation/world.py` | **yes** | a read-only order search, open to every approach | none for the others, which do not call it |
| `simulation/tuning.py` | **yes** | wider fingerprint as an additional field | none |
| `simulation/purchases.py`, `scoring.py`, `assumptions.py`, `luck.py`, `approaches.py` | **yes** | **no change** | none |
| `simulation/amendments.py`, `experiments.py`, `resumable.py`, `breakdown.py` | no | second amendment, explicit policy, archived code, reports | none |

The search delay is not a measured fact, so it is a setting of a separate candidate (0, 1 and 5 minutes), not a
new assumption of the primary setup. **In the primary setup, search is off.** That means the three known
incidents are expected to remain. Hiding that would be dishonest.

**Protecting previous results.** Before any edit, all ten measuring files as they are today are copied to
`results/amended-measuring-code/`. The check must then still prove `cc9b67555896`, `613d6b60ad74`, and the
declarations `7c4095e9efa6` and `13dee371460d` (N5). Old results are never rewritten. New runs go to a new
folder.

**Development-only checks.** On the fifteen known development sets, old and new version, no protected set:

1. primary setup: every purchase whose events differ is listed and explained by a named change;
2. no more double payments caused by recovery, and no known-paid message;
3. message groups counted, for search off and for each delay;
4. any unexplained difference stops the renewal.

**Fresh seeds.** The old final and after-AI labels stay in the file, locked and **retired for ever**. They have
been public, and an AI assistant working in this repository can read them. There is no sign they were played, but we
cannot prove that they were not, and the report should say so. A hash of a short label would not help: anyone can
try likely labels.

| | A. Public random number from the future (recommended) | B. Secret from the owner |
| --- | --- | --- |
| How | The renewed lock names a public randomness service and an exact **future** round. The seeds are calculated from that round by a written formula | The owner creates 32 random bytes away from this workspace. The lock holds only their SHA-256. The seeds are calculated from the secret when it is revealed |
| Strength | nobody can know or choose the purchases at lock time; no secret to protect | works offline |
| Weakness | the owner must fetch one public value; the service must still exist | others must trust that the owner did not look or try several secrets |

Procedure: finish and review the code; lock with an empty seed place and push; the named round is published;
save its value and a "run started" record **before** playing; play once; publish everything, also a bad or
broken run. A technical restart continues the same run. After-AI purchases get their own round, named only
when the AI version is locked. **No seed is created, revealed or replaced by this proposal.**

**How many sets.** The approved minimum is 3 sets of 120. On the ten new sets the average lead over simple
rules is Rs 3,729 per set, with a 95% range of about −6,600 to +15,300. Three sets cannot settle that.
Twenty would narrow the range to about ±8,200, still not enough for a lead this small. I recommend 20 sets,
and saying in advance that "no clear difference in money" is a possible result (**owner decision 4**).

**Owner review before the lock:** the complete list of changed files against the table above; the explained
differences; old checks passing; the seed method; the number of sets; the reporting tables. The lock is a
separate approval, and so is the final run.

## 7. Additional reporting

All of these are secondary. **The primary score stays exactly as it is.** They are declared before the final run
and calculated from saved logs, so `check` can rebuild them.

| Output | How | What the ten development sets show |
| --- | --- | --- |
| Harm-cost sensitivity | net − *D* × double payments caused by recovery − *M* × messages after payment, for *D* = 0, 500, 1,000, 2,500, 5,000, 10,000 and *M* = 0, 10, 50, 100, 500 rupees | the full table is made with the final run |
| Break-even, double payment | gap ÷ difference in double payments, with *M* = 0 | basic agent leads by Rs 210,183 and causes 31 against 1: about **Rs 7,006** each |
| Break-even, message after payment | gap ÷ difference in messages, with *D* = 0 | 501 against 3: about **Rs 422** each |
| Both together | the line 30 *D* + 498 *M* = 210,183 | at Rs 100 per message, about Rs 5,346 per double payment |
| Recovery against safety | one point per approach: better than nothing against each harm, per 1,000 purchases | shown as a chart, without a combined score |
| Without unusually large purchases | without amounts of Rs 10,000 or more; and without each side's three largest gains | without its three largest, the lead over simple rules turns into −12,955 |
| Per set and uncertainty | every set's difference, median, sets won, and a paired bootstrap over sets | against simple rules: 6 of 10 won, median Rs 824, 95% −6,648 to 15,304 per set. Against the basic agent: 1 of 10, −33,073 to −9,337 |
| Messages after payment | strict count, then known, discoverable and unobservable, with the assumed delay | 3 = 0 + 0 + 3 |

The two break-even numbers describe the same gap in two ways. They must not be added up. We do not claim that a
double payment really costs Rs 7,006; the reader decides.

**In plain words, today:** on these purchases ReclaimRail avoids most of the harm, earns clearly less than the
aggressive agent, and is not shown to earn more than simple rules.

## 8. Honest labels

The planner is switched off (`provider = None`), so **no plan shown today comes from an AI**. The AI investigation
is real only with a Groq key, and it changes nothing.

| Place | Says today | Correct label |
| --- | --- | --- |
| `apps/web/src/components/command-center.tsx:70`, `:93`, `:97` | "AI recommendation", "Gemini proposal", "AI recommends; policy and authorised humans decide" | "Rules propose and decide. A person approves when needed. Razorpay proves the result." |
| `apps/web/src/components/live-recovery-command.tsx:126-131` | "AI recommendation under control", "What Gemini observed", "What AI found" | "Recovery decision", "What the record shows", and the source label |
| same file, `:142` | "was protected after provider confirmation" | "Link withdrawn. No second payment recorded." |
| `apps/web/src/components/recovery-brain-dashboard.tsx:38`, `:125`, `:139`, `:156` | "Gemini may propose", "AI diagnosis & proposal", "Only the chosen recommendation is an AI decision" | "Decision by rules". The page's name can wait for Stage 4 |
| `apps/web/src/components/safety-controls-panel.tsx:6`, `:52` | "AI proposes", "AI recommends. Policy authorizes." | "Rules propose. Rules check. A person approves. Razorpay proves." |
| `apps/web/src/components/operations-page.tsx:21` | "contract between AI recommendations…" | "contract between rules, people and Razorpay" |
| `apps/web/src/app/payment-lab/page.tsx:21` | "Gemini proposes" | "Rules propose" |
| `apps/web/src/app/cases/[caseId]/page.tsx:133-140` | "AI recovery brain", "Gemini recommendation under control", "What Gemini proposed" | "Recovery decision", "Proposed by rules" |
| same file, `:36-75` | "Gemini evidence investigation" for any provider | "AI investigation by *stored provider*, advice only", or "No AI investigation ran" |
| `apps/web/src/components/case-evidence-tabs.tsx:12` | "agent recommendation" | "proposed action" |
| `apps/web/src/components/recovery-navigation.tsx:16` | "Live demo" | "Test Mode demo" |
| API: `services/payment_lab_live_run_service.py:569-593`, `:818-826` | "Agent recommendation", "Gemini is preparing", "Gemini did not return a usable plan" | "Proposed action", "Rules are preparing", and N2 |
| API: `ai_trace` in `api/routes/recovery_case_detail.py:117` and `payment_lab_status.py:109` | name suggests AI even for rules | Keep the name so nothing breaks. Add `decision_source` |
| API: `agent_recommendation` in `api/routes/evaluations.py:70` | scripted text | Keep the field. Add `source: "scripted"`. The page shows "Scripted rule test" |

`decision_source` is worked out on the server from stored facts, never guessed by the page:

| Label | Shown when |
| --- | --- |
| **Decided by rules** | the planner is deterministic and no AI was asked |
| **Fallback rules** | an AI was asked and its answer was missing or rejected, with the reason |
| **AI-assisted investigation, advice only** | a stored AI answer exists, with provider and model |
| **Simulation** | the data comes from the simulator |
| **Recorded evidence** | a replay of stored events |
| **Razorpay Test Mode, verified** | there is a verified webhook or a fresh read, with its time |

Historic Gemini runs keep their true label. Only words and one added field change; the redesign stays in Stage 4.
Tests: one per label; with the AI off, no page contains "Gemini", "AI recommends" or "AI decision"; a Groq run says
Groq. The later roadmap promise of AI is not removed, it is shown when it is true.

## 9. Same-order recovery ("Resume this order"): feasible, not proven

**Idea.** Instead of a payment link, which is thought to create its own order, the customer gets a secure page that
opens Razorpay Checkout for the shop's **original** order. Razorpay's own rule for one order could then help.

| Question | What is known | Verdict |
| --- | --- | --- |
| Can the original order be tried again? | Docs: [several attempts on one order](https://razorpay.com/docs/developer-tools/integrations/standard-checkout) are allowed. One page also advises a new order for every attempt, which conflicts | Likely. Test |
| When not? | Docs: a [paid order takes no more payments](https://razorpay.com/docs/us/payments/orders), nor does an order with an authorised, uncaptured payment | Matches our needs. Test |
| Does an order expire? | Docs: [no automatic expiry](https://razorpay.com/docs/developer-tools/integrations/standard-checkout). Only the checkout window can be limited | Our page must enforce its own end |
| Capture | Automatic capture is a setting of the account or of the order. An authorised payment is not money received, and uncaptured ones are returned | The shop must confirm its setting. Only a captured payment counts |
| A late success on an order that is already paid | Docs: the late payment is [refunded](https://razorpay.com/docs/us/payments/payments/late-authorisation/handle), "immediately" on one page, with other times on others | The main benefit. **I found no way to test it in Test Mode.** Ask Razorpay in writing |
| Two checkouts at once | Not documented for two payments authorised at nearly the same moment | Unknown. Try in Test Mode; one good result is not proof |
| Where can the page run? | In live mode, checkout is [refused on unregistered websites](https://github.com/razorpay/razorpay-php/issues/210), according to developer reports | It probably belongs on the **shop's** website |
| Shop work | the shop's public key, its brand page, current price and stock, its handling of a paid order, server check of the payment signature | More than a payment link needs |

**Secure address.** At least 128 random bits, stored only as a hash, tied to one purchase, order, amount and expiry,
with no personal data in it. Each opening checks purchase, order, stop, hold and emergency stop before checkout
starts. One active address per purchase. It can be opened again until it ends, because customers reload pages.

**Withdrawing has limits.** We can refuse to open the page again. We cannot close a checkout that is already open, or
stop a payment the customer has approved. The review's "removes the race" is therefore wrong: the race becomes
smaller and may end in an automatic refund.

**Double-payment risks that remain:** the shop starts a new order for the customer's own retry; an old payment link is
still open; two payments are captured at nearly the same moment; money is debited and held until it returns, even if a
refund follows; the documented refund does not happen as described.

**Therefore the hold is not shortened because of this feature.** A shorter hold would need its own evidence and
approval. Links stay as they are, and one purchase may use a link or a resumed order, never both.

### Test Mode plan (separate approval, nothing is called now)

Before starting: test keys through the secure form, a spending limit of zero, a test shop page, and all Stage 1
stops on. Every step stores the request time, order and payment IDs, status and webhook, without contact data.

| # | Step | Decides |
| --- | --- | --- |
| 1 | Fail a payment by UPI and by card; store code, reason, source and step | section 3 |
| 2 | Pay by a payment link: does it have its own order, and do its notes reach the payment? | the double-payment story; S8 |
| 3 | Create two orders with the same receipt | the receipt question |
| 4 | Create a second order with its own receipt and the same purchase note, pay it, and read the order list every second: notes, payment, delay | order search |
| 5 | After a failure, open the original order in a fresh browser and pay | whether resuming works at all |
| 6 | Try to pay that order again | the paid-order rule |
| 7 | With manual capture: authorise, then try again | the authorised-order rule |
| 8 | Open two checkouts for one order, finish both, five times in each order | the race |
| 9 | Withdraw our page, and separately cancel a link, while a checkout is open | limits of withdrawal |
| 10 | Create a link twice with one reference | an existing open point |
| 11 | Ask Razorpay support in writing: late success on a paid order, timing, fees, website registration, `deemed_transaction` | what Test Mode cannot show |

Known limits, *Docs*: [30 test links](https://razorpay.com/docs/payments/payment-links/create) per business, and UPI payment links work only in live mode.

**Go** only if 5 and 6 work, 7 is understood, and 11 has an answer. Then a declared experiment on development
purchases. **Stop** if 5 fails; the feature stays in `FUTURE-FEATURES.md`, where it already is.

## 10. Stage 3: the review against the approved plan

Features 4 (claim checker), 5 (reading messages and evidence) and 6 (outage detection) all stay, with their
requirement IDs, and so do the unmet Phase 17B thresholds.

| Topic | Approved plan and earlier assessment | Review | Recommendation |
| --- | --- | --- | --- |
| AI may only add caution | proposed, owner decision open | the same, as a new invariant | **Adopt in Stage 3** with a tested rule: the result is never less careful than the rules alone |
| Immunity to prompt injection | not claimed | claimed | **Reject the claim.** See below |
| Customer messages | the strongest use of AI; needs a protected entry | the same, more detailed on security | **Agree** |
| Claim checker | build first | reader and checker together | **Keep "checker first"** |
| Single call or steps | test both on new cases, then choose | drop the multi-step version from the product | **Keep both for the test.** It is the owner's rule. No design runs in the product merely because it exists |
| Help for reviewers | a short brief with checked facts | the same | Agree. No claim of saved time without people trying it |
| Languages | English, Hindi, Hinglish; about 300 messages | 300 to 400, two people label them, agreement measured | Take the stricter labelling. Report each language. Synthetic messages are labelled as such |
| Keywords | fair rival and fallback | also a clear "keywords win" rule | **Agree**, fixed before the test |
| Providers | open until tested | small availability check, then compare | Agree. Quality and availability reported apart. Free plans failed before; a paid plan is a separate decision |
| Money test | separate version with messages | the same, with a control without messages | Agree. The original protocol stays |
| Training our own model | no | no | Agree |
| Outage detection | feature 6 | later, optional in the simulator | **Must be verified in Stage 3.** Only the simulator connection is optional |

**Why "caution only" is not immunity.** It limits what a hostile message can reach: it cannot send, approve,
refund or shorten a wait. It can still do harm: stop a real recovery, hold many cases, flood reviewers, raise costs,
or put a false sentence in front of a person who then decides wrongly. So the plan also needs: messages accepted only
from the shop's signed server, limits per customer and shop, a maximum time for holds caused by AI alone, checked
quotes, no tools for the model, and a measured count of wrongly stopped recoveries. Correct wording: *"A hostile
message cannot make ReclaimRail send, approve or pay. It can cause a delay, which we limit and measure."*

A "stop" written by a customer is handled by fixed words first and always wins, with or without AI.

Stage 3 has not started. The existing order (3.0 to 3.9 in the assessment) stays, with the additions marked above.

## 11. Affected modules, invariants and acceptance

**Modules:** listed file by file in section 6; labels in section 8. No new service, queue or framework. Everything uses
the existing workers, policy, locks and history.

| Rule in `docs/INVARIANTS.md` | Effect |
| --- | --- |
| 1, unknown is never treated as failure | stronger: unknown reasons and silent providers mean waiting |
| 2 to 5, versioned facts and new evidence | stronger: evidence for a message has an age and is compared under lock |
| 6 to 10, limits of AI | unchanged. Labels say so |
| 11 to 14, rules and approvals | unchanged. A new class cannot skip an approval |
| 15 to 20, safe execution | unchanged: intention saved first, never sent twice |
| 18, an empty search proves nothing | applied to order search |
| 21 to 25, separate and honest results | stronger labels and reports |
| 26 to 29, permission, stop, two messages, no resend | unchanged and tested again |

**Done when**

1. every test in 3.4, 4.5, 5 and 8 passes, and each new rule is broken on purpose in a separate copy and noticed;
2. the full suite, types, lint, migrations and browser tests pass with nothing skipped;
3. all four old locks and declarations still check;
4. every changed purchase on development sets is explained;
5. the strict count and its groups are reported, whatever they are;
6. documents are updated and the owner has reviewed everything, **before** the lock is renewed.

## 12. Decisions for the owner

| # | Question | Recommendation |
| --- | --- | --- |
| 1 | Generic declines: keep today's treatment as a named, accepted risk, or hold them for 24 hours? | Keep and name it (option A) |
| 2 | May a customer be contacted when only known orders could be checked? | Yes, with the visibility shown and counted |
| 3 | Approve Amendment 2 and the implementation in section 13, on development purchases only? | Yes |
| 4 | Seeds from a future public random number, and 20 final sets instead of the minimum of 3? | Yes to both |
| 5 | Specify order registration for shops now and build it later; build order search switched off? | Yes |
| 6 | Same-order recovery: only the Test Mode plan, when keys exist? | Yes. No code before that |
| 7 | Correct the labels now, before the Stage 4 redesign? | Yes |

The four Stage 3 decisions from the AI assessment stay open and are not needed for this milestone. A useful step
for the owner: open Razorpay's [error list](https://razorpay.com/docs/errors/payments/list) and save it as a file, or allow
`razorpay.com` in the workspace's network settings.

## 13. Order of work, if approved

| Step | Work | Stop condition |
| --- | --- | --- |
| 1 | Write Amendment 2 into the measurement plan. Archive today's measuring files and prove all old checks | any old check fails |
| 2 | Explicit `FailurePolicy` without any change in behaviour | outcomes differ |
| 3 | Classification and its tests | – |
| 4 | Shared check for known orders, for both messages | – |
| 5 | Labels and `decision_source` | – |
| 6 | Order search behind a switch, in the simulator and with a fake Razorpay | – |
| 7 | Fingerprints, folder lock, sorted logs, extra reports | – |
| 8 | Development comparison, full checks, documents | any unexplained difference |
| 9 | **Owner review.** Then, each with its own approval: lock renewal, 2.6 | |

2.7 to 2.9 and Stage 3 follow the existing roadmap.

**Deferred:** order registration (specified only), same-order recovery, longer pause, shorter hold for generic declines,
anchored receipts (W9), outage detector inside the simulator (W12), questions to the shop, page renaming and redesign.
**Rejected:** receipt search, changing the primary score, claims of immunity or full visibility, dropping the multi-step
design before its test.

**To avoid endless improvement:** this list is closed. Anything new found on the way is fixed only if it breaks a
safety rule or a result; otherwise it goes to `FUTURE-FEATURES.md`.
