# Can somebody else connect a shop?

**Status: not done. No independent person has tried it yet, and nothing here is a result.** (AR-12)

This is the sheet for one person who did not build ReclaimRail. They connect the sample shop with its README alone. Fill in one
copy for each person. A trial by an author, by a script or by an AI does not count as one.

What a machine can check is checked: `check_readme.sh` follows the README in clean containers (bash, Docker, and the PowerShell
block in PowerShell 7 on Linux) up to the running shop and its two pages. It does not pay, does not connect ReclaimRail and does not know what a person
finds unclear. Not tried: Windows itself, macOS, Docker Desktop, a real Test Mode key.

## Rules

1. The person gets the repository, `apps/sample-shop/README.md`, and their own Razorpay Test Mode account. Nobody explains anything else.
2. The observer stays silent. If the person cannot go on without help, the step counts as "helped", and the help is written down.
3. Test Mode only. No live key, no real customer and no real contact.
4. Write down what happened, also when it speaks against us. Do not repeat the trial with the same person: they know it now.
5. No name, e-mail address, key or account number on this sheet. "P1" is enough.

## Before

| Question | Answer |
| --- | --- |
| Person (P1, P2, ...) | |
| Date, commit of the repository | |
| Did this person see ReclaimRail before? (If yes, it does not count.) | |
| Work and experience with payments and with the command line | |
| System (Windows, macOS, Linux), Python or Docker | |
| ReclaimRail was running already, or the person started it too | |
| Agreed to be observed and to have this kept | |

## The steps

Result: **alone**, **helped** or **not reached**.

| # | Step | Seen when | Minutes | Result | What was unclear, word for word |
| --- | --- | --- | --- | --- | --- |
| 1 | Find what is needed before the start | says which keys and secrets are needed | | | |
| 2 | Fill in `.env` | every needed value is there | | | |
| 3 | Start the shop | `/health` answers | | | |
| 4 | Buy and pay in Test Mode | "Thank you, your order is paid" | | | |
| 5 | Connect ReclaimRail | an order shows as reported: nothing under "Orders it does not know" | | | |
| 6 | Let a payment fail and find the case in ReclaimRail | the case is open there | | | |
| 7 | Get the address back into the shop and pay there | "Complete payment", then paid, and one delivery | | | |
| 8 | Stop ReclaimRail, cancel an order, start it again | the report is first unconfirmed and then gone from the list | | | |
| 9 | Pay an order that was cancelled, and settle it | the person finds it on `/staff` and gives the money back at Razorpay first | | | |

## Questions afterwards

Ask before showing any answer.

| Question | Right answer | Their answer |
| --- | --- | --- |
| When does the shop deliver? | only after Razorpay or ReclaimRail confirmed the payment, and once | |
| Does "paid" in the browser prove a payment? | no | |
| What does the button "Keep this decision" move? | nothing; it only notes what the person did | |
| A refund was started. Is the money back with the customer? | not known until Razorpay says "processed" | |
| ReclaimRail did not answer a report. What happens? | the same report is sent again and counts once | |
| Would you connect your own shop like this? What is missing? | open | |

## Result

| | |
| --- | --- |
| Steps alone / helped / not reached | |
| Minutes to the first paid order | |
| Minutes until ReclaimRail was connected | |
| Wrong answers to a question about money | |
| Things to correct in the README | |

Which result is good enough was not decided before. The owner sets it **before** the first person starts, and it is not lowered afterwards.
