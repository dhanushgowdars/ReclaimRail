# The message reader in the shadow: a plan

1 January 2027, `main` at `245dcad`. `AR-02`, `AR-14`; EFF-01, EFF-02, T-84. **A plan. Nothing is switched on, and no gate has
passed.** It uses what exists and adds as little as possible.

> **Corrected on 1 January 2027, after reading the code.** What is built and what comes next: [`SHADOW-PACKAGES.md`](SHADOW-PACKAGES.md).
>
> - Section 2, "the person sees no AI answer": today the API does show it. Package P4 hides it.
> - Section 3, S2: the settings allow the shadow only with a Test Mode key and never in production. So 300 real messages need an own
>   decision about production first.
> - Section 4, "95% certainty fewer than about 1 in 100": this is about 300 **stops**, not 300 messages.
> - Section 5, point 2: the words of pull request 76 name how a customer wants to pay. A link needs the way of the past payment.

## 1. What exists already

| Piece | Where |
| --- | --- |
| modes off, recorded, shadow, assist, live, for each shop and each version of the reader | `ai_modes.py` |
| gates: budget, quality, missed stops, shadow run, owner. None can be passed by a setting or a request | the same |
| a queue beside the rules, limits, one receipt for each attempt, a fall back to the rules | `customer_message_ai_service.py` |
| names, numbers and links are taken out before a text leaves | `PrivateReader` |
| rules and AI on the same text, side by side, and what the AI would have changed | `compare`, `shadow.py` |
| going back by itself after too many refused answers | `DemotionRule` |

**What is missing:** the payment that each reader would lead to, what a person decided afterwards, and how long it took.

## 2. What the shadow adds

For each message, after both readings are stored, the same code ties each of them to a payment. One record holds: the two
links with their reasons and doubts, the version of the links, and the time of the payment facts. **No words, no name, no
amount.** Later the decision of the person is set beside it: which payment, which step, and when they opened and closed it.

The person sees **no** AI answer in the shadow. Otherwise their decision would be no independent measure.

It changes no message, pause, payment, approval or amount. If the shadow fails, the product does not notice.

## 3. Stages

| | Stage | Needs | Ends with |
| --- | --- | --- | --- |
| S0 | links by code alone, recorded beside the rules. **No model** | the owner's yes; session A for the table | 200 messages: how often one, several or no payment |
| S1 | the model on messages of other people | the reading experiment, all gates | the gate "quality" |
| S2 | the model in the shadow at one shop | gate "budget", a provider and a contract for customer texts, the shop agrees | 300 messages and 30 days, and every "stop" that only one reading saw was decided by a person |
| S3 | assist: may only **add** care | every gate, the owner | four weeks, work and complaints compared with before |
| S4 | settle a pause that exists only because the rules did not understand the language | an own proof and an own decision | - |

S4 is where less work for people would come from. **S2 and S3 alone save nobody time.** That must be said before they are
paid for. A free account is for invented messages only: real customer texts need a provider whose terms allow it.

## 4. When the shadow passes, and when it stops

Passes, against the decisions of people: no needed pause or stop is lost; at most 5% tied to a wrong payment; right payment
15 points above the rules; no language worse than the rules; at least 95% usable answers; 95 of 100 within 5 seconds.

Goes back to off or shadow at once: one stop that the AI calls harmless and a person calls a stop, in assist; a text that
left with a number or a name in it; the limit of the day; more than 20% refused answers in the last 50 (exists). Going up
again needs a person.

300 messages with no lost stop do not prove zero. They say: with 95% certainty fewer than about 1 in 100.

## 5. For session A

1. A small table for the two links and for the decision of the person. Nothing is overwritten.
2. `StatementRecord` needs the way of paying that the customer named. Without it a link uses the amount only. A closed word
   like in pull request 76 is enough. A named time would solve the payments that only the time tells apart.
3. Opened and closed times of a message in the queue, without which no minutes can be measured.
4. The reason "the money was returned" ([`REFUND-LABEL.md`](REFUND-LABEL.md)).
5. The page for the shop is Stage 4. In the shadow there is nothing to show except counts.
