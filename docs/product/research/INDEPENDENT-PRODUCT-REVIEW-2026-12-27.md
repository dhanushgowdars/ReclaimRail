# ReclaimRail: independent product, intelligence and competitive review

27 December 2026. Code read at `main` `c1dcddc` and at the head of the open [pull request 31](https://github.com/dhanushgowdars/ReclaimRail/pull/31) (`4fb3f25`). Nothing in the repository was changed, nothing was run against Razorpay or an AI provider, and no protected data or drand value was opened.

Labels used throughout: **[F]** fact read in the code or on a cited page, **[O]** experimental observation (always simulation, real model on invented data, or Test Mode, named each time), **[A]** my assumption or inference, **[P]** proposal for the owner.

## 1. Executive verdict

**ReclaimRail is a well-engineered payment-safety backend that does not yet work as a recovery product, and its claimed differentiators are now common in the field.** Continue the M0–M14 plan with targeted amendments; do not start another roadmap.

Six findings carry this report. The first four are new or sharper than the 25 December review.

1. **In its default configuration the product recovers nothing for a real shop.** [F] Real failed payments are ingested and projected, but cases open only when `recovery_general_intake_enabled` is on, and it defaults to `False` (`apps/api/app/core/config.py:196`). Its only caller is `payment_lab_recovery_worker.py:220`.
2. **No AI touches any decision.** [F] `provider = None` is hard-coded in the worker (`payment_lab_recovery_worker.py:78`). The message reader has only `off` and `recorded` modes. About 3,300 lines of model integration have no runtime effect.
3. **The field has caught up with the differentiators we name.** [F] A search found 45+ public Track 03 repositories. The strongest already show a randomised holdout with confidence intervals, a hash-chained ledger, a hosted demo, a video and real Test Mode payments. Razorpay itself now ships Cart Recovery, Payment Retry and Drop-off Recovery agents.
4. **The recovered money never reaches the shop's order system.** [F] A paid recovery link lands on a different Razorpay order, and the only way a shop learns of it is a pull endpoint. A sale the shop cannot fulfil is a refund waiting to happen.
5. **The 24-hour hold is mispriced by orders of magnitude on the project's own assumptions.** [A] See section 7. The fix is the route (original order), not removing the safeguard.
6. **Whether submissions are still open is unknown, and it changes the goal.** [F] The official page shows no deadline. Third-party pages give 5 September 2026, internships start "from September", and most rival repositories were last pushed between 21 August and 5 September. M0 has not been answered.

What remains rare, and is real in the code: purchase-level payment truth across orders, late-authorisation and duplicate protection, and reconcile-before-retry on provider actions. No commercial product or rival repository I found markets these.

## 2. Current implementation assessment

### Size and shape [F]

| Measure | Value |
| --- | --- |
| Backend application code | 75,877 lines; 45 endpoints, 43 models, 40 migrations, 9 workers |
| Tests and studies | 57,915 lines; 2,427 backend tests passing in CI |
| Simulation and evaluation code | 16,806 lines |
| Frontend | 4,862 lines of TypeScript; 10 routes |
| Documents | about 166,000 words; 197 recorded decisions |
| Commits | 221, of which 48 on 24–25 December |

### One merchant workflow, traced through the code

| Step | State | Evidence |
| --- | --- | --- |
| Signed webhook, stored once, outbox, Redis stream | Connected | `routes/webhooks.py:121`, `services/webhook_ingestion.py:60-83` |
| Payment state, purchase grouping, versioned truth | Connected | `services/payment_projector.py:321-386` |
| A recovery case for a real failure | **Off by default** | `config.py:196`; also needs an evidence reference, a fingerprint key and consent in the order notes |
| Decision | Rules only: wait, or one link | `domain/recovery/planner.py:213`, `policy.py:159` |
| Hold | 24 hours unless the reason is `incorrect_pin` or `insufficient_funds` | `domain/payments/failures.py:40` |
| Approval | Needed at ₹10,000 and above, and for every unclear failure after the hold | `services/recovery_approval_service.py:171-174` |
| Action | A new Razorpay Payment Link | `services/recovery_action_executor.py` |
| Message | Razorpay's own SMS or email template; no WhatsApp | `domain/recovery/contact_permission.py:10` |
| What the customer reads | "ReclaimRail recovery for payment pay_…" | `recovery_action_executor.py:755` |
| Paid link to ledger to receipt | Connected | `services/recovery_outcome_batch.py:203-388` |
| Result back to the shop | Pull endpoint only | `POST /merchant/recovery-receipts/query` |

### Connected, partial, isolated

| Class | Components |
| --- | --- |
| Connected and tested with a simulated Razorpay | webhooks, truth, purchase grouping, policy, fact-bound approvals, crash-safe link creation, pre-contact check, link withdrawal on late success, ledger, receipts, outage pause and staged restart, order registration |
| Built, gated or without a way in | general intake; customer messages (only a signed relay endpoint the shop must call); on-request investigator (off, shadow, advice only) |
| Not connected to the runtime | `domain/payments/diagnosis.py` and `integrations/razorpay/error_catalog.py` (imported only by the simulation); Gemini planner and investigator; Mistral |
| Simulation only | original-order recovery, abandoned checkout, cancellation and expiry, expected-value selection |
| Does not exist | AI Recovery Strategist (`simulation/commercial/strategies.py:398-410` raises "not built"), MCP or agent API, multi-tenancy, hosted deployment, Dockerfile |

### Evidence by kind [O]

- **Test Mode:** one recovery of ₹10,001 on 2 September with an older version, raw files not kept. M1: a failed order was paid later on 2 of 2 orders, never two captures. Delayed reopening was pending and the link test inconclusive when the documents were last updated.
- **Simulation, 1,200 known purchases:** ₹240,199 above doing nothing against ₹364,559 for simple rules; 1 caused double payment against 5; 499 tasks for a person against 31.
- **Simulation, M2 smoke run, 120 checkouts:** every range contains zero. I recomputed the saved sensitivity file: the simplest fixed-rule arms are named as leader in 46 of 51 worlds, and the link arm and the original-order arm are identical in every world.
- **Real model, invented data:** one-call message reader 31 of 40 exactly right against 9 of 40 for rules. Investigator 1 of 6 accepted, no added value.

Two smaller defects found in passing [F]:
- The fallback outcome poller is throttled to one link every 120 seconds (`workers/recovery_outcome_worker.py:104,136`), overriding its settings. That is about 720 links a day if webhooks are missed.
- No test drives the real multi-process path from a signed HTTP webhook through Redis and the workers to the ledger.

## 3. Competitive comparison

### Razorpay itself [F, from official pages]

| Capability | What it does | Source |
| --- | --- | --- |
| Failed Payments Recovery | Sends payment links over WhatsApp, SMS and email after a checkout failure; "up to 20%", method not stated; pages dated 2023–24 | [blog](https://razorpay.com/blog/razorpay-failed-payment-recovery/) |
| Intelligent Payment Retry | Suggests another method at checkout from error, downtime and preference signals | [blog](https://razorpay.com/blog/razorpay-intelligent-payment-retry/) |
| Agent Studio | Cart Recovery, Payment Retry, Drop-off Recovery, Subscription, EMI and SIP recovery agents; consent checks, audit log, review-first mode | [catalogue](https://razorpay.com/agent-studio/), [guardrails](https://razorpay.com/blog/razorpay-agent-studio-principles-guardrails-and-merchant-control/) |
| Agentic Dashboard | "Active revenue recovery for failed payments" with a one-click WhatsApp link | [blog](https://razorpay.com/blog/razorpay-agentic-platform/) |
| MCP server | 39 to 45 tools, including `fetch_order_payments` and `create_payment_link` | [repository](https://github.com/razorpay/razorpay-mcp-server) |
| Same-order guidance | "Retry only if no payment is in progress or captured"; reconcile orders still open after 15 minutes | [best practices](https://razorpay.com/docs/payments/payment-gateway/s2s-integration/test-s2s/best-practices/retries-and-idempotency.md) |
| Downtime | Five webhooks and a fetch API by method, bank and severity | [docs](https://razorpay.com/docs/payments/payment-gateway/rainy-day/downtime.md) |

None of these pages publishes incremental lift, a frequency cap, or anything about duplicate payments.

### Other Track 03 entries [F for existence; every number self-reported and synthetic]

| Repository | What it shows |
| --- | --- |
| [Overwatch](https://github.com/adhithyyaa/Buildathon-2026) | 20% randomised holdout, bootstrap interval, A/A-tested estimator, hash-chained ledger with a database trigger, uplift and conformal models, hosted demo, video, two real ₹1 Test Mode payments |
| [divyanshg03](https://github.com/divyanshg03/razorpay-ai-revenue-recovery) | Three arms with intervals, replayable ledger, state re-read before every action, local model parsing replies; lists duplicates as an open issue |
| [Rebound](https://github.com/DASOCIALLAB/rebound-razorpay-track03) | Optimises for zero false chases; idempotent link creation with a fault drill |
| [recoup (RITHAN)](https://github.com/RITHAN-SIVASAMY/recoup) | Publishes a null result; promise-to-pay from call transcripts |
| [recoup (Ovais)](https://github.com/Ovais-Maker/razorpay-buildathon-recoup) | Reports its heuristic beat a Claude model at choosing the step |

### Elsewhere [F unless marked]

- Dedicated recovery vendors (Stripe Smart Retries, Recurly, Butter, FlexPay, Slicker) are subscription and card-on-file only. Stripe Smart Retries does not retry India-issued cards ([docs](https://docs.stripe.com/billing/revenue-recovery/smart-retries)).
- Cashfree reportedly has a recovery agent and an AI voice call within 60 seconds of a failure; Juspay suggests another method at checkout. Both read from search extracts only.
- Indian D2C shops typically use Shopify with a WhatsApp provider and a timed three-message coupon flow.

### Where ReclaimRail stands

| Capability | Field | ReclaimRail |
| --- | --- | --- |
| Policy gate, audit chain, stop rules, consent | Table stakes | Strong, but no longer distinctive |
| Control arm and honest lift | In the top entries | Simulation only; no control group in the product |
| Hosted demo, video, working AI | In the top entries | **Behind**: none exists |
| WhatsApp, voice, branded messages | Razorpay and vendors | **Behind**, and not worth chasing |
| Purchase-level truth across orders | Not found elsewhere | **Ahead**, verified in tests |
| Late-authorisation and duplicate protection | Not found as a feature anywhere | **Ahead**, verified in tests and replay |
| Reconcile before retry on a lost provider answer | One rival has a drill | **Ahead** |
| Receipts bound to provider evidence | Not found | Ahead in the backend, invisible in the product |

## 4. Existing strengths worth preserving

- The truth resolver, the purchase record and the single recovery slot enforced by the database.
- Durable intents with a deterministic reference and a search before any retry.
- Approvals bound to the facts the person saw.
- The fresh read of every known order before a message (invariant 31).
- The ledger that counts a purchase once and names "link withdrawn" and "possible double payment" honestly.
- The evidence labels, and the habit of publishing losses. The README table of verified results is better labelled than any rival's.
- The claim checker: nothing wrong was accepted in either pilot.
- The M2 fairness design: one shared gate, the same luck for all, and a test proving that no approach earns anything when messages have no effect.

## 5. Critical weaknesses and overlooked risks

### Not in the earlier review, or understated there

1. **Fulfilment gap.** [F] `PurchaseStatus` knows only paid and unpaid, and the shop gets no push. With a link, the payment sits on an order the shop's system has never seen. AR-10 covers this but is P1 at M10. It belongs with M3, because on the original order Razorpay's own `order.paid` event reaches the shop's existing handler.
2. **The riskiest integration is scheduled last.** [F] Today's version has never run against Razorpay (T-17), there is no multi-process test, no Dockerfile, a Windows-only launcher, a dev-mode web server and a tunnel whose address changes. M14 gives all of that, plus the video, two days.
3. **The customer-facing surface is unbranded.** [F] An SMS from Razorpay about "ReclaimRail recovery for payment pay_…" names neither the shop nor the order. [A] To a customer that reads like phishing. The simulator's 35% response rate assumes this away.
4. **The planned strategist cannot be evaluated credibly in our simulator.** [A] The hidden cause-to-success table in `assumptions.py` was written from the same common-sense priors a language model holds. A model that "beats the table" there would mostly show that it guessed the author's assumptions. The value table has the mirror problem: it is trained inside the world it is tested in.
5. **Approvals have no notification.** [F] No code tells a person that a request waits. [O] In simulation 360 of 434 answers came after the customer had left, and 23 of 30 in the M2 smoke run.
6. **The schedule is not realistic.** [A] Fifteen milestones in fifteen days, each needing its own approval, with M1 unfinished and M2 unreviewed on day three. Stage 4 has one day against a 1,954-line stylesheet and six backend features without a page.
7. **Process cost.** [F] Eight documents must be updated after every task. [A] The 429 on the M1 link test became "inconclusive, not retried" by decision, leaving a basic question open that one more Test Mode call would answer.

### Already known, still open

- AI off, one real intervention, abandonment and receivables absent (T-21, T-23, T-24).
- 2 of 1,171 simulated messages went out after a payment on an unreported order.
- Receipts are hashed, not signed (T-13).
- Single tenant: one key pair, one webhook secret, shared static tokens, a hard-coded reviewer name.
- The own outage detector needs traffic a small shop does not have, and official downtime events are unused (T-25).

## 6. AI intelligence recommendations

**My main disagreement with the current plan:** the strategist (AR-03, M5) is labelled the central AI part, yet it is the bet with the least evidence. The reader (AR-14, M6) has the most evidence and is second on the list of things to drop. I would reverse their standing.

Why:
- [O] The reader is the only AI result we have that beats rules (F1 0.83 against 0.31, on 40 invented messages labelled by an AI).
- [O] The value table did not beat fixed rules in M2. [F] One rival reports a heuristic beating a model at step selection.
- [F] Published work finds language models weak at exploration and numeric sequences ([bandits](https://arxiv.org/abs/2403.15371), [forecasting](https://arxiv.org/abs/2406.16964)) and strong at root-cause analysis over incident text ([RCACopilot](https://arxiv.org/abs/2305.15778)).
- [F, reported only] The buildathon is said to score "AI judgment", meaning deterministic logic where AI is unnecessary.

### Capability table

| | A. Reply reader and promise-to-pay | B. Sequence diagnosis and explanation | C. Merchant root-cause brief | D. Step selection | E. Timing and channel |
| --- | --- | --- | --- | --- | --- |
| Requirement | AR-14, RR-06, RR-14 | AR-02, RR-02, EFF-01 | F-09, F-10, RR-07, OP-07 | AR-03, AR-04, EFF-03 | AR-04, RR-08 |
| Problem | "Salary on the 1st", "already paid", Hinglish | Several attempts whose reasons conflict or are vague | "Why am I losing money this week?" | Which allowed step for this case | When and where to contact |
| Why rules fall short | 142 of 212 known messages pause only because rules cannot read them | They do not, for the 110 documented reasons; only for the long tail | Free combination of method, bank, hour, outage and integration faults | Largely they do not. A table by cause bucket covers it | They do not. This is a statistics problem |
| Right tool | Language model, one call | Table first; model only where the table says vague or conflicting | Language model over aggregates computed by code | Value table that learns; a model only on cases the table marks as conflicting | Bandit with a random holdout; no language model |
| Needs | Masked text, purchase status, a way in | Error fields, all attempts, downtime, order state | Failure aggregates, incidents, diagnosis table | The allowed list and the diagnosis | Logged assignment probabilities and outcomes |
| May decide | Delay contact to a date, ask for a payment check, propose a stop | A cause, a hypothesis, or "cannot be known"; the advice shown on the resume page | Nothing. Advice to a person | One step from the allowed list | An arm from the allowed list |
| Safeguards that stay | A stop is found by code and always wins; a claim is never payment evidence | A cause never sets truth and never shortens a hold by itself | Every number comes from code; the claim checker reads the text | The policy builds the list and checks again before the action | Exploration capped; consent, hours and limits unchanged |
| How to measure | Messages written and labelled by other people; missed stops and missed "already paid" reported apart | EFF-01 as written; table and model scored apart | Seeded faults: found or not, and no false alarm on a clean shop | Against the table on the same purchases, expecting a tie; report it either way | Lift against the holdout with its interval |
| If wrong or down | Rules read it; the message pauses as today | The table's answer, or "unknown" | No brief | The table decides | A fixed schedule |

### Specific changes [P]

1. **Give the reader a real way in without WhatsApp.** The resume page of M3 can carry "Can't pay right now? Tell us" with three buttons (pay later, other method, already paid) and a free-text field. Buttons are handled by code, text by the reader. That joins M3 and M6 and gives the AI real input at the moment of highest intent.
2. **Merge M5 and M9.** A random share left alone, with the assignment probability stored for every case, is both the control group of AR-11 and the learning data of AR-04. One mechanism, two requirements.
3. **Confidence from agreement, not from the model's own words.** Ask three times and accept only on agreement, or calibrate a threshold on a labelled set. Stated confidence is known to be overconfident ([study](https://arxiv.org/pdf/2306.13063)).
4. **Keep the investigator as the reviewer's tool only.** The frozen second pilot stays frozen; its result should not steer anything.
5. **Add the root-cause brief (C) as a candidate.** It matches the track's first example direction, uses what is already built, and cannot move money. It needs owner approval as a new requirement.

## 7. Commercial improvement recommendations

### The hold, priced on the project's own M2 assumptions [A]

This is my arithmetic from the table in `MEASUREMENT-PLAN.md`, not a measurement.

| Quantity | Value used |
| --- | --- |
| Failures that later succeed | about 2.5% |
| Of those, still unknown 15 minutes later | about 60% |
| Customer acts on the message | 35% |
| Customer pays although the first payment went through | 25 to 60% |
| Duplicates per unclear failure if a link goes out at 15 minutes | about 0.13 to 0.3% |
| Cost of one refunded duplicate (fee, 10 minutes of a person, complaint) | about ₹270 |
| **Expected duplicate cost avoided by waiting** | **under ₹1 per unclear failure** |
| Customers still interested: at 15 to 30 minutes, at 24 hours | about 90%, about 20% |
| **Expected sale lost by waiting** | **about ₹470 per unclear failure** |

The conclusion survives a hundredfold error in either direction. It agrees with the earlier simulation, which worked out to about ₹31,000 lost per double payment avoided.

Two cautions. Customer patience is the least certain assumption in the table. A customer debited twice is a harm beyond its rupee cost, which is why the answer is the original order and not a shorter hold on links. The 24 hours stay until you decide otherwise.

### Mechanisms, ranked [P]

| # | Mechanism | Why it should pay | Requirement | Measure |
| --- | --- | --- | --- | --- |
| 1 | Resume on the original order as the default | Removes the reason for the hold, and fulfilment works through the shop's own `order.paid` handling | AR-01, AR-07, T-28, T-33 | Test Mode batch; customers reached inside one hour |
| 2 | Tell the shop the result, signed and repeated | A recovered payment the shop cannot match is not a sale | AR-10, T-27 | Every recovered purchase acknowledged by the sample shop |
| 3 | A person only for exceptions, plus a notification with a signed one-tap link | Most answers arrive after the customer has left | AR-06, EFF-05 | Late answers and minutes, with a person who refuses 5 to 20% |
| 4 | Use `error_source` and `error_step` to split unclear failures | [O] M1 saw a customer cancellation and a bank failure told apart. A cancellation before authentication is the largest group that waits for nothing | AR-02, T-26, M4 | Share of failures that still wait; any late success after an early end counts as a failure of the rule |
| 5 | Shop name, order reference and amount in the link description, by fixed template | Trust, and the cheapest change on this list | F-16, feature 11 | Needs real customers; say so |
| 6 | Status first for unclear cases | Asks nobody to pay twice | OP-02, RR-10 | Complaints and payments against silence |
| 7 | Suggest the next method from the diagnosis and downtime | [O] Razorpay's test bank let a netbanking failure be finished by card on the same order | AR-02, AR-09, T-24 | Simulation shows direction only |
| 8 | Promise-to-pay moves the next contact | Named in the track | AR-14 | Right dates on independent messages |

### On evaluation [P]

- **Do not run the larger M2 simulation to "decide".** [A] A simulator can show that invariants hold and how approaches rank under stated assumptions. It cannot establish lift, because the customer response is the assumption. More sets narrow the interval around an invented number.
- **Report break-even maps instead of rupee totals:** for each rule, the range of assumptions under which it wins. The hold calculation above is one such map.
- **Add a worst case** where contact has no effect or a negative one. [F] Randomised trials found that reminders 30 to 60 minutes after cart abandonment lowered purchases ([Li et al., 2021](https://journals.sagepub.com/doi/10.1177/0022242920959043)).
- **Be honest about power.** [A] Detecting a rise from 8% to 12% needs about 880 customers per arm. A small shop will not reach it; a Test Mode batch of 20 to 50 proves that the mechanism works, not how much it earns.

## 8. Ranked feature opportunities

Items 1 to 4 and 6 to 8 sharpen approved requirements. Items 5, 9 and 10 would be new and need your approval.

| # | Class | Opportunity | Merchant problem | Differentiation | Effort | Main risk | Evaluation | Relates to |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | P0 | Working path end to end: intake on, Test Mode, hosted, one command on Linux | Nothing recovers today | None; it is the entry ticket | 2 to 3 days | Razorpay rate limits, tunnel | A stranger runs it from the README | AR-12, T-17, RR-17, F-45 to F-49 |
| 2 | P0 | Original-order resume with one credit and fulfilment | Lost sales during the hold; payments the shop cannot match | Rare in the field | 3 to 4 days | Open questions to Razorpay; temporary double debit | 20 of 20 Test Mode purchases, no second capture | AR-01, AR-07, AR-10, T-28, T-33 |
| 3 | P0 | Exceptions-only approval with notification | 499 tasks per 1,200 purchases | Low | 1 to 2 days | A wrong action nobody saw | EFF-05 | AR-06 |
| 4 | P0 | Control group and extra money on one "Money" page | Gross recovery numbers mislead | Expected by judges now | 2 days | Too few cases to show lift | Estimate contains the simulator's known truth | AR-11, AR-04, F-33, F-37 |
| 5 | P1 | Reply box on the resume page feeding the reader | No way in for customer messages | Not found in checkout recovery | 2 days with M3 | Privacy step unmeasured with a model | Independent messages | AR-14, RR-14 |
| 6 | P1 | "May I collect?" as an API and an MCP tool | Several tools chase the same customer | Strongest; turns our best code into a product others can call | 1 to 2 days | Razorpay may do it internally | A naive agent with and without it | AR-13 |
| 7 | P1 | Diagnosis table connected, with advice on the resume page | Same link to every cause | Moderate | 1 to 2 days | Razorpay's error pages disagree (T-34) | EFF-01 | AR-02 |
| 8 | P1 | Official downtime events | Small shops never see an outage | Low | 1 day | Test Mode behaviour unconfirmed | Decision changes within 60 seconds | AR-09 |
| 9 | P2 | Merchant root-cause brief | Shops do not know why they lose | Moderate; matches the track's first example | 2 days | Unchecked wording | Seeded faults | F-09, F-10, OP-07 |
| 10 | P2 | Recovery intent handed to the shop's own WhatsApp tool | We have no WhatsApp, and shops already hold the opt-ins | Makes us the decision layer, not a rival sender | 2 days | Depends on a third party | Sample shop | AR-10, AR-12 |
| 11 | P2 | Abandoned checkout, thin: a registered order nobody tried to pay gets the same resume address | Second loss the track names | Low; Razorpay ships an agent | 1 day after M3 | Consent; early reminders hurt | Against the control group | AR-08 |
| 12 | P2 | Authorised money about to be returned | Sale lost without any contact | Unusual | 1 day | Frequency unknown | Warned in time | OP-06 |
| 13 | P3 | Receivables, subscriptions, voice, second provider | — | — | — | — | — | OP-09 to OP-12 |

I rate "May I collect?" higher than the plan does, which drops it first. It is small, the logic exists, and it answers the question a Razorpay judge will ask: why would we need this beside Agent Studio?

## 9. Features and approaches to avoid

- **Competing on outreach** (WhatsApp provider, voice, generated copy). Razorpay and its partners own this.
- **A free agent holding payment tools.** Wrong risk, and Razorpay already offers tools and guardrails.
- **A language model choosing times or channels.**
- **A trained model of who will pay.** It would learn our simulator.
- **A larger simulation run, a third investigator pilot, more proof layers on receipts.**
- **Multi-tenant onboarding before one shop works end to end.**
- **Abandonment as a separate messaging product.** Thin, or not at all.
- **Letting Stage 2.6 gate anything.** It measures a product version that no longer exists, and its direction is already known. Whether to run it once as locked or leave it is your decision; I would not spend attention on it.

## 10. Roadmap-to-recommendation mapping

No milestone is removed. These are amendments for your decision.

| Milestone | Assessment | Proposed amendment | IDs |
| --- | --- | --- | --- |
| M0 | Unanswered and decisive | Do first; it sets hackathon against portfolio | T-29 |
| M1 | Four conditions seen; two items open | Finish the delayed look; allow one retry of the link call | AR-01, T-32 |
| M2 | Built; smoke run decides nothing | Review and merge as it is; do not approve the larger run now | AR-05, T-35 |
| M3 | The unlock | Next. Include the credit, the fulfilment result and a multi-process test | AR-01, AR-07, AR-10, T-28, T-33 |
| M4 | Independent of M3 | Run in parallel; table only at first | AR-02, T-19 |
| M5 | Weakest evidence | Table and bandit first; a model only for conflicts; merge with M9 | AR-03, AR-04, EFF-03, EFF-04 |
| M6 | Best evidence, marked droppable | Do not drop; attach to M3 through the reply box | AR-14 |
| M7 | Right | Add the notification | AR-06, EFF-05 |
| M8 | Largest hidden cost (consent, timing) | Thin version after M3 | AR-08 |
| M9 | Right | Merge with M5 | AR-11 |
| M10 | Half of it is P0 | Move "result to the shop" into M3 | AR-10, AR-12 |
| M11 | Small | Keep; our detector becomes the second source | AR-09, T-25 |
| M12 | Under-rated | Keep; move right after M3 | AR-13 |
| M13 | One day is not enough | Let pages for already-built backend start now, which needs an exception to `DEC-133` | RR-15, RR-16 |
| M14 | Too late for first contact with Razorpay | Split: hosting and a first Test Mode run with M3, the final run and video at the end | RR-17, EFF-09 |

Missing requirements, each needing a row if you accept it:
- A multi-process test from signed webhook to ledger.
- A notification for pending approvals.
- A container build and a launcher that is not Windows-only.
- The shop's name and order reference in what the customer reads.
- A fix for the throttled outcome poller.

## 11. Five highest-impact improvements

| Rank | Change | Impact | Effort |
| --- | --- | --- | --- |
| 1 | Make it run: answer M0, switch intake on, one Test Mode path through the real processes, hosted | Decides whether there is a product to show | Medium |
| 2 | Original-order resume with one credit and the result to the shop | Removes the largest known loss and the fulfilment gap together | Medium |
| 3 | A person for exceptions only, with a notification | Removes most of 499 tasks and the late answers | Low |
| 4 | AI where the evidence is: reader live through the reply box, diagnosis explanation; table and bandit for step and time | Turns "AI is off" into a defensible AI story | Medium |
| 5 | Control group and extra money on one page, with break-even maps | The measurement judges now expect, shown honestly | Low to medium |

## 12. Recommended exact next implementation task

**M3 as a thin walking skeleton: finish one failed purchase on its original order, through the real runtime, in Test Mode.**

Before any code, three things only you can do: answer M0, finish the delayed look of M1, and review [pull request 31](https://github.com/dhanushgowdars/ReclaimRail/pull/31).

Scope, all behind a setting that defaults to off, Payment Lab and Test Mode only, with the link kept as fallback:

1. A signed, short-lived resume address for a purchase.
2. A fresh read of the order before it opens; a paid order or an authorised payment shows a plain explanation and no checkout (T-33, `DEC-192`).
3. A resume page that opens Checkout on the original order.
4. The payment credited as one recovery in the ledger (T-28), the case closed, the receipt issued.
5. A signed result sent to the shop (the first half of AR-10).
6. One test that drives a signed HTTP webhook through Redis and every worker to the ledger.

Accept when: a failed Test Mode order is paid through the address and counted once; a replayed late authorisation changes nothing in the ledger; a paid order cannot be reopened; the multi-process test passes in CI; every existing test still passes. The rule for unclear failures is untouched and stays your decision.

What it cannot prove: a real late success, or behaviour in live mode.

## 13. Evidence sources and limitations

**Repository.** I read `PROGRESS.md`, `MASTER-ROADMAP.md`, `SAME-ORDER-PROOF.md`, the M2 part of `MEASUREMENT-PLAN.md`, `INVARIANTS.md`, the accepted-direction and gate rows of the matrix, the tracker, and most of the 25 December review. Two sub-reviewers traced the backend and audited the frontend, tests and CI. I re-checked their central claims against the source myself: the intake default, the two definite reasons, the hard-coded `provider = None`, the poller throttle, the approval rule and the link description. Their remaining file references are unchecked by me.

**Web.** Three sub-reviewers searched and fetched pages. Limits:
- The fetch tool returns summaries, so short quotations are as relayed. Check wording before copying any into project documents.
- Blocked from this session: stripe.com (its docs site worked), adyen.com, cashfree.com, npci.org.in, rbi.org.in, arxiv.org and several news sites. Claims from them are secondary.
- Rival repositories were read from their READMEs only. Their numbers are their own.
- Not found anywhere: the organic retry rate after a failed one-time payment in India, the pending-to-success rate for UPI, independent WhatsApp against SMS conversion, per-transaction double-debit incidence, the buildathon rubric and deadline.

**Not done.** No test, simulation, payment call or model call was run. I did not read the whole of `DECISIONS.md` or `WORK-LOG.md`. Regulatory points (TRAI, DPDP, RBI) are summaries, not legal advice.

---

## The fourteen questions

1. **Is it a good product today?** No. It is a good safety engine. A shop that installed it would see nothing happen.
2. **Is it genuinely intelligent?** No. Every decision is a fixed rule. The one AI part with evidence runs in shadow on saved answers.
3. **Is it commercially useful?** Not shown. The only money evidence is simulation, and there it earns less than simple rules.
4. **Is the architecture unnecessarily complicated?** In places. The layered core is justified. Twelve processes, a worker named for the Payment Lab that also does reconciliation, registration, intake and receipts, three model integrations with no effect, and 1,500-line executors around one API call are not.
5. **Has safety been over-engineered at the cost of recovery?** The mechanisms, no. The policy, yes: a 24-hour hold on almost every failure, then an approval. The deeper cause is the link route, which creates the risk the hold then guards.
6. **Does it solve the Razorpay problem statement?** Partly. Bounded workflow, stopping rules and audit trail are strong. "Determines the right intervention" and "measured money recovered" are weak, and two of three named losses are untouched.
7. **Would a real merchant adopt it?** Not today: environment variables for keys, order notes for consent, no result back, no WhatsApp, unbranded messages. A finance team would value the ledger.
8. **Would experienced judges be impressed?** By the engineering and the honesty, yes. By the product, no: no hosted demo, no video, AI off, a lost benchmark, in a field where the best entries have all four.
9. **Which features give the most real value?** Purchase-level truth, the late-success guard with link withdrawal, crash-safe actions, fact-bound approvals, the once-only ledger, the pre-contact check.
10. **What consumed effort without enough value?** The investigator and the Phase 17B trials; the customer-message service without a way in; the benchmark ceremony (locks, drand, 28 tuning setups) around invented customers; the own outage detector; the volume of documents.
11. **What is still missing?** A path that runs for a real shop, AI in a decision, fulfilment, the original-order route, a control group, pages for the differentiators, hosting.
12. **Are the roadmap and priorities right?** The direction is. The order and the timing are not: real integration comes last, the best AI evidence is droppable, the weakest AI bet is central, and fifteen days is not enough.
13. **If I inherited it?** Preserve the safety core, the ledger, the claim checker and the evidence habit. Improve the route, the approvals and the customer-facing text. Simplify the processes, the dead model code and the document duties. Defer abandonment as a product, receivables, the larger simulation and multi-tenancy.
14. **What would make it exceptional?** One real purchase finished on its original order on screen, with the late payment replayed and counted once; extra money against customers left alone, with its interval; a customer's Hinglish reply moving a date; and another agent asking "may I collect?" and being told no.

## Scores

Rubric: 3 means parts exist but do not work together; 5 is a competent hackathon entry; 7 would stand out among the best entries I found; 9 is ready for real merchants. "Completed" assumes M0 to M14 delivered with the amendments above, and is a forecast, not evidence.

| Area | Now | Completed | Main evidence |
| --- | --- | --- | --- |
| Architecture | 6.5 | 8 | Sound layers; link route creates its own risk; single tenant; dead AI modules |
| Backend engineering | 8 | 8.5 | 2,427 tests, strict typing, outbox, migrations tested both ways; no multi-process test |
| Financial safety | 8.5 | 9 | Invariants hold in random event stories; proven only against a simulated Razorpay |
| AI intelligence | 2 | 6 | No model in any decision; one promising reader in shadow; a failed pilot |
| Commercial effectiveness | 3 | not reliably assessable | Loses to simple rules in simulation; no real traffic now or after |
| Innovation | 6 | 7.5 | Purchase truth and fact-bound approvals are original; mostly invisible |
| Competitive differentiation | 5 | 7 | The rare parts are real; the named differentiators are common |
| Merchant integration | 3 | 6 | Environment keys, order notes, pull-only results |
| Frontend and experience | 4 | 6.5 | Working, tested, honest pages; engineering language; six features without a page |
| Evaluation credibility | 6 | 7.5 | Excellent honesty and method; weak external validity; labels made by an AI |
| Feature completeness | 5 | 8 | Safe core done; AI, pages, Test Mode, hosting not |
| Deployment readiness | 2 | 6 | No container, Windows-only launcher, dev server, manual tunnel |
| Hackathon competitiveness | 4 | 7.5, if submissions are open | No demo or video; strong engineering story |

## Verdict on the roadmap

**Continue it, with targeted amendments, and confirm the one architectural reconsideration already accepted in principle: the Payment Link stops being the default route.** I found no reason to rebuild anything. A second, smaller reconsideration is positional: let the product be the layer that makes any recovery agent safe to run, with its own recovery loop as the reference, instead of a rival to Razorpay's senders. That costs little (AR-13) and risks little, since the loop stays.

The decision that matters most this week is not technical: find out whether submissions are open.

Would you like this report published as a private shareable page?