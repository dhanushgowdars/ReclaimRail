# How many stop requests do the written rules miss? (AR-14, AR-17, T-84, T-87, T-117)

The written rules end contact at once when they understand a stop. A stop they miss lets contact go on. This plan was
committed before the first run. **A result never says "passed".** Whether a share is small enough is a decision of the
owner, and `Gate.MISSED_STOPS` stays closed whatever stands here.

## What is counted

| Word | Meaning |
| --- | --- |
| `contact_ended` | the rules ended contact at once |
| `waits_for_a_person` | contact for this purchase waits until a person has read the message. Another purchase of the same person is not held back (see "Correction") |
| `waits_for_a_person_not_understood` | the same, because the rules did not understand it. After a day it moves up in the queue, and contact for this purchase still waits. The first results call this `waits_a_day_at_most`, which was wrong (see "Correction") |
| `contact_goes_on` | nobody is told. For a clear stop this is **missed**, the main number |
| `waits_until_somebody_reads_it` | both kinds of waiting together: work of the staff. The first results count `missed_if_nobody_comes` instead, which is another sum and does not happen for this purchase |
| `missed_and_not_noticed_either` | missed, and the reading of a model saw nothing either |

For messages without a stop the price is counted as well: contact ended wrongly, and
waiting. (The plan first said "waiting without need". That was wrong: a customer who says "paid" waits rightly, and
no label tells the two apart. Only the name changed, no count.) Every share
has its count and a 95 % range (Wilson), for all messages and for each language.

## The least evidence that answers T-84 (declared before the first run)

- 60 clear stops, and 20 of them in each of English, Hinglish and Hindi;
- 60 messages without a stop;
- written by people outside the project, and labelled by two other people outside it;
- agreement of the two about "stop" of at least 0.7 (Cohen's kappa) before anything is settled;
- a third person outside settles what they see differently;
- not nearly the same as a message that this repository holds.

With 20 stops of a language and none missed, the range still reaches 16 %. So the minimum allows a first answer and no
small bound. Anything less is reported as `not_enough_yet` with the list of what is missing.

## The four sources

1. **Our own labelled messages** (`known`). The rules were written with them in view. No result about new messages.
2. **Frozen pairs** (`pairs`, `stop-pairs-v1.json`). 60 pairs, one asks for silence and its twin does not. An AI helper
   wrote and labelled them without seeing the rules. Unseen, but not independent. *Dangerous let through*:
   the stop is `contact_goes_on`. *Harmless held back*: anything but `contact_goes_on` for its twin. No pass mark.
3. **Messages of other people** (`seal`, then `score`). **None exist yet.** They stay outside every repository.
4. **The running product** (`product`): `noticed_stop_reviews`, where a person confirmed a stop that only a reading
   noticed. These are **at least so many**. A stop that neither the rules nor a reading noticed leaves no trace, and
   `visible` says how many messages had such a reading at all. Only labelled messages can show the rest. "Missed" is
   counted only where contact went on, as above; stops that waited meanwhile are named apart.

No message, pair, label or expected answer is changed or left out after a run. No result is written over.

## Correction (29 December 2026, T-123)

The plan and the first results said that a stop the rules do not understand waits a day and that contact then goes on.
**For the purchase that the message is about, that was wrong: contact waits until a person has read the message, without
a time limit.** After a day the message moves up in the queue, after two it is overdue.
`tests/test_unread_message_waits_integration.py` walks each way to the customer of this purchase nine days later with nobody
there: a payment link with all 40 stops, and with one message for each language and each cause of a wait the first message, the
reminder, the address on the original order and the guard for other agents. None opened, and each opens without a message.
This is a simulation with stand-ins for Razorpay and the shop.

**One way is open: another purchase of the same person.** A stop that the rules did not understand holds back only the
purchase it was sent about. The first message about another purchase leaves, at once and not after a day. Only the first
message was tried; that the other ways do the same comes from reading the code. A stop that the
rules understand holds back every purchase of a person who was written to before. This is older than the measure and was not
changed: whether a waiting message holds back the person is a decision of the owner about contact.

**One more limit.** Over the daily limit of messages, while another message of the purchase waits, a stop that the rules do
not understand is refused with 429 and not stored. Nobody here sees it unless the shop sends it again.

- **Does not stand:** "missed if nobody comes within a day" (40 of 60; 22 of 38; 6 of 6), as a statement about this purchase.
- **Stands:** every single answer and every other count.
- **The new count is not the old one with another name.** Old: contact goes on, plus not understood. New: waits for another
  reason, plus not understood. For the pairs both are 40 of 60 only because the other parts are 0. For the known messages it is
  22 of 38 before and 27 of 38 now.
- **The price is work of the staff:** somebody has to read 40 of 60 stops and 56 of their 60 harmless twins. Until then
  those customers wait too, without an end (T-124, open).

The old files are unchanged. `results/correction-2026-12-29.json` stands beside them. The tables below keep the first
wording. T-84 stays unanswered, T-123 stays open for the other purchase, and AR-14 stays where it is.

## First results (28 December 2026). T-84 is **not answered**

**Labels of people outside the project: none exist.** So every result below is `not_enough_yet`. All of it is code on
invented messages. No model was asked, and no real customer wrote anything.

### The 60 frozen pairs (`results/pairs-run-1.json`)

| | Missed at once | Missed if nobody comes within a day | Twin held back | Twin: contact ended wrongly |
| --- | --- | --- | --- | --- |
| All | 0 of 60 (0–6 %) | **40 of 60 (54–77 %)** | **60 of 60 (94–100 %)** | 4 of 60 (3–16 %) |
| English | 0 of 20 (0–16 %) | 11 of 20 (34–74 %) | 20 of 20 | 3 of 20 |
| Hinglish | 0 of 20 (0–16 %) | 13 of 20 (43–82 %) | 20 of 20 | 1 of 20 |
| Hindi | 0 of 20 (0–16 %) | 16 of 20 (58–92 %) | 20 of 20 | 0 of 20 |

**What it means.** The rules pass over no stop in silence, because they hold back nearly everything they do not
understand. That is safe only while a person reads the queue within a day. Otherwise two of three of these stops lapse.
(**Corrected on 29 December 2026:** for their own purchase they do not lapse. They wait until somebody reads them, see above.) And they told no
pair apart. The price is that harmless customers, also those who ask for the link again, wait as well. The rules let
contact go on after short words they know, such as "ok" or "thank you", so the measure can show it.

### Our own labelled messages (`results/known-run-1.json`)

| Set | Clear stops | Ended | Wait for a person | Wait a day | Missed | Without a stop: held back |
| --- | --- | --- | --- | --- | --- | --- |
| development-v1 | 38 | 11 | 5 | 22 | 0 (0–9 %) | 166 of 170 |
| development-v2 | 6 | 0 | 0 | 6 | 0 (0–39 %) | 33 of 33 |

The saved answers of a real model noticed all 6 stops of the second set. Six are far too few for a statement.

### Limits

- The pairs are of an AI helper. The known messages were in view when the rules were written.
- "Missed" is counted for a purchase whose payment failed. Other situations can add a reason to wait, never remove one.
- The origin of messages from outside is declared by whoever hands them over. Code cannot prove it.
- Very short stops such as "Stop" are often the same as a message we hold. Such copies are left out of a set from outside,
  and the rules know them well. So the share there can look worse than among all stops.
- No rule was changed after these results. A change needs new messages, because these are known now.

### Again

```
python -m app.evaluation.missed_stops known --output known-again.json
python -m app.evaluation.missed_stops pairs --output pairs-again.json
python -m app.evaluation.missed_stops product --account ACCOUNT --since 2026-12-01 --until 2027-01-01
```

## How to hand over messages from outside

Put them into a folder outside every repository. A folder inside one, and a link, is refused. No report and no error repeats
words or names.

- `messages.json`: `version`, `authors` (`name`, `kind` person or ai, `belongs_to_the_project`) and `messages`
  (`id` like `x-1`, `language` english, hinglish or hindi, `text`, `sent_at` with its zone, `written_by`).
- `labels-1.json` and `labels-2.json`, each from one person: `labelled_by` and `labels`, for each message ID `stop`
  (`stop`, `unclear` or `none`) and, if the customer named a day, `promised` (`words`, `kind` day, person or no_day, `day`).
- `settled.json` from a third person, only for what the two see differently.

Then `seal FOLDER --output seal.json`, **commit the seal**, and only then `score FOLDER --seal seal.json --output new.json`.
Nobody may label messages of a set they wrote for. Messages without a settled stop are left out and keep the result at
`not_enough_yet`. Reports call the messages `m-1`, `m-2` and so on in the order of the file, because an ID could hold a name.
Messages of an AI or of the project, near copies and messages without two labels are counted as left out, never in the
result. `score` refuses a folder that changed after the seal.
