# ReclaimRail progress

Updated after every completed task. Plan: [`MASTER-ROADMAP.md`](MASTER-ROADMAP.md).

- Current stage: **2, Proof** and **3, AI**, in parallel on separate branches (`DEC-094`). Order of the work: "Remaining priorities" in the roadmap. The benchmark for 2.6 is
  **locked** and waits. 2.6 itself is not approved
- Last updated: 2 January 2027

## Current session handoff

| Item | State |
| --- | --- |
| Branch | `main` at `8a3038a` holds 71 to 87; 71 and 72 as one squashed commit each, whose single commits stay on their branches. Session A: `claude/awesome-brown-yuuv8k`, documents only, joined into [88](https://github.com/dhanushgowdars/ReclaimRail/pull/88): the proposal of `DEC-316` and the lines of P5. Session B: [83](https://github.com/dhanushgowdars/ReclaimRail/pull/83) and its report [87](https://github.com/dhanushgowdars/ReclaimRail/pull/87) are merged. Session C: [82](https://github.com/dhanushgowdars/ReclaimRail/pull/82), a document, is merged. Locked for 2.6: `stage2/recovery-benchmark` at `8dc10c3` |
| Latest verified commit | `0bd0dc3`, the branch of [87](https://github.com/dhanushgowdars/ReclaimRail/pull/87): GitHub Actions passed, 28 checks. `main` at `8a3038a` has the same content; its own run: see the work log of 2 January 2027 |
| Completed task | **What only an outage holds back is counted, and nothing else changes** (`DEC-308`; AR-09; T-194), [85](https://github.com/dhanushgowdars/ReclaimRail/pull/85). One migration, `c5b8f20d61ae`. One setting, off. The outage rule is unchanged. TEST; no real customer was counted. Before it: **After another failure the page gives the sentence of the newest failure, or none** (`DEC-307`; AR-02, AR-03; T-193), [84](https://github.com/dhanushgowdars/ReclaimRail/pull/84). One migration, `a7d3e95b14c6`. One setting, off. No rule about money, waiting, approvals or messages changed. TEST. **The 24 hours stay** (`DEC-309`; AR-07, EFF-06): a no-go, recorded only. Before it: **A customer who paid and got money back is sent to a person** (`DEC-305`; F-13, AR-14; T-190), [81](https://github.com/dhanushgowdars/ReclaimRail/pull/81). Before, "money was debited" about a refunded payment was called confirmed and nobody was asked. No migration, no setting, no rule about money, approvals or permission changed. TEST. Before it: **A known cause brings one fixed sentence to the pay page** (`DEC-302`; AR-03, AR-02, AR-17; T-159, T-185, T-186), [76](https://github.com/dhanushgowdars/ReclaimRail/pull/76). The list of options shows the step with its hint and without it, a strategist may see two closed words about what the customer named, and the tables keep its mode. One migration, `e4a91c7d52b8`. One setting, off. No rule about money, waiting, approvals or messages changed. TEST. Before it: **An answer of Razorpay that cannot be stored hides nothing and is counted** (`DEC-299`; F-05; T-184). Before, one payment of an order that did not fit kept a capture of the payment itself from being seen. One migration, `b6e1d84f27a9`. No rule about money, approvals or contact changed. TEST. Before it: **News about a payment no longer meets a join, a plan or a link in a deadlock** (`DEC-298`; F-27, F-34; T-180, b and d). The recovery is locked before its payment everywhere, Razorpay is asked without a lock, and an old answer is not used. No migration, no rule about money changed. TEST. Before it: **The tool for the small comparison of models is ready** (`DEC-297`; AR-14, AR-17; T-182): strict limits of requests, tokens and money, safe stop and resume, and a report with doubt, certainty and measured cost. TEST with invented providers; no model was asked, no gate changed. Before it: **The answers that the later pages were missing** (`DEC-296`; F-39, F-43, F-44; T-183): receipts of a shop, pages and totals for messages, order numbers in the list of cases, a period, and where the evidence comes from. Backend only, no page. TEST. Before it: **Two more places no longer end each other** (`DEC-295`; F-27, F-34; T-180): the round over waiting cases and the reminder. The third, a payment event beside a join or a plan, is reproduced and stays open. TEST. Before it: **The Test Mode run can now show what T-135, T-137, T-173 and T-174 need** (`DEC-294`; EFF-09, AR-15; T-181). Two refunds side by side and a second look are prepared, **not executed**. TEST and SIMULATED; Razorpay was not asked. Before it: **No message that a model should read is lost** (`DEC-293`; F-13, F-15, AR-14, AR-17; T-178): a dead worker, a silent provider or switching the AI off ends with a person, never with a letter. TEST; no model was asked, no gate passed. Before it: **The order of locks in the ledger worker** (`DEC-292`; F-27, F-34; T-177): a join and a returned payment no longer end each other. TEST. Before it: **The evaluation of models made ready** (`DEC-290`, `DEC-291`; AR-17): protected messages can be checked, sealed and read; the Test Mode instruction is corrected. TEST; no model or provider was asked. Before it: **A refusal holds contact, and so does a message that a model still reads** (`DEC-289`; F-13, F-15, AR-14, AR-17; T-175). "No thanks" now waits for a person; "No problem, I will pay tomorrow" does not. In `assist` nothing leaves before the model has answered, and without an answer a person gets the message. `assist` stays impossible: no gate has passed. **TEST, no model was asked.** Before it: **The wider random stories, T-116** (`DEC-288`; F-34, F-27, EFF-10): built, run and passed. 60 stories in CI and a search over 800 more, none breaks a rule. TEST with a simulated Razorpay; no code of the product changed. Found: a deadlock without a wrong amount (T-177, open). Before it: **From simulation to the real provider, prepared** (`DEC-286`, `DEC-287`; T-170, T-174 to T-176). A correction of T-173 was tried and taken back, because it called 22 wrong answers certain. The privacy step keeps "fraud". The Payment Lab no longer asks every second while Razorpay refuses. The Test Mode run is written for the product of today, with a check of ledger, receipt and hash and an instruction for the owner's computer. **TEST and SIMULATED: no provider and no model was asked.** Before it: **E5 to E7 shown:** paid another way, late success, one paid link with refunds in the simulated demo, and the saved commercial results on one sheet (T-173 found, open). No code of the product changed. And **Package 2 and the tools for the evaluation of models** (`DEC-283`, `DEC-284`; AR-14, AR-17; T-170 to T-172). The mode `assist`: a model may ask for more care about a message, never for less. Off, closed by all five gates, Test Mode only. Each message explains itself to the person who works on it. Model candidates can be compared side by side; the run is locked. One migration, `a4d7e1c95b38`. **TEST with invented answers: no model was asked.** Before it: **Package 1: one joined journey, simulated, with safe delivery** (`DEC-279` to `DEC-282`; AR-01, AR-12, AR-14, T-162). A customer is written to only with 15 minutes left, the shop asks for a signed permission right before each letter, and says what became of it. E1 to E4 run through the real processes with a simulated Razorpay, and letters are counted in the test inbox. One migration, `f7c2b9e4a815`. **SIMULATED: nothing was sent to anybody.** Before it: **Session A, scope 2: from a failure to its end** (`DEC-276` to `DEC-278`). An order without a receipt is read (T-163), the first word about an address goes on once after a harmless message (T-154), and only Razorpay's own answer proves the end of a payment link (T-167). Every time limit in one table: `docs/contracts.md`, section 20. Simulated Razorpay only. Before it: documents brought in line with `main`, and the way to one working journey written down (`DEC-274`). The three archives about `7e94dc3` are checked and compared (`DEC-275`): all nine corrections confirmed. Before it, on the same day: **Task A** (`DEC-267`, `DEC-268`): two shops with one number stay apart (T-152), a possible stop holds the person (T-154), a paid link that is read again stays recovered (T-150). Read once by somebody who wrote none of it. **Task B:** AI beside the payments, built and closed; no model was asked. **Task C, tools for the Test Mode run** ([51](https://github.com/dhanushgowdars/ReclaimRail/pull/51)): check, door with redacted copies, runbook, simulated rehearsal. **The run itself was not made.** **Batch 1, all five lanes** (`DEC-259` to `DEC-266`), merged as `0695d26` ([50](https://github.com/dhanushgowdars/ReclaimRail/pull/50)). **A:** no money request, message, reminder or address leaves without the person it needs (T-142 to T-146). **C:** a dispute reaches a person at the next round, and more (T-107, T-108, T-140, T-141, T-151). **B:** refunds and more than two payments (T-122, T-134, T-136, T-147 to T-149). **D:** the reader of messages is ready for a shadow and can ask nobody (T-123, T-133, T-155). **E:** a simulated demo with one command, only Test Mode keys (T-157). No table and no migration. New settings: three for the shadow reader, all off. Nothing was switched on, no gate or acceptance changed. M1 stays **not fully accepted** |
| Merged last | **The report of the shadow, P5** (`DEC-315`, `DEC-318`; AR-14, AR-17), [87](https://github.com/dhanushgowdars/ReclaimRail/pull/87), on `main` at `c81ea4a`. It only reads; no migration, no setting, nothing in the product calls it. TEST, no real reading. Before it: **P3 and P4 of the message reader in the shadow** (`DEC-314`; AR-14, AR-17), [86](https://github.com/dhanushgowdars/ReclaimRail/pull/86), on `main` at `873c38a`. One migration, `d9e2a47b60c3`. Two settings, off. Possible stops stay on top of the questions (`DEC-315`). P5 followed |
| **Proposed plan, in review** | Session C, documents only (`DEC-317`), [88](https://github.com/dhanushgowdars/ReclaimRail/pull/88), in final review, direction approved (`DEC-319`): phases 0 to 8 in [`MASTER-ROADMAP.md`](MASTER-ROADMAP.md) and [`execution/`](execution/README.md). **In force only after the owner has merged it.** From then on the state of each package stands in [`execution/TRACKER.md`](execution/TRACKER.md); this handoff keeps what session A did last. Reported by the owner and not checked here: one recovery of Rs 499 on the original order in the frozen campaign; it counts after the handoff of the local files (T-17) |
| Designated round | drand quicknet 35,161,012: 26 December 2026, 12:00 UTC, 17:30 IST. **Not drawn.** The time of the lock is on record: GitHub Actions run [51501060635](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/51501060635) of `8dc10c3` started on 24 December 2026, 03:31:05 UTC, before the limit of 25 December, 12:00 UTC. `draw` needs exactly this time and address, and the owner's approval |
| Frozen until 2.6 is finished | the branch `stage2/recovery-benchmark`: product, policies, assumptions, scoring, statistics, libraries. This branch has other product code, so the lock refuses to play here. That is intended |
| Next exact task | **First:** the owner reads [88](https://github.com/dhanushgowdars/ReclaimRail/pull/88), the plan, and merges it or changes it (point 71; the pause is point 70). Only after the merge the sessions start with their prompts in [`execution/KICKOFF-PROMPTS.md`](execution/KICKOFF-PROMPTS.md). Until then no product work begins. Packages 1 and 3 of `DEC-304` are merged. Package 4 is not approved. Session B makes one identity for the reader of messages (`DEC-306`). After it: session C measures hints in the simulation, with customers who write, only if the owner declares it. **The clone of the Test Mode run on the owner's computer stays at `7d96f44` until the run is finished:** nobody pulls, switches or updates it, also not after this merge. It continues on 2 January 2027. As written before, where [69](https://github.com/dhanushgowdars/ReclaimRail/pull/69) and [70](https://github.com/dhanushgowdars/ReclaimRail/pull/70) were still open: **Owner:** read and merge the open pull requests in the order of the first row. Then give section 12 of [`TEST-MODE-RUN.md`](TEST-MODE-RUN.md) to Claude Code on the laptop: its phase 0 contacts no provider and needs no further yes. **Phase 1 must not begin before** the short list at the end of section 12 is repeated with a `main` that holds [66](https://github.com/dhanushgowdars/ReclaimRail/pull/66) and [70](https://github.com/dhanushgowdars/ReclaimRail/pull/70), which changes how payments are checked. It needs the exact sentence of section 11. **Session:** nothing new is started. Waiting for a yes: T-174 (a small correction) and the exact plan for the small comparison of models (`MESSAGE-EVALUATION.md`). Before `assist` is ever switched on: its five gates. Before the new version runs with stored cases: a case of T-142 or T-143 of the last 8 days pauses its shop, and the stop comes back after each release until 8 days have passed (point 49). Beside it, as before: people for messages (step 4), a stranger for the set-up (step 11). Owner only: M0, and look 2 of M1 (`SAME-ORDER-PROOF.md`, "Delayed reopening") |
| Not approved | switching on `assist`, the comparison of models, steps 4 to 11 of the final backend acceptance, scopes 1 to 6 of the end-to-end delivery and every part of Task D, a correction of T-135 and T-137, the Test Mode run of `TEST-MODE-RUN.md`, a call of a model by any AI part, a real e-mail, a refund in Test Mode, switching on promises, the guard, its MCP address or notices for real customers, a real transport for notices, the run of EFF-05, switching on the pause by notices of Razorpay or the lookup of missing payments, the 20-purchase run of same-order recovery, any change of the 24-hour wait or account capture settings, the numbers of `AR-01` to `AR-14` and EFF-01 to EFF-10, a simulation run larger than the smoke run of M2, the waiting rule `proposed` that exists only in the simulation, a Test Mode run of M3, opening the original order early or without a person (conditional, Test Mode only, exact rules open), a control group in a shop, any AI switched to live, the new scope of RR-13 beyond `AR-10` and `AR-12`, switching on an outside AI, running the second pilot, the full run of 24 cases, a higher token limit, no question for small amounts, approving several cases together, any change of the expiry of approvals, releasing a language-only pause, drawing the random number, new seeds, opening final or after-AI purchases, 2.6, paid use, messages to real customers, a page redesign, another 2.5 round |
| Retained baseline | 24-hour wait and one reminder. The wait also covers vague, unknown and missing reasons (option B, **provisional**, `DEC-087`) |
| Open safety finding | 2 messages were sent after a payment on an order we did not know (3 before). Registration closes this **only for orders the shop reports**. Not measured again in the simulation. See "Open points" |
| Open money finding | **T-135:** if events of a refund are lost, a return can be overlooked and too much counts as recovered. The exact new rule waits for the owner (point 48). **Too little counts as recovered:** a link that is read for the first time while a double payment is marked (T-150), and two joined orders with a link each (T-148). A paid link whose payment has no name can be counted wrongly (T-147). A signed event with an old total counts too much. How Razorpay really changes the returned total after a failure is not known (`docs/contracts.md`, section 45) |
| Blockers | **Any switching on for real money:** T-135; the refund events switched on in the Dashboard; answers of Razorpay. **Promises, AR-14:** 40 of 60 invented stops are not understood and wait for a person (T-123), all harmless twins wait (T-124), wrong days (T-87), no messages or labels of other people (T-84). **Guard, AR-13:** three missed criteria (T-86), unknown orders (T-85), lost notices (T-126), nothing allowed beside our own recovery (T-125). **The whole journey, AR-01, AR-12:** shown with a simulated Razorpay and a test inbox only; no real delivery and no Test Mode run of this version. **AI parts, AR-17:** no gate for shadow or live has passed, no budget; no setting can open one. **Strategist, AR-03:** two options only (T-159) and no table for its mode. **Fewer approvals, AR-06:** EFF-05 is not run and not met, by decision (`DEC-275`). **Notices, AR-16:** no service, sender or address. **Any group or choice in force:** the rule for joined purchases (point 31), EFF-03 and EFF-04, a new migration, the owner's yes. **AR-09:** one real notice of Razorpay. **EFF-09:** Test Mode, and a set-up by a stranger. Test Mode run of M3: rules 1 and 2, keys, public HTTPS address, two webhooks, budget, delayed look. Production: answers of Razorpay and more, see the table in the checklist. The delayed look needs the folder `ReclaimRail-M1` on the owner's computer; its times have passed and no result is in the repository |
| Test results | see "Latest checks" |
| Uncommitted work | none at this commit |
| Other branches | the older `stage2/` and `stage3/` branches except the locked one are in `main`; all branches on GitHub are kept |

Pending decisions for the owner:

1. **Draw the random number** after its round is published, and derive the 20 seeds.
2. **Open the final purchases and run 2.6.**
3. **The "too many requests" defect** is fixed on `stage3/ai-intelligence` (`DEC-095`). The locked benchmark still has
   it, and its simulated Razorpay never answers 429, so 2.6 cannot measure it. Reported as a limitation.
4. **Approvals after the hold.** Nothing changes (`DEC-172`). "No question for small amounts" is promising and unapproved. When may it be compared again, with hours for messages and a person who refuses some?
5. **Trying again after a link request that never arrived.** Needs Test Mode proof.
6. **Permission for real shops**: `docs/contracts.md`, section 26.
7. **Stage 3**: the way in for customer messages is built, and AI may only add caution (`DEC-097`). Open: a paid plan with a
   limit, and a separate simulator version with messages. Research priorities: `MASTER-ROADMAP.md`, Stage 3.
8. **30 days** for keeping the text of a customer message is a starting value (`DEC-099`).
9. **Start values** of `DEC-118` and `DEC-119`: 24 hours for a pause; 20 messages a day per purchase, 5,000 per shop; the AI limits. And of `DEC-129`: 30 minutes of waiting after a new order, now a setting and approved as provisional (`DEC-132`). Its effect must be measured before anyone calls it right.
10. **May a good AI ever lift the pause "not understood"?** 142 of the 212 known messages are paused only for that. Measured in evaluation or
   shadow mode only (`DEC-109`); the product is unchanged.
11. **Rule for "good enough"**: the tool that reads the protected messages is ready (`DEC-291`), the messages are not there. Accepted in principle (`DEC-107`); approve the final text before protected messages are opened.
12. **People for the protected messages**: writers, two who label, one who settles, fluent in Hindi and Hinglish.
13. **Account of the API key**: `RECLAIMRAIL_RAZORPAY_ACCOUNT_ID` must be set by the owner before a shop registers orders. Without it an order
    waits, and pauses recovery, until Razorpay sends a first signed event for it.
14. **Decided: the second pilot ran on 1 January 2027 and was not passed** (`DEC-310`, `DEC-311`). The investigator stays off. **New question:** may session B prepare what its diagnosis proposes, without a model:
    the four connections as rules, and the plan of an experiment about customers' words (I-1, I-2, I-6)? [`PILOT-2-DIAGNOSIS.md`](../../apps/api/studies/ai_headroom/PILOT-2-DIAGNOSIS.md), sections 7 to 9.
    The full run of 24 cases stays not authorised (`DEC-142`).
15. **Token limit of one investigation**: stays 12,000, decided. The short form is used when an operator asks. Start value to confirm: 20 requested investigations in 24 hours.
16. **Hours for messages**: 9 to 21 h are provisional (`DEC-171`). What they cost in sales is not measured. Is 2 hours of remaining link time after the opening the right limit?
    (Asking again after an unanswered approval was measured: no gain.)
17. **Start values** of `DEC-145`, `DEC-146` and `DEC-152`: two good windows and 3 purchases are accepted as provisional. Two window lengths, the steps after an outage and
    the 60 seconds before a window is judged are ours. None is measured with real traffic.
18. **Check your own `apps/api/.env`:** if it was copied from the old example, `RECLAIMRAIL_RECOVERY_APPROVAL_TTL_SECONDS` is 900 and approvals end after 15 minutes. The rule is 86400.
19. **Receipts:** decided, the hash goes to the shop with each result (M3-11). Today it can ask for it. Cases older than 7 days get no receipt.
20. **Gates EFF-01 to EFF-10** (`DEC-183`): approve, or change the numbers, before the first run that uses them.
21. **Order of work**: decided by `DEC-199`, "Final order: four passes". M3 has begun with the thin slice (`DEC-212`). M3, M4, M5, M9 and M11 are started (`DEC-217`); every other milestone still needs a start approval.
22. **Sample shop** (RR-13): result back to the shop, purchase no longer valid and setup are now approved scope (`AR-10`, `AR-12`). Setup by somebody outside the project is still open.
23. **Questions for Razorpay**, `SAME-ORDER-PROOF.md`, now twelve: may they be sent, and by whom? They include whether submissions are still open (M0).
24. **README and evaluation page** claim too much or show old totals (T-29). README is corrected. The page is code: correct it in M0?
25. **Older evidence on the owner's computer** (`ENGINEERING-EVIDENCE.md`, "What is missing"): what of it may be cleaned and brought in? It may answer T-07.
26. **Larger commercial simulation** (T-35): roughly 20 to 60 new sets of 40 checkouts, no AI and no Razorpay. May it be declared? First needed: a rule for "better", and your view of the assumptions in `MEASUREMENT-PLAN.md`, above all how long customers wait and how many respond. The specification advises against it; deferred.
27. **Start values of `DEC-218`** stay as settings for Test Mode and are not validated: 30 reads for an address, 3 seconds between two, 60 minutes until an unconfirmed payment goes to a person, the pauses between repeats. 60 minutes for an address are approved as first value for Test Mode (`DEC-215`). **Pace of the link check:** one in 120 seconds is a fixed lower limit again (`DEC-227`); may it be faster?
28. **Rules 1 and 2 of the checklist**, Test Mode only: when the original order may open, and when a person is asked. Needed before the Test Mode run, not before the start.
29. **Still open from the specification** (`DECISIONS.md`, "The 19 decisions"): submissions, AI budget, pages before Stage 4, Stage 2.6.
30. **Start values before M5 and M9:** control group 10%, seven days, floor 5%, 30 and 100 outcomes (`MEASUREMENT-PLAN.md`).
31. **Two purchases in different groups that turn out to be one:** which draw counts? C1 proposes the older one (`docs/contracts.md`, section 37). Needed before a control group is in force. The API names it as a reason why learning may not decide (T-77).
32. **Regular reads of Razorpay's list of downtimes** (`DEC-225`): may they start, and how often? Not needed for B2; signed events need none.
33. **Three start values of C1**, not measured: the order of the short list, options are "close" at 20% of the draws, an answer of the strategist gives the largest probability and not certainty. And: may "no contact" stay on the list when exploring? It leaves 5% of the contacted purchases without a message (`MEASUREMENT-PLAN.md`).
34. **Reads for payments that only our link names** (`DEC-234`, `DEC-236`): at most nine for each such payment, in about four days. They now have a switch, off. When may it be switched on in Test Mode? Until then their outcomes stay unknown.
35. **The pause by a notice of Razorpay** (`DEC-233`): when may it be switched on in Test Mode? First needed: a notice from the simulator in your Dashboard.

36. **B4 and C4:** decided, both are merged (`DEC-249`).
37. **Notices about approvals** (AR-16): which e-mail service, which sender, and to which one address? The transport is ready and off (`DEC-252`). Until then nobody hears that an approval waits (T-39).
38. **Decided: no** (`DEC-275`). **Run EFF-05** (AR-06)? Declared and frozen. 150 runs on the ten known development sets, no AI and no Razorpay. The person who refuses and the hours for messages exist now (C4). Answer point 45 first.
39. **Messages for AR-14 and T-84:** who writes and labels them, outside the project? At least 60 clear stops (20 in each language) and 60 others, two who label, a third who settles. How to hand them over: `apps/api/benchmarks/missed-stops/README.md`. Without them no reading may ever act.
40. **Start values of A4,** not measured: 24 hours until a person looks at a charge of another agent without an answer; 3 days until a purchase with a new amount and no new order is closed; 20,000 questions per shop and day; 60 minutes for a left checkout.
41. **A4.1:** decided and merged, `DEC-246`.
42. (Now part of point 54.) **One refund in Test Mode** at the run of M3, reading the payment before, during and after? It would show when Razorpay changes the returned total. It cannot show a failure for certain.
43. **Which steps of the final backend acceptance may start?** `MASTER-ROADMAP.md`, "What is left until the backend is accepted". Steps 1 and 3 need no money and no provider.
44. **A stranger for the set-up** (EFF-09, AR-12): who takes part, and what counts as passed? `apps/sample-shop/ONBOARDING-CHECK.md`.
45. **Decided: yes, always a person** (`DEC-275`, invariant 30). **Unclear payment failures:** today a person is asked after the 24 hours. The rule `exceptions.v1` does not name them. Must a person always be asked? Needed before EFF-05 is run, and before that rule may ever replace today's. Invariant 30 stays either way.
46. **The guard beside our own recovery** allows another agent nothing (T-125). Is a stop sign enough for shops that use both?
47. **May one difference of the money pause a whole shop?** Decided: no, `DEC-257`. Built the other way at first (`DEC-255`).
48. **Correct the refund rule for lost events** (T-135)? It changes a rule about money (contracts, section 45). The exact text, its effect and its risks stand in the tracker, T-135. Tried, not built.
49. **May the release of a stop count for what happened before it?** The monitor now finds requests that left without the person they needed (T-144). Such a request of the past cannot be undone, so its shop is paused again after each release, for up to 8 days. Nothing was changed about this rule; it holds for all five impossible states.
50. **Does a message that waits for a person hold back the person's other purchases?** **Decided:** yes, if it may be a stop (`DEC-267`). How much waiting it costs is not measured.
51. **Choices of the sessions, to confirm or change:** the three of `DEC-268` (24 hours until a person, a signed event wins over the setting, a contradicted setting names nothing) and `DEC-270` to `DEC-273` (AI beside the payments).
52. **Decided and built:** the sample shop writes to one test inbox on the same computer (T-162). No real e-mail. A real one needs a sender, one receiver and a separate yes.
53. **Decided: yes, both** (`DEC-276`, `DEC-277`), and built. **To confirm or change,** choices of the session: "once" counts for the purchase and not for each message, and a link without a confirmed end is taken back and not only left unused (`DEC-278`). **Decided:** an address needs 15 minutes when its word leaves (`DEC-279`). **And:** the locked player of the older simulation must name the end of its links before the benchmark is played again with the current product (T-167). That is an amendment of locked code, so it is yours.
54. **Approve the Test Mode run** of [`TEST-MODE-RUN.md`](TEST-MODE-RUN.md) with the exact sentence of its section 11. It names the limits: 10 orders, 3 links, 3 refunds, 16 test payments, 9,000 requests, 3 days. Test Mode only. T-116 has passed; once it is merged, the sentence says "T-116 is done."
55. **How long may raw events with contact data be kept** (T-166)?
56. **The split of Task D and the order of the scopes** (`MASTER-ROADMAP.md`, "End-to-end delivery"): a recommendation. Is it right?
57. **Archives about `7e94dc3`:** **done,** handed over, checked against their hashes and compared (`DEC-275`; `ENGINEERING-EVIDENCE.md`, "Three archives about `7e94dc3`").
58. **Decided: all three are right** (`DEC-283`). Choices of the session in Package 1: no permission while the switch is off; a contradiction counts the contact again and asks a person; 15 minutes until the rules look again after a returned contact.
59. **Which gates does `assist` need beside a Test Mode key** (`DEC-284`)? Built with all five of `live`, so it stays closed until at least 120 independent messages were measured. Fewer, for example budget and your yes alone, would let a model add care to Test Mode messages earlier. It can add care only, but a wrong answer costs a person time and holds a purchase. Nothing was assumed.
60. **The comparison of models** (`MESSAGE-EVALUATION.md`, last section). T-170 is corrected. Open: which Gemini model (recommended: `gemini-3.6-flash`, with billing), its price and limits read on Google's own page, the words "good enough" made final; then one exact plan.
61. **Decided:** the second calculation keeps its doubt after a failed refund (T-173, `DEC-287`). A correction was tried and taken back.
62. **The same doubt in the other direction** (T-174)? An answer that still names the higher total after a failed refund makes a false `difference`. The correction makes the check more careful only. It is a rule about money.
63. **Decided and built:** a bare "no" holds contact until a person has read it (T-175, part A, `DEC-289`). "No problem, I will pay tomorrow" does not wait.
64. **Decided and built:** in `assist` contact waits while a model reads (T-175, part B, `DEC-289`). **Decided too** (`DEC-293`): a person who switches `assist` off does not end this wait; a person reads the message.
65. **A growing pause, a budget and an end for the questions of the Payment Lab** (T-176)? Needs a migration.
66. **Decided and built:** the order of locks in the ledger worker (T-177, `DEC-292`), in the round over waiting cases and in the reminder (T-180, `DEC-295`), and in all news about a payment (T-180, b and d, `DEC-298`). Closed.
67. **Decided and built:** the tool of the Test Mode run keeps which link a payment names, and the run gets a third refund beside another one (T-181, `DEC-294`). The sentence of section 11 allows three refunds, so it did not change.
68. **Decided and built:** an answer of Razorpay that cannot be stored is counted, shown and hides no other payment (T-184, `DEC-299`). **For you to know:** when the quick tries are used up, the payment is asked about slowly (1, 2, 4, 8, 12 hours), as after a long silence of Razorpay, also while a recovery is open. Its own state is stored at each of these questions.
69. **Decided and built:** the package for T-159 with all four conditions (`DEC-302`), off by default. **Open:** may the hints be switched on in Test Mode, and may their effect be measured in a declared simulation? Nothing shows yet that they sell anything.
70. **A pause for a stop that only a model saw** (T-200, `DEC-316`): a proposal, not built. Four questions stand at the end of [`STOP-PROTECTION-PROPOSAL.md`](STOP-PROTECTION-PROPOSAL.md). To be decided in the reconciliation of the roadmap.
71. **The plan to the finished product** (`DEC-317`): approve its order and sessions (OD-1) and who edits which document (OD-2)? The other 25 questions, with a recommendation for each and when it is needed: [`execution/OWNER-DECISIONS.md`](execution/OWNER-DECISIONS.md). They refer to the points above and replace none.

## Stages

| Stage | Status |
| --- | --- |
| 0 Reconciliation | done, except a check of files that exist only on the owner's PC |
| 1 Safe core | done with a simulated Razorpay; provider-backed verification pending |
| 2 Proof | in progress, see below |
| 3 AI | in progress, steps in `MASTER-ROADMAP.md`. Order registration, the payment investigator, recovery decisions and outages are built in the backend. AI readers built, tried twice with a real model (10 and 40 messages); the single call is the selected candidate, connected in shadow only. The payment investigator did not pass its pilot; corrected since, a second pilot is frozen and not run. Receipts and the two-futures comparison are built in the backend |
| 4 Experience | not started |
| 5 Real run | not started |
| 6 Submission | not started |

## Stage 2 tasks

"Done" means measured in simulation. No Razorpay or AI provider was called.

| Task | Status | Notes |
| --- | --- | --- |
| 2.0 Measurement plan | done | [`MEASUREMENT-PLAN.md`](MEASUREMENT-PLAN.md), written before the first run; later changes are listed in it |
| 2.1 Purchase generator | done | hidden facts cannot be read by an approach; final purchases locked in code |
| 2.2 Simulated Razorpay and clock | done | network blocked, throwaway databases |
| 2.3 Four approaches | done | ReclaimRail runs the real services, AI off |
| 2.4 Scoring | done | every case saved, totals rebuilt from logs |
| 2.5 Tuning, then freeze | done, `93d5136` | 28 setups on 40 purchases, run twice with identical results |
| 2.5b Improvements before the final test | done, `e1d95f9` | DEC-064 to DEC-072 |
| 2.5c Recovery investigation | done, one finding open | DEC-073 to DEC-079; messages after a payment are not solved |
| 2.5d Safety corrections after the review | done, one finding open | DEC-080 to DEC-087; costs sales, see below; messages after a payment are not solved |
| 2.6 Final test and stress test | locked, not started | DEC-088 to DEC-092; the final test needs approval. The stress test "without purchase grouping" is run (development purchases), see `MEASUREMENT-PLAN.md` |
| 2.7 Six key scenarios | prepared, **not finished** | 15 replays with bad endings, matrix in `ACCEPTANCE-MATRIX.md` (P23-06). Open: demo and page, the receipt in the replays, one defect in scenario 5, Test Mode payment (1), AI half (5) |
| 2.8 One command and results page | not started | the page still shows the old scripted totals |
| 2.9 Exit gate | not started | |

Newest development results (simulation, 1,200 known purchases, not the final result). Details: `MEASUREMENT-PLAN.md`,
Amendment 2.

| Approach | Paid | Better than doing nothing | Messages | Messages after payment | Person tasks | Double payments caused |
| --- | --- | --- | --- | --- | --- | --- |
| Simple rules | 517 | Rs 364,559 | 1,285 | 136 | 31 | 5 |
| Basic agent | 599 | Rs 612,032 | 2,427 | 501 | 56 | 31 |
| ReclaimRail before 2.5d | 534 | Rs 401,848 | 1,208 | 3 | 302 | 1 |
| **ReclaimRail now** | 477 | Rs 240,199 | 1,171 | 2 | 499 | 1 |

Earlier development results (simulation, 640 purchases, not the final result). Details, losses first:
`MEASUREMENT-PLAN.md`, Amendment 1.

| Approach | Paid | Better than doing nothing | Messages | Messages after payment | Person tasks | Double payments caused |
| --- | --- | --- | --- | --- | --- | --- |
| Simple rules | 280 | Rs 206,790 | 627 | 50 | 12 | 5 |
| Basic agent | 314 | Rs 280,287 | 1,186 | 225 | 25 | 18 |
| Original ReclaimRail | 278 | Rs 154,124 | 378 | 0 | 183 | 2 |
| New ReclaimRail, with reminder | 286 | Rs 181,432 | 606 | 0 | 132 | 2 |

Original build results of 2.5 (simulation, 40 purchases, used for choosing settings and **not proof of anything**):

| Approach | Paid | Better than doing nothing | Messages | Messages after payment | Person tasks | Double payments |
| --- | --- | --- | --- | --- | --- | --- |
| Do nothing | 10 | Rs 0 | 0 | 0 | 0 | 0 |
| Simple rules, 180 minutes | 16 | Rs 15,851 | 43 | 4 | 0 | 0 |
| Basic agent | 17 | Rs 15,795 | 83 | 13 | 0 | 0 |
| ReclaimRail, chosen and today's settings alike | 16 | Rs 15,706 | 26 | 0 | 12 | 0 |

By the written definition **ReclaimRail loses here**, by Rs 145 to simple rules and Rs 89 to the
basic agent: the cost of person time. No double payment happened in this set, so it cannot show
the safety difference either way.

## Stage 1 tasks

First milestone (1.0 to 1.5): commit `9e5c2d0`. Second milestone (everything else in this table):
approved by the owner on 22 December 2026 and committed together with this file. "Done" means
proved with a simulated Razorpay. Provider-backed verification is still pending.

| Task | Status | Notes |
| --- | --- | --- |
| 1.0 Documents and branch | done, `9e5c2d0` | |
| 1.1 Record every payment on an order | done, `9e5c2d0` | |
| 1.2 Purchase record | done | several Razorpay orders for one shop purchase now share one recovery (DEC-052) |
| 1.3 One active recovery per purchase | done, `9e5c2d0` | |
| 1.4 Recovery for any failed payment | done, **kept off** | cannot be switched on without recorded Test Mode evidence (DEC-054) |
| 1.5 Purchase-wide late-success guard | done, `9e5c2d0` | extended for joined orders and links nobody can find |
| 1.6 Approvals bound to facts | done | DEC-050 |
| 1.7 Crash-safe link creation | done | DEC-051 |
| 1.8 Limits and emergency stop | done | DEC-053, DEC-055 |
| 1.9 Ledger | done | DEC-056 |
| 1.10 Frontend | done | browser tests added to CI |
| 1.11 Exit gate | done | DEC-057, DEC-058 |

## Latest checks

**P5, 2 January 2027** ([87](https://github.com/dhanushgowdars/ReclaimRail/pull/87)). Automated tests, no model asked and no provider. GitHub Actions on `0bd0dc3`: passed, 28 checks. Not run again here.

**P3 and P4, 2 January 2027** (`DEC-314`). Automated tests, no model asked. 34 new tests in two files and one for the migration. The files that reach the changed code passed here with both switches off, about 880 tests, in parts. With both on, the only failures are tests that expect what is now hidden, or that list which tables may change. On `e1c57f0`, joined with package 3 and `main` at `1830769`, the whole backend suite ran once here in four parts: 7,043 passed and 1 failed. The failure was a variable named like a hidden fact of the simulation; it was renamed and that test passes. The suite was not repeated after it. GitHub Actions: on the page of the pull request.

**Package 3, 2 January 2027** (`DEC-308`). Automated tests with a simulated Razorpay. 52 new tests in the new file and one for the migration. After joining with package 1 and `main` at `361d4a1`, 461 tests of the changed and neighbouring files passed here, in parts. It was joined with `main` at `1830769` (83 and 84) without a conflict; the result for that state is the run of GitHub Actions on the page of the pull request. GitHub Actions: on the page of the pull request.

**Package 1, 1 January 2027** (`DEC-307`). Automated tests with a simulated Razorpay. 38 new tests in the new file and one for the setting; the migration test was extended. The files that reach the changed code passed here, in parts. GitHub Actions: on the page of the pull request.

**T-190, 1 January 2027** (`DEC-305`). Automated tests with a simulated Razorpay. 198 new tests. The three refund cases fail on the code before and pass now. The files that reach the changed code passed here, in parts. GitHub Actions: on the page of the pull request.

**T-159, 1 January 2027** (`DEC-302`). Automated tests with a simulated Razorpay. 67 new tests in three new files, and more in six others; the files that reach the changed code passed here, in parts. 10 browser tests of the pay page passed, with a stand-in for Checkout. `main` at `2a422f1`, before the change: [53141510875](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/53141510875), passed. GitHub Actions: on the page of the pull request.

**T-184, 1 January 2027** (`DEC-299`). Automated tests with a simulated Razorpay. 20 new tests; 15 of the 19 in the new file fail on the code before. 2,623 tests of the files that reach the changed code passed here. `main` at `7d96f44`, before the change: [53091921130](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/53091921130), passed. GitHub Actions: on the page of the pull request.

**T-180 (b, d), 31 December 2026** (`DEC-298`). Automated tests with a simulated Razorpay. 53 new tests; on the code before, 21 of 23 of the first file fail. More than 700 tests of the neighbours passed on the last version, in parts, and about 1,760 on the version before the review. GitHub Actions: on the page of the pull request.

**T-182, 31 December 2026** (`DEC-297`). Automated tests with invented providers; no model was asked. 146 tests of the comparison and its handover, and about 400 of its neighbours, passed. `main` at `650176e`, before the change: [52989489821](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52989489821), passed. GitHub Actions: on the page of the pull request.

**T-183, 31 December 2026** (`DEC-296`). Automated tests; no page was built. 65 new tests; 319 tests of lists, receipts, totals, messages and lock orders passed on the joined branch. GitHub Actions: on the page of the pull request.

**T-180, 31 December 2026** (`DEC-295`). Automated tests with a simulated Razorpay. 9 new tests; about 1,300 tests of the neighbours passed here, in parts. GitHub Actions: on the page of the pull request.

**T-181, 31 December 2026** (`DEC-294`). Automated tests with invented answers and the simulated rehearsal; Razorpay was not asked. `test_tools.py`: 146 passed. `main` at `5a9c21b`, before the change: [52977939914](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52977939914), passed. GitHub Actions: on the page of the pull request.

**T-178, 31 December 2026** (`DEC-293`). Automated tests with stand-ins and a clock handed over; no model, no Razorpay. Numbers: work log. GitHub Actions: on the page of the pull request.

**T-177, 31 December 2026** (`DEC-292`). Automated tests with a simulated Razorpay. `main` at `3f2650e`, before the change: [52953241312](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52953241312), passed. 5 new tests fail on the old code and pass now; 564 tests of the neighbours passed here. GitHub Actions: on the page of the pull request.

**T-175, 31 December 2026** (`DEC-289`). Automated tests with stand-ins; no model, no Razorpay. Numbers and the tests that failed before: work log and [`ENGINEERING-EVIDENCE.md`](ENGINEERING-EVIDENCE.md). GitHub Actions: on the page of the pull request.

**T-116, 31 December 2026** (`DEC-288`). Automated tests with a simulated Razorpay. The 27 old stories pass unchanged; the 60 new ones pass. Numbers: [`evidence/t-116/`](evidence/t-116/README.md). GitHub Actions: runs of the branch `claude/t-116-random-stories`.

**From simulation to the real provider, 31 December 2026** (`DEC-285` to `DEC-287`). Automated tests, simulation and a simulated Razorpay. No provider and no model was called, no e-mail was sent.

- `main` at `c1176c0`, before the first change: [52903745888](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52903745888), passed.
- Numbers for each part, and what failed before the change: work log, 31 December 2026. GitHub Actions: on the page of the pull request.

**Package 1, 30 December 2026** (`DEC-279` to `DEC-282`). Automated tests and a simulated Razorpay. No provider and no model was called, no e-mail was sent.

- `main` at `c960160`, before the first change: [52791844467](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52791844467), all twelve jobs passed.
- Here, in parallel parts: 969 tests of the changed code and its neighbours passed; list and failures before the change: work log, 30 December 2026.
- The demo played E1 to E4 and the two older stories from empty and again: both ended with 0. Traces: [`evidence/package-1/`](evidence/package-1/README.md), SIMULATED.
- GitHub Actions: on the page of the pull request.

**Documents of 29 December 2026** (`DEC-274`), on `main` at `2648bbd`. No code, test, setting or migration changed; nothing was run against Razorpay, a model or a mail service. Links and tables checked; the result on GitHub stands in the pull request.

**Tasks A, B and C, 29 December 2026.** Automated tests and a simulated Razorpay. No provider and no model was called, no e-mail was sent.

- `main` at `2648bbd`, all three together: [52535425807](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52535425807), all twelve jobs passed.
- Task A, `bd2f3ac`: [52531705656](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52531705656) and [52531714518](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52531714518) passed. The run before, on `505a645`, [52529802352](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52529802352), **failed** with five outdated unit tests; `bd2f3ac` changes tests only.
- Task B, `8b5cc33`: [52528656027](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52528656027) and [52528664360](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52528664360) passed: 5,429 backend tests, 99 in `studies`.
- Task C, `b253927`: [52526682909](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52526682909) and [52526689111](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52526689111) passed.

**Batch 1, 29 December 2026** (T-107, T-108, T-122, T-123, T-133 to T-136, T-140 to T-158). Automated tests, simulation and a simulated Razorpay. No provider and no model was called, no e-mail was sent.

- Lane A: the owner's 39 stories, 27 failed on `9d64019` → 39 pass. Lanes A and C on GitHub, commit `d82b60e`: [52493123435](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52493123435) and [52493128323](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52493128323), all ten jobs passed in both.
- Before that, on `db6fbec` with lane A alone: pull request [52490943391](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52490943391) passed, push [52490909699](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52490909699) **failed in one test,** the race T-141 that lane C corrects.
- **All five lanes, commit `d42ff43`:** push [52508653829](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52508653829) and pull request [52508662603](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52508662603), all twelve jobs passed in both: 5,315 backend tests (1,023, 679, 689, 994 and 1,930), 94 in `studies`, 27 browser tests, and the simulated demo played three times. The run before it, on `971e97c`, **was stopped at the time limit of one part;** see "Together" in the work log. The commit after `d42ff43` changes documents only.
- Numbers for each lane and what the independent reads found: work log, 29 December 2026.

**Correction: a difference of the money pauses nobody, 29 December 2026** (`DEC-257`, T-139). Automated tests and a simulated Razorpay. No provider and no model was called, no e-mail was sent.

- Code `3e119a1`: push [52458377006](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52458377006), all ten jobs passed. Pull request [52458383013](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52458383013), the same commit: **one of 4,577 backend tests failed**, a race in an older test (T-141). 4,577 backend tests (2,091, 922, 757 and 807), 94 in `studies`, 27 browser tests. The commit after it changes documents only; its runs stand in the pull request.
- The three stories of the independent read: 3 of 3 paused before → 0 of 3. The five impossible states still pause: 10 of 10, one shop and all shops. 28 of 28 planted faults are still found.
- In the real processes: the worker tells the planted fault and pauses nobody, then pauses the shop for an impossible state.

**Second calculation of the money, 28 December 2026.** Automated tests, simulation and a simulated Razorpay. No provider and no model was called, no e-mail was sent.

- Code `674d13b`: push [52351292664](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52351292664) and pull request [52352305544](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52352305544), all ten jobs passed in both: 4,537 backend tests (1,978, 846, 964 and 749), 94 in `studies`, 27 browser tests. The four parts took 606, 501, 461 and 587 seconds of 15 minutes each.
- **28 of 28 planted faults found,** 15 of them in the ledger and its credits; the five old checks find 2. 27 random stories, 15 replays and the way through the real processes: no difference. 10 of the 27 stories have a payment whose way cannot be checked (T-137).
- Here: 100 new tests; 34 with the real processes (whole ways, all workers, shop, start and migrations); 1,040 existing tests with the database, each looked at by the new calculation at its end; lint, format, types and `alembic check` clean. Details: work log.

**A5, 28 December 2026.** Automated tests and a simulated Razorpay, a stand-in for the mail server. No provider and no model was called, no e-mail was sent.

- Last code `931d4fa`: push [52299850239](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52299850239) and pull request [52299855943](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52299855943), all ten jobs passed in both: 4,437 backend tests (815, 1,963, 897 and 762), 94 in `studies`, 27 browser tests. Parts of the backend tests: 541, 517, 480 and 541 seconds, and 439, 452, 570 and 457, of 15 minutes each.
- **The independent read of the first form `2001ab8` found one defect and one older error about money** (T-133, T-134); both are corrected, and nobody else has read these two corrections.
- Here: 86 tests of the refund rule and 62 with the database, 36 of the AI parts, 511 neighbouring ones, 20 with the real processes; lint, format, types and `alembic check` clean. Details: work log.

**A4.1, 28 December 2026.** Automated tests and a simulated Razorpay. No provider and no model was called, nothing was sent.

- First form `24b0f1d`: all ten jobs passed, push [52255883146](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52255883146): 4,196 backend tests, 71 in `studies`, 27 browser tests. **The independent read still found four money errors in it.**
- Last code `c116f2a`: push [52259353490](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52259353490) and pull request [52259398595](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52259398595), all ten jobs passed in both: 4,220 backend tests (1,182, 1,055, 1,163 and 820), 71 in `studies`, 27 browser tests. The run of `03842fc` was cancelled by the next push
- **A second look by the same reader found three gaps in the first correction;** they are corrected (T-122). These last corrections were read by nobody else.
- Here: 71 tests of the rule, 59 with the database, the 15 scenarios, the seven gaps, 1,200 neighbouring tests, one way through all real processes. Migration `e6a4c1d95b70` up, down and up again, also with stored rows; lint, format and types clean.

**Audit of A4 and plan for A4.1, 28 December 2026.** Documents only.

- `main` at `8875dbc`: [52248212075](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52248212075), all ten jobs passed.
- The three files of the audit are stored byte for byte, SHA-256 in the work log. The sums of the raw results were counted again: 435, 354, 81. No fault run or experiment was run again. 138 tests that read documents and settings pass.
- Links and tables of the changed documents: see the work log.

**A4, 28 December 2026.** Automated tests and a simulated Razorpay. No provider and no model was called, nothing was sent.

- `main` at `b0d3f63`: [52224384256](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52224384256), all ten jobs passed; 3,921 backend tests, 71 in `studies`.
- This branch: 1,720 neighbouring tests after the first corrections; after all corrections three groups (677 and 427 passed; of 40 with real processes one failed and led to T-104), and after that correction 206 tests of the guard, the shop's entries and all whole-way tests, all passed. GitHub Actions: all ten jobs passed on `988534c`, push [52237813883](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52237813883) and pull request [52237820539](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52237820539), 4,036 backend tests (1,030, 936, 892 and 1,178), 71 in `studies`, 27 browser tests.
- Promise, guard over HTTP and MCP, notice and ended purchase through all real processes, with a restart: `test_whole_runtime_integration.py`. The eight rows of EFF-09: `test_shop_acceptance_integration.py`.
- Migration `c3f81a6d2e47` up, down and up again, also with stored rows; `alembic check`, lint, format and types clean.

**A3, 27 December 2026.** Automated tests and a simulated Razorpay. No provider and no model was called.

- `main` at `e30ee32`: [52102823005](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52102823005), all ten jobs passed.
- This branch, `31a4193`: 3,371 backend tests passed here in four parts (968, 713, 889, 801), 0 failed, 0 skipped. GitHub Actions on `db82846`: push [52108133048](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52108133048) and pull request [52108136869](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52108136869), all ten jobs passed, with 56 tests in `studies` and 27 browser tests.
- After the switch of `DEC-236`, `4063e66`: 108 tests of the changed parts here. GitHub Actions on `a326e52`: push [52114465871](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52114465871) passed; pull request [52114470282](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52114470282) **failed, 1 test**: a real defect, T-80, corrected after it.
- After the correction of T-80: 3,375 backend tests here in four parts (970, 714, 890, 801), 0 failed. GitHub Actions on `ec2a821`: [52115972357](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52115972357) and [52115977245](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52115977245), all ten jobs passed.
- After the independent read (T-81, T-82): 133 tests of the changed parts here. GitHub Actions on `1c62186`: [52119570805](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52119570805) **failed, 1 test**, the one from before; its very likely cause is T-83, corrected after it.
- After the correction of T-83: 589 tests of the 22 files that read payments, both tests of the whole way and the forced run passed here; before one last change the full run gave 3,397 passed, 1 failed, corrected. The result of GitHub Actions stands in the pull request.
- Migration `b7d20c5e9a31` up, down and up again, also with stored rows; `alembic check`, lint, format and types clean.

**Joined check and hardening, 27 December 2026.** Automated tests and a simulated Razorpay. No provider and no model was called.

- `main` at `52579cb`: [52095229001](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52095229001), every job passed; 3,114 backend tests, 56 in `studies`, 26 browser tests.
- This branch, `cf82787`: 3,146 backend tests passed here in four parts; GitHub Actions push [52097334343](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52097334343) and pull request [52097469209](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52097469209), every job passed. After the second look of the reviewer: 27 browser tests here; the last result of GitHub stands in the pull request.
- Migration `9c4e17d2b6a0` up, down and up again; `alembic check`, lint, format and types clean.

**A2, 27 December 2026.** Automated tests and a simulated Razorpay. No provider and no model was called.

- GitHub Actions on `00e0606`: pull request run [52093242981](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52093242981), **every job passed**. Push run [52093216061](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52093216061) of the same commit: one of 2,726 backend tests failed by chance (T-62), corrected since; every other job passed. The result of the last commit stands in the pull request.
- New jobs and tests: containers started from the copied examples, nine workers healthy; the whole way with real processes; 26 browser tests.
- Migration up, down and up again, also with stored data; `alembic check`, lint, format and types clean.

**M3 backend batch**, 27 December 2026, on `claude/awesome-cerf-4nsti4`. TEST only.

| Check | Result |
| --- | --- |
| Backend tests | 2,653 passed, 0 failed, 0 skipped, in the four parts of CI (554, 701, 700 and 698). 73 are new |
| Whole way in one test | failed payment, case, address, message, opening, report, `payment.captured`, one credit, ledger, receipt, result. PostgreSQL; simulated Razorpay; services called directly, **not** through the real processes (M3-13) |
| Migration `8e41d0b7c2f6` | up, down, up, also with stored data. Going back is refused once such an action was allowed |
| ruff, format, mypy, `alembic check` | passed |
| Studies, web | 56 passed in `studies`; type check and lint of the web app passed; browser tests and build in GitHub Actions |
| Independent read of the change | an independent read of the first version (`7b4348f`) found eight defects, T-46 to T-53, five of them shown with PostgreSQL. All are corrected. Of the 11 new tests, 10 fail on the old code: eight because of its behaviour, two only because a function they replace did not exist. It found no way to pay twice and no way around the rules of links and messages |
| GitHub Actions | on `e456138` every job of both runs passed (push [52085237131](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52085237131), pull request [52085240690](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52085240690)) |
| Razorpay, outside AI, drand, protected data, live payment | not called, not opened |

**M3-02**, 27 December 2026, on `claude/awesome-cerf-4nsti4`. TEST only.

| Check | Result |
| --- | --- |
| Backend tests | 2,580 passed, 0 failed, 0 skipped, in the four parts of CI. 62 are new |
| Migration `5b2e7c9a4d13` | up, down, up: on a new database, and with stored purchases, payments, cases, actions and outcomes, whose rows stayed the same. Going back with a new kind of sale stored is refused and changes nothing |
| Credit once | three workers at the same time store one; a second payment or address adds none |
| ruff, format, mypy, `alembic check` | passed |
| Studies, browser, web build | 56 passed in `studies`; browser and web in GitHub Actions |
| GitHub Actions | on `a50b75a` every job of both runs passed (push [52078200365](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52078200365), pull request [52078203589](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52078203589)). Longest backend part 3:50 |
| Razorpay, outside AI, drand, protected data, live payment | not called, not opened |

**M3-01**, 27 December 2026, on `claude/awesome-cerf-4nsti4`. TEST only.

| Check | Result |
| --- | --- |
| Backend tests | 2,518 passed, 0 failed, 0 skipped, in the four parts of CI. 91 are new |
| Contract and settings | defaults off; 15 unsafe or incomplete setups, the general switch beside it and both undecided rules stop the start; example signature worked out without our code |
| ruff, format, mypy, `alembic check` | passed; no migration |
| Studies, browser, web build | 56 passed in `studies`; browser and web in GitHub Actions |
| GitHub Actions | on `7fd3a35` every job of both runs passed (push [52075202254](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52075202254), pull request [52075224802](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/52075224802)). Longest backend part 3:47 and 4:41, before up to 12:51 and once stopped; the slowest job is now "Saved studies and replays" with 5:06 |
| Razorpay, outside AI, drand, protected data, live payment | not called, not opened |

**Adoption of the specification**, 27 December 2026. Documents only, on `claude/awesome-cerf-4nsti4`.

| Check | Result |
| --- | --- |
| The two documents of 27 December | byte for byte as handed over; the review of 25 December unchanged (`ced0f9fd…`). SHA-256: `WORK-LOG.md` |
| Changed files | Markdown only: no code, test, setting, migration, image or CI job |
| IDs and rows | no ID, row or status removed or changed; `DECISIONS.md` and `WORK-LOG.md` only added to; Part 1 of the register `ab7692fd…`; no broken link |
| Tests that read documents | 93 passed (`test_simulation.py`, `test_commercial_simulation.py`, `test_runtime_configuration.py`) |
| Full test run | not run here. GitHub Actions on `9fbfd46`: all four checks of the pull request run passed. In the push run three passed and the backend job was stopped by its limit of 15 minutes, without a failed test (T-44) |
| Razorpay API, AI provider, drand, protected data, simulation | not called, not opened, not run |

**`claude/awesome-cerf-4nsti4`**, 25 December 2026. Linux, PostgreSQL 16, Redis.

| Check | Result |
| --- | --- |
| Backend tests | 2,427 passed, 0 failed, 0 skipped, in four parts. 62 are new. In the first pass the test that compares the documents with the assumptions failed, because the document was not written yet; it passed after that |
| Tests in `studies` | 56 passed, in four parts |
| Ruff, format, mypy (`app`), `alembic check` | passed; no migration |
| Commercial smoke run | played once after its declaration; saved numbers rebuilt from the logs; 0 errors of an approach |
| Older saved runs (tuning, versions, timing, diagnosis, classification) | rebuilt, unchanged |
| Setup (`DEC-160`) | no setting, worker, migration, dependency, image or CI job changed. GitHub Actions runs the new tests with `pytest` |
| Browser and frontend tests | not run here, no page changed. In GitHub Actions all eight checks passed on `9e7e466` |
| Razorpay API, AI provider, drand, protected data | not called, not opened. Only public pages of Razorpay's documentation were read |

**`m1/same-order-evidence`**, 25 December 2026. Windows, the owner's computer.

| Check | Result |
| --- | --- |
| Razorpay Test Mode | keys accepted (one read, HTTP 200). 4 orders, 1 link request rejected with HTTP 429: 5 of 5 places used |
| Verdict of the tool | `works_in_test_mode`. This covers only its four conditions, not the delayed test and not the link |
| Tool of the proof | 13 passed. No code changed |
| Private data | no key, phone number, e-mail address, card number or full Razorpay ID in the changed files |
| Full test run, AI provider, drand, simulation run | not run, not called |

**`claude/dazzling-noether-t0z5ze`**, 25 December 2026. Linux, PostgreSQL 16, Redis.

| Check | Result |
| --- | --- |
| Tool of the proof | 13 passed, with a stand-in for Razorpay. Its page tried in Chromium with a stand-in for Checkout: failure, closing, success and two sessions were saved |
| Payment again on the original order (LOCAL REPLAY) | 2 passed. Counts one sale, credits no recovery (T-28) |
| Backend and study tests | 2,365 passed, 0 failed, 0 skipped, in four parts; 56 in `studies`. The same in GitHub Actions on `6d489a5`, with 19 browser tests |
| Ruff, format, mypy (`app` and the tool) | passed |
| Setup | only `.gitignore` for the local order IDs. No new setting, worker, migration, dependency, image or CI job |
| Razorpay, AI provider, drand, simulation run | not called, not run |

**`claude/peaceful-goldberg-ariqla`**, 25 December 2026. Documents only.

| Check | Result |
| --- | --- |
| Changed files | Markdown only. No code, test, setting, migration or frozen file |
| Tests that read documents | `test_simulation.py`: passed; with the tests of the second pilot 69 passed |
| Second pilot | `python -m app.evaluation.investigations.second_live --show`: cases, rules and instruction as frozen, no approved plan. Its files are unchanged |
| Numbers of the new analysis | worked out from the saved file with the program printed in `MEASUREMENT-PLAN.md` |
| Links between documents | checked, none broken |
| Full suite | not run here, as the owner asked. GitHub Actions on `918996d`: 2,363 passed, 43 in `studies`, 19 browser tests (push [51780366893](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/51780366893), pull request [51780372243](https://github.com/dhanushgowdars/ReclaimRail/actions/runs/51780372243)) |
| AI provider, Razorpay, drand, simulation | not called, not run |

**Pull request 27** (`stage3/recovery-evidence`), 25 December 2026. Linux, PostgreSQL 16, Redis.

| Check | Result |
| --- | --- |
| Backend tests | chosen parts, as the owner asked: 531 passed in three parts. One failed first (the product imported the simulation) and passed after the correction; pilot, migration and simulation tests passed again at the end. **Full run in GitHub Actions** on `5d34265`: 2,363 passed, 43 in `studies`, 19 browser tests |
| New tests | 23 receipts, 1 migration, 14 two futures, 4 that build its file again, and those of the second pilot |
| Replays and study tests | 43 passed |
| Ruff, format, mypy (254 files), migration check | passed. New migration `7bdc34f4c31c`: up, down, up, also with stored cases |
| Saved pilots and studies | rebuilt from their raw logs, unchanged |
| Setup | no new setting, worker, start script, dependency, image or CI job |
| Website, Docker, PowerShell start script | not changed; not run here |
| AI provider, Razorpay, drand | not called |

**Locked benchmark branch**, unchanged:

Run on 23 and 24 December 2026 before the lock was committed. The website did not change, so its row is from 2.5d. Linux, PostgreSQL 16, Redis.

| Check | Result |
| --- | --- |
| Backend tests | 1,399 passed, 0 failed, 0 skipped (includes 28 random-story tests and 4 full simulation tests) |
| Saved results rebuilt from their logs | 28 original runs, lock `cc9b67555896`; the version comparison, lock `613d6b60ad74`; 80 timing runs, `7c4095e9efa6`; 18 diagnosis runs, `13dee371460d`; 30 classification runs, `6022572e6530` |
| Same run again | set 02, option B: same outcome `e5d4782e9c6e`. Only the order of entries at the same minute differs in the raw log |
| Ruff format and lint, mypy (174 files), migration check | passed; no new migration |
| Browser tests, frontend types, lint and build | 16 passed; passed; passed; passed |
| Broken-rule check for the new rules | 28 of 28 noticed, in a separate copy that was checked to be clean first; 14 of the 16 new tests also notice the old rule (it already covered the other two) |
| GitHub Actions | runs on every push; passed on `44fd62a` |
| Razorpay and AI providers | not called |

## The two items that kept Stage 1 open

1. **Several orders for one purchase: solved in code.** The shop's purchase number is read from the
   order's notes. The order behind our own link is tied to the purchase too. A shop that sends no
   purchase number still gets one recovery per order.
2. **Recovery outside the Payment Lab: validated in simulation, still off.** The setting is refused
   without a reference to recorded Test Mode evidence. That evidence does not exist yet, because
   it needs Test Mode keys and the owner's approval for live calls.

## Open points

| Point | Needed for |
| --- | --- |
| **The last corrections of A4** (T-104 to T-106, T-109 to T-111) and T-81 to T-83: all nine confirmed by an independent read at `7e94dc3`. The code that it read for T-105 and T-106 was changed in Batch 1; their tests are the same and pass. T-107, T-108, T-122, T-133 and T-134 were read in Batch 1; each had said more than was true | before the parts are switched on |
| Signed reports, orders and messages of shops share the database connections of payment events (T-94). One shop that sends very many could slow them down | before several shops |
| A moment between storing a customer's message and noticing the day in it; contact is held only if the message itself needs a person | before promises are switched on |
| **After a notice of an outage ends, every paused case goes on at once.** Steps exist only after an outage that our own detector found (T-78) | before the pause by notices is switched on (`DEC-233`) |
| **429 dead end: fixed on the Stage 3 branch only** (`DEC-095`). The benchmark branch keeps it, as a stated limitation | measured in the evaluation after AI, with a simulator that sends 429 |
| **The simulated check queue can be full**, so a few links come late. A limit of the simulator (one pass after each webhook, else every 15 to 60 minutes; the real worker every second) | listed with the final result of 2.6 |
| **Shops without a purchase number** get no protection across orders: 126 instead of 2 late messages in the simulation, and the rule monitor cannot see it | onboarding rule for Stage 5; what the pitch may claim |
| **Partly solved: messages after a payment.** 2 of 1,171 messages went out after the customer had paid on a new order that had not been reported to us (3 of 1,208 before). A shop that registers its orders closes this gap for them (REG-08). An order nobody reports, a report that comes too late, and a payment in the seconds between our last check and the message stay possible. The rule "no message after a payment" is **not fully met** | what the pitch may claim; a new simulation with shops that report all, some or no orders |
| **ReclaimRail earns less than the simple rules** on the known purchases since vague failures wait. Reported, not tuned away. Root causes: `MEASUREMENT-PLAN.md`, "Where the money is lost"; tracker T-01 to T-05 | what the pitch may claim |
| How Razorpay fills `error_source`, and how often vague failures succeed late | option C and the price of caution |
| Test Mode keys, then the original-order versus recovery-link order experiment | turning on 1.4, the double-payment pitch |
| How Razorpay words "this reference is already used", and whether search shows a new link at once | confirming 1.7 against the real service |
| **Privacy step not measured with a model.** Both runs were made without it | before an AI reader is switched on |
| **Names are not always found** (small letters, Hindi without a cue), and "customer" means one purchase in the limits. `docs/contracts.md`, section 28 | before an AI reader is switched on |
| The written rules read "no refund wanted" as a dispute (`hl-048`) and a conditional stop as a stop (`hi-023`, `hl-109`). Too careful, not unsafe. Unchanged, so that the comparison bar stays the same | a later version of the rules |
| **A real model investigated six invented purchases and did not pass** (`DEC-166`): 1 of 6 answers accepted, no added value over the rules. Nothing wrong was accepted. Corrected since | new cases and a new approval |
| **The corrected answer form was never sent to Groq.** Its provider may refuse a form with these limits | one connection check, with approval |
| **The simulation does not know the hours for messages.** Every saved money result is from the product without them | the next comparison |
| All messages of a night become due when the hours begin. One worker sends them one after another; with very many this takes time | values from real traffic |
| **The effect of the recovery decisions on money is not measured.** Fewer needless plans and calls are proved by tests, more sales are not | the benchmark after Stage 3 |
| **What AI adds to recovered money is still unproven.** The investigator added nothing in its pilot; AI was off in every money comparison | an evaluation with new cases, then priority 6 |
| Recovery waits in real outages and starts again in steps. That protects customers and costs time. How much is not measured | the benchmark after Stage 3 |
| A waiting case is looked at every 15 minutes, so it can start up to 15 minutes after its turn | nothing now |
| Reports that arrive more than 60 seconds after the end of a window are not counted for that window | values from real traffic |
| Which bank a payment used comes from Razorpay's fields `bank` and `card.issuer`. Not confirmed with a real payload; without them an outage counts for the whole method | Stage 5 |
| The check reads fixed findings, IDs and amounts. A wrong sentence in the model's own words without an ID or an amount is not recognised; such words are stored apart and marked as unchecked | how pages may show them (Stage 4) |
| The step-by-step reader of customer messages still lists `get_similar_outcomes`, so that its evaluated setup stays the same. It is not in use (`DEC-117`) | nothing now |
| Order registration never tried with a real shop or Test Mode; how soon Razorpay lists a new payment on an order is unknown | Stage 5 |
| No page shows messages or readings | Stage 4 |
| Files that may exist only on the owner's PC | before Stage 3 |
| Hosting account | Stage 5 |
