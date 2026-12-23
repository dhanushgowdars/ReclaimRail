# Recovery investigation, Stage 2.5c

23 December 2026. Simulation on development purchases, with assumed customer behaviour. Not the
final result and not income. Final and after-AI purchases were not opened. No provider was called.

**Recommendation, accepted by the owner as the retained baseline: keep the 24-hour wait and one reminder.** No other waiting time passed the rules
that were fixed before the runs. Rebuild every number with
`python -m app.simulation.resumable check timing` and `check diagnosis`.

Two groups of purchases are used: **old** (640, seen before; for explanations) and **new**
(1,200, `timing-2026-12-01` to `-10`, played once under declared rules).

## 1. The two double payments

Minutes on the simulation clock. Both replays equal the saved runs exactly
(`scripts/explain_simulated_purchase.py`).

| | A: `development-2026-12-1`, purchase 55, Rs 2,500, UPI | B: `development-2026-12-4`, purchase 70, Rs 293, card |
| --- | --- | --- |
| Original payment fails | 893.72, `payment_declined` | 139.36, `payment_failed` |
| Webhook "failed"; Razorpay read also says failed | 893.79 | 139.83 |
| Rules allow; link made; one SMS | 894.84 | 140.88 |
| Customer pays the link | 896.61 | 142.41 |
| Case recovered; reminder skipped because paid | 896.86; 897.91 | soon after |
| Order read again and again | always "failed" | always "failed" |
| Original payment succeeds after all | 1175.18, 281 minutes after it failed | 470.89, 331.5 minutes |
| Flagged as a possible double payment | 1175.25 | 471.31 |
| A person returns the original payment | 1220.00 | 540.00 |

No cancellation was tried. The links had been paid hours before, so there was nothing to cancel.

Two different questions:

- **After the link was paid** nothing could stop the second payment.
- **Before that** two decisions could have. Waiting about 332 minutes after *every* clear failure
  avoids both (Rs 2,793) and loses 27 of 84 link sales (about Rs 48,200). Taking the new payment on
  the *original order* could let Razorpay return the late one itself. That needs the shop's
  checkout and Test Mode proof. Nothing visible at the time set these two apart from other clear
  failures.

Classification: external timing race that today's rules accept for clear failures (assumed 1%).
Not a simulator or attribution error: the ledger claimed nothing while both payments stood, then
one recovery. **One product defect was found:** the case history never mentioned the second
payment or its return. Fixed: `purchase.double_payment_found` and `purchase.double_payment_returned`.

### Same order or different orders?

| Kind of evidence | What it says |
| --- | --- |
| Our code | a link request never names the original order; the link's own order id is stored if Razorpay sends one |
| Razorpay documentation, read through search summaries only | late or repeated payments on an *already paid order* are returned automatically |
| Conclusion, not proven | with separate orders, paying the link leaves the original order unpaid, so this protection should **not** cover the two cases |
| Simulation | separate orders, no automatic return, for every approach |
| Test Mode | nothing verified |

In 5 of ReclaimRail's 9 old double payments both payments were on the same order, caused by the
customer. Razorpay may return those itself, so the simulation is too strict there for all
approaches. Scoring was not changed.

## 2. The revenue gap

Our result minus theirs. The parts add up exactly, purchase by purchase (`simulation/breakdown.py`).

| Part, in Rs | Simple rules, old | Basic agent, old | Simple rules, new | Basic agent, new |
| --- | --- | --- | --- | --- |
| **Total** | **-25,359** | **-98,855** | **+37,289** | **-210,183** |
| Sales | -26,836 | -106,274 | +36,654 | -224,199 |
| Payment fees | +962 | +4,164 | -914 | +7,181 |
| Messages | +5 | +145 | +19 | +305 |
| Person time | -1,290 | -640 | -3,120 | -1,870 |
| Complaints | +1,800 | +3,750 | +4,650 | +8,400 |
| Total without amounts of Rs 10,000 or more | -2,022 | -54,100 | +7,438 | -110,832 |

Sales lost only by us, by first cause (purchases, Rs):

| Cause | Simple rules, old | Basic agent, old | Simple rules, new | Basic agent, new |
| --- | --- | --- | --- | --- |
| Left during the hold | 16, 64,822 | 25, 79,790 | 24, 80,598 | 46, 138,867 |
| Left while waiting for approval | 0 | 1, 22,728 | 2, 4,874 | 6, 79,316 |
| Message in time, no payment | 1, 2,463 | 3, 3,395 | 3, 14,942 | 14, 23,088 |
| Link unclear or message refused | 0 | 2, 3,537 | 1, 258 | 5, 19,317 |
| Left after an extra message | 0 | 0 | 2, 4,136 | 0 |

Sales only we made were worth Rs 40,449 and Rs 3,176 (old), Rs 141,462 and Rs 36,389 (new). Against
simple rules most come from acting at once after a clear failure. Missing permission explains
nothing: every approach obeys it.

Removing one delay at a time on the old purchases (explanation only):

| Change | Rs | Double payments caused, against 2 |
| --- | --- | --- |
| No hold | +61,980 | 3 |
| Person answers at once | +22,146, of which 22,182 from one purchase | 2 |
| Both | +93,924 | 6 |

The two delays explain nearly all of the Rs 98,855 behind the basic agent. The hold alone does not
explain everything. In the simulation the hold prevented few double payments, partly because an
approval is a second delay.

The basic agent earns more and does more harm. On the new purchases its links caused 31 double
payments against 1, with 501 messages after a payment against 3 and 149 annoyed customers against 44.
The gap of Rs 210,183 closes only if each of those 30 extra double payments costs about Rs 7,000
more than assumed. **We must not claim that ReclaimRail earns the most.**

## 3. Waiting times on the new purchases

| Policy | Total against 24 h | Sets better / worse, of 10 | Without 3 largest gains | Highest remaining late chance | Double payments caused |
| --- | --- | --- | --- | --- | --- |
| Current, 24 h | 0 | | | 2.6% | 1 |
| Longer, 48 h | -40,154 | 2 / 5 | -40,268 | 1.0% | 0 |
| Shorter for all, 6 h | +48,472 | 7 / 2 | +24,965 | **9.7%** | 1 |
| By reason: "bank not available" 10 h | +16,598 | 4 / 1 | +2,514 | 2.6% | 1 |

Difference per set in Rs, sets 01 to 10:

| | 01 | 02 | 03 | 04 | 05 | 06 | 07 | 08 | 09 | 10 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 48 h | -10,090 | -2,251 | 0 | +10 | 0 | -21,633 | 0 | 0 | -418 | -5,773 |
| 6 h | +12,780 | +9,152 | +5,373 | 0 | 0 | +1,620 | +10,050 | +4,157 | -31 | +5,370 |
| By reason | 0 | +8,951 | +2,867 | 0 | 0 | 0 | 0 | +1,983 | -10 | +2,807 |
| Current minus simple rules | -26,833 | -11,025 | +14,230 | +7,178 | +1,513 | +44,361 | -5,954 | -881 | +14,564 | +135 |
| Current minus basic agent | -48,935 | -15,734 | -5,831 | -13,265 | +15,205 | -8,887 | -29,630 | -16,541 | -48,466 | -38,100 |

- **48 h: no.** It costs money; two large sales make up 79% of the loss.
- **6 h: no, although it earned more in 7 sets.** The bank may still answer in 9.7% of cases
  against the 2.7% limit set in advance. One double payment in both versions is too few to call it safe.
- **By reason: not proven.** Safe by the risk limit, but only 7 purchases differ and 4 of 10 sets
  improve; the rule asked for 7. One sale is 54% of the gain.
- Against simple rules the sign changed between old and new purchases. Without the three largest
  gains ReclaimRail is Rs 12,955 behind. Call this **no proven difference**.
- Against the basic agent ReclaimRail is behind in 9 of 10 sets.

### A flaw in the declared rules

Rule 2 allowed no message after a payment. All ReclaimRail versions have the same 3, today's
included, so by the letter **every alternative is "not safe"**. The rule stays as written and the
saved verdict says so. It does not decide the outcome: 48 h loses money, 6 h breaks the risk
limit and "by reason" fails the 7-set rule.

The 3 messages: the customer paid again on a **new order** and that webhook was 0.2 to 5 minutes late.
ReclaimRail did not know the order existed. Reading the known order would not have helped. Each
link was withdrawn within a minute, and nobody paid twice. Asking the shop before the first message
would close this gap (deferred). The next experiment should compare this number with the current policy.

### Can a policy see the future?

No. `tests/test_simulation_hidden_facts.py`: deciding code names no hidden fact; rivals and the
6 h and by-reason policies run behind a wall that offers only a shop's own tools; and with a
different future the same actions happen until that future begins.

## 4. Staff work

| Task | Old, 132 | New, 302 | Judgement |
| --- | --- | --- | --- |
| Approval, high amount | 18 | 47 | essential |
| Approval, ordinary amount after an uncertain failure | 91 | 190 | needed today; the best place to save time |
| Double payment | 9 | 27 | essential; AI could draft the explanation (Stage 3) |
| Unclear link | 8 | 23 | on the old purchases all were requests that never arrived; a rule could retry safely once Test Mode proves references are unique |
| Stuck: message refused | 6 | 15 | better fixed handling, such as another allowed channel |

By the time of the 91 and 190 ordinary approvals the customer had left in 75 and 157 cases. This is
the hold's effect, and staff cannot see it. Reviewing one outage as a group would turn about 35
old approvals into about 6 decisions. The simulated person always says yes, so the simulation
shows what approvals cost and never what they prevent. No approval was removed.

## 5. Customers and reminders

- **Annoyed:** a customer leaves because of a second or later message (10% chance each, assumed).
- **Complaint:** a double payment was not returned before the customer complains (after 1 to 3 days).

They are different events. ReclaimRail's person returns the money first, so 25 annoyed and 0
complaints do not conflict.

| Reminder effect | Old | New |
| --- | --- | --- |
| Reminders | 230 | 468 |
| Extra sales, lost sales | 8, 0 | 17, 2 |
| Net gain | Rs 26,737 | Rs 49,573 |
| Annoyed; of these still wanted to buy | 25; 6 | 44; 10 |
| After clear failures | 149: 8 sales, Rs +26,757 | 286: 13 sales, Rs +19,660 |
| After uncertain failures | 81: 0 sales, Rs -20 | 182: 4 sales, Rs +29,913 |

**The idea "no reminder after an uncertain failure" was wrong.** The new purchases show 4 sales there.
One of Rs 21,632 is most of it, but Rs 8,281 remains without it. The reminder earned more in 7 of
10 sets and less in 3. Keep it for both kinds, with consent, morning hours and the limit of two
messages. Money per annoyed customer is not measured beyond the lost sale.

## 6. Risks that remain

1. **Unresolved: 3 of 1,208 messages were sent after a payment** (section 3). The rule "no message after a
   payment" is not fully met, and nothing in 2.5c changes that.
2. All behaviour and late-success rates are assumptions. Only real data can justify a shorter wait.
3. Order separation, automatic returns and unique link references need Test Mode.
4. `payment_failed` is a general reason, treated as clear when the code is `BAD_REQUEST_ERROR`.
5. High amounts wait for a person even after clear failures: 6 lost sales on the new purchases,
   4 of them high amounts.
6. Run logs hold the same content but not always in the same order within a minute, because row ids
   are random. Scores were identical in four repeats. A crash in the middle of a step could matter.
   Two runs must never share one process at the same time: the waiting time is set for the whole
   process. The saved runs did not, each had its process to itself. One test did, and failed once by
   chance before the commit; it is fixed. The runner should refuse this itself, which belongs to the
   lock renewal because that file is locked.
7. The product code changed since the amended lock `613d6b60ad74`. It must be renewed openly before
   2.6, without changing measurement or settings.
