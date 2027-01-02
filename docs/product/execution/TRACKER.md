# Execution tracker

**The one place for the state of each package.** Plan: [`../MASTER-ROADMAP.md`](../MASTER-ROADMAP.md), "Phases 0 to 8". Everybody reads this file first, right after `AGENTS.md`. **Nothing of it starts before the owner has merged the plan.** The states below are those of the day of the merge; `main` was at `8a3038a` when they were written.

**Who writes:** each session its own rows, in the pull request that changes them (OD-2). One package is one row, so two sessions rarely meet. The requirement status in the matrix is written by A.

## What can begin on the day of the merge

| Session | Whole package | First part of a package that otherwise waits |
| --- | --- | --- |
| **A** | W0.3, W1.10 | - |
| **B** | W3.1, W3.7 | W3.2: T-197 with its new comparison, before new messages are read; then the sheets for the writers; W3.4: the form of the brief and the check of its sources, with saved answers |
| **C** | W1.7, W4.1, W4.2 | - |
| **D** | W2.7, W2.10 | W2.1: the contract for M-2a (part of W0.3), then rules and tests against a stand-in |
| **Local** | W5.1 | - |
| **owner** | - | W5.5: the question; W8.5: the question |
| **F, I** | nothing: they open in wave 2 | - |
| **V** | nothing: called for each reading | - |

## The words

| State | Means |
| --- | --- |
| ready | everything under "Needs" is merged, no word of the owner is missing for the whole, the session is open: **it can start now** |
| ready in part | the named first part can start now; the rest waits for what stands under "Waits for" |
| waiting | for another package, for the session to open, for the owner, or for somebody outside. "Waits for" says which |
| running, in review, merged | work is open, its pull request waits for the owner, it is on `main` |
| accepted | every acceptance of its row is shown, on `main` |
| settled | everything possible is done; the rest waits for somebody outside, with the reason and the owner's word |

A package goes through eight steps. **Each is its own column, and none stands in for another.**

| Column | Question | Words |
| --- | --- | --- |
| Designed | is there a contract or specification? | none, part, yes |
| Built | is the code there? | none, part, built |
| Joined | does it work with the rest, from its first event on? | none, part, joined |
| Tested | the strongest kind so far | none, TEST (Razorpay, mail and AI are stand-ins), SIMULATION, REAL MODEL, TEST MODE. A failed real test stands in the evidence index |
| End to end | was the whole way of this package seen, through real processes, **and** at the real provider where one belongs to it? | no, stand-in, yes |
| Active | is it on for a shop by default? | off, on, refused, locked |
| Independent | judged by somebody, or by data, that is not ours? | open, done |
| Production | served a real customer safely? | no, yes |

**What counts as delivered:** Joined, Tested, End to end "yes", and Active as the plan wants it. A specification, a function that is switched off, a test with stand-ins only, or a reading in shadow is **not** a delivered feature, however good it is. `VERIFIED` in the matrix with the word TEST says that the rule is right in tests, not that a shop has the feature. **Today no open package is seen end to end, and nothing is production-ready.**

## Phase 0: Roadmap baseline and owner decisions

| Package | Session | State | Waits for | Needs | Own yes | Designed | Built | Joined | Tested | End to end | Active | Independent | Production | Branch or pull request; commit |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **W0.1** The plan is reviewed and merged | O | in review | owner: reads and merges | - | OD-1, OD-2 | yes | built | n/a | n/a | n/a | n/a | open | n/a | [88](https://github.com/dhanushgowdars/ReclaimRail/pull/88) |
| **W0.2** Open work is joined | A | in review | the merge of this plan, which holds the lines of A about 87; then a green run on `main` | - | - | yes | built | part | TEST | n/a | off | open | no | [87](https://github.com/dhanushgowdars/ReclaimRail/pull/87) merged, `8a3038a`; its lines in the documents: [88](https://github.com/dhanushgowdars/ReclaimRail/pull/88) |
| **W0.3** Contract window | A | ready | nothing | W0.1 | - | none | none | none | none | n/a | n/a | open | no | - |

## Phase 1: Money, backend, safety, reliability

| Package | Session | State | Waits for | Needs | Own yes | Designed | Built | Joined | Tested | End to end | Active | Independent | Production | Branch or pull request; commit |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **W1.1** Disputes after a successful recovery | A | waiting | packages: W0.3; owner, for a part: OD-6 | W0.3 | OD-6 | none | none | none | none | no | n/a | open | no | - |
| **W1.2** Refunds to the end | A | waiting | packages: W1.1; owner, for a part: OD-5 | W1.1 | OD-5 | part | part | joined | TEST | no | on | open | no | - |
| **W1.3** Result and receipt for the shop on every route | A | waiting | packages: W1.1 | W1.1 | - | part | part | part | TEST | no | off | open | no | - |
| **W1.4** Replay of a dead event by an operator | A | waiting | packages: W1.5 | W1.5 | - | yes | built | none | TEST | no | n/a | open | no | - |
| **W1.5** Operators with a name, and a record of security events | A | waiting | packages: W0.3 | W0.3 | - | part | part | part | TEST | no | on | open | no | - |
| **W1.6** Abandoned checkout as its own kind of case | C | waiting | packages: W1.1; owner, for a part: OD-17 | W1.1 | OD-17 | part | part | part | TEST | no | off | open | no | - |
| **W1.7** Guard for other agents: an honest no | C | ready | owner, for a part: OD-16 | W0.1 | OD-16 | yes | built | joined | SIMULATION | no | off | open | no | - |
| **W1.8** Limits with versions and history | A | waiting | packages: W1.5 | W1.5 | - | part | part | part | TEST | no | on | open | no | - |
| **W1.9** One queue for everything that waits for a person | A | waiting | packages: W1.1, W1.5 | W1.1, W1.5 | - | part | part | part | TEST | no | on | open | no | - |
| **W1.10** Open backend defects | A | ready | nothing | W0.1 | - | part | part | joined | TEST | no | on | open | no | - |

## Phase 2: Messages and the customer

| Package | Session | State | Waits for | Needs | Own yes | Designed | Built | Joined | Tested | End to end | Active | Independent | Production | Branch or pull request; commit |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **W2.1** Life of a message: states from the sender | D | ready in part | packages: W0.3 | W0.3 | - | part | part | part | TEST | no | off | open | no | - |
| **W2.2** Real e-mail, and the right words in every text | D | waiting | packages: W2.1; owner, for a part: OD-11 | W2.1 | OD-11 | part | part | part | TEST | no | off | open | no | - |
| **W2.3** SMS | D | waiting | packages: W2.1; owner, for a part: OD-12; outside: a registered SMS sender, for real sending | W2.1 | OD-12 | part | part | none | none | no | off | open | no | - |
| **W2.4** One record of everything said about a purchase | D | waiting | packages: W2.1 | W2.1 | - | part | part | none | none | no | n/a | open | no | - |
| **W2.5** What a customer prefers | D | waiting | packages: W2.4, W2.6 | W2.4, W2.6 | - | part | part | none | TEST | no | off | open | no | - |
| **W2.6** The customer can answer | D | waiting | packages: W2.1, W0.3 | W2.1, W0.3 | - | part | part | none | none | no | off | open | no | - |
| **W2.7** STOP without gaps | D | ready | nothing | W0.1 | - | yes | part | joined | TEST | no | off | open | no | - |
| **W2.8** Desk for messages: one question, one answer | D | waiting | packages: W1.9 | W1.9, W0.2 | - | part | part | part | TEST | no | off | open | no | - |
| **W2.9** Promise to pay, whole way | D | waiting | packages: W2.6, W2.8; owner, for a part: OD-9; outside: messages of people, for the customer's own words | W2.6, W2.8 | OD-9 | yes | built | part | TEST | no | off | open | no | - |
| **W2.10** Approved texts in three languages | D | ready | owner, for a part: OD-11 | W0.1 | OD-11 | part | part | part | TEST | no | on | open | no | - |
| **W2.11** A message during the 24 hours that asks for nothing | D | waiting | packages: W2.10; owner, for a part: OD-18 | W2.10 | OD-18 | none | none | none | none | no | off | open | no | - |
| **W2.12** Precautionary pause, apart from shadow | D | waiting | packages: W2.7, W0.3; owner: OD-8 | W2.7, W0.3 | OD-8 | yes | part | part | TEST | no | off | open | no | - |

## Phase 3: AI that reads, investigates and explains

| Package | Session | State | Waits for | Needs | Own yes | Designed | Built | Joined | Tested | End to end | Active | Independent | Production | Branch or pull request; commit |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **W3.1** One gate, one setup and one watch for all AI | B | ready | owner, for a part: OD-10 | W0.2 | OD-10 | part | part | part | TEST | no | off | open | no | - |
| **W3.2** Independent test of the reader, rules first | B | ready in part | owner, for a part: OD-9, OD-10; outside: people who write and label messages | W0.2 | OD-9, OD-10 | yes | built | n/a | REAL MODEL | no | off | open | no | - |
| **W3.3** Reader in real use: shadow, then assist | B | waiting | packages: W3.2, W2.7, W2.8, W6.2; owner: OD-10 | W3.2, W2.7, W2.8, W6.2 | OD-10 | yes | built | joined | TEST | no | off | open | no | - |
| **W3.4** Investigation: code gathers, AI explains, code checks | B | ready in part | packages: W3.1; owner, for a part: OD-10 | W3.1 | OD-10 | part | part | part | REAL MODEL | no | off | open | no | - |
| **W3.5** Diagnosis that changes a step | B | waiting | packages: W5.1, W4.2; owner, for a part: OD-9; outside: cases by another author | W5.1, W4.2 | OD-9 | yes | built | part | TEST | no | off | open | no | - |
| **W3.6** Explanations and confidence a shop can read | B | waiting | packages: W3.1 | W3.1 | - | part | part | part | TEST | no | on | open | no | - |
| **W3.7** Attacks on the AI parts | B | ready | nothing | W0.1 | - | part | part | joined | TEST | no | off | open | no | - |

## Phase 4: Strategy, outages, effect

| Package | Session | State | Waits for | Needs | Own yes | Designed | Built | Joined | Tested | End to end | Active | Independent | Production | Branch or pull request; commit |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **W4.1** Every saved result in one file | C | ready | nothing | W0.1 | - | part | part | none | none | no | n/a | open | no | - |
| **W4.2** Outages: seen, explained, used | C | ready | owner, for a part: OD-23, OD-13 | W0.1 | OD-23, OD-13 | yes | built | part | TEST | no | off | open | no | - |
| **W4.3** More steps that can really be carried out | A | waiting | packages: W1.3; owner, for a part: OD-13, OD-16 | W1.3 | OD-13, OD-16 | part | part | part | TEST | no | off | open | no | - |
| **W4.4** The fixed table that chooses the step | C | waiting | packages: W4.3, W3.5; owner: OD-16 | W4.3, W3.5 | OD-16 | yes | none | none | none | no | off | open | no | - |
| **W4.5** Strategist on top of the table | B | waiting | packages: W4.4, W3.3; owner: OD-10, OD-16 | W4.4, W3.3 | OD-10, OD-16 | yes | built | part | TEST | no | off | open | no | - |
| **W4.6** Expected value, control group, learning | C | waiting | packages: W2.1, W4.4; owner, for a part: OD-21; outside: real customers, for a real effect | W2.1, W4.4 | OD-21 | yes | built | part | SIMULATION | no | off | open | no | - |
| **W4.7** The measurements that decide | C | waiting | packages: W4.4; owner: OD-15, OD-16 | W4.4 | OD-15, OD-16 | part | built | n/a | SIMULATION | no | locked | open | no | - |
| **W4.8** Brief for the shop, and drafting | B | waiting | packages: W3.5, W2.10, W4.2; owner: OD-24 | W3.5, W2.10, W4.2 | OD-24, OD-10 | none | none | none | none | no | off | open | no | - |
| **W4.9** What recovery costs: annoyance and work | C | waiting | packages: W4.1 | W4.1 | - | part | part | none | SIMULATION | no | n/a | open | no | - |
| **W4.10** Warning before authorised money goes back (optional) | A | waiting | packages: W5.2; owner: OD-13 | W5.2 | OD-13 | none | none | none | none | no | off | open | no | - |

## Phase 5: Razorpay and independent acceptance

| Package | Session | State | Waits for | Needs | Own yes | Designed | Built | Joined | Tested | End to end | Active | Independent | Production | Branch or pull request; commit |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **W5.1** Finish the campaign on the frozen version | L | running | outside: handoff from the owner's computer; the recovery of Rs 499 is reported, not checked | - | - | yes | built | part | TEST-MODE | no | n/a | open | no | owner's clone at `7d96f44` |
| **W5.2** Rest of the same-order proof | L | waiting | packages: W5.1; owner: OD-13 | W5.1 | OD-13 | yes | part | n/a | TEST-MODE | no | n/a | open | no | - |
| **W5.3** The current version at Razorpay | L | waiting | packages: W5.1, W1.1, W1.2, W1.3, W1.10; owner: OD-13 | W5.1, W1.1, W1.2, W1.3, W1.10 | OD-13 | part | part | none | none | no | n/a | open | no | - |
| **W5.4** Twenty purchases | L | waiting | packages: W5.3; owner: OD-13 | W5.3 | OD-13 | none | none | none | none | no | n/a | open | no | - |
| **W5.5** Written answers of Razorpay | O | ready in part | owner, for a part: OD-14; outside: Razorpay | - | OD-14 | none | none | n/a | none | no | refused | open | no | - |
| **W5.6** Independent acceptance of money and safety | V | waiting | packages: W1.1, W1.2, W1.3, W2.6 | W1.1, W1.2, W1.3, W2.6 | - | part | part | joined | TEST | no | n/a | open | no | - |

## Phase 6: The professional frontend

| Package | Session | State | Waits for | Needs | Own yes | Designed | Built | Joined | Tested | End to end | Active | Independent | Production | Branch or pull request; commit |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **W6.1** Right words about money | F | waiting | session F opens after W1.5 and W1.9; owner: OD-4 | W0.1 | OD-4 | part | part | part | TEST | no | on | open | no | - |
| **W6.2** Desk for people | F | waiting | packages: W1.9, W2.8; session F opens after W1.5 and W1.9; owner: OD-4 | W1.9, W2.8 | OD-4, OD-11 | part | part | none | TEST | no | on | open | no | - |
| **W6.3** Purchase page: the whole story | F | waiting | packages: W1.1, W2.4, W3.6; session F opens after W1.5 and W1.9; owner, for a part: OD-26 | W1.1, W2.4, W3.6 | OD-26 | part | part | part | TEST | no | on | open | no | - |
| **W6.4** Overview and money | F | waiting | packages: W1.1, W1.2, W1.9; session F opens after W1.5 and W1.9; owner, for a part: OD-3 | W1.1, W1.2, W1.9 | OD-3 | part | part | part | TEST | no | on | open | no | - |
| **W6.5** Insights and evidence | F | waiting | packages: W4.1, W4.2; session F opens after W1.5 and W1.9; owner, for a part: OD-3 | W4.1, W4.2 | OD-3 | part | part | none | TEST | no | on | open | no | - |
| **W6.6** Controls and health | F | waiting | packages: W1.4, W1.8, W3.1; session F opens after W1.5 and W1.9; owner, for a part: OD-3 | W1.4, W1.8, W3.1 | OD-3 | part | part | part | TEST | no | on | open | no | - |
| **W6.7** The customer's page | F | waiting | packages: W2.6, W2.10; session F opens after W1.5 and W1.9 | W2.6, W2.10 | - | part | part | none | TEST | no | off | open | no | - |
| **W6.8** Receipts that anybody can check | F | waiting | packages: W1.3; session F opens after W1.5 and W1.9 | W1.3 | - | yes | built | none | TEST | no | on | open | no | - |
| **W6.9** Demonstration: two futures, guided run, replay | F | waiting | packages: W5.3, W4.1; session F opens after W1.5 and W1.9; owner, for a part: OD-3 | W5.3, W4.1 | OD-3 | part | part | none | TEST | no | on | open | no | - |
| **W6.10** Every size, every state, for everybody | F | waiting | packages: W6.2, W6.3, W6.4, W6.5, W6.6, W6.7, W6.8; session F opens after W1.5 and W1.9 | W6.2, W6.3, W6.4, W6.5, W6.6, W6.7, W6.8 | - | part | part | part | TEST | no | on | open | no | - |

## Phase 7: Shops, host, operation

| Package | Session | State | Waits for | Needs | Own yes | Designed | Built | Joined | Tested | End to end | Active | Independent | Production | Branch or pull request; commit |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **W7.1** Clean data and traces | I | waiting | packages: W0.3, W1.5; session I opens after W1.5; owner, for a part: OD-7 | W0.3, W1.5 | OD-7 | part | part | none | TEST | no | off | open | no | - |
| **W7.2** A safe public entry | I | waiting | packages: W1.5; session I opens after W1.5; owner, for a part: OD-20 | W1.5 | OD-20 | part | part | none | none | no | n/a | open | no | - |
| **W7.3** Connect a shop, with a check | A | waiting | packages: W1.3, W1.5 | W1.3, W1.5 | - | part | part | part | TEST | no | n/a | open | no | - |
| **W7.4** Several shops | A | waiting | packages: W7.3, W1.8; owner: OD-19 | W7.3, W1.8 | OD-19 | none | none | none | TEST | no | off | open | no | - |
| **W7.5** The product on a host | I | waiting | packages: W7.1, W7.2, W6.9; session I opens after W1.5; owner: OD-20 | W7.1, W7.2, W6.9 | OD-20 | none | none | none | none | no | off | open | no | - |
| **W7.6** A stranger and a clean computer | I | waiting | packages: W6.9, W7.3; session I opens after W1.5; owner, for a part: OD-22; outside: one person who never saw the project | W6.9, W7.3 | OD-22 | part | part | joined | TEST | no | n/a | open | no | - |
| **W7.7** Alarms and recovery of workers | I | waiting | packages: W1.9, W2.1; session I opens after W1.5; owner, for a part: OD-11 | W1.9, W2.1 | OD-11 | part | part | part | TEST | no | on | open | no | - |

## Phase 8: Final acceptance, demonstration, release

| Package | Session | State | Waits for | Needs | Own yes | Designed | Built | Joined | Tested | End to end | Active | Independent | Production | Branch or pull request; commit |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **W8.1** Everything together on one commit | A | waiting | packages: W1.4, W1.6, W1.7, W1.8, W2.2, W2.3, W2.7, W2.9, W2.5, W2.11, W2.12, W3.3, W3.4, W3.7, W4.5, W4.6, W4.8, W4.9, W5.2, W5.3, W5.4, W5.6, W6.1, W6.9, W6.10, W7.1, W7.2, W7.3, W7.4, W7.7 | W1.4, W1.6, W1.7, W1.8, W2.2, W2.3, W2.7, W2.9, W2.5, W2.11, W2.12, W3.3, W3.4, W3.7, W4.5, W4.6, W4.8, W4.9, W5.2, W5.3, W5.4, W5.6, W6.1, W6.9, W6.10, W7.1, W7.2, W7.3, W7.4, W7.7 | - | part | part | joined | TEST | no | n/a | open | no | - |
| **W8.2** Documents for outsiders | A | waiting | packages: W8.1 | W8.1 | - | part | part | n/a | none | no | n/a | open | n/a | - |
| **W8.3** Video, pitch and portfolio | O | waiting | packages: W6.9, W8.2 | W6.9, W8.2 | - | none | none | n/a | none | n/a | n/a | open | n/a | - |
| **W8.4** Release gate | V | waiting | packages: W8.1, W8.2, W7.5, W7.6, W4.7, W5.5; owner, for a part: OD-27 | W8.1, W8.2, W7.5, W7.6, W4.7, W5.5 | OD-27 | yes | none | n/a | none | no | n/a | open | no | - |
| **W8.5** Submission | O | ready in part | owner, for a part: OD-14; outside: Razorpay: are submissions open | - | OD-14 | none | none | n/a | none | n/a | n/a | open | n/a | - |

## Merged, accepted and settled

Empty. A row here names the package, pull request, commit, CI run and the entry in `ENGINEERING-EVIDENCE.md`, or the reason and the owner's word for "settled".
