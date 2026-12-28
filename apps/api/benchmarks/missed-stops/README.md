# How many stop requests do the written rules miss? (AR-14, AR-17, T-84, T-87, T-117)

The written rules end contact at once when they understand a stop. A stop they miss lets contact go on. This plan was
committed before the first run. **A result never says "passed".** Whether a share is small enough is a decision of the
owner, and `Gate.MISSED_STOPS` stays closed whatever stands here.

## What is counted

| Word | Meaning |
| --- | --- |
| `contact_ended` | the rules ended contact at once |
| `waits_for_a_person` | all contact waits until a person has read the message |
| `waits_a_day_at_most` | the rules did not understand it. After a day contact goes on if nobody came |
| `contact_goes_on` | nobody is told. For a clear stop this is **missed**, the main number |
| `missed_if_nobody_comes` | missed, together with those that wait a day |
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
   noticed. This is a **lower bound**. A stop that neither the rules nor a reading noticed leaves no trace, and
   `visible` says how many messages had such a reading at all. Only labelled messages can show the rest.

No message, pair, label or expected answer is changed or left out after a run. No result is written over.
