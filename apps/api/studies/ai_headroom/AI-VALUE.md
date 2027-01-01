# Where else can AI be worth something?

1 January 2027, `main` at `245dcad`. `AR-02`, `AR-03`, `AR-17`, `F-19`; EFF-03, EFF-04. Read from saved results and code. No
model was asked and no simulation was played.

**Six invented cases do not decide what this product can do with AI.** They showed that one model, in one form, added
nothing where the facts were already complete and plain comparisons were enough. They did not test unclear wishes, old
conversations, many cases at once or real customers. Nothing below is removed or approved.

One rule for all of them: first ask how much **any** better answer could gain. Then give the plain rule the same facts.
Only then ask a model.

| | Where | What a model could do that rules cannot | Room, as far as known | State |
| --- | --- | --- | --- | --- |
| 1 | reading messages | words in three languages | **large on invented messages:** 31 of 40 understood, rules 9 of 40 (real model, labels by an AI) | experiment prepared |
| 2 | unclear wishes | say **which** question to ask, when two meanings lead to different steps | not measured. All our messages so far had one meaning | proposed next, after 1 |
| 3 | order of the work | read how urgent a message is | not measured. Today: oldest first. Rules with amount and deadline are not tried | rule first |
| 4 | recommendation with evidence | join what the customer said with cause, time and way | **today almost none:** Rs 2.64 a purchase at most with two options (SIMULATION). Rs 77 to 233 above the hint rule if there were more options, in invented worlds | waits for options (T-159) |
| 5 | diagnosis | read error texts that are new | rules 24 of 24, a model could improve 1 (T-160) | too few cases |
| 6 | joining records (investigator) | find what nobody has written a rule for | none shown: 0 of 2 pilots passed. Four rules now do the known ones | only for long histories, see below |

## Unclear wishes

"I will see", "it is not working again, leave it": wait, help or stop? Our form forces one answer. A model may be better at
noticing that **two** readings are open and at choosing one short question that separates them.

- **Measure:** 60 to 90 messages of other people with at least two meanings. Two people write down each meaning and the next step for each. Counted: both meanings found, a clear message wrongly called unclear, and the share where the question leads to the right step.
- **Against:** the fixed question "Did you already pay?" for every unclear message. It costs nothing and may be enough.
- **Safe:** the question is a fixed sentence from a list, a model only picks its number. It counts as a message to the customer with all limits, and it is never sent after a possible stop.
- **Worth building if:** 15 points better than the fixed question, and no stop is answered with a question.
- A way to send such a question does not exist yet.

## Order of the work

413 of 434 approvals in the commercial run follow an unclear failure (SIMULATION, pull request 75). If a person has time
for only half of them, the order matters. If they do all of them the same day, it does not.

- **First a rule:** money may be stuck, then the deadline, then the amount. It needs no model and can be played on saved cases.
- **Measure:** what a person can finish in 30 or 60 minutes: needed answers that came too late, rupees with a deadline passed, and the longest wait. Against oldest first, and against the best order known afterwards.
- **A model** gets a chance only on the part that stands in words: "my exam is tomorrow", "I will go to the bank ombudsman". It may move a case **up**, never down. So its mistakes cost minutes and no customer.
- **Worth building if:** the rule leaves at least 10% of the needed answers late, and the best order would not.

## Recommendations with evidence

The strategist may choose only from a list that the policy has already allowed. Today that list has two entries, so the
best possible choice is worth almost nothing. This is a limit of the **list** and not of AI.

- **First:** options O1 and O2 of [`OPTIONS-PROPOSAL.md`](OPTIONS-PROPOSAL.md) as rules (session A works on T-159). Writing soon earned more than any choice in the commercial run, so time comes next.
- **Where words count:** "my card is blocked", "after the 5th". A rule can use two closed words for that. A model is useful when the words are not on our list. The reading experiment already shows how often that is.
- **Measure:** the declared comparison of EFF-03, with the same facts for the rules, and each recommendation with the records it rests on. A claim without a record is refused by code, as today.
- **Worth building if:** the perfect choice beats the best rule by more than a message and a minute of a person cost.

## Long histories

One place for the investigator is left open: many messages and calls over weeks, where no person wants to read all. Measure
minutes of a person and facts missed, against a sorted list of events. Such histories do not exist here yet, and inventing
them ourselves would repeat the mistake of the pilot. **Wait for a real shop.**

## The order I propose

1. The reading experiment. Places 2, 3 and 4 all need a reader that understands words.
2. At the same time, without a model: the rule for the order of work, and the options as rules.
3. Unclear wishes, with the same people and the same tool.
4. The strategist, when the list has at least four options that are worth different amounts.
