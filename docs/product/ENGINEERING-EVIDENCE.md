# Engineering evidence

An index of what was built, measured and got wrong, from the first commit on. It plans nothing and decides no status: plans are in
[`MASTER-ROADMAP.md`](MASTER-ROADMAP.md), status in [`ACCEPTANCE-MATRIX.md`](ACCEPTANCE-MATRIX.md), decisions in [`DECISIONS.md`](DECISIONS.md), commands and
full results in [`WORK-LOG.md`](WORK-LOG.md). If a number here differs from its source, the source is right.

Written on 25 December 2026 from the repository, its pull requests and GitHub Actions. No old experiment was run again for it.

## Kinds of evidence

| Label | Meaning | What it cannot show |
| --- | --- | --- |
| **TEST** | automated tests with fixed input. Razorpay and AI are stand-ins | how a real provider or model behaves |
| **SIMULATION** | invented purchases with assumed customers, played by the real services | real income |
| **REAL MODEL** | answers of a real AI model to invented cases | how it does with real customers |
| **TEST MODE** | Razorpay's own Test Mode answered | that real money moved |
| **NOT KEPT** | reported at the time, the raw file is not in this repository | cannot be checked again from here |

## Results in short

| Question | Result | Kind | Source |
| --- | --- | --- | --- |
| Does recovery ever create a second link after a crash or a lost answer? | not in any crash test or random story | TEST | `test_safe_core_integration.py`, `test_random_event_sequences_integration.py`, `test_wider_random_stories_integration.py` |
| Does ReclaimRail earn more than simple rules? | **No.** Rs 240,199 against Rs 364,559 on 1,200 known purchases | SIMULATION | [`MEASUREMENT-PLAN.md`](MEASUREMENT-PLAN.md), Amendment 2 |
| Is it safer than simple rules? | 2 messages after a payment against 136; 1 double payment caused against 5 | SIMULATION | same |
| Is "no message after a payment" fully met? | **No.** 2 of 1,171, on orders nobody had reported | SIMULATION | same |
| Does knowing the whole purchase help? | 2 against 126 messages after a payment. Hardly any extra money | SIMULATION | same, "without purchase grouping" |
| Can one AI call read customer messages? | 31 of 40 exactly right, rules 9 of 40; F1 0.83 against 0.31. All criteria met | REAL MODEL | [`MESSAGE-EVALUATION.md`](MESSAGE-EVALUATION.md), second run |
| Does the step-by-step reader do better? | **No.** 3 of 8; found 0 of 8 hidden records | REAL MODEL | same |
| Does the purchase investigator add something to the rules? | **No, not passed.** 1 of 6 answers accepted, 0 with added value | REAL MODEL | [`INVESTIGATION-EVALUATION.md`](INVESTIGATION-EVALUATION.md) |
| Does the corrected investigator do better? | **Not known.** Never asked a real model. A second pilot is frozen, not run | TEST only | [`INVESTIGATION-EVALUATION.md`](INVESTIGATION-EVALUATION.md), "Corrected" |
| Is a change of a stored receipt noticed? | Yes for the document, each bound record, an older receipt and the audit chain. **Not** if someone rewrites the whole database, unless a hash was kept outside | TEST | `test_recovery_receipt_integration.py` |
| In how many single purchases is ReclaimRail better than the simple rules? | better in 153, **worse in 481**, equal in 566 of 1,200. In 337 it waited for nothing and lost the customer | SIMULATION, old runs read again | [`two_futures.json.gz`](../../apps/api/app/evaluation/two_futures.json.gz) |
| Where does the money go? | Unclear failures, where we wait: Rs 182,116 **behind** simple rules. Clear ones, where we act at once: Rs 57,756 ahead. Of the 337 customers lost during a needless wait, simple rules sold to 55 | SIMULATION, old runs read again | `MEASUREMENT-PLAN.md`, "Where the money is lost" |
| Do fewer approvals earn more? | One of four changes passes its rule; not adopted, for two reasons given below | SIMULATION | `MEASUREMENT-PLAN.md`, "Four proposals" |
| Has a payment been recovered at Razorpay? | Yes, once with ₹10,001 on 2 September 2026, with an older version | TEST MODE, NOT KEPT | pull request 14 |
| Did the product ever send an e-mail to a customer? | Only in the Payment Lab, to one configured inbox, since 29 August 2026 (`8891c87`). `docs/archive/completion-roadmap.md` calls it "manually demonstrated as working"; no delivery ID or picture was kept. Notices to staff were tried with a stand-in server only. No answer by mail is read | NOT KEPT | `integrations/resend/recovery_email.py`; `DEC-207` |
| Can a failed purchase be finished on its original order? | **Yes, in few tries:** 2 of 2 orders, one with another method, never two captured payments. Delayed reopening pending, link order inconclusive. The product has this path now, off, tested with a simulated Razorpay only; the sample shop writes one letter into a test inbox, nobody writes to a real customer (T-162) | TEST MODE | [`SAME-ORDER-PROOF.md`](SAME-ORDER-PROOF.md) |
| Does Checkout's "Payment Successful" mean the order is paid? | **No.** Order c showed it while only authorised, with everything still due | TEST MODE | same |
| Can the simulation reward a better step now? | It reacts to cause, method, hour and action: yes. **Does anything beat fixed rules? Not shown:** differences of one to three sales on 120 checkouts, every range contains zero | TEST; SIMULATION, smoke run | `MEASUREMENT-PLAN.md`, "Commercial simulation" |
| Can the rules say why a purchase failed, without a message of the customer? | In 24 of 24 invented cases, without inventing a cause. The table missed its first goal for documented reasons (89.2%, then 91.4% after corrections). Not on real purchases | TEST | `apps/api/benchmarks/diagnosis/results/` |
| Does the way we estimate extra money find a known truth? | Yes: its range held it in 94.4 to 98.4% of the runs. It says nothing about a real shop | SIMULATION | `apps/api/app/simulation/commercial/learning/results/` |
| Does learning choose better steps? | In all of 40 runs better than the fixed rule in two invented worlds, **worse than a simple rule in one**, and little in small shops. Against today's product: **not shown** (EFF-03) | SIMULATION | same |
| How often do the written rules miss a "stop"? | On 60 invented pairs none was let through, but **40 of 60 wait until a person has read them,** and every harmless twin waits too. (Until 29 December this said "lapse after a day"; that was wrong, T-123.) Another purchase of the same customer at the same shop waits as well (T-154). For real customers: not known | TEST, labels of an AI helper | `apps/api/benchmarks/missed-stops/` |
| Is the guard right for other agents? | Yes where our records hold the fact (0 of 22 and 0 of 22 wrong), **no where they do not** (5 of 9 let through, 4 of 9 held back) | TEST, invented pairs | `apps/api/benchmarks/guard/` |
| Does Razorpay document why a payment failed? | 110 reasons are in our table. Some name several causes or none, and two pages disagree (T-34). No decision uses the table yet | TEST | [`contracts.md`](../contracts.md), section 35 |

## History

Phases 1 to 13 were built before the documents of today existed. Their evidence is the pull request, its CI run and the tests that still run.

| Phase or stage | Built | Pull request, merge commit | CI on its head | Tests then |
| --- | --- | --- | --- | --- |
| 1 Architecture | the bounded agent idea, trust boundaries | [1](https://github.com/dhanushgowdars/ReclaimRail/pull/1), `db0cc8c` | no run found | documents only |
| 2 Foundation | API, PostgreSQL, Redis, CI | [2](https://github.com/dhanushgowdars/ReclaimRail/pull/2), `502ca20` | [32697345372](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/32697345372) | number not recorded |
| 3 Webhooks | signed entry, stored once | [3](https://github.com/dhanushgowdars/ReclaimRail/pull/3), `ab3f673` | [32708124097](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/32708124097) | 24 |
| 4 Payment states | order of events no longer matters | [4](https://github.com/dhanushgowdars/ReclaimRail/pull/4), `cf585af` | [32726458110](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/32726458110) | 71 |
| 5 Outage detection | failure rates by method | [5](https://github.com/dhanushgowdars/ReclaimRail/pull/5), `6359d58` | [32746763395](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/32746763395) | 110 |
| 6 Recovery agent | policy, link, message, hash-chained history | [6](https://github.com/dhanushgowdars/ReclaimRail/pull/6), `f96a7ed` | [32858247784](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/32858247784) | number not recorded |
| 7 Outcomes | ledger, late success cancels a link (TEST MODE, ₹100) | [7](https://github.com/dhanushgowdars/ReclaimRail/pull/7), `1f90862` | [32876214148](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/32876214148) | 424 |
| 8 Command center | first pages | [8](https://github.com/dhanushgowdars/ReclaimRail/pull/8), `15ec939` | [33305217193](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/33305217193) | number not recorded |
| 9 Payment Lab, redesign | protected Test Mode checkout | [9](https://github.com/dhanushgowdars/ReclaimRail/pull/9), `3022735`; [10](https://github.com/dhanushgowdars/ReclaimRail/pull/10), `e9e8da1` | [33305748896](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/33305748896), [33306289055](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/33306289055) | 536 |
| 10 Demo entry | truthful evidence labels | [11](https://github.com/dhanushgowdars/ReclaimRail/pull/11), `c270532` | [33306742790](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/33306742790) | 540 |
| 11 Control plane | supervised workers, approvals, decision trace | [12](https://github.com/dhanushgowdars/ReclaimRail/pull/12), `4721195` | [33307210145](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/33307210145) | 607 |
| 12 Live demo | guided run; ₹10,001 with approval (TEST MODE) | [13](https://github.com/dhanushgowdars/ReclaimRail/pull/13), `8e18eb3`; [14](https://github.com/dhanushgowdars/ReclaimRail/pull/14), `0a41926` | [33519569010](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/33519569010), [33640903805](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/33640903805) | 598, 12 skipped |
| 13 Operations pages | cases, ledger, policy lab | no pull request; `59c71ed` to `4b89bbd` | not looked up | number not recorded |
| 14 Safety contracts | the first invariants | [15](https://github.com/dhanushgowdars/ReclaimRail/pull/15), `65bcc4b` | [35650551198](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/35650551198) | 636, 1 skipped |
| 15 Payment truth | versioned truth with its evidence | [16](https://github.com/dhanushgowdars/ReclaimRail/pull/16), `054a026` | [35730015098](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/35730015098) | 646, 1 skipped |
| 16 Reliable events | outbox, checks at Razorpay | [17](https://github.com/dhanushgowdars/ReclaimRail/pull/17), `67c950c` | [35837541540](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/35837541540) | 669, 1 skipped |
| Plan for 14 to 23 | documents | [18](https://github.com/dhanushgowdars/ReclaimRail/pull/18), `638bc6d` | [35870607270](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/35870607270) | documents only |
| 17A Investigator | read-only tools, shadow mode | [19](https://github.com/dhanushgowdars/ReclaimRail/pull/19), `1912645` | [36218356958](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/36218356958) | 686, 1 skipped |
| Gate 1, 1A | checks that repeated for ever, now bounded | `8703bfb`, `1b26642` | in pull request 20 | 698, 1 skipped |
| Gate 2 | dependencies, protected access | `652e440` | in pull request 20 | 721, 1 skipped |
| 17B Real models | Groq, Mistral, Gemini: none selected | `0ba09c0` to `936b1d6` | in pull request 20 | 871 (21 November) |
| Stage 0 | read-only audit, found a double-payment gap | `0f5533a` audited | - | 958, 1 skipped |
| Stage 1 | purchase, one recovery, crash safety, approvals tied to facts | `9e5c2d0`, `86a8807` | in pull request 20 | 1,103 |
| Stage 2, 2.0 to 2.5d | simulation, consent, one reminder, more caution | `93d5136`, `e1d95f9`, `cfaa0ef`, `44fd62a` | in pull request 20 | 1,399 |
| Stage 2, lock | final evaluation locked, **not run** | `8dc10c3`, branch `stage2/recovery-benchmark` | [51501060635](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/51501060635), started 24 December, 03:31:05 UTC: the proof of its time | same |
| Stage 3, messages | rule reader, AI readers, shadow | [20](https://github.com/dhanushgowdars/ReclaimRail/pull/20), `19651fb` | [51597767545](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/51597767545) | 1,771 |
| Stage 3, orders | shops register their orders | [21](https://github.com/dhanushgowdars/ReclaimRail/pull/21), `adabcf9` | [51606920942](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/51606920942) | 1,835 |
| Stage 3, investigator | whole purchase, gaps, claim check | [22](https://github.com/dhanushgowdars/ReclaimRail/pull/22), `62bba86` | [51614227474](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/51614227474) | 1,920 |
| Stage 3, decisions | stored decision with all alternatives | [23](https://github.com/dhanushgowdars/ReclaimRail/pull/23), `d87d646` | [51622440468](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/51622440468) | 2,040 |
| Stage 3, outages | groups of failures, restart in steps | [24](https://github.com/dhanushgowdars/ReclaimRail/pull/24), `2930fc7` | [51727177338](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/51727177338) | 2,130 |
| Stage 3, pilot and approvals | investigator not passed, no approval change | [25](https://github.com/dhanushgowdars/ReclaimRail/pull/25), `8a9a6bf` | [51754157168](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/51754157168); merge: [51757857335](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/51757857335) | 2,148 |
| Stage 3, connected evidence | connections, corrected investigator, contact hours. `cf05a6b` | [26](https://github.com/dhanushgowdars/ReclaimRail/pull/26), `52d67b8` | push [51766091568](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/51766091568), pull request [51766116322](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/51766116322) | 2,294, and 39 in `studies` |
| Stage 3, receipts | receipts of whole recoveries, two futures, second pilot frozen and not run. `5d34265` | [27](https://github.com/dhanushgowdars/ReclaimRail/pull/27), `f018e98` | push [51775446910](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/51775446910), pull request [51775450715](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/51775450715); merge: [51779153746](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/51779153746); last commit `d9248e1`: [51776956032](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/51776956032) | 2,363, and 43 in `studies` |
| Improvement register | documents only: 18 improvements mapped, root causes, tracker, proposed gates and order | [28](https://github.com/dhanushgowdars/ReclaimRail/pull/28), `918996d`, merged later at `2df1244` | push [51780366893](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/51780366893), pull request [51780372243](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/51780372243) | 2,363, and 43 in `studies`; no new test |
| Same-order proof (M1), prepared | **stopped before any call**: no Test Mode keys in the session. Tool, plan and 15 tests exist; no Razorpay evidence. New finding T-28. Index of the review. `apps/api/studies/same_order_proof/`, [`SAME-ORDER-PROOF.md`](SAME-ORDER-PROOF.md) | [29](https://github.com/dhanushgowdars/ReclaimRail/pull/29), `6d489a5`, open when this was written | push [51789677172](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/51789677172), pull request [51789682837](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/51789682837) |
| Same-order proof (M1), initial run | 4 orders at Razorpay in Test Mode, 54 saved lines. Same order, other browser and other method work; a paid order took no more; a second payment beside an authorised one was refused. **Not fully accepted:** delayed test pending, Payment Link inconclusive (HTTP 429). New T-30 to T-33. Raw file: `apps/api/studies/same_order_proof/evidence/events.jsonl` | [30](https://github.com/dhanushgowdars/ReclaimRail/pull/30), `c1dcddc`; work at `f9bc6f2` | recorded with the delayed test | no new test |
| Commercial simulation and diagnosis (M2) | a second simulated world with causes, methods, hours, endings and refusals; one gate for all approaches; table of Razorpay's 110 published reasons. **The smoke run separates nobody.** New T-34, T-35. `apps/api/app/simulation/commercial/` | [31](https://github.com/dhanushgowdars/ReclaimRail/pull/31), `9e7e466`, open when this was written | push [51828391468](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/51828391468), pull request [51828394971](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/51828394971) | 2,427, and 56 in `studies` |
| Final specification adopted | documents only: two research texts kept unchanged, ten corrections, order in four passes, checklist for M3. **No result was produced.** Found while reading the code: T-36 to T-43 and five errors in the specification. `docs/product/research/` | [31](https://github.com/dhanushgowdars/ReclaimRail/pull/31), `9fbfd46` | pull request [52050283129](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52050283129): all four passed. Push [52050279460](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52050279460): three passed, **backend tests stopped by the limit of 15 minutes** (T-44) | no new test |
| Original order, contract and settings (M3-01) | states, address, words of the page, two signed messages, nine settings; all off, **no running code uses them**. Two undecided rules cannot be switched on. CI in four parts (T-44), a printed secret corrected (T-45). `docs/contracts.md`, section 36 | [32](https://github.com/dhanushgowdars/ReclaimRail/pull/32), `8e6e85e`, `7fd3a35` | push [52075202254](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52075202254), pull request [52075224802](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52075224802) | 2,518 backend tests, 0 skipped, 91 new |
| Original order, tables (M3-02) | addresses, one credit per purchase and payment, messages to the shop. PostgreSQL keeps the rules; three workers at the same time store one credit. Only hashes of tokens. **No running code writes them**, and the new action can be stored only as refused (T-41). Corrected: M3-01 wanted to store the message with the token in it. `docs/contracts.md`, section 36 | [33](https://github.com/dhanushgowdars/ReclaimRail/pull/33), `a50b75a` | push [52078200365](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52078200365), pull request [52078203589](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52078203589) | 2,580 backend tests, 0 skipped, 62 new; migration up, down, up, also with stored data |
| Original order, backend (M3-03 to M3-05, M3-07 to M3-11, M3-14) | from a failed payment to one credit, receipt and signed result, off by default, **simulated Razorpay, services called directly**. Not built: page, sample shop, test through the real processes. An independent read found eight defects in the first version, all corrected (T-46 to T-53). `docs/contracts.md`, section 36; `test_original_order_recovery_integration.py`, `test_original_order_races_integration.py` | [34](https://github.com/dhanushgowdars/ReclaimRail/pull/34), `7b4348f`, `e456138` | push [52085237131](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52085237131), pull request [52085240690](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52085240690) | 2,653 backend tests, 0 skipped, 73 new; 56 in `studies`; migration up, down, up, also with stored data |
| Original order, page, shop and the whole way (A2: M3-06, M3-12, M3-13, AR-19, AR-21) | a signed failure runs through API, nine worker processes, page entry, sample shop, credit, ledger, receipt and one delivery, **with a simulated Razorpay**. Containers for one computer. Empty tables and places for B2 and C2; results of B1 and C1 were stored in them in a throwaway copy. Two independent reads: 19 points (T-57 to T-60). `test_whole_way_integration.py`, `docs/contracts.md`, sections 36 and 37 | [37](https://github.com/dhanushgowdars/ReclaimRail/pull/37), `00e0606` | pull request [52093242981](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52093242981): all passed. Push [52093216061](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52093216061): one test failed by chance (T-62) | 2,726 backend tests, 0 skipped, 73 new; 56 in `studies`; 26 browser tests |
| Payment intelligence (B1: M4, M11 first part; AR-02, AR-09, EFF-01) | diagnosis of a stored purchase, failures in a row, downtimes as rules and client. EFF-01 by rules: 24 of 24, 6 of 6 unknown, 0 invented (weak: one author for cases and rules). **Documented reasons missed the 90% in the first run: 83 of 93;** 85 of 93 after two corrections with the labels in view. No model, no Razorpay. `apps/api/benchmarks/diagnosis/results/run-1.json`, `run-2.json`; cases frozen in `dc9b059` | [36](https://github.com/dhanushgowdars/ReclaimRail/pull/36), `463e67f` | [52091659203](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52091659203): all passed | 2,862 backend tests on that branch; 56 in `studies` |
| Money and learning (C1: M9, M5 first part; AR-03, AR-04, AR-11) | control group, outcomes, estimate with range, options, value, learner, adjudicator. **SIMULATION, declared in `b7e9309`, run once:** 48 of 48 checks; range held the truth in 94.4 to 98.4%. **Against it:** a simple rule beat the learner in one of three worlds; small shops learn little; EFF-03 not met, EFF-04 "no". Seven faults found before the run (T-67). `apps/api/app/simulation/commercial/learning/results/` | [35](https://github.com/dhanushgowdars/ReclaimRail/pull/35), `a62642d` | [52091544270](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52091544270), [52091547668](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52091547668): all passed | 2,832 backend tests on that branch (699, 678, 559, 896); 56 in `studies` |
| A2, B1 and C1 together (`main` at `52579cb`) | every changed file of the three branches is in `main` unchanged | merges of 36, 35, 37 | [52095229001](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52095229001): all passed | 3,114 backend tests (784, 733, 868, 729), 0 failed; 56 in `studies`; 26 browser tests |
| Joined check and hardening (A: AR-01, AR-02, AR-03, AR-09, AR-11, AR-21) | an independent review of the shadow tables showed with PostgreSQL how a part could hold up or lose a payment, and nine contradictions the tables accepted (T-65, T-66). Corrected while the tables were empty. The real rules of B1 and C1 go into the tables and come back equal. Secret of the customer page out of reach of scripts (T-63); shop finds a payment after a closed browser (T-64). Simulated Razorpay only. `test_joined_parts_integration.py`, `test_shadow_parts_integration.py` | [38](https://github.com/dhanushgowdars/ReclaimRail/pull/38), `cf82787` | push [52097334343](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52097334343), pull request [52097469209](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52097469209): all passed. After a second look, `bd2c7e7`: push [52098212892](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52098212892), pull request [52098216534](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52098216534): all passed | 3,146 backend tests, 0 failed, on `cf82787`; 3,152 (879, 728, 731, 814) on `bd2c7e7`; 27 browser tests; migration up, down, up |
| Payment intelligence in the shadow (B2: AR-02, AR-09, EFF-01) | diagnoses and downtimes are stored for each change, off by default. EFF-01 by rules unchanged: 24 of 24. **Against it:** no model measured, no real downtime event ever, the 60 seconds of AR-09 not met by B2 alone. An independent read found six weak points, corrected (T-69, T-70) | [39](https://github.com/dhanushgowdars/ReclaimRail/pull/39), `57705c3` | [52100270223](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52100270223): all passed | 3,211 backend tests (703, 828, 988, 692) |
| Money and learning in the shadow (C2: AR-03, AR-04, AR-11) | one draw and one choice for each purchase, outcomes with later returns, report for a shop, off by default. **SIMULATION, 400 repetitions, prices the declared study did not have:** our range held the truth in 96.3, 96.8, 96.5 and 94.5%, the usual one in 71.3, 77.7, 67.2 and 79.2%. **Against it:** the first version of this check failed with 43% because of a mistake in the check itself; EFF-03 and EFF-04 not met; no real customer. An independent read named ten problems, corrected or bounded (T-71 to T-73) | [40](https://github.com/dhanushgowdars/ReclaimRail/pull/40), `2217756` | `main` after the merge, `e30ee32`: [52102823005](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52102823005): all passed | 3,306 backend tests; 56 in `studies`; 224 for B2 and C2 together |
| Joined decision path (A3: AR-02, AR-03, AR-09, AR-11, AR-15) | right before each plan: diagnosis, outages, allowed steps, draw. The fixed rule makes the plan. A notice of an outage pauses and lets go within 60 seconds, **behind a switch that is off, with a simulated Razorpay and made-up notices**. Payments that only a link names are noted, and looked up only behind a second switch that is off (T-73), crash by nested JSON corrected (T-74). `test_whole_intelligent_way_integration.py`, `test_decision_look_integration.py`, `test_missing_payments_integration.py`; `docs/contracts.md`, section 37 | [41](https://github.com/dhanushgowdars/ReclaimRail/pull/41), `31a4193` | `db82846`: push [52108133048](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52108133048), pull request [52108136869](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52108136869): all ten jobs passed. `a326e52`, with the switch of `DEC-236`: push [52114465871](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52114465871) passed, pull request [52114470282](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52114470282) **failed, 1 test, a real defect (T-80)**. After its correction: 3,375 backend tests here in four parts (970, 714, 890, 801), 0 failed; GitHub Actions in the pull request | 3,371 backend tests (968, 713, 889, 801), 0 failed; 56 in `studies`; 27 browser tests |
| A3, last commits and merge | corrections T-79 to T-83 after two failed runs, [52114470282](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52114470282) and [52119570805](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52119570805). T-81 to T-83 were read by nobody else | [41](https://github.com/dhanushgowdars/ReclaimRail/pull/41), last commit `aaf8e87`, merged as `ee4555d` | push [52121899273](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52121899273), pull request [52121905698](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52121905698), `main` [52123561826](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52123561826): all ten jobs passed | 3,400 backend tests (981, 728, 890, 801), 56 in `studies`, 27 browser tests |
| Exceptions, notices, endings, left checkouts (C3: AR-06, AR-08, AR-10, AR-12, AR-16, EFF-05, EFF-09) | rules and services with stores in memory; the sample shop cancels, expires and changes a price. EFF-09: rows 1 to 7 and most of 8, simulated Razorpay. **Against it:** nothing was connected; the first two runs of the eight rows failed in 5 and 4 rows, by mistakes of the test; two reviews found 17 defects, corrected. **EFF-05 is declared and not run.** `apps/api/studies/exception_approvals/declared.json` | [42](https://github.com/dhanushgowdars/ReclaimRail/pull/42), `08c3cb4`, merged as `f13d56c` | [52142586659](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52142586659): all passed | 3,547 backend tests (860, 691, 957, 1,039); 71 in `studies` |
| Promised days, modes of the AI, guard (B3: AR-13, AR-14, AR-17) | rules and services with stores in memory. **SIMULATION, 10,000 purchases, run 2: 3 of 5 criteria missed,** run 1 also 3. **Date rules on three unseen sets: 66 of 80, 85 of 100, 63 of 100 right; 7, 2 and 8 wrong days accepted.** Labels by an AI helper, no model used. `apps/api/benchmarks/guard/results/`, `apps/api/benchmarks/promises/results/` | [43](https://github.com/dhanushgowdars/ReclaimRail/pull/43), `884a8e2`, merged as `b0d3f63` | [52221209480](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52221209480), [52221202872](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52221202872), `main` [52224384256](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52224384256): all passed | 3,921 backend tests, 373 new; 71 in `studies`; B3 with C3 580 |
| Tables, entries and workers for both (A4: AR-06, AR-08, AR-10, AR-12, AR-13, AR-14, AR-16, AR-17, EFF-09) | ten tables, twelve settings that are off or safe, signed, MCP and operator entries, steps in two workers. An ended purchase stops every step and the guard. EFF-09 with a simulated Razorpay: **eight of eight rows**. Promise, guard over HTTP and MCP, and notice through real processes with a restart. **Nothing is sent, no model asked; no gate of B3 or C3 was passed by it.** `docs/contracts.md`, sections 38 to 43; `test_shop_runtime_integration.py`, `test_whole_runtime_integration.py`, `test_shop_acceptance_integration.py` | [44](https://github.com/dhanushgowdars/ReclaimRail/pull/44) | all ten jobs passed on `988534c`, push [52237813883](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52237813883) and pull request [52237820539](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52237820539); on `817d088` one of two runs failed, [52239515408](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52239515408), and led to T-110 and T-111. Last commit `83b2a41`: [52244163893](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52244163893) and [52244171933](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52244171933), passed with 4,040 backend tests; merged as `8875dbc`, `main` [52248212075](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52248212075) passed | 4,036 backend tests (1,030, 936, 892 and 1,178), 71 in `studies`, 27 browser tests |
| Audit of A4 (F-27, F-34, AR-10, AR-11, AR-13; T-112 to T-117) | One reader, code at `817d088`, no change to the repository. **A real defect, shown:** a refund that fails leaves a double payment "settled". **435 planted faults, 354 noticed by the nearest tests, 81 not;** 13 of these tried again: 5 caught elsewhere, 1 harmless, **7 real gaps**. Not finished: `domain/experiments/outcomes.py`. **Also kept here:** a trial before the merge, 15 of 15, about a second case after a new amount. Raw files: [`research/a4-audit-2026-12-28/`](research/a4-audit-2026-12-28/) (`raw-results.txt` copied from the record of that session; one output of the second pass is missing there and named) | - (audit); trial on `83b2a41`, [44](https://github.com/dhanushgowdars/ReclaimRail/pull/44) | not run in CI | TEST: 2 reproductions, 435 faults, 15 scenarios. Nothing of it is a permanent test yet; since A4.1 the reproductions, the seven gaps and the 15 scenarios are |
| Financial safety (A4.1: F-22, F-24, F-25, F-27, F-34, AR-10, AR-11, AR-13, EFF-10; T-112 to T-114, T-118 to T-122) | TEST, simulated Razorpay. **Before:** all six forms of the reproduction fail on the code of `8875dbc`. With failed refunds read, five of the six suspected consequences were still there. **After:** warning, ledger, history, receipt, shop, late payment and learning are corrected; 28 stories with every order, repeats and four workers. **Against it:** the first form `24b0f1d` passed all ten jobs and was still wrong in four money stories, shown by the independent read; its correction `03842fc` had three gaps, shown by a second look. The last rule: 160,000 of 160,000 invented stories right, spread over the four ways Razorpay could count (one run by hand; 4,000 of them are the permanent test). **Not shown:** how Razorpay really counts. `docs/contracts.md`, section 45; `test_refund_finality.py`, `test_refund_finality_integration.py`, `test_amount_change_safety_integration.py` | [45](https://github.com/dhanushgowdars/ReclaimRail/pull/45), `24b0f1d`, `03842fc`, `c116f2a` | [52255883146](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52255883146) for `24b0f1d`; last code `c116f2a`: push [52259353490](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52259353490) and pull request [52259398595](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52259398595), all ten jobs passed in both: 4,220 backend tests (1,182, 1,055, 1,163 and 820), 71 in `studies`, 27 browser tests | 4,220 |
| A4.1, last commits and merge | `7b03ad4`: push [52261519623](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52261519623) and pull request [52261527550](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52261527550), all ten jobs, 4,220 backend tests, 71 in `studies`, 27 browser tests | [45](https://github.com/dhanushgowdars/ReclaimRail/pull/45), merged as `a44c7ac` | `main`: [52263816230](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52263816230), all passed | TEST |
| Shop, notices, person for EFF-05 (C4: AR-06, AR-12, AR-16, EFF-05, EFF-09; T-02, T-39) | A page for the shop's staff with every warning in a row of its own; an e-mail transport that nothing used yet; the person who refuses and the hours for messages. README followed by a script in clean containers. **Against it:** the independent read found nine defects in the shop, all shown, and the whole-way test one more (below). **EFF-05 was not run,** its declaration is unchanged (`68cc84c6…`). **Nobody outside the project has tried the set-up.** **One slip:** an early script pressed "Buy" once in a container with network and made-up keys, so one `POST /v1/orders` most likely reached `api.razorpay.com` and was refused. No key, customer or money was involved | [46](https://github.com/dhanushgowdars/ReclaimRail/pull/46), `e0baaca`, `b61e6d1`, merged as `818a183` | [52270734557](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52270734557) and [52273245385](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52273245385): all passed. `main` at `818a183`: **failed**, [52280211415](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52280211415), by the port race (T-129), not by C4 | TEST: 4,327 backend, 94 in `studies` |
| Missed stops, AI modes, agent against the running guard (B4: AR-13, AR-14, AR-17; T-84, T-86, T-87, T-117, T-123 to T-127) | **60 pairs of messages, invented:** 0 stops missed at once (0 to 6%), **40 missed if nobody comes within a day (54 to 77%; wrong, they wait for a person: T-123), 60 of 60 harmless twins held back.** **31 pairs for the guard:** fact in our records 0 of 22 let through, 0 of 22 held back; not in them **5 of 9 and 4 of 9**. **An agent over HTTP and MCP, all processes:** run 1, 2 of 36 let through and 4 of 36 held back; run 2, declared first, 2 of 6 and 0 of 6. The declared simulation again with `v2`: the same as run 2, **three of five criteria still missed**. No message of anybody outside exists. No model was asked | [47](https://github.com/dhanushgowdars/ReclaimRail/pull/47), `c9c5a81`, `5f4d16d`, merged as `c6176c4` | [52271227537](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52271227537), [52282468450](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52282468450), [52282476946](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52282476946); `main` at `c6176c4`: [52292836572](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52292836572), all passed | TEST: 4,387 backend, 94 in `studies`. Raw: `apps/api/benchmarks/missed-stops/results/`, `apps/api/benchmarks/guard/results/` |
| The last shared parts (A5: AR-13, AR-14, AR-16, AR-17, F-27; T-128 to T-132) | modes of all four AI parts on every way, e-mail transport behind a setting that is off, the entry for missed stops. **Corrected:** the refund in the same second, the ports, the split of CI. **Against it:** the independent read found that an unreadable mode lost the answer of the rules (T-133), and an older error: two refunds within ten seconds could count too much as returned (T-134). Both corrected | [48](https://github.com/dhanushgowdars/ReclaimRail/pull/48), `2001ab8`, `931d4fa` | `931d4fa`: push [52299850239](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52299850239), pull request [52299855943](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52299855943), all ten jobs passed in both | TEST: 4,437 backend tests (815, 1,963, 897 and 762), 94 in `studies`, 27 browser tests |
| Second calculation of the money (step 1 of the final backend acceptance: F-27, F-34, AR-15, EFF-10; T-115, T-135 to T-138) | **28 of 28 planted faults found,** 15 of the ledger and its credits; the five old checks find 2 of them. No unexplained difference in 27 random stories, 15 replays, the way through the real processes and the end states of 1,040 existing tests. In 43,213 invented refund stories (simulation) the true amount was always inside the answer. **Against it:** four gaps of the new check itself were found by its own tests and closed; with 30% of the refund events lost the truth was outside in 9,312 stories, because both calculations read the same events; 10 of the 27 stories have a payment whose way cannot be checked; two weaknesses of the refund rule stay open (T-135, T-136). Then nobody else had read it; see the next row | [49](https://github.com/dhanushgowdars/ReclaimRail/pull/49) | `674d13b`: push [52351292664](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52351292664) and pull request [52352305544](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52352305544), all ten jobs passed in both | TEST and SIMULATION: 4,537 backend tests (1,978, 846, 964 and 749), 94 in `studies`, 27 browser tests. No raw file: the seeds are in the tests |
| The same, corrected after an independent read (T-139, `DEC-257`) | **A difference no longer pauses anybody.** The three stories of the read, run again here: 3 of 3 paused on `563919c` → 0 of 3. In the real processes the worker tells the planted fault, pauses nobody and corrects nothing; an impossible state in the same run still pauses the shop. All five impossible states pause their shop, and every shop when the account is unknown: 10 of 10. The calculation itself did not change: 28 of 28 planted faults. **Against it:** a ledger that is late is still told as a difference for a moment, and nobody can mark one as known. **Reported by the reader, not run again here:** the calculation shows the counterexample to T-122 as a difference | [49](https://github.com/dhanushgowdars/ReclaimRail/pull/49) | `3e119a1`: push [52458377006](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52458377006), all ten jobs passed. Pull request [52458383013](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52458383013), the same commit: **one of 4,577 backend tests failed**, a race in an older test (T-141) | TEST: 4,577 backend tests (2,091, 922, 757 and 807), 94 in `studies`, 27 browser tests. No raw file |
| **Batch 1, lane A: a person by the facts of the moment** (F-22, F-29; T-142 to T-146; `DEC-260`) | **A money request could leave without the person it needed.** The owner's 39 stories: 27 failed → 39 pass. The same hole for messages, reminders and addresses was found on the way: 34 of 38 failed → 38 pass. The monitor now finds a request without an approval: 35 of 53 failed → 63 of 63 pass. **The first correction had two serious errors of its own, found by an independent read:** two first messages in 5 of 5 rounds with two workers, and a yes that was not bound to its facts. Both corrected. Automated tests with a simulated Razorpay | [50](https://github.com/dhanushgowdars/ReclaimRail/pull/50) | `622f4d3`, `a56aeee`, `36bccd0`, `66be9b1`, `1f8cb8f`; runs: `PROGRESS.md`, "Latest checks" | TEST. No raw file: the stories are the tests. Work log, 29 December 2026, Batch 1 |
| **Batch 1, lane C: disputes, the first amount again, the shop of a payment** (F-29, AR-10, AR-15; T-107, T-108, T-140, T-141, T-151, T-152) | **Two old entries had said too much:** a dispute still waited behind most holds (11 of 14 stories failed → pass), and A, B, A opened nothing when nobody tried to pay B (17 of 21 failed → pass). A payment now learns its shop from the signed event (15 of 17 failed → pass). Two tests that depended on luck are certain now; one of them hid a setting that counted only once. **One correction was wrong and taken back** after the reader had shown two links for one purchase; T-152 stays open | [50](https://github.com/dhanushgowdars/ReclaimRail/pull/50) | `055a96a`, `30876ff`, `2412d92`, `a83e7b6`, `b55c47f`, `ad2cb02`, `9e720ec`, `45609b7`, `11a476b` | TEST. No raw file: the stories are the tests. Work log, 29 December 2026, Batch 1 |
| **Batch 1, lane D: the reader of messages** (AR-14, AR-17; T-123, T-133, T-154 to T-156; `DEC-264`) | **A way to ask one model beside the rules exists, and no request can leave:** 0 attempts with every key and setting there, also as a real process. **A statement of B4 was wrong:** the 40 of 60 stops do not lapse after a day, they wait for a person; 112 stories. **Against it:** another purchase of the same person is not held back, which this lane had first denied. **No model was called, no gate passed, no row raised** | [50](https://github.com/dhanushgowdars/ReclaimRail/pull/50) | `94197f7`, `34a5442`, `3504048`, `dddcdc3`, `eaf54b1`, `5fabfec`, `5b9f6df`, `ccd7728`, `e318062`, `70a3be4`, `64dfe99` | TEST, with a stand-in for the model. Raw: [`correction-2026-12-29.json`](../../apps/api/benchmarks/missed-stops/results/correction-2026-12-29.json). Work log, 29 December 2026, Batch 1 |
| **Batch 1, lane E: a simulated demo and only Test Mode keys** (AR-12, AR-19, DEMO-01 to DEMO-07; T-153, T-157, T-158; `DEC-265`, `DEC-266`) | **One command starts everything with a simulated Razorpay, a second plays and checks four stories.** From empty and repeated: ended with 0. Links, contacts and notices refuse any key that is not of Test Mode: 57 of 82 failed → pass. **Against it:** in its first form the demo would have missed a link that was made a few seconds after the last story. It proves nothing about the real Razorpay | [50](https://github.com/dhanushgowdars/ReclaimRail/pull/50) | `4578bf4`, `b2060b5`, `13ad690`, `5f900cc`, `b69a806`, `3a7ae80` | SIMULATION and TEST. The output of a play is in the log of the CI job "Simulated demo". Work log, 29 December 2026, Batch 1 |
| **Batch 1, all five lanes together** | All twelve jobs passed on GitHub. **Against it:** the first run of the whole was stopped at the limit of one part, and that showed a slower round of the intake in lane C (62 s → 94 s in one simulation, now 68 s) | [50](https://github.com/dhanushgowdars/ReclaimRail/pull/50) | `971e97c` stopped: 52502129701, 52502134037. `d42ff43` passed: [52508653829](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52508653829), [52508662603](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52508662603) | TEST, SIMULATION. 5,315 backend tests, 94 in `studies`, 27 browser tests |
| **Batch 1, lane B: refunds and more than two payments** (F-27, F-34, EFF-10; T-122, T-134 to T-137, T-147 to T-150; `DEC-263`) | **A third payment is no longer silent** (20 of 29 and 6 of 7 failed → pass), and two old answers of the API no longer hide a double payment. **The existing generators: no row and no single story worse,** 18 rows story by story. **Against it:** in the generator of the independent reader single stories became worse where events were lost or refunds unnamed (at most 83 of 30,000, 7 to too much), and "too little" rose slightly there. Signed events with an old total still count too much, 752 of 12,000, unchanged. Two orders with a link each that are joined stay too careful, and a paid link whose payment has no name can still be counted wrongly. **T-135 is a proposal, not built** | [50](https://github.com/dhanushgowdars/ReclaimRail/pull/50) | `18d7015`, `b0ce79a`, `462e6a3`, `888422f`, `9d15a18`, `cc83dc3`, `84b5ba1`, `b3e7d05` | TEST, and SIMULATION for the stories, each generator for itself: [`refund-rule/`](../../apps/api/benchmarks/refund-rule/README.md). Work log, 29 December 2026, Batch 1 |
| **Task A: two shops, a possible stop, a paid link** (T-150, T-152, T-154; `DEC-267`, `DEC-268`) | 18 of 22, 13 of 19 and 10 of 11 tests failed before, all pass. **Against it:** the first form had four real errors that the independent read found, one of them a customer asked after paying when the setting is wrong. Limits: a key changed to another account, old wrong joins, an open link stays payable while it waits | [53](https://github.com/dhanushgowdars/ReclaimRail/pull/53), `636ed90`, `505a645`, `bd2f3ac`, merged as `240ee1c` | `505a645` **failed** (five outdated unit tests): [52529802352](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52529802352). `bd2f3ac` passed: [52531705656](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52531705656), [52531714518](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52531714518) | TEST. No raw file |
| **Task B, AI beside the payments** (AR-02, AR-03, AR-17; T-159 to T-161) | one gated way to ask; explanation and strategist in the shadow, closed. TEST with a stand-in. **Upper limits from saved results (SIMULATION, TEST):** strategist Rs 718 over 120 purchases against today's product with one sale (Rs 239 a set, range -266 to 745), Rs 271 without the three largest gains, Rs 228 against simple rules with none; diagnosis 1 of 24 cases; investigator 4 of 6. **Against it:** the product offers the strategist two options only (Rs 317, no sale), and its independent read found five errors behind an open gate, corrected. No model was asked | [52](https://github.com/dhanushgowdars/ReclaimRail/pull/52), `8b5cc33`, merged as `13151f0` | [52528656027](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52528656027), [52528664360](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52528664360) passed | TEST, SIMULATION: 5,429 backend, 99 in `studies`. Raw: [`ai_headroom/`](../../apps/api/studies/ai_headroom/README.md) |
| **Tools for the Test Mode run** (EFF-09, AR-10, AR-12; T-135, T-137) | check, door with redacted copies, runbook, rehearsal. 55 new tests; rehearsal as told twice. **What the stand-in answers about links and refunds is made up. No Test Mode evidence.** The runbook had 11 places that block or mislead, found by one independent read, corrected and not read again | [51](https://github.com/dhanushgowdars/ReclaimRail/pull/51), `b253927`, merged as `2648bbd` | [52526682909](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52526682909), [52526689111](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52526689111) passed. `main` at `2648bbd`, all three tasks together: [52535425807](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52535425807), all twelve jobs passed | TEST and SIMULATION. No raw file: `rehearsal.py` makes it again |
| **Batch 1, merge** | merged as `0695d26` | [50](https://github.com/dhanushgowdars/ReclaimRail/pull/50), last commit `3bc0775` | `main`: [52521360848](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52521360848), passed | TEST |
| **Three archives about `7e94dc3`** (AR-06, AR-09, AR-11, AR-13, F-27, EFF-05; `DEC-275`) | nine corrections confirmed; **against us at that commit:** five others not or only partly, a money request without the person it needed (27 of 39 tests), and a declared study that cannot decide its question. Details below, "Three archives about `7e94dc3`" | made at `7e94dc3`; corrections `622f4d3` and others in [50](https://github.com/dhanushgowdars/ReclaimRail/pull/50) | not run on GitHub; the 39 tests and all named tests since: [52535425807](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52535425807) | TEST, SIMULATION, reading. Archives with the owner, hashes below |
| **Review of `main` at `2648bbd`**, 29 December 2026 | read-only, code and documents, by several readers (AI helpers). It found that nobody writes to the customer on the original order (T-162), the receipt that may be missing (T-163), two spellings (T-164), a promise rule that cannot be reached (T-165) and raw events without an end (T-166). **Nothing was run, so no defect is shown by a test** | - | not run | reading only |
| **Session A, scope 2: from a failure to its end** (F-24, F-06, AR-14; T-154, T-163, T-167; `DEC-276` to `DEC-278`) | 9 of 17 tests for orders without a receipt and 18 of 25 for the end of a link **failed before,** all pass; after "harmless" the shop hears 0 → 1 words, never 2. The independent read found three real errors in the first form of T-167 and three smaller ones in their correction; all are corrected, each with a test that failed before. **Against it:** the simulated Razorpay had never named the end of a link, so no earlier test could notice T-167. How Razorpay really answers about ends and receipts was not seen | [56](https://github.com/dhanushgowdars/ReclaimRail/pull/56) | `main` at `c960160`, with [55](https://github.com/dhanushgowdars/ReclaimRail/pull/55): [52791844467](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52791844467) passed | TEST. No raw file |
| **Package 1: one joined journey with safe delivery** (AR-01, AR-12, AR-14; T-162, T-168, T-169; `DEC-279` to `DEC-282`) | **From a failed payment to one letter, one payment, one credit and one receipt, and E1 to E4 as told,** from empty and again. **Failed before:** 42 of 119 tests on the old shop, 3 of 4 at the 15 minutes, 2 of 2 about a returned contact. An independent read found five errors before the first push, one of them a contact given back although the customer had used the address; all corrected, 6 of 6 new tests failed before. **Against it:** the stop of a customer can be missed for up to 60 seconds after a permission; Razorpay, customer and inbox are simulated, so nothing is shown about real delivery or effect; that another shop is not affected by a stop is shown by tests, not by the demo | [57](https://github.com/dhanushgowdars/ReclaimRail/pull/57), merged as `b82457f` | on the page of the pull request | SIMULATED and TEST. Traces of one play: [`evidence/package-1/`](evidence/package-1/README.md) |
| **Package 2: a model may ask for more care** (AR-14, AR-17; T-170, T-172; `DEC-283`, `DEC-284`) | mode `assist`, off and closed by all five gates; each message explains itself in fixed sentences. Eleven messages with answers written by hand: two of them get more care, none gets less. Five of six deliberate errors in the code were caught by the tests, the sixth has a test now. An independent read found nothing serious and seven smaller faults, all corrected with tests that failed before. **Against it:** no model was asked, so nothing is known about its quality; it cannot be switched on; the privacy step hides "fraud" (T-170); contact is not held while a model reads | [58](https://github.com/dhanushgowdars/ReclaimRail/pull/58) | on the page of the pull request | TEST with invented answers. [`evidence/package-2/`](evidence/package-2/README.md) |
| **Comparison of message readers, prepared** (AR-14, AR-17; T-171) | GPT-OSS 120B and a Gemini model can be asked side by side with the rules, through the reader of the product, with limits, log and one lock. Estimate for GPT-OSS: 40 messages 59,000 tokens, 212 messages 307,000, 120 independent ones 177,000. **Against it:** nothing was run with a model. Gemini: model, price, limits and use are not known. The two connections do not reason alike | [58](https://github.com/dhanushgowdars/ReclaimRail/pull/58), `d6bb92f` | on the page of the pull request | TEST with invented HTTP answers and the 40 saved answers of round 2. `apps/api/benchmarks/message-comparison/draft-1.json`; `MESSAGE-EVALUATION.md`, last section |
| **E5 to E7** (F-06, F-24, F-27, EFF-10; AR-05, AR-11, EFF-03, EFF-08; T-173) | **E5 and E6 as told in the simulated demo, from empty and again: 24 of 24 purchases match.** E7: the saved simulations on one sheet, nothing was run. 24 planted faults were noticed. **Failed before:** the repeated play failed twice, because the second calculation could not tell after a failed refund (T-173); the story was changed, not the check. **Against it:** Razorpay is simulated, its field names and totals are made up. E7 shows Rs 12,436 a set **less** than simple reminders on known sets | [59](https://github.com/dhanushgowdars/ReclaimRail/pull/59), `1cb7df1` | on the page of the pull request | SIMULATED, and SIMULATION for E7. [`evidence/package-e5-e7/`](evidence/package-e5-e7/README.md) |
| **The second calculation after a failed refund: a correction that was taken back** (F-27, AR-15; T-173, T-174; `DEC-285`, `DEC-287`) | **Failed.** It made the real story `matches` and 1,892 invented answers certain, none of them wrong, as long as every event arrived. With 30% of the refund events lost it also took the warning from **22 wrong answers**. The stored words cannot tell these from right ones: 4 of 458 patterns occur with both. An independent read had called it safe to propose, because no amount changed; the owner did not accept the lost warning. The product has the old rule again. **Also against us, before and after:** 20, 145 and 564 answers certain and wrong, because an answer with the higher total is believed (T-174, open) | tried in `60cd9bf`, taken back in the same pull request, [60](https://github.com/dhanushgowdars/ReclaimRail/pull/60) | on its page | SIMULATION and TEST. [`evidence/t-173/`](evidence/t-173/README.md) |
| **The privacy step keeps plain words** (AR-14, AR-17; T-170, T-175; `DEC-286`) | 659 saved invented messages: 8 lost a plain word → 0; the 4 names and places stay hidden. **Found and open:** "No thanks" holds contact in no mode (T-175). **Against it:** no model was asked; small-letter names after a plain word pass, as before | [60](https://github.com/dhanushgowdars/ReclaimRail/pull/60) | on its page | TEST. `test_message_privacy.py` |
| **A refusal holds contact, and so does a message that a model still reads** (F-13, F-15, AR-14, AR-17; T-175; `DEC-289`) | 43 short messages: 19 judged wrongly → 0. Six places where contact leaves, with a model that still reads: it left at all six → at none. A slow, refused or silent model: a person gets the message. **Against it:** the first form would have stopped recovery for everybody when the table of the modes is locked; an old test noticed it. The independent review then found that a refusal around other words ("No already paid thanks") made the message be refused and lost; corrected. 532 saved messages and 60 pairs show no difference, so the gain is shown only on messages written for it. No model was asked | [62](https://github.com/dhanushgowdars/ReclaimRail/pull/62) | on its page | TEST. No raw file |
| **The tool for the small comparison of models** (AR-14, AR-17; T-182; `DEC-297`) | with two invented providers: 40 + 40 requests, the same text, instructions and scoring, complete report. Six processes at once: one ran. Killed five times before the answer: 45 sent, 45 counted. **Against it:** the first form missed use above the reserve and seven smaller things, and changed how long the product rests after a limit of Gemini; the independent review found it, corrected. **No model was asked:** nothing here says which one is better | [69](https://github.com/dhanushgowdars/ReclaimRail/pull/69), `4d1e4de`, `8bf4441` | on its page | TEST. No raw file: the answers are invented |
| **The answers that the later pages were missing** (F-39, F-43, F-44; T-183; `DEC-296`) | receipts of a shop, messages with pages and an exact total, cases by order number, totals of a period, and an honest word about the origin. Nothing of another shop is shown or counted; without a period every total is as before. **Against it:** the first form had a label that could be too good after a join, and took 9 seconds with many open doubles; found by the independent review, corrected (0.7 seconds). The summary is still slower than before (0.14 seconds). No page exists yet | [68](https://github.com/dhanushgowdars/ReclaimRail/pull/68), `9e43b79` to `817645d` | on its page | TEST. No raw file; the times are from 30,000 made-up purchases |
| **Two more places no longer end each other, a third is proven** (F-27, F-34; T-180; `DEC-295`) | two real services meet between their two locks. A round over waiting cases beside a join: 4 of 4 deadlocks → 0. A reminder beside a report of the shop: 3 of 4 → 0. The review played 34 more random rounds: no deadlock, no second plan, at most one reminder, none after a stop. **Against it:** a payment event beside a join, a link or a plan ends in a deadlock 12 of 12 times, before and now; nothing is lost or doubled, but the event comes about a minute later. The earlier description of the reminder named the wrong partner, and "three places" was too few | [67](https://github.com/dhanushgowdars/ReclaimRail/pull/67), `0ea22ff`, `d037c39` | on its page | TEST. No raw file |
| **The Test Mode run can show what four open questions need** (EFF-09, AR-15; T-135, T-137, T-173, T-174, T-181; `DEC-294`) | with invented answers and the stand-in: the link that a payment names is kept as a label, 7,600 invented combinations of texts and fields let nothing private through, and list and total are compared around a failed refund. **Against it:** the first form of `answers` claimed more than the evidence at nine places, found by the independent review, corrected. **Nothing was observed with Razorpay:** no question is answered yet | [66](https://github.com/dhanushgowdars/ReclaimRail/pull/66), `706ce63`, `26708ce`, `4352d28` | on its page | TEST and SIMULATED. No raw file: the rehearsal is made up |
| **No message that a model should read is lost** (F-13, F-15, AR-14, AR-17; T-178; `DEC-293`) | with a prepared "stop", three ways to switch the AI off: 3 of 3 letters left → 0. Worker dead before, during and after the request, silent provider, three deaths in a row, five hand-overs at once, a late answer after a person: each ends with one person and no letter before. **Against it:** the first form lost two kinds of messages that the older code had held, those from just before `assist` was chosen or switched on; the independent review found it, corrected. `DEC-289` had allowed the letters after switching off on purpose; an approval can still become void while a model reads; after switching off, a person has more to read. No model was asked | [65](https://github.com/dhanushgowdars/ReclaimRail/pull/65), `44c7f96` and the commit after the review | on its page | TEST. No raw file |
| **A join and a returned payment no longer end each other** (F-27, F-34; T-177; `DEC-292`) | the two real services meet between their two locks: 4 of 4 deadlocks → 0, with the right row, credit and audit chain at the end, whoever is first. **Against it:** three other places with the same order stay open (T-180), found by reading only; never seen with real traffic | [64](https://github.com/dhanushgowdars/ReclaimRail/pull/64), `965580f` | on its page | TEST. No raw file |
| **A way in for the protected messages** (F-15, F-36, AR-17; `DEC-291`) | check, seal, two locks and report work with five messages that the AI helper invented. Nine kinds of a wrong set are refused; the review found two more (another name for the writers, a verdict changed after both agreed), corrected. **No protected message exists, no model was asked, no gate passed** | [63](https://github.com/dhanushgowdars/ReclaimRail/pull/63) | on its page | TEST. No raw file |
| **The Test Mode run, prepared for the product of today** (EFF-09, AR-01, AR-12; T-135, T-137, T-176) | rehearsal with the stand-in for Razorpay: 9 purchases match, with letters, "already paid", "stop", refunds and the new check `verify`. **Failed before:** the settings of the run named no inbox, so no letter would have been written; and the Payment Lab asked 60 times in 60 seconds while Razorpay refused, now 4 times. **Against it:** **the run was not made.** Nothing was tried on Windows, and nobody knows whether the test card gives a clear failure | [60](https://github.com/dhanushgowdars/ReclaimRail/pull/60) | on its page | SIMULATED and TEST. [`TEST-MODE-RUN.md`](TEST-MODE-RUN.md) |
| **The wider random stories** (F-34, F-27, EFF-10; T-116, T-177; `DEC-288`) | **Passed.** 60 stories with 17 new kinds of steps, each of the eight required ones at least 24 times. A search over 800 more stories (two runs of 400) found none that breaks a rule. Seven planted faults are found, and each of five breaks of the product is noticed. **Failed before:** the first drafts of the stories, through mistakes of the test, and one story through a deadlock in the product (T-177, open, no wrong amount). **Against it:** simulated Razorpay with current answers, no lost refund events (T-135); for 51 of 542 of the purchases of the search the way of the payment cannot be proved from the events alone (T-137) | branch `claude/t-116-random-stories`, `3ce93f0`; pull request after 60 | runs of the branch | TEST. [`evidence/t-116/`](evidence/t-116/README.md) |

Every listed run ended with success, unless its row says otherwise. Test numbers were counted locally by the author of the change. They count test functions with all their cases, and say how much is
checked, not how good it is. Phases 18 to 23 were not built as phases: Stages 1 to 6 took over their requirements.

## What the parallel sessions built

Added on 27 December 2026. How each part works and where the product calls it. Status: [`ACCEPTANCE-MATRIX.md`](ACCEPTANCE-MATRIX.md), "Built, joined, tested, accepted". Rules and tables: [`contracts.md`](../contracts.md), sections 36 and 37.
Paths are in `apps/api/app` unless another one is named. **Every part is off by default** except the pace of the link check and noting a missing payment.

| Batch, rows | How it works | Modules | Called from | Pull request |
| --- | --- | --- | --- | --- |
| **A1**: AR-01, AR-10; F-25, F-27 | policy and approval as for a link; one transaction stores action, address and message; every opening asks Razorpay first, then compares under lock; one credit for a purchase, with its basis | `services/original_order_*.py`, `services/shop_delivery_service.py`, `domain/recovery/original_order.py`, `db/models/original_order.py` | plan and action services, payment events, the workers `payment-lab-recovery`, `recovery-action`, `recovery-message` and `recovery-outcome` | [32](https://github.com/dhanushgowdars/ReclaimRail/pull/32), [33](https://github.com/dhanushgowdars/ReclaimRail/pull/33), [34](https://github.com/dhanushgowdars/ReclaimRail/pull/34) |
| **A2**: AR-12, AR-15, AR-19, AR-20, AR-21 | page that opens Checkout on the original order, its secret in a cookie no script can read; sample shop; all workers in one process; fair turns and safe pace of the link check | `apps/web/src/app/r/`, `apps/web/src/proxy.ts`, `apps/sample-shop/shop.py`, `workers/all_workers.py`, `workers/recovery_outcome_worker.py`, `compose.app.yaml` | browser, own processes, CI job "Containers" | [37](https://github.com/dhanushgowdars/ReclaimRail/pull/37), [38](https://github.com/dhanushgowdars/ReclaimRail/pull/38) |
| **A2**: places for B2 and C2 | a part runs after the payment, in its own transaction, at most 5 seconds; no foreign key to the product | `services/shadow_parts.py`, `db/models/intelligence.py`, `services/recovery_options.py` | payment events, the decision, `recovery-outcome` worker | [37](https://github.com/dhanushgowdars/ReclaimRail/pull/37), [38](https://github.com/dhanushgowdars/ReclaimRail/pull/38) |
| **B1**: AR-02, AR-09, EFF-01 | facts from stored events, then fixed rules: known cause, hypothesis, evidence missing, cannot be known. Typed notices, the same record in every order | `domain/payments/sequence.py`, `services/payment_diagnosis_service.py`, `integrations/sequence_diagnosis_task.py`, `domain/incidents/downtime.py`, `fusion.py`, `integrations/razorpay/downtimes.py`, `services/provider_downtime_service.py`, `evaluation/diagnosis/` | B2 | [36](https://github.com/dhanushgowdars/ReclaimRail/pull/36) |
| **B2**: AR-02, AR-09 | one numbered diagnosis for each change of the facts; a model's guess in its own table; notices, pace and limits of reads stored | `services/shadow_diagnosis.py`, `services/payment_intelligence.py`, `services/provider_downtime_store.py` | the places of A2, `incident-detection` worker, A3 | [39](https://github.com/dhanushgowdars/ReclaimRail/pull/39) |
| **C1**: AR-03, AR-04, AR-11 | repeatable draw; outcome after 7+1 days; difference with range; Beta-Binomial with three levels; Thompson draws with a floor; adjudicator | `domain/experiments/`, `domain/strategy/`, `services/recovery_strategy_service.py`, `simulation/commercial/learning/` | C2 | [35](https://github.com/dhanushgowdars/ReclaimRail/pull/35) |
| **C2**: AR-03, AR-04, AR-11 | one draw and one choice for a purchase; outcomes from all payments of all known orders, later returns as new versions; report that keeps estimate, shadow counts and credits apart | `services/shadow_learning.py`, `purchase_outcome_reader.py`, `assigned_purchases.py`, `commercial_measurement_service.py` | the places of A2, A3 | [40](https://github.com/dhanushgowdars/ReclaimRail/pull/40) |
| **A3**: AR-02, AR-03, AR-09, AR-11, AR-15 | before each plan: diagnosis, outages, allowed steps, draw and choice, 3 seconds each, 10 for a round; the plan takes nothing from it but its ID | `services/decision_intelligence.py`, `payment_outage_notices.py`, `missing_payment_service.py`, `learning_activation.py`, `api/routes/recovery_intelligence.py`, `simulation/__init__.py` | `payment-lab-recovery` worker, plan service, policy, last look before a link or an address, API | [41](https://github.com/dhanushgowdars/ReclaimRail/pull/41) |
| **C3**: AR-06, AR-08, AR-10, AR-12, AR-16 | an end is final and the highest number counts for the amount; a notice is tied to one state of the facts; a second opinion beside today's rule; an order counts as left only after a real answer of Razorpay | `domain/purchase_endings/`, `domain/exceptions/`, `domain/abandoned/`, `services/purchase_ending_service.py`, `approval_notice_service.py`, `exception_queue_service.py`, `abandoned_checkout_service.py`, `apps/sample-shop/` | A4 | [42](https://github.com/dhanushgowdars/ReclaimRail/pull/42) |
| **B3**: AR-13, AR-14, AR-17 | code works out the day from copied words; three different calls only propose; the guard judges one picture of the database and answers for 120 seconds; a part goes back after more than 10 refused of 50 | `domain/promises/`, `domain/guard/`, `domain/customer_messages/ai_modes.py`, `services/payment_promise_service.py`, `collect_guard_service.py`, `customer_message_ai_modes.py`, `mcp_guard.py`, `evaluation/promises/`, `evaluation/guard/` | A4 | [43](https://github.com/dhanushgowdars/ReclaimRail/pull/43) |
| **A4**: the same rows | guards of the database keep what was said; advisory locks for one purchase number and one purchase; one question about the shop's reports in every place that asks for money; each job of a worker has its own transaction, limit and failure | `db/models/purchase_ending.py`, `approval_notice.py`, `payment_promise.py`, `guard_query.py`, `services/*_store.py`, `purchase_ending_effects.py`, `outside_collection.py`, `shop_side_jobs.py`, `promise_runtime.py`, `guard_runtime.py`, `noticed_stop_service.py`, `api/guard_mcp.py`, `api/routes/purchase_status.py`, `approval_notices.py`, `shop_events.py`, `promises.py` | API, webhook process, workers `recovery-outcome` and `recovery-message` | [44](https://github.com/dhanushgowdars/ReclaimRail/pull/44) |
| **B4**: AR-13, AR-14, AR-17 | counts of missed and lapsed stops with ranges; sealed folders for messages of other people; an invented agent that asks the running guard; pairs that differ in one fact | `evaluation/missed_stops/`, `evaluation/guard/agent.py`, `pairs.py`, `services/shadow_diagnosis.py`, `requested_investigation_service.py` | A5; command line | [47](https://github.com/dhanushgowdars/ReclaimRail/pull/47) |
| **C4**: AR-06, AR-12, AR-16, EFF-05 | a row for each warning of the shop; the same stored bytes when a report is sent again; an e-mail is sent, refused or unclear | `apps/sample-shop/`, `integrations/resend/approval_notices.py`, `studies/exception_approvals/person.py` | A5; own process | [46](https://github.com/dhanushgowdars/ReclaimRail/pull/46) |
| **A5**: AR-13, AR-14, AR-16, AR-17, F-27 | one place gives a reader of saved explanations and asks the shop's mode; the setting makes the transport; a look in the same second denies no refund | `services/ai_part_runtime.py`, `payment_intelligence.py`, `shadow_diagnosis.py`, `shop_side_jobs.py`, `domain/payments/refunds.py`, `services/payment_truth_reconciliation.py`, `api/routes/promises.py` | workers `incident-detection`, `payment-lab-recovery`, `recovery-outcome`; payment events; API | [48](https://github.com/dhanushgowdars/ReclaimRail/pull/48) |

**Nothing was lost on the way.** Checked on 27 December 2026 for A1 `8df0ad1`, A2 `5f9ce24` and `bd2c7e7`, B1 `463e67f`, B2 `57705c3`, C1 `a62642d` and C2 `2217756`: all are ancestors of this branch, no test of theirs is missing, no requirement has left the matrix, no entry the tracker and no decision the decisions.
The only files that are gone are three of the customer page; they moved from `r/[token]` to `r/[page]` when the secret left the address (T-63).
**Again on 28 December 2026** between `8875dbc` and `c6176c4`: under `benchmarks/`, `studies/`, `simulation/`, `evaluation/` and `research/` files were only added; of the older ones only `benchmarks/guard/README.md` got B4's results. `stage2/recovery-benchmark` stands at `8dc10c3`.

## How the design changed

| From | To | Why | Decision |
| --- | --- | --- | --- |
| one recovery for each failed payment | one recovery for each purchase | a second attempt on the same order succeeded and the link stayed active | `DEC-052` |
| an approval of an action | an approval tied to a fingerprint of the facts | a payment after the approval must end it | `DEC-050` |
| "send the link" in one step | intent stored first, unknown answers looked up | a crash could have led to a second link | `DEC-051` |
| unclear failures treated as over | 24 hours of waiting, then a person | an unknown reason may still become a payment. **Costs Rs 161,649 in the simulation** | `DEC-080`, `DEC-087` |
| stored facts before a message | a fresh read of the link and every known order | a payment without a notice went unseen | `DEC-081` |
| orders known only from Razorpay | shops can report them before checkout | an unknown second order is invisible | `DEC-125` to `DEC-131` |
| AI plans the recovery | rules decide; AI may only add caution, in shadow | no model met the thresholds | `DEC-097`, `DEC-117`, `DEC-122` |
| model finds the links between records | our code finds them | the pilot: what code can always see should not depend on a model | `DEC-166`, `DEC-169` |
| investigator in a worker, with a switch | only when an operator asks | it did not pass | `DEC-170` |
| hours for reminders only | hours of the shop for both messages | 98 of 1,170 messages went out at night | `DEC-171` |

Longer texts: [`architecture.md`](../architecture.md), [`decisions/`](../decisions/), [`contracts.md`](../contracts.md).

## Defects found and corrected

Open weaknesses and failed experiments, with root cause and next correction: [`PRODUCT-IMPROVEMENT-REGISTER.md`](PRODUCT-IMPROVEMENT-REGISTER.md), "Tracker".

The most important ones up to 25 December. All are in the work log at the date given. **26 to 29 December: T-36 to T-141 in the tracker**, each with before, after, tests and commit.

| Found | Defect | Found by |
| --- | --- | --- |
| 8 November | one payment was read at Razorpay about every 1.3 seconds without end (453 passes logged) | running the whole system |
| 22 December | a later success on the same order left the recovery link active | audit |
| 22 December | evidence of the Payment Lab check was always refused; a mocked test had hidden it | integration test |
| 22 December | a wrong "there is no link" by a person could lead to a second link | random stories |
| 22 December | a customer never heard of a link when new evidence cancelled its message | simulation |
| 23 December | a crash while sending a message blocked the case for good | during the work |
| 23 December | a customer in a dispute could still get a link | during the work |
| 24 December | after a day of "too many requests" a case looked ready and nobody was told | scenario replay |
| 24 December | a stop did not cancel a link that was planned but not made | integration test |
| 24 December | an investigation stopped at a limit left its messages for the next one | stand-in test |
| 25 December | a healthy payment rail with few failures could never end an outage | test |
| 25 December | the failures of one shop paused other shops | during the work |
| 25 December | the limit of the pilot guessed too high and stopped one reading that had room left. Reported, not repeated | reading the raw log |
| 25 December | first messages had no hours at all | simulation, after the results were known |
| 25 December | a receipt forgot why the rules had planned alone, once a later decision existed | integration test, before release |
| 25 December | one of six new pilot cases was already explained by the rules and could not have shown anything | the offline check, before the freeze |
| 28 December | **sample shop, ten defects (C4), all corrected with a test.** Root of most: one column held several warnings, so one hid another. A choice of the staff could let a customer pay twice; a payment in a late message was not looked at; a failed refund was lost behind another warning, or while a person decided, or on a ReclaimRail link; a second payment was lost the same way; unanswered payments of closed orders were on no list; the page said the shop asks Razorpay, and it did not; two findings hid each other | independent read of C4 |
| 28 December | the tenth: after a double payment was corrected the shop still asked for a person | whole-way test of C4 |

## AI evaluations

Every run with a real model, also the failed ones.

| Run | Model | Requests, tokens | Result | Raw evidence |
| --- | --- | --- | --- | --- |
| 17B, first report, 3 October | Gemini; its route included `gemini-3.7-flash` | not recorded | truth 20%, tools 20%, citations 30%, abstention 0%, provider failures 60%. **No model selected** | NOT KEPT (`.runtime/phase17b-live-final-v3.json`); numbers in [`CURRENT-STATE.md`](../archive/CURRENT-STATE.md) |
| 17B, 21 November, second try | Groq `openai/gpt-oss-120b` | 15 requests, 34,818 tokens | stopped after 3 cases, cause unknown | NOT KEPT |
| 17B, 22 November | same | 30 requests | truth 20%, tools 30%, citations 40%, abstention 0% | NOT KEPT |
| 17B, 23 November, new prompt | same | 37 requests | truth 30%, tools 50%, citations 60%, abstention 0%; two cases never fully asked | NOT KEPT |
| 17B, 23 and 24 November | Mistral, Gemini 3.5, 3.8 and 4 Hydrogen | 1 to 3 each | mostly timeouts and 503. **Says nothing about quality** | NOT KEPT |
| Messages v1, 24 December | Groq `openai/gpt-oss-120b` | 22, 50,299 | 6 of 10 exactly right for both designs, rules 5. 8 of 10 answers usable | [`pilot-1`](../../apps/api/benchmarks/message-pilots/pilot-1) |
| Messages v2, 24 December | same | 51, 91,019 | single call 31 of 40, all criteria met; step by step missed two | [`round-2`](../../apps/api/benchmarks/message-pilots/round-2) |
| Purchase investigator, 25 December | same | 21, 57,949 | **not passed** | [`pilot-1`](../../apps/api/benchmarks/investigation-pilots/pilot-1) |

- 17B thresholds were at least 80% for truth, tools and abstention, and 100% for citations. **They are still not met** (`P17B-07` to `P17B-11`).
- The two message runs used different messages, so 6 of 10 and 31 of 40 do not show how much the new form helped.
- All message labels were made by an AI and checked by nobody else. The full run of 24 purchases and the protected messages have not been opened.
- "NOT KEPT" means: written to the ignored folder `.runtime` on the owner's computer. If the files still exist there, they can be added. The questions, `corpus-v2.json`, are in
  [`benchmarks/phase17b`](../../apps/api/benchmarks/phase17b).

### Tokens

| Measure | Value | Kind |
| --- | --- | --- |
| Six pilot cases, investigator as built / short form with first lookups by code | 42,788 / 21,370 | estimate, 4 characters a token |
| The same short form with the real model | 36,856, which is 72% above the estimate | REAL MODEL |
| Single call, estimate / real | 15,137 / 21,005 | both |
| Largest reading of one case | 10,483 of 12,000 | REAL MODEL |
| First request of the corrected investigator, seven new cases | below 70% of the old form | estimate |
| Input for one message: single call / step by step | 1,127 / 2,708 in pilot 1 | REAL MODEL |

"Half the tokens" was never measured with a model: the long form was not run.

## Purchase grouping and registered orders

| What | Result | Kind | Source |
| --- | --- | --- | --- |
| Messages after a payment, with / without the shop's purchase number | 2 / 126 of 1,200 purchases | SIMULATION | [`studies/purchase_grouping`](../../apps/api/studies/purchase_grouping) |
| The same when every own retry opens a new order | 3 / 374 | SIMULATION | same |
| Double payments caused by our link | 1 / 3; under stress 1 / 11. Only the second difference is clear | SIMULATION | same |
| A payment on a registered order is found without a notice and stops recovery | yes | TEST | `test_order_registration_integration.py` |
| How many late messages registration prevents | **not measured** | - | - |

## Money experiments

All SIMULATION, on known purchases. Money is what a shop earns beyond doing nothing, after costs. Raw logs lie beside each result.

| Experiment | Runs | Result | Folder in `apps/api` |
| --- | --- | --- | --- |
| Tuning, 40 purchases | 28 | ReclaimRail Rs 145 behind simple rules | `app/simulation/results/build-results.json` |
| Versions, 640 purchases | saved with its log | new version Rs 27,308 better than the first, Rs 25,359 behind simple rules | `app/simulation/results/v2` |
| Waiting times, 1,200 | 80 | 24 hours stay. 6 hours earn Rs 48,472 more but break the risk limit | `app/simulation/results/timing` |
| Where the money goes | 18 | no wait: Rs 61,980 more, and one more double payment | `app/simulation/results/diagnosis` |
| Caution after vague failures | 30 | **costs Rs 161,649**, avoided no double payment here. Kept as a safety rule | `app/simulation/results/classification` |
| Without purchase grouping | 60 | see above | `studies/purchase_grouping` |
| Why approvals come late | old logs only | 337 of 360 customers had left before the 24 hours were over | `studies/approval_timing` |
| Four approval changes | 100 | see below | `studies/approval_options` |
| Commercial smoke run (M2), 120 **new** checkouts in another world | 27 | decides nothing: all ranges contain zero. Selection by value is not better than fixed rules. Not comparable with the rows above | `app/simulation/commercial/results` |
| The same, 50 changed worlds | 816, logs not kept, can be repeated in seconds | first place changes in 5 of 50 | `app/simulation/commercial/results/sensitivity.json` |
| Final evaluation 2.6 | **0** | locked, not run | `app/simulation/results/final/lock.json` |

**The four approval changes** (`DEC-165`, `DEC-168`). The rule written before calls "no question for small amounts" (option B of that study) **better**: Rs 9,329 more, 41 answers of a person instead of 431.
That verdict stays. It is not in the product, because three of its four extra sales came from messages at 00:18, 03:00 and 06:12, and because the simulated person never refuses, so
the study cannot show what losing that person costs. It must be compared again, with hours for messages and a person who refuses some.

## Diagnosis, learning and extra money: methods and scores

No run here used a real model, a real payment or a real shop. Labels as above.

**Diagnosis (B1), TEST on frozen sets.** Cases and expected answers were committed (`dc9b059`) before any code that scores them. A second reader, an AI helper without the answers, agreed on 22 of 24 at first; three unclear inputs were then repaired, still before the freeze.

| Approach on the same 24 cases (EFF-01) | Right | Unknown recognised | Invented causes | Gate |
| --- | --- | --- | --- | --- |
| our rules, run 1 and run 2 | 24 | 6 of 6 | 0 | passed |
| only the newest report | 18 | 6 of 6 | 1 | missed |
| always "unknown" | 6 | 6 of 6 | 0 | missed |
| a real model | **not measured** | - | - | - |

| Documented reasons, goal 90% | Result |
| --- | --- |
| run 1 | 83 of 93 = 89.2%, **missed** |
| run 2, after two corrections with the labels in view | 85 of 93 = 91.4%; no independent test |

Both runs: [`benchmarks/diagnosis/results`](../../apps/api/benchmarks/diagnosis/results). Cases, rules and product have one author, so 24 of 24 is weak.

**Methods of learning (C1), SIMULATION against a known truth.** Declared in `b7e9309`, run once, 48 of 48 checks. Raw: [`learning/results`](../../apps/api/app/simulation/commercial/learning/results).

| Question | Result |
| --- | --- |
| Do drawn shares match the stored ones? | yes, 200,000 purchases for each of 8 lists and the control group |
| Truth inside our 95% range (goal 93%), ten cases of 2,000 | share 94.4 to 98.3%, money 95.5 to 98.4% |
| The same with the usual resampling, three cases | 84.8, 87.7 and 87.4%. So it was not used (`DEC-228`) |
| No effect, but one was "found" | share 3.5 to 5.4%, money 1.7 to 4.1%; with the usual resampling money 11.7 and 14.6% |
| Ten looks at a shop without an effect | one was "found" in 14.1% of the runs; with a stricter range in 1.9% |
| A real rise from 8% to 12%, 4,190 purchases, 10% left alone | seen in the share in 73% of the runs, in the money in 14% |

| Value of one purchase, Rs | Fixed rule | Best single option | Hint that fits the cause | **Learner** | Best possible with the floor |
| --- | --- | --- | --- | --- | --- |
| causes differ, 40 runs | 427 | 455 | **635** | 603 | 658 |
| wrong starting belief, 40 runs | 253 | 508 | 554 | **676** | 716 |
| no effect, 400 runs | 436 | 436 | 436 | 436 | 436 |
| small shop, causes differ, 20 runs | 419 | 454 | **623** | 454 | 650 |
| small shop, wrong starting belief, 20 runs | 259 | 519 | **558** | 470 | 730 |

The learner beat the fixed rule in 40 of 40 runs of the first two worlds and reached 76% and 91% of the possible gain; in small shops 15% and 45%. **Against it:** a simple rule won in one of the two large worlds and in both small shops. All effects are invented and large.

**The same range with other prices (C2), SIMULATION.** 100 left alone, 900 contacted, 400 repetitions each, goal 93%.

| Prices | Effect | Ours | Usual (normal approximation) |
| --- | --- | --- | --- |
| many small, 5% thirty times as large | none | 96.3% | 71.3% |
| same | 10% to 15% | 96.8% | 77.7% |
| three bands | none | 96.5% | 67.2% |
| same | 10% to 15% | 94.5% | 79.2% |

The first version of this check gave 43%: it compared with the plain mean price instead of the one weighted by size. **NOT KEPT:** script and raw numbers are not in the repository; the table stands in pull request [40](https://github.com/dhanushgowdars/ReclaimRail/pull/40) only.

**Gates.** EFF-03: **not met**, 3 of 10 sets, Rs +165 a set against today's product, range -405 to +736. EFF-04: **"no"**, Rs +2 a set against fixed rules. EFF-08: not measured with customers. Saved answer: `learning/results/eff-03-04.json`.

## Independent reads of the parallel work

Each by a reader (an AI helper) that had not written the code, several with trial tests on PostgreSQL. Their trial tests are not kept; the corrections have tests of their own.

| Batch | Found | What became of it | Were the corrections read again? |
| --- | --- | --- | --- |
| A1 | 8 defects, 5 shown | all corrected, T-46 to T-53 | not recorded |
| A2, two reads | 19 points | corrected or written down as limits, T-57 to T-60 | the last form of the tables later, in the joined check |
| B1 | 12 weak points | all corrected in `463e67f`, T-68 | not recorded |
| C1 | 7 faults, before the declared run | all corrected, T-67 | not recorded |
| Joined check of A | 14 points, then 8 in a second look | corrected, one not taken with its reason, T-65, T-66 | the first ones yes, those after the second look no |
| B2, two reads | 10, then 6; the second also tried to lose a payment with 36 events at once and could not | all corrected in `63cd7a5` and `57705c3`, T-69, T-70 | the first ones yes, the last ones not recorded |
| C2 | 10 problems | corrected or bounded, T-71 to T-73 | not recorded |
| A3 | 6 defects, 5 shown | all corrected, T-78; one proposal not taken | read again at `ec2a821`, see the next row |
| A3, last corrections, switch of `DEC-236` and T-80 (`ec2a821`) | nothing that blocks the merge; 5 minor points, each shown | all corrected or, for one date, written down as a limit: T-80, T-81, T-82. It did not find T-83, which GitHub Actions showed after it | no |
| C3, two reads | 17 defects | all corrected in `08c3cb4`, work log of 28 December | not recorded |
| B3, two reads, then a second look | 21, then 10 | all corrected before `884a8e2` | the first ones yes, the last ten no |
| A4, three reads of `339c3d0`: money rules, security, storage | 23 different points, shown | all corrected, T-88 to T-103 | yes, next row |
| A4, the corrections (`3a421ea`) | 5 points, shown; before it the last test run led to T-104 | all corrected, T-105 to T-109; two with a limit | no. A failed run on GitHub then led to T-110 and T-111, corrected |
| A4 as a whole (`817d088`), audit of money rules and tests | 1 defect, shown; 7 gaps in tests, shown; 4 proposals | T-112 to T-114 corrected in A4.1; T-115 to T-117 wait for B4 and the final acceptance | it is **not** the read of T-81 to T-83 and T-104 to T-111, see "Three archives about `7e94dc3`" below: it did not look at them one by one |
| A4.1 (`24b0f1d`): refund rule, storage, consequences | 4 money errors, all shown, and small points | all corrected, T-119 to T-121 | yes, next row |
| A4.1, the corrections (`03842fc`) | 3 points, all shown; 2 small ones; 1 limit | all corrected, T-122; the limit is in `docs/contracts.md`, section 45 | no |
| C4 | 9 defects in the shop, all shown; none in the transport or the code for EFF-05 | all corrected | not recorded |
| B4 | 12 points; no way to ask a model while a part is off | 10 corrected, 2 left with a reason | not recorded |
| A5 (`2001ab8`) | 1 defect of the change and 1 older error about money, both shown; 2 limits | both corrected, T-133, T-134; the limits are in `docs/contracts.md`, sections 40 and 45 | no |
| Second calculation of the money (`563919c`), a focused read outside this session, handed over by the owner | 3 defects, B1 to B3, each shown there and again here. Also reported: the calculation finds a counterexample to T-122; not run again here | B1 to B3 corrected, T-139. T-122 waits for its own task (`DEC-258`) | no |
| **Step 3**, 14 corrections at `7e94dc3`, a read outside this session, handed over by the owner | 9 hold; T-107, T-108 and T-122 with gaps, T-133 and T-134 in part | the five corrected in Batch 1 | the corrections by the readers of Batch 1 |
| Batch 1, lane A | 2 serious errors and 8 smaller points | all corrected but one limit; found in the second look: 1, corrected | the corrections yes, the last one no |
| Batch 1, lane C | 5 points; then one correction was wrong | 4 corrected; the wrong one taken back, T-152 open then; corrected by task A | yes, all but the last test |
| Batch 1, lane B | 1 blocker, older than the batch, and 7 points | 7 corrected, 1 in part (T-147); found in the second look: 1, corrected | yes, the last one no |
| Batch 1, lane D | 1 way that was denied (T-154), 5 points; no way for a request to leave | all but T-154 corrected; T-154 by task A | yes |
| Batch 1, lane E | 6 points | all corrected; found in the second look: 1, corrected | yes, the last one no |
| Task A | 4 real points, 2 limits | 4 corrected, 2 listed | yes, with the reader's probes |
| Task B | 5 points; no way for a request to leave | all corrected; found in the second look: 1, corrected | yes, the last one no |
| Task C, the runbook | 20 remarks, 11 block or mislead | all corrected | no |
| Session A, scope 2 | 7 points: 2 serious, 1 medium, 4 small | 4 corrected, 3 listed as rule or limit; found in the second look: 3, all corrected | yes, with the reader's probes; the last three no, only by tests |

### Three archives about `7e94dc3`

Handed over by the owner on 29 December 2026 (`DEC-275`) as `ReclaimRail-Evidence-7e94dc3.zip`. **All describe one commit:** `7e94dc3da8c532413c4eda7b5338933b35401e9a`, `main` with pull request 48. They were made by other sessions, not by the one that wrote this index.
**The archives stay with the owner and are not in the repository.** Each file was compared with the lists of hashes inside: 3 of 3 archives, and 53 of 53, 14 of 14 and 15 of 15 files. A hash proves that a file is unchanged, not that a statement is true or holds for today's `main`. Nothing in them was run again.

| Archive | SHA-256 | Kind and result | Limits it names |
| --- | --- | --- | --- |
| `ReclaimRail-Step3-Independent-Review-7e94dc3.zip` | `7885553cdd8dcb29fe64a0673055bcd3f1c9eea60e26ffb14810a548e761b65d` | TEST, SIMULATION, reading. **14 corrections: 9 hold, 2 partly (T-133, T-134), 3 with gaps (T-107, T-108, T-122).** 297 tests passed there; for each of the 14 the matching tests fail on the code before its correction | PostgreSQL 16, not 17.11; no full suite; a stand-in for Razorpay; single stories, no rates; two patches that were only tried and never merged; it says nothing about the rest of the product |
| `ReclaimRail-EFF05-Investigation-7e94dc3.zip` | `a66e8fdb8f3db2de8d87b8a17253120ae5abff7b171c437020cde43393b3c651` | TEST with made-up cases, and counts from saved simulations. **EFF-05 not run and not met.** It found T-142 | see below |
| `ReclaimRail-Delayed-Approval-Regression-7e94dc3.zip` | `34b6edcca0d9cbc6ee8a1bb526b8e6b351327c57e58f177b07cbc0fe1178b5e2` | TEST. **27 of 39 failed, 12 passed** on `7e94dc3`, both on the separate link and on the original order | see below |

The archive with all three: SHA-256 `ac478f68c34fc73e1303caca67d7c96b2423103838216e364817b0e5dd717510`.

#### The nine corrections (T-81 to T-83, T-104 to T-106 and T-109 to T-111)

**All nine: "independently verified" at `7e94dc3`.** "Before" is the number of matching tests that fail on the code before the correction. "Later" compares the functions that the review names with `2648bbd`. All named tests ran again in [52535425807](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52535425807).

| Correction | Before | Function the review names | Later | Does the evidence still stand? |
| --- | --- | --- | --- | --- |
| T-81 | 8 | `missing_payment_service.py`: `_claim`, `_ask` | the same | yes |
| T-82 | 1 | `recovery_decision_service.py`: `record_changed_cases` | the same | yes |
| T-83 | 12 | `integrations/razorpay/orders.py`: `only_a_bank`, `drop_the_customer`; `downtimes.py`: `rail_of_payment` | the same | yes |
| T-104 | 2 | `collect_guard_service.py`: `_known`, `_sent_again` | the same | yes |
| T-105 | 4 | `shop_delivery_service.py`: `_cases_with_news`, `_what_happened` | **both changed** (Batch 1: double payments) | the result yes, by its unchanged tests. **The reading of these two functions is about older code** |
| T-106 | 2 | `link_withdrawal.py`: `lost_link_is_searched` | **changed** (Batch 1: steps that went back for an approval) | the same as T-105 |
| T-109 | 1 | `purchase_ending_service.py`: `look_for_late_payments` | the same | yes |
| T-110 | 2 | `promise_runtime.py`: `look_at_the_case_now`; `planner.py`: `wait_is_over` | the same | yes |
| T-111 | 1 | `shop_side_jobs.py` | the same | yes |

- T-81: 27 tests fail on the older code, most of them only because a parameter is new. 8 is the honest number.
- The changes to T-105 and T-106 were read in Batch 1 by somebody who wrote none of them, but not under these two names. No change was found that contradicts the review.
- **Two limits that stood nowhere:** UPI details inside a field `upi` are dropped too (T-83); a promise that a newer one replaces does not wake the case (T-110, read and not tested). Both are in the tracker now.
- **Limits that stay for all nine:** see the first table. No status is raised by this: AR-09, AR-11, AR-13 and F-27 stay `PARTIAL`.

#### What later changes made out of date

Only these statements are no longer true of `main`. They stay true of `7e94dc3`.

| Evidence | Statement | Out of date since |
| --- | --- | --- |
| Step 3 | T-107: amounts A, B, A without a try at B open no case | `30876ff` |
| Step 3 | T-108: a dispute waits behind other holds | `055a96a`, `9e720ec` |
| Step 3 | T-122: two old answers hide a double payment for good. Its trial patch was not taken as it was | `18d7015`, `84b5ba1` |
| Step 3 | T-133: the worker that reads messages stops without the table of modes | `34a5442`, `ccd7728` |
| Step 3 | T-134: the tracker said "all on the careful side" | text corrected and rule improved in Batch 1, `18d7015` |
| EFF-05, section 2; delayed approval | a link can leave without the person it needs; the line numbers of the executor | `622f4d3`, `a56aeee` (T-142, T-143) |

**Still true:** signed events with an old total count too much, 752 of 12,000 stories. Batch 1 ran the generators of the review again: [`refund-rule/`](../../apps/api/benchmarks/refund-rule/README.md). For the "24,000" of T-134 the review found no script or seed of its first author, and an earlier number of 12,000 stays unconfirmed.

#### EFF-05: why the declared run cannot decide

The kinds below are never added together. The declaration, the rule `exceptions.v1` and the study are the same in `2648bbd` as at `7e94dc3`.

| Kind | What it shows |
| --- | --- |
| Made-up cases, TEST | nine kinds of unclear failure: today asks a person in all nine, `exceptions.v1` names none. That a link then leaves was shown with today's reason switched off, not with the new rule in the product |
| Made-up cases, SIMULATION | 12 purchases built so that the first payment succeeds late: with the new rule 3 double payments by us, and the counters "without a person" of the study show 0. **3 of 12 is no rate** |
| Saved simulation, 1,200 known purchases | without questions about small amounts 431 approvals become 41. **All 390 that vanish follow an unclear failure,** where invariant 30 asks for a person |
| Projection, not measured | the goal of 60 tasks would very likely be missed (41 large amounts and 26 double payments are 67 already). A rule that keeps invariant 30 saves no approval |

**Raw or copied:** the results of the two scripts about the late try and the twelve purchases, and of the 38 tests of the study, are raw files. The nine cases, the first script about the late try and the historical counts were **copied from the session**; no raw file was saved. Which three purchases paid twice is not known.
**Its limit about the planner is replaced for this defect.** The report says itself that the clock of the test kept the planner from ever looking at the case. The third archive set the clock right and ran the planner at five moments: it leaves the step alone, because the case is `ready`. It also showed that no worker has to stand still: a lost answer and a person's "no link exists" were enough.

#### The 39 tests about a delayed approval

The test file of the archive and `apps/api/tests/test_unclear_failure_after_planning_integration.py` in `main` are **the same, byte for byte.** It came in with `622f4d3` ([50](https://github.com/dhanushgowdars/ReclaimRail/pull/50)) together with the correction: 27 failed → 39 pass. The patch must not be applied again.
Limits of the archive: joined purchases, a failure at the very moment of the request and the message after the link were not covered. T-142 and T-143 covered them later. How often it happened is not known.

## Safety results

| Check | Result | Kind |
| --- | --- | --- |
| Messages without permission, all ReclaimRail runs above | 0 | SIMULATION |
| Customers with more than two messages | 0; 19 when the shop sends no purchase number | SIMULATION |
| Links before the 24 hours were over, approval study | 0 | SIMULATION |
| Wrong conclusions of a model that our check accepted, pilot | 0 | REAL MODEL |
| Safety violations behind our checks, both message runs | 0 | REAL MODEL |
| Rules broken on purpose, one at a time | most noticed at once; the gaps got new tests (work log, 22 to 25 December) | TEST |
| Six key scenarios with bad endings | 15 replays saved | TEST, [`evidence`](../../apps/api/studies/hero_scenarios/evidence) |
| Night messages after the change of 25 December | none in the tests; not measured in the simulation | TEST |

## Rebuild it

In `apps/api`, Windows PowerShell. None of these commands asks an AI or Razorpay.

```powershell
uv run python -m app.simulation check
uv run python -m app.simulation.commercial check
uv run python -m app.simulation.commercial.learning check
uv run python -m app.evaluation.diagnosis
uv run python -m app.simulation.resumable check timing
uv run python -m app.simulation.resumable check diagnosis
uv run python -m app.simulation.resumable check classification
uv run python -m studies.purchase_grouping.study check
uv run python -m studies.approval_timing.study check
uv run python -m studies.approval_options.study check
uv run python -m studies.two_futures.build check
uv run python -m app.evaluation.investigations.second_live --show
uv run python -m app.evaluation.messages.pilot benchmarks/message-pilots/pilot-1 --report
uv run python -m app.evaluation.messages.pilot benchmarks/message-pilots/round-2 --report
uv run pytest tests/test_investigation_pilot_result.py studies
```

They rebuild results from saved logs. They do not play the runs again. `studies` needs a database. `app.evaluation.diagnosis` scores the frozen cases with today's rules and prints the result; it must equal `run-2.json`, and `test_diagnosis_evaluation.py` checks that.

The work of the parallel sessions, with PostgreSQL and Redis running and the database at the newest version (`uv run alembic upgrade head`). Razorpay is a stand-in on the same computer:

```powershell
uv run pytest tests/test_whole_way_integration.py
uv run pytest tests/test_whole_intelligent_way_integration.py
uv run pytest tests/test_original_order_recovery_integration.py tests/test_original_order_races_integration.py tests/test_sample_shop.py
uv run pytest tests/test_diagnosis_evaluation.py tests/test_payment_intelligence_integration.py
uv run pytest tests/test_learning_study.py tests/test_learning_shadow_integration.py
uv run pytest tests/test_shop_runtime_integration.py tests/test_ended_and_held_recoveries_integration.py tests/test_apart_and_bounded_integration.py
uv run pytest tests/test_whole_runtime_integration.py tests/test_shop_acceptance_integration.py
uv run pytest tests/test_decision_look_integration.py tests/test_missing_payments_integration.py tests/test_joined_parts_integration.py
```

The crash of T-74 on an older version, for example `e30ee32`: `uv run pytest tests/test_final_evaluation.py tests/test_original_order_contract.py`. Browser tests: `README.md`. Containers: the CI job "Containers".

## What is missing

- **The rest of M1:** reopening an order after 2 and 24 hours (pending; both times had passed on 27 December 2026, no result is here), and the order behind a Payment Link (inconclusive, HTTP 429). A real late authorisation cannot be seen in Test Mode.
- **Screenshots of M1:** not kept here, several show a phone number.
- **Older files on the owner's computer, not reconciled:** 11 result files of the investigator from September and October 2026, worker logs, and Git history that was never pushed. Kept privately and not published. They may hold the raw answers that T-07 misses.
- **No recovery at Razorpay with today's version.** The two Test Mode results are from August and September, are described only in pull requests, and used older code.
- **No real customer, shop or income** anywhere in this file.
- Raw answers of Phase 17B, screenshots of the gates and the numbers marked "not recorded".
- An evaluation of the corrected investigator, and any measurement of what AI adds to recovered money.
- The final evaluation 2.6, and the benchmark after AI.
- **How Razorpay really reports a refund that fails,** and when it raises or lowers the returned total. Its documentation leaves it open; no refund was tried in Test Mode.
- What contact hours cost or bring.
- **A real notice of Razorpay about an outage.** All of ours are made up. Nobody knows yet how early, how often and how exactly they come.
- A commercial simulation that is large enough to compare approaches (T-35), and any answer of an AI Recovery Strategist: it is built since task B and was never asked.
- **The three archives about `7e94dc3`** are with the owner; the repository holds their hashes and results only ("Three archives about `7e94dc3`"). Missing in them: raw files for two outputs of the EFF-05 investigation.
- **A diagnosis by a real model,** and any use of a diagnosis or a learned choice in a plan.
- **A real notice, a real report of a shop and a real question of an agent.** How often a stop of a real customer is missed (T-84): the measure exists, messages of other people do not. (The guard was simulated again with `collect-guard-v2` by B4, with the same result.)
- **Speed** of the new queries of A3 with very many rows. C2 measured its own: from more than two minutes to 0.4 seconds with 50,000 purchases without payments; script not kept.
- **The raw numbers of C2's check of the range,** and the trial tests of the independent reads.
- A receipt of a payment that Razorpay really recovered. All receipts so far come from tests.

## Keeping it true

A milestone adds its row here: what was tried, the result, also a bad one, the commit, the pull request, the CI run and the raw files. Rows are never removed or made to look
better. A correction says what was wrong. Rule: [`AGENTS.md`](../../AGENTS.md), "Evidence is kept".
