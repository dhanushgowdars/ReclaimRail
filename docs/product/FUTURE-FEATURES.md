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
| Review all cases of one outage together | F-22 | saves staff time; changes how an approval is tied to facts, so the owner decides |
| Ask the shop whether the purchase is paid just before the first message | F-05 | closes the gap of a new order whose webhook is late; needs a shop connection |
| Take the new payment on the original order | F-25 | Razorpay may then return a late payment itself; needs the shop's checkout and Test Mode |
| Retry a link request that never arrived; use another allowed channel after a refused message | F-24, F-16 | the first needs Test Mode proof; both save staff time |

## Excluded

| Feature | Why |
| --- | --- |
| Voice calls and WhatsApp | need outside approvals and accounts; other entries already have voice |
| Several AI agents working together | harder to trust and explain than one checked AI call |
| A model that predicts who will pay | no real payment data to train it on |
| Subscriptions and business invoices | separate problems that weaken the main idea |
| Automatic refunds | a double payment always goes to a person |
