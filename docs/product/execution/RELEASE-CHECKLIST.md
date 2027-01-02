# Checklist for the release

Read once, on one commit, by somebody who wrote little of it (W8.4). Each line gets a link to its evidence, or "open" with the reason and the owner's word (OD-27). **Nothing is ticked today.**

## Money and safety
- [ ] All 31 invariants: each has a test that fails when the rule is taken out
- [ ] One purchase, one credit, in all journeys and random stories, with disputes and refunds
- [ ] Ledger, result to the shop, receipt and second calculation agree
- [ ] A stop, a payment, a dispute each end contact at once; an unclear failure waits 24 hours and goes to a person
- [ ] No open defect about money, contact after a stop, or another shop's data
- [ ] Each approval names a proven person and the facts they saw

## Function
- [ ] Every row of the matrix is `VERIFIED`, or open with its reason; the 17 features each have a journey that works
- [ ] Every package is accepted, or settled with its reason and the owner's word; none is missing (`check_plan.py`)
- [ ] No feature is called delivered because it is specified, switched off, tested with stand-ins only, or in shadow
- [ ] Every function has a page, or a written reason why not
- [ ] With all AI off everything passes and recovery works
- [ ] Each AI part: gate, result, cost, fallback; parts that did not pass are off, and said so

## Razorpay
- [ ] W5.3 on this commit, or on one whose difference was checked and written down
- [ ] Twenty purchases, no second capture
- [ ] What Test Mode cannot show is named: late success, won dispute, failed refund

## Effect
- [ ] The saved comparison with simple rules is shown, with its loss and its strengths
- [ ] No number about income without its kind and its range
- [ ] Stage 2.6: run as locked, or "not run"

## Operation and security
- [ ] Restore from a backup done; alarms caused once on purpose
- [ ] Limits for callers, headers, scan of packages and images, search for secrets
- [ ] Contact data leaves raw events after the period; none in logs
- [ ] Upgrade of an old database with data
- [ ] Switches: everything that acts outside is off by default
- [ ] `DEC-029` decided again for the host

## For others
- [ ] A stranger started it on a clean computer, Windows and Linux
- [ ] README, architecture, threat model, limits, licence, contact for security
- [ ] Every page: 390, 1024, 1440, 1920 pixels, keyboard, contrast, all states, pictures read
- [ ] Demonstration in six parts, each with its label; video of five minutes
- [ ] No key, no real customer, no private payload in repository, history of this release, pictures or video

## Submission, separate from the above
- [ ] Submissions are open, with source and date
- [ ] Form, links and files checked from a browser without login
