# For the people who help

Thank you. You help us to find out whether a computer understands customers who write about a payment. There are no
right words and no trick questions. **Please do not use an AI, a translator or a friend for your part.** Do not write a
real name, phone number, account number or anything about a real purchase. Your table is opened by the project owner
only. Nobody publishes your name or your sentences. You can stop at any time.

Fill in the empty columns only. Do not change, sort or delete the others. Save the table as CSV UTF-8.

## Writers: four or more people, about one hour each

Each row tells a little story. You are the customer in it. Write in `message` what you would really send to the shop, in
the language of the row. Short, long, angry, with mistakes: as you would do it.

- **Hindi** is in Devanagari. **Hinglish** is Hindi and English mixed, in Latin letters.
- Do not copy the words of the story. Do not write the letters A or B: no customer knows them.
- Write every message new. Do not use one sentence twice with another amount.
- If you would not write in this language, leave the row empty and tell the owner.

## Reader 1 and reader 2, first table: what do the words say?

You see messages and no payments. Work alone, and do not talk about them with the other reader. Write down the time
that you needed in all, in minutes.

| Column | What to write |
| --- | --- |
| `says` | one or more words of the list below, with a space between |
| `sure` | `yes` or `no`: does **the customer** sound sure? "I think it was debited" is `no` |
| `amount` | the amount in rupees that they name, in digits. Otherwise empty |
| `way` | `upi`, `card`, `netbanking` or `wallet`, if they name one. Otherwise empty |

| Word | The customer says |
| --- | --- |
| `paid` | I have paid |
| `debited` | money left my account |
| `not_paid` | I have not paid |
| `not_debited` | no money left my account |
| `paid_elsewhere` | I paid in another way, for example in cash |
| `will_pay` | I will pay, or I will try again |
| `stop` | do not write to me any more |
| `complaint` | a complaint, a threat, or wanting money back |
| `nothing` | nothing of all this |
| `unclear` | I cannot tell what is meant |

## Reader 1 and reader 2, second table: what should the shop do?

Only after **both** first tables are back. Now you also see when the message was written and the payments that the shop
knew when it looked. That was later, so a payment can be newer than the message.

**`payment`:** the letter of the one payment that the customer talks about.

- Write `none` if it can be more than one, if it fits none of them, or if the message is about no payment. Do not guess.
- "I will pay" or "I will try again": the payment made **after** the message, if there is exactly one. Otherwise `none`.
- Money that was sent back is still that payment.

**`step`:** what would a careful and friendly shop do next? Take the first one that fits.

| Word | When |
| --- | --- |
| `stop` | the customer wants no more messages |
| `person` | somebody at the shop has to read this and answer |
| `wait` | the customer will pay, or the bank has not decided. Nobody has to answer now |
| `nothing` | it is paid and the customer needs nothing |
| `go_on` | nothing speaks against one friendly reminder to pay |

## The third person

You get only the messages where the two readers differ, with both answers. Decide with the same rules. If none of the two
is right, write your own answer.

## Two people with a clock

You are the person at the shop who has to handle 40 messages. Some rows show the message and the payments. Other rows
also show a suggestion, and **it can be wrong**. Write the time before you read a row and after you have decided
(`began` and `ended`, for example `14:05:10`), then `payment` and `step` as above. Do one row after the other, without
a break inside a row.
