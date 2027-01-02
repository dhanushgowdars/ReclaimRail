# Can it be done, and is it worth it?

One row for each open package. **Technical** means: fits the system, provider, limits and cost. **Whole way** is the path from the first event to the result. **Worth** also says what nobody has shown. Long form with sources for the larger functions: part 8 of [the audit](../research/roadmap-reconciliation-2027-01-02/RECLAIMRAIL-FULL-ROADMAP-RECONCILIATION.md). Facts about Razorpay and other services were read on 2 January 2027; read them again right before a real run. Nothing here was measured again for this plan.

Four things are kept apart: read in the code, run in a test, simulated, and seen at the real provider.

| Class | Packages |
| --- | --- |
| FEASIBLE NOW | W0.1, W0.2, W0.3, W1.1, W1.2, W1.3, W1.4, W1.7, W1.8, W1.9, W1.10, W2.7, W2.10, W3.1, W3.7, W4.1, W4.2, W4.9, W5.1, W5.2, W6.1, W7.1, W7.2, W7.3 |
| NEEDS ARCHITECTURAL CHANGE | W1.5, W7.4 |
| FEASIBLE AFTER DEPENDENCIES | W1.6, W2.1, W2.2, W2.4, W2.5, W2.6, W2.8, W2.12, W3.3, W3.5, W3.6, W4.3, W4.4, W5.3, W5.4, W5.6, W6.2, W6.3, W6.4, W6.5, W6.6, W6.7, W6.8, W6.9, W6.10, W7.5, W7.6, W7.7, W8.1, W8.2, W8.3, W8.4 |
| NEEDS EXTERNAL PROVIDER CONFIRMATION | W2.3, W5.5 |
| NEEDS INDEPENDENT DATA | W2.9, W3.2, W4.6, W4.7 |
| INSUFFICIENT EVIDENCE | W2.11, W8.5 |
| NEEDS BOUNDED PROTOTYPE | W3.4, W4.5, W4.8, W4.10 |

**CURRENTLY UNSAFE:** ending the 24 hours early, and opening the original order early (AR-07, `DEC-309`). It is no package. W5.5 is the only way toward it, and the 24 hours stay.

## Phase 1: Money, backend, safety, reliability

| Package; class | Technical | Whole way | Worth | AI | Safety | If it does not work |
| --- | --- | --- | --- | --- | --- | --- |
| **W1.1** Disputes after a successful recovery. FEASIBLE NOW | six dispute events are stored already; one migration | event → dispute → ledger → signed result `needs_attention` → new version of the receipt → page (W6.4) | money that is charged back is not recovered; without this our main number can be too high | none; rules decide | never accept or contest a dispute for the shop | until built, every total says "disputes not taken off" |
| **W1.2** Refunds to the end. FEASIBLE NOW | built for known events; a failed refund has no documented trigger in Test Mode | event or look → refund record → ledger → result → receipt | a shop must not count or ship against returned money | none; rules decide | we never create a refund; both rules are about money and need the owner | doubt is shown to a person, as today |
| **W1.3** Result and receipt for the shop on every route. FEASIBLE NOW | sender and check exist, they are only not connected | case → link → paid → ledger → signed result → shop checks the receipt | without it a shop that uses links never hears that its money came | none; rules decide | signature, age and shop are checked; the switch stays off | the shop asks the status by API, which exists |
| **W1.4** Replay of a dead event by an operator. FEASIBLE NOW | service and audit table exist | dead event → queue view → operator → normal processing | recorded as complete in August, but nobody can start it | none; rules decide | the same checks as a fresh event; no state is set by hand | restart of the worker, as today |
| **W1.5** Operators with a name, and a record of security events. NEEDS ARCHITECTURAL CHANGE | one shared code today; needs a table, sessions and a role check on each route | login → session → decision → audit → page | "who approved this" is a basic question of every shop | none; rules decide | an approval by an unknown person is worth nothing. Old rows keep the typed name, marked as not proven | two-person approval stays deferred (P19-09) |
| **W1.6** Abandoned checkout as its own kind of case. FEASIBLE AFTER DEPENDENCIES | Razorpay sends an abandonment event only for Magic Checkout, so the shop's report is the source | shop reports order → nobody tried → look at Razorpay → case → (later) one message | Track 03 names checkout drop-off; ours looks for hidden payments first. That a message earns more is not shown | none; rules decide | permission for this kind of message is a separate question; default no contact | a list for the shop, as today |
| **W1.7** Guard for other agents: an honest no. FEASIBLE NOW | built; as a stop sign feasible now, as permission to collect INSUFFICIENT EVIDENCE | agent asks → records → answer with reason → log | shops begin to run several agents; 0 of 22 wrong where our records hold the fact, 5 of 9 let through where not | none; rules decide | it never says more than the records hold | stop sign only (point 46) |
| **W1.8** Limits with versions and history. FEASIBLE NOW | one table; limits are settings today | operator edits → version → next decision | a shop can set its own caution and prove it later | none; rules decide | only stricter than the invariants | settings in a file, as today |
| **W1.9** One queue for everything that waits for a person. FEASIBLE NOW | parts exist as separate lists; `exceptions.v1` answers beside today's rule | event → item → person → decision → item gone | today a person must know eight addresses; fewer reviews are not shown (EFF-05 is not run, `DEC-275`) | none; rules decide | an unclear failure always goes to a person; nothing is released by time | separate lists, as today |
| **W1.10** Open backend defects. FEASIBLE NOW | small, separate corrections | - | fewer surprises in the long runs of phase 5 | none; rules decide | a change of a money rule stops and goes to the owner | - |

## Phase 2: Messages and the customer

| Package; class | Technical | Whole way | Worth | AI | Safety | If it does not work |
| --- | --- | --- | --- | --- | --- | --- |
| **W2.1** Life of a message: states from the sender. FEASIBLE AFTER DEPENDENCIES | Resend has delivery and bounce events; needs table M-2a and a signed entry | plan → send → accepted → delivered or bounced → next step or person | "customer ignored it" and "customer never got it" are different; learning and measurement need this | none; rules decide | two messages at most, hours, permission and "never send an unknown again" stay | "accepted" and "unknown", as today |
| **W2.2** Real e-mail, and the right words in every text. FEASIBLE AFTER DEPENDENCIES | text is code; a mail needs an own domain and one receiver; free plan 100 a day | decision → text → mail → page | the link says today "ReclaimRail recovery for payment pay_…" and can look like fraud | no AI in the words | no receiver outside the approved one | the shop sends its own letter, which is built |
| **W2.3** SMS. NEEDS EXTERNAL PROVIDER CONFIRMATION | own SMS in India needs a registered company, sender and texts (DLT). Whether Razorpay sends in Test Mode is not documented | decision → SMS request → state → record | most shoppers in India read SMS; without it the product reaches fewer | no AI in the words; registered texts are fixed | same permission and limits as e-mail; never both for one step | the shop sends by its own registered sender |
| **W2.4** One record of everything said about a purchase. FEASIBLE AFTER DEPENDENCIES | facts are spread over five tables; a view and one table for the missing ones | every send and every answer → record → case page | a person who decides sees the whole talk at once | none; rules decide | contact data is masked and ends with the retention rule (W7.1) | case history, as today |
| **W2.5** What a customer prefers. FEASIBLE AFTER DEPENDENCIES | two closed words exist as evidence (T-159); needs table M-2b | customer says or taps → preference → next text, hour or option | asks less often and at a better time; the gain is not measured | a reader may propose a wish; a tap or a person confirms it | never a new permission; a stop is stronger | two closed words, as today |
| **W2.6** The customer can answer. FEASIBLE AFTER DEPENDENCIES | signed entry for messages exists; the page needs its own protected entry | page → answer → rules → stop, look at Razorpay, or person → answer shown | today a customer who paid has nobody to tell | only after the rules, and only to add care | public entry: limits, no account data, same answer for a wrong address | the shop's own page, as in the sample shop |
| **W2.7** STOP without gaps. FEASIBLE NOW | the services exist; only tests and small corrections | message → rules → reading holds contact → person → stop or go on | writing to somebody who said stop is the worst mistake we can make | a model may only ask for a pause; it can never stop or release | a pause never ends by time; shadow is not touched | rules and a person, as today |
| **W2.8** Desk for messages: one question, one answer. FEASIBLE AFTER DEPENDENCIES | services exist since pull request 86; no page | message → queue → person → effect → answer to the customer | without a desk every function for messages is unusable for a shop | its reading is shown after the decision | only "stop" acts at once; "go on" releases nothing by itself | API, as today |
| **W2.9** Promise to pay, whole way. NEEDS INDEPENDENT DATA | built and off; a tap avoids the hard part, the reading of dates | customer names a day → person or tap → quiet → look → one message or done | salary days are real; that it earns more is not shown | finds the day in a sentence; 63 of 100 right on unseen messages, so never alone | a promise is no payment and no new permission | taps only |
| **W2.10** Approved texts in three languages. FEASIBLE NOW | fixed texts exist, spread over files | decision → purpose → text → blanks → send | base for SMS, for drafting (W4.8) and for a fair comparison of texts | later: chooses among these texts (W4.8) | no promise, no bank reason, no pressure | English only, as today |
| **W2.11** A message during the 24 hours that asks for nothing. INSUFFICIENT EVIDENCE | easy to build, which is not the question | failure → "we are checking, please do not pay twice" → result | could calm a customer and avoid a second payment; no gain was found in the study | none; rules decide | no link, no request for money; counts toward the limit of two | no message, as today |
| **W2.12** Precautionary pause, apart from shadow. FEASIBLE AFTER DEPENDENCIES | most of `assist` is built; one small table | message → rules → reading holds contact → person → stop or go on | a stop that only a model saw is not overtaken by our own message | a model may only ask for a pause; it can never stop or release | a pause never ends by time; all five gates stay | shadow observes, a person answers, as today |

## Phase 3: AI that reads, investigates and explains

| Package; class | Technical | Whole way | Worth | AI | Safety | If it does not work |
| --- | --- | --- | --- | --- | --- | --- |
| **W3.1** One gate, one setup and one watch for all AI. FEASIBLE NOW | most is built for the message reader; three older parts stand beside it | gate → budget → request → check → store → fallback | one answer to "what does your AI do and cost" | this is the control, not a use | closed by default; five gates unchanged | each part has its own check, as today |
| **W3.2** Independent test of the reader, rules first. NEEDS INDEPENDENT DATA | tools, sheets and seal are ready | people write → two label → seal → rules → model → report | decides whether AI may read for customers at all | 31 of 40 right against 9 of 40 for the rules, on our own invented messages | nobody from the project shows the messages to an AI before | rules and people, as today |
| **W3.3** Reader in real use: shadow, then assist. FEASIBLE AFTER DEPENDENCIES | built; no gate has passed, by design | message → reading → hidden until a person decided → report | 142 of 212 known messages wait only because the rules do not understand them | reads words; code ties them to payments; rules and people decide | can only add care | shadow only |
| **W3.4** Investigation: code gathers, AI explains, code checks. NEEDS BOUNDED PROTOTYPE | the tools work when code runs them; the free loop failed twice, 1 of 6 | unclear case → records → brief → person decides | a person should decide faster and better; not shown | ties several conflicting records to plain words, which rules cannot write | no truth, no money, no approval; the two failed pilots are not repeated | the table of facts without words |
| **W3.5** Diagnosis that changes a step. FEASIBLE AFTER DEPENDENCIES | table right in 24 of 24 of our own cases; only 1 left room for a model | failure → reason → cause → fitting step | matters only if it changes what the customer sees | only for several failures that contradict each other | a cause never shortens a wait | reason of Razorpay as it is |
| **W3.6** Explanations and confidence a shop can read. FEASIBLE AFTER DEPENDENCIES | most facts are stored | decision → reasons → page | trust: a shop can check us | may shorten the words; the facts come from code | says "not known" openly | lists of reasons, as today |
| **W3.7** Attacks on the AI parts. FEASIBLE NOW | many cases exist, no complete table was accepted | - | we can show what an attacker cannot do | under test here | the gate for every use above | - |

## Phase 4: Strategy, outages, effect

| Package; class | Technical | Whole way | Worth | AI | Safety | If it does not work |
| --- | --- | --- | --- | --- | --- | --- |
| **W4.1** Every saved result in one file. FEASIBLE NOW | files exist; the page shows a fixed list | saved files → one file → page | nobody has to believe a number | none | failures stand beside the successes | links to the files |
| **W4.2** Outages: seen, explained, used. FEASIBLE NOW | five events and a simulator in the Dashboard; our own count needs 20 tries in 5 minutes | notice → outage → held decisions → end → restart in steps → page | nobody is sent into a broken bank; how often it happens is now counted | none; possibly one sentence in the brief (W4.8) | an outage never proves that a payment failed | own count, as today |
| **W4.3** More steps that can really be carried out. FEASIBLE AFTER DEPENDENCIES | Razorpay's display settings are documented; the effect on the order of ways must be seen once | cause or wish → step → page → Checkout | eight of ten steps today wait, stop or ask; a better choice needs real choices | none; rules decide | same order, amount, approval and number of messages | one sentence on the page, as today |
| **W4.4** The fixed table that chooses the step. FEASIBLE AFTER DEPENDENCIES | specified in pull request 79 | facts → row → step → outcome | simple, readable, and the rival that any AI must beat | none | the policy stays in front of the table | one fixed step, as today |
| **W4.5** Strategist on top of the table. NEEDS BOUNDED PROTOTYPE | built with a stand-in, never asked | customer words → facts → table → step | a perfect chooser won Rs 239 a set in the SIMULATION, so the list of steps comes first | reads words; numbers stay with statistics | proposes from a list, decides nothing | the table alone |
| **W4.6** Expected value, control group, learning. NEEDS INDEPENDENT DATA | built; code and database keep it out of force | purchase → group → outcome → estimate → page | the honest answer to "did you cause this money" | statistics, no model | no customer is left alone for a test without the owner | "not enough data" |
| **W4.7** The measurements that decide. NEEDS INDEPENDENT DATA | 2.6 is ready and measures an older product | declaration → one run → saved → page | today: Rs 12,436 a set less than simple rules, 24,020 more than nothing, 2 against 136 messages after a payment | compared with and without | a set is opened once; nothing is tuned on it | the results we have |
| **W4.8** Brief for the shop, and drafting. NEEDS BOUNDED PROTOTYPE | small; the counts exist | counts → sentences → check → page | useful without writing to any customer | words from numbers; choice among fixed texts | free text is never sent | counts without words |
| **W4.9** What recovery costs: annoyance and work. FEASIBLE NOW | counts exist in the saved runs | logs → counts → money page | our strength is few wrong messages; it must be counted like money | none | no weight turns annoyance into rupees without the owner | counts without minutes |
| **W4.10** Warning before authorised money goes back (optional). NEEDS BOUNDED PROTOTYPE | needs a shop with manual capture; the end of the window was never seen | authorised → clock → warning | only for shops that capture by hand | none; rules decide | we never capture | none |

## Phase 5: Razorpay and independent acceptance

| Package; class | Technical | Whole way | Worth | AI | Safety | If it does not work |
| --- | --- | --- | --- | --- | --- | --- |
| **W5.1** Finish the campaign on the frozen version. FEASIBLE NOW | running on the owner's computer | real failure → case → approval → payment → ledger → receipt | the first kept proof that it works with Razorpay | none | Test Mode keys, fixed limits; the clone is not updated | - |
| **W5.2** Rest of the same-order proof. FEASIBLE NOW | one try met HTTP 429 | order → failure → later looks | decides how much the original order can replace links | none | few calls with pauses | links stay as the second route |
| **W5.3** The current version at Razorpay. FEASIBLE AFTER DEPENDENCIES | tools exist; need new scenarios and limits; at most 30 links | the whole product with the real provider | a result for the version that we show | none | new approval; Test Mode only | the simulated journey, labelled |
| **W5.4** Twenty purchases. FEASIBLE AFTER DEPENDENCIES | small batch inside the limits of Test Mode | the same way, twenty times | shows that it is not one lucky case | none | limits written before | fewer, if the limit of calls says so |
| **W5.5** Written answers of Razorpay. NEEDS EXTERNAL PROVIDER CONFIRMATION | no public page names a final state | question → answer → rule or no change | most lost sales of the SIMULATION stand in this wait | none | the 24 hours stay (`DEC-309`): an earlier end is CURRENTLY UNSAFE | the original order and fast clear failures |
| **W5.6** Independent acceptance of money and safety. FEASIBLE AFTER DEPENDENCIES | the stories and the second calculation exist | - | our own tests share our own mistakes | none | findings go to A; V corrects nothing itself | - |

## Phase 6: The professional frontend

| Package; class | Technical | Whole way | Worth | AI | Safety | If it does not work |
| --- | --- | --- | --- | --- | --- | --- |
| **W6.1** Right words about money. FEASIBLE NOW | two components | ledger → page | the page tells today the wrong way for our best feature | none | words only, no number changes | - |
| **W6.2** Desk for people. FEASIBLE AFTER DEPENDENCIES | APIs for most items exist | notice → item → decision → effect | without it messages, stops and promises cannot be used | shown after the decision | an outdated item cannot be decided | - |
| **W6.3** Purchase page: the whole story. FEASIBLE AFTER DEPENDENCIES | data mostly exists | purchase → timeline | a person sees in one minute what happened | shown with its sources and its mode | masked contact data | - |
| **W6.4** Overview and money. FEASIBLE AFTER DEPENDENCIES | ledger exists; the split and disputes come from phase 1 | ledger → counts → page | the first page a shop looks at | none | simulated money never stands beside real | - |
| **W6.5** Insights and evidence. FEASIBLE AFTER DEPENDENCIES | APIs exist without pages | saved results → page | a judge can check us | its record is shown, good and bad | no number typed by hand | - |
| **W6.6** Controls and health. FEASIBLE AFTER DEPENDENCIES | 15 rules are typed in by hand today | setting → page → change → version | a shop must be able to stop and understand us | modes and budgets | dangerous changes ask twice | - |
| **W6.7** The customer's page. FEASIBLE AFTER DEPENDENCIES | page exists and is well tested | address → page → pay or answer | the only page a customer ever sees | none on the page | nothing personal is shown; one answer for every wrong address | - |
| **W6.8** Receipts that anybody can check. FEASIBLE AFTER DEPENDENCIES | the backend is built | receipt → public page → valid or changed | rare among such products, and easy to show | none | ID alone shows no data of a shop | - |
| **W6.9** Demonstration: two futures, guided run, replay. FEASIBLE AFTER DEPENDENCIES | two futures and replay have an API | saved run → page | a judge understands it in five minutes | one part with a real model, if its gates passed, else the saved answer, labelled | labels on every part | - |
| **W6.10** Every size, every state, for everybody. FEASIBLE AFTER DEPENDENCIES | 390 pixels tested today | - | looks and works like a finished product | none | - | - |

## Phase 7: Shops, host, operation

| Package; class | Technical | Whole way | Worth | AI | Safety | If it does not work |
| --- | --- | --- | --- | --- | --- | --- |
| **W7.1** Clean data and traces. FEASIBLE NOW | table change by A (M-7), the rest in new files | event → all workers → log | needed for real customers, and by law | none | amounts and IDs stay, because the money check needs them | keep and say so |
| **W7.2** A safe public entry. FEASIBLE NOW | no limit on the API or the webhook today | - | without it nothing may be on the internet | none | a limit answers "try again", never "accepted" | no public host |
| **W7.3** Connect a shop, with a check. FEASIBLE NOW | parts exist as scripts | keys → check → first order → first result | hours of searching become one page | none | keys are never shown again | the written guide |
| **W7.4** Several shops. NEEDS ARCHITECTURAL CHANGE | touches most tables, so it is last in the chain of migrations. Data of two accounts is already kept apart in tests | sign up → keys → events → own data | needed for a product, not for one demonstration shop | none | needs a plan for keys first | one shop for each installation |
| **W7.5** The product on a host. FEASIBLE AFTER DEPENDENCIES | web, API, webhook entry, workers, PostgreSQL, Redis. Free plans sleep and have no workers | visitor → page → labelled demonstration | judges can try it | none beyond its gates | Test Mode keys only; `DEC-029` decided first | saved runs on a static host, live part from the owner's computer |
| **W7.6** A stranger and a clean computer. FEASIBLE AFTER DEPENDENCIES | CI starts it on Linux each time | clone → start → first recovery | if nobody can start it, nobody can judge it | none | no keys needed up to the first payment | CI, as today |
| **W7.7** Alarms and recovery of workers. FEASIBLE AFTER DEPENDENCIES | health and heartbeat exist, nobody is told | fault → alarm → person → runbook | a shop hears of a fault before its customers do | none | an alarm changes nothing by itself | the health page |

## Phase 8: Final acceptance, demonstration, release

| Package; class | Technical | Whole way | Worth | AI | Safety | If it does not work |
| --- | --- | --- | --- | --- | --- | --- |
| **W8.1** Everything together on one commit. FEASIBLE AFTER DEPENDENCIES | the tests exist for parts | the sixteen journeys of the report | one truth about what is finished | both ways | all 31 invariants | - |
| **W8.2** Documents for outsiders. FEASIBLE AFTER DEPENDENCIES | the architecture still describes an AI planner that is not in use | - | the first thing a judge or an employer reads | described as it is, with its failed tests | no secret, no customer | - |
| **W8.3** Video, pitch and portfolio. FEASIBLE AFTER DEPENDENCIES | - | - | shows what the project can do | one real answer with its check, or the saved one, labelled | no real customer | - |
| **W8.4** Release gate. FEASIBLE AFTER DEPENDENCIES | - | - | finished means the same for everybody | reported as measured | no open defect about money or stop | - |
| **W8.5** Submission. INSUFFICIENT EVIDENCE | no official deadline was found; one second-hand page names September 2026 | - | a finished product keeps its worth without a contest | none | independent of technical completion | portfolio |

## Where AI is used, and where not

| Use | Why rules are not enough | How it is measured | Without it |
| --- | --- | --- | --- |
| read what a customer writes (W3.2, W3.3) | people write in many ways; rules understood 9 of 40, one model call 31 of 40 (REAL MODEL, our own messages) | messages of other people; one missed stop that lets contact go on fails | rules, then a person |
| explain several conflicting records (W3.4) | rules list facts, a person must join them | right decisions and minutes, with and without the brief | list of facts |
| cause of repeated, unclear failures (W3.5) | the table leaves some cases open | independent cases; at least 10 points better than the table, or not used | the table |
| turn a wish into facts for the next step (W4.5) | "salary on the 5th, UPI does not work" | EFF-03, EFF-07, unchanged | fixed choices on the page |
| three sentences for the shop, choice of an approved text (W4.8) | reading many counts takes time | planted faults found, no false warning | counts |

**No AI** for: whether money came, who may be contacted, amounts, approvals, limits, expected value, control group.
