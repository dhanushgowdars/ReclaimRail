# ReclaimRail: independent product review

25 December 2026, code at `main` `2df1244`. **Direction accepted in principle by the owner on 25 December 2026 (`DEC-185`).** The text between the two lines
is the review as delivered (SHA-256 `5684e86754343e57a90e77dbb6bbaa45befe0b516e559f7a9b7d81d58208501d`). It is never edited: its scores, efforts and thresholds are the reviewer's judgement, and it approves nothing.
Decisions: [`DECISIONS.md`](../DECISIONS.md). Status and acceptance of each item: [`ACCEPTANCE-MATRIX.md`](../ACCEPTANCE-MATRIX.md), "Accepted direction". Order: [`MASTER-ROADMAP.md`](../MASTER-ROADMAP.md), "Execution plan M0 to M14".

---

## 1. Executive verdict

**ReclaimRail is a strong payment-safety system and, today, a weak revenue-recovery agent.** The safety core is worth keeping. The recovery around it needs a different centre.

Five findings carry this report:

1. **The 24-hour wait treats a problem that our own design creates.** We recover with a separate Payment Link, which has its own order. If the first payment succeeds late, two orders are paid. Razorpay's own guide says to do it the other way: "Create one order per purchase", "Retry payments on the same order", and "Reconcile any order still `created` or `attempted` after 15 minutes" ([Razorpay, Payment states and late authorisation](https://razorpay.com/docs/payments/payment-gateway/s2s-integration/test-s2s/best-practices/payment-states-and-late-authorisation.md)). On one order, a second payment is "refused or auto-refunded".
2. **AI changes nothing in the running product.** No worker asks a model. The customer-message reader has the settings `off` and `recorded`, and no live value. An AI result may add caution to a stored record but starts nothing. The track asks for an agent that "determines the right intervention".
3. **Our simulator cannot reward intelligence.** A link payment fails 10% of the time whatever the cause was. The answer to a message does not depend on hour, method, amount or cause. A better diagnosis cannot score higher, so no AI result from it would mean anything.
4. **We cover one of the three losses the track names.** Payment failures are covered. Checkout abandonment and overdue receivables have no recovery path. The register calls abandonment part of our scope, but the code opens a case only for a failed payment.
5. **We lose to simple rules in our own benchmark, and the caution is badly priced.** We earn ₹1,24,360 less. In return there are four fewer recovery-caused double payments and 134 fewer messages after payment. That is about ₹31,000 for each double payment avoided, with an average purchase of ₹2,933.

**What I recommend:** keep the truth, policy, idempotency and ledger code. Make recovery on the *original order* the default. Put an AI strategist in the decision path, limited to choices the policy allows. Add abandonment. Measure against customers who were left alone.

**One consequence to accept:** same-order recovery also makes simple rules and rival agents much safer. "We never cause a double payment" then stops being our main advantage. The advantage has to come from better decisions, honest measurement, and purchases whose records conflict.

**Check first:** I found no evidence that submissions are still open. The official page shows "Apply now" and no deadline. Third-party pages name 5 September 2026, and our own archive calls that date historical. Please ask Razorpay before planning around a submission.

## 2. Official problem statement and requirement alignment

### What Razorpay explicitly says

Read directly on [razorpay.com/buildathon](https://razorpay.com/buildathon/) on 25 December 2026, Track 03:

> Find revenue that's slipping away and win it back. Build an agent that detects revenue at risk, determines the right intervention, and executes a bounded recovery workflow: from payment failures and checkout abandonment to overdue receivables.

> **The bar:** Don't just identify the problem. Show measured money recovered across a batch, with compliant escalation, stopping rules, and an audit trail.

Its example directions are: payment degradation to root cause to recovery action, checkout drop-off, failed subscriptions, a B2B receivables chaser, a mandate retry sequencer, Hinglish voice recovery, and a promise-to-pay tracker. The programme asks for a public repository, a five-minute pitch video and the architecture. It is for students and leads to an in-person internship in Bangalore.

The page gives **no scoring rubric, no deadline, no team size and no statement that Track 03 needs Test Mode**.

### How we meet it

| Explicit requirement | Where we stand | Verdict |
| --- | --- | --- |
| Detect revenue at risk | Failed payments, outages and several orders for one purchase. No abandoned checkouts, no receivables | Partly met |
| Determine the right intervention | Rules choose. In practice the only real intervention is a link with a message | Weak |
| Execute a bounded workflow | Durable intents, limits, stops, expiring approvals | Strong |
| Measured money across a batch | 1,200 simulated purchases against three other approaches, with losses published | Strong method, bad result, doubtful world |
| Compliant escalation | Approval queue, consent, quiet hours | Strong rules, far too many tasks |
| Stopping rules | Attempts, messages, opt-out, late success, emergency stop | Strong |
| Audit trail | Hash-chained history and receipts | Strong backend, no page |
| "AI can now close the loop" | AI is off in the running product | Not met |

### My reading, which is not Razorpay's wording

- An **ordinary** solution sends failed payments to a language model, passes the answer through some rules, creates a link and writes a log. Public descriptions of several rival Track 03 repositories look like this.
- A **complete** solution covers more than one kind of loss, chooses between truly different interventions, runs them, stops correctly and reports money from a batch.
- An **exceptional** solution proves the money was *caused* by the agent, shows a choice a fixed rule would get wrong, and handles a payment whose real state is unknown.

### What we misunderstood, overlooked and over-built

- **Misunderstood:** we treated "bounded" as the goal. It is a condition. The goal is money won back.
- **Overlooked:** Razorpay's own mechanisms for this problem: one order per purchase, capture windows, and official downtime events. "Downtime" does not appear in our code or documents.
- **Over-built:** proof machinery, reviewer tools and document rules, compared with what the customer and merchant experience.

## 3. Actual implementation audit

I checked `main` at `2df1244`; the working branch is the same commit. I read the code and saved results. I ran no tests, so the test counts are the repository's own record: 2,363 backend tests, 43 studies and 19 browser tests in the last recorded CI run.

Size: about 72,000 lines of Python and 6,800 lines of web code. In `ACCEPTANCE-MATRIX.md` I counted 80 status cells marked VERIFIED, 77 PARTIAL, 17 NOT IMPLEMENTED and 2 BROKEN.

### The 17 features

| Feature | My classification | Why |
| --- | --- | --- |
| 1. One purchase, one recovery | Implemented and verified | Works with a simulated Razorpay. Needs the shop's purchase number (T-15) |
| 2. Late-success guard | Implemented and verified for safety, ineffective commercially | It stops duplicates by waiting; see section 6 |
| 3. Two-futures demo | Partially implemented | Backend and data exist, no page |
| 4. AI claim checker | Implemented, insufficiently evaluated | Refused every wrong pilot finding. Little proof that good claims pass often enough |
| 5. AI investigator | Implemented but ineffective | First pilot: 1 of 6 accepted, no added value |
| 6. Outage detection | Implemented, insufficiently evaluated | Effect on money never measured. Official downtime events unused |
| 7. Truth across the purchase | Implemented and verified | The best part of the system |
| 8. Rules and limits | Implemented and verified | Limits sound. The 24 h value is poorly priced |
| 9. Expiring approvals | Implemented and verified | Correct mechanics, asked far too often |
| 10. Crash-safe actions | Implemented and verified | Strong, and rare in projects of this kind |
| 11. Links and messages | Partially implemented | Always a link. "Offer another method" is stored but nothing carries it out |
| 12. Money ledger | Implemented and verified locally | No provider-backed result for this version |
| 13. Fair measurement | Implemented, insufficiently evaluated | Honest comparison inside a world that is too simple |
| 14. Recovery receipt | Partially implemented | Backend tested, no page, not signed |
| 15. Simpler product | Proposed | Stage 4 |
| 16. One-click demo | Proposed | Stage 5 |
| 17. Test Mode run | Partially implemented | Two old results, raw files not kept (T-17) |

### Phases, stages, improvements and gates

| Material | What it really shows |
| --- | --- |
| Phases 1 to 16 | Real foundations: webhooks, outbox, projection, truth, reconciliation |
| Phases 17 and 17B | An AI investigator. Its model thresholds were not met (truth 20 to 30%, abstention 0%) |
| Phases 18 to 23 | Now mapped to stages: safety and crash handling largely built, pages, provider proof and submission mostly open |
| Stage 1 | The financial core. Solid |
| Stage 2 | A well-designed benchmark that shows a loss. The final protected run has not been done |
| Stage 3 | Much code, no demonstrated effect on money |
| Stages 4 to 6 | Mostly open: pages, Test Mode proof, hosting, video |
| RR-01 to RR-18 | A sound list. It misses capture settings, official downtime events, abandonment as unbuilt scope, and the simulator's blindness to causes |
| T-01 to T-19 | Unusually honest. T-11, T-12, T-18 and T-19 matter most |
| EFF-01 to EFF-10 | Good because they were set in advance. EFF-03 and EFF-04 cannot be answered by today's simulator |

### Where documents and product disagree

1. **Abandonment.** `PRODUCT-IMPROVEMENT-REGISTER.md` puts abandoned checkout in our chosen scope. `failed_payment_recovery_batch.py` selects only failed attempts. An order nobody tried to pay only causes a 30-minute pause.
2. **General recovery is off by default.** `recovery_general_intake_enabled` is false until Test Mode evidence is recorded. Only Payment Lab failures open a case.
3. **"Ten interventions".** Eight are forms of wait, stop or ask a person. The other two are a link and its message.
4. **README on Test Mode.** It says both paths were exercised end to end. The evidence index says an older version did that and the raw files were not kept.
5. **Evaluation page.** It still shows the old scripted 48 cases and not the 1,200-purchase result. `PROGRESS.md` admits this.
6. **README on AI.** The text describes a planner that proposes. The worker sets `provider = None`.

I had no access to old chats and draw nothing from them.

## 4. Industry and competitor research

**Labels:** *Fact* means the source says it. *Vendor claim* means a company's own number. *Inference* is mine. An empty field in public documents does not prove a company lacks something.

### Razorpay

| Capability | Fact | What we should learn |
| --- | --- | --- |
| [Late authorisation](https://razorpay.com/docs/payments/payments/late-authorisation.md) | No answer after 10 minutes becomes `failed`. Razorpay keeps asking the bank for 3 days. "Less than 0.5% of the total number of payments get late authorised" | The danger is real and rare |
| [Orders](https://razorpay.com/docs/payments/orders.md) | A paid order takes no more payments. An earlier attempt that succeeds later is auto-refunded | The provider can enforce "paid once" for us |
| [Handling late payments](https://razorpay.com/docs/payments/payments/late-authorisation/handle.md) | If another attempt on the order succeeded, the late one "is refunded immediately" | Same, in Razorpay's recovery guidance |
| [Capture settings per order](https://razorpay.com/docs/payments/payments/capture-settings/api.md) | Automatic capture can end after 12 minutes at the earliest. Manual capture lasts up to 7,200 minutes, then the money is returned | A second defence for shops that must use links |
| [Auto-refunds](https://razorpay.com/docs/payments/refunds/auto-refunds.md) | Always at normal speed, 5 to 7 working days | The customer's money can be tied up for days. This must be said openly |
| [Downtime](https://razorpay.com/docs/api/payments/downtime/entity.md) | Events name method, bank or UPI app, severity and a recommended checkout action. [Test Mode has a simulator](https://razorpay.com/docs/webhooks/validate-test.md) | Use this first, our own detector second |
| [Errors](https://razorpay.com/docs/errors/payments/list.md) | Each reason comes with a next step, and `source` says who must act | Diagnosis of a documented reason is a lookup table, not AI |
| [Abandoned cart webhook](https://razorpay.com/docs/payments/magic-checkout/abandoned-cart.md) | Magic Checkout reports cart, contact and return URL | A ready intake for abandonment |
| [Agent Studio](https://razorpay.com/newsroom/razorpay-launches-the-worlds-first-ai-native-agent-studio-for-payments-at-ftx26-powered-by-anthropics-claude/) (March 2026) | Ready agents for abandoned carts and failed subscriptions, by voice, WhatsApp and email | We should not compete on outreach |
| [Agent Studio guardrails](https://razorpay.com/blog/razorpay-agent-studio-principles-guardrails-and-merchant-control/) | "Every agent action passes through Razorpay's platform-level validation layer before execution", with audit trail, consent and merchant limits | **A policy gate and an audit trail do not make us different** |
| [MCP server](https://razorpay.com/docs/mcp-server/tools-reference.md) | More than 35 tools, including orders, links and capture | Agents can already act. What to do in an unclear case is left to them |

Two Razorpay pages disagree: one says it asks the bank for 3 days, another says 5. I use 3 and mark it as open.

### Other providers and specialists

| Company | How it works | Limit | Lesson |
| --- | --- | --- | --- |
| [Stripe Smart Retries](https://docs.stripe.com/billing/revenue-recovery/smart-retries.md) | A learned model picks the retry time. Hard declines are never retried | Subscriptions and invoices. **India-issued cards are excluded.** The often quoted [57% recovered](https://stripe.com/blog/how-we-built-it-smart-retries) is a vendor claim | Timing is a prediction problem, not a language problem |
| [Stripe Adaptive Acceptance](https://stripe.com/blog/ai-enhancements-to-adaptive-acceptance) | Models change how a declined card payment is retried. $6 billion recovered in 2024 is a vendor claim | Needs control of the network request | Out of reach for us |
| [Adyen Uplift](https://www.adyen.com/uplift/optimize) | Automatic retries, delayed rescue, routing | I found no published effect size | Same |
| [Juspay Hyperswitch](https://docs.hyperswitch.io/other-features/payments-modules/revenue-recovery) | Predicts retry success within a retry budget | Read from search excerpts only | A *budget* for attempts beats a fixed count |
| [Cashfree](https://www.cashfree.com/docs/payments/checkout/abandoned-checkout) | Marks checkout abandoned after 30 minutes, sends webhooks, offers WhatsApp and SMS recovery. "Up to 4% recovered" is a vendor claim | Mostly messaging | A realistic size for abandonment gains |
| [PayU Instant Retry](https://corporate.payu.com/instant-retry-feature) | Sends a failed payment to another provider by rules | Needs several providers | Deferred for us |

### Research and rules

- **Early cart reminders can hurt.** Randomised tests with 40,500 and 23,900 customers found that very early reminders lowered purchases, while reminders after one to three days helped ([Li et al., Journal of Marketing, 2021](https://journals.sagepub.com/doi/10.1177/0022242920959043)). So failure recovery and abandonment recovery need different timing.
- **Target the persuadable.** Uplift research separates customers who buy only when contacted from those who buy anyway ([evaluation](https://arxiv.org/abs/2107.00537), [contextual bandits](https://arxiv.org/abs/1810.01859)).
- **Bank status.** NPCI guidance reported in 2025 allows at most three status checks, preferably within two hours ([Inc42](https://inc42.com/buzz/upi-outage-npci-directs-banks-to-limit-check-transaction-api-usage/)). *Inference:* much UPI uncertainty should end in hours, not a day.
- **Failed but debited.** The RBI rule of 20 September 2019 requires automatic reversal within T+5 for a merchant payment debited but not confirmed, then ₹100 a day ([RBI](https://www.rbi.org.in/scripts/NotificationUser.aspx?Id=11693)).
- **Consent.** TRAI rules treat a message with promotional content as promotional ([2025 amendment](https://trai.gov.in/sites/default/files/2025-02/Regulation_12022025.pdf)). An abandonment reminder probably needs explicit consent. That is a legal question for a specialist.

### Other Track 03 entries

I read search excerpts only, not their code. Their numbers are self-reported.

- Common pattern: a model proposes, a policy decides, a link goes out, a log is written.
- At least two describe a **randomised control group** and extra money compared with it. So honest measurement alone is not unique to us either.
- I found none that describes handling of late success across several orders. That is an observation from excerpts, not proof.
## 5. AI architecture assessment

### Verdict on what exists

- **The failed investigator failed for a structural reason.** We asked a model to restate links between records that code can compute. In the first pilot the rules already stated all 12 findings. A model could only match them or be wrong. It made 21 requests, had 1 of 6 cases accepted and added nothing.
- **The corrected design is better built and still aimed at the wrong job.** Code now makes eight kinds of connection. That improves the product and shrinks what is left for the model.
- **The claim checker is good.** Every wrong finding was refused. Keep it for anything a model says.
- **The message reader has the best evidence.** One call read 31 of 40 messages exactly right, F1 0.83 against 0.31 for rules. The labels came from AI and the data is development data, so this is a promising sign, not proof.

### The frozen second pilot (`602d01a4…`)

It asks: *can a model connect records our rules do not connect, on six invented cases, without inventing anything?* That is a fair, narrow question for a reviewer tool. It does **not** ask whether AI recovers money, chooses better, or reduces work.

- A pass would justify keeping the investigator for conflicting purchases. A fail would end it as a product claim.
- Neither result should decide the AI strategy.
- I recommend leaving it frozen and unchanged, and running it once when the strategist work begins, if you approve. It costs $0 and at most 36 requests.

### Where a language model belongs, and where it does not

| Job | Right tool |
| --- | --- |
| Meaning of a documented error reason | Table from Razorpay's error list |
| Whether money moved | Provider records and code. Never a model |
| Best time or channel | Statistics that learn from results |
| Choice between allowed steps when signals conflict | Language model proposal, tested against a table |
| What a customer means in Hindi, English or a mix | Language model |
| Whether an action is allowed | Code |
| Summary for a person | Language model, with checked facts only |

### Capability 1: Failure and drop-off diagnosis (works without any message)

1. **Inputs:** reason, source, step, method, bank, every attempt on the purchase, time between attempts, downtime events, order state.
2. **Can see:** masked, purchase-level records. No contact details.
3. **Reasoning:** a table for documented reasons. A model only for sequences and vague reasons, for example "UPI limit, then the same UPI app again, then a card page opened and left".
4. **Tools and data:** existing read-only tools, the error list, downtime records.
5. **Output:** cause class, what is unknown, evidence IDs, and "cannot be known" as a normal answer.
6. **Effect:** narrows the allowed interventions.
7. **Safety:** the cause never sets payment truth. An unknown cause can only keep or increase caution.
8. **Better than rules:** only on multi-attempt and vague cases. On documented reasons it should tie.
9. **Measure:** cases labelled by two people who did not write the prompts. Compare table, model, and both.
10. **Feasible:** high for the table, medium for the model part.

### Capability 2: Recovery strategist (the central AI part)

1. **Inputs:** diagnosis, amount, time since failure, attempts used, consent, purchase validity, outage state, the shop's settings.
2. **Can see:** the list of steps the policy *already allows* for this case, each with its estimated value.
3. **Reasoning:** choose one step and a time: resume the original order, suggest another method, status message, wait until a named event, tell the merchant, or do nothing.
4. **Tools and models:** a value table that learns from results, and a language model that may overrule the table's order with a stated reason.
5. **Output:** one step from the list, a time, the evidence, the reason, and the runner-up.
6. **Effect:** this proposal starts the normal action flow. Here AI finally changes what happens.
7. **Safety:** the policy builds the list before the model sees it and checks again before the action. An answer outside the list is discarded and the table decides. The model cannot set amount, link, recipient or truth.
8. **Better than rules:** a fixed rule sends the same link to a customer over the daily UPI limit and to one who mistyped a PIN.
9. **Measure:** three arms on the same purchases (fixed rule, value table, table with model) plus customers left alone. **If the model does not beat the table, ship the table and say so.**
10. **Feasible:** medium. It needs the simulator repairs in section 6 first.

### Capability 3: Conversation reader and promise-to-pay

1. **Inputs:** customer reply, language, known purchase facts.
2. **Can see:** message text with personal data masked, and the purchase status.
3. **Reasoning:** intents: already paid, money debited, will pay on a date, wrong item, price complaint, stop, wants a person.
4. **Model:** one call. The step-by-step reader did worse (3 of 8).
5. **Output:** intents, date, claimed amount, quoted words.
6. **Effect:** a promise moves the next step to that date. "Stop" ends contact. "Already paid" starts a check, not a dispute.
7. **Safety:** opt-out words are also found by code and always win. A claim is never evidence of payment.
8. **Better than rules:** clear on development data. 142 of 212 messages pause today only because rules cannot read the language.
9. **Measure:** messages written and labelled by fluent people. Report missed stops, missed "already paid" and needless pauses separately.
10. **Feasible:** high. The backend exists.

### Capability 4: Exception assistant for the reviewer

1. **Inputs:** cases whose records conflict.
2. **Can see:** the whole purchase through read-only tools.
3. **Reasoning:** what conflicts, what would settle it, which decision fits.
4. **Tools:** today's investigator and claim checker.
5. **Output:** a short brief with checked facts and one suggested decision.
6. **Effect:** a person decides faster. Nothing starts by itself.
7. **Safety:** as today.
8. **Better than rules:** unproven. The second pilot tests part of it.
9. **Measure:** time per case and agreement, with and without the brief.
10. **Feasible:** built. Its value depends on first removing the ordinary cases from the queue.

### Capability 5: Learning from results

1. **Inputs:** step taken, context, whether the purchase was paid, customers left alone.
2. **Can see:** grouped results without contact details.
3. **Prediction:** the *extra* chance of payment caused by each step.
4. **Model:** a small Bayesian table by cause, method and time. A bandit later. No deep model: we do not have the data.
5. **Output:** value with a range for each allowed step.
6. **Effect:** feeds capability 2.
7. **Safety:** explores only inside the allowed list, with a cap.
8. **Better than rules:** it notices that some customers pay without any contact.
9. **Measure:** extra money against the control group, with a 95% range.
10. **Feasible:** easy as code. Real learning needs real traffic, so call it "simulated learning" until then.

### Alternatives I rejected

- **A free agent with payment tools.** Highest wow factor, wrong risk. Razorpay already offers the tools and the guardrails.
- **Several cooperating agents.** More to explain and test, no added information.
- **Training our own prediction model.** Without real outcomes it would only learn our simulator's assumptions.

## 6. Commercial weakness analysis

All numbers here are **simulation**: 1,200 known development purchases worth ₹35,19,974, from the saved `two_futures.json.gz`. I recalculated them without running anything new.

| | Paid | Net money | Recovery-caused double payments | Messages after payment | Tasks for a person |
| --- | --- | --- | --- | --- | --- |
| Do nothing | 396 | ₹9,95,264 | 0 | 0 | 26 |
| Simple rules | 517 | ₹13,59,823 | 5 | 136 | 31 |
| Basic agent | 599 | ₹16,07,295 | 31 | 501 | 56 |
| ReclaimRail | 477 | ₹12,35,463 | 1 | 2 | 499 |

My own check of the ₹1,24,360 gap: resampling purchases gives a 95% range from about ₹2,40,750 to ₹13,250 behind. We trail in 8 of 10 sets. So the loss is probably real *inside this simulated world*. The 20 largest losses add up to more than the whole gap, so a few big purchases weigh heavily.

### Causes, in order of weight

1. **Vague reasons were moved to caution.** Treating `payment_declined` and `payment_failed` as unclear cost **₹1,61,649** and avoided no double payment. Paid purchases fell from 534 to 477 and tasks rose from 302 to 499. Before it, we were ₹37,289 ahead of simple rules. This one change is larger than the entire gap.
2. **The wait outlasts the customer.** 337 customers left during a wait that later proved needless. On these purchases we are ₹1,92,325 behind simple rules. Not all could be won: 94 left within one hour, and simple rules sold to only 55 of them. No approval change can bring any of them back.
3. **A person is asked after the wait as well.** 360 of 434 approvals came after the customer had left.
4. **Every unclear case gets the same wait**, whatever the method, bank or elapsed time.
5. **Recovery is one-dimensional.** Link and message only.

### The simulator is also wrong, in both directions

- Its own notes say real technical declines are near 4%. It makes 25% of failures uncertain, and most cases reach us as unclear.
- Late success is probably too common. In the saved set, 118 of the 820 unclear purchases succeed late, about 10% of all failures. Razorpay says below 0.5% of *all payments*. If one payment in five fails (my assumption), that is at most 2.5% of failures.
- It creates `payment_declined` as a clear failure, then our product treats it as unclear. Which side is right is unknown and matters more than any tuning.
- It has no abandonment, no hours, no refusals by a person, and no effect of cause or method.

So the ₹1,24,360 is not a forecast for real shops. It shows that our design is expensive under these assumptions.

### Corrections

| # | Weakness | Correction | Keeps the safeguard because | Success is |
| --- | --- | --- | --- | --- |
| C1 | 24 h wait, 337 lost | Resume on the **original order**, after a fresh check at 15 minutes. Keep the wait for shops that can only use links | Razorpay refuses or refunds a second payment on a paid order | At least half of the 337 can still be reached. No purchase captured twice |
| C2 | Unclear failures, −₹1,82,116 | Status message first: "Your bank has not confirmed. If money left your account, do nothing. If not, you can finish here." | It asks nobody to pay twice, and the order can be paid only once | Net result on unclear cases at least equal to simple rules *given the same order method* |
| C3 | 499 tasks | A person sees only conflicting records, high amounts and disputes. No approval for a same-order resume below the limit | The policy still checks each case | At most 60 tasks per 1,200, and no rise in wrong actions |
| C4 | Vague reasons | Use `source`, `step` and time to split them. Ask Razorpay what `payment_failed` guarantees | An unknown stays unknown | Written answer or real evidence, then one re-run |
| C5 | Two messages after payment | Read the order immediately before sending, and show "already paid" on the resume page | Stricter than today | No message after a payment we could have known about |
| C6 | One caused duplicate | C1. For links: cancel the link on late success and use the per-order capture window | Two independent defences | No duplicate capture on same-order recovery. Any other is explained |
| C7 | Value of reviewers | Count minutes and lost customers per question | Measurement only | Each approval type earns more than it costs |

**What same-order recovery does not solve:** the customer's bank may still debit twice for a while. The extra amount returns at normal speed. That is less harmful than two captured payments, but it is not nothing. We should count "temporarily debited twice" as its own number and never hide it.

**Fairness rule:** the simple-rules rival must get the same-order method too. Otherwise we would beat it with a tool and call it intelligence.
## 7. Recommended complete end-to-end product

**In one sentence:** *ReclaimRail wins back purchases that did not finish, on the original order, and shows how much of that money would not have come without it.*

### Merchant onboarding

1. Connect Razorpay in Test Mode and paste one webhook address.
2. An **integration check** reads recent test orders. It reports a new order for each retry, missing events or missing purchase numbers, and how to fix each one.
3. Choose limits: amounts, hours, channels, how many customers are left alone for measurement (10% suggested).
4. Add a resume address on the shop's site, or use our sample page.
5. Run in **watch-only mode**: the agent says what it *would* do. The merchant switches it on afterwards.

### Customer payment lifecycle

1. The shop creates one order per purchase and registers its purchase number.
2. The customer pays, fails, or leaves.
3. If still on the page, Razorpay Checkout already offers a retry. We do nothing.
4. If the customer is gone, a case opens: *failed*, *unclear* or *abandoned*.
5. At most one useful message goes out. It opens the same order.
6. The order is paid once. The shop is told. A late second debit is returned and the customer is informed.

### AI recovery lifecycle

**Detect → check with Razorpay → diagnose → policy lists allowed steps → strategist picks one and a time → policy checks again → act → observe → learn or stop.** At every arrow the case can end with a stated reason.

### An ordinary merchant day

| Time | What happens |
| --- | --- |
| 09:00 | Summary: yesterday's recovered money, the share that would have come anyway, open risks |
| 11:20 | Razorpay reports that a bank's netbanking is down. Those cases pause. Others are offered another method |
| 13:00 | Three exceptions wait: two conflicting claims, one high amount. Each has a checked brief |
| 16:30 | An item sells out. The shop reports it. Two open recoveries end |
| 19:00 | The evening window for messages begins, one per purchase |
| 21:00 | Messages stop |
| Weekly | Report with the control group: which steps earned money and which did not |

### Ten realistic situations

**1. Daily number of UPI payments used up, ₹6,400.** The customer tries UPI three times and leaves.
- *System:* reads `transaction_frequency_limit_exceeded` on all attempts and keeps the order open.
- *AI:* input is the attempt sequence. Output is "another method now, or UPI tomorrow".
- *Can go wrong:* the customer has no card. The follow-up is one message next morning, then stop.
- *Outcome:* paid by card on the same order. *Safeguard:* two messages at most. *Why a retry fails:* the same method cannot work today.

**2. Money debited, bank silent, success after 22 minutes.**
- *System:* `payment.failed` after 10 minutes, a check at 15, then a status message that asks for nothing. `payment.authorized` arrives.
- *AI:* none needed. A reply such as "paise kat gaye" would be read as *debited*.
- *Can go wrong:* the event is lost. The scheduled check finds the payment.
- *Outcome:* the sale is kept without a second request. *Safeguard:* payment truth comes only from Razorpay.

**3. Bank silent, the customer wants the item now.**
- *System:* the customer reopens the same order and pays by card. The first UPI payment succeeds two hours later and Razorpay returns it.
- *AI:* writes the explanation from checked facts.
- *Can go wrong:* the refund takes days. The customer is told the expected time and reference.
- *Outcome:* one sale instead of a lost customer. *Safeguard:* a paid order accepts no second payment. This is the case that our 24-hour wait loses.

**4. Checkout opened, never paid, ₹3,200.**
- *System:* the order stays `created`. No early nudge. A reminder after about a day, only with consent, and not for the control group.
- *AI:* reads the reply "delivery charge zyada hai" as a *price objection* and tells the merchant.
- *Can go wrong:* the agent offers a discount. It cannot: offers come only from the shop's settings.
- *Outcome:* a sale, or a counted reason. *Safeguard:* consent and one message.

**5. One bank goes down at 20:00.**
- *System:* a signed downtime event names bank and method. Our detector confirms it from our own failures.
- *AI:* separates customers who can switch method now from those with only that bank.
- *Can go wrong:* the "resolved" event is missed. A page-load check and a time limit cover it.
- *Outcome:* fewer useless attempts. *Safeguard:* restart in steps.

**6. The shop created a second order for the retry.**
- *System:* the customer paid order B. Order A still looks failed. The purchase number joins them and recovery of A ends.
- *AI:* none. This is code.
- *Can go wrong:* no purchase number. Then we do not join by guess; the integration check flags the shop.
- *Outcome:* a paid customer is not chased. *Safeguard:* a shop report alone never counts as payment. This is where we are truly stronger than a plain agent.

**7. "Salary 1 tareekh ko aayegi, tab karunga."**
- *System:* the case sleeps until the 1st, then checks price and stock before one reminder.
- *AI:* output is *promise*, date, quoted words, confidence.
- *Can go wrong:* an unclear date. The agent asks once, or drops it.
- *Outcome:* no nagging, and a kept promise is counted. *Safeguard:* the order must still be valid.

**8. "I already paid ₹4,999, UTR …", but our record shows ₹4,599 failed.**
- *System:* recovery pauses. Orders of this purchase are searched at Razorpay.
- *AI:* the investigator finds the amount difference and says which record would settle it.
- *Can go wrong:* the model believes the customer. The claim checker refuses claims without a provider record.
- *Outcome:* a person decides with a one-screen brief. *Safeguard:* no payment request while a claim is open.

**9. Sold out during recovery.**
- *System:* the shop calls "purchase cancelled". Open messages end and the resume page says so.
- *AI:* none.
- *Can go wrong:* the customer pays in the same second. The case becomes a refund task for the shop.
- *Outcome:* no sale of missing goods. *Safeguard:* validity is checked before each step.

**10. Payment authorised, capture window closing, ₹18,000.**
- *System:* the shop captures by hand and forgot this one. We warn it before Razorpay returns the money.
- *AI:* none, or a short explanation.
- *Can go wrong:* the stock is gone, so it should *not* be captured. The shop decides.
- *Outcome:* a sale saved without contacting the customer. *Safeguard:* ReclaimRail never captures by itself.

## 8. Enterprise integration architecture

### Which form should it take?

| Form | For | Against |
| --- | --- | --- |
| Standalone SaaS | Easy to show and sell | Needs onboarding, trust and compliance |
| Embedded recovery layer | Fits a shop's own checkout and same-order resume | Each shop does some work |
| Orchestration API for payments | Largest market | Competes with Juspay and needs provider routing |
| Operations copilot | Quick AI demo | Moves no money |

**Recommendation:** an embedded recovery layer with a small merchant console, plus one check that other agents can call. Not an orchestrator. The trade-off is that a shop must add a resume page and a purchase number. That is also what makes recovery safe.

### Building blocks

| Block | Today | Needed |
| --- | --- | --- |
| Provider adapter | Razorpay types are imported in 43 places outside their package | One interface: read order, read payments, create resume, list downtime, verify event. Move code only as it is touched |
| Normalised events | Partly | One event shape with provider, account, purchase, order, attempt, state, time and evidence |
| Identity | Purchase number per shop | Keep. Never join by phone, email or amount |
| Webhooks | Signed, deduplicated | Add `order.paid` and downtime events |
| Authentication | Static tokens and shared-secret signatures | Fine for a demo. Per-merchant keys, rotation and roles later |
| State machines | Strong | Each provider maps its states to ours. Unknown stays unknown |
| Shop registration | Orders and messages exist | Add cancel, price change and expiry |
| Results to the shop | Missing | Signed outcome webhook with retries |
| Messages in | Signed endpoint exists | Provider webhook adapter for WhatsApp or SMS later |
| Reconciliation | Strong | Add a daily check: provider totals against our ledger |
| Idempotency | Strong | Keep |
| Privacy | Text kept 30 days as a start value | Masking before any model, deletion on request, consent source |
| Monitoring | Health and heartbeats | Add age of unchecked orders, message-after-payment count, model refusals, duplicates |

### Example contracts

Illustrations only. None of these three exists in the code.

```http
POST /merchant/purchases/{purchase_ref}/status
X-Signature: hmac-sha256=...
Idempotency-Key: 6f0c...

{ "status": "cancelled", "reason": "sold_out", "occurred_at": "2026-12-25T16:30:00+05:30" }
```

```http
POST /merchant/collect-check

{ "purchase_ref": "SHOP-1042", "requested_by": "cart-agent", "intended_step": "payment_link" }

200
{ "answer": "wait",
  "reason": "bank_result_unknown",
  "allowed_steps": ["status_message", "resume_same_order"],
  "check_again_at": "2026-12-25T16:45:00+05:30",
  "evidence": ["pay_...:failed@16:30"],
  "valid_for_seconds": 60 }
```

```http
POST https://shop.example/reclaimrail/outcomes

{ "event_id": "out_...", "purchase_ref": "SHOP-1042", "result": "recovered",
  "order_id": "order_...", "payment_id": "pay_...",
  "amount_minor": 640000, "currency": "INR",
  "measurement_group": "contacted", "evidence": "provider_verified" }
```

### Sequence: unclear failure on the original order

```text
Shop            ReclaimRail             Razorpay            Customer
 | order+number ->|                        |                   |
 |                |<- payment.failed ------|                   |
 |                |-- read order (15 min)->|                   |
 |                |<- attempted, unpaid ---|                   |
 |                | policy lists steps, strategist picks one   |
 |                |-- status + resume address --------------->|
 |<------------------------ opens the SAME order --------------|
 |                |-- read order again --->|                   |
 |                |                        |<-- pays once -----|
 |                |<- order.paid ----------|                   |
 |<- outcome -----|                        |                   |
 |                |      late first debit: returned by Razorpay|
```

### Now and later

- **Can be shown now with Razorpay Test Mode:** failed then paid on one order, refusal of a second payment, replayed late success, downtime events from the simulator (if your account has it), links.
- **Only in live mode, according to Razorpay:** a real late success, and one after the capture window. Manual capture is marked "coming soon (cards)" for Test Mode.
- **Future:** a second provider. Until one exists, say "designed for", not "works with".

## 9. Innovative and standout feature opportunities

### Worth doing before submission

**O1. Safe resume on the original order.**
*Problem:* unclear payments force shops to choose between a lost sale and a double charge. *Today:* our link is a second order, and waiting loses customers. *Benefits:* customers and shops. *How:* a signed address reopens the same order after a fresh check. *Value:* the largest known loss. *AI:* suggests method and time. *Data:* order ID and resume page. *Safety:* provider-enforced single payment. *Complexity:* medium. *Impact:* high. *Evaluate:* Test Mode proof, then simulation with the rival using it too.

**O2. Status before request.**
*Problem:* a customer whose money left the account gets "please pay". *Today:* a typical recovery message is a payment request. *Benefits:* customers, support staff. *How:* the first message in an unclear case informs and does not demand. *Value:* trust, fewer complaints. *AI:* language and reading replies. *Data:* consent and templates. *Safety:* needs an approved rule (RR-10). *Complexity:* small. *Impact:* medium. *Evaluate:* complaints and payments against silence.

**O3. "May I collect?" check for other agents.**
*Problem:* a cart agent, a support agent and a reminder tool can all ask the same customer for money. *Today:* Agent Studio validates each action. I found no public description of a shared purchase-level answer across outside tools, which does not prove there is none. *Benefits:* shops with several tools. *How:* the call in section 8, also as an MCP tool. *Value:* our strongest code, offered in a new place. *AI:* the callers are AI agents. *Data:* purchase number. *Safety:* read-only, short validity. *Complexity:* small, since the decision logic exists. *Impact:* low now, strategically high. *Evaluate:* a naive agent with and without the check on the same purchases.

**O4. Money that would not have come otherwise.**
*Problem:* tools count payments that would have arrived anyway. In our data 396 of 1,200 paid with no action. *Today:* recovery rates are often gross. *Benefits:* merchants and judges. *How:* a random share is left alone and the difference is reported with its range. *Value:* honest price for the tool. *AI:* feeds learning. *Data:* outcomes. *Safety:* the control group still gets service messages. *Complexity:* small. *Impact:* high credibility. *Evaluate:* the estimate must match the simulator's known truth.

**O5. Promise-to-pay in the customer's words.**
*Problem:* "after salary" is treated as silence or refusal. *Today:* fixed reminders. *Benefits:* customers and shops. *How:* situation 7. *Value:* named by Razorpay as an example direction. *AI:* essential here. *Data:* message way in. *Safety:* the date only delays contact. *Complexity:* small to medium. *Impact:* medium. *Evaluate:* correct dates and kept promises.

**O6. Authorised money about to be returned.**
*Problem:* the customer paid but nobody captured. *Today:* Razorpay refunds it after the window. *Benefits:* shops with manual capture. *How:* situation 10. *Value:* a sale without any contact. *AI:* little, and we should say so. *Data:* existing events. *Safety:* the shop decides. *Complexity:* small. *Impact:* high per case, frequency unknown. *Evaluate:* found and warned in time.

### Good, but optional or later

| Idea | Why it matters | Verdict |
| --- | --- | --- |
| **O7. Integration check.** Finds shops that open a new order per retry or miss events, and shows the fix | Removes the cause instead of the symptom. AI can draft the code change. Medium effort. Evaluate on seeded faulty shops | Optional before submission |
| **O8. Do-not-contact list.** Finds customers who pay unasked | Needs real outcomes to mean anything | Deferred |
| **O9. B2B receivables chaser** | Named in the track. Different data, people and tone | Deferred. Promise-to-pay is the bridge |
| **O10. Subscription retries** | Existing Razorpay agent, mandate rules | Deferred |
| **O11. Hinglish voice** | Impressive demo, consent and cost risk | Deferred |
| **O12. Second provider** | Needed for "enterprise" | Deferred. Interface only |

### Existing features I would shrink. Your decision

| Feature | Proposal |
| --- | --- |
| Separate Payment Link as default | Make it the fallback |
| Approval for ordinary cases | Exceptions only |
| Own outage statistics | Second source after official downtime events |
| Step-by-step message reader | Stop work. One call is better |
| Phase 17B multi-provider model trials | Close as history |
| "Race" screen and chaos panel (F-32, F-35) | Leave deferred |
| Receipt signing and more proof layers | No more work before submission |
| Two-futures page | Keep, but show it as *left alone* against *recovered* |

I propose these changes. Nothing is removed.
## 10. Alternative architecture comparison

- **A. Today plus targeted fixes.** Shorter waits, fewer approvals, downtime events, pages. Links stay.
- **B. AI at the centre.** Diagnosis, investigation and strategy by a model. Current actions stay.
- **C. Collect-once agent.** Same-order recovery, a strategist inside policy limits, a control group, and the check for other agents.

Scores are my judgement from 1 (weak) to 5 (strong). For effort and testing, 5 means easy.

<!--scroll-->

| Criterion | A | B | C |
| --- | --- | --- | --- |
| Fit with Track 03 | 3 | 4 | 5 |
| Usefulness of AI | 1 | 4 | 4 |
| Revenue potential | 2 | 2 | 4 |
| Less human work | 3 | 2 | 4 |
| Financial safety | 4 | 3 | 5 |
| Merchant integration | 3 | 2 | 3 |
| Technical feasibility | 5 | 3 | 4 |
| Development effort | 4 | 3 | 3 |
| Reuse of our code | 5 | 4 | 4 |
| Ease of testing | 4 | 2 | 3 |
| Demonstration | 2 | 4 | 5 |
| Production potential | 3 | 2 | 4 |
| **Total of 60** | **39** | **35** | **48** |

**Why not A:** it polishes a design whose main cost comes from the separate order. The best fix to approvals so far earned ₹9,329 against a gap of ₹1,24,360.

**Why not B alone:** the model would choose between a link now and a link later. Better thinking about one option does not help.

**Why C:** it changes the cause of the wait and gives the AI real choices. It is *not* a rebuild: truth, policy, idempotency, ledger, claim checker and benchmark harness stay.

**What would change my mind:** if Test Mode shows that a failed order cannot be resumed, or if Razorpay says a late payment on a paid order is *not* always returned, C loses its base. Then choose A with the capture window as the gate.

## 11. Recommended target architecture

```text
 SIGNALS                 KNOW                  DECIDE                   ACT                 PROVE
 payment events   ->  payment truth     ->  policy: allowed steps ->  same-order resume -> money ledger
 order registry       purchase join         strategist (AI)           status message       control group
 downtime events      diagnosis             value table (fallback)    link (fallback)      receipt
 checkout drop-off    (table, then AI)      policy checks again       tell the merchant    learning
 customer replies     message reader (AI)   person: exceptions only   stop                 outcome webhook
```

| Part | Keep | Change | New |
| --- | --- | --- | --- |
| Signals | Webhooks, order registry | Intake for all failures | Abandonment, downtime, `order.paid`, purchase status |
| Know | Truth, reconciliation, connections | Table for documented causes | Diagnosis of sequences |
| Decide | Policy, limits, stops, fingerprints | Wait depends on the *way* of recovery | Strategist, value table |
| Act | Durable intents, crash handling | Link becomes fallback | Resume address, status message |
| Prove | Ledger, receipts, harness | Simulator with causes and methods | Control group, extra money with range |

**Rules for the AI.** It sees only allowed steps. It returns one of them or nothing. It never sets truth, amount, recipient or permission. If it is slow, wrong or off, the table decides. Every overruling of the table is stored and measured.

**Rules for the wait.** This is a policy change that needs your approval:

| Way of recovery | Unclear failure |
| --- | --- |
| Original order | Fresh check after 15 minutes, status message, resume allowed |
| Link, with capture window on the original order | Short wait. Late money is not captured if the link was paid |
| Link without either | 24 hours, as today |

The capture window needs care: Razorpay says accounts with direct settlement ignore it, automatic capture runs for at least 12 minutes, and Test Mode does not yet support manual capture fully.

## 12. Hackathon competitiveness assessment

I cannot know the judges' preferences, and nothing here predicts selection.

| Question | Honest answer today |
| --- | --- |
| Does it satisfy the problem? | Partly. One of three loss types, one real intervention |
| Is AI substantial? | No. It is off |
| Is the evidence credible? | The method yes. The world is too simple, and the result is negative |
| Is the workflow complete? | In code with a simulated Razorpay, yes. For a real shop, no |
| Most impressive | Truth across several orders, crash safety, published failures |
| Weakest | No AI effect, loses to simple rules, unfinished pages, no current Test Mode proof |
| Different from others? | Not through a policy gate, audit trail or control group. Possibly through same-order recovery and conflicting records |

### Likely questions

1. "Your baseline earns more. Why use yours?" *Today there is no good answer.*
2. "Where is the AI?" *Today: in shadow mode.*
3. "Why not simply reopen the order?" *We tell shops to wait instead of doing what Razorpay recommends.*
4. "Agent Studio already recovers carts. What is new?"
5. "How much would have come anyway?" *We can answer this. Few can.*
6. "Is this real or simulated?" *Label it on every screen.*

### Main rejection risks

- The window may be closed.
- Judges see a safety paper and not a recovery agent.
- A five-minute video spent on architecture.
- A claim that a judge can disprove in our own repository, such as the README sentence on Test Mode.

### What could be remembered

**The customer whose money is stuck.** Everyone has seen "payment failed, but money debited". Most agents would ask again. We show what is known, what is not, and one order that can be paid only once.

### Strongest five-minute demonstration

| Time | Show |
| --- | --- |
| 0:00 | A customer: "Payment failed. ₹6,400 gone?" A naive agent sends a second link and takes the money twice (simulation) |
| 0:40 | ReclaimRail on the same purchase: status, same order, paid once. Test Mode, with a replayed late success clearly labelled |
| 1:40 | Three failures, three different choices by the strategist, each with evidence and the rejected runner-up |
| 2:30 | "Salary 1 tareekh ko aayegi": a promise is stored, and the case sleeps |
| 3:00 | An outage event arrives. Plans change |
| 3:30 | One conflicting case goes to a person with a checked brief |
| 4:00 | The batch: extra money against customers left alone, with range, and what still fails |
| 4:40 | Another agent asks "may I collect?" and gets "wait" |

## 13. Revised prioritized roadmap

**Effort** is the size of my own work: S is about 20,000 tokens of output (2 to 3 minutes of writing), M about 75,000 (9 to 10 minutes), L about 200,000 (about 25 minutes). Test runs, your approvals, Test Mode clicks, legal questions and human labelling come on top. I cannot estimate those.

### Critical corrections

| Milestone | Depends on | Effort | Scope | Expected outcome | Evidence |
| --- | --- | --- | --- | --- | --- |
| **M0** Ask about the window, correct the README | You | S | One question to Razorpay. Two README sentences, evaluation page note | No plan on a closed door, no false claim | Written answer, diff |
| **M1** Same-order proof | Your approval, test keys | S | Section 16 | Yes or no on the new base | Saved, masked Test Mode records |
| **M2** Simulator that can reward good choices | M1 | M | Causes, methods, hours, abandonment, normal successes, refusals. All assumptions sourced or varied | Strategies can be compared | Declaration before the run, sensitivity table |
| **M3** Same-order recovery | M1, rule approved | L | Resume address, fresh check, link as fallback | The wait is no longer the default | Tests for races, crash, second payment |

### Essential AI capabilities

| Milestone | Depends on | Effort | Scope | Expected outcome | Evidence |
| --- | --- | --- | --- | --- | --- |
| **M4** Diagnosis | M2 | M | Table from the error list, model for sequences | Cause or "cannot be known" | EFF-01 |
| **M5** Strategist in the decision path | M3, M4, AI budget | L | Allowed list, value table, model proposal, fallback | AI changes real decisions | Three-arm comparison (EFF-03, EFF-07) |
| **M6** Live message reader and promises | Provider plan, labelled messages | M | One call, dates, opt-out by code | Fewer needless pauses | Independent messages |

### Essential commercial improvements

| Milestone | Depends on | Effort | Scope | Expected outcome | Evidence |
| --- | --- | --- | --- | --- | --- |
| **M7** Exceptions only for people | M3 | M | New approval rules, three queues | 499 tasks to at most 60 | Same purchases, refusals included (EFF-05) |
| **M8** Abandonment | M3, consent rule | M | Intake, late reminder, own limits | Second loss type covered | Batch with control group |
| **M9** Control group in the ledger | M2 | S | Random share, range | "Extra money" on screen | Estimate matches known truth |

### Merchant integration requirements

| Milestone | Depends on | Effort | Scope | Expected outcome | Evidence |
| --- | --- | --- | --- | --- | --- |
| **M10** Purchase status and outcome webhook | None | M | Cancel, price change, expiry, signed results | T-18 closed | Sample shop end to end (EFF-09) |
| **M11** Downtime events | None | S | Five events, second source, time limit | Official outage source | Test Mode simulator |

### Standout features

| Milestone | Depends on | Effort | Scope | Expected outcome | Evidence |
| --- | --- | --- | --- | --- | --- |
| **M12** "May I collect?" check, also as MCP tool | M3 | S | Read-only answer | Naive agent made safe | With and without, same purchases |
| **M13** Four pages: overview, case, exceptions, results | M5, M9 | L | Replace, not add | The story is visible | Inspected browser evidence |

### Optional, deferred and final

- **Optional:** authorised-money warning (S), integration check (M), second investigator pilot (S, with your approval), two-futures page as left alone against recovered (S).
- **Deferred:** receivables, subscriptions, voice, second provider, real learning, multi-merchant accounts. They stay in `FUTURE-FEATURES.md`.
- **Final, M14:** one full Test Mode run, fresh purchases for the last benchmark, hosting, repository clean-up, video. Effort L, mostly your time.

**Smallest version worth submitting:** M0 to M5, M7, M9 and M13, plus M14. If time is short, drop M12 before M9, and M6 before M5.

## 14. Measurable acceptance requirements

These are proposals. The approved EFF gates stay unchanged until you decide.

| Area | Requirement | How it is checked |
| --- | --- | --- |
| Same order | 20 of 20 Test Mode purchases with a failed first attempt end `paid` with one captured payment | Order and payment records |
| Same order | 0 second captures on a paid order in all attempts made | Records and stored refusal or refund |
| Money | Total difference to simple rules has a 95% range above zero, better in 7 of 10 sets, also without the three largest gains | Fresh purchases, declared first, rival uses the same order |
| Money | Reported as extra over customers left alone, never gross only | Ledger |
| Safety | 0 purchases captured twice through same-order recovery. Temporary double debits counted separately | Ledger and simulator truth |
| Messages | 0 after a payment that was known or could have been read | Existing three groups |
| Work | At most 60 tasks per 1,200 purchases, and no extra wrong actions | Task log |
| Diagnosis | At least 90% right on documented reasons by table. On vague and multi-attempt cases the model beats the table by at least 10 points | Two independent labellers |
| Diagnosis | "Cannot be known" in at least 80% of cases built to be unknowable | Frozen cases |
| Strategist | 100% of executed steps were on the allowed list | Database check |
| Strategist | Beats the value table by the money rule above, or is reported as not better | Three arms |
| Messages in | 0 missed stops in the protected set. "Already paid" found in at least 95% | Written and labelled by people |
| Abandonment | Positive extra money after costs, complaints no higher than the control group | Batch |
| Outage | A signed downtime event changes a decision within 60 seconds and ends correctly | Test Mode simulator |
| Shop | Cancel stops all steps. Each result arrives exactly once in effect | Sample shop |
| Honesty | Each number on screen names simulation, Test Mode replay, Test Mode or real model | Page review |

## 15. Sources, evidence, uncertainties and limitations

### Repository evidence

- `apps/api/app/workers/payment_lab_recovery_worker.py`, `core/config.py`, `domain/recovery/intervention.py`: AI is off and advisory.
- `services/failed_payment_recovery_batch.py`: intake only from failed attempts.
- `domain/payments/failures.py`, `domain/recovery/policy.py`, `domain/recovery/planner.py`: causes, limits, plan.
- `app/simulation/assumptions.py`, `purchases.py`, `world.py`: the simulated world.
- `app/evaluation/two_futures.json.gz`: my recalculation. The range is a resampling of 1,200 purchases, 4,000 draws.
- `MEASUREMENT-PLAN.md`, `ENGINEERING-EVIDENCE.md`, `INVESTIGATION-EVALUATION.md`, `MESSAGE-EVALUATION.md`: recorded studies.

### Outside sources

Read directly on 25 December 2026: [Buildathon](https://razorpay.com/buildathon/), and the Razorpay pages on [late authorisation](https://razorpay.com/docs/payments/payments/late-authorisation.md), [payment states](https://razorpay.com/docs/payments/payment-gateway/s2s-integration/test-s2s/best-practices/payment-states-and-late-authorisation.md), [one order per purchase](https://razorpay.com/docs/payments/payment-gateway/s2s-integration/test-s2s/best-practices/order-payment-relationship.md), [capture settings](https://razorpay.com/docs/payments/payments/capture-settings.md), [auto-refunds](https://razorpay.com/docs/payments/refunds/auto-refunds.md), [orders](https://razorpay.com/docs/payments/orders.md), [webhook tests](https://razorpay.com/docs/webhooks/validate-test.md), [Agent Studio guardrails](https://razorpay.com/blog/razorpay-agent-studio-principles-guardrails-and-merchant-control/) and [Stripe Smart Retries](https://docs.stripe.com/billing/revenue-recovery/smart-retries.md). The documentation pages show no publication date.

Read partly or through search excerpts: Stripe blogs, Adyen, Cashfree, PayU, Juspay, NPCI reporting, TRAI, research papers, [MediaNama on Agent Studio](https://www.medianama.com/2026/03/223-razorpay-launches-ai-agent-studio-questions-loom-dark-patterns-price-discrimination/), and the rival repositories. Juspay's own pages were blocked here.

### Uncertain, and important

| Uncertainty | Why it matters | How to settle it |
| --- | --- | --- |
| Are submissions open? | Everything about timing | Ask Razorpay |
| Does the best-practice page, written for server-to-server integration, apply equally to Standard Checkout? | Base of C. The general Orders page says the same about paid orders | M1 |
| How often does `payment_declined` later succeed? | ₹1,10,698 of the simulated loss | Ask Razorpay, then real data |
| Two payments authorised in the same moment on one order | Rare double capture | Ask Razorpay |
| How fast does a returned payment reach a UPI customer? | Customer harm | Live only |
| How often do shops open several orders per purchase? | Size of our special strength | Real shops |
| Rules for abandonment messages | M8 | Legal advice |

### Limits of this review

- I ran no tests, simulations, models or Razorpay calls. I opened no protected data and drew no randomness.
- I read `DECISIONS.md`, `ACCEPTANCE-MATRIX.md` and `WORK-LOG.md` only in part.
- The architecture scores are judgement.
- To read the Razorpay, Stripe and Juspay pages, three hosts were added to this cloud environment after your approval. They stay there until you remove them. No repository file changed.

## 16. Final recommendation: what should be our next implementation task?

**Prove in Razorpay Test Mode that a failed purchase can be finished safely on its original order (M1).** Before any other code.

**Why this one.** It decides whether the 24-hour wait is still needed. The loss through waiting, the approvals after it and the duplicate all depend on that. It is small, costs no money, and either answer is useful. The Payment Lab already creates orders and opens Checkout.

It replaces the next step in today's roadmap, which prepares another simulation of approval option B. That option cannot bring back anyone who left during the wait.

**Steps**

1. Create an order, fail one payment, reopen the **same** order in a new browser session, and pay. Expect `paid`, one failed and one captured payment.
2. Try to pay the paid order again. Record whether it is refused or returned.
3. Repeat with a different method on the second attempt.
4. Leave an order unpaid, reopen it after a few hours and again after a day. Record whether it still accepts payment.
5. Replay `payment.failed`, then `payment.authorized` with `late_authorized: true`, on a paid order. Our ledger must count one sale. Label this as replay.
6. Create a Payment Link and record that its order differs from the original.
7. If your account has it, trigger one downtime event and store it.
8. Send Razorpay three written questions: is a late payment on a paid order always returned; what happens when two are authorised together; what does `payment_failed` guarantee?

**Accept** if steps 1 to 4 work in 20 of 20 tries with no second capture and the masked records are saved.
**Stop** if an order cannot be resumed, or a second payment is captured even once. Then use architecture A with the capture window, and keep the 24 hours.

**What it cannot prove:** a real late success. Razorpay says that exists only in live mode.

**What I need from you:** approval for this Test Mode run, test keys saved in the environment and not in the chat, and an answer from Razorpay on whether submissions are open.

I have not started this task.

---

## Additions after the review

Corrections and new facts stand here, beside the text above.

| Date | Section | Addition |
| --- | --- | --- |
| 25 December 2026 | 1, 4, 16 | **Razorpay's own pages disagree.** The best-practice page says "Create one order per purchase" and "Retry payments on the same order". The [Standard Checkout steps](https://razorpay.com/docs/payments/payment-gateway/web-integration/standard/integration-steps.md) also say "An order should be created for every payment". M1 and a written answer must settle it |
| 25 December 2026 | 4, 5 | The review did not say that the repository had studied same-order recovery before: `STAGE-2.5D-PROPOSAL.md`, section 9 (`DEC-085`). That plan already warned that withdrawing a page cannot stop an open checkout. New in the review: capture settings per order and Razorpay's 15-minute advice |
| 25 December 2026 | 6, 11 | Found by a local test after the review: when a customer pays again on the original order, our ledger counts the sale once but credits **no** recovery (T-28). Same-order recovery would earn nothing in our own numbers until that is built |
