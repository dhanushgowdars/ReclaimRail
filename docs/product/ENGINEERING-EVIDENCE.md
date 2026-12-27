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
| Does recovery ever create a second link after a crash or a lost answer? | not in any crash test or random story | TEST | `test_safe_core_integration.py`, `test_random_event_sequences_integration.py` |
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
| Can a failed purchase be finished on its original order? | **Yes, in few tries:** 2 of 2 orders, one with another method, never two captured payments. Delayed reopening pending, link order inconclusive. No path in the product | TEST MODE | [`SAME-ORDER-PROOF.md`](SAME-ORDER-PROOF.md) |
| Does Checkout's "Payment Successful" mean the order is paid? | **No.** Order c showed it while only authorised, with everything still due | TEST MODE | same |
| Can the simulation reward a better step now? | It reacts to cause, method, hour and action: yes. **Does anything beat fixed rules? Not shown:** differences of one to three sales on 120 checkouts, every range contains zero | TEST; SIMULATION, smoke run | `MEASUREMENT-PLAN.md`, "Commercial simulation" |
| Can the rules say why a purchase failed, without a message of the customer? | In 24 of 24 invented cases, without inventing a cause. The table missed its first goal for documented reasons (89.2%, then 91.4% after corrections). Not on real purchases | TEST | `apps/api/benchmarks/diagnosis/results/` |
| Does the way we estimate extra money find a known truth? | Yes: its range held it in 94.4 to 98.4% of the runs. It says nothing about a real shop | SIMULATION | `apps/api/app/simulation/commercial/learning/results/` |
| Does learning choose better steps? | In all of 40 runs better than the fixed rule in two invented worlds, **worse than a simple rule in one**, and little in small shops. Against today's product: **not shown** (EFF-03) | SIMULATION | same |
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
| Money and learning (C1: M9, M5 first part; AR-03, AR-04, AR-11) | control group, outcomes, estimate with range, options, value, learner, adjudicator. **SIMULATION, declared in `b7e9309`, run once:** 48 of 48 checks; range held the truth in 94.4 to 98.4%. **Against it:** a simple rule beat the learner in one of three worlds; small shops learn little; EFF-03 not met, EFF-04 "no". Seven faults found before the run (T-67). `apps/api/app/simulation/commercial/learning/results/` | [35](https://github.com/dhanushgowdars/ReclaimRail/pull/35), `a62642d` | [52091544270](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52091544270), [52091547668](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52091547668): all passed | whole backend run in CI |
| A2, B1 and C1 together (`main` at `52579cb`) | every changed file of the three branches is in `main` unchanged | merges of 36, 35, 37 | [52095229001](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52095229001): all passed | 3,114 backend tests (784, 733, 868, 729), 0 failed; 56 in `studies`; 26 browser tests |
| Joined check and hardening (A: AR-01, AR-02, AR-03, AR-09, AR-11, AR-21) | an independent review of the shadow tables showed with PostgreSQL how a part could hold up or lose a payment, and nine contradictions the tables accepted (T-65, T-66). Corrected while the tables were empty. The real rules of B1 and C1 go into the tables and come back equal. Secret of the customer page out of reach of scripts (T-63); shop finds a payment after a closed browser (T-64). Simulated Razorpay only. `test_joined_parts_integration.py`, `test_shadow_parts_integration.py` | [38](https://github.com/dhanushgowdars/ReclaimRail/pull/38), `cf82787` | push [52097334343](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52097334343), pull request [52097469209](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52097469209): all passed. The corrections after a second look: result in the pull request | 3,146 backend tests, 0 failed, on `cf82787`; 27 browser tests; migration up, down, up |
| Payment intelligence in the shadow (B2: AR-02, AR-09, EFF-01) | diagnoses and downtimes are stored for each change, off by default. EFF-01 by rules unchanged: 24 of 24. **Against it:** no model measured, no real downtime event ever, the 60 seconds of AR-09 not met by B2 alone. An independent read found six weak points, corrected (T-69, T-70) | [39](https://github.com/dhanushgowdars/ReclaimRail/pull/39), `57705c3` | [52100270223](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52100270223): all passed | 3,211 backend tests (703, 828, 988, 692) |
| Money and learning in the shadow (C2: AR-03, AR-04, AR-11) | one draw and one choice for each purchase, outcomes with later returns, report for a shop, off by default. **SIMULATION, 400 repetitions, prices the declared study did not have:** our range held the truth in 96.3, 96.8, 96.5 and 94.5%, the usual one in 71.3, 77.7, 67.2 and 79.2%. **Against it:** the first version of this check failed with 43% because of a mistake in the check itself; EFF-03 and EFF-04 not met; no real customer. An independent read named ten problems, corrected or bounded (T-71 to T-73) | [40](https://github.com/dhanushgowdars/ReclaimRail/pull/40), `2217756` | `main` after the merge, `e30ee32`: [52102823005](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52102823005): all passed | 3,306 backend tests; 56 in `studies`; 224 for B2 and C2 together |
| Joined decision path (A3: AR-02, AR-03, AR-09, AR-11, AR-15) | right before each plan: diagnosis, outages, allowed steps, draw. The fixed rule makes the plan. A notice of an outage pauses and lets go within 60 seconds, **behind a switch that is off, with a simulated Razorpay and made-up notices**. Payments that only a link names are found (T-73), crash by nested JSON corrected (T-74). `test_whole_intelligent_way_integration.py`, `test_decision_look_integration.py`, `test_missing_payments_integration.py`; `docs/contracts.md`, section 37 | [41](https://github.com/dhanushgowdars/ReclaimRail/pull/41), `31a4193` | results of GitHub Actions stand in the pull request | 3,371 backend tests (968, 713, 889, 801), 0 failed |

Every listed run ended with success. Test numbers were counted locally by the author of the change. They count test functions with all their cases, and say how much is
checked, not how good it is. Phases 18 to 23 were not built as phases: Stages 1 to 6 took over their requirements.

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

The most important ones. All are in the work log at the date given.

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

They rebuild results from saved logs. They do not play the runs again. `studies` needs a database.

## What is missing

- **The rest of M1:** reopening an order after 2 and 24 hours (pending; both times had passed on 27 December 2026, no result is here), and the order behind a Payment Link (inconclusive, HTTP 429). A real late authorisation cannot be seen in Test Mode.
- **Screenshots of M1:** not kept here, several show a phone number.
- **Older files on the owner's computer, not reconciled:** 11 result files of the investigator from September and October 2026, worker logs, and Git history that was never pushed. Kept privately and not published. They may hold the raw answers that T-07 misses.
- **No recovery at Razorpay with today's version.** The two Test Mode results are from August and September, are described only in pull requests, and used older code.
- **No real customer, shop or income** anywhere in this file.
- Raw answers of Phase 17B, screenshots of the gates and the numbers marked "not recorded".
- An evaluation of the corrected investigator, and any measurement of what AI adds to recovered money.
- The final evaluation 2.6, and the benchmark after AI.
- What contact hours cost or bring.
- **A real notice of Razorpay about an outage.** All of ours are made up. Nobody knows yet how early, how often and how exactly they come.
- A commercial simulation that is large enough to compare approaches (T-35), and any result of an AI Recovery Strategist: it does not exist.
- A receipt of a payment that Razorpay really recovered. All receipts so far come from tests.

## Keeping it true

A milestone adds its row here: what was tried, the result, also a bad one, the commit, the pull request, the CI run and the raw files. Rows are never removed or made to look
better. A correction says what was wrong. Rule: [`AGENTS.md`](../../AGENTS.md), "Evidence is kept".
