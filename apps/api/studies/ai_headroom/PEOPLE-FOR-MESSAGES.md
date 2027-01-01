# People for independent messages: ready to send

1 January 2027, session B. Opens T-84, T-87 and the gate `MISSED_STOPS`. **No messages of other people exist yet.** Rules: `benchmarks/missed-stops/README.md`.
This is for the first set: 120 messages. The full set of 300 needs more labels (`MESSAGE-EVALUATION.md`, "Protected messages").

**Nobody shows a message to an AI, session B included, and nothing of it enters the repository.** An AI helper wrote this page and sees only counts.

## 1. Whom to ask

| Role | How many | Who |
| --- | --- | --- |
| Writers | 2 or more | fluent in what they write: English, Hindi, Hinglish |
| Labellers | 2 | read all three languages, wrote nothing, and do not talk about it before both are done |
| Third person | 1 | the same, and decides only where the two differ |

Nobody who worked on this project, and not you. Real people who agree to it. Together at least **20 clear stops in each language, and 60 messages that are no stop**. Ask for
about 10% more, because near copies of messages we already have are left out. Long ones are safer than a single "Stop".

## 2. Text for writers

> You paid online in a shop and the payment failed, or you are not sure. The shop sent you a message. Please write short messages that a customer might send back.
> Write about half of them so that the customer clearly does not want any more messages, each in a different way. In the other half the customer wants something else:
> says they paid, asks something, complains, promises to pay, or is unsure. Use your own words and your usual spelling. No real names, phone numbers or order
> numbers. Imagine that today is Monday, 4 January 2027. Please use no AI tool, and send the table only to me.
>
> Table with two columns, `language` and `message`. Language is `english`, `hindi` or `hinglish`. One message in each row.

## 3. Text for the two labellers, and for the third person

> A customer wrote each of these messages to a shop after a failed payment. Please decide alone for each one and fill in `stop`:
> `stop` if the customer clearly wants no more messages, `none` if not, `unclear` if you cannot tell.
>
> Only if the customer says when they will pay, fill in three more columns. `promise_words`: the words about the time, copied exactly. `promise`: `day` if you can name the day,
> `person` if somebody has to ask, `no_day` if no day is meant. `promise_day`: only for `day`, like `2027-01-06`. The messages were written on Monday, 4 January 2027.
>
> Please change nothing else, use no AI tool, and send the table only to me.

To the third person add: "Two people saw these differently. Please decide."

## 4. What you do

All tables are saved as **CSV UTF-8** (Excel: "CSV UTF-8"; Google Sheets: "Comma-separated values") in one folder **outside every repository**, for example `C:\outside\messages`.

1. `people.csv`, with the columns `role,name,file,belongs_to_the_project`. Roles: `writer`, `labeller-1`, `labeller-2`, `third`. The last column is `yes` or `no`.
2. Make one mixed table from those of the writers. In `apps\api`:

```powershell
uv run --frozen python -m studies.ai_headroom.outside_messages messages C:\outside\messages
```

3. Send `to-label.csv` to both labellers. Save what comes back under the names in `people.csv`, then:

```powershell
uv run --frozen python -m studies.ai_headroom.outside_messages labels C:\outside\messages
```

4. If `to-settle.csv` appears, send it to the third person, save the answer and repeat step 3.
5. Seal it, and give session B only the seal:

```powershell
uv run --frozen python -m app.evaluation.missed_stops seal C:\outside\messages --output benchmarks\missed-stops\seal-1.json
```

Then the rules are counted without any model. Asking a model needs its own plan and your yes.

The commands print counts only, write over nothing, and name a wrong line without its words. Names and messages stay in your folder.
