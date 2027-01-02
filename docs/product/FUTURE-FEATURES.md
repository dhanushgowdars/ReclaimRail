# Deferred and excluded features

Nothing here is authorized. Moving an item back needs an owner decision in
[`DECISIONS.md`](DECISIONS.md).

## Deferred

| Feature | Original ID | Why |
| --- | --- | --- |
| Rank actions by expected money recovered | F-19, P18-10 to P18-12 | there is no real payment data to calibrate it; an uncalibrated score could mislead. **Its feasibility check is active since 25 December 2026** (EFF-04, `DEC-182`); the feature comes back only if that says yes and the owner agrees |
| Chaos panel in the product | F-35 | crash tests give the same proof without a screen that can break the demo |
| Two-person approval | P19-09 | one approval tied to exact facts covers the demo; the second approver adds no new safety idea |
| Wait by failure reason ("bank not available" 10 hours) | F-05 | not proven in 2.5c; needs real late-success data |
| **Approve** the cases of one outage together | F-22 | changes how an approval is tied to facts, so the owner decides. Reading them together exists since 25 December 2026 (`DEC-161`) |
| Search recent orders for the same purchase number | F-05 | a second source. Stays disabled until Test Mode shows that the order list holds notes and new payments quickly. Never by receipt: Razorpay receipts are unique |
| Ask the shop whether the purchase is paid just before the first message | F-05 | an extra check; the shop can be equally late |
| "Resume this order": take the new payment on the original order | F-25 | a Test Mode feasibility check comes first (`DEC-085`); plan: [`STAGE-2.5D-PROPOSAL.md`](STAGE-2.5D-PROPOSAL.md), section 9. It may make double payments rarer; it does not remove every race |
| No wait after a declined card when Razorpay names who refused | F-05 | option C of 2.5d. Built and measured, off. Needs real Test Mode payloads that show how the field is filled |
| Retry a link request that never arrived; use another allowed channel after a refused message | F-24, F-16 | the first needs Test Mode proof; both save staff time |

## Deferred by the independent review

`DEC-188`. Acceptance is written when one of them comes back.

| Opportunity | ID | Why it waits |
| --- | --- | --- |
| Do-not-contact list: customers who pay without being asked | OP-08 | needs real results |
| B2B receivables chaser | OP-09 | named by Track 03, but other data and people. Promise-to-pay (AR-14) is the bridge |
| Subscription retries | OP-10 | mandate rules; Razorpay has its own agent |
| Hinglish voice | OP-11 | consent, cost and outside accounts |
| Second payment provider | OP-12 | only the interface is prepared. Until one works, say "designed for", never "works with" |

## Asked about again on 2 January 2027

Nothing in this file moved. The plan asks the owner about two of its items:

| Item | Question |
| --- | --- |
| Setup of a shop by itself; several shops | the owner named both as scope. The guided check for one shop is package W7.3. Several shops, without sign-in through Razorpay, wait for OD-19 |
| Ask the shop right before the first message; retry of a link that never arrived | stay here |

F-35, P19-09 and OP-08 to OP-12 stay deferred. Their strongest way back stands in part 8.25 of the [audit](research/roadmap-reconciliation-2027-01-02/RECLAIMRAIL-FULL-ROADMAP-RECONCILIATION.md).

## Moved back into active work

| Feature | Original ID | Moved |
| --- | --- | --- |
| Rank by expected money recovered | F-19, P18-10 to P18-12 | 25 December 2026, `DEC-188`; AR-04, still behind the check EFF-04 |
| Let other AI agents ask "is it safe to charge?" | AR-13 | 25 December 2026, `DEC-188`; M12. Built by B3 and A4, off |
| Take the new payment on the original order | F-25, AR-01 | 25 December 2026, `DEC-185`; built only if M1 works |
| Result to the shop; cancelled, sold out, new price | RR-13, AR-10 | 25 December 2026, `DEC-188`; M10 |
| Shops register every new order with us before checkout | F-05 | 24 December 2026, `DEC-125`; priority 1 in [`MASTER-ROADMAP.md`](MASTER-ROADMAP.md). It was deferred by `DEC-084` |

The rows about these features in the other tables of this file are kept as history.

## Proposed in the owner's register, not authorised

From [`PRODUCT-IMPROVEMENT-REGISTER.md`](PRODUCT-IMPROVEMENT-REGISTER.md), 25 December 2026. Come back to each at the step named in the roadmap, "Execution sequence".

| Proposal | Original ID | Why it waits |
| --- | --- | --- |
| Report the result back to the shop, so that it can deliver the goods | RR-13 | new scope: a signed message from us to a shop does not exist. Step 6 |
| The shop says that a purchase is cancelled, sold out or has a new price | RR-13 | new scope. Step 6 |
| Setup of a shop by itself, listing at Razorpay, more payment providers | RR-13, RR-17 | after the hackathon |
| More pages than the five of Stage 4 | RR-16 | decided when Stage 4 is planned |

A message during the wait, an early end of the wait and the original order are **not** here: they stay active requirements (`DEC-167`).

## Excluded

| Feature | Why |
| --- | --- |
| Voice calls and WhatsApp | need outside approvals and accounts; other entries already have voice |
| Several AI agents working together | harder to trust and explain than one checked AI call |
| A model that predicts who will pay | no real payment data to train it on |
| Subscriptions and business invoices | separate problems that weaken the main idea |
| Automatic refunds | a double payment always goes to a person |

## Deferred by the final specification

27 December 2026, `DEC-198`. None is dropped.

| Item | ID | Comes back when |
| --- | --- | --- |
| Early opening and fewer approvals outside Test Mode | AR-06, AR-07 | Razorpay has answered in writing and the owner changes rule 30 |
| Larger commercial simulation | AR-05, T-35 | a rule for "better" and the owner's approval. The specification advises against it |
| Third pilot of the investigator, more layers of proof for receipts | EFF-02, T-13 | a new reason |
| Handing the intent to the shop's WhatsApp tool | AR-10 | the sample shop works |
| Several shops with sign-in through Razorpay | F-49 | one shop works from end to end and Razorpay gives partner access |
| General recovery switched on for every shop | T-40 | a failed payment on our own link was seen in Test Mode |
| Removing Gemini and Mistral code | `DEC-208` | a replacement is verified |

## Proposed by the audit of A4, not approved

28 December 2026, `DEC-245`. Source: [the report](research/a4-audit-2026-12-28/AXIOMPAY-AUDIT-RECLAIMRAIL-2026-12-28.md), sections 6 to 8. What was taken stands in the roadmap (A4.1, B4, final backend acceptance).

| Item | In the report; rows | Why it waits |
| --- | --- | --- |
| The tool for planted faults as a study that can be started by hand | A-2, second half; F-34 | only the seven tests are approved. The script is kept as it was |
| Compare our simulated Razorpay with the saved Test Mode answers | A-6; AR-12 | proposed before the Test Mode run |
| Search for secrets in CI | A-7 | own small approval |
| "Right in all repeats" for runs with a model | A-8; F-31, F-36 | needs a budget and a new plan; the frozen pilot stays |
| A page about the health of the checks | report, section 2 | part of the evidence page, M13 |
| A reusable library for payment truth | report, section 8 | only when a second project uses it |

**Excluded, as before:** refunds made by us, recovery through Razorpay's own MCP server, more currencies, a model as judge, paid benchmarks, a separate product.
