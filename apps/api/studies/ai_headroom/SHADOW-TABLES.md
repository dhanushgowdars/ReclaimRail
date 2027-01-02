# Columns for P3 and P4, and what the API leaves out

For session A, 1 January 2027. **A specification. No table exists.** The code of session B that fills these columns stands ready
(section 6), and nobody calls it. One migration, after T-190 and packages 1 and 3. Every switch is
off by default. No column holds words, names, telephone numbers or amounts.

## 1. `message_payment_links` (P3): which payment a claim is tied to

| Column | Type | Null | Meaning |
| --- | --- | --- | --- |
| `id` | uuid | no | key |
| `account_id` | varchar(128) | no | as in the message |
| `message_id` | uuid, `customer_messages.id`, on delete cascade | no | |
| `reader`, `reader_version` | varchar(64) each | no | as in `customer_message_readings` |
| `links_version` | varchar(64) | no | `LINKS_VERSION` in `link_records.py`. It names the links and the past way |
| `claim_number` | smallint | no | from 1. 0: this reading holds no claim |
| `claim_kind` | varchar(32) | yes | a word of `ClaimKind`; null only for number 0 |
| `said_way` | varchar(16) | yes | way of the past payment: `upi`, `card`, `netbanking`, `wallet` |
| `fits` | varchar(8) | no | `one`, `several`, `none` |
| `why` | varchar(40) | no | a word of `Why` |
| `doubts` | varchar(40)[] | no | words of `Doubt`, may be empty |
| `payment_ids` | varchar(64)[] | no | Razorpay IDs, as in the payment facts |
| `money` | varchar(24) | yes | a word of `Money`, only with `one` |
| `step` | varchar(8) | no | where this whole reading leads: `stop`, `person`, `wait`, `nothing`, `go_on`. The same in all rows of a reading |
| `facts_as_of` | timestamptz | no | when the payment facts were read |
| `created_at` | timestamptz | no | |

- **Unique:** `message_id`, `reader`, `reader_version`, `links_version`, `claim_number`. A second worker writes nothing.
- **Index:** `account_id`, `created_at`, because the report reads by shop and period. The same for `message_review_requests` with `asked_at`
  (session A).
- **Checks:** exactly one payment for `one`, two or more for `several`, none for `none`; `money` if and only if `one`; number 0 has no
  kind, `none` and `about_no_payment`.
- **Why `step` is stored** (added after the first version of this page): it follows from the payments at that moment, and payments change.
  When a person has decided, nobody could work it out again, and the report (P5) would have nothing to compare.
- **Guard:** no row is changed. It goes only with its message.
- **The call:** after the rules have read and acted, in a savepoint with a short wait, as for `shadow_jobs`. An error is logged by its
  type and loses nothing. For a model's reading the same call follows `save_reading`.
- **The text** may be deleted after its time. The row stays, because it holds no words.

## 2. `message_review_requests` (P4): a person was asked

| Column | Type | Null | Meaning |
| --- | --- | --- | --- |
| `message_id` | uuid, cascade | no | key: one row for a message |
| `account_id` | varchar(128) | no | |
| `because` | varchar(8) | no | `marked` or `sample` |
| `sample_rule` | varchar(32) | no | name of the rule that draws, for example `one-in-ten-v1` |
| `asked_at` | timestamptz | no | |
| `opened_at`, `opened_by` | timestamptz, varchar(128) | yes | the first opening, both or none |
| `model_was_visible` | boolean | yes | set with the opening, **by the server**, never by the person |

- **The sample** follows from the message ID (SHA-256, first 8 bytes, modulo 10 is 0). Nobody picks it. It is drawn only from messages
  that neither the rules nor a model marked.
- **A sampled message holds nothing back.** No pause, no deadline, no escalation. It only stands in the list.
- **Opening** is an own request. Loading the list is no opening.
- **Guard:** `opened_at` goes once from null to a time; nothing else changes.

## 3. `message_decisions` (P4): what the person said

| Column | Type | Null | Meaning |
| --- | --- | --- | --- |
| `id` | uuid | no | key |
| `message_id` | uuid, `message_review_requests.message_id`, cascade | no | |
| `number` | smallint | no | 1 is the first decision, and the only one that is measured. A correction gets the next number |
| `meant` | varchar(32)[] | no | words of `ClaimKind`. Empty: nothing about a payment or contact |
| `payment_answer` | varchar(16) | no | `one`, `none`, `cannot_be_told` |
| `payment_id` | varchar(64) | yes | only with `one`; a payment of this purchase |
| `step` | varchar(8) | no | `stop`, `person`, `wait`, `nothing`, `go_on` |
| `saw_the_model_first` | boolean | no | copied by the server from the opening |
| `decided_by`, `decided_at` | varchar(128), timestamptz | no | not before the opening |

- **Unique:** `message_id`, `number`. **Guard:** no change; number n needs n - 1.
- **It is a measure and no command.** Only "stop" has an effect, through `record_customer_stop` and at once, as today. A `go_on` ends no
  pause: for that `resolve` stays, with its own rules. The two may share one form.
- `ShadowRecord` in `evaluation/messages/shadow_report.py` takes these columns as they are. `none` and `cannot_be_told` both become
  "no single payment".

## 4. What the API leaves out until the first decision

It holds for each reading with `shadow: true`. What a reader in `assist` added is not hidden: it has an effect, and a person must see
why contact waits.

| Answer | Leave out |
| --- | --- |
| `GET /recovery/customer-messages` | `ai_comparison`; every model reading in `readings`; `ai_outcome`; in `explanation` everything with `seen_by` `model` or `both` (show `both` as `rules`), `uncertain` and `next_step` where they come from a model, and `ai`; the reader names in `person_decides[].because` |
| `GET /recovery/noticed-stops` | `seen_by` |
| the page of a case, decisions and receipts | `message_readings`, `suggested_connections`, `adds_to_the_rules`, `meaningful`, `a_model_took_part` as far as they come from such a reading |
| the history of a case | the event `customer.message.ai_compared` |
| `GET /recovery/promises` | that a model noticed a stop or a day, as far as it is only in the shadow |

- Every message says the same neutral line: "What a model read is shown after your decision". It stands there also if no model read the
  message or its answer was refused. Otherwise the line itself would tell something.
- **The question "Does the customer ask for silence?"** is asked about every marked and every sampled message. If it stood only where a
  model saw a stop, the question would be the answer.
- **A stop that only the model saw** goes to a person at once, at the top of the list, as today. It waits for no sample and no deadline.
- After the first decision everything is shown.

## 5. Tests that belong to it

1. With the switches on and off: same payments, pauses, permissions, plans, approvals and messages.
2. No answer in section 4 holds a word that only the model's reading could have brought, for a read, a refused and an unread message.
3. Two people open and decide at the same moment: one first opening, one first decision.
4. A stop that only the model saw: decided, contact ends at once, and the model's reading is shown only then.
5. Migration up, down and up again with messages, readings and reviews in the tables.

## 6. What is ready in session B's files

| For | Call | What it gives |
| --- | --- | --- |
| P3, the row | `LinkRow` in `domain/purchase_investigation/link_records.py` | one row with the checks of section 1, before the table |
| P3, the call | `tie_to_payments(session, read=, cases=, save=, at=)` in `services/message_payment_links.py` | its own savepoint, at most 2 s for one statement and 0.5 s for a lock. `save` writes the rows and is yours. An error is logged by its type, and the message stays |
| P3, the way | `past_way` in `domain/purchase_investigation/past_way.py` | the way of a *past* payment. `named_words` stays for wishes |
| P4, the sample | `in_sample(message_id)` and `SAMPLE_RULE` in `domain/purchase_investigation/message_step.py` | one in ten, by the ID |
| P5 | `shadow_record` in `evaluation/messages/shadow_records.py` | one record of the report from both readings and the first decision |

- `cases` are those of `lock_subject`. `read.caution` is what `caution_for` gave for **this** reading, before "too many messages" is added.
- **A purchase without a case gets no row:** nobody recovers it, and the payment facts are loaded through a case. Such a message is not
  judged. The report says how many were left out for this reason, and how many because of an error (`messages_left_out`); "not counted" is
  never shown as 0. P5 counts them: messages of the shop and period without a row of the rules, with and without a case.
- A model that read but was not tied counts as "no usable answer", never as "no payment".
- **A limit:** the rules are tied when the message arrives and the model some seconds later. If a payment changes in between, the two saw
  different facts. `facts_as_of` shows it.

## 7. The report (P5)

`shadow_reports` in `services/shadow_report_service.py` reads one shop and one period. Nothing in the product calls it.

- Each kind of evidence (rehearsal, saved answers, real model) gets its own report. They are never added together.
- **Answers that a model may have influenced stand apart** as `a_model_influenced_the_question` (T-199, `DEC-315`; made stricter on
  2 January 2027 after session C had found four cases). They count in no measure against people and not for the 30 stops. A missed stop
  among them still fails. **To be drawn by chance is not enough.** An answer is independent only if the stored rows show all of this:
  1. the question was asked in the moment the message came, before any reading of a model. A sample that came with a reading is there
     only because the model found nothing;
  2. contact never waited for a model, and no model added a reason or had an effect. People see all of that, also "no answer";
  3. its place was fixed on arrival: it is in the sample, or the rules found a stop or a possible stop. For a message that the rules marked for
     another reason, both places tell what the model read, so it counts only if the person decided before the reading;
  4. no reading was visible before.
- What this does not cover: a reading of **another** message of the same purchase can be on the page, and where other questions stand can depend
  on a model. Neither says what a model read in this message.
- No reader can be "met" while a stop of a person has no record, or while an answer has no measured time.
- **Seen or asked is not protected.** A reader is judged as if it had counted. In the shadow it holds nothing, and neither does the question
  to a person. So `safety_of_the_running_product` counts every stop of a person for which contact was possible until the decision, also of
  messages without a record. One is enough for "missed". It says nothing about whether a message was really sent in that time.
  A model in "assist" holds contact while it reads, and also when it gives no answer; both count as held. If a shop chose "assist" only
  after the message had come, the time before that is not stored and not seen here.
