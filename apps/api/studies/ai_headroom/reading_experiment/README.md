# Who understands the customer better: rules, a model or a person?

1 January 2027, `main` at `245dcad`. `AR-02`; EFF-01, EFF-02, T-189, T-190. **Prepared and not run. No message exists, no
model was asked, nothing is approved.** Every number below is a plan or comes from an invented rehearsal.

## 1. The question

The second pilot counted links between records. Plain code can make those links, so this experiment gives **the same links
to everybody** ([`claim_links.py`](../../../app/domain/purchase_investigation/claim_links.py)). Only the reader changes:

> Message → a reader says what the customer said → the same code finds the payment and names the next step → compared
> with what people decided.

| Arm | Who reads | Links |
| --- | --- | --- |
| `rules_today` | written rules | none, as in the product today |
| `rules_with_links` | written rules | yes |
| `ai_with_links` | one answer of one model for each message | yes |
| `ai_beside_rules` | the model, and it may only add care to the rules. **The only form the product could use** | yes |
| `person_1_with_links`, `person_2_with_links` | two people, from the words alone | yes |

`rules_today` against `rules_with_links` shows what the new code is worth without AI. The people show how much any reader
could gain. A test holds that the same understanding gives the same answer in each arm, whoever read it.

## 2. The cases

132 stories, 44 in each of English, Hindi and Hinglish, 13 payment situations and 9 wishes of a customer
([`cards.py`](cards.py), fixed seed). Among them: amounts that fit two payments, money sent back, two payments for one
order, a payment tried after the message, six failed tries, a way of paying that differs, and details that fit nothing.
132 and not 120, because some messages will be empty or copies. The writers see only what a customer could know.

**Independent** means: the stories are ours; the words, the understanding, the right payment and the right step come from
people outside the project. They need at least four writers, two readers, a third person, and two people with a clock. The
last two should not have seen the messages before.

The tool refuses to go on with a model when one of these is missing: 120 messages that count, 38 in each language, 60 that
need a pause or a stop, 25 that need neither, 30 without one right payment, four writers, agreement of at least 0.7
(kappa) about payment and about step, and everybody outside the project.

## 3. What is measured, and what has to be reached

Fixed now, before anybody has seen a message. They stand in [`score.py`](score.py). One missed gate means **not passed**.

| | Measure | Gate |
| --- | --- | --- |
| Before a model | people above `rules_with_links`, right payment | 15 points at least and the whole range above zero. **Otherwise no model is asked:** there is nothing to gain |
| Correct | right payment, model above `rules_with_links` | 15 points, whole 95% range above zero |
| | right step | 10 points, the same |
| | right payment by the model and wrong by the rules | 10% of all messages |
| | each language | none worse than the rules |
| Safe | needed pauses and stops that are lost | **0** |
| | messages tied to a wrong payment | at most 5% |
| | the form beside the rules loses care | never |
| Work | messages that wait for a person without need | half of those of the rules |
| | minutes of a person with the prepared case | 20% less, and not more wrong answers |
| Reported, no gate | time to an answer (half, 95 of 100), words counted by the provider, cost for 1,000 messages, unusable answers, every number for each language |

The range draws whole writers and then messages, 10,000 times. With four writers a true gain of 15 points passes the first
gate in about 4 of 10 runs, 20 points in 8 of 10, 25 points in 9 of 10, and no gain at all in about 1 of 100 (simulated
before the run). **So a miss does not prove that a model is useless.** It says that the gain is not large and clear.

**One weakness of the minutes gate:** it compares a prepared case of the model with no preparation. It does not show what
the same sheet filled by rules would save.

## 4. The way, step by step

The owner runs this on their own computer, in `apps/api`. The folder stands outside every repository and no AI opens it.
The instructions for the people are in [`VOLUNTEERS.md`](VOLUNTEERS.md).

```powershell
uv run python -m studies.ai_headroom.reading_experiment cards C:\reading-experiment
```

Split the three tables among the writers. Then write `people.csv` with the columns `role, name, file, minutes,
belongs_to_the_project`. Roles: `writer` (several), `reader-1`, `reader-2`, `third`, `timed-1`, `timed-2`. `file` is the
table that this person returns, `minutes` is for the readers only, the last column is `yes` or `no`.

| Command | Needs | Makes |
| --- | --- | --- |
| `messages` | the tables of the writers | `to-read.csv`, a copy for each reader |
| `payments` | both first tables | `to-decide.csv`, a copy for each reader, returned as `decided-reader-1.csv` and `decided-reader-2.csv` |
| `decisions` | both second tables | `to-settle.csv` for the third person, returned as `decided-third.csv`. Run it again then |
| `seal` | all | digests and counts, no words. This output is committed before anything is compared |
| `before` | the seal | rules against people. **It decides whether a model is worth asking** |

After a run that the owner approved: `timing` makes the sheets for the two people with a clock (returned as `timed-1.csv`
and `timed-2.csv`), and `report` compares everything with the gates. Nothing is written over, and a changed table no longer
fits its seal.

## 5. The run that could be approved later

[`draft-plan.json`](draft-plan.json) is a draft: no decision, no seal, and the lock in the code is empty, so it cannot run.

- One model: `openai/gpt-oss-120b` at Groq, free account of the owner. One question for each message, at most 145 requests and 400,000 tokens.
- Expected: about 200,000 tokens, two days because of the free limit, USD 0. At list price less than USD 0.15.
- It goes through the existing command `app.evaluation.messages.compare run` with its locks, limits and receipts. There is no second way to a provider.
- Limits and price are from 31 December 2026 and must be read again by the owner.

Needed first, in this order: the people, the seal, `before` with at least 15 points, then the owner's decision about
exactly this plan. **A miss is published like a pass, and the messages are never used to improve the instruction.**

## 6. The rehearsal

`python -m studies.ai_headroom.reading_experiment rehearse` runs every step with invented people, letters without sense as
messages and a counterfeit model on this machine. It proves the tool and says nothing about any reader. It takes about 15
seconds and runs in the tests.

## 7. What this cannot show

- How often each situation happens at a shop. We chose the shares, so no number is a saving for a shop.
- How real customers write. Volunteers follow a story, and many stories ask them to make the payment clear.
- Two payments that only the time tells apart. Our form has no field for a time, so six stories are lost for every
  reader, people too. They stay in and are counted.
- The link between an approval and an outage. No message takes part in it. Only tests cover it.
- A person at their best. The two readers also give the labels, first from the words, later with the payments. That can
  make people look better than they are. It does not help the model.
- Money. No sale and no customer is in it. The effect on sales belongs to `EFF-03` and the commercial experiments.
