# Execution tracker

**The one place for the state of each package.** Plan: [`../MASTER-ROADMAP.md`](../MASTER-ROADMAP.md), "Phases 0 to 8". Everybody reads this file first, right after `AGENTS.md`. Proposed until merged; state of 2 January 2027, `main` at `c81ea4a`.

**Who writes:** each session its own rows, in the pull request that changes them (OD-2). One package is one row, so two sessions rarely meet. The requirement status in the matrix is written by A.

| Column | Words |
| --- | --- |
| Built | none, part, built |
| Joined | none, part, joined: it works with the rest of the product |
| Checked | none, TEST, SIMULATION, REAL MODEL, TEST-MODE: the strongest kind so far; a failed real test is named in the evidence index |
| Active | off, on, refused, locked, n/a |
| Independent | open, done: somebody who did not write it, or independent data |
| Production | no, yes. **"Yes" for none of them today:** no real customer was ever served |
| State | waiting, ready, running, in review, merged, accepted |

"Ready" means that it may start as soon as the plan is approved. "Own yes" names the decision in [`OWNER-DECISIONS.md`](OWNER-DECISIONS.md) that is needed for a part or for all of it.

## Phase 0: Roadmap baseline and owner decisions

| Package | Session | State | Built | Joined | Checked | Active | Independent | Production | Needs | Own yes | Branch or pull request; commit | Blocked by | Next |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **W0.1** The plan is reviewed and merged | O | in review | built | n/a | n/a | n/a | open | n/a | - | OD-1, OD-2 | [88](https://github.com/dhanushgowdars/ReclaimRail/pull/88) | - | owner reads |
| **W0.2** Open work is joined | A | running | built | part | TEST | off | open | no | - | - | [87](https://github.com/dhanushgowdars/ReclaimRail/pull/87), `3df47f9`, ready, CI passed; `claude/awesome-brown-yuuv8k`, `bbef3be` | - | owner merges 87, then A writes its lines |
| **W0.3** Contract window | A | ready | none | none | none | n/a | open | no | W0.1 | - | - | - | start |

## Phase 1: Money, backend, safety, reliability

| Package | Session | State | Built | Joined | Checked | Active | Independent | Production | Needs | Own yes | Branch or pull request; commit | Blocked by | Next |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **W1.1** Disputes after a successful recovery | A | ready | none | none | none | n/a | open | no | W0.3 | OD-6 | - | - | start |
| **W1.2** Refunds to the end | A | waiting | part | joined | TEST | on | open | no | W1.1 | OD-5 | - | - | wait for "Needs" |
| **W1.3** Result and receipt for the shop on every route | A | waiting | part | part | TEST | off | open | no | W1.1 | - | - | - | wait for "Needs" |
| **W1.4** Replay of a dead event by an operator | A | waiting | built | none | TEST | n/a | open | no | W1.5 | - | - | - | wait for "Needs" |
| **W1.5** Operators with a name, and a record of security events | A | ready | part | part | TEST | on | open | no | W0.3 | - | - | - | start |
| **W1.6** Abandoned checkout as its own kind of case | C | waiting | part | part | TEST | off | open | no | W1.1 | OD-17 | - | - | wait for "Needs" |
| **W1.7** Guard for other agents: an honest no | C | ready | built | joined | SIMULATION | off | open | no | W0.3 | OD-16 | - | - | start |
| **W1.8** Limits with versions and history | A | waiting | part | part | TEST | on | open | no | W1.5 | - | - | - | wait for "Needs" |
| **W1.9** One queue for everything that waits for a person | A | waiting | part | part | TEST | on | open | no | W1.1, W1.5 | - | - | - | wait for "Needs" |
| **W1.10** Open backend defects | A | ready | part | joined | TEST | on | open | no | - | - | - | - | start |

## Phase 2: Messages and the customer

| Package | Session | State | Built | Joined | Checked | Active | Independent | Production | Needs | Own yes | Branch or pull request; commit | Blocked by | Next |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **W2.1** Life of a message: states from the sender | D | ready | part | part | TEST | off | open | no | W0.3 | - | - | - | start |
| **W2.2** Real e-mail, and the right words in every text | D | waiting | part | part | TEST | off | open | no | W2.1 | OD-11 | - | - | wait for "Needs" |
| **W2.3** SMS | D | waiting | part | none | none | off | open | no | W2.1 | OD-12 | - | - | wait for "Needs" |
| **W2.4** One record of everything said about a purchase | D | waiting | part | none | none | n/a | open | no | W2.1 | - | - | - | wait for "Needs" |
| **W2.5** What a customer prefers | D | waiting | part | none | TEST | off | open | no | W2.4, W2.6 | - | - | - | wait for "Needs" |
| **W2.6** The customer can answer | D | waiting | part | none | none | off | open | no | W2.1, W0.3 | - | - | - | wait for "Needs" |
| **W2.7** STOP without gaps | D | ready | part | joined | TEST | off | open | no | W0.2, W0.3 | OD-8 | - | - | start |
| **W2.8** Desk for messages: one question, one answer | D | waiting | part | part | TEST | off | open | no | W1.9, W0.2 | - | - | - | wait for "Needs" |
| **W2.9** Promise to pay, whole way | D | waiting | built | part | TEST | off | open | no | W2.6, W2.8 | OD-9 | - | - | wait for "Needs" |
| **W2.10** Approved texts in three languages | D | ready | part | part | TEST | on | open | no | W0.3 | OD-11 | - | - | start |
| **W2.11** A message during the 24 hours that asks for nothing | D | waiting | none | none | none | off | open | no | W2.10 | OD-18 | - | - | wait for "Needs" |

## Phase 3: AI that reads, investigates and explains

| Package | Session | State | Built | Joined | Checked | Active | Independent | Production | Needs | Own yes | Branch or pull request; commit | Blocked by | Next |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **W3.1** One gate, one setup and one watch for all AI | B | ready | part | part | TEST | off | open | no | W0.2 | OD-10 | - | - | start |
| **W3.2** Independent test of the reader, rules first | B | waiting | built | n/a | REAL MODEL | off | open | no | W3.1 | OD-9, OD-10 | - | people | wait for "Needs" |
| **W3.3** Reader in real use: shadow, then assist | B | waiting | built | joined | TEST | off | open | no | W3.2, W2.7, W2.8, W6.2 | OD-10 | - | - | wait for "Needs" |
| **W3.4** Investigation: code gathers, AI explains, code checks | B | waiting | part | part | REAL MODEL | off | open | no | W3.1 | OD-10 | - | - | wait for "Needs" |
| **W3.5** Diagnosis that changes a step | B | waiting | built | part | TEST | off | open | no | W5.1, W4.2 | OD-9 | - | - | wait for "Needs" |
| **W3.6** Explanations and confidence a shop can read | B | waiting | part | part | TEST | on | open | no | W3.5 | - | - | - | wait for "Needs" |
| **W3.7** Attacks on the AI parts | B | waiting | part | joined | TEST | off | open | no | W3.1 | - | - | - | wait for "Needs" |

## Phase 4: Strategy, outages, effect

| Package | Session | State | Built | Joined | Checked | Active | Independent | Production | Needs | Own yes | Branch or pull request; commit | Blocked by | Next |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **W4.1** Every saved result in one file | C | ready | part | none | none | n/a | open | no | - | - | - | - | start |
| **W4.2** Outages: seen, explained, used | C | ready | built | part | TEST | off | open | no | - | OD-23, OD-13 | - | - | start |
| **W4.3** More steps that can really be carried out | A | waiting | part | part | TEST | off | open | no | W1.3, W2.5 | OD-13, OD-16 | - | - | wait for "Needs" |
| **W4.4** The fixed table that chooses the step | C | waiting | none | none | none | off | open | no | W4.3, W3.5 | OD-16 | - | - | wait for "Needs" |
| **W4.5** Strategist on top of the table | B | waiting | built | part | TEST | off | open | no | W4.4, W3.3 | OD-10, OD-16 | - | - | wait for "Needs" |
| **W4.6** Expected value, control group, learning | C | waiting | built | part | SIMULATION | off | open | no | W2.1, W4.4 | OD-21 | - | - | wait for "Needs" |
| **W4.7** The measurements that decide | C | waiting | built | n/a | SIMULATION | locked | open | no | W4.4 | OD-15, OD-16 | - | locked | wait for "Needs" |
| **W4.8** Brief for the shop, and drafting | B | waiting | none | none | none | off | open | no | W3.5, W2.10, W4.2 | OD-24, OD-10 | - | - | wait for "Needs" |
| **W4.9** What recovery costs: annoyance and work | C | waiting | part | none | SIMULATION | n/a | open | no | W1.9 | - | - | - | wait for "Needs" |
| **W4.10** Warning before authorised money goes back (optional) | A | waiting | none | none | none | off | open | no | W5.2 | OD-13 | - | - | wait for "Needs" |

## Phase 5: Razorpay and independent acceptance

| Package | Session | State | Built | Joined | Checked | Active | Independent | Production | Needs | Own yes | Branch or pull request; commit | Blocked by | Next |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **W5.1** Finish the campaign on the frozen version | L | running | built | part | TEST-MODE | n/a | open | no | - | - | owner's clone at `7d96f44` | local handoff; one recovery of Rs 499 reported, not yet checked | finish and hand over |
| **W5.2** Rest of the same-order proof | L | waiting | part | n/a | TEST-MODE | n/a | open | no | W5.1 | OD-13 | - | - | wait for "Needs" |
| **W5.3** The current version at Razorpay | L | waiting | part | none | none | n/a | open | no | W5.1, W1.1, W1.2, W1.3, W1.10 | OD-13 | - | - | wait for "Needs" |
| **W5.4** Twenty purchases | L | waiting | none | none | none | n/a | open | no | W5.3 | OD-13 | - | - | wait for "Needs" |
| **W5.5** Written answers of Razorpay | O | ready | none | n/a | none | refused | open | no | - | OD-14 | - | nobody has asked yet | start |
| **W5.6** Independent acceptance of money and safety | V | waiting | part | joined | TEST | n/a | open | no | W1.1, W1.2, W1.3, W2.6 | - | - | - | wait for "Needs" |

## Phase 6: The professional frontend

| Package | Session | State | Built | Joined | Checked | Active | Independent | Production | Needs | Own yes | Branch or pull request; commit | Blocked by | Next |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **W6.1** Right words about money | F | ready | part | part | TEST | on | open | no | - | OD-4 | - | - | start |
| **W6.2** Desk for people | F | waiting | part | none | TEST | on | open | no | W1.9, W2.8 | OD-4, OD-11 | - | - | wait for "Needs" |
| **W6.3** Purchase page: the whole story | F | waiting | part | part | TEST | on | open | no | W1.1, W2.4, W3.6 | OD-26 | - | - | wait for "Needs" |
| **W6.4** Overview and money | F | waiting | part | part | TEST | on | open | no | W1.1, W1.9, W4.6 | OD-3 | - | - | wait for "Needs" |
| **W6.5** Insights and evidence | F | waiting | part | none | TEST | on | open | no | W4.1, W4.2 | OD-3 | - | - | wait for "Needs" |
| **W6.6** Controls and health | F | waiting | part | part | TEST | on | open | no | W1.4, W1.8, W3.1 | OD-3 | - | - | wait for "Needs" |
| **W6.7** The customer's page | F | waiting | part | none | TEST | off | open | no | W2.6, W2.10 | - | - | - | wait for "Needs" |
| **W6.8** Receipts that anybody can check | F | waiting | built | none | TEST | on | open | no | W1.3 | - | - | - | wait for "Needs" |
| **W6.9** Demonstration: two futures, guided run, replay | F | waiting | part | none | TEST | on | open | no | W5.3, W4.1 | OD-3 | - | - | wait for "Needs" |
| **W6.10** Every size, every state, for everybody | F | waiting | part | part | TEST | on | open | no | W6.2, W6.3, W6.4, W6.5, W6.6, W6.7, W6.8 | - | - | - | wait for "Needs" |

## Phase 7: Shops, host, operation

| Package | Session | State | Built | Joined | Checked | Active | Independent | Production | Needs | Own yes | Branch or pull request; commit | Blocked by | Next |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **W7.1** Clean data and traces | I | ready | part | none | TEST | off | open | no | W0.3 | OD-7 | - | - | start |
| **W7.2** A safe public entry | I | ready | part | none | none | n/a | open | no | - | OD-20 | - | - | start |
| **W7.3** Connect a shop, with a check | A | waiting | part | part | TEST | n/a | open | no | W1.3, W1.5 | - | - | - | wait for "Needs" |
| **W7.4** Several shops | A | waiting | none | none | TEST | off | open | no | W7.3, W1.8 | OD-19 | - | - | wait for "Needs" |
| **W7.5** The product on a host | I | waiting | none | none | none | off | open | no | W7.1, W7.2, W6.9 | OD-20 | - | - | wait for "Needs" |
| **W7.6** A stranger and a clean computer | I | waiting | part | joined | TEST | n/a | open | no | W6.9, W7.3 | OD-22 | - | - | wait for "Needs" |
| **W7.7** Alarms and recovery of workers | I | waiting | part | part | TEST | on | open | no | W1.9, W2.1 | OD-11 | - | - | wait for "Needs" |

## Phase 8: Final acceptance, demonstration, release

| Package | Session | State | Built | Joined | Checked | Active | Independent | Production | Needs | Own yes | Branch or pull request; commit | Blocked by | Next |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **W8.1** Everything together on one commit | A | waiting | part | joined | TEST | n/a | open | no | W5.3, W5.6, W6.10, W7.2 | - | - | - | wait for "Needs" |
| **W8.2** Documents for outsiders | A | waiting | part | n/a | none | n/a | open | n/a | W8.1 | - | - | - | wait for "Needs" |
| **W8.3** Video, pitch and portfolio | O | waiting | none | n/a | none | n/a | open | n/a | W6.9, W8.2 | - | - | - | wait for "Needs" |
| **W8.4** Release gate | V | waiting | none | n/a | none | n/a | open | no | W8.1, W8.2, W7.6 | OD-27 | - | - | wait for "Needs" |
| **W8.5** Submission | O | ready | none | n/a | none | n/a | open | n/a | - | OD-14 | - | nobody has asked yet | start |

## Merged and accepted

Empty. A row here names the package, pull request, commit, CI run and the entry in `ENGINEERING-EVIDENCE.md`.
