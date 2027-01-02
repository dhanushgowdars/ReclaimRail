# Proposal: a precautionary pause for a stop that only an AI saw

**Status: a proposal. Nothing here is built, approved or switched on.** The owner asked for it on 2 January 2027 (`DEC-316`). It goes into the next reconciliation of the roadmap. Looked at: `main` at `c81ea4a`. Since then only P5 was merged ([87](https://github.com/dhanushgowdars/ReclaimRail/pull/87), `8a3038a`); it changes nothing in how contact works.
Requirements: AR-14, AR-17; gap T-200; decisions `DEC-241`, `DEC-284`, `DEC-289`, `DEC-293`, `DEC-312` to `DEC-315`; invariants 10 and 27.

## The gap

A customer asks us to stop. The written rules find the message harmless. A model in `shadow` sees the stop. **The next message leaves before a person has looked.** The same was true before P3 and P4.
It is only about messages that the rules find completely harmless. A clear stop ends contact at once, and words that the rules do not understand hold contact until a person has read them.

Traced on 2 January 2027 with "yaar again and again", a simulated Razorpay and a prepared answer. TEST, no model asked. The trace was thrown away; the tests below replace it.

| The stop was seen by | First message | Reminder |
| --- | --- | --- |
| nobody (rules only) | sent | sent |
| a model in `shadow`, with the questions to people on or off | **sent** | **sent** |
| a model in `assist` | held | held |
| a person, before the next message | never sent | never sent |

## Two modes that must stay apart

| | `shadow`: observation | `assist`: protection |
| --- | --- | --- |
| For | measuring a model | protecting the customer |
| Contact | never changed. **This stays so** | can only wait, never go out earlier |
| Opt-out | never | never. Only a person, or a stop that the rules understood |
| Who switches it on | nobody today: the budget gate has not passed | nobody today: none of the five gates has passed |

There is no third mode and no new switch. The protection is `assist`.

## What `assist` does already, and what is missing

| Asked for | Today in `assist` | Missing |
| --- | --- | --- |
| No contact while a reading is open | **built:** the job holds contact (`holds_contact`), for this purchase and the person's others at the same shop | **P-1:** such readings come first in the queue |
| A suspected stop waits for a person | **built:** reason `unsure_stop`; no clock ends it | nothing |
| No opt-out from a suspicion | **built:** `contact_stopped` stays false, no permission is written | nothing |
| Independent answers of people | **not kept.** The reading is shown at once, and the answer counts as not independent | **P-2** |
| Provider fails, too slow, no budget | **built:** 20 seconds for a request, 3 requests, 60 minutes at most; then `model_gave_no_answer`, and a person | **P-4:** an alarm when many wait |
| Workers at the same time, a worker that dies | **built:** locks and leases; the worker that writes to customers hands over what nobody read | nothing |
| A message arrives while another is being sent | **built** up to the last check before the sending | cannot be closed: see "Limits" |
| No reviewer | **built:** moves up after 24 and 48 hours, never released | **P-4:** nobody is told outside the list (T-39) |
| The same message twice | **built** for the same ID: nothing happens. **With a new ID** each one waits by itself | **P-3** |
| A test from the message to the sending | in parts, see "Tests" | **P-5** |

## The package

**P-1. Which readings hold, and which come first.** A reading is a safety reading if the rules let contact go on after this message. Only then does the customer's protection depend on it. These are asked first. Where the rules already hold or ended contact, the reading comes later, and a part of the day's budget is kept free for safety readings. How large that part is, the owner decides.
Why: a shop has 60 readings a day today. In `assist` every further harmless message goes to a person. Most readings are spent on messages that wait anyway.

**P-2. The pause tells the reviewer nothing.** For a message with an open question:

- the reading stays hidden until the first decision, also if it has an effect;
- every page shows the same line for **every** such message, held or not: "A person answers this message first. Whether contact waits is shown afterwards." So nobody is told that it does not wait, and the line gives nothing away. The pages that P4 hides already get the same line;
- after the decision everything is shown: who asked for the pause, when, and why.

What stays visible: the place in the list (`DEC-315`), and that no message left. So an answer stays **out of the independent evaluation** if a model decided the place or that it was asked at all. To be drawn by chance is not enough (`DEC-318`): a question of the sample, or about a possible stop of the rules, stays independent only if a model changed neither that it was asked, nor its place, nor anything that the person can see before the decision. Without P-2 `assist` spoils all of them. With P-2 a message that a model held is **still not** independent, because the person can see that no message left.

**The evaluation never counts a pause as a success of the rules.** Three facts are stored apart: what the rules alone would have done, what the model saw, and whether contact was possible before the decision. For the third, a stored row says from when until when contact was held, while the reading was open and in the pause after it, so that the report need not guess (session B). It matters where a shop chooses `assist` after the message came in: contact was possible until then, and P5 alone would call such a stop held too early. A stop that only the pause caught is still a stop that the rules missed. It counts as held (`DEC-313`). One that let contact go on still fails.

**P-3. Repeats.** The same words of the same customer under a new ID are shown together with the first. One look can answer them. Each message keeps its own decision, and **a "harmless" about one never releases another by itself.** More than 20 messages a day for a purchase: as today, the first one over the limit is kept and holds.

**P-4. People.** Show how many wait, the age of the oldest, and how many wait only because a model gave no answer. An alarm, off by default, if the oldest waits longer than a time that the owner sets. It never releases anything. If the provider is down for longer, **nothing is released to shorten the list.**
Also: today a reviewer needs two steps after "go on": the decision releases nothing, and the message must be resolved with the finding "harmless". Proposal: one screen with two clear buttons, still two stored facts. A decision alone must not begin to release contact; that would be a new rule.

**P-5. The missing tests**, below. They come first and can be built before any of the rest, because they change nothing.

## How one message goes

1. It is stored. The rules read it in the same transaction. Clear stop: contact ends. Not understood: it waits. Both as today, without an AI.
2. The rules let it go on, and the shop is on `assist`: **the same transaction** stores a job that holds contact. So there is no moment in which a message can slip through.
3. The model answers:
   - no stop: the wait ends;
   - a stop, clear or not: the job ends and the pause begins in one transaction;
   - no usable answer, or 60 minutes are over: the message waits for a person.
4. The list shows it among the first, without what the model saw.
5. A person decides. "Stop": contact ends like every other stop. "Harmless": the pause ends and the other rules decide again, with a fresh check of the payment. Nobody: it waits on.

If the gates, the mode or the database cannot be read, contact waits for this customer. Other customers never wait.

## Tests

**Correction.** I told the owner that no test follows a stop that only a model in `shadow` saw to a message that was sent. That is right, but two tests come close, both in `test_contact_waits_for_the_model_integration.py`:

- `test_a_model_without_an_effect_holds_nothing`: in `shadow` the message leaves. No model has answered yet, so no suspected stop is stored.
- `test_a_stop_that_only_the_model_saw_was_never_overtaken`: the whole way in `assist`, for the first message.

| # | New test, with the real services and a simulated Razorpay | Expected |
| --- | --- | --- |
| E1 | `shadow`, **the suspected stop is stored**, questions off and on; first message and reminder | **sent.** It fixes that `shadow` only observes. It also keeps the gap visible |
| E2 | The same story in `assist`: reading open, answer stored, nobody for nine days | never sent; no opt-out; no new permission |
| E3 | E2 for reminder, word to the shop about an address, guard for other agents, and another purchase of the same person | never sent or allowed |
| E4 | A person says "stop" / "harmless" | contact ended / sent once, never twice |
| E5 | Time over, no budget, refused, useless answer, worker dead, switched off while reading | never sent; waits for a person |
| E6 | The message arrives during the last look at Razorpay; 5 workers at once; the answer comes after the person | never sent; one effect; the late answer changes nothing |
| E7 | The same ID twice; the same words under a new ID; "harmless" about one of two | one message / two waits / the other one still waits |
| E8 | The whole pages for a message with a pause, without one, and never read by a model | the same until the decision |
| E9 | What the evaluation counts for E2 | missed by the rules and held, both times. Not independent if only the model's mark led to the question; **also not independent if the message is in the sample,** because in E2 a model held it and the person can see that no message left. A message of the sample counts as independent only if it was asked about on arrival and no model changed its place or what is seen (`DEC-318`). In both cases it stays in the report about safety |
| E10 | Each gate missing, one at a time; a live key | nobody is asked; nothing is held by a model |

E5 and E6 exist in large part for the first message (`test_contact_waits_for_the_model_integration.py`, `test_abandoned_readings_integration.py`). They are extended and not written again.

## What false alarms cost

**A false alarm costs something only where the rules would have let contact go on.** Elsewhere the message waits already. On the messages we know:

| Known messages | Number | Contact would go on |
| --- | --- | --- |
| labelled "no stop" | 203 | **4** |
| labelled "clear stop" | 44 | 0 |
| invented pairs: stop / harmless twin | 60 / 60 | 0 / 0 |

**What this says, and what not.** The rules already hold or end almost everything, so on these messages the package would add at most 4 waits and find nothing new. They were written inside the project, labelled by an AI, and the rules were corrected with their help. **So nobody knows how often either happens with real customers.** That the gap is real shows T-175: 14 of 43 short messages were refusals that the rules had missed, before they were corrected.

For each false alarm:

- a harmless customer hears nothing until a person has looked, also about their other purchases at this shop;
- a payment link or the best moment for a reminder can pass. Money that was never recovered because of it is not measured;
- a person reads one more message. How long that takes is not measured.

**Measure first, without any effect** (session B): as soon as a model may read in `shadow`, the stored rows tell how often a pause would have begun, and how often a person then said "stop". P5 has what it needs for that. The reading itself needs the budget gate and the owner's yes.

For each message without an alarm: contact waits while the model reads. Usually seconds, at most 60 minutes. Not measured with this package.

## Risks

| Risk | Effect | What is done about it |
| --- | --- | --- |
| The provider is down for hours | every harmless message of these shops waits for a person | P-4; nothing is released; a person may switch `assist` off, and what waits stays waiting |
| The budget of the day is used up | the same | P-1; the limits stay the owner's |
| Nobody reviews | contact rests without an end, recovery with it | P-4. **Do not switch on without a named reviewer and a page** |
| The model raises the alarm too often | the list fills, and people begin to click "harmless" | count alarms and answers; many unusable answers already send the part back to `shadow` |
| People trust the pause | fewer corrections of the rules | each stop that only the pause caught is shown as missed by the rules |
| Somebody writes to trigger pauses | only their own contact waits | limits for each purchase and shop exist |
| The pause gives the reading away | answers that are not independent | P-2 and E8 |

## Limits that stay

- **A message that is already on its way cannot be called back,** and a link that is open stays open. A stop within the last 60 seconds before a letter of the shop can be missed (T-169).
- A stop that the rules **and** the model miss goes on. The pause makes the gap smaller, not zero.
- `assist` runs **only beside a Test Mode key.** So this package protects no real customer until the owner decides about that separately.

## Depends on

| What | State |
| --- | --- |
| P3 and P4 on `main` | done, `c81ea4a` |
| P5, the report of session B | done, [87](https://github.com/dhanushgowdars/ReclaimRail/pull/87), `8a3038a`. E9 uses it |
| A page for the list of questions | **missing**, only the API exists. Stage 4. Needed before switching on |
| Messages of independent people, with at least 30 clear stops as a first sample (`DEC-312`) | **missing** (point 39) |
| The five gates: budget, quality, missed stops, reviewed shadow run, the owner's yes | none has passed. **This package changes none of them** |
| A migration | likely one: when the pause began and ended. Session A |

Session A: P-1 to P-4, migration, contracts. Session B: what the report counts (E9).

**Order:** P5, then P-5 (tests only), then P-2, P-1, P-3, P-4. Each off by default. Then the gates. Switching on is a decision of its own.

## For the owner to decide, in the reconciliation

1. Is the package approved, and where does it stand in the order? **Recommended:** right after P5, and before `shadow` ever reads messages of real customers.
2. May P-5 come first and alone? **Recommended: yes.** It changes nothing.
3. Point 59: do all five gates stay for `assist` in Test Mode? **Recommended: yes, for now.** This proposal assumes it.
4. How long may the oldest message wait before the alarm, and who is told?

**Not proposed:** a pause in `shadow`, a pause that ends by itself, an opt-out by an AI, fewer gates, or a longer or shorter wait than the 24 hours after a failure.
