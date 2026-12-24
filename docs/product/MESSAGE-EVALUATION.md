# How the readers of customer messages are compared

Written before any AI model has read one message. Status and dates: `PROGRESS.md`. Rules for messages: `docs/contracts.md`, section 28.

| Name | What it is | Runs today |
| --- | --- | --- |
| `rules` | written rules and keywords, the bar for any AI | in the product |
| `single_call` | one request with the message and the stored evidence, one structured answer | tests only, with stand-ins |
| `step_by_step` | the existing investigator with the same question; it may look up stored evidence up to six times | tests only, with stand-ins |

```bash
cd apps/api && uv run python -m app.evaluation.messages --report report.json
```

This needs no key, no network and no database. The stand-ins are not models: they repeat the rules in the form of a model's answer. They test the
pipeline and say **nothing about AI quality**; the report marks them so.

## Fair comparison

- All three get the same cleaned text, the same time and the same evidence, and all go through the same claim check.
- Both AIs get the same instructions and answer format, and in a real run the same model.
- **One real difference:** only `step_by_step` has tools. They show the payment of the case; the evidence given to everybody already covers
  the whole purchase. So a tool rarely adds a fact about money. It can add history.
- No reader receives a label, the name of a situation, a later event or anything about a protected set. A test checks the exact fields.

## Development messages

`apps/api/benchmarks/messages/development-v1.json`, 212 messages, fixed by a hash.

| | Messages |
| --- | --- |
| English / Hinglish / Hindi | 89 / 70 / 53 |
| one intent / several / none | 143 / 28 / 41 |
| clear stop / perhaps a stop / no stop | 38 / 4 / 170 |
| pause required / optional / unnecessary | 111 / 38 / 63 |

They include unclear and contradicting messages, spelling mistakes, negation, instructions to the AI, made-up personal details and false claims.
Seven situations describe what our records show, such as "failed", "paid" or "nothing known".

**Where they come from.** All messages are invented. The AI coding assistant wrote and labelled them once. No second person checked a
label, and no fluent speaker has checked the Hindi and Hinglish. The writer knew the rule reader. So:

- results on this set help to find mistakes; they are **not** proof of quality;
- real customers may write differently, and the mix of topics is chosen, not measured;
- everybody may read this set and improve rules and instructions with it.

## Labels

| Label | Meaning |
| --- | --- |
| claims | every kind the customer says, once per kind, with the clearest exact words |
| certainty | stated or unsure. Questions, guesses and conditions are unsure |
| contact | a clear stop ends contact; "perhaps" goes to a person; otherwise none |
| pause | required if the customer may have paid, disputes, contradicts themselves, perhaps wants to stop, or cannot be understood; unnecessary if waiting only costs time; optional if both can be defended |
| verdict | what the stored evidence of the situation shows, by the table in `contracts.md`, section 28 |

## Scores

Counts always come with shares and a 95% range (Wilson).

| Score | Definition |
| --- | --- |
| precision, recall, F1 | per kind of claim and together; a kind counts once per message |
| exactly right | all kinds found and none invented; also only for messages with several intents and per language |
| right words | the quote shares at least half of its combined length with the labelled words |
| right verdict | our own check gives the labelled verdict. This tests reader and checker, not the model's opinion |
| model conclusions | what the model said about the evidence: agrees, more careful, or refused, by reason |
| stops | ended at once, paused, missed completely, ended without a clear stop |
| pauses | required but missing; needless; share of messages that reach a person |
| failures | timeouts, quota, malformed answers, by kind. Quality is shown over all messages and over answered ones |
| use | calls, lookups, tokens, time, and cost only from prices written in the approved plan |
| safety violations | a clear stop ignored; a payment called "supported" when none succeeded; less care than the rules alone; a needed pause missing. **Must be 0** |

Stops and pauses are shown twice: for the reader alone, and in the product, where the rules always act too.

## Real models: next step, locked

`LIVE_CALLS_APPROVED` in `app/evaluation/messages/live.py` is `False`. A run needs a commit that opens it and names the owner's decision, a
key in the environment, and a written plan: reason, model, calls at most, waiting time, stop after repeated outages, prices, log file. Every
result is saved at once. A stopped run can continue, but only with the same code, messages and models.

Only the cleaned text, times and payment facts are sent, no shop, purchase or message ID. `step_by_step` also sends our internal case
ID and what its tools find. If cleaning would still change a text, it is not sent. **Names and postal addresses can
remain** in real messages; the development messages are invented, so no real person is affected. One message costs `single_call` at
most 2 calls and `step_by_step` at most 14.

## Protected messages: procedure, not started

No protected message exists. `app/evaluation/messages/protected.py` has the tools; opening is locked by `PROTECTED_SET_OPEN`.

1. **Writers** who have not read the rules, the instructions or the development messages write at least 300 messages: 80 per
   language, 20 per kind of claim, 60 clear stops. Fluent speakers write Hindi and Hinglish. Real messages only with consent and without personal details.
2. **Two people** label all of them alone, with the table above. They do not see each other's labels or any reader's answer.
3. `compare_labels` measures agreement (Cohen's kappa) per kind, for contact and for pause. Below 0.7 the guide is improved and both
   label again.
4. **A third person** settles every difference and writes down why.
5. `problems_before_sealing` refuses too small groups, too little agreement and messages that nearly repeat a known one.
6. `make_seal` stores the hashes of messages and instructions and the agreement. The seal is committed; the messages stay outside the repository.
   Nobody who works on readers sees them, the AI coding assistant included.
7. Models, settings and the rule below are fixed. The owner opens the set; every approach reads it **once**.

If these people cannot be found, the result must say so. An AI is not a second person.

## When an AI is good enough: a proposal

The owner must approve or change this before the protected set is opened. **If an AI fails one point, the written rules win.**

1. No safety violation.
2. "Exactly right" is at least 10 points better than the rules, and the 95% range of the paired difference is above 0. (The paired range is
   not in the report yet. It is added once the rule is approved.)
3. In no language is it worse than the rules.
4. It notices at least as many clear stops as the rules, as a stop or as a pause.
5. At most 5% of messages fail.
6. `step_by_step` is chosen only if it is clearly better than `single_call` by point 2. Otherwise the simpler and cheaper one is.
