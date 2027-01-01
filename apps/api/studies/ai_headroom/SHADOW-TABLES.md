# Columns for P3 and P4, and what the API leaves out

For session A, 1 January 2027. **A specification. No table exists.** One migration, after T-190 and packages 1 and 3. Every switch is
off by default. No column holds words, names, telephone numbers or amounts.

## 1. `message_payment_links` (P3): which payment a claim is tied to

| Column | Type | Null | Meaning |
| --- | --- | --- | --- |
| `id` | uuid | no | key |
| `account_id` | varchar(128) | no | as in the message |
| `message_id` | uuid, `customer_messages.id`, on delete cascade | no | |
| `reader`, `reader_version` | varchar(64) each | no | as in `customer_message_readings` |
| `links_version` | varchar(32) | no | `CLAIM_LINKS_VERSION` |
| `claim_number` | smallint | no | from 1. 0: this reading holds no claim |
| `claim_kind` | varchar(32) | yes | a word of `ClaimKind`; null only for number 0 |
| `said_way` | varchar(16) | yes | way of the past payment: `upi`, `card`, `netbanking`, `wallet` |
| `fits` | varchar(8) | no | `one`, `several`, `none` |
| `why` | varchar(40) | no | a word of `Why` |
| `doubts` | varchar(40)[] | no | words of `Doubt`, may be empty |
| `payment_ids` | varchar(64)[] | no | Razorpay IDs, as in the payment facts |
| `money` | varchar(24) | yes | a word of `Money`, only with `one` |
| `facts_as_of` | timestamptz | no | when the payment facts were read |
| `created_at` | timestamptz | no | |

- **Unique:** `message_id`, `reader`, `reader_version`, `links_version`, `claim_number`. A second worker writes nothing.
- **Checks:** exactly one payment for `one`, two or more for `several`, none for `none`; `money` if and only if `one`; number 0 has no
  kind, `none` and `about_no_payment`.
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
