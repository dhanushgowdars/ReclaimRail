# Deferred and excluded features

Nothing here is authorized. Moving an item back needs an owner decision in
[`DECISIONS.md`](DECISIONS.md).

## Deferred

| Feature | Original ID | Why |
| --- | --- | --- |
| Rank actions by expected money recovered | F-19, P18-10 to P18-12 | there is no real payment data to calibrate it; an uncalibrated score could mislead |
| Chaos panel in the product | F-35 | crash tests give the same proof without a screen that can break the demo |
| Two-person approval | P19-09 | one approval tied to exact facts covers the demo; the second approver adds no new safety idea |
| Let other AI agents ask "is it safe to charge?" | none | a possible extra after Stage 6 |
| Wait by failure reason ("bank not available" 10 hours) | F-05 | not proven in 2.5c; needs real late-success data |
| Review all cases of one outage together | F-22 | saves staff time; changes how an approval is tied to facts, so the owner decides. The list of cases is in the decision report since 24 December 2026 |
| Search recent orders for the same purchase number | F-05 | a second source. Stays disabled until Test Mode shows that the order list holds notes and new payments quickly. Never by receipt: Razorpay receipts are unique |
| Ask the shop whether the purchase is paid just before the first message | F-05 | an extra check; the shop can be equally late |
| "Resume this order": take the new payment on the original order | F-25 | a Test Mode feasibility check comes first (`DEC-085`); plan: [`STAGE-2.5D-PROPOSAL.md`](STAGE-2.5D-PROPOSAL.md), section 9. It may make double payments rarer; it does not remove every race |
| No wait after a declined card when Razorpay names who refused | F-05 | option C of 2.5d. Built and measured, off. Needs real Test Mode payloads that show how the field is filled |
| Retry a link request that never arrived; use another allowed channel after a refused message | F-24, F-16 | the first needs Test Mode proof; both save staff time |

## Moved back into active work

| Feature | Original ID | Moved |
| --- | --- | --- |
| Shops register every new order with us before checkout | F-05 | 24 December 2026, `DEC-125`; priority 1 in [`MASTER-ROADMAP.md`](MASTER-ROADMAP.md). It was deferred by `DEC-084` |

"Resume this order" stays deferred as a feature. Its feasibility check is priority 7.

## Excluded

| Feature | Why |
| --- | --- |
| Voice calls and WhatsApp | need outside approvals and accounts; other entries already have voice |
| Several AI agents working together | harder to trust and explain than one checked AI call |
| A model that predicts who will pay | no real payment data to train it on |
| Subscriptions and business invoices | separate problems that weaken the main idea |
| Automatic refunds | a double payment always goes to a person |
